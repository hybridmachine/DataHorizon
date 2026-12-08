// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QCheckBox>
#include <QColorDialog>
#include <QComboBox>
#include <QCompleter>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDoubleSpinBox>
#include <QFontDatabase>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMap>
#include <QPalette>
#include <QPointer>
#include <QPushButton>
#include <QRegularExpression>
#include <QScrollArea>
#include <QSpinBox>
#include <QTabWidget>
#include <QTimer>
#include <QVBoxLayout>
#include <cmath>
#include <functional>

class FormatCellsDialog : public QDialog {
public:
    explicit FormatCellsDialog(const QString &range, QWidget *parent = nullptr) : QDialog(parent) {
        setObjectName("formatCellsDialog");
        setWindowTitle(tr("Format Cells"));
        resize(640, 500);
        auto *layout = new QVBoxLayout(this);
        auto *scope = new QLabel(tr("Apply formatting to %1. Stored inputs and formulas stay unchanged.").arg(range), this);
        scope->setTextFormat(Qt::PlainText);
        scope->setWordWrap(true);
        layout->addWidget(scope);

        m_tabs = new QTabWidget(this);
        m_tabs->setObjectName("formatTabs");
        layout->addWidget(m_tabs, 1);

        auto tab = [this](const QString &title) {
            auto *scroll = new QScrollArea(m_tabs);
            scroll->setFrameShape(QFrame::NoFrame);
            scroll->setWidgetResizable(true);
            auto *page = new QWidget(scroll);
            auto *form = new QFormLayout(page);
            scroll->setWidget(page);
            m_tabs->addTab(scroll, title);
            return form;
        };

        auto colorField = [this](const QString &name, const QString &accessible, const QString &placeholder,
                                 const QString &pickerTitle, QFormLayout *form, const QString &label) {
            auto *row = new QWidget(this);
            auto *hbox = new QHBoxLayout(row);
            hbox->setContentsMargins(0, 0, 0, 0);
            auto *edit = new QLineEdit(row);
            edit->setObjectName(name);
            edit->setAccessibleName(accessible);
            edit->setMaxLength(7);
            edit->setPlaceholderText(placeholder);
            auto *btn = new QPushButton(tr("Choose…"), row);
            btn->setAutoDefault(false);
            hbox->addWidget(edit, 1);
            hbox->addWidget(btn);
            form->addRow(label, row);
            connect(btn, &QPushButton::clicked, this, [this, edit, pickerTitle] {
                const auto c = QColorDialog::getColor(QColor(edit->text()), this, pickerTitle);
                if (c.isValid()) edit->setText(c.name(QColor::HexRgb));
            });
            connect(edit, &QLineEdit::textChanged, this, [this] { validate(); });
            return edit;
        };

        // Tab 0: Number
        auto *number = tab(tr("Number"));
        m_format = combo("numberFormat", number, tr("Category"), {
            {tr("General"), "general"}, {tr("Text"), "text"}, {tr("Number"), "number"},
            {tr("Percentage"), "percent"}, {tr("Currency"), "currency"},
            {tr("Date (YYYY-MM-DD)"), "date_iso"}, {tr("Date (MM/DD/YYYY)"), "date_mdy"},
            {tr("Date (DD/MM/YYYY)"), "date_dmy"}, {tr("Time (24 hour)"), "time24"},
            {tr("Date and time (ISO)"), "datetime_iso"}, {tr("Custom"), "custom"}
        });
        m_decimals = new QSpinBox(this);
        m_decimals->setObjectName("decimalPlaces");
        m_decimals->setRange(-1, 15);
        m_decimals->setSpecialValueText(tr("Keep existing"));
        m_decimals->setValue(-1);
        number->addRow(tr("Decimal places (default 2)"), m_decimals);
        m_grouping = check("numberGrouping", number, tr("Thousands separator (comma)"));
        m_currency = new QLineEdit("USD", this);
        m_currency->setObjectName("currencyCode");
        m_currency->setMaxLength(3);
        m_currency->setEnabled(false);
        m_currency->setAccessibleName(tr("Three-letter currency label"));
        number->addRow(tr("Currency label"), m_currency);

        m_customPreset = new QComboBox(this);
        m_customPreset->setObjectName("customFormatPreset");
        m_customPreset->setAccessibleName(tr("Custom format preset"));
        m_customPreset->addItem(tr("Choose a preset…"), "");
        const QList<QPair<QString, QString>> customPresets{
            {tr("Number with red negatives (#,##0.00;[Red]-#,##0.00)"), QStringLiteral("#,##0.00;[Red]-#,##0.00")},
            {tr("Currency with red parentheses ($#,##0.00;[Red]($#,##0.00))"), QStringLiteral("$#,##0.00;[Red]($#,##0.00)")},
            {tr("Accounting USD (_($* #,##0.00_)…)"), QStringLiteral("_($* #,##0.00_);_($* (#,##0.00);_($* \"-\"??_);_(@_)")},
            {tr("Short date (d-mmm-yy)"), QStringLiteral("d-mmm-yy")},
            {tr("Long date (dddd, mmmm d, yyyy)"), QStringLiteral("dddd, mmmm d, yyyy")},
            {tr("12-hour time (h:mm AM/PM)"), QStringLiteral("h:mm AM/PM")},
            {tr("Elapsed time ([h]:mm:ss)"), QStringLiteral("[h]:mm:ss")},
            {tr("Fraction (# ?/?)"), QStringLiteral("# ?/?")},
            {tr("Scientific (0.00E+00)"), QStringLiteral("0.00E+00")},
            {tr("Thousands (#,##0,\"K\")"), QStringLiteral("#,##0,\"K\"")},
            {tr("Text prefix (\"ID-\"@)"), QStringLiteral("\"ID-\"@")},
        };
        for (const auto &preset : customPresets) m_customPreset->addItem(preset.first, preset.second);
        number->addRow(tr("Preset"), m_customPreset);

        m_customCode = new QLineEdit(this);
        m_customCode->setObjectName("customNumberFormat");
        m_customCode->setMaxLength(512);
        m_customCode->setEnabled(false);
        m_customCode->setPlaceholderText(tr("Excel format code, e.g. #,##0.00;[Red]-#,##0.00"));
        m_customCode->setAccessibleName(tr("Custom number format code"));
        number->addRow(tr("Custom code"), m_customCode);

        m_preview = new QLabel(tr("—"), this);
        m_preview->setObjectName("numberFormatPreview");
        m_preview->setTextFormat(Qt::PlainText);
        m_preview->setFrameShape(QFrame::StyledPanel);
        m_preview->setMargin(4);
        m_preview->setAccessibleName(tr("Number format live preview"));
        number->addRow(tr("Preview"), m_preview);

        m_previewNote = new QLabel(this);
        m_previewNote->setObjectName("numberFormatPreviewNote");
        m_previewNote->setTextFormat(Qt::PlainText);
        m_previewNote->setWordWrap(true);
        m_previewNote->setVisible(false);
        number->addRow(QString(), m_previewNote);

        m_previewTimer = new QTimer(this);
        m_previewTimer->setSingleShot(true);
        m_previewTimer->setInterval(120);
        connect(m_previewTimer, &QTimer::timeout, this, [this] { requestPreview(); });

        connect(m_format, &QComboBox::currentIndexChanged, this, [this] {
            m_numberFormatModified = true;
            updateNumberControls();
        });
        auto applyPreset = [this] {
            const QString preset = m_customPreset->currentData().toString();
            if (preset.isEmpty()) return;
            m_numberFormatModified = true;
            const int customIdx = m_format->findData(QStringLiteral("custom"));
            if (customIdx >= 0 && m_format->currentIndex() != customIdx) {
                m_format->setCurrentIndex(customIdx);
            }
            m_customCode->setText(preset);
        };
        connect(m_customPreset, &QComboBox::currentIndexChanged, this, applyPreset);
        connect(m_customPreset, QOverload<int>::of(&QComboBox::activated), this, applyPreset);
        connect(m_customCode, &QLineEdit::textChanged, this, [this] {
            m_numberFormatModified = true;
            validate();
            schedulePreview();
        });
        connect(m_customCode, &QLineEdit::textEdited, this, [this](const QString &text) {
            if (m_customPreset->currentIndex() != 0 && m_customPreset->currentData().toString() != text) {
                QSignalBlocker blockPreset(m_customPreset);
                m_customPreset->setCurrentIndex(0);
            }
        });
        connect(m_decimals, QOverload<int>::of(&QSpinBox::valueChanged), this, [this](int) {
            m_numberFormatModified = true;
            schedulePreview();
        });
        connect(m_grouping, &QCheckBox::checkStateChanged, this, [this](Qt::CheckState) {
            m_numberFormatModified = true;
            schedulePreview();
        });
        connect(m_currency, &QLineEdit::textChanged, this, [this] {
            m_numberFormatModified = true;
            validate();
            schedulePreview();
        });

        // Tab 1: Font
        auto *font = tab(tr("Font"));
        m_bold = check("fontBold", font, tr("Bold"));
        m_italic = check("fontItalic", font, tr("Italic"));
        m_strike = check("fontStrike", font, tr("Strikethrough"));
        m_underline = combo("fontUnderline", font, tr("Underline"), {
            {tr("None"), "none"}, {tr("Single"), "single"}, {tr("Double"), "double"}
        });
        m_vertAlign = combo("fontVertAlign", font, tr("Script"), {
            {tr("Normal (baseline)"), "baseline"}, {tr("Superscript"), "superscript"}, {tr("Subscript"), "subscript"}
        });
        m_family = new QLineEdit(this);
        m_family->setObjectName("fontFamily");
        m_family->setMaxLength(64);
        m_family->setPlaceholderText(tr("Keep existing"));
        m_family->setCompleter(new QCompleter(QFontDatabase::families(), m_family));
        font->addRow(tr("Font family"), m_family);
        m_size = new QDoubleSpinBox(this);
        m_size->setObjectName("fontSize");
        m_size->setDecimals(1);
        m_size->setSingleStep(0.5);
        m_size->setRange(0.5, 409.0);
        m_size->setSpecialValueText(tr("Keep existing"));
        m_size->setValue(0.5);
        font->addRow(tr("Size (points)"), m_size);
        m_textColor = colorField("textColor", tr("Text RGB color"), tr("Keep existing, or #RRGGBB"),
                                 tr("Text color"), font, tr("Text RGB color"));

        // Tab 2: Alignment
        auto *alignment = tab(tr("Alignment"));
        m_align = combo("cellAlignment", alignment, tr("Horizontal"), {
            {tr("Left"), "left"}, {tr("Center"), "center"}, {tr("Right"), "right"},
            {tr("Justify"), "justify"}, {tr("Fill"), "fill"},
            {tr("Center across selection"), "center_across"}, {tr("Distributed"), "distributed"}
        });
        m_valign = combo("cellVerticalAlign", alignment, tr("Vertical"), {
            {tr("Top"), "top"}, {tr("Middle"), "middle"}, {tr("Bottom"), "bottom"},
            {tr("Justify"), "justify"}, {tr("Distributed"), "distributed"}
        });
        m_indent = new QSpinBox(this);
        m_indent->setObjectName("cellIndent");
        m_indent->setRange(-1, 15);
        m_indent->setSpecialValueText(tr("Keep existing"));
        m_indent->setValue(-1);
        alignment->addRow(tr("Indent (0–15)"), m_indent);
        m_rotation = new QSpinBox(this);
        m_rotation->setObjectName("cellRotation");
        m_rotation->setRange(-91, 90);
        m_rotation->setSpecialValueText(tr("Keep existing"));
        m_rotation->setSuffix(tr("°"));
        m_rotation->setValue(-91);
        alignment->addRow(tr("Rotation (-90° to 90°)"), m_rotation);
        m_verticalText = check("cellVerticalText", alignment, tr("Stacked vertical text"));
        m_wrap = check("cellWrap", alignment, tr("Wrap text"));
        m_shrinkToFit = check("cellShrinkToFit", alignment, tr("Shrink to fit"));
        connect(m_verticalText, &QCheckBox::checkStateChanged, this, [this](Qt::CheckState state) {
            const bool stacked = (state == Qt::Checked);
            m_rotation->setEnabled(!stacked);
            if (stacked) m_rotation->setValue(-91);
        });

        // Tab 3: Fill
        auto *fill = tab(tr("Fill"));
        m_fillKind = combo("fillKind", fill, tr("Fill type"), {
            {tr("None (clear fill)"), "none"}, {tr("Solid color"), "solid"},
            {tr("Pattern"), "pattern"}, {tr("Gradient"), "gradient"}
        });
        m_background = colorField("cellBackground", tr("Background RGB color"), tr("Keep existing, or #RRGGBB"),
                                  tr("Cell background"), fill, tr("Background"));
        m_fillPattern = combo("fillPattern", fill, tr("Pattern"), {
            {tr("Dark gray"), "dark_gray"}, {tr("Medium gray"), "medium_gray"}, {tr("Light gray"), "light_gray"},
            {tr("12.5% gray"), "gray125"}, {tr("6.25% gray"), "gray0625"},
            {tr("Dark horizontal"), "dark_horizontal"}, {tr("Dark vertical"), "dark_vertical"},
            {tr("Dark down diagonal"), "dark_down"}, {tr("Dark up diagonal"), "dark_up"},
            {tr("Dark grid"), "dark_grid"}, {tr("Dark trellis"), "dark_trellis"},
            {tr("Light horizontal"), "light_horizontal"}, {tr("Light vertical"), "light_vertical"},
            {tr("Light down diagonal"), "light_down"}, {tr("Light up diagonal"), "light_up"},
            {tr("Light grid"), "light_grid"}, {tr("Light trellis"), "light_trellis"}
        });
        m_patternFg = colorField("fillPatternFg", tr("Pattern foreground RGB color"), tr("#RRGGBB"),
                                 tr("Pattern foreground"), fill, tr("Pattern color"));
        m_patternBg = colorField("fillPatternBg", tr("Pattern background RGB color"), tr("Optional #RRGGBB"),
                                 tr("Pattern background"), fill, tr("Pattern background"));
        m_gradType = combo("fillGradientType", fill, tr("Gradient style"), {
            {tr("Linear"), "linear"}, {tr("Path (radial)"), "path"}
        });
        m_gradDegree = new QSpinBox(this);
        m_gradDegree->setObjectName("fillGradientDegree");
        m_gradDegree->setRange(0, 360);
        m_gradDegree->setSuffix(tr("°"));
        m_gradDegree->setValue(0);
        fill->addRow(tr("Linear angle"), m_gradDegree);
        m_gradStart = colorField("fillGradientStart", tr("Gradient start RGB color"), tr("#RRGGBB"),
                                 tr("Gradient start"), fill, tr("Start color"));
        m_gradEnd = colorField("fillGradientEnd", tr("Gradient end RGB color"), tr("#RRGGBB"),
                               tr("Gradient end"), fill, tr("End color"));
        auto updateFillControls = [this] {
            const auto kind = m_fillKind->currentData().toString();
            const bool isSolid = kind.isEmpty() || kind == "solid";
            const bool isPattern = kind == "pattern";
            const bool isGrad = kind == "gradient";
            m_background->setEnabled(isSolid);
            m_fillPattern->setEnabled(isPattern);
            m_patternFg->setEnabled(isPattern);
            m_patternBg->setEnabled(isPattern);
            m_gradType->setEnabled(isGrad);
            m_gradDegree->setEnabled(isGrad && m_gradType->currentData().toString() != "path");
            m_gradStart->setEnabled(isGrad);
            m_gradEnd->setEnabled(isGrad);
            validate();
        };
        connect(m_fillKind, &QComboBox::currentIndexChanged, this, updateFillControls);
        connect(m_gradType, &QComboBox::currentIndexChanged, this, updateFillControls);
        connect(m_fillPattern, &QComboBox::currentIndexChanged, this, [this] { validate(); });
        updateFillControls();

        // Tab 4: Border
        auto *border = tab(tr("Border"));
        m_border = combo("cellBorder", border, tr("Borders on each cell"), {
            {tr("None"), "none"}, {tr("All edges (thin)"), "box"}
        });
        m_borderColor = colorField("borderColor", tr("Border RGB color"), tr("Keep existing, or #RRGGBB"),
                                   tr("Border color"), border, tr("Border color"));
        const QList<QPair<QString, QString>> borderChoices{
            {tr("None"), "none"}, {tr("Hair"), "hair"}, {tr("Thin"), "thin"},
            {tr("Medium"), "medium"}, {tr("Thick"), "thick"}, {tr("Double"), "double"},
            {tr("Dashed"), "dashed"}, {tr("Dotted"), "dotted"},
            {tr("Medium dashed"), "medium_dashed"}, {tr("Dash-dot"), "dash_dot"},
            {tr("Medium dash-dot"), "medium_dash_dot"}, {tr("Dash-dot-dot"), "dash_dot_dot"},
            {tr("Medium dash-dot-dot"), "medium_dash_dot_dot"}, {tr("Slant dash-dot"), "slant_dash_dot"}
        };
        for (const auto &side : QStringList{"left", "right", "top", "bottom"}) {
            m_edges[side] = combo("border_" + side, border, tr("%1 edge").arg(side), borderChoices);
        }
        m_edges["diagonal_down"] = combo("border_diagonal_down", border, tr("Diagonal down (\\)"), borderChoices);
        m_edges["diagonal_up"] = combo("border_diagonal_up", border, tr("Diagonal up (/)"), borderChoices);

        auto *help = new QLabel(tr("Keep existing and partially checked boxes preserve each cell's formatting. Choose only the properties you want to change."), this);
        help->setWordWrap(true);
        layout->addWidget(help);
        m_reset = new QCheckBox(tr("Clear all existing formatting before applying these choices"), this);
        m_reset->setObjectName("resetAllFormats");
        layout->addWidget(m_reset);
        m_error = new QLabel(this);
        m_error->setObjectName("formatValidation");
        m_error->setWordWrap(true);
        layout->addWidget(m_error);
        m_buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, this);
        layout->addWidget(m_buttons);
        connect(m_buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
        connect(m_buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
        connect(m_family, &QLineEdit::textChanged, this, [this] { validate(); });
        connect(m_size, QOverload<double>::of(&QDoubleSpinBox::valueChanged), this, [this](double) { validate(); });
        validate();
    }

    using PreviewHandler = std::function<void(const QString &, const QJsonValue &, const QString &, std::function<void(QJsonObject, QString)>)>;

    void setPreviewHandler(PreviewHandler handler, const QJsonValue &sampleValue = QJsonValue(-1234.5), const QString &sampleKind = QString()) {
        m_previewHandler = std::move(handler);
        m_sampleValue = sampleValue;
        m_sampleKind = sampleKind;
        schedulePreview();
    }

    void setInitialCustomFormat(const QString &code) {
        if (code.isEmpty()) return;
        {
            QSignalBlocker blockFmt(m_format);
            QSignalBlocker blockCode(m_customCode);
            QSignalBlocker blockPreset(m_customPreset);
            const int customIdx = m_format->findData(QStringLiteral("custom"));
            if (customIdx >= 0) m_format->setCurrentIndex(customIdx);
            m_customCode->setText(code);
            m_customPreset->setCurrentIndex(0);
        }
        m_numberFormatModified = false;
        updateNumberControls();
    }

    QJsonObject patch() const {
        QJsonObject result;
        if (m_numberFormatModified) {
            const QString fmt = m_format->currentData().toString();
            if (!fmt.isEmpty()) result["format"] = fmt;
            if (fmt == QLatin1String("custom")) {
                result["number_format"] = m_customCode->text();
            }
        }
        for (const auto &pair : QList<QPair<QString, QComboBox *>>{
                 {"align", m_align}, {"valign", m_valign},
                 {"underline", m_underline}, {"vert_align", m_vertAlign}, {"border", m_border}}) {
            if (!pair.second->currentData().toString().isEmpty()) result[pair.first] = pair.second->currentData().toString();
        }
        for (const auto &pair : QList<QPair<QString, QCheckBox *>>{
                 {"bold", m_bold}, {"italic", m_italic}, {"strike", m_strike},
                 {"wrap", m_wrap}, {"shrink_to_fit", m_shrinkToFit}, {"vertical_text", m_verticalText}}) {
            if (pair.second->checkState() != Qt::PartiallyChecked) result[pair.first] = pair.second->isChecked();
        }
        for (auto it = m_edges.cbegin(); it != m_edges.cend(); ++it) {
            if (!it.value()->currentData().toString().isEmpty()) {
                result["border_" + it.key()] = it.value()->currentData().toString();
            }
        }
        if (!m_borderColor->text().trimmed().isEmpty()) {
            result["border_color"] = m_borderColor->text().trimmed().toLower();
        }
        if (!m_family->text().isEmpty()) result["font_family"] = m_family->text();
        if (m_size->value() >= 1.0) {
            const double snapped = std::round(m_size->value() * 2.0) / 2.0;
            if (std::abs(snapped - std::round(snapped)) < 1e-6) result["font_size"] = int(std::round(snapped));
            else result["font_size"] = snapped;
        }
        if (!m_textColor->text().isEmpty()) result["text_color"] = m_textColor->text().toLower();
        if (m_currency->isEnabled()) result["currency"] = m_currency->text();
        if (m_grouping->isEnabled() && m_grouping->checkState() != Qt::PartiallyChecked) result["grouping"] = m_grouping->isChecked();
        if (m_decimals->isEnabled() && m_decimals->value() >= 0) result["decimals"] = m_decimals->value();
        if (m_indent->value() >= 0) result["indent"] = m_indent->value();
        if (m_rotation->isEnabled() && m_rotation->value() >= -90) result["rotation"] = m_rotation->value();

        const auto fillKind = m_fillKind->currentData().toString();
        if (fillKind == "none") {
            result["fill"] = QJsonObject{{"type", "none"}};
        } else if (fillKind == "pattern") {
            QJsonObject f{{"type", "pattern"}, {"pattern", m_fillPattern->currentData().toString()}};
            if (!m_patternFg->text().trimmed().isEmpty()) f["fg_color"] = m_patternFg->text().trimmed().toLower();
            if (!m_patternBg->text().trimmed().isEmpty()) f["bg_color"] = m_patternBg->text().trimmed().toLower();
            result["fill"] = f;
        } else if (fillKind == "gradient") {
            const QString gtype = m_gradType->currentData().toString().isEmpty() ? QStringLiteral("linear") : m_gradType->currentData().toString();
            QJsonObject f{{"type", "gradient"}, {"gradient_type", gtype}};
            if (gtype == "linear") {
                f["degree"] = m_gradDegree->value();
            } else {
                f["left"] = 0.5; f["right"] = 0.5; f["top"] = 0.5; f["bottom"] = 0.5;
            }
            f["stops"] = QJsonArray{
                QJsonObject{{"position", 0.0}, {"color", m_gradStart->text().trimmed().toLower()}},
                QJsonObject{{"position", 1.0}, {"color", m_gradEnd->text().trimmed().toLower()}}
            };
            result["fill"] = f;
        } else if (!m_background->text().trimmed().isEmpty()) {
            result["background"] = m_background->text().trimmed().toLower();
        }
        return result;
    }

    bool replaceStyle() const { return m_reset->isChecked(); }

private:
    QComboBox *combo(const QString &name, QFormLayout *layout, const QString &label, const QList<QPair<QString, QString>> &choices) {
        auto *field = new QComboBox(this);
        field->setObjectName(name);
        field->setAccessibleName(label);
        field->addItem(tr("Keep existing"), "");
        for (const auto &choice : choices) field->addItem(choice.first, choice.second);
        layout->addRow(label, field);
        return field;
    }

    QCheckBox *check(const QString &name, QFormLayout *layout, const QString &label) {
        auto *field = new QCheckBox(label, this);
        field->setObjectName(name);
        field->setTristate(true);
        field->setCheckState(Qt::PartiallyChecked);
        field->setAccessibleDescription(tr("Partially checked keeps existing formatting"));
        layout->addRow(field);
        return field;
    }

    static bool isHexColor(const QString &value) {
        return QRegularExpression("^#[0-9a-fA-F]{6}$").match(value).hasMatch();
    }

    void validate() {
        if (!m_buttons || !m_error || !m_borderColor) return;
        const auto bg = m_background->text().trimmed();
        const bool color = !m_background->isEnabled() || bg.isEmpty() || isHexColor(bg);
        const bool currency = !m_currency->isEnabled() || QRegularExpression("^[A-Z]{3}$").match(m_currency->text()).hasMatch();
        const bool textColor = m_textColor->text().isEmpty() || isHexColor(m_textColor->text());
        const auto bc = m_borderColor->text().trimmed();
        const bool borderColorOk = bc.isEmpty() || isHexColor(bc);
        const auto family = m_family->text();
        const bool familyValid = family.isEmpty() || (family == family.trimmed() && !family.contains(QRegularExpression("[\\x00-\\x1f\\x7f,\\\\\"']")));
        const double sz = m_size ? m_size->value() : 0.5;
        const bool sizeValid = (std::abs(sz - 0.5) < 1e-6)
            || (sz >= 1.0 && sz <= 409.0 && std::abs(sz * 2.0 - std::round(sz * 2.0)) < 1e-6);

        const auto fillKind = m_fillKind->currentData().toString();
        bool patternOk = true;
        bool gradOk = true;
        if (fillKind == "pattern") {
            const auto pfg = m_patternFg->text().trimmed();
            const auto pbg = m_patternBg->text().trimmed();
            patternOk = !m_fillPattern->currentData().toString().isEmpty()
                && (pfg.isEmpty() || isHexColor(pfg))
                && (pbg.isEmpty() || isHexColor(pbg));
        } else if (fillKind == "gradient") {
            gradOk = isHexColor(m_gradStart->text().trimmed()) && isHexColor(m_gradEnd->text().trimmed());
        }

        const bool customFormatOk = (m_format->currentData().toString() != QLatin1String("custom"))
            || (!m_customCode->text().isEmpty()
                && m_customCode->text().size() <= 512
                && !m_customCode->text().contains(QRegularExpression(QStringLiteral("[\\x00-\\x1f\\x7f]"))));

        const bool valid = color && currency && textColor && borderColorOk && familyValid && sizeValid && patternOk && gradOk && customFormatOk;
        m_error->setText(
            !customFormatOk ? tr("Enter a custom format code (1–512 characters, without control characters).")
            : !color ? tr("Enter a background color as #RRGGBB, or leave it empty to keep existing fills.")
            : !currency ? tr("Enter three uppercase letters for the currency label, such as USD or EUR.")
            : !textColor ? tr("Enter text color as #RRGGBB.")
            : !borderColorOk ? tr("Enter border color as #RRGGBB.")
            : !familyValid ? tr("Use one font family without controls, quotes, comma or backslash.")
            : !sizeValid ? tr("Enter font size from 1.0 to 409.0 pt in 0.5-pt steps, or 0.5 to keep existing.")
            : !patternOk ? tr("Choose a pattern and enter optional #RRGGBB colors.")
            : !gradOk ? tr("Enter #RRGGBB start and end colors for the gradient.")
            : QString());
        m_buttons->button(QDialogButtonBox::Ok)->setEnabled(valid);
    }

    void updateNumberControls() {
        const QString fmt = m_format->currentData().toString();
        const bool numeric = QStringList{"", "number", "percent", "currency"}.contains(fmt);
        const bool isCustom = (fmt == QLatin1String("custom"));
        m_decimals->setEnabled(numeric);
        m_grouping->setEnabled(numeric);
        m_currency->setEnabled(fmt == QLatin1String("currency"));
        m_customCode->setEnabled(isCustom);
        if (!isCustom && m_customPreset->currentIndex() != 0) {
            QSignalBlocker blockPreset(m_customPreset);
            m_customPreset->setCurrentIndex(0);
        }
        validate();
        schedulePreview();
    }

    QString previewCodeForCurrentSelection() const {
        const QString fmt = m_format ? m_format->currentData().toString() : QString();
        if (fmt.isEmpty()) return {};
        if (fmt == QLatin1String("custom")) return m_customCode ? m_customCode->text() : QString();
        if (fmt == QLatin1String("general")) return QStringLiteral("General");
        if (fmt == QLatin1String("text")) return QStringLiteral("@");
        if (fmt == QLatin1String("date_iso")) return QStringLiteral("yyyy-mm-dd");
        if (fmt == QLatin1String("date_mdy")) return QStringLiteral("mm/dd/yyyy");
        if (fmt == QLatin1String("date_dmy")) return QStringLiteral("dd/mm/yyyy");
        if (fmt == QLatin1String("time24")) return QStringLiteral("hh:mm:ss");
        if (fmt == QLatin1String("datetime_iso")) return QStringLiteral("yyyy-mm-dd hh:mm:ss");
        if (QStringList{"number", "percent", "currency"}.contains(fmt)) {
            const int places = (m_decimals && m_decimals->value() >= 0) ? m_decimals->value() : 2;
            const bool grouped = m_grouping && m_grouping->checkState() == Qt::Checked;
            QString code = grouped ? QStringLiteral("#,##0") : QStringLiteral("0");
            if (places > 0) code += QLatin1Char('.') + QString(places, QLatin1Char('0'));
            if (fmt == QLatin1String("percent")) code += QLatin1Char('%');
            else if (fmt == QLatin1String("currency")) {
                const QString cur = (m_currency && QRegularExpression(QStringLiteral("^[A-Z]{3}$")).match(m_currency->text()).hasMatch())
                    ? m_currency->text() : QStringLiteral("USD");
                code += QStringLiteral("\" %1\"").arg(cur);
            }
            return code;
        }
        return {};
    }

    void schedulePreview() {
        if (!m_preview || !m_previewTimer) return;
        const QString code = previewCodeForCurrentSelection();
        if (!m_previewHandler || code.isEmpty() || code.size() > 512
            || code.contains(QRegularExpression(QStringLiteral("[\\x00-\\x1f\\x7f]")))) {
            m_previewTimer->stop();
            ++m_previewSeq;
            m_preview->setText(tr("—"));
            m_preview->setPalette(palette());
            if (m_previewNote) m_previewNote->setVisible(false);
            return;
        }
        m_previewTimer->start();
    }

    void requestPreview() {
        if (!m_previewHandler) return;
        const QString code = previewCodeForCurrentSelection();
        if (code.isEmpty() || code.size() > 512
            || code.contains(QRegularExpression(QStringLiteral("[\\x00-\\x1f\\x7f]")))) {
            return;
        }
        const quint64 seq = ++m_previewSeq;
        QPointer<FormatCellsDialog> self(this);
        m_previewHandler(code, m_sampleValue, m_sampleKind, [self, seq](QJsonObject reply, QString err) {
            if (!self || seq != self->m_previewSeq) return;
            if (!err.isEmpty()) {
                self->m_preview->setText(tr("Preview unavailable"));
                self->m_preview->setPalette(self->palette());
                self->m_previewNote->setText(err);
                self->m_previewNote->setVisible(true);
                return;
            }
            self->m_preview->setText(reply.value(QStringLiteral("display")).toString());
            QPalette pal = self->palette();
            const QString color = reply.value(QStringLiteral("text_color")).toString();
            if (!color.isEmpty()) {
                const QColor c(color);
                if (c.isValid()) pal.setColor(QPalette::WindowText, c);
            }
            self->m_preview->setPalette(pal);
            if (!reply.value(QStringLiteral("valid")).toBool(true)) {
                self->m_previewNote->setText(tr("Uninterpreted code (displays as General, kept verbatim on export): %1")
                                                 .arg(reply.value(QStringLiteral("error")).toString()));
                self->m_previewNote->setVisible(true);
            } else if (reply.value(QStringLiteral("locale_ignored")).toBool()) {
                self->m_previewNote->setText(tr("Locale/calendar tag ignored; display uses invariant English rules."));
                self->m_previewNote->setVisible(true);
            } else {
                self->m_previewNote->setVisible(false);
            }
        });
    }

    QMap<QString, QComboBox *> m_edges;
    QDoubleSpinBox *m_size = nullptr;
    QSpinBox *m_decimals = nullptr, *m_indent = nullptr, *m_rotation = nullptr, *m_gradDegree = nullptr;
    QTabWidget *m_tabs = nullptr;
    QComboBox *m_format = nullptr, *m_customPreset = nullptr, *m_align = nullptr, *m_valign = nullptr, *m_underline = nullptr,
              *m_vertAlign = nullptr, *m_border = nullptr, *m_fillKind = nullptr, *m_fillPattern = nullptr,
              *m_gradType = nullptr;
    QCheckBox *m_grouping = nullptr, *m_bold = nullptr, *m_italic = nullptr, *m_strike = nullptr,
              *m_wrap = nullptr, *m_shrinkToFit = nullptr, *m_verticalText = nullptr, *m_reset = nullptr;
    QLineEdit *m_family = nullptr, *m_textColor = nullptr, *m_currency = nullptr, *m_customCode = nullptr,
              *m_background = nullptr, *m_borderColor = nullptr, *m_patternFg = nullptr, *m_patternBg = nullptr,
              *m_gradStart = nullptr, *m_gradEnd = nullptr;
    QLabel *m_preview = nullptr, *m_previewNote = nullptr, *m_error = nullptr;
    QDialogButtonBox *m_buttons = nullptr;
    QTimer *m_previewTimer = nullptr;
    PreviewHandler m_previewHandler;
    QJsonValue m_sampleValue = QJsonValue(-1234.5);
    QString m_sampleKind;
    quint64 m_previewSeq = 0;
    bool m_numberFormatModified = false;
};
