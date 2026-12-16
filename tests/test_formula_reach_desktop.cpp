// SPDX-License-Identifier: GPL-3.0-only
#include "cellpaint.h"
#include "mainwindow.h"
#include "namemanager.h"
#include "sheetmodel.h"
#include "sheettables.h"

#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QImage>
#include <QJsonArray>
#include <QJsonObject>
#include <QLineEdit>
#include <QListWidget>
#include <QMessageBox>
#include <QPainter>
#include <QPushButton>
#include <QSignalSpy>
#include <QStyleOptionViewItem>
#include <QTableView>
#include <QTemporaryDir>
#include <QTimer>
#include <QtTest>

namespace {

bool waitForCellDisplay(SheetModel *model, int row0, int col0, const QString &expected, int timeoutMs = 8000) {
    return QTest::qWaitFor([&] {
        const auto idx = model->index(row0, col0);
        if (!model->loaded(idx)) {
            (void)model->cell(idx);
            return false;
        }
        return idx.data(Qt::DisplayRole).toString() == expected;
    }, timeoutMs);
}

void editCellViaModel(MainWindow &window, SheetModel *model, int row0, int col0, const QString &text) {
    auto *grid = window.findChild<QTableView *>("grid");
    QVERIFY(grid);
    const auto idx = model->index(row0, col0);
    QVERIFY(QTest::qWaitFor([&] {
        (void)model->cell(idx);
        return model->loaded(idx) && model->flags(idx).testFlag(Qt::ItemIsEditable);
    }, 8000));
    QSignalSpy done(&window, &MainWindow::operationFinished);
    QSignalSpy refreshed(&window, &MainWindow::workbookReady);
    grid->setCurrentIndex(idx);
    QVERIFY(model->setData(idx, text, Qt::EditRole));
    QVERIFY2(done.count() > 0 || done.wait(8000), qPrintable(QStringLiteral("Timed out editing cell with %1").arg(text)));
    QCOMPARE(done.last().at(0).toBool(), true);
    QVERIFY2(refreshed.count() > 0 || refreshed.wait(8000), qPrintable(QStringLiteral("Timed out refreshing after %1").arg(text)));
}

} // namespace

class FormulaReachDesktopTest : public QObject {
    Q_OBJECT

private slots:
    void sheetTablesIndexAndCellPaintCues() {
        SheetTablesIndex index;
        QJsonArray tables{
            QJsonObject{
                {"id", "11111111-1111-4111-8111-111111111111"},
                {"name", "Sales"},
                {"r1", 1}, {"c1", 1}, {"r2", 4}, {"c2", 2},
                {"header_row", true},
                {"totals_row", true},
                {"auto_filter", true},
                {"filters", QJsonArray{QJsonObject{{"col", 2}, {"op", ">"}, {"value", 5}}}},
                {"style", QJsonObject{{"name", "TableStyleMedium2"}, {"show_row_stripes", true}}},
            }
        };
        QJsonObject af{{"r1", 1}, {"c1", 4}, {"r2", 5}, {"c2", 5}, {"filters", QJsonArray{}}};
        index.setData(tables, af);

        const auto hdr = index.cellCue(1, 2);
        QVERIFY(hdr.inTable);
        QVERIFY(hdr.isHeader);
        QVERIFY(hdr.hasFilterChevron);
        QVERIFY(hdr.hasActiveFilter);

        const auto data1 = index.cellCue(2, 1);
        QVERIFY(data1.inTable && !data1.isHeader && !data1.isStripedRow);

        const auto data2 = index.cellCue(3, 1);
        QVERIFY(data2.inTable && data2.isStripedRow);

        const auto totals = index.cellCue(4, 2);
        QVERIFY(totals.inTable && totals.isTotals);

        const auto afHdr = index.cellCue(1, 4);
        QVERIFY(!afHdr.inTable && afHdr.hasFilterChevron && !afHdr.hasActiveFilter);

        QCOMPARE(index.nextDefaultTableName(), QStringLiteral("Table1"));

        // Verify CellPaint renders header band + AutoFilter chevron without crashing.
        QImage canvas(120, 28, QImage::Format_ARGB32_Premultiplied);
        canvas.fill(Qt::white);
        QPainter painter(&canvas);
        QStyleOptionViewItem opt;
        opt.rect = QRect(0, 0, 120, 28);
        opt.palette = QApplication::palette();
        CellPaint::paintCellContent(&painter, opt, QModelIndex(), nullptr, QJsonObject{}, nullptr, hdr);
        painter.end();
        QVERIFY(canvas.pixelColor(6, 6) != Qt::white);
    }

    void nameDefinitionAndTableDialogsBuildExpectedPayloads() {
        NameDefinitionDialog ndlg({"Sheet1", "Summary"}, "'Sheet1'!A1:B2");
        ndlg.findChild<QLineEdit *>("nameDefinitionName")->setText("TaxRate");
        auto *kindBox = ndlg.findChild<QComboBox *>("nameDefinitionKind");
        kindBox->setCurrentIndex(kindBox->findData("expression"));
        auto *scopeBox = ndlg.findChild<QComboBox *>("nameDefinitionScope");
        scopeBox->setCurrentIndex(scopeBox->findData("Summary"));
        ndlg.findChild<QLineEdit *>("nameDefinitionValue")->setText("0.0825");
        ndlg.findChild<QLineEdit *>("nameDefinitionComment")->setText("Local tax");
        ndlg.findChild<QCheckBox *>("nameDefinitionHidden")->setChecked(true);
        const QJsonObject npayload = ndlg.savePayload();
        QCOMPARE(npayload["action"].toString(), QStringLiteral("name_save"));
        QCOMPARE(npayload["name"].toString(), QStringLiteral("TaxRate"));
        QCOMPARE(npayload["kind"].toString(), QStringLiteral("expression"));
        QCOMPARE(npayload["formula"].toString(), QStringLiteral("=0.0825"));
        QCOMPARE(npayload["scope_sheet"].toString(), QStringLiteral("Summary"));
        QCOMPARE(npayload["comment"].toString(), QStringLiteral("Local tax"));
        QCOMPARE(npayload["hidden"].toBool(), true);

        TableDialog tdlg("A1:B3", {}, "Orders");
        tdlg.findChild<QCheckBox *>("tableTotalsCheck")->setChecked(true);
        const QJsonObject tpayload = tdlg.savePayload("sheet-1", 1, 1, 3, 2);
        QCOMPARE(tpayload["action"].toString(), QStringLiteral("sheet_table_save"));
        QCOMPARE(tpayload["name"].toString(), QStringLiteral("Orders"));
        QCOMPARE(tpayload["totals_row"].toBool(), true);
        QCOMPARE(tpayload["header_row"].toBool(), true);
        QCOMPARE(tpayload["auto_filter"].toBool(), true);
    }

    void fixedArraySelectionEditingAndHistory() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath("views.ini");
        MainWindow window(opts);
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(ready.count() || ready.wait(15000));
        QSignalSpy refreshed(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("arrays.dhwb"), true);
        QVERIFY(refreshed.count() || refreshed.wait(15000));
        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>("grid");
        auto *source = window.findChild<QLineEdit *>("source");
        auto *select = window.findChild<QAction *>("selectFixedArrayAction");
        auto *clear = window.findChild<QAction *>("clearContentsAction");
        auto *undo = window.findChild<QAction *>("undoAction");
        QVERIFY(model && grid && source && select && clear && undo);
        const auto first = model->index(0, 0);
        const auto last = model->index(39, 0);
        grid->setCurrentIndex(first);
        QTRY_VERIFY_WITH_TIMEOUT(source->isEnabled() && model->sourceReady(first), 8000);
        grid->setCurrentIndex(last);
        grid->selectionModel()->select(QItemSelection(first, last), QItemSelectionModel::ClearAndSelect);
        QTRY_VERIFY_WITH_TIMEOUT(source->isEnabled() && model->sourceReady(last), 8000);
        QSignalSpy done(&window, &MainWindow::operationFinished);
        auto committed = [&] {
            if ((!done.count() && !done.wait(8000)) || !done.last().at(0).toBool()) return false;
            if (!refreshed.count() && !refreshed.wait(8000)) return false;
            done.clear();
            refreshed.clear();
            return true;
        };
        refreshed.clear();
        source->setFocus();
        QTest::keyClicks(source, "=SEQUENCE(40)");
        QTest::keyClick(source, Qt::Key_Return, Qt::ControlModifier | Qt::ShiftModifier);
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 39, 0, "40"));
        const QRect bounds(1, 1, 1, 40);
        QCOMPARE(model->fixedArray(last), bounds);
        QVERIFY(last.data(Qt::AccessibleTextRole).toString().contains("A1:A40"));
        QVERIFY(last.data(Qt::ToolTipRole).toString().contains("Result from A1"));
        QVERIFY(!last.flags().testFlag(Qt::ItemIsEditable));
        QVERIFY(!model->setData(last, "overwrite", Qt::EditRole));
        grid->setCurrentIndex(last);
        QVERIFY(!source->isEnabled());
        clear->trigger();
        QCOMPARE(done.count(), 0);
        select->trigger();
        QCOMPARE(grid->currentIndex(), first);
        QCOMPARE(grid->selectionModel()->selection(), QItemSelection(first, last));
        QTRY_VERIFY_WITH_TIMEOUT(source->isEnabled(), 8000);
        QCOMPARE(source->text(), QString("=SEQUENCE(40)"));
        QVERIFY(first.data(Qt::AccessibleTextRole).toString().contains("Formula anchor"));
        QVERIFY(!first.flags().testFlag(Qt::ItemIsEditable));
        grid->selectionModel()->setCurrentIndex(last, QItemSelectionModel::NoUpdate);
        QTRY_VERIFY(source->isEnabled());
        QCOMPARE(source->text(), QString("=SEQUENCE(40)"));
        source->setFocus();
        source->selectAll();
        QTest::keyClicks(source, "=7");
        QTest::keyClick(source, Qt::Key_Return);
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 39, 0, "7"));
        grid->setCurrentIndex(last);
        select->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(first), 8000);
        clear->trigger();
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 39, 0, ""));
        QVERIFY(!model->fixedArray(last).isValid());
        QVERIFY(last.flags().testFlag(Qt::ItemIsEditable));
        undo->trigger();
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 39, 0, "7"));
        QCOMPARE(model->fixedArray(last), bounds);

        // A rejected in-cell draft keeps its original extent when corrected in the bar.
        const auto second = model->index(0, 1);
        const auto end = model->index(1, 2);
        grid->setCurrentIndex(second);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(second), 8000);
        grid->selectionModel()->select(QItemSelection(second, end), QItemSelectionModel::ClearAndSelect);
        grid->edit(second);
        auto *editor = grid->findChild<QLineEdit *>();
        QVERIFY(editor);
        editor->setFocus();
        QTest::keyClicks(editor, "=1+");
        QTest::keyClick(editor, Qt::Key_Enter, Qt::ControlModifier | Qt::ShiftModifier | Qt::KeypadModifier);
        QVERIFY(done.count() || done.wait(8000));
        QVERIFY(!done.takeFirst().at(0).toBool());
        QVERIFY(refreshed.count() || refreshed.wait(8000));
        refreshed.clear();
        QTRY_VERIFY_WITH_TIMEOUT(source->isEnabled() && source->isModified(), 8000);
        QCOMPARE(source->text(), QString("=1+"));
        QCOMPARE(grid->selectionModel()->selection(), QItemSelection(second, end));
        source->setFocus();
        QTest::keyClicks(source, "2");
        QTest::keyClick(source, Qt::Key_Return);
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 1, 2, "3"));
        QCOMPARE(model->fixedArray(end), QRect(2, 1, 2, 2));

        // Array selection and clearing use one rectangle beyond the ordinary edit limit.
        const auto top = model->index(0, 3);
        const auto bottom = model->index(65535, 3);
        grid->setCurrentIndex(top);
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(top) && source->isEnabled(), 8000);
        grid->selectionModel()->select(QItemSelection(top, model->index(65536, 3)), QItemSelectionModel::ClearAndSelect);
        QSignalSpy admitted(&window, &MainWindow::operationAdmitted);
        source->setFocus();
        QTest::keyClicks(source, "=SEQUENCE(65536)");
        QTest::keyClick(source, Qt::Key_Return, Qt::ControlModifier | Qt::ShiftModifier);
        QCOMPARE(admitted.count(), 0);
        QVERIFY(source->isModified());
        grid->selectionModel()->select(QItemSelection(top, bottom), QItemSelectionModel::ClearAndSelect);
        QTest::keyClick(source, Qt::Key_Return, Qt::ControlModifier | Qt::ShiftModifier);
        QVERIFY(committed());
        grid->setCurrentIndex(bottom);
        grid->scrollTo(bottom);
        QVERIFY(waitForCellDisplay(model, 65535, 3, "65536"));
        select->trigger();
        QCOMPARE(grid->currentIndex(), top);
        QCOMPARE(grid->selectionModel()->selection(), QItemSelection(top, bottom));
        QTRY_VERIFY_WITH_TIMEOUT(model->sourceReady(top), 8000);
        clear->trigger();
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 65535, 3, ""));
        QVERIFY(!model->fixedArray(bottom).isValid());

        // F2 followed by Ctrl+Shift+Enter converts an unchanged formula.
        const auto original = model->index(0, 4);
        grid->scrollTo(original);
        editCellViaModel(window, model, 0, 4, "=12");
        done.clear();
        refreshed.clear();
        QTRY_VERIFY(model->sourceReady(original));
        grid->selectionModel()->select(QItemSelection(original, model->index(1, 4)), QItemSelectionModel::ClearAndSelect);
        grid->edit(original);
        auto *unchanged = grid->findChild<QLineEdit *>();
        QVERIFY(unchanged);
        QCOMPARE(unchanged->text(), QString("=12"));
        QTest::keyClick(unchanged, Qt::Key_Return, Qt::ControlModifier | Qt::ShiftModifier);
        QVERIFY(committed());
        QVERIFY(waitForCellDisplay(model, 1, 4, "12"));
        QCOMPARE(model->fixedArray(original), QRect(5, 1, 1, 2));

        model->setProjection({39, 0});
        QVERIFY(waitForCellDisplay(model, 0, 0, "7"));
        QCOMPARE(model->fixedArray(model->index(0, 0)), bounds);
        QVERIFY(model->index(0, 0).data(Qt::AccessibleTextRole).toString().contains("Result from A1"));
        QVERIFY(!model->index(0, 0).flags().testFlag(Qt::ItemIsEditable));
    }

    void endToEndNamesTablesAutoFilterAndErrorLiterals() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        const QString bookPath = temp.filePath("formula-reach.dhwb");

        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath("view-state.ini");
        MainWindow window(opts);
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(ready.count() > 0 || ready.wait(15000));
        QSignalSpy bookReady(&window, &MainWindow::workbookReady);
        window.openBook(bookPath, true);
        QVERIFY(bookReady.count() > 0 || bookReady.wait(15000));
        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>("grid");
        QVERIFY(model && grid);

        // 1. Error literal entry & formula handling
        editCellViaModel(window, model, 0, 0, QStringLiteral("Item"));
        editCellViaModel(window, model, 0, 1, QStringLiteral("Amount"));
        editCellViaModel(window, model, 1, 0, QStringLiteral("Pens"));
        editCellViaModel(window, model, 1, 1, QStringLiteral("3"));
        editCellViaModel(window, model, 2, 0, QStringLiteral("Ink"));
        editCellViaModel(window, model, 2, 1, QStringLiteral("9"));
        editCellViaModel(window, model, 4, 0, QStringLiteral("#N/A"));
        editCellViaModel(window, model, 4, 1, QStringLiteral("=IFERROR(A5,99)"));
        QVERIFY(waitForCellDisplay(model, 4, 0, QStringLiteral("#N/A")));
        QCOMPARE(model->cell(model->index(4, 0))["kind"].toString(), QStringLiteral("error"));
        QVERIFY(waitForCellDisplay(model, 4, 1, QStringLiteral("99")));

        // 2. Create expression defined name via Name Manager -> NameDefinitionDialog and use it in a formula
        window.findChild<QAction *>("nameManagerAction")->trigger();
        auto *manager = window.findChild<NameManagerDialog *>("nameManagerDialog");
        QVERIFY(manager);
        QVERIFY(QTest::qWaitFor([&] {
            return manager->isVisible() && manager->findChild<QPushButton *>("newDefinitionButton")->isEnabled();
        }, 5000));

        QSignalSpy nameOp(&window, &MainWindow::operationFinished);
        QSignalSpy nameReady(&window, &MainWindow::workbookReady);
        QTimer::singleShot(0, this, [&] {
            QTimer *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *modal = QApplication::activeModalWidget()) {
                    if (modal->objectName() == QLatin1String("nameDefinitionDialog")) {
                        modal->findChild<QLineEdit *>("nameDefinitionName")->setText("TaxRate");
                        auto *kindBox = modal->findChild<QComboBox *>("nameDefinitionKind");
                        kindBox->setCurrentIndex(kindBox->findData("expression"));
                        modal->findChild<QLineEdit *>("nameDefinitionValue")->setText("=0.2");
                        modal->findChild<QLineEdit *>("nameDefinitionComment")->setText("Sales tax");
                        qobject_cast<QDialog *>(modal)->accept();
                    } else if (auto *box = qobject_cast<QMessageBox *>(modal)) {
                        if (auto *yes = box->button(QMessageBox::Yes)) {
                            yes->click();
                        } else {
                            box->accept();
                        }
                        poll->stop();
                        poll->deleteLater();
                    }
                }
            });
            poll->start(20);
        });
        manager->findChild<QPushButton *>("newDefinitionButton")->click();
        QVERIFY(nameOp.count() > 0 || nameOp.wait(8000));
        QCOMPARE(nameOp.last().at(0).toBool(), true);
        QVERIFY(nameReady.count() > 0 || nameReady.wait(8000));
        QVERIFY(QTest::qWaitFor([&] {
            auto *list = manager->findChild<QListWidget *>("namesList");
            return list && list->count() == 1;
        }, 5000));
        auto *list = manager->findChild<QListWidget *>("namesList");
        list->setCurrentRow(0);
        QCOMPARE(manager->findChild<QLineEdit *>("nameManagerName")->text(), QStringLiteral("TaxRate"));
        QCOMPARE(manager->findChild<QLineEdit *>("nameManagerReference")->text(), QStringLiteral("=0.2"));
        QCOMPARE(manager->findChild<QLineEdit *>("nameManagerComment")->text(), QStringLiteral("Sales tax"));
        manager->close();

        editCellViaModel(window, model, 5, 0, QStringLiteral("=100*TaxRate"));
        QVERIFY(waitForCellDisplay(model, 5, 0, QStringLiteral("20")));

        // 3. Insert -> Table... over A1:B3, then evaluate structured reference
        grid->setCurrentIndex(model->index(0, 0));
        grid->selectionModel()->select(QItemSelection(model->index(0, 0), model->index(2, 1)), QItemSelectionModel::ClearAndSelect);
        QSignalSpy tblOp(&window, &MainWindow::operationFinished);
        QSignalSpy tblReady(&window, &MainWindow::workbookReady);
        QTimer::singleShot(0, this, [&] {
            QTimer *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *modal = QApplication::activeModalWidget(); modal && modal->objectName() == QLatin1String("tableDialog")) {
                    modal->findChild<QLineEdit *>("tableNameEdit")->setText("Sales");
                    qobject_cast<QDialog *>(modal)->accept();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        window.findChild<QAction *>("insertTableAction")->trigger();
        QVERIFY(tblOp.count() > 0 || tblOp.wait(8000));
        QCOMPARE(tblOp.last().at(0).toBool(), true);
        QVERIFY(tblReady.count() > 0 || tblReady.wait(8000));
        QVERIFY(QTest::qWaitFor([&] { return model->sheetTablesIndex().tables().size() == 1; }, 5000));
        QCOMPARE(model->sheetTablesIndex().tables().first().name, QStringLiteral("Sales"));
        QVERIFY(model->sheetTablesIndex().cellCue(1, 2).hasFilterChevron);

        editCellViaModel(window, model, 0, 3, QStringLiteral("=SUM(Sales[Amount])"));
        QVERIFY(waitForCellDisplay(model, 0, 3, QStringLiteral("12")));

        // 3b. Re-open Insert -> Table... on A2, rename Sales -> Revenue, verify structured ref rewrite
        grid->setCurrentIndex(model->index(1, 0));
        grid->selectionModel()->select(QItemSelection(model->index(1, 0), model->index(1, 0)), QItemSelectionModel::ClearAndSelect);
        tblOp.clear();
        tblReady.clear();
        QString existingDialogName;
        QTimer::singleShot(0, this, [&] {
            QTimer *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &existingDialogName] {
                if (auto *modal = QApplication::activeModalWidget(); modal && modal->objectName() == QLatin1String("tableDialog")) {
                    auto *edit = modal->findChild<QLineEdit *>("tableNameEdit");
                    existingDialogName = edit->text();
                    edit->setText("Revenue");
                    qobject_cast<QDialog *>(modal)->accept();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        window.findChild<QAction *>("insertTableAction")->trigger();
        QVERIFY(tblOp.count() > 0 || tblOp.wait(8000));
        QCOMPARE(tblOp.last().at(0).toBool(), true);
        QVERIFY(tblReady.count() > 0 || tblReady.wait(8000));
        QCOMPARE(existingDialogName, QStringLiteral("Sales"));
        QVERIFY(QTest::qWaitFor([&] {
            return model->sheetTablesIndex().tables().size() == 1
                   && model->sheetTablesIndex().tables().first().name == QLatin1String("Revenue");
        }, 5000));
        QVERIFY(waitForCellDisplay(model, 0, 3, QStringLiteral("12")));
        QCOMPARE(model->cell(model->index(0, 3))["source"].toString(), QStringLiteral("=SUM(Revenue[Amount])"));

        // 4. Data -> AutoFilter toggle on D1:E3 and clear
        grid->setCurrentIndex(model->index(0, 3));
        grid->selectionModel()->select(QItemSelection(model->index(0, 3), model->index(2, 4)), QItemSelectionModel::ClearAndSelect);
        QSignalSpy afOp(&window, &MainWindow::operationFinished);
        QSignalSpy afReady(&window, &MainWindow::workbookReady);
        auto *afAction = window.findChild<QAction *>("toggleAutoFilterAction");
        QVERIFY(afAction);
        afAction->trigger();
        QVERIFY(afOp.count() > 0 || afOp.wait(8000));
        QCOMPARE(afOp.last().at(0).toBool(), true);
        QVERIFY(afReady.count() > 0 || afReady.wait(8000));
        QVERIFY(QTest::qWaitFor([&] { return model->sheetTablesIndex().hasAutoFilter(); }, 5000));
        QVERIFY(afAction->isChecked());

        afOp.clear();
        afReady.clear();
        afAction->trigger();
        QVERIFY(afOp.count() > 0 || afOp.wait(8000));
        QCOMPARE(afOp.last().at(0).toBool(), true);
        QVERIFY(afReady.count() > 0 || afReady.wait(8000));
        QVERIFY(QTest::qWaitFor([&] {
            return !model->sheetTablesIndex().hasAutoFilter() && model->sheetTablesIndex().tables().size() == 1;
        }, 5000));
        QVERIFY(!afAction->isChecked());

        // 5. Data -> AutoFilter inside Revenue table toggles the table's own auto_filter (no standalone AutoFilter)
        grid->setCurrentIndex(model->index(1, 0));
        grid->selectionModel()->select(QItemSelection(model->index(1, 0), model->index(1, 0)), QItemSelectionModel::ClearAndSelect);
        QVERIFY(afAction->isChecked());
        afOp.clear();
        afReady.clear();
        afAction->trigger();
        QVERIFY(afOp.count() > 0 || afOp.wait(8000));
        QCOMPARE(afOp.last().at(0).toBool(), true);
        QVERIFY(afReady.count() > 0 || afReady.wait(8000));
        QVERIFY(QTest::qWaitFor([&] {
            return !model->sheetTablesIndex().tables().isEmpty()
                   && !model->sheetTablesIndex().tables().first().autoFilter;
        }, 5000));
        QVERIFY(!model->sheetTablesIndex().hasAutoFilter());
        QVERIFY(!afAction->isChecked());

        // 6. Literal error cell accessible text does not repeat the code with formula-error wording
        QVERIFY(waitForCellDisplay(model, 4, 0, QStringLiteral("#N/A")));
        const QString errAccessible = model->data(model->index(4, 0), Qt::AccessibleTextRole).toString();
        QCOMPARE(errAccessible, QStringLiteral("A5: Error value #N/A"));
    }

    void pr8aDReviewRegressions() {
        // 1. nextDefaultTableName respects workbook-wide extraUsed names (tables on other sheets + workbook names)
        SheetTablesIndex idx;
        QCOMPARE(idx.nextDefaultTableName({QStringLiteral("table1"), QStringLiteral("table2")}), QStringLiteral("Table3"));

        // 2. TableDialog disables OK on 1-row range when both Headers and Totals are checked
        TableDialog oneRow(QStringLiteral("A1:B1"), {}, QStringLiteral("Table1"), nullptr, 1);
        auto *ok = oneRow.findChild<QPushButton *>("tableSaveButton");
        auto *headers = oneRow.findChild<QCheckBox *>("tableHeaderCheck");
        auto *totals = oneRow.findChild<QCheckBox *>("tableTotalsCheck");
        QVERIFY(ok && headers && totals);
        QVERIFY(ok->isEnabled());
        totals->setChecked(true);
        QVERIFY(!ok->isEnabled());
        headers->setChecked(false);
        QVERIFY(ok->isEnabled());

        // 3. paintCellFill returns false for pattern="none" so table fallback fills remain visible
        QImage img(40, 20, QImage::Format_ARGB32_Premultiplied);
        QPainter painter(&img);
        QJsonObject noneFill{{"fill", QJsonObject{{"type", "pattern"}, {"pattern", "none"}}}};
        QVERIFY(!CellPaint::paintCellFill(&painter, QRect(0, 0, 40, 20), noneFill));
        QJsonObject solidFill{{"fill", QJsonObject{{"type", "pattern"}, {"pattern", "solid"}, {"fg_color", "#FFEEAA"}}}};
        QVERIFY(CellPaint::paintCellFill(&painter, QRect(0, 0, 40, 20), solidFill));
    }
};

QTEST_MAIN(FormulaReachDesktopTest)
#include "test_formula_reach_desktop.moc"
