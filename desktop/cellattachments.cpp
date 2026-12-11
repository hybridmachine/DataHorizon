// SPDX-License-Identifier: GPL-3.0-only
#include "cellattachments.h"
#include "sheetmodel.h"

#include <QApplication>
#include <QDesktopServices>
#include <QDialogButtonBox>
#include <QEvent>
#include <QFormLayout>
#include <QFrame>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QKeyEvent>
#include <QMessageBox>
#include <QPalette>
#include <QPointer>
#include <QRegularExpression>
#include <QSignalBlocker>
#include <QSplitter>
#include <QUrl>
#include <algorithm>

namespace {

constexpr int kMaxHyperlinkTargetChars = 4096;
constexpr int kMaxHyperlinkDisplayChars = 4096;
constexpr int kMaxHyperlinkTooltipChars = 1024;
constexpr int kMaxCommentTextChars = 16384;
constexpr int kMaxCommentAuthorChars = 256;
constexpr int kMaxRows = 1048576;
constexpr int kMaxCols = 16384;
constexpr int kMaxAttachmentPages = 10;

CellAttachments::ExternalUrlOpener &externalOpenerStorage() {
    static CellAttachments::ExternalUrlOpener opener;
    return opener;
}

bool containsC0Control(const QString &text) {
    for (const QChar ch : text) {
        const ushort u = ch.unicode();
        if (u < 0x20 || u == 0x7F) return true;
    }
    return false;
}

bool containsDisallowedCommentControl(const QString &text) {
    for (const QChar ch : text) {
        const ushort u = ch.unicode();
        if (u == 0x09 || u == 0x0A || u == 0x0D) continue;
        if (u < 0x20 || u == 0x7F) return true;
    }
    return false;
}

int parseColumnLetters(const QString &letters) {
    int col = 0;
    for (const QChar ch : letters.toUpper()) {
        if (ch < QLatin1Char('A') || ch > QLatin1Char('Z')) return 0;
        col = col * 26 + (ch.unicode() - 'A' + 1);
        if (col > kMaxCols) return 0;
    }
    return col;
}

bool parseA1CellOrRange(const QString &ref, int &r1, int &c1, int &r2, int &c2) {
    static const QRegularExpression re(
        QStringLiteral("^\\$?([A-Za-z]{1,3})\\$?([1-9][0-9]{0,6})(?::\\$?([A-Za-z]{1,3})\\$?([1-9][0-9]{0,6}))?$"));
    const QRegularExpressionMatch m = re.match(ref);
    if (!m.hasMatch()) return false;
    const int col1 = parseColumnLetters(m.captured(1));
    const int row1 = m.captured(2).toInt();
    const int col2 = m.captured(3).isEmpty() ? col1 : parseColumnLetters(m.captured(3));
    const int row2 = m.captured(4).isEmpty() ? row1 : m.captured(4).toInt();
    if (col1 < 1 || col1 > kMaxCols || col2 < 1 || col2 > kMaxCols) return false;
    if (row1 < 1 || row1 > kMaxRows || row2 < 1 || row2 > kMaxRows) return false;
    r1 = qMin(row1, row2);
    r2 = qMax(row1, row2);
    c1 = qMin(col1, col2);
    c2 = qMax(col1, col2);
    return true;
}

QString extractUriScheme(const QString &target) {
    // Strip leading whitespace only (matching service/datahorizon/attachments.py::_extract_uri_scheme).
    qsizetype i = 0;
    while (i < target.size() && target.at(i).isSpace()) ++i;
    const QString stripped = target.mid(i);

    static const QRegularExpression winDriveRe(QStringLiteral("^[A-Za-z]:[\\\\/]"));
    if (winDriveRe.match(stripped).hasMatch()) return {};

    // Suppress scheme detection ONLY for bare A1 cell/range references (e.g. A1:B5),
    // never for arbitrary strings containing '!' such as javascript:alert(1)!A1 or https://example.com/app#!A1.
    int r1 = 0, c1 = 0, r2 = 0, c2 = 0;
    if (parseA1CellOrRange(stripped, r1, c1, r2, c2)) return {};

    static const QRegularExpression schemeRe(QStringLiteral("^([A-Za-z][A-Za-z0-9+.-]*):"));
    const QRegularExpressionMatch m = schemeRe.match(stripped);
    return m.hasMatch() ? m.captured(1).toLower() : QString();
}

QString defaultCommentAuthor() {
    QString author = qEnvironmentVariable("USER").trimmed();
    if (author.isEmpty()) author = qEnvironmentVariable("USERNAME").trimmed();
    if (author.size() > kMaxCommentAuthorChars) author.truncate(kMaxCommentAuthorChars);
    return author;
}

QString singleLinePreview(const QString &text, int maxChars = 80) {
    QString cleaned = text;
    cleaned.replace(QLatin1Char('\r'), QLatin1Char(' '));
    cleaned.replace(QLatin1Char('\n'), QLatin1Char(' '));
    cleaned = cleaned.simplified();
    if (cleaned.size() > maxChars) {
        cleaned = cleaned.left(maxChars - 1) + QChar(0x2026);
    }
    return cleaned;
}

QString formatCellRef(int row1, int col1) {
    if (row1 < 1 || col1 < 1) return {};
    return SheetModel::columnName(col1) + QString::number(row1);
}

} // namespace

namespace CellAttachments {

QString inferHyperlinkKind(const QString &target) {
    if (target.isEmpty() || target.size() > kMaxHyperlinkTargetChars
        || target.trimmed().isEmpty() || containsC0Control(target)) {
        return {};
    }
    const QString scheme = extractUriScheme(target);
    if (!scheme.isEmpty()) {
        if (scheme == QLatin1String("http") || scheme == QLatin1String("https")) return QStringLiteral("url");
        if (scheme == QLatin1String("mailto")) return QStringLiteral("mailto");
        if (scheme == QLatin1String("file")) return QStringLiteral("file");
        return {}; // Unsafe or unsupported URI scheme
    }
    static const QRegularExpression winDriveRe(QStringLiteral("^[A-Za-z]:[\\\\/]"));
    if (winDriveRe.match(target).hasMatch()
        || target.startsWith(QLatin1String("\\\\"))
        || target.startsWith(QLatin1Char('/'))
        || target.startsWith(QLatin1String("./"))
        || target.startsWith(QLatin1String("../"))
        || target.startsWith(QLatin1String(".\\"))
        || target.startsWith(QLatin1String("..\\"))
        || target.contains(QLatin1Char('/'))
        || target.contains(QLatin1Char('\\'))) {
        return QStringLiteral("file");
    }
    return QStringLiteral("location");
}

HyperlinkValidation validateHyperlink(const QString &targetKind,
                                      const QString &target,
                                      const QString &display,
                                      const QString &tooltip) {
    HyperlinkValidation out;
    if (target.isEmpty() || target.trimmed().isEmpty()) {
        out.message = QCoreApplication::translate("HyperlinkDialog", "Enter a hyperlink target.");
        return out;
    }
    if (target.size() > kMaxHyperlinkTargetChars || containsC0Control(target)) {
        out.message = QCoreApplication::translate(
            "HyperlinkDialog",
            "Target must be at most %1 characters without control characters.").arg(kMaxHyperlinkTargetChars);
        return out;
    }
    if (display.size() > kMaxHyperlinkDisplayChars || containsC0Control(display)) {
        out.message = QCoreApplication::translate(
            "HyperlinkDialog",
            "Display text must be at most %1 characters without control characters.").arg(kMaxHyperlinkDisplayChars);
        return out;
    }
    if (tooltip.size() > kMaxHyperlinkTooltipChars || containsC0Control(tooltip)) {
        out.message = QCoreApplication::translate(
            "HyperlinkDialog",
            "Tooltip must be at most %1 characters without control characters.").arg(kMaxHyperlinkTooltipChars);
        return out;
    }

    const QString scheme = extractUriScheme(target);
    if (!scheme.isEmpty()
        && scheme != QLatin1String("http")
        && scheme != QLatin1String("https")
        && scheme != QLatin1String("mailto")
        && scheme != QLatin1String("file")) {
        out.message = QCoreApplication::translate(
            "HyperlinkDialog",
            "Unsupported or unsafe hyperlink scheme: %1:").arg(scheme);
        return out;
    }

    const QString kind = targetKind.isEmpty() ? inferHyperlinkKind(target) : targetKind;
    if (kind != QLatin1String("url")
        && kind != QLatin1String("mailto")
        && kind != QLatin1String("location")
        && kind != QLatin1String("file")) {
        out.message = QCoreApplication::translate("HyperlinkDialog", "Select a valid link type.");
        return out;
    }

    if (kind == QLatin1String("url")) {
        if (!target.isEmpty() && target.at(0).isSpace()) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Web URL must not start with whitespace.");
            return out;
        }
        if (scheme != QLatin1String("http") && scheme != QLatin1String("https")) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Web URL must start with http:// or https://.");
            return out;
        }
        const QUrl url(target, QUrl::StrictMode);
        const QString host = url.host();
        const QString authority = url.authority(QUrl::FullyEncoded);
        bool hasSpaceInAuthority = false;
        for (const QChar ch : url.authority(QUrl::PrettyDecoded)) {
            if (ch.isSpace()) {
                hasSpaceInAuthority = true;
                break;
            }
        }
        if (!url.isValid() || host.isEmpty() || authority.isEmpty() || hasSpaceInAuthority) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Web URL requires http:// or https:// with a valid host.");
            return out;
        }
    } else if (kind == QLatin1String("mailto")) {
        if (!target.isEmpty() && target.at(0).isSpace()) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Email link must not start with whitespace.");
            return out;
        }
        if (scheme != QLatin1String("mailto")) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Email link must start with mailto:.");
            return out;
        }
        const QString rest = target.mid(7);
        const qsizetype q = rest.indexOf(QLatin1Char('?'));
        const QString addrPart = (q >= 0 ? rest.left(q) : rest).trimmed();
        if (addrPart.isEmpty()) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Email link requires an address after mailto:.");
            return out;
        }
    } else if (kind == QLatin1String("location")) {
        if (target != target.trimmed()) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Sheet location must not have leading or trailing spaces.");
            return out;
        }
        if (!scheme.isEmpty()) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "Sheet location must not use a URI scheme.");
            return out;
        }
    } else if (kind == QLatin1String("file")) {
        if (!scheme.isEmpty() && scheme != QLatin1String("file")) {
            out.message = QCoreApplication::translate("HyperlinkDialog", "File link allows only file://, relative, or UNC paths.");
            return out;
        }
        if (scheme == QLatin1String("file")) {
            if (target.at(0).isSpace()
                || !target.startsWith(QLatin1String("file://"), Qt::CaseInsensitive)
                || target.mid(7).trimmed().isEmpty()) {
                out.message = QCoreApplication::translate("HyperlinkDialog", "file:// link requires a non-empty path.");
                return out;
            }
        }
    }

    out.valid = true;
    out.targetKind = kind;
    return out;
}

ParsedLocation parseInternalLocation(const QString &target) {
    ParsedLocation out;
    const QString trimmed = target.trimmed();
    if (trimmed.isEmpty()) return out;

    QString sheetPart;
    QString refPart = trimmed;

    if (trimmed.startsWith(QLatin1Char('\''))) {
        // Quoted sheet name: 'My ''Sheet'''!A1:B2
        qsizetype pos = 1;
        QString unescaped;
        bool closed = false;
        while (pos < trimmed.size()) {
            const QChar ch = trimmed.at(pos);
            if (ch == QLatin1Char('\'')) {
                if (pos + 1 < trimmed.size() && trimmed.at(pos + 1) == QLatin1Char('\'')) {
                    unescaped.append(QLatin1Char('\''));
                    pos += 2;
                    continue;
                }
                ++pos;
                closed = true;
                break;
            }
            unescaped.append(ch);
            ++pos;
        }
        if (closed && pos < trimmed.size() && trimmed.at(pos) == QLatin1Char('!')) {
            sheetPart = unescaped;
            refPart = trimmed.mid(pos + 1);
        }
    } else {
        const qsizetype bang = trimmed.indexOf(QLatin1Char('!'));
        if (bang > 0) {
            const QString candidateSheet = trimmed.left(bang);
            static const QRegularExpression unquotedSheetRe(QStringLiteral("^[A-Za-z_][A-Za-z0-9_.]*$"));
            if (!unquotedSheetRe.match(candidateSheet).hasMatch()) {
                out.isRange = false;
                out.definedName = trimmed;
                return out;
            }
            sheetPart = candidateSheet;
            refPart = trimmed.mid(bang + 1);
        }
    }

    int r1 = 0, c1 = 0, r2 = 0, c2 = 0;
    if (parseA1CellOrRange(refPart, r1, c1, r2, c2)) {
        out.isRange = true;
        out.sheetName = sheetPart;
        out.r1 = r1;
        out.c1 = c1;
        out.r2 = r2;
        out.c2 = c2;
        return out;
    }

    out.isRange = false;
    out.definedName = trimmed;
    return out;
}

void setExternalUrlOpener(ExternalUrlOpener opener) {
    externalOpenerStorage() = std::move(opener);
}

bool openExternalUrl(const QUrl &url) {
    if (auto &custom = externalOpenerStorage()) {
        return custom(url);
    }
    return QDesktopServices::openUrl(url);
}

bool confirmAndOpenExternalLink(QWidget *parent, const QString &targetKind, const QString &target) {
    const auto check = validateHyperlink(targetKind, target);
    QUrl launchUrl;
    bool schemeOk = false;
    if (check.valid && check.targetKind == QLatin1String("mailto")) {
        launchUrl = QUrl(target, QUrl::TolerantMode);
        schemeOk = launchUrl.isValid() && launchUrl.scheme().compare(QLatin1String("mailto"), Qt::CaseInsensitive) == 0;
    } else if (check.valid && check.targetKind == QLatin1String("url")) {
        launchUrl = QUrl(target, QUrl::StrictMode);
        const QString scheme = launchUrl.scheme().toLower();
        schemeOk = launchUrl.isValid() && (scheme == QLatin1String("http") || scheme == QLatin1String("https"))
                   && !launchUrl.host().isEmpty();
    }
    if (!schemeOk) {
        QMessageBox notice(parent);
        notice.setObjectName(QStringLiteral("hyperlinkInvalidNoticeDialog"));
        notice.setOption(QMessageBox::Option::DontUseNativeDialog, true);
        notice.setIcon(QMessageBox::Warning);
        notice.setWindowTitle(QCoreApplication::translate("HyperlinkSafety", "Invalid External Link"));
        notice.setTextFormat(Qt::PlainText);
        notice.setText(QCoreApplication::translate(
                           "HyperlinkSafety",
                           "This hyperlink cannot be opened because its target is not a valid external link.\n\nTarget:\n%1")
                           .arg(target));
        notice.setStandardButtons(QMessageBox::Ok);
        notice.exec();
        return false;
    }

    QMessageBox box(parent);
    box.setObjectName(QStringLiteral("hyperlinkConfirmDialog"));
    box.setOption(QMessageBox::Option::DontUseNativeDialog, true);
    box.setIcon(QMessageBox::Question);
    box.setWindowTitle(QCoreApplication::translate("HyperlinkSafety", "Open External Link"));
    box.setTextFormat(Qt::PlainText);
    box.setText(QCoreApplication::translate("HyperlinkSafety", "Open external link?\n\n%1").arg(target));
    QPushButton *openBtn = box.addButton(QCoreApplication::translate("HyperlinkSafety", "Open Link"), QMessageBox::AcceptRole);
    openBtn->setObjectName(QStringLiteral("openLinkConfirmButton"));
    openBtn->setAccessibleName(QCoreApplication::translate("HyperlinkSafety", "Open external link"));
    QPushButton *cancelBtn = box.addButton(QMessageBox::Cancel);
    cancelBtn->setObjectName(QStringLiteral("cancelLinkConfirmButton"));
    box.setDefaultButton(cancelBtn);
    box.exec();

    if (box.clickedButton() != openBtn) {
        return false;
    }
    return openExternalUrl(launchUrl);
}

void showFileLinkSafetyNotice(QWidget *parent, const QString &target) {
    QMessageBox box(parent);
    box.setObjectName(QStringLiteral("hyperlinkFileNoticeDialog"));
    box.setOption(QMessageBox::Option::DontUseNativeDialog, true);
    box.setIcon(QMessageBox::Information);
    box.setWindowTitle(QCoreApplication::translate("HyperlinkSafety", "Local File Link Not Opened"));
    box.setTextFormat(Qt::PlainText);
    box.setText(QCoreApplication::translate(
                    "HyperlinkSafety",
                    "Local file and network (UNC) paths are stored for workbook fidelity, "
                    "but DataHorizon does not open them automatically for safety.\n\nStored target:\n%1")
                    .arg(target));
    box.setStandardButtons(QMessageBox::Ok);
    box.exec();
}

} // namespace CellAttachments

// ---------------------------------------------------------------------------
// HyperlinkDialog
// ---------------------------------------------------------------------------

HyperlinkDialog::HyperlinkDialog(const QString &cellAddress,
                                 const QJsonObject &existing,
                                 bool cellIsBlank,
                                 QWidget *parent)
    : QDialog(parent),
      m_editingExisting(!existing.isEmpty()),
      m_cellIsBlank(cellIsBlank) {
    setObjectName(QStringLiteral("hyperlinkDialog"));
    setWindowTitle(m_editingExisting
                       ? tr("Edit Hyperlink (%1)").arg(cellAddress)
                       : tr("Insert Hyperlink (%1)").arg(cellAddress));
    setAccessibleName(tr("Hyperlink settings"));
    setMinimumWidth(440);

    auto *root = new QVBoxLayout(this);
    auto *form = new QFormLayout;

    m_kind = new QComboBox(this);
    m_kind->setObjectName(QStringLiteral("hyperlinkKindCombo"));
    m_kind->setAccessibleName(tr("Link type"));
    m_kind->addItem(tr("Web URL"), QStringLiteral("url"));
    m_kind->addItem(tr("Email"), QStringLiteral("mailto"));
    m_kind->addItem(tr("Sheet Location"), QStringLiteral("location"));
    m_kind->addItem(tr("File Path"), QStringLiteral("file"));
    form->addRow(tr("Link &type:"), m_kind);

    m_target = new QLineEdit(this);
    m_target->setObjectName(QStringLiteral("hyperlinkTargetEdit"));
    m_target->setAccessibleName(tr("Link target"));
    m_target->setMaxLength(kMaxHyperlinkTargetChars);
    form->addRow(tr("&Target:"), m_target);

    m_validationLabel = new QLabel(this);
    m_validationLabel->setObjectName(QStringLiteral("hyperlinkValidationLabel"));
    m_validationLabel->setAccessibleName(tr("Target validation status"));
    m_validationLabel->setTextFormat(Qt::PlainText);
    m_validationLabel->setWordWrap(true);
    form->addRow(QString(), m_validationLabel);

    m_tooltip = new QLineEdit(this);
    m_tooltip->setObjectName(QStringLiteral("hyperlinkTooltipEdit"));
    m_tooltip->setAccessibleName(tr("Link tooltip"));
    m_tooltip->setMaxLength(kMaxHyperlinkTooltipChars);
    m_tooltip->setPlaceholderText(tr("Optional hover tooltip"));
    form->addRow(tr("Toolti&p:"), m_tooltip);

    m_display = new QLineEdit(this);
    m_display->setObjectName(QStringLiteral("hyperlinkDisplayEdit"));
    m_display->setAccessibleName(tr("Link display text"));
    m_display->setMaxLength(kMaxHyperlinkDisplayChars);
    m_display->setPlaceholderText(tr("Optional link display label"));
    form->addRow(tr("&Display text:"), m_display);

    m_writeDisplay = new QCheckBox(tr("Write display text into blank cell"), this);
    m_writeDisplay->setObjectName(QStringLiteral("hyperlinkWriteDisplayCheck"));
    m_writeDisplay->setAccessibleName(tr("Write display text into blank cell"));
    m_writeDisplay->setEnabled(m_cellIsBlank);
    m_writeDisplay->setChecked(m_cellIsBlank && !m_editingExisting);
    form->addRow(QString(), m_writeDisplay);

    root->addLayout(form);

    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, this);
    m_ok = buttons->button(QDialogButtonBox::Ok);
    if (m_ok) {
        m_ok->setObjectName(QStringLiteral("hyperlinkOkButton"));
        m_ok->setText(m_editingExisting ? tr("Save") : tr("Insert"));
    }
    if (m_editingExisting) {
        m_remove = buttons->addButton(tr("Remove Link"), QDialogButtonBox::DestructiveRole);
        m_remove->setObjectName(QStringLiteral("hyperlinkRemoveButton"));
        m_remove->setAccessibleName(tr("Remove hyperlink from cell"));
        connect(m_remove, &QPushButton::clicked, this, [this] {
            m_removeRequested = true;
            accept();
        });
    }
    connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
    connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
    root->addWidget(buttons);

    if (m_editingExisting) {
        const QString existingKind = existing.value(QStringLiteral("target_kind")).toString();
        const int kindIdx = m_kind->findData(existingKind);
        if (kindIdx >= 0) m_kind->setCurrentIndex(kindIdx);
        m_target->setText(existing.value(QStringLiteral("target")).toString());
        m_tooltip->setText(existing.value(QStringLiteral("tooltip")).toString());
        m_display->setText(existing.value(QStringLiteral("display")).toString());
    }

    connect(m_kind, &QComboBox::currentIndexChanged, this, [this](int) {
        updateTargetPlaceholder();
        updateValidation();
    });
    connect(m_target, &QLineEdit::textChanged, this, &HyperlinkDialog::updateValidation);
    connect(m_tooltip, &QLineEdit::textChanged, this, &HyperlinkDialog::updateValidation);
    connect(m_display, &QLineEdit::textChanged, this, &HyperlinkDialog::updateValidation);

    updateTargetPlaceholder();
    updateValidation();
    m_target->setFocus();
}

QString HyperlinkDialog::targetKind() const {
    return m_kind ? m_kind->currentData().toString() : QStringLiteral("url");
}

QString HyperlinkDialog::target() const {
    return m_target ? m_target->text() : QString();
}

QString HyperlinkDialog::tooltip() const {
    return m_tooltip ? m_tooltip->text() : QString();
}

QString HyperlinkDialog::displayText() const {
    return m_display ? m_display->text() : QString();
}

bool HyperlinkDialog::writeDisplayIfBlank() const {
    return m_writeDisplay && m_writeDisplay->isEnabled() && m_writeDisplay->isChecked();
}

QJsonObject HyperlinkDialog::savePayload(const QString &sheet, int row1, int col1) const {
    if (m_removeRequested) {
        return QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_delete")},
            {QStringLiteral("sheet"), sheet},
            {QStringLiteral("row"), row1},
            {QStringLiteral("col"), col1},
        };
    }
    QJsonObject op{
        {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
        {QStringLiteral("sheet"), sheet},
        {QStringLiteral("row"), row1},
        {QStringLiteral("col"), col1},
        {QStringLiteral("target"), target()},
        {QStringLiteral("target_kind"), targetKind()},
    };
    const QString disp = displayText();
    if (!disp.isEmpty()) op.insert(QStringLiteral("display"), disp);
    const QString tip = tooltip();
    if (!tip.isEmpty()) op.insert(QStringLiteral("tooltip"), tip);
    if (writeDisplayIfBlank()) {
        op.insert(QStringLiteral("write_display_if_blank"), true);
    }
    return op;
}

void HyperlinkDialog::updateTargetPlaceholder() {
    if (!m_target) return;
    const QString kind = targetKind();
    if (kind == QLatin1String("url")) {
        m_target->setPlaceholderText(QStringLiteral("https://example.com/"));
    } else if (kind == QLatin1String("mailto")) {
        m_target->setPlaceholderText(QStringLiteral("mailto:name@example.com"));
    } else if (kind == QLatin1String("location")) {
        m_target->setPlaceholderText(QStringLiteral("Sheet2!A1 or DefinedName"));
    } else {
        m_target->setPlaceholderText(tr("file:///path/to/file or \\\\server\\share (stored only)"));
    }
}

void HyperlinkDialog::updateValidation() {
    const auto res = CellAttachments::validateHyperlink(targetKind(), target(), displayText(), tooltip());
    if (m_ok) m_ok->setEnabled(res.valid);
    if (!m_validationLabel) return;
    if (res.valid) {
        if (targetKind() == QLatin1String("file")) {
            m_validationLabel->setText(tr("Stored for workbook fidelity; local and network paths are never opened automatically."));
            m_validationLabel->setStyleSheet(QString());
        } else {
            m_validationLabel->clear();
            m_validationLabel->setStyleSheet(QString());
        }
    } else {
        m_validationLabel->setText(res.message);
        const bool dark = palette().color(QPalette::Window).lightness() < 128;
        m_validationLabel->setStyleSheet(
            QStringLiteral("color: %1;").arg(dark ? QStringLiteral("#F87171") : QStringLiteral("#B3261E")));
    }
}

// ---------------------------------------------------------------------------
// CommentsPanel
// ---------------------------------------------------------------------------

CommentsPanel::CommentsPanel(RestClient *client, QWidget *parent)
    : QDockWidget(tr("Comments"), parent), m_client(client) {
    setObjectName(QStringLiteral("commentsDock"));
    setAccessibleName(tr("Comments panel"));
    setAllowedAreas(Qt::LeftDockWidgetArea | Qt::RightDockWidgetArea);
    toggleViewAction()->setObjectName(QStringLiteral("commentsDockToggleAction"));

    auto *body = new QWidget(this);
    body->setObjectName(QStringLiteral("commentsPanelBody"));
    auto *root = new QVBoxLayout(body);
    root->setContentsMargins(8, 8, 8, 8);
    root->setSpacing(6);

    // Top filter row
    auto *topRow = new QHBoxLayout;
    m_showResolved = new QCheckBox(tr("Show resolved"), body);
    m_showResolved->setObjectName(QStringLiteral("commentsShowResolvedCheck"));
    m_showResolved->setAccessibleName(tr("Show resolved comments"));
    m_showResolved->setChecked(true);
    topRow->addWidget(m_showResolved);
    topRow->addStretch(1);
    m_countLabel = new QLabel(tr("0 comments"), body);
    m_countLabel->setObjectName(QStringLiteral("commentsCountLabel"));
    m_countLabel->setTextFormat(Qt::PlainText);
    topRow->addWidget(m_countLabel);
    root->addLayout(topRow);

    auto *splitter = new QSplitter(Qt::Vertical, body);
    splitter->setChildrenCollapsible(false);

    // Top section: sheet comments list
    m_list = new QTreeWidget(splitter);
    m_list->setObjectName(QStringLiteral("commentsTree"));
    m_list->setAccessibleName(tr("Active sheet comments"));
    m_list->setColumnCount(4);
    m_list->setHeaderLabels({tr("Cell"), tr("Author"), tr("Comment"), tr("Status")});
    m_list->setRootIsDecorated(false);
    m_list->setUniformRowHeights(true);
    m_list->setAlternatingRowColors(true);
    m_list->setSelectionMode(QAbstractItemView::SingleSelection);
    m_list->header()->setStretchLastSection(false);
    m_list->header()->setSectionResizeMode(0, QHeaderView::ResizeToContents);
    m_list->header()->setSectionResizeMode(1, QHeaderView::Interactive);
    m_list->header()->setSectionResizeMode(2, QHeaderView::Stretch);
    m_list->header()->setSectionResizeMode(3, QHeaderView::ResizeToContents);
    splitter->addWidget(m_list);

    // Bottom section: active cell thread & composer
    auto *detailPane = new QWidget(splitter);
    auto *detailLayout = new QVBoxLayout(detailPane);
    detailLayout->setContentsMargins(0, 4, 0, 0);
    detailLayout->setSpacing(6);

    auto *cellHeaderRow = new QHBoxLayout;
    m_cellHeader = new QLabel(tr("Cell A1"), detailPane);
    m_cellHeader->setObjectName(QStringLiteral("commentsCellHeader"));
    m_cellHeader->setTextFormat(Qt::PlainText);
    QFont hdrFont = m_cellHeader->font();
    hdrFont.setBold(true);
    m_cellHeader->setFont(hdrFont);
    cellHeaderRow->addWidget(m_cellHeader, 1);

    m_resolveButton = new QPushButton(tr("Resolve"), detailPane);
    m_resolveButton->setObjectName(QStringLiteral("commentResolveButton"));
    m_resolveButton->setAccessibleName(tr("Resolve or reopen comment thread"));
    cellHeaderRow->addWidget(m_resolveButton);

    m_deleteThreadButton = new QPushButton(tr("Delete Thread"), detailPane);
    m_deleteThreadButton->setObjectName(QStringLiteral("commentDeleteThreadButton"));
    m_deleteThreadButton->setAccessibleName(tr("Delete entire comment thread"));
    cellHeaderRow->addWidget(m_deleteThreadButton);
    detailLayout->addLayout(cellHeaderRow);

    m_threadScroll = new QScrollArea(detailPane);
    m_threadScroll->setObjectName(QStringLiteral("commentThreadScroll"));
    m_threadScroll->setWidgetResizable(true);
    m_threadScroll->setFrameShape(QFrame::StyledPanel);
    m_threadContainer = new QWidget(m_threadScroll);
    m_threadContainer->setObjectName(QStringLiteral("commentThreadContainer"));
    m_threadLayout = new QVBoxLayout(m_threadContainer);
    m_threadLayout->setContentsMargins(6, 6, 6, 6);
    m_threadLayout->setSpacing(6);
    m_threadLayout->addStretch(1);
    m_threadScroll->setWidget(m_threadContainer);
    detailLayout->addWidget(m_threadScroll, 1);

    // Composer
    auto *authorRow = new QHBoxLayout;
    auto *authorLabel = new QLabel(tr("Author:"), detailPane);
    m_authorEdit = new QLineEdit(defaultCommentAuthor(), detailPane);
    m_authorEdit->setObjectName(QStringLiteral("commentAuthorEdit"));
    m_authorEdit->setAccessibleName(tr("Comment author name"));
    m_authorEdit->setMaxLength(kMaxCommentAuthorChars);
    m_authorEdit->setPlaceholderText(tr("Optional author name"));
    authorLabel->setBuddy(m_authorEdit);
    authorRow->addWidget(authorLabel);
    authorRow->addWidget(m_authorEdit, 1);
    detailLayout->addLayout(authorRow);

    m_composer = new QPlainTextEdit(detailPane);
    m_composer->setObjectName(QStringLiteral("commentComposerEdit"));
    m_composer->setAccessibleName(tr("Comment text composer"));
    m_composer->setPlaceholderText(tr("Add a comment… (Ctrl+Enter / Cmd+Enter to submit)"));
    m_composer->setMaximumHeight(76);
    m_composer->installEventFilter(this);
    detailLayout->addWidget(m_composer);

    auto *submitRow = new QHBoxLayout;
    submitRow->addStretch(1);
    m_submitButton = new QPushButton(tr("Add Comment"), detailPane);
    m_submitButton->setObjectName(QStringLiteral("commentSubmitButton"));
    m_submitButton->setAccessibleName(tr("Submit comment or reply"));
    submitRow->addWidget(m_submitButton);
    detailLayout->addLayout(submitRow);

    m_statusLabel = new QLabel(detailPane);
    m_statusLabel->setObjectName(QStringLiteral("commentsStatusLabel"));
    m_statusLabel->setTextFormat(Qt::PlainText);
    m_statusLabel->setWordWrap(true);
    m_statusLabel->hide();
    detailLayout->addWidget(m_statusLabel);

    splitter->addWidget(detailPane);
    splitter->setStretchFactor(0, 2);
    splitter->setStretchFactor(1, 3);
    root->addWidget(splitter, 1);

    setWidget(body);
    setMinimumWidth(300);

    connect(m_showResolved, &QCheckBox::toggled, this, [this](bool) { rebuildList(); });
    connect(m_list, &QTreeWidget::itemClicked, this, [this](QTreeWidgetItem *item, int) {
        if (!item || m_syncingListSelection) return;
        const int r = item->data(0, Qt::UserRole).toInt();
        const int c = item->data(0, Qt::UserRole + 1).toInt();
        if (r >= 1 && c >= 1) {
            m_activeRow = r;
            m_activeCol = c;
            m_editingEntryId.clear();
            rebuildThreadView();
            emit navigateToCell(r, c);
        }
    });
    connect(m_list, &QTreeWidget::itemActivated, this, [this](QTreeWidgetItem *item, int) {
        if (!item || m_syncingListSelection) return;
        const int r = item->data(0, Qt::UserRole).toInt();
        const int c = item->data(0, Qt::UserRole + 1).toInt();
        if (r >= 1 && c >= 1) {
            m_activeRow = r;
            m_activeCol = c;
            m_editingEntryId.clear();
            rebuildThreadView();
            emit navigateToCell(r, c);
        }
    });
    connect(m_resolveButton, &QPushButton::clicked, this, &CommentsPanel::toggleResolveActive);
    connect(m_deleteThreadButton, &QPushButton::clicked, this, &CommentsPanel::deleteActiveThread);
    connect(m_submitButton, &QPushButton::clicked, this, &CommentsPanel::submitComposer);
    connect(m_composer, &QPlainTextEdit::textChanged, this, &CommentsPanel::updateWriteControls);
    connect(this, &QDockWidget::visibilityChanged, this, [this](bool visible) {
        if (visible && !m_workbook.isEmpty() && !m_sheet.isEmpty() && !m_loadedForBinding && !m_loading) {
            refresh();
        }
    });

    if (m_client) {
        connect(m_client, &RestClient::configured, this, &CommentsPanel::clear);
    }

    rebuildList();
    rebuildThreadView();
    updateWriteControls();
}

void CommentsPanel::bind(const QString &workbookId,
                         const QString &sheetId,
                         const QString &sheetName,
                         const QString &state,
                         bool readonly) {
    const bool sameTarget = (m_workbook == workbookId && m_sheet == sheetId);
    const bool sameSnapshot = sameTarget && m_state == state && m_readonly == readonly && (m_loadedForBinding || m_loading);
    m_sheetName = sheetName;
    if (sameSnapshot) {
        updateWriteControls();
        return;
    }

    ++m_generation;
    m_loading = false;
    m_loadedForBinding = false;
    m_truncated = false;
    m_workbook = workbookId;
    m_sheet = sheetId;
    m_state = state;
    m_readonly = readonly;
    m_editingEntryId.clear();

    if (!sameTarget) {
        m_orderedThreads.clear();
        m_threads.clear();
        m_statusLabel->clear();
        m_statusLabel->hide();
        rebuildList();
        rebuildThreadView();
    }
    updateWriteControls();

    if (!m_workbook.isEmpty() && !m_sheet.isEmpty() && isVisible()) {
        refresh();
    }
}

void CommentsPanel::clear() {
    ++m_generation;
    m_loading = false;
    m_loadedForBinding = false;
    m_truncated = false;
    m_workbook.clear();
    m_sheet.clear();
    m_sheetName.clear();
    m_state.clear();
    m_readonly = true;
    m_editingEntryId.clear();
    m_orderedThreads.clear();
    m_threads.clear();
    m_statusLabel->clear();
    m_statusLabel->hide();
    rebuildList();
    rebuildThreadView();
    updateWriteControls();
}

void CommentsPanel::setBusy(bool busy) {
    if (m_busy == busy) return;
    m_busy = busy;
    updateWriteControls();
}

void CommentsPanel::setActiveCell(int row1, int col1) {
    if (row1 < 1 || col1 < 1) return;
    const bool changed = (m_activeRow != row1 || m_activeCol != col1);
    m_activeRow = row1;
    m_activeCol = col1;
    if (changed) m_editingEntryId.clear();

    // Sync highlight in tree without triggering navigateToCell back to grid
    m_syncingListSelection = true;
    QTreeWidgetItem *match = nullptr;
    for (int i = 0; i < m_list->topLevelItemCount(); ++i) {
        auto *item = m_list->topLevelItem(i);
        if (item->data(0, Qt::UserRole).toInt() == row1 && item->data(0, Qt::UserRole + 1).toInt() == col1) {
            match = item;
            break;
        }
    }
    if (match) {
        m_list->setCurrentItem(match);
    } else {
        m_list->clearSelection();
    }
    m_syncingListSelection = false;

    rebuildThreadView();
    updateWriteControls();

    if (m_truncated && m_loadedForBinding && !m_threads.contains(cellKey(row1, col1))
        && m_client && !m_workbook.isEmpty() && !m_sheet.isEmpty() && !m_state.isEmpty()) {
        fetchSingleActiveCell(m_generation, m_client->generation(), m_workbook, m_sheet, m_state, row1, col1);
    }
}

void CommentsPanel::refresh() {
    if (!m_client || m_workbook.isEmpty() || m_sheet.isEmpty() || m_state.isEmpty()) return;
    ++m_generation;
    m_loading = true;
    m_loadedForBinding = false;
    m_truncated = false;
    m_statusLabel->clear();
    m_statusLabel->hide();
    fetchPage(m_generation, m_client->generation(), m_workbook, m_sheet, m_state, QJsonObject{}, {}, 0);
}

void CommentsPanel::focusComposer() {
    if (m_composer && m_composer->isEnabled()) {
        m_composer->setFocus(Qt::OtherFocusReason);
    }
}

void CommentsPanel::clearComposer() {
    if (m_composer) m_composer->clear();
}

QJsonObject CommentsPanel::activeThread() const {
    return m_threads.value(cellKey(m_activeRow, m_activeCol));
}

bool CommentsPanel::eventFilter(QObject *watched, QEvent *event) {
    if (watched == m_composer && event->type() == QEvent::KeyPress) {
        const auto *key = static_cast<QKeyEvent *>(event);
        if ((key->key() == Qt::Key_Return || key->key() == Qt::Key_Enter)
            && key->modifiers().testFlag(Qt::ControlModifier)) {
            submitComposer();
            return true;
        }
    }
    return QDockWidget::eventFilter(watched, event);
}

void CommentsPanel::fetchPage(quint64 generation,
                              quint64 clientGeneration,
                              const QString &workbook,
                              const QString &sheet,
                              const QString &state,
                              const QJsonObject &afterCursor,
                              QList<ThreadRecord> accumulated,
                              int pageCount) {
    if (!m_client) return;
    QJsonObject body{
        {QStringLiteral("expected_state"), state},
        {QStringLiteral("sheet"), sheet},
        {QStringLiteral("kind"), QStringLiteral("comment")},
        {QStringLiteral("limit"), 1000},
    };
    if (!afterCursor.isEmpty()) {
        body.insert(QStringLiteral("after"), afterCursor);
    }
    QPointer<CommentsPanel> self(this);
    m_client->request(
        QStringLiteral("/v1/workbooks/") + workbook + QStringLiteral("/attachments"),
        body,
        [self, generation, clientGeneration, workbook, sheet, state, accumulated = std::move(accumulated), pageCount](
            QJsonObject result, QString error) mutable {
            if (!self) return;
            if (generation != self->m_generation
                || workbook != self->m_workbook
                || sheet != self->m_sheet
                || state != self->m_state
                || !self->m_client
                || clientGeneration != self->m_client->generation()) {
                return;
            }
            if (!error.isEmpty()) {
                self->m_loading = false;
                const QString code = result.value(QStringLiteral("code")).toString();
                if (code == QLatin1String("STALE_STATE")) {
                    emit self->staleState();
                    return;
                }
                self->m_statusLabel->setText(error);
                self->m_statusLabel->show();
                return;
            }
            if (result.value(QStringLiteral("state")).toString() != state) {
                self->m_loading = false;
                emit self->staleState();
                return;
            }
            const QJsonArray items = result.value(QStringLiteral("items")).toArray();
            for (const QJsonValue &val : items) {
                const QJsonObject obj = val.toObject();
                const int r = obj.value(QStringLiteral("row")).toInt();
                const int c = obj.value(QStringLiteral("col")).toInt();
                if (r >= 1 && c >= 1) {
                    accumulated.append(ThreadRecord{r, c, obj.value(QStringLiteral("payload")).toObject()});
                }
            }
            const bool hasMore = result.value(QStringLiteral("has_more")).toBool();
            const QJsonObject nextCursor = result.value(QStringLiteral("next_cursor")).toObject();
            if (hasMore && !nextCursor.isEmpty() && pageCount + 1 < kMaxAttachmentPages) {
                self->fetchPage(generation, clientGeneration, workbook, sheet, state,
                                nextCursor, std::move(accumulated), pageCount + 1);
                return;
            }
            self->m_loading = false;
            self->m_loadedForBinding = true;
            self->m_truncated = hasMore;
            self->m_orderedThreads = std::move(accumulated);
            self->m_threads.clear();
            for (const ThreadRecord &rec : self->m_orderedThreads) {
                self->m_threads.insert(cellKey(rec.row, rec.col), rec.payload);
            }
            if (hasMore) {
                self->m_statusLabel->setText(tr("Showing first %1 comments on this sheet.").arg(self->m_orderedThreads.size()));
                self->m_statusLabel->show();
                if (!self->m_threads.contains(cellKey(self->m_activeRow, self->m_activeCol))) {
                    self->fetchSingleActiveCell(generation, clientGeneration, workbook, sheet, state,
                                                self->m_activeRow, self->m_activeCol);
                }
            } else {
                self->m_statusLabel->clear();
                self->m_statusLabel->hide();
            }
            self->rebuildList();
            self->rebuildThreadView();
            self->updateWriteControls();
            emit self->commentsLoaded();
        });
}

void CommentsPanel::fetchSingleActiveCell(quint64 generation,
                                          quint64 clientGeneration,
                                          const QString &workbook,
                                          const QString &sheet,
                                          const QString &state,
                                          int row1,
                                          int col1) {
    if (!m_client || row1 < 1 || col1 < 1) return;
    QJsonObject body{
        {QStringLiteral("expected_state"), state},
        {QStringLiteral("sheet"), sheet},
        {QStringLiteral("kind"), QStringLiteral("comment")},
        {QStringLiteral("r1"), row1},
        {QStringLiteral("c1"), col1},
        {QStringLiteral("r2"), row1},
        {QStringLiteral("c2"), col1},
        {QStringLiteral("limit"), 1},
    };
    QPointer<CommentsPanel> self(this);
    m_client->request(
        QStringLiteral("/v1/workbooks/") + workbook + QStringLiteral("/attachments"),
        body,
        [self, generation, clientGeneration, workbook, sheet, state, row1, col1](QJsonObject result, QString error) {
            if (!self) return;
            if (generation != self->m_generation
                || workbook != self->m_workbook
                || sheet != self->m_sheet
                || state != self->m_state
                || !self->m_client
                || clientGeneration != self->m_client->generation()) {
                return;
            }
            if (!error.isEmpty() || result.value(QStringLiteral("state")).toString() != state) return;
            const QJsonArray items = result.value(QStringLiteral("items")).toArray();
            if (items.isEmpty()) return;
            const QJsonObject payload = items.first().toObject().value(QStringLiteral("payload")).toObject();
            if (payload.isEmpty()) return;
            self->m_threads.insert(cellKey(row1, col1), payload);
            if (self->m_activeRow == row1 && self->m_activeCol == col1) {
                self->rebuildThreadView();
                self->updateWriteControls();
            }
        });
}

void CommentsPanel::rebuildList() {
    m_syncingListSelection = true;
    m_list->clear();
    const bool showResolved = m_showResolved && m_showResolved->isChecked();
    int shown = 0;
    QTreeWidgetItem *activeMatch = nullptr;

    for (const ThreadRecord &rec : m_orderedThreads) {
        const bool resolved = rec.payload.value(QStringLiteral("resolved")).toBool(false);
        if (resolved && !showResolved) continue;

        const QJsonArray entries = rec.payload.value(QStringLiteral("entries")).toArray();
        const QJsonObject first = entries.isEmpty() ? QJsonObject{} : entries.first().toObject();
        const QString author = first.value(QStringLiteral("author")).toString();
        const QString text = first.value(QStringLiteral("text")).toString();
        QString preview = singleLinePreview(text, 72);
        if (entries.size() > 1) {
            preview += tr(" (+%1)").arg(entries.size() - 1);
        }

        auto *item = new QTreeWidgetItem(m_list);
        item->setText(0, formatCellRef(rec.row, rec.col));
        item->setText(1, author.isEmpty() ? tr("Anonymous") : author);
        item->setText(2, preview);
        item->setText(3, resolved ? tr("Resolved") : tr("Open"));
        item->setData(0, Qt::UserRole, rec.row);
        item->setData(0, Qt::UserRole + 1, rec.col);
        if (rec.row == m_activeRow && rec.col == m_activeCol) {
            activeMatch = item;
        }
        ++shown;
    }

    if (activeMatch) {
        m_list->setCurrentItem(activeMatch);
    }
    m_syncingListSelection = false;

    if (m_countLabel) {
        if (shown == m_orderedThreads.size()) {
            m_countLabel->setText(shown == 1 ? tr("1 comment") : tr("%1 comments").arg(shown));
        } else {
            m_countLabel->setText(tr("%1 of %2 comments").arg(shown).arg(m_orderedThreads.size()));
        }
    }
}

void CommentsPanel::rebuildThreadView() {
    while (QLayoutItem *child = m_threadLayout->takeAt(0)) {
        if (QWidget *w = child->widget()) {
            w->hide();
            w->setParent(nullptr);
            w->deleteLater();
        }
        delete child;
    }

    const QString ref = formatCellRef(m_activeRow, m_activeCol);
    const QJsonObject thread = activeThread();
    const bool hasThread = !thread.isEmpty();
    const bool resolved = hasThread && thread.value(QStringLiteral("resolved")).toBool(false);

    if (m_cellHeader) {
        if (hasThread && resolved) {
            m_cellHeader->setText(tr("Cell %1 • Resolved").arg(ref));
        } else {
            m_cellHeader->setText(tr("Cell %1").arg(ref));
        }
    }

    if (m_resolveButton) {
        m_resolveButton->setText(resolved ? tr("Reopen") : tr("Resolve"));
        m_resolveButton->setVisible(hasThread);
    }
    if (m_deleteThreadButton) {
        m_deleteThreadButton->setVisible(hasThread);
    }
    if (m_submitButton) {
        m_submitButton->setText(hasThread ? tr("Reply") : tr("Add Comment"));
    }
    if (m_composer) {
        m_composer->setPlaceholderText(
            hasThread
                ? tr("Write a reply… (Ctrl+Enter / Cmd+Enter to submit)")
                : tr("Add a comment… (Ctrl+Enter / Cmd+Enter to submit)"));
    }

    const bool writable = canWrite();
    if (!hasThread) {
        auto *empty = new QLabel(tr("No comments on %1.").arg(ref), m_threadContainer);
        empty->setObjectName(QStringLiteral("commentsEmptyThreadLabel"));
        empty->setTextFormat(Qt::PlainText);
        empty->setWordWrap(true);
        m_threadLayout->addWidget(empty);
    } else {
        const QJsonArray entries = thread.value(QStringLiteral("entries")).toArray();
        for (const QJsonValue &val : entries) {
            const QJsonObject entry = val.toObject();
            const QString id = entry.value(QStringLiteral("id")).toString();
            const QString author = entry.value(QStringLiteral("author")).toString();
            const QString createdAt = entry.value(QStringLiteral("created_at")).toString();
            const QString updatedAt = entry.value(QStringLiteral("updated_at")).toString();
            const QString text = entry.value(QStringLiteral("text")).toString();

            auto *card = new QFrame(m_threadContainer);
            card->setObjectName(QStringLiteral("commentEntry_") + id);
            card->setFrameShape(QFrame::StyledPanel);
            auto *cardLayout = new QVBoxLayout(card);
            cardLayout->setContentsMargins(6, 6, 6, 6);
            cardLayout->setSpacing(4);

            auto *metaRow = new QHBoxLayout;
            QString metaText = author.isEmpty() ? tr("Anonymous") : author;
            if (!createdAt.isEmpty()) {
                metaText += QStringLiteral(" • ") + createdAt;
            }
            if (!updatedAt.isEmpty()) {
                metaText += tr(" (edited)");
            }
            auto *metaLabel = new QLabel(metaText, card);
            metaLabel->setTextFormat(Qt::PlainText);
            metaLabel->setWordWrap(true);
            QFont mf = metaLabel->font();
            mf.setBold(true);
            metaLabel->setFont(mf);
            metaRow->addWidget(metaLabel, 1);

            auto *editBtn = new QPushButton(tr("Edit"), card);
            editBtn->setObjectName(QStringLiteral("commentEntryEdit_") + id);
            editBtn->setAccessibleName(tr("Edit comment entry"));
            editBtn->setEnabled(writable);
            connect(editBtn, &QPushButton::clicked, this, [this, id] {
                if (!canWrite()) return;
                m_editingEntryId = id;
                rebuildThreadView();
            });
            metaRow->addWidget(editBtn);

            auto *delBtn = new QPushButton(tr("Delete"), card);
            delBtn->setObjectName(QStringLiteral("commentEntryDelete_") + id);
            delBtn->setAccessibleName(tr("Delete comment entry"));
            delBtn->setEnabled(writable);
            connect(delBtn, &QPushButton::clicked, this, [this, id] {
                if (!canWrite()) return;
                emit operationRequested(QJsonObject{
                    {QStringLiteral("action"), QStringLiteral("comment_delete")},
                    {QStringLiteral("sheet"), m_sheet},
                    {QStringLiteral("row"), m_activeRow},
                    {QStringLiteral("col"), m_activeCol},
                    {QStringLiteral("entry_id"), id},
                });
            });
            metaRow->addWidget(delBtn);
            cardLayout->addLayout(metaRow);

            if (m_editingEntryId == id && writable) {
                auto *editor = new QPlainTextEdit(text, card);
                editor->setObjectName(QStringLiteral("commentEditText_") + id);
                editor->setAccessibleName(tr("Edit comment text"));
                editor->setMaximumHeight(80);
                cardLayout->addWidget(editor);

                auto *editActions = new QHBoxLayout;
                editActions->addStretch(1);
                auto *cancelBtn = new QPushButton(tr("Cancel"), card);
                cancelBtn->setObjectName(QStringLiteral("commentEditCancel_") + id);
                connect(cancelBtn, &QPushButton::clicked, this, [this] {
                    m_editingEntryId.clear();
                    rebuildThreadView();
                });
                auto *saveBtn = new QPushButton(tr("Save"), card);
                saveBtn->setObjectName(QStringLiteral("commentEditSave_") + id);
                connect(saveBtn, &QPushButton::clicked, this, [this, id, editor] {
                    if (!canWrite()) return;
                    const QString updated = editor->toPlainText();
                    if (updated.size() > kMaxCommentTextChars || containsDisallowedCommentControl(updated)) {
                        m_statusLabel->setText(tr("Comment text exceeds limit or contains invalid control characters."));
                        m_statusLabel->show();
                        return;
                    }
                    emit operationRequested(QJsonObject{
                        {QStringLiteral("action"), QStringLiteral("comment_edit")},
                        {QStringLiteral("sheet"), m_sheet},
                        {QStringLiteral("row"), m_activeRow},
                        {QStringLiteral("col"), m_activeCol},
                        {QStringLiteral("entry_id"), id},
                        {QStringLiteral("text"), updated},
                    });
                });
                editActions->addWidget(cancelBtn);
                editActions->addWidget(saveBtn);
                cardLayout->addLayout(editActions);
            } else {
                auto *bodyLabel = new QLabel(text, card);
                bodyLabel->setObjectName(QStringLiteral("commentEntryText_") + id);
                bodyLabel->setTextFormat(Qt::PlainText);
                bodyLabel->setWordWrap(true);
                bodyLabel->setTextInteractionFlags(Qt::TextSelectableByMouse);
                cardLayout->addWidget(bodyLabel);
            }

            m_threadLayout->addWidget(card);
        }
    }

    m_threadLayout->addStretch(1);
}

bool CommentsPanel::canWrite() const {
    return !m_workbook.isEmpty() && !m_sheet.isEmpty() && !m_readonly && !m_busy;
}

void CommentsPanel::updateWriteControls() {
    const bool writable = canWrite();
    const bool hasThread = !activeThread().isEmpty();

    if (m_resolveButton) m_resolveButton->setEnabled(writable && hasThread);
    if (m_deleteThreadButton) m_deleteThreadButton->setEnabled(writable && hasThread);
    if (m_authorEdit) m_authorEdit->setEnabled(writable);
    if (m_composer) m_composer->setEnabled(writable);
    if (m_submitButton) {
        const bool hasText = m_composer && !m_composer->toPlainText().trimmed().isEmpty();
        m_submitButton->setEnabled(writable && hasText);
    }

    // Update per-entry buttons in the current thread view
    if (m_threadContainer) {
        const auto buttons = m_threadContainer->findChildren<QPushButton *>();
        for (QPushButton *btn : buttons) {
            btn->setEnabled(writable);
        }
    }
}

void CommentsPanel::submitComposer() {
    if (!canWrite() || !m_composer) return;
    const QString text = m_composer->toPlainText();
    if (text.trimmed().isEmpty()) return;
    if (text.size() > kMaxCommentTextChars || containsDisallowedCommentControl(text)) {
        m_statusLabel->setText(tr("Comment text exceeds limit or contains invalid control characters."));
        m_statusLabel->show();
        return;
    }
    const QString author = m_authorEdit ? m_authorEdit->text().trimmed() : QString();
    if (author.size() > kMaxCommentAuthorChars || containsC0Control(author)) {
        m_statusLabel->setText(tr("Author name contains invalid characters."));
        m_statusLabel->show();
        return;
    }
    const bool hasThread = !activeThread().isEmpty();
    emit operationRequested(QJsonObject{
        {QStringLiteral("action"), QStringLiteral("comment_add")},
        {QStringLiteral("sheet"), m_sheet},
        {QStringLiteral("row"), m_activeRow},
        {QStringLiteral("col"), m_activeCol},
        {QStringLiteral("text"), text},
        {QStringLiteral("author"), author},
        {QStringLiteral("reply"), hasThread},
    });
}

void CommentsPanel::toggleResolveActive() {
    if (!canWrite()) return;
    const QJsonObject thread = activeThread();
    if (thread.isEmpty()) return;
    const bool resolved = thread.value(QStringLiteral("resolved")).toBool(false);
    emit operationRequested(QJsonObject{
        {QStringLiteral("action"), QStringLiteral("comment_resolve")},
        {QStringLiteral("sheet"), m_sheet},
        {QStringLiteral("row"), m_activeRow},
        {QStringLiteral("col"), m_activeCol},
        {QStringLiteral("resolved"), !resolved},
    });
}

void CommentsPanel::deleteActiveThread() {
    if (!canWrite()) return;
    if (activeThread().isEmpty()) return;
    emit operationRequested(QJsonObject{
        {QStringLiteral("action"), QStringLiteral("comment_delete")},
        {QStringLiteral("sheet"), m_sheet},
        {QStringLiteral("row"), m_activeRow},
        {QStringLiteral("col"), m_activeCol},
    });
}
