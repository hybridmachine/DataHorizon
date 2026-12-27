// SPDX-License-Identifier: GPL-3.0-only
#include "formatcellsdialog.h"
#include "mainwindow.h"
#include "sheetmodel.h"
#include "sheetstyles.h"

#include <QAction>
#include <QApplication>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFile>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPushButton>
#include <QSignalSpy>
#include <QSpinBox>
#include <QTableView>
#include <QTemporaryDir>
#include <QTimer>
#include <QtTest>

class NumberFormatDesktopTest : public QObject {
    Q_OBJECT

private slots:
    void formatCellsDialogCustomPresetsValidationAndLivePreview() {
        FormatCellsDialog dialog(QStringLiteral("A1:B2"));
        dialog.show();
        auto *fmt = dialog.findChild<QComboBox *>("numberFormat");
        auto *preset = dialog.findChild<QComboBox *>("customFormatPreset");
        auto *code = dialog.findChild<QLineEdit *>("customNumberFormat");
        auto *preview = dialog.findChild<QLabel *>("numberFormatPreview");
        auto *note = dialog.findChild<QLabel *>("numberFormatPreviewNote");
        auto *decimals = dialog.findChild<QSpinBox *>("decimalPlaces");
        auto *buttons = dialog.findChild<QDialogButtonBox *>("qt_buttonbox");
        if (!buttons) buttons = dialog.findChild<QDialogButtonBox *>();
        QVERIFY(fmt && preset && code && preview && note && decimals && buttons);

        QString lastRequestedCode;
        dialog.setPreviewHandler(
            [&](const QString &requested, const QJsonValue &, const QString &, const std::function<void(QJsonObject, QString)> &done) {
                lastRequestedCode = requested;
                if (requested == QLatin1String("#,##0.00;[Red]-#,##0.00")) {
                    done(QJsonObject{
                             {"valid", true},
                             {"display", "-1,234.50"},
                             {"text_color", "#ff0000"},
                             {"kind", "number"},
                             {"locale_ignored", false},
                             {"error", QJsonValue::Null}},
                         {});
                } else if (requested == QLatin1String("[Bogus]0.00")) {
                    done(QJsonObject{
                             {"valid", false},
                             {"display", "-1234.5"},
                             {"text_color", QJsonValue::Null},
                             {"kind", "uninterpreted"},
                             {"locale_ignored", false},
                             {"error", "Unsupported bracket token [Bogus]"}},
                         {});
                } else {
                    done(QJsonObject{
                             {"valid", true},
                             {"display", "€1,234.50"},
                             {"text_color", QJsonValue::Null},
                             {"kind", "number"},
                             {"locale_ignored", true},
                             {"error", QJsonValue::Null}},
                         {});
                }
            },
            QJsonValue(-1234.5));

        // Selecting a preset switches Category to Custom and fills customNumberFormat.
        preset->setCurrentIndex(1); // #,##0.00;[Red]-#,##0.00
        QCOMPARE(fmt->currentData().toString(), QString("custom"));
        QCOMPARE(code->text(), QString("#,##0.00;[Red]-#,##0.00"));
        QVERIFY(code->isEnabled());
        QVERIFY(!decimals->isEnabled());
        QVERIFY(buttons->button(QDialogButtonBox::Ok)->isEnabled());

        // Live preview fires after debounce and applies red WindowText color.
        QTRY_COMPARE_WITH_TIMEOUT(preview->text(), QString("-1,234.50"), 2000);
        QCOMPARE(preview->palette().color(QPalette::WindowText), QColor("#ff0000"));
        QVERIFY(!note->isVisible());

        // patch() emits format="custom" and number_format without decimals/grouping/currency.
        const auto patch = dialog.patch();
        QCOMPARE(patch["format"].toString(), QString("custom"));
        QCOMPARE(patch["number_format"].toString(), QString("#,##0.00;[Red]-#,##0.00"));
        QVERIFY(!patch.contains("decimals"));
        QVERIFY(!patch.contains("grouping"));
        QVERIFY(!patch.contains("currency"));

        // Uninterpreted code triggers a clear inline warning while remaining storable.
        code->setText(QStringLiteral("[Bogus]0.00"));
        QTRY_COMPARE_WITH_TIMEOUT(lastRequestedCode, QString("[Bogus]0.00"), 2000);
        QCOMPARE(preview->text(), QString("-1234.5"));
        QVERIFY(note->isVisible());
        QVERIFY(note->text().contains("Uninterpreted"));
        QVERIFY(buttons->button(QDialogButtonBox::Ok)->isEnabled());

        // Locale-ignored warning shown cleanly.
        code->setText(QStringLiteral("[$€-407]#,##0.00"));
        QTRY_COMPARE_WITH_TIMEOUT(preview->text(), QString("€1,234.50"), 2000);
        QVERIFY(note->isVisible());
        QVERIFY(note->text().contains("Locale"));

        // Empty custom code disables OK.
        code->clear();
        QVERIFY(!buttons->button(QDialogButtonBox::Ok)->isEnabled());
    }

    void liveServiceFormatCellsCustomPreviewSectionColorAndColumnDefaults() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions options;
        options.automaticWorkbook = false;
        MainWindow window(options);
        window.resize(1100, 720);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 15000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("nf-desktop.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 15000);

        // Seed A1=-1234.5 (with explicit blue text_color), A2=1234.5, B1=-55.25, B2=55.25
        window.submit({
            {"action", "edit"},
            {"cells", QJsonArray{
                QJsonObject{{"row", 1}, {"col", 1}, {"source", "-1234.5"}, {"style", QJsonObject{{"text_color", "#0000ff"}}}},
                QJsonObject{{"row", 2}, {"col", 1}, {"source", "1234.5"}, {"style", QJsonObject{{"text_color", "#0000ff"}}}},
                QJsonObject{{"row", 1}, {"col", 2}, {"source", "-55.25"}},
                QJsonObject{{"row", 2}, {"col", 2}, {"source", "55.25"}},
            }}
        });
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *model = window.model();
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 0)), 5000);

        // Select A1:A2 and open Format Cells -> verify live service preview -> accept custom format.
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 0)), QItemSelectionModel::ClearAndSelect);
        QString livePreviewText;
        QColor livePreviewColor;
        int ticks = 0;
        QTimer timer;
        connect(&timer, &QTimer::timeout, &window, [&] {
            auto *d = window.findChild<QDialog *>("formatCellsDialog");
            if (!d) return;
            auto *preset = d->findChild<QComboBox *>("customFormatPreset");
            auto *preview = d->findChild<QLabel *>("numberFormatPreview");
            if (!d->property("picked").toBool()) {
                d->setProperty("picked", true);
                preset->setCurrentIndex(1); // #,##0.00;[Red]-#,##0.00
                return;
            }
            if (preview && preview->text() == QLatin1String("-1,234.50")) {
                livePreviewText = preview->text();
                livePreviewColor = preview->palette().color(QPalette::WindowText);
                timer.stop();
                d->accept();
                return;
            }
            if (++ticks > 200) {
                livePreviewText = preview ? preview->text() : QStringLiteral("<null>");
                timer.stop();
                d->reject();
            }
        });
        timer.start(20);
        window.findChild<QAction *>("formatCellsAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 15000);
        timer.stop();

        QCOMPARE(livePreviewText, QString("-1,234.50"));
        QCOMPARE(livePreviewColor, QColor("#ff0000"));

        // Verify A1 renders "-1,234.50" in red (section color overrides blue), stored style keeps blue!
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 0)), 5000);
        QCOMPARE(model->data(model->index(0, 0), Qt::DisplayRole).toString(), QString("-1,234.50"));
        QCOMPARE(model->effectiveStyle(model->index(0, 0)).value("text_color").toString(), QString("#ff0000"));
        QCOMPARE(qvariant_cast<QBrush>(model->data(model->index(0, 0), Qt::ForegroundRole)).color(), QColor("#ff0000"));
        QCOMPARE(model->cell(model->index(0, 0)).value("style").toObject().value("text_color").toString(), QString("#0000ff"));

        // Positive A2 keeps its blue text_color!
        QCOMPARE(model->data(model->index(1, 0), Qt::DisplayRole).toString(), QString("1,234.50"));
        QCOMPARE(qvariant_cast<QBrush>(model->data(model->index(1, 0), Qt::ForegroundRole)).color(), QColor("#0000ff"));

        // Select whole column B and apply custom currency format via Format Cells -> sheet_styles_set!
        grid->selectColumn(1);
        QTimer timer2;
        connect(&timer2, &QTimer::timeout, &window, [&] {
            auto *d = window.findChild<QDialog *>("formatCellsDialog");
            if (!d || d->property("checked").toBool()) return;
            d->setProperty("checked", true);
            d->findChild<QComboBox *>("customFormatPreset")->setCurrentIndex(2); // $#,##0.00;[Red]($#,##0.00)
            d->accept();
        });
        timer2.start(10);
        window.findChild<QAction *>("formatCellsAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 15000);
        timer2.stop();

        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 1)), 5000);
        QCOMPARE(model->data(model->index(0, 1), Qt::DisplayRole).toString(), QString("($55.25)"));
        QCOMPARE(qvariant_cast<QBrush>(model->data(model->index(0, 1), Qt::ForegroundRole)).color(), QColor("#ff0000"));
        QCOMPARE(model->data(model->index(1, 1), Qt::DisplayRole).toString(), QString("$55.25"));
    }

    void xlsxImportDateModeNativeAndSerial() {
        const QString corpusFile = QStringLiteral(DATAHORIZON_FIXTURES) + QStringLiteral("/corpus/number-formats.xlsx");
        QVERIFY2(QFile::exists(corpusFile), qPrintable("Missing corpus fixture: " + corpusFile));

        // Import in serial mode -> A1 stays numeric 45366 while displaying formatted date 2024-03-15!
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions options;
        options.automaticWorkbook = false;
        MainWindow window(options);
        window.resize(1100, 720);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 15000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("serial-import.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 15000);

        QTimer reviewTimer;
        connect(&reviewTimer, &QTimer::timeout, &window, [&] {
            if (auto *review = window.findChild<QDialog *>("largeImportReview")) {
                if (auto *apply = review->findChild<QPushButton *>("importApply"); apply && apply->isEnabled()) {
                    reviewTimer.stop();
                    apply->click();
                }
            }
        });
        reviewTimer.start(25);
        window.importWorkbookFile(corpusFile, QStringLiteral("xlsx"), QStringLiteral("formulas"),
                                  QStringLiteral("replace_empty"), QStringLiteral("reject"), QStringLiteral("serial"));
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 20000);
        reviewTimer.stop();

        auto *model = window.model();
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(4, 1)), 5000);
        // B1 (row 0, col 1): serial 46000 kept as number in serial mode, displayed as 2025-12-09!
        const auto b1 = model->cell(model->index(0, 1));
        QCOMPARE(b1.value("kind").toString(), QString("number"));
        QCOMPARE(b1.value("source").toString(), QString("46000"));
        QCOMPARE(b1.value("display").toString(), QString("2025-12-09"));
        // B2 (row 1, col 1): -1234.5 with red negative custom format!
        QCOMPARE(model->data(model->index(1, 1), Qt::DisplayRole).toString(), QString("-1,234.50"));
        QCOMPARE(qvariant_cast<QBrush>(model->data(model->index(1, 1), Qt::ForegroundRole)).color(), QColor("#ff0000"));
        // B3 (row 2, col 1): fraction 0.75 -> " 3/4"
        QCOMPARE(model->data(model->index(2, 1), Qt::DisplayRole).toString(), QString(" 3/4"));
        // B4 (row 3, col 1): "EUR"\ #,##0.00 -> "EUR 99.50"
        QCOMPARE(model->data(model->index(3, 1), Qt::DisplayRole).toString(), QString("EUR 99.50"));
        // B5 (row 4, col 1): 0.00% -> "12.34%"
        QCOMPARE(model->data(model->index(4, 1), Qt::DisplayRole).toString(), QString("12.34%"));

        // Also verify native mode converts serial 46000 to ISO date 2025-12-09!
        window.openBook(temp.filePath("native-import.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 15000);
        reviewTimer.start(25);
        window.importWorkbookFile(corpusFile, QStringLiteral("xlsx"), QStringLiteral("formulas"),
                                  QStringLiteral("replace_empty"), QStringLiteral("reject"), QStringLiteral("native"));
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 20000);
        reviewTimer.stop();
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 1)), 5000);
        const auto b1Native = model->cell(model->index(0, 1));
        QCOMPARE(b1Native.value("kind").toString(), QString("date"));
        QCOMPARE(b1Native.value("source").toString(), QString("2025-12-09"));
        QCOMPARE(b1Native.value("display").toString(), QString("2025-12-09"));

        // Verify live preview on native Date cell B1 (whose preview=true /range value is omitted!) renders "9-Dec-25", not "####"!
        auto *grid = window.findChild<QTableView *>("grid");
        QVERIFY(grid != nullptr);
        grid->setCurrentIndex(model->index(0, 1));
        QString datePreview;
        QTimer dateTimer;
        int ticks = 0;
        connect(&dateTimer, &QTimer::timeout, &window, [&] {
            auto *d = window.findChild<QDialog *>("formatCellsDialog");
            if (!d) return;
            if (!d->property("picked").toBool()) {
                d->setProperty("picked", true);
                auto *code = d->findChild<QLineEdit *>("customNumberFormat");
                auto *fmt = d->findChild<QComboBox *>("numberFormat");
                QVERIFY(fmt != nullptr && code != nullptr);
                fmt->setCurrentIndex(fmt->findData(QStringLiteral("custom")));
                code->setText(QStringLiteral("d-mmm-yy"));
                return;
            }
            auto *preview = d->findChild<QLabel *>("numberFormatPreview");
            if (preview && preview->text() == QLatin1String("9-Dec-25")) {
                datePreview = preview->text();
                dateTimer.stop();
                d->reject();
                return;
            }
            if (++ticks > 150) {
                datePreview = preview ? preview->text() : QStringLiteral("<null>");
                dateTimer.stop();
                d->reject();
            }
        });
        dateTimer.start(20);
        window.findChild<QAction *>("formatCellsAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(!datePreview.isEmpty(), 10000);
        dateTimer.stop();
        QCOMPARE(datePreview, QString("9-Dec-25"));
    }

    void reviewRegressionsDirtyFlagAndSheetStylesMerge() {
        // 1. setInitialCustomFormat must NOT mark number format dirty -> patch() omits format/number_format when untouched.
        FormatCellsDialog dialog("A1");
        dialog.setInitialCustomFormat("#,##0.00;[Red]-#,##0.00");
        QVERIFY(dialog.patch().isEmpty());
        dialog.findChild<QCheckBox *>("fontBold")->setCheckState(Qt::Checked);
        const auto boldOnly = dialog.patch();
        QCOMPARE(boldOnly.value("bold").toBool(), true);
        QVERIFY(!boldOnly.contains("format"));
        QVERIFY(!boldOnly.contains("number_format"));

        // 2. Editing the custom code marks it dirty and includes format + number_format.
        dialog.findChild<QLineEdit *>("customNumberFormat")->setText("0.000");
        const auto edited = dialog.patch();
        QCOMPARE(edited.value("format").toString(), QString("custom"));
        QCOMPARE(edited.value("number_format").toString(), QString("0.000"));

        // 3. SheetStyles::mergeStyle mirrors v12 custom <-> decimals/grouping/currency mutual exclusion.
        const QJsonObject customCol{{"format", "custom"}, {"number_format", "$#,##0.00"}};
        const QJsonObject decRow{{"decimals", 3}};
        const auto m1 = SheetStyles::mergeStyle(customCol, decRow);
        QVERIFY(!m1.contains("format"));
        QVERIFY(!m1.contains("number_format"));
        QCOMPARE(m1.value("decimals").toInt(), 3);

        const auto m2 = SheetStyles::mergeStyle(decRow, customCol);
        QVERIFY(!m2.contains("decimals"));
        QCOMPARE(m2.value("format").toString(), QString("custom"));
        QCOMPARE(m2.value("number_format").toString(), QString("$#,##0.00"));
    }
};

QTEST_MAIN(NumberFormatDesktopTest)
#include "test_number_format_desktop.moc"
