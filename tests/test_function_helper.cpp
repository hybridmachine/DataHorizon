// SPDX-License-Identifier: GPL-3.0-only
#include <QtTest/QtTest>
#include <QAction>
#include <QCheckBox>
#include <QCoreApplication>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QSettings>
#include <QSignalSpy>
#include <QTabBar>
#include <QTableView>
#include <QTemporaryDir>
#include <QTextBrowser>
#include <QTimer>
#include <QToolButton>

#include "appsettings.h"
#include "formulaeditor.h"
#include "functionhelp.h"
#include "functionhelper.h"
#include "functionsignature.h"
#include "mainwindow.h"

#include "test_function_helper_sig.h"
#include "test_function_helper_settings.h"
#include "test_function_helper_widget.h"

class FunctionHelperTests : public QObject {
    Q_OBJECT
private slots:
    void phase0SignatureAndCatalog() { FunctionHelperSigTests::runAll(); }
    void phase1AppSettingsAndDialog() { FunctionHelperSettingsTests::runAll(); }
    void phase2FunctionHelperWidget() { FunctionHelperWidgetTests::runAll(); }

    void phase3LiveCatalogAndMainWindowWorkflows() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());

        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath(QStringLiteral("fh-views.ini"));

        MainWindow window(options);
        window.resize(1160, 760);
        window.show();
        window.activateWindow();
        QCoreApplication::processEvents();

        // Wait for local Python service and open a fresh workbook
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 15000);

        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath(QStringLiteral("helper-test.dhwb")), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 15000);

        // Verify live /v1/functions catalog loads (>256 functions) and every signature parses cleanly
        QJsonObject liveCatalog;
        QString catalogError;
        bool catalogLoaded = false;
        auto *rest = window.findChild<RestClient *>();
        QVERIFY(rest != nullptr);
        rest->request(QStringLiteral("/v1/functions"), {}, [&](QJsonObject result, QString error) {
            liveCatalog = result;
            catalogError = error;
            catalogLoaded = true;
        }, false);
        QTRY_VERIFY_WITH_TIMEOUT(catalogLoaded, 8000);
        QVERIFY2(catalogError.isEmpty(), qPrintable(catalogError));
        QVERIFY(validFunctionCatalog(liveCatalog));
        const QJsonArray liveFunctions = liveCatalog.value(QStringLiteral("functions")).toArray();
        QVERIFY(liveFunctions.size() > 256);
        for (const auto &val : liveFunctions) {
            const auto entry = val.toObject();
            const auto spec = parseFunctionSignature(entry.value(QStringLiteral("signature")).toString());
            QVERIFY2(!spec.functionName.isEmpty(), qPrintable(entry.value(QStringLiteral("name")).toString()));
        }

        // Wait until FormulaLineEdit receives catalog
        auto *source = dynamic_cast<FormulaLineEdit *>(window.findChild<QLineEdit *>(QStringLiteral("source")));
        QVERIFY(source != nullptr);
        QTRY_VERIFY_WITH_TIMEOUT(source->functionNames().contains(QStringLiteral("VLOOKUP")), 5000);

        auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
        auto *model = window.model();
        auto *helper = window.findChild<FunctionHelperDialog *>(QStringLiteral("functionHelperDialog"));
        QVERIFY(grid != nullptr);
        QVERIFY(model != nullptr);
        QVERIFY(helper != nullptr);
        QVERIFY(!helper->isVisible());

        // Seed lookup table in A1:B2
        window.submit({
            {QStringLiteral("action"), QStringLiteral("edit")},
            {QStringLiteral("cells"), QJsonArray{
                QJsonObject{{QStringLiteral("row"), 1}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Pen")}},
                QJsonObject{{QStringLiteral("row"), 1}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("10")}},
                QJsonObject{{QStringLiteral("row"), 2}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Book")}},
                QJsonObject{{QStringLiteral("row"), 2}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("25")}},
            }},
        });
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        // 1. Trigger helper in cell D2 by typing =VLOOKUP(
        const QModelIndex d2 = model->index(1, 3);
        grid->setCurrentIndex(d2);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(d2), 5000);
        grid->edit(d2);
        auto *cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=VLOOKUP("));
        QCoreApplication::processEvents();

        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("VLOOKUP"));
        // Verify helper is positioned below cell D2
        const QPoint cellBottomLeft = cellEditor->mapTo(&window, QPoint(0, cellEditor->height()));
        QVERIFY(helper->y() >= cellBottomLeft.y());
        // Verify legacy m_hint visual tooltip is suppressed while argumentHint() property still works
        QVERIFY(cellEditor->tooltipSuppressed());
        QVERIFY(cellEditor->argumentHint().contains(QStringLiteral("VLOOKUP")));

        // 2. Enter parameter values directly in helper fields -> live sync to cell & formula bar
        auto *p0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        auto *p1 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1"));
        auto *p2 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_2"));
        auto *p3 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_3"));
        QVERIFY(p0 && p1 && p2 && p3);

        p0->setFocus();
        QCoreApplication::processEvents();
        // Cell editor must remain alive when focus enters helper parameter field!
        QVERIFY(grid->findChild<QLineEdit *>() == cellEditor);

        QTest::keyClicks(p0, QStringLiteral("\"Book\""));
        QCOMPARE(cellEditor->text(), QStringLiteral("=VLOOKUP(\"Book\""));
        QCOMPARE(source->text(), QStringLiteral("=VLOOKUP(\"Book\""));

        // 3. Click/drag grid picking while table_array (p1) has focus
        QTest::mouseClick(p1, Qt::LeftButton);
        QCoreApplication::processEvents();
        const QRect a1Rect = grid->visualRect(model->index(0, 0));
        const QRect b2Rect = grid->visualRect(model->index(1, 1));
        QVERIFY(a1Rect.isValid() && b2Rect.isValid());
        QTest::mousePress(grid->viewport(), Qt::LeftButton, Qt::NoModifier, a1Rect.center());
        {
            const QPoint b2Global = grid->viewport()->mapToGlobal(b2Rect.center());
            QMouseEvent moveEv(QEvent::MouseMove, QPointF(b2Rect.center()), QPointF(b2Global),
                               Qt::NoButton, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(grid->viewport(), &moveEv);
        }
        QTest::mouseRelease(grid->viewport(), Qt::LeftButton, Qt::NoModifier, b2Rect.center());
        QCoreApplication::processEvents();
        QCOMPARE(p1->text(), QStringLiteral("A1:B2"));
        QVERIFY(cellEditor->text().contains(QStringLiteral("A1:B2")));

        p2->setFocus();
        QTest::keyClicks(p2, QStringLiteral("2"));
        p3->setFocus();
        QTest::keyClicks(p3, QStringLiteral("FALSE"));
        QCOMPARE(cellEditor->text(), QStringLiteral("=VLOOKUP(\"Book\", A1:B2, 2, FALSE"));

        // Apply commits formula with balanced ')' and closes helper
        auto *applyBtn = helper->findChild<QPushButton *>(QStringLiteral("functionHelperApplyButton"));
        QVERIFY(applyBtn != nullptr);
        applyBtn->click();
        QTRY_VERIFY_WITH_TIMEOUT(!helper->isVisible(), 3000);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(d2).toString(), QStringLiteral("25"), 5000);

        // 4. Top-right 'X' closes for current edit ONLY; keeps setting ON for next edit
        const QModelIndex d3 = model->index(2, 3);
        grid->setCurrentIndex(d3);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(d3), 5000);
        grid->edit(d3);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);

        auto *closeBtn = helper->findChild<QToolButton *>(QStringLiteral("functionHelperCloseButton"));
        QVERIFY(closeBtn != nullptr);
        closeBtn->click();
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());
        // Cell edit remains open and active
        QVERIFY(grid->findChild<QLineEdit *>() == cellEditor);
        QCOMPARE(cellEditor->text(), QStringLiteral("=SUM("));
        auto cancelActiveCellEdit = [&](FormulaLineEdit *ed) {
            if (ed) {
                QTest::keyClick(ed, Qt::Key_Escape);
            }
            QTRY_VERIFY_WITH_TIMEOUT(grid->findChild<QLineEdit *>() == nullptr, 3000);
        };
        // Cancel edit via Escape
        cancelActiveCellEdit(cellEditor);

        // Next function edit MUST still show helper because 'X' did not disable setting
        grid->edit(d3);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);

        // 5. Unchecking "Show on function edit" persists OFF and suppresses future edits
        auto *showToggle = helper->findChild<QCheckBox *>(QStringLiteral("functionHelperShowOnEdit"));
        auto *disabledNote = helper->findChild<QLabel *>(QStringLiteral("functionHelperDisabledNote"));
        QVERIFY(showToggle != nullptr && disabledNote != nullptr);
        QVERIFY(showToggle->isChecked());
        showToggle->setChecked(false);
        QCoreApplication::processEvents();
        QVERIFY(!showToggle->isChecked());
        QVERIFY(disabledNote->isVisible());
        // Persisted immediately in QSettings
        QVERIFY(!AppSettings(options.viewStatePath + QStringLiteral(".ui.ini")).showFunctionHelperOnEdit());

        // Close edit and start another function edit -> helper MUST NOT open automatically
        closeBtn->click();
        QCoreApplication::processEvents();
        cancelActiveCellEdit(cellEditor);

        grid->edit(d3);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM("));
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());

        // On-demand summon still works when auto-open is OFF
        auto *summonAction = window.findChild<QAction *>(QStringLiteral("functionHelperAction"));
        QVERIFY(summonAction != nullptr);
        summonAction->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        closeBtn->click();
        QCoreApplication::processEvents();
        cancelActiveCellEdit(cellEditor);

        // 6. Re-enable via App Settings dialog (appSettingsAction)
        auto *settingsAction = window.findChild<QAction *>(QStringLiteral("appSettingsAction"));
        QVERIFY(settingsAction != nullptr);
        QCOMPARE(settingsAction->menuRole(), QAction::PreferencesRole);
        bool reenabledThroughDialog = false;
        QTimer modalPoller;
        modalPoller.setInterval(15);
        connect(&modalPoller, &QTimer::timeout, &window, [&] {
            if (auto *dlg = qobject_cast<AppSettingsDialog *>(QApplication::activeModalWidget())) {
                if (auto *cb = dlg->findChild<QCheckBox *>(QStringLiteral("settingsShowFunctionHelperCheckbox"))) {
                    if (!cb->isChecked()) {
                        cb->setChecked(true);
                        reenabledThroughDialog = true;
                    }
                }
                dlg->accept();
            }
        });
        modalPoller.start();
        settingsAction->trigger();
        modalPoller.stop();
        QVERIFY(reenabledThroughDialog);
        QVERIFY(AppSettings(options.viewStatePath + QStringLiteral(".ui.ini")).showFunctionHelperOnEdit());

        // Start another function edit -> helper opens automatically again!
        grid->edit(d3);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        // Cancel edit via single Escape from cell editor
        cancelActiveCellEdit(cellEditor);

        // 7. Autocomplete Tab acceptance opens Function Helper + nested call switches to inner function
        grid->edit(d3);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=VL"));
        QTRY_VERIFY_WITH_TIMEOUT(cellEditor->completionVisible(), 3000);
        QTest::keyClick(cellEditor, Qt::Key_Tab);
        QCoreApplication::processEvents();
        QCOMPARE(cellEditor->text(), QStringLiteral("=VLOOKUP("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("VLOOKUP"));
        // Type nested SUM( -> helper switches from VLOOKUP to SUM
        QTest::keyClicks(cellEditor, QStringLiteral("SUM("));
        QCoreApplication::processEvents();
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("SUM"));
        cancelActiveCellEdit(cellEditor);

        // 8. Formula Bar (m_source) workflow: focus moves to helper without losing m_sourceFormulaEditing
        const QModelIndex d4 = model->index(3, 3);
        grid->setCurrentIndex(d4);
        QTRY_VERIFY_WITH_TIMEOUT(source->isEnabled(), 5000);
        source->setFocus();
        source->selectAll();
        QTest::keyClicks(source, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("SUM"));
        auto *sumP0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        QVERIFY(sumP0 != nullptr);
        sumP0->setFocus();
        QCoreApplication::processEvents();
        QTest::keyClicks(sumP0, QStringLiteral("B1:B2"));
        QCOMPARE(source->text(), QStringLiteral("=SUM(B1:B2"));
        applyBtn = helper->findChild<QPushButton *>(QStringLiteral("functionHelperApplyButton"));
        QVERIFY(applyBtn != nullptr);
        applyBtn->click();
        QTRY_VERIFY_WITH_TIMEOUT(!helper->isVisible(), 3000);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(d4).toString(), QStringLiteral("35"), 5000);

        // 9. Unclosed quotes/parens in closed nested formula + outer breadcrumb switching
        const QModelIndex d5 = model->index(4, 3);
        grid->setCurrentIndex(d5);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(d5), 5000);
        grid->edit(d5);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=IF(SUM(B1:B2)>0, \"Yes\", \"No\")"));
        cellEditor->setCursorPosition(10); // inside SUM(B1:B2)
        QCoreApplication::processEvents();
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("SUM"));

        auto *innerP0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        QVERIFY(innerP0 != nullptr);
        QTest::mouseClick(innerP0, Qt::LeftButton);
        innerP0->selectAll();
        // Type unbalanced paren and quote -> outer formula suffix must stay intact
        QTest::keyClicks(innerP0, QStringLiteral("(B1:B2"));
        QCOMPARE(cellEditor->text(), QStringLiteral("=IF(SUM((B1:B2)>0, \"Yes\", \"No\")"));
        QTest::keyClicks(innerP0, QStringLiteral(")"));
        QCOMPARE(cellEditor->text(), QStringLiteral("=IF(SUM((B1:B2))>0, \"Yes\", \"No\")"));

        // Click outer IF breadcrumb -> edits IF's arguments cleanly
        auto *ifCrumb = helper->findChild<QToolButton *>(QStringLiteral("functionHelperBreadcrumb_0"));
        QVERIFY(ifCrumb != nullptr);
        QCOMPARE(ifCrumb->text(), QStringLiteral("IF"));
        ifCrumb->click();
        QCoreApplication::processEvents();
        QCOMPARE(helper->activeFunctionName(), QStringLiteral("IF"));
        auto *ifTrue = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1"));
        QVERIFY(ifTrue != nullptr);
        QTest::mouseClick(ifTrue, Qt::LeftButton);
        ifTrue->selectAll();
        QTest::keyClicks(ifTrue, QStringLiteral("\"Great"));
        QCOMPARE(cellEditor->text(), QStringLiteral("=IF(SUM((B1:B2))>0, \"Great, \"No\")"));
        QTest::keyClicks(ifTrue, QStringLiteral("\""));
        QCOMPARE(cellEditor->text(), QStringLiteral("=IF(SUM((B1:B2))>0, \"Great\", \"No\")"));
        cancelActiveCellEdit(cellEditor);

        // 10. Expression-prefix grid pointing ("B1 + ") + Shift+Click + direct cellEditor click disarms helper
        grid->edit(d5);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        auto *exprP0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        QVERIFY(exprP0 != nullptr);
        QTest::mouseClick(exprP0, Qt::LeftButton);
        QTest::keyClicks(exprP0, QStringLiteral("B1 + "));
        QCOMPARE(exprP0->text(), QStringLiteral("B1 + "));

        // Click B2 -> inserts after "B1 + "
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::NoModifier, b2Rect.center());
        QCoreApplication::processEvents();
        QCOMPARE(exprP0->text(), QStringLiteral("B1 + B2"));
        // Correction click A1 -> replaces only B2, preserving "B1 + "
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::NoModifier, a1Rect.center());
        QCoreApplication::processEvents();
        QCOMPARE(exprP0->text(), QStringLiteral("B1 + A1"));
        // Shift+Click B2 -> extends A1 to A1:B2 while preserving "B1 + "
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ShiftModifier, b2Rect.center());
        QCoreApplication::processEvents();
        QCOMPARE(exprP0->text(), QStringLiteral("B1 + A1:B2"));

        // Direct click back on cellEditor disarms helper parameter targeting
        QTest::mouseClick(cellEditor, Qt::LeftButton);
        QCoreApplication::processEvents();
        QVERIFY(!helper->hasActiveParameterTarget());
        cancelActiveCellEdit(cellEditor);

        // 11. 64 KiB UTF-8 guard in helper edits leaves editor untouched
        grid->edit(d5);
        cellEditor = dynamic_cast<FormulaLineEdit *>(grid->findChild<QLineEdit *>());
        QVERIFY(cellEditor != nullptr);
        cellEditor->setFocus();
        QTest::keyClicks(cellEditor, QStringLiteral("=SUM(A1)"));
        cellEditor->setCursorPosition(6);
        QCoreApplication::processEvents();
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        const QString beforeBig = cellEditor->text();
        // Multi-byte UTF-8 string (~66 KiB) exceeds the 64 KiB UTF-8 guard
        helper->setParameterValue(0, QString(22000, QChar(0x2603)), -1, true);
        QCoreApplication::processEvents();
        QCOMPARE(cellEditor->text(), beforeBig);
        auto *statusLabel = window.findChild<QLabel *>(QStringLiteral("status"));
        if (statusLabel) {
            QVERIFY(statusLabel->text().contains(QStringLiteral("64 KiB")));
        }
        cancelActiveCellEdit(cellEditor);

        // 12. Formula-bar focus loss to address box hides helper (both from m_source and from helper field)
        auto *address = window.findChild<QLineEdit *>(QStringLiteral("address"));
        QVERIFY(address != nullptr);
        QTest::mouseClick(source, Qt::LeftButton);
        source->selectAll();
        QTest::keyClicks(source, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        window.activateWindow();
        Q_UNUSED(QTest::qWaitForWindowActive(&window, 2000));
        QTest::mouseClick(address, Qt::LeftButton);
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());

        // Focus from helper field to address box also hides helper
        window.activateWindow();
        Q_UNUSED(QTest::qWaitForWindowActive(&window, 2000));
        QTest::mouseClick(source, Qt::LeftButton);
        source->selectAll();
        QTest::keyClicks(source, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        auto *fP0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        QVERIFY(fP0 != nullptr);
        window.activateWindow();
        Q_UNUSED(QTest::qWaitForWindowActive(&window, 2000));
        QTest::mouseClick(fP0, Qt::LeftButton);
        QCoreApplication::processEvents();
        QVERIFY(helper->isVisible());
        QTest::mouseClick(address, Qt::LeftButton);
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());
        QTest::mouseClick(source, Qt::LeftButton);
        QTest::keyClick(source, Qt::Key_Escape);
        QCoreApplication::processEvents();

        // 13. fxButton inside unknown function falls through to FunctionHelpDialog
        auto *fxBtn = window.findChild<QToolButton *>(QStringLiteral("formulaFxButton"));
        QVERIFY(fxBtn != nullptr);
        source->setFocus();
        source->selectAll();
        QTest::keyClicks(source, QStringLiteral("=NOTAFUNCTION("));
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());
        bool helpDialogOpened = false;
        QTimer helpPoller;
        helpPoller.setInterval(15);
        connect(&helpPoller, &QTimer::timeout, &window, [&] {
            if (auto *dlg = dynamic_cast<FunctionHelpDialog *>(QApplication::activeModalWidget())) {
                helpDialogOpened = true;
                dlg->reject();
            }
        });
        helpPoller.start();
        fxBtn->click();
        QTRY_VERIFY_WITH_TIMEOUT(helpDialogOpened, 5000);
        helpPoller.stop();
        QVERIFY(!helper->isVisible());
        source->setFocus();
        QTest::keyClick(source, Qt::Key_Escape);
        QCoreApplication::processEvents();

        // 14. Cross-sheet grid pointing from a helper parameter field
        window.submit({{QStringLiteral("action"), QStringLiteral("sheet_add")},
                       {QStringLiteral("name"), QStringLiteral("Sheet2")}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 5, 10000);
        auto *tabs = window.findChild<QTabBar *>(QStringLiteral("sheets"));
        QVERIFY(tabs != nullptr && tabs->count() >= 2);
        tabs->setCurrentIndex(0);
        QCoreApplication::processEvents();

        grid->setCurrentIndex(d5);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(d5), 5000);
        source->setFocus();
        source->selectAll();
        QTest::keyClicks(source, QStringLiteral("=SUM("));
        QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(), 3000);
        auto *csP0 = helper->findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
        QVERIFY(csP0 != nullptr);
        QTest::mouseClick(csP0, Qt::LeftButton);
        QCoreApplication::processEvents();
        // Switch to Sheet2 while param field is active target -> helper stays open
        tabs->setCurrentIndex(1);
        QCoreApplication::processEvents();
        QVERIFY(helper->isVisible());
        const QRect s2a1 = grid->visualRect(model->index(0, 0));
        QVERIFY(s2a1.isValid());
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::NoModifier, s2a1.center());
        QCoreApplication::processEvents();
        QVERIFY2(csP0->text().contains(QStringLiteral("Sheet2")) && csP0->text().contains(QStringLiteral("A1")),
                 qPrintable(csP0->text()));
        QVERIFY(source->text().contains(QStringLiteral("Sheet2")));
        source->setFocus();
        QTest::keyClick(source, Qt::Key_Escape);
        QCoreApplication::processEvents();
        QVERIFY(!helper->isVisible());
    }
};

QTEST_MAIN(FunctionHelperTests)
#include "test_function_helper.moc"
