// SPDX-License-Identifier: GPL-3.0-only
#include "cellborders.h"
#include "cellpaint.h"
#include "formatcellsdialog.h"
#include "mainwindow.h"
#include "sheetmodel.h"
#include "sheetstyles.h"

#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QDoubleSpinBox>
#include <QGuiApplication>
#include <QImage>
#include <QJsonArray>
#include <QJsonObject>
#include <QLineEdit>
#include <QPainter>
#include <QPushButton>
#include <QSignalSpy>
#include <QSpinBox>
#include <QTableView>
#include <QTabWidget>
#include <QTemporaryDir>
#include <QTimer>
#include <QtTest>

class StylesDesktopTest : public QObject {
    Q_OBJECT

private slots:
    void sheetStylesLookupAndCascade() {
        SheetStyles styles;
        QVERIFY(styles.isEmpty());
        const QJsonObject payload{
            {"styles", QJsonArray{
                QJsonObject{{"background", "#eef4ff"}, {"align", "right"}, {"bold", true}},
                QJsonObject{{"background", "#fff3cd"}, {"italic", true}, {"rotation", 45}},
                QJsonObject{{"fill", QJsonObject{{"type", "pattern"}, {"pattern", "light_grid"}, {"fg_color", "#225588"}}}}
            }},
            {"column_ranges", QJsonArray{QJsonArray{2, 4, 0}, QJsonArray{10, 10, 2}}},
            {"row_ranges", QJsonArray{QJsonValue(QJsonArray{3, 5, 1})}}
        };
        styles.loadFromJson(payload);
        QVERIFY(!styles.isEmpty());
        QCOMPARE(styles.styleCount(), 3);
        QCOMPARE(styles.columnStyle(1), QJsonObject{});
        QCOMPARE(styles.columnStyle(3).value("background").toString(), QString("#eef4ff"));
        QCOMPARE(styles.columnStyle(5), QJsonObject{});
        QCOMPARE(styles.rowStyle(4).value("background").toString(), QString("#fff3cd"));

        // Column -> Row -> Cell cascade
        const auto eff = styles.effectiveStyle(4, 3, QJsonObject{{"vertical_text", true}, {"text_color", "#112233"}});
        QCOMPARE(eff.value("align").toString(), QString("right"));         // inherited from col
        QCOMPARE(eff.value("bold").toBool(), true);                        // inherited from col
        QCOMPARE(eff.value("background").toString(), QString("#fff3cd"));  // row overrides col
        QCOMPARE(eff.value("italic").toBool(), true);                      // from row
        QCOMPARE(eff.value("vertical_text").toBool(), true);               // cell overrides rotation
        QVERIFY(!eff.contains("rotation"));                                // mutual exclusion
        QCOMPARE(eff.value("text_color").toString(), QString("#112233"));

        // Cell background overrides column pattern fill
        const auto eff2 = styles.effectiveStyle(1, 10, QJsonObject{{"background", "#abcdef"}});
        QCOMPARE(eff2.value("background").toString(), QString("#abcdef"));
        QVERIFY(!eff2.contains("fill"));
    }

    void borderRenderingAll14StylesColorsAndDiagonals() {
        const QStringList allStyles{
            "hair", "thin", "medium", "thick", "double", "dashed", "dotted",
            "medium_dashed", "dash_dot", "medium_dash_dot", "dash_dot_dot",
            "medium_dash_dot_dot", "slant_dash_dot"
        };
        auto render = [](const QJsonObject &style) {
            QImage img(100, 40, QImage::Format_ARGB32);
            img.fill(Qt::white);
            QPainter p(&img);
            paintCellBorders(&p, img.rect(), style, Qt::black);
            return img;
        };
        const QImage blank = render({});
        QMap<QString, QImage> rendered;
        for (const auto &st : allStyles) {
            const QImage img = render(QJsonObject{{"border_top", st}});
            QVERIFY2(img != blank, qPrintable("Border style rendered blank: " + st));
            rendered.insert(st, img);
        }
        // Key visual distinctions
        QVERIFY(rendered["hair"] != rendered["thin"]);
        QVERIFY(rendered["thin"] != rendered["medium"]);
        QVERIFY(rendered["medium"] != rendered["thick"]);
        QVERIFY(rendered["double"] != rendered["thin"]);
        QVERIFY(rendered["dashed"] != rendered["dotted"]);
        QVERIFY(rendered["dash_dot"] != rendered["slant_dash_dot"]);
        QVERIFY(rendered["dash_dot"] != rendered["dash_dot_dot"]);

        // Double border has two dark lines with white gap between them
        const QImage dbl = rendered["double"];
        QCOMPARE(dbl.pixelColor(50, 1), QColor(Qt::black));
        QCOMPARE(dbl.pixelColor(50, 2), QColor(Qt::white));
        QCOMPARE(dbl.pixelColor(50, 3), QColor(Qt::black));

        // Per-edge color overrides shared border_color
        const QImage colored = render(QJsonObject{
            {"border_color", "#0000ff"},
            {"border_left", "thin"},
            {"border_right", "thin"},
            {"border_right_color", "#ff0000"}
        });
        QCOMPARE(colored.pixelColor(1, 20), QColor("#0000ff"));
        QCOMPARE(colored.pixelColor(97, 20), QColor("#ff0000"));

        // Diagonal down & diagonal up with independent colors
        const QImage diag = render(QJsonObject{
            {"border_diagonal_down", "medium"},
            {"border_diagonal_down_color", "#cc2200"},
            {"border_diagonal_up", "dashed"},
            {"border_diagonal_up_color", "#008844"}
        });
        QVERIFY(diag != blank);
        bool sawRed = false, sawGreen = false;
        for (int y = 0; y < diag.height(); ++y) {
            for (int x = 0; x < diag.width(); ++x) {
                const QColor c = diag.pixelColor(x, y);
                if (c.red() > 150 && c.green() < 80 && c.blue() < 80) sawRed = true;
                if (c.green() > 100 && c.red() < 80) sawGreen = true;
            }
        }
        QVERIFY(sawRed);
        QVERIFY(sawGreen);

        // Diagonal borders must NOT inherit cardinal border_color (Finding #9).
        const QImage diagNoInherit = render(QJsonObject{
            {"border", "box"},
            {"border_color", "#ff0000"},
            {"border_diagonal_down", "thin"}
        });
        // Center pixel of the cell lies on the diagonal and must be black (default), not red.
        QCOMPARE(diagNoInherit.pixelColor(50, 20), QColor(Qt::black));
    }

    void fillPatternsAndGradientsRender() {
        const QStringList patterns{
            "solid", "dark_gray", "medium_gray", "light_gray", "gray125", "gray0625",
            "dark_horizontal", "dark_vertical", "dark_down", "dark_up", "dark_grid", "dark_trellis",
            "light_horizontal", "light_vertical", "light_down", "light_up", "light_grid", "light_trellis"
        };
        auto renderFill = [](const QJsonObject &style) {
            QImage img(64, 32, QImage::Format_ARGB32);
            img.fill(Qt::white);
            QPainter p(&img);
            CellPaint::paintCellFill(&p, img.rect(), style);
            return img;
        };
        const QImage blank = renderFill({});
        for (const auto &pat : patterns) {
            const QJsonObject style{{"fill", QJsonObject{
                {"type", "pattern"}, {"pattern", pat}, {"fg_color", "#1f4e79"}, {"bg_color", "#eef4ff"}
            }}};
            const QImage img = renderFill(style);
            QVERIFY2(img != blank, qPrintable("Pattern rendered blank: " + pat));
        }

        const QImage lin0 = renderFill(QJsonObject{{"fill", QJsonObject{
            {"type", "gradient"}, {"gradient_type", "linear"}, {"degree", 0},
            {"stops", QJsonArray{
                QJsonObject{{"position", 0.0}, {"color", "#ff0000"}},
                QJsonObject{{"position", 1.0}, {"color", "#0000ff"}}
            }}
        }}});
        QVERIFY(lin0.pixelColor(2, 16).red() > 200);
        QVERIFY(lin0.pixelColor(61, 16).blue() > 200);

        const QImage pathGrad = renderFill(QJsonObject{{"fill", QJsonObject{
            {"type", "gradient"}, {"gradient_type", "path"},
            {"left", 0.5}, {"right", 0.5}, {"top", 0.5}, {"bottom", 0.5},
            {"stops", QJsonArray{
                QJsonObject{{"position", 0.0}, {"color", "#ffff00"}},
                QJsonObject{{"position", 1.0}, {"color", "#004488"}}
            }}
        }}});
        QVERIFY(pathGrad.pixelColor(32, 16).red() > 200);
        QVERIFY(pathGrad.pixelColor(0, 0).blue() > 80);
    }

    void cellPaintTypographyOrientationAndShrink() {
        const QFont base("DejaVu Sans", 11);
        const QFont half = CellPaint::buildCellFont(base, QJsonObject{
            {"font_size", 10.5}, {"strike", true}, {"underline", "single"}
        });
        QCOMPARE(half.pointSizeF(), 10.5);
        QVERIFY(half.strikeOut());
        QVERIFY(half.underline());

        const QFont sup = CellPaint::buildCellFont(base, QJsonObject{
            {"font_size", 14}, {"vert_align", "superscript"}
        });
        QVERIFY(sup.pointSizeF() < 12.0);

        QVERIFY(!CellPaint::needsCustomCellPaint(QJsonObject{{"bold", true}, {"background", "#ddeeff"}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"underline", "double"}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"rotation", 45}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"vertical_text", true}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"indent", 2}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"shrink_to_fit", true}}));
        QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{{"align", "center_across"}}));
    }

    void formatCellsDialogV11PatchAndValidation() {
        FormatCellsDialog dialog("B2:D4");
        QVERIFY(dialog.patch().isEmpty());

        dialog.findChild<QDoubleSpinBox *>("fontSize")->setValue(10.5);
        dialog.findChild<QCheckBox *>("fontStrike")->setChecked(true);
        auto *ul = dialog.findChild<QComboBox *>("fontUnderline");
        ul->setCurrentIndex(ul->findData("double"));
        auto *va = dialog.findChild<QComboBox *>("fontVertAlign");
        va->setCurrentIndex(va->findData("superscript"));
        auto *valign = dialog.findChild<QComboBox *>("cellVerticalAlign");
        valign->setCurrentIndex(valign->findData("top"));
        dialog.findChild<QSpinBox *>("cellIndent")->setValue(3);
        dialog.findChild<QSpinBox *>("cellRotation")->setValue(45);
        dialog.findChild<QCheckBox *>("cellShrinkToFit")->setChecked(true);

        auto *fk = dialog.findChild<QComboBox *>("fillKind");
        fk->setCurrentIndex(fk->findData("pattern"));
        // Pattern missing => invalid
        QVERIFY(!dialog.findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Ok)->isEnabled());
        auto *fp = dialog.findChild<QComboBox *>("fillPattern");
        fp->setCurrentIndex(fp->findData("light_grid"));
        dialog.findChild<QLineEdit *>("fillPatternFg")->setText("#123456");
        dialog.findChild<QLineEdit *>("fillPatternBg")->setText("#EEEEEE");
        QVERIFY(dialog.findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Ok)->isEnabled());

        dialog.findChild<QLineEdit *>("borderColor")->setText("#AA00BB");
        auto *bLeft = dialog.findChild<QComboBox *>("border_left");
        bLeft->setCurrentIndex(bLeft->findData("slant_dash_dot"));
        auto *bDiag = dialog.findChild<QComboBox *>("border_diagonal_down");
        bDiag->setCurrentIndex(bDiag->findData("double"));

        const auto p = dialog.patch();
        QCOMPARE(p["font_size"].toDouble(), 10.5);
        QCOMPARE(p["strike"].toBool(), true);
        QCOMPARE(p["underline"].toString(), QString("double"));
        QCOMPARE(p["vert_align"].toString(), QString("superscript"));
        QCOMPARE(p["valign"].toString(), QString("top"));
        QCOMPARE(p["indent"].toInt(), 3);
        QCOMPARE(p["rotation"].toInt(), 45);
        QCOMPARE(p["shrink_to_fit"].toBool(), true);
        QCOMPARE(p["border_color"].toString(), QString("#aa00bb"));
        QCOMPARE(p["border_left"].toString(), QString("slant_dash_dot"));
        QCOMPARE(p["border_diagonal_down"].toString(), QString("double"));
        QCOMPARE(p["fill"].toObject()["type"].toString(), QString("pattern"));
        QCOMPARE(p["fill"].toObject()["pattern"].toString(), QString("light_grid"));
        QCOMPARE(p["fill"].toObject()["fg_color"].toString(), QString("#123456"));
        QCOMPARE(p["fill"].toObject()["bg_color"].toString(), QString("#eeeeee"));

        // Vertical text disables rotation
        dialog.findChild<QCheckBox *>("cellVerticalText")->setChecked(true);
        QVERIFY(!dialog.findChild<QSpinBox *>("cellRotation")->isEnabled());
        QVERIFY(dialog.patch()["vertical_text"].toBool());
        QVERIFY(!dialog.patch().contains("rotation"));

        // Font size in (0.5, 1.0) is rejected rather than silently dropped (Finding #14).
        dialog.findChild<QDoubleSpinBox *>("fontSize")->setValue(0.8);
        QVERIFY(!dialog.findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Ok)->isEnabled());
        dialog.findChild<QDoubleSpinBox *>("fontSize")->setValue(10.5);
        QVERIFY(dialog.findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Ok)->isEnabled());
    }

    void wholeRowAndColumnFormattingUsesSheetStylesAndUndoes() {
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        MainWindow window(options);
        window.resize(1100, 720);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("axis-styles.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        window.submit({
            {"action", "edit"},
            {"cells", QJsonArray{
                QJsonObject{{"row", 2}, {"col", 3}, {"source", "Keep me"}, {"kind", "text"}}
            }}
        });
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *model = window.model();
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(1, 2)), 5000);

        // Select whole row 2 (16,384 cells!) and apply Format Cells -> routes to sheet_styles_set
        grid->selectRow(1);
        QTimer timer;
        connect(&timer, &QTimer::timeout, &window, [&] {
            auto *d = window.findChild<QDialog *>("formatCellsDialog");
            if (!d || d->property("checked").toBool()) return;
            d->setProperty("checked", true);
            d->findChild<QCheckBox *>("fontBold")->setChecked(true);
            d->findChild<QTabWidget *>("formatTabs")->setCurrentIndex(3);
            d->findChild<QLineEdit *>("cellBackground")->setText("#e8f4fd");
            d->accept();
        });
        timer.start(10);
        window.findChild<QAction *>("formatCellsAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);
        timer.stop();

        // Empty cell E2 (row 1, col 4) inherits row 2 default style
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(1, 4)), 5000);
        QCOMPARE(model->effectiveStyle(model->index(1, 4))["background"].toString(), QString("#e8f4fd"));
        QCOMPARE(model->effectiveStyle(model->index(1, 4))["bold"].toBool(), true);
        QCOMPARE(qvariant_cast<QBrush>(model->data(model->index(1, 4), Qt::BackgroundRole)).color(), QColor("#e8f4fd"));

        // Select whole column C (1,048,576 cells!) and trigger Underline & Strike
        grid->selectColumn(2);
        window.findChild<QAction *>("underlineAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 10000);
        grid->selectColumn(2);
        window.findChild<QAction *>("strikeAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 5, 10000);

        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 2)), 5000);
        QCOMPARE(model->effectiveStyle(model->index(0, 2))["underline"].toString(), QString("single"));
        QCOMPARE(model->effectiveStyle(model->index(0, 2))["strike"].toBool(), true);
        // C2 inherits column C underline/strike AND row 2 background/bold
        const auto c2Eff = model->effectiveStyle(model->index(1, 2));
        QCOMPARE(c2Eff["background"].toString(), QString("#e8f4fd"));
        QCOMPARE(c2Eff["underline"].toString(), QString("single"));
        QCOMPARE(c2Eff["strike"].toBool(), true);
        QCOMPARE(model->data(model->index(1, 2)).toString(), QString("Keep me"));

        // Clear row 2 formatting via sheet_styles_set preserves cell contents
        grid->selectRow(1);
        window.findChild<QAction *>("clearFormatsAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 6, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(1, 4)), 5000);
        QVERIFY(model->effectiveStyle(model->index(1, 4)).isEmpty());
        QCOMPARE(model->data(model->index(1, 2)).toString(), QString("Keep me"));

        // Undo restores row 2 formatting
        window.submit({{"action", "undo"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 7, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(1, 4)), 5000);
        QCOMPARE(model->effectiveStyle(model->index(1, 4))["background"].toString(), QString("#e8f4fd"));
    }

    void centerAcrossAndVisualShowcase() {
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        MainWindow window(options);
        window.resize(1240, 820);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("styles-showcase.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        // Apply row/column defaults: Column A subtle label background
        window.submit({
            {"action", "sheet_styles_set"},
            {"axis", "column"},
            {"ranges", QJsonArray{QJsonValue(QJsonArray{1, 1})}},
            {"style", QJsonObject{{"background", "#f4f6f9"}, {"bold", true}}}
        });
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        // Build showcase cells covering all Increment 3 v11 style capabilities
        const QJsonArray cells{
            // Row 1: Center Across Selection (A1:E1) with linear gradient
            QJsonObject{{"row", 1}, {"col", 1}, {"source", "DataHorizon Increment 3 — Wider Cell Styles Showcase"}, {"kind", "text"}, {"style", QJsonObject{
                {"align", "center_across"}, {"valign", "middle"}, {"bold", true}, {"font_size", 13.5}, {"text_color", "#ffffff"},
                {"fill", QJsonObject{{"type", "gradient"}, {"gradient_type", "linear"}, {"degree", 0}, {"stops", QJsonArray{
                    QJsonObject{{"position", 0.0}, {"color", "#1b365d"}},
                    QJsonObject{{"position", 1.0}, {"color", "#2b7de9"}}
                }}}}
            }}},
            QJsonObject{{"row", 1}, {"col", 2}, {"style", QJsonObject{{"align", "center_across"}, {"background", "#20508c"}}}},
            QJsonObject{{"row", 1}, {"col", 3}, {"style", QJsonObject{{"align", "center_across"}, {"background", "#2461ab"}}}},
            QJsonObject{{"row", 1}, {"col", 4}, {"style", QJsonObject{{"align", "center_across"}, {"background", "#276fc8"}}}},
            QJsonObject{{"row", 1}, {"col", 5}, {"style", QJsonObject{{"align", "center_across"}, {"background", "#2b7de9"}}}},

            // Row 3: Typography
            QJsonObject{{"row", 3}, {"col", 1}, {"source", "Typography"}, {"kind", "text"}},
            QJsonObject{{"row", 3}, {"col", 2}, {"source", "10.5pt Single UL"}, {"kind", "text"}, {"style", QJsonObject{{"font_size", 10.5}, {"underline", "single"}, {"text_color", "#1f4e79"}}}},
            QJsonObject{{"row", 3}, {"col", 3}, {"source", "Double UL"}, {"kind", "text"}, {"style", QJsonObject{{"underline", "double"}, {"bold", true}, {"text_color", "#7a1c1c"}}}},
            QJsonObject{{"row", 3}, {"col", 4}, {"source", "Strikethrough"}, {"kind", "text"}, {"style", QJsonObject{{"strike", true}, {"text_color", "#666666"}}}},
            QJsonObject{{"row", 3}, {"col", 5}, {"source", "E = mc2 (Sup)"}, {"kind", "text"}, {"style", QJsonObject{{"vert_align", "superscript"}, {"text_color", "#0b5394"}}}},
            QJsonObject{{"row", 3}, {"col", 6}, {"source", "H2O (Sub)"}, {"kind", "text"}, {"style", QJsonObject{{"vert_align", "subscript"}, {"text_color", "#38761d"}}}},

            // Row 5: Pattern & Gradient Fills
            QJsonObject{{"row", 5}, {"col", 1}, {"source", "Fills"}, {"kind", "text"}},
            QJsonObject{{"row", 5}, {"col", 2}, {"source", "Light Grid"}, {"kind", "text"}, {"style", QJsonObject{
                {"fill", QJsonObject{{"type", "pattern"}, {"pattern", "light_grid"}, {"fg_color", "#2b6cb0"}, {"bg_color", "#ebf8ff"}}}
            }}},
            QJsonObject{{"row", 5}, {"col", 3}, {"source", "Dark Down"}, {"kind", "text"}, {"style", QJsonObject{
                {"fill", QJsonObject{{"type", "pattern"}, {"pattern", "dark_down"}, {"fg_color", "#b7791f"}, {"bg_color", "#fefcbf"}}}
            }}},
            QJsonObject{{"row", 5}, {"col", 4}, {"source", "Linear 45°"}, {"kind", "text"}, {"style", QJsonObject{
                {"fill", QJsonObject{{"type", "gradient"}, {"gradient_type", "linear"}, {"degree", 45}, {"stops", QJsonArray{
                    QJsonObject{{"position", 0.0}, {"color", "#d4fc79"}},
                    QJsonObject{{"position", 1.0}, {"color", "#96e6a1"}}
                }}}}
            }}},
            QJsonObject{{"row", 5}, {"col", 5}, {"source", "Path Radial"}, {"kind", "text"}, {"style", QJsonObject{
                {"fill", QJsonObject{{"type", "gradient"}, {"gradient_type", "path"}, {"left", 0.5}, {"right", 0.5}, {"top", 0.5}, {"bottom", 0.5}, {"stops", QJsonArray{
                    QJsonObject{{"position", 0.0}, {"color", "#fff5b1"}},
                    QJsonObject{{"position", 1.0}, {"color", "#f6ad55"}}
                }}}}
            }}},
            QJsonObject{{"row", 5}, {"col", 6}, {"source", "Light Trellis"}, {"kind", "text"}, {"style", QJsonObject{
                {"fill", QJsonObject{{"type", "pattern"}, {"pattern", "light_trellis"}, {"fg_color", "#805ad5"}, {"bg_color", "#faf5ff"}}}
            }}},

            // Row 7: Borders (styles, colors, diagonals)
            QJsonObject{{"row", 7}, {"col", 1}, {"source", "Borders"}, {"kind", "text"}},
            QJsonObject{{"row", 7}, {"col", 2}, {"source", "Double Blue"}, {"kind", "text"}, {"style", QJsonObject{
                {"border_top", "double"}, {"border_bottom", "double"}, {"border_left", "double"}, {"border_right", "double"}, {"border_color", "#1d4ed8"}
            }}},
            QJsonObject{{"row", 7}, {"col", 3}, {"source", "Slant DashDot"}, {"kind", "text"}, {"style", QJsonObject{
                {"border_top", "slant_dash_dot"}, {"border_bottom", "medium_dash_dot_dot"}, {"border_top_color", "#b91c1c"}, {"border_bottom_color", "#047857"}
            }}},
            QJsonObject{{"row", 7}, {"col", 4}, {"source", "Diagonal X"}, {"kind", "text"}, {"style", QJsonObject{
                {"border", "box"}, {"border_diagonal_down", "thin"}, {"border_diagonal_down_color", "#dc2626"},
                {"border_diagonal_up", "dashed"}, {"border_diagonal_up_color", "#2563eb"}
            }}},
            QJsonObject{{"row", 7}, {"col", 5}, {"source", "Hair / Thick"}, {"kind", "text"}, {"style", QJsonObject{
                {"border_top", "hair"}, {"border_bottom", "thick"}, {"border_left", "medium_dashed"}, {"border_right", "dash_dot"}, {"border_color", "#7c2d12"}
            }}},

            // Row 9: Alignment, Indent, Rotation, Vertical Text, Shrink-to-fit
            QJsonObject{{"row", 9}, {"col", 1}, {"source", "Alignment"}, {"kind", "text"}},
            QJsonObject{{"row", 9}, {"col", 2}, {"source", "Indent 2 / Top"}, {"kind", "text"}, {"style", QJsonObject{
                {"indent", 2}, {"valign", "top"}, {"background", "#f0fdf4"}
            }}},
            QJsonObject{{"row", 9}, {"col", 3}, {"source", "Rotated +35°"}, {"kind", "text"}, {"style", QJsonObject{
                {"rotation", 35}, {"align", "center"}, {"valign", "middle"}, {"background", "#eff6ff"}, {"bold", true}
            }}},
            QJsonObject{{"row", 9}, {"col", 4}, {"source", "Rotated -35°"}, {"kind", "text"}, {"style", QJsonObject{
                {"rotation", -35}, {"align", "center"}, {"valign", "middle"}, {"background", "#fef2f2"}
            }}},
            QJsonObject{{"row", 9}, {"col", 5}, {"source", "STACK"}, {"kind", "text"}, {"style", QJsonObject{
                {"vertical_text", true}, {"align", "center"}, {"valign", "middle"}, {"background", "#f5f3ff"}, {"bold", true}
            }}},
            QJsonObject{{"row", 9}, {"col", 6}, {"source", "Very long label that shrinks to fit cell"}, {"kind", "text"}, {"style", QJsonObject{
                {"shrink_to_fit", true}, {"background", "#fffbeb"}
            }}}
        };
        window.submit({{"action", "edit"}, {"cells", cells}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *model = window.model();
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(8, 5)), 5000);
        // Give showcase rows and columns comfortable visual sizing
        grid->setRowHeight(0, 38);
        grid->setRowHeight(4, 34);
        grid->setRowHeight(6, 36);
        grid->setRowHeight(8, 84);
        grid->setColumnWidth(0, 115);
        grid->setColumnWidth(1, 135);
        grid->setColumnWidth(2, 135);
        grid->setColumnWidth(3, 135);
        grid->setColumnWidth(4, 135);
        grid->setColumnWidth(5, 155);
        grid->setCurrentIndex(model->index(11, 0));
        QTest::qWait(120);

        // Save visual showcase PNG for user inspection
        const QString fileName = QStringLiteral("styles-showcase-%1.png").arg(QGuiApplication::platformName());
        const QString outPath = QFileInfo::exists(QStringLiteral("build"))
            ? QStringLiteral("build/") + fileName : fileName;
        QVERIFY(window.grab().save(outPath));

        // Verify center_across renders text into empty neighbor cell C1 (row 0, col 2)
        QImage c1Img(grid->columnWidth(2), grid->rowHeight(0), QImage::Format_ARGB32);
        c1Img.fill(Qt::black);
        {
            QPainter p(&c1Img);
            QStyleOptionViewItem opt;
            opt.initFrom(grid);
            opt.rect = c1Img.rect();
            opt.state = QStyle::State_Enabled;
            grid->itemDelegate()->paint(&p, opt, model->index(0, 2));
        }
        bool sawWhiteTextPixel = false;
        for (int y = 0; y < c1Img.height(); ++y) {
            for (int x = 0; x < c1Img.width(); ++x) {
                const QColor c = c1Img.pixelColor(x, y);
                if (c.red() > 210 && c.green() > 210 && c.blue() > 210) sawWhiteTextPixel = true;
            }
        }
        QVERIFY2(sawWhiteTextPixel, "Expected center_across text to paint across empty neighbor C1");
    }
};

QTEST_MAIN(StylesDesktopTest)
#include "test_styles_desktop.moc"
