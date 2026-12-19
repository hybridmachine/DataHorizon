// SPDX-License-Identifier: GPL-3.0-only
#include "mainwindow.h"
#include "sheetgeometry.h"
#include "frozenpanes.h"
#include <QAction>
#include <QApplication>
#include <QClipboard>
#include <QColorDialog>
#include <QDialog>
#include <QDialogButtonBox>
#include <QInputDialog>
#include <QLabel>
#include <QListWidget>
#include <QMessageBox>
#include <QMimeData>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QSignalSpy>
#include <QStandardItemModel>
#include <QTabBar>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>

namespace {

void waitWorkbookOpened(MainWindow &window, const QString &path, bool create, bool readonly = false)
{
    QSignalSpy opened(&window, &MainWindow::workbookReady);
    QSignalSpy geom(&window, &MainWindow::sheetGeometryLoaded);
    QSignalSpy pres(&window, &MainWindow::sheetPresentationLoaded);
    window.openBook(path, create, readonly);
    QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= 1, 15000);
    QTRY_VERIFY_WITH_TIMEOUT(geom.count() >= 1, 10000);
    QTRY_VERIFY_WITH_TIMEOUT(pres.count() >= 1, 10000);
}

void startWindow(MainWindow &window)
{
    window.show();
    QSignalSpy ready(&window, &MainWindow::serviceReady);
    QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 15000);
}

} // namespace

class GeometryDesktopTests : public QObject {
    Q_OBJECT

private slots:
    void sheetGeometryUnitTests()
    {
        // 1. Merge index, anchor lookup, selection expansion, and stepping.
        SheetGeometry geom;
        geom.setMerges(QJsonArray{
            QJsonArray{1, 1, 2, 2}, // A1:B2
            QJsonArray{2, 3, 3, 4}, // C2:D3
        });
        QCOMPARE(geom.count(), 2);
        QVERIFY(geom.mergeContaining(1, 1).has_value());
        QVERIFY(geom.mergeContaining(2, 2).has_value());
        QVERIFY(!geom.mergeContaining(1, 3).has_value());
        QVERIFY(!geom.isCovered(1, 1));
        QVERIFY(geom.isCovered(1, 2));
        QVERIFY(geom.isCovered(2, 1));
        QCOMPARE(geom.anchorFor(2, 2), (QPair<int, int>{1, 1}));
        QCOMPARE(geom.anchorFor(3, 4), (QPair<int, int>{2, 3}));
        QCOMPARE(geom.anchorFor(5, 5), (QPair<int, int>{5, 5}));

        // Chained fixed-point selection expansion: selecting B2:C2 intersects A1:B2 and C2:D3 -> A1:D3!
        const MergeRange expanded = geom.expandSelection(2, 2, 2, 3);
        QCOMPARE(expanded, (MergeRange{1, 1, 3, 4}));

        // Stepping across merges.
        QCOMPARE(geom.stepCell(1, 1, 0, 1), (QPair<int, int>{1, 3})); // Right from A1:B2 -> C1
        QCOMPARE(geom.stepCell(1, 1, 1, 0), (QPair<int, int>{3, 1})); // Down from A1:B2 -> A3
        QCOMPARE(geom.stepCell(3, 2, -1, 0), (QPair<int, int>{1, 1})); // Up from B3 into A1:B2 -> anchor A1
        QCOMPARE(geom.stepCell(2, 5, 0, -1), (QPair<int, int>{2, 3})); // Left from E2 into C2:D3 -> anchor C2

        // 2. Span clamping on FrozenPrefixModel.
        QStandardItemModel src(10, 10);
        FrozenPrefixModel topModel(&src, 2, -1);
        QTableView view;
        view.setModel(&topModel);
        SheetGeometry::applySpansToView(&view, QList<MergeRange>{{1, 1, 5, 3}, {4, 1, 6, 2}}, false);
        QCOMPARE(view.rowSpan(0, 0), 2);
        QCOMPARE(view.columnSpan(0, 0), 3);
        SheetGeometry::applySpansToView(&view, QList<MergeRange>{{1, 1, 5, 3}}, true); // projected clears spans
        QCOMPARE(view.rowSpan(0, 0), 1);
        QCOMPARE(view.columnSpan(0, 0), 1);

        // 3. Presentation RLE decode/encode & interval ops.
        QJsonObject raw{
            {"default_row_height", 32},
            {"default_column_width", 140},
            {"row_ranges", QJsonArray{QJsonArray{0, 4, 48}, QJsonArray{10, 2000, 60}}},
            {"column_ranges", QJsonArray{QJsonValue(QJsonArray{1, 3, 180})}},
            {"hidden_row_ranges", QJsonArray{QJsonArray{5, 8}, QJsonArray{100, 5000}}},
            {"hidden_column_ranges", QJsonArray{QJsonValue(QJsonArray{4, 5})}},
            {"frozen_rows", 30},
            {"frozen_columns", 12},
        };
        SheetPresentation pres = SheetPresentation::decode(raw);
        QCOMPARE(pres.defaultRowHeight, 32);
        QCOMPARE(pres.defaultColumnWidth, 140);
        QCOMPARE(pres.rowHeight(0), 48);
        QCOMPARE(pres.rowHeight(5), 32);
        QCOMPARE(pres.rowHeight(1500), 60);
        QCOMPARE(pres.columnWidth(2), 180);
        QCOMPARE(pres.columnWidth(0), 140);
        QVERIFY(pres.isRowHidden(6));
        QVERIFY(pres.isRowHidden(2500));
        QVERIFY(!pres.isRowHidden(9));
        QVERIFY(pres.intersectsHidden(1, 5, 1, 5)); // col 5 -> 0-based col 4 is hidden
        QVERIFY(!pres.intersectsHidden(1, 1, 4, 4));
        QCOMPARE(pres.frozenRows, 30);
        QCOMPARE(pres.frozenColumns, 12);

        // Unhiding middle of an interval splits cleanly.
        pres.unhideRow(6);
        QVERIFY(pres.isRowHidden(5));
        QVERIFY(!pres.isRowHidden(6));
        QVERIFY(pres.isRowHidden(7));

        // Encoding large intervals uses v10 RLE keys automatically; round-trips identically.
        const QJsonObject encoded = pres.encode();
        QVERIFY(encoded.contains("row_ranges"));
        QVERIFY(encoded.contains("hidden_row_ranges"));
        QCOMPARE(encoded["default_row_height"].toInt(), 32);
        QCOMPARE(encoded["frozen_rows"].toInt(), 30);
        const SheetPresentation roundTrip = SheetPresentation::decode(encoded);
        QCOMPARE(roundTrip, pres);
    }

    void mergeCenterDiscardConfirmUnmergeAndCopyPaste()
    {
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath("views.ini");
        MainWindow window(options);
        startWindow(window);
        waitWorkbookOpened(window, temp.filePath("merges.dhwb"), true);

        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.submit({{"action", "edit"}, {"cells", QJsonArray{
            QJsonObject{{"row", 1}, {"col", 1}, {"source", "Header"}},
            QJsonObject{{"row", 1}, {"col", 2}, {"source", "DropMe"}},
            QJsonObject{{"row", 2}, {"col", 1}, {"source", "AlsoDrop"}}
        }}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *model = window.model();
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);

        // 1. Trigger Merge & Center -> MERGE_DISCARD_REQUIRED dialog -> Cancel.
        bool cancelDialogSeen = false;
        QTimer cancelTimer;
        cancelTimer.setInterval(20);
        connect(&cancelTimer, &QTimer::timeout, &window, [&] {
            for (auto *box : window.findChildren<QMessageBox *>("mergeDiscardReview")) {
                if (box->isVisible()) {
                    cancelTimer.stop();
                    cancelDialogSeen = true;
                    QVERIFY(box->text().contains("2 non-anchor cells"));
                    QVERIFY(box->text().contains("B1"));
                    box->button(QMessageBox::Cancel)->click();
                    break;
                }
            }
        });
        cancelTimer.start();
        QSignalSpy finished(&window, &MainWindow::operationFinished);
        window.findChild<QAction *>("mergeCenterAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(finished.count(), 1, 10000);
        QVERIFY(cancelDialogSeen);
        QCOMPARE(finished.first().first().toBool(), false);
        QVERIFY(window.sheetGeometry().isEmpty());

        // 2. Trigger Merge & Center again -> Confirm discard.
        bool confirmDialogSeen = false;
        QTimer confirmTimer;
        confirmTimer.setInterval(20);
        connect(&confirmTimer, &QTimer::timeout, &window, [&] {
            for (auto *box : window.findChildren<QMessageBox *>("mergeDiscardReview")) {
                if (box->isVisible()) {
                    confirmTimer.stop();
                    confirmDialogSeen = true;
                    if (auto *btn = box->findChild<QPushButton *>("confirmMergeDiscard")) {
                        btn->click();
                    }
                    break;
                }
            }
        });
        confirmTimer.start();
        window.findChild<QAction *>("mergeCenterAction")->trigger();
        QTRY_VERIFY2_WITH_TIMEOUT(window.sheetGeometry().count() == 1,
            qPrintable("issues=" + window.findChild<QPlainTextEdit *>("operationIssues")->toPlainText()
                       + " status=" + window.findChild<QLabel *>("storageStatus")->text()
                       + " mergeCount=" + QString::number(window.sheetGeometry().count())),
            10000);
        QVERIFY(confirmDialogSeen);
        QCOMPARE(grid->rowSpan(0, 0), 2);
        QCOMPARE(grid->columnSpan(0, 0), 2);
        // The retained header text already matches while the merged style is loading.
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(model->index(0, 0)), 5000);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(0, 0)).toString(), QString("Header"), 5000);
        QCOMPARE(model->cell(model->index(0, 0))["style"].toObject()["align"].toString(), QString("center"));

        // 3. Keyboard navigation skips over merged span cleanly.
        grid->setCurrentIndex(model->index(0, 0));
        grid->setFocus();
        QTest::keyClick(grid, Qt::Key_Right);
        QCOMPARE(grid->currentIndex(), model->index(0, 2)); // C1
        grid->setCurrentIndex(model->index(0, 0));
        QTest::keyClick(grid, Qt::Key_Down);
        QCOMPARE(grid->currentIndex(), model->index(2, 0)); // A3

        // 4. Formatting a selected merged range skips covered cells and commits cleanly.
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        const int beforeFmt = opened.count();
        window.findChild<QAction *>("allBordersAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), beforeFmt + 1, 10000);

        // 5. Copy & Paste preserves the merged range at D1:E2.
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        window.findChild<QAction *>("copyAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->mimeData()
            && QApplication::clipboard()->mimeData()->hasFormat("application/x-datahorizon-cells"), 5000);

        grid->setCurrentIndex(model->index(0, 3));
        grid->selectionModel()->select(QItemSelection(model->index(0, 3), model->index(0, 3)),
                                       QItemSelectionModel::ClearAndSelect);
        window.findChild<QAction *>("pasteAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 2, 10000);
        QCOMPARE(grid->rowSpan(0, 3), 2);
        QCOMPARE(grid->columnSpan(0, 3), 2);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(0, 3)).toString(), QString("Header"), 5000);

        // 6. Unmerge A1:B2 removes span and retains anchor value.
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        window.findChild<QAction *>("unmergeCellsAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 1, 10000);
        QCOMPARE(grid->rowSpan(0, 0), 1);
        QCOMPARE(grid->columnSpan(0, 0), 1);
        QCOMPARE(grid->rowSpan(0, 3), 2);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(0, 0)).toString(), QString("Header"), 5000);
    }

    void frozenPanesSpansAndRaisedBounds()
    {
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath("views.ini");
        MainWindow window(options);
        window.resize(1400, 900);
        startWindow(window);
        waitWorkbookOpened(window, temp.filePath("frozen-spans.dhwb"), true);

        // Create merges: A1:C2 (crosses freeze col boundary) and D3:F4 (in scrolling body).
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.submit({{"action", "merge_cells"}, {"r1", 1}, {"c1", 1}, {"r2", 2}, {"c2", 3}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);
        window.submit({{"action", "merge_cells"}, {"r1", 3}, {"c1", 4}, {"r2", 4}, {"c2", 6}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 2, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *top = window.findChild<QTableView *>("frozenTopRow");
        auto *corner = window.findChild<QTableView *>("frozenCorner");
        auto *model = window.model();

        // Freeze at C3 (2 frozen rows, 2 frozen columns).
        grid->setCurrentIndex(model->index(2, 2));
        window.findChild<QAction *>("freezePanesAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(corner->isVisible(), 5000);
        QCOMPARE(corner->rowSpan(0, 0), 2);
        QCOMPARE(corner->columnSpan(0, 0), 2); // Clamped to corner's 2 columns
        QCOMPARE(top->rowSpan(0, 0), 2);
        QCOMPARE(top->columnSpan(0, 0), 3); // Full 3 columns in top frozen pane
        QCOMPARE(grid->rowSpan(2, 3), 2);
        QCOMPARE(grid->columnSpan(2, 3), 3);

        // Navigating right from A1 in frozen corner skips across A1:C2 to D1 in top pane.
        grid->setCurrentIndex(model->index(0, 0));
        corner->setFocus();
        QTest::keyClick(corner, Qt::Key_Right);
        QCOMPARE(grid->currentIndex(), model->index(0, 3)); // D1

        // Bounds check: > 64 rows / 26 columns rejects with the raised 64/26 message.
        grid->setCurrentIndex(model->index(65, 27));
        window.findChild<QAction *>("freezePanesAction")->trigger();
        QVERIFY(window.findChild<QPlainTextEdit *>("operationIssues")->toPlainText().contains("64 rows and 26 columns"));
    }

    void nativeFirstPresentationSyncAndSubtotalRecalc()
    {
        QTemporaryDir temp;
        const QString path = temp.filePath("native-pres.dhwb");

        // Window 1: populate values + SUBTOTAL(109), hide row 2, resize row 1, change default col width.
        {
            StartupOptions opt1;
            opt1.automaticWorkbook = false;
            opt1.viewStatePath = temp.filePath("views1.ini");
            MainWindow win1(opt1);
            startWindow(win1);
            waitWorkbookOpened(win1, path, true);

            QSignalSpy opened(&win1, &MainWindow::workbookReady);
            win1.submit({{"action", "edit"}, {"cells", QJsonArray{
                QJsonObject{{"row", 1}, {"col", 1}, {"source", "10"}},
                QJsonObject{{"row", 2}, {"col", 1}, {"source", "20"}},
                QJsonObject{{"row", 3}, {"col", 1}, {"source", "30"}},
                QJsonObject{{"row", 4}, {"col", 1}, {"source", "=SUBTOTAL(109,A1:A3)"}},
            }}});
            QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);
            auto *grid = win1.findChild<QTableView *>("grid");
            auto *model = win1.model();
            QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(3, 0)).toString(), QString("60"), 5000);

            // Hide row 2 -> auto-commits native presentation -> live SUBTOTAL(109) recalculates to 40!
            const int beforeHide = opened.count();
            grid->selectRow(1);
            win1.findChild<QAction *>("hideRowsAction")->trigger();
            QVERIFY(grid->isRowHidden(1));
            QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeHide + 1, 10000);
            QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(3, 0)).toString(), QString("40"), 10000);

            // Resize row 1 via dialog -> auto-commits native presentation.
            grid->selectRow(0);
            const int beforeRow = opened.count();
            QTimer::singleShot(25, [] {
                if (auto *dlg = qobject_cast<QInputDialog *>(QApplication::activeModalWidget())) {
                    dlg->setIntValue(58);
                    dlg->accept();
                }
            });
            win1.findChild<QAction *>("rowHeightAction")->trigger();
            QCOMPARE(grid->rowHeight(0), 58);
            QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeRow + 1, 10000);

            // Change default column width via dialog -> auto-commits native presentation.
            const int beforeDef = opened.count();
            QTimer::singleShot(25, [] {
                if (auto *dlg = qobject_cast<QInputDialog *>(QApplication::activeModalWidget())) {
                    dlg->setIntValue(148);
                    dlg->accept();
                }
            });
            win1.findChild<QAction *>("defaultColumnWidthAction")->trigger();
            QCOMPARE(grid->columnWidth(5), 148);
            QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeDef + 1, 10000);
        }

        // Window 2: brand-new empty QSettings file -> auto-loads native presentation!
        {
            StartupOptions opt2;
            opt2.automaticWorkbook = false;
            opt2.viewStatePath = temp.filePath("views2-empty.ini");
            MainWindow win2(opt2);
            startWindow(win2);
            waitWorkbookOpened(win2, path, false, false);

            auto *grid = win2.findChild<QTableView *>("grid");
            auto *model = win2.model();
            QTRY_VERIFY_WITH_TIMEOUT(grid->isRowHidden(1), 5000);
            QCOMPARE(grid->rowHeight(0), 58);
            QCOMPARE(grid->columnWidth(5), 148);
            QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(3, 0)).toString(), QString("40"), 5000);

            // Show hidden rows -> auto-commits native presentation -> SUBTOTAL(109) returns to 60!
            QSignalSpy ops(&win2, &MainWindow::operationFinished);
            win2.findChild<QPushButton *>("showHiddenButton")->click();
            QVERIFY(!grid->isRowHidden(1));
            QTRY_VERIFY_WITH_TIMEOUT(ops.count() >= 1, 10000);
            QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(3, 0)).toString(), QString("60"), 10000);
        }
    }

    void sheetTabColorsHideAndUnhideUx()
    {
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath("views.ini");
        MainWindow window(options);
        startWindow(window);
        waitWorkbookOpened(window, temp.filePath("tabs.dhwb"), true);

        auto *tabs = window.findChild<QTabBar *>("sheets");
        auto *hideAct = window.findChild<QAction *>("hideSheetAction");
        auto *unhideAct = window.findChild<QAction *>("unhideSheetAction");
        auto *clearColorAct = window.findChild<QAction *>("clearSheetTabColorAction");

        // Single visible sheet: Hide is disabled (R8), Unhide is disabled, Clear Tab Color is disabled.
        QCOMPARE(tabs->count(), 1);
        QVERIFY(!hideAct->isEnabled());
        QVERIFY(!unhideAct->isEnabled());
        QVERIFY(!clearColorAct->isEnabled());

        // Add Sheet2 -> Hide becomes enabled.
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.submit({{"action", "sheet_add"}, {"name", "Sheet2"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);
        QCOMPARE(tabs->count(), 2);
        QVERIFY(hideAct->isEnabled());

        // Set tab color on Sheet1 via sheet_properties_set -> Clear Tab Color becomes enabled.
        const QString sheet1Id = tabs->tabData(0).toString();
        window.submit({{"action", "sheet_properties_set"}, {"sheet", sheet1Id}, {"tab_color", "#2563EB"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);
        QVERIFY(tabs->findChild<QObject *>("dhSheetTabColorOverlay") != nullptr);
        QVERIFY(clearColorAct->isEnabled());

        // Clear tab color via action.
        clearColorAct->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);
        QVERIFY(!clearColorAct->isEnabled());

        // Switch to Sheet2 and hide it via Hide sheet action.
        tabs->setCurrentIndex(1);
        hideAct->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 10000);
        QCOMPARE(tabs->count(), 1);
        QCOMPARE(tabs->tabText(0), QString("Sheet1"));
        QVERIFY(!hideAct->isEnabled()); // R8: cannot hide last visible sheet
        QVERIFY(unhideAct->isEnabled());

        // Unhide Sheet2 via Unhide sheet dialog.
        QTimer unhideTimer;
        unhideTimer.setInterval(20);
        connect(&unhideTimer, &QTimer::timeout, &window, [&] {
            if (auto *dlg = window.findChild<QDialog *>("unhideSheetDialog")) {
                unhideTimer.stop();
                auto *list = dlg->findChild<QListWidget *>("hiddenSheetsList");
                QVERIFY(list && list->count() == 1);
                QCOMPARE(list->item(0)->text(), QString("Sheet2"));
                dlg->accept();
            }
        });
        unhideTimer.start();
        unhideAct->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 5, 10000);
        QCOMPARE(tabs->count(), 2);
        QCOMPARE(tabs->tabText(tabs->currentIndex()), QString("Sheet2"));
        QVERIFY(hideAct->isEnabled());
        QVERIFY(!unhideAct->isEnabled());

        // Move sheet left with a hidden sheet present preserves all sheets in reorder.
        window.submit({{"action", "sheet_add"}, {"name", "Sheet3"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 6, 10000);
        tabs->setCurrentIndex(1); // Sheet2
        hideAct->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 7, 10000);
        QCOMPARE(tabs->count(), 2); // Sheet1, Sheet3
        tabs->setCurrentIndex(1); // Sheet3
        QAction *moveLeft = nullptr;
        for (auto *act : window.findChildren<QAction *>()) {
            if (act->text() == tr("Move sheet left")) { moveLeft = act; break; }
        }
        QVERIFY(moveLeft != nullptr);
        moveLeft->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 8, 10000);
        QCOMPARE(tabs->tabText(0), QString("Sheet3"));
        QCOMPARE(tabs->tabText(1), QString("Sheet1"));
        QVERIFY(unhideAct->isEnabled()); // Sheet2 is still present & hidden!
    }

    void shiftSelectionHiddenMergeNavAndRelationalToggle()
    {
        // Unit check: stepCell skips hidden anchor column without hanging or drifting.
        SheetGeometry geom;
        geom.setMerges(QJsonArray{QJsonValue(QJsonArray{2, 1, 3, 2})}); // A2:B3
        SheetPresentation pres;
        pres.hideColumns(0, 0); // Column A hidden
        // Moving down from B1 should skip A2:B3 (hidden anchor col A) and land on B4.
        QCOMPARE(geom.stepCell(1, 2, 1, 0, 1048576, 16384, &pres), (QPair<int, int>{4, 2}));
        // Moving up from A5 across hidden row 4 into unhidden A3 (if A not hidden):
        SheetPresentation presRow;
        presRow.hideRows(3, 3); // row 4 hidden
        QCOMPARE(geom.stepCell(5, 1, -1, 0, 1048576, 16384, &presRow), (QPair<int, int>{2, 1})); // lands on A2:B3 anchor A2!
        // Shift+Right extend from A2:B3 advances past merge to C2.
        QCOMPARE(geom.stepExtend(2, 1, 0, 1, 1048576, 16384), (QPair<int, int>{2, 3}));

        // End-to-end: Shift+Right in frozen & unfrozen panes, clearCells on merge,
        // relational workbench toggle preserving spans, and Undo presentation from another sheet.
        QTemporaryDir temp;
        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath("views.ini");
        MainWindow window(options);
        startWindow(window);
        waitWorkbookOpened(window, temp.filePath("edge-cases.dhwb"), true);

        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.submit({{"action", "edit"}, {"cells", QJsonArray{
            QJsonObject{{"row", 1}, {"col", 1}, {"source", "Keep"}},
            QJsonObject{{"row", 4}, {"col", 4}, {"source", "D4"}},
            QJsonObject{{"row", 4}, {"col", 5}, {"source", "E4Populated"}},
        }}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);
        window.submit({{"action", "merge_cells"}, {"r1", 1}, {"c1", 1}, {"r2", 2}, {"c2", 2}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 1, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *model = window.model();

        // 1. Unfrozen Shift+Right from merged A1:B2 extends selection to A1:C2 (not trapped!).
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        grid->setFocus();
        QTest::keyClick(grid, Qt::Key_Right, Qt::ShiftModifier);
        QCOMPARE(grid->selectionModel()->selection().first().right(), 2); // Column C!

        // 2. Frozen Shift+Right from merged A1:B2 in frozenCorner extends to A1:C2 (not trapped!).
        grid->setCurrentIndex(model->index(2, 2));
        const int beforeFreeze = opened.count();
        window.findChild<QAction *>("freezePanesAction")->trigger();
        auto *corner = window.findChild<QTableView *>("frozenCorner");
        QTRY_VERIFY_WITH_TIMEOUT(corner->isVisible(), 5000);
        QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeFreeze + 1, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 1, 10000);
        grid->setCurrentIndex(model->index(0, 0));
        corner->setFocus();
        QTest::keyClick(corner, Qt::Key_Right, Qt::ShiftModifier);
        QCOMPARE(grid->selectionModel()->selection().first().right(), 2); // Column C!

        // 3. Toggle Tables & SQL -> Sheets preserves spans and frozen panes!
        window.findChild<QAction *>("relationalWorkbenchAction")->trigger();
        QTest::qWait(50);
        auto *returnBtn = window.findChild<QPushButton *>("returnToSheets");
        QVERIFY(returnBtn != nullptr);
        returnBtn->click();
        QTRY_VERIFY_WITH_TIMEOUT(corner->isVisible(), 5000);
        QCOMPARE(grid->rowSpan(0, 0), 2);
        QCOMPARE(grid->columnSpan(0, 0), 2);
        QCOMPARE(corner->rowSpan(0, 0), 2);
        QCOMPARE(corner->columnSpan(0, 0), 2);

        // 4. Clear contents on merged A1:B2 succeeds without MERGED_CELL_COVERED.
        const int beforeUnfreeze = opened.count();
        window.findChild<QAction *>("unfreezePanesAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeUnfreeze + 1, 10000);
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        const int beforeClear = opened.count();
        window.findChild<QAction *>("clearContentsAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), beforeClear + 1, 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model->data(model->index(0, 0)).toString(), QString(), 5000);

        // 5. Paste formats of merged A1:B2 onto populated D4:E5 opens mergeDiscardReview dialog!
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(1, 1)),
                                       QItemSelectionModel::ClearAndSelect);
        window.findChild<QAction *>("copyAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->mimeData()
            && QApplication::clipboard()->mimeData()->hasFormat("application/x-datahorizon-cells"), 5000);
        grid->setCurrentIndex(model->index(3, 3));
        grid->selectionModel()->select(QItemSelection(model->index(3, 3), model->index(3, 3)),
                                       QItemSelectionModel::ClearAndSelect);
        bool pasteDiscardSeen = false;
        QTimer pasteDiscardTimer;
        pasteDiscardTimer.setInterval(20);
        connect(&pasteDiscardTimer, &QTimer::timeout, &window, [&] {
            for (auto *box : window.findChildren<QMessageBox *>("mergeDiscardReview")) {
                if (box->isVisible()) {
                    pasteDiscardTimer.stop();
                    pasteDiscardSeen = true;
                    if (auto *btn = box->findChild<QPushButton *>("confirmMergeDiscard")) btn->click();
                    break;
                }
            }
        });
        pasteDiscardTimer.start();
        QAction *pasteFormats = nullptr;
        for (auto *act : window.findChildren<QAction *>()) {
            if (act->text() == tr("Paste formats only")) { pasteFormats = act; break; }
        }
        QVERIFY(pasteFormats != nullptr);
        pasteFormats->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(window.sheetGeometry().count() == 2, 10000);
        QVERIFY(pasteDiscardSeen);
        QCOMPARE(grid->rowSpan(3, 3), 2);
        QCOMPARE(grid->columnSpan(3, 3), 2);

        // 6. Undo of presentation edit from another sheet clears stale QSettings on Sheet1.
        const int beforeSheet2 = opened.count();
        window.submit({{"action", "sheet_add"}, {"name", "Sheet2"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), beforeSheet2 + 1, 10000);
        auto *tabs = window.findChild<QTabBar *>("sheets");
        tabs->setCurrentIndex(0); // Sheet1
        const int beforeHide = opened.count();
        grid->setCurrentIndex(model->index(5, 0));
        grid->selectionModel()->select(model->index(5, 0), QItemSelectionModel::ClearAndSelect);
        window.findChild<QAction *>("hideRowsAction")->trigger();
        QVERIFY2(grid->isRowHidden(5),
                 qPrintable("issues=" + window.findChild<QPlainTextEdit *>("operationIssues")->toPlainText()
                            + " sel=" + QString::number(grid->selectionModel()->selection().size())
                            + " actEnabled=" + QString::number(window.findChild<QAction *>("hideRowsAction")->isEnabled())
                            + " tabs=" + QString::number(tabs->count())));
        QTRY_VERIFY_WITH_TIMEOUT(opened.count() >= beforeHide + 1, 10000);

        tabs->setCurrentIndex(1); // Switch to Sheet2
        const int beforeUndo = opened.count();
        window.findChild<QAction *>("undoAction")->trigger(); // Undoes Sheet1's hideRows!
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), beforeUndo + 1, 10000);
        QSignalSpy presSpy(&window, &MainWindow::sheetPresentationLoaded);
        tabs->setCurrentIndex(0); // Return to Sheet1 -> row 6 should be visible again!
        QTRY_VERIFY_WITH_TIMEOUT(presSpy.count() >= 1, 10000);
        QTRY_VERIFY_WITH_TIMEOUT(!grid->isRowHidden(5), 5000);
    }
};

QTEST_MAIN(GeometryDesktopTests)
#include "test_geometry_desktop.moc"
