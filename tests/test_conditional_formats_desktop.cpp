// SPDX-License-Identifier: GPL-3.0-only
#include "mainwindow.h"
#include <QAction>
#include <QComboBox>
#include <QCheckBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QLineEdit>
#include <QPushButton>
#include <QTableWidget>
#include <QTemporaryDir>
#include <QtTest>

class ConditionalDesktop : public QObject {
    Q_OBJECT
private slots:
    void retargetFormulaRule() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady),ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("retarget.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        w.submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",5},{"col",2},{"source","10"}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),2,10000);
        w.submit({{"action","conditional_format_set"},{"type","expression"},{"formula1","=A1>5"},
                  {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,10,1})}},{"style",QJsonObject{{"bold",true}}}});
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),3,10000);
        w.findChild<QAction*>("conditionalFormatsAction")->trigger();
        QTRY_VERIFY(w.findChild<QDialog*>("conditionalFormats"));
        auto *dialog=w.findChild<QDialog*>("conditionalFormats");
        dialog->findChild<QLineEdit*>("conditionalAreas")->setText("B5:B20");
        dialog->findChild<QLineEdit*>("conditionalFirst")->setText("=B5>5");
        QSignalSpy receipts(&w,&MainWindow::operationReceipt);
        dialog->findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Save)->click();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),4,10000);
        QVERIFY(receipts.count());
        auto rule=receipts.last().first().toJsonObject()["conditional_format"].toObject();
        QCOMPARE(rule["anchor"].toArray(),QJsonArray({5,2}));
        QTRY_VERIFY(w.model()->effectiveStyle(w.model()->index(4,1))["bold"].toBool());
        QTRY_VERIFY(!w.findChild<QDialog*>("conditionalFormats"));
    }

    void displayTogether() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady),ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("overlays.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        auto submit=[&](QJsonObject op){
            ready.clear();
            return !w.submit(op).isEmpty() && (ready.count() || ready.wait(10000));
        };
        auto *grid=w.findChild<QTableView*>("grid");
        auto *model=w.model();
        QVERIFY(submit({{"action","edit"},{"cells",QJsonArray{
            QJsonObject{{"row",1},{"col",1},{"source","-100"}},
            QJsonObject{{"row",2},{"col",1},{"source","100"}},
            QJsonObject{{"row",1},{"col",2},{"source","Example"}}}}}));
        QVERIFY(submit({{"action","rich_text_set"},{"row",1},{"col",2},
                        {"runs",QJsonArray{QJsonObject{{"start",0},{"end",3},{"style",QJsonObject{{"bold",true}}}}}}}));
        QVERIFY(submit({{"action","comment_add"},{"row",1},{"col",1},{"text","Negative reading"}}));
        const QJsonArray target{QJsonValue(QJsonArray{1,1,2,1})};
        QVERIFY(submit({{"action","validation_set"},{"type","whole"},{"operator","greater_than"},
                        {"formula1","0"},{"ranges",target}}));
        for (auto kind:{"dataBar","iconSet"})
            QVERIFY(submit({{"action","conditional_format_set"},{"type",kind},{"ranges",target}}));
        QVERIFY(submit({{"action","conditional_format_set"},{"type","containsText"},{"text","amp"},
                        {"style",QJsonObject{{"background","#ffc7ce"}}},
                        {"ranges",QJsonArray{QJsonValue(QJsonArray{1,2,1,2})}}}));
        grid->setCurrentIndex(model->index(0,0));
        w.findChild<QAction*>("circleInvalidDataAction")->trigger();
        QTRY_VERIFY(model->validations.invalid(1,1));
        auto description=[&]{return model->index(0,0).data(Qt::AccessibleDescriptionRole).toString();};
        QTRY_VERIFY(description().contains("Invalid data") && description().contains("Data bar") && description().contains("icon"));
        QTRY_VERIFY(model->effectiveStyle(model->index(0,1))["background"]=="#ffc7ce");
        QVERIFY(model->cell(model->index(0,1)).contains("rich_text"));
        QPalette dark=grid->palette();
        dark.setColor(QPalette::Base,QColor("#202124"));
        dark.setColor(QPalette::Text,Qt::white);
        grid->setPalette(dark);
        grid->setColumnWidth(0,28);
        grid->setRowHeight(0,38);
        QVERIFY(!grid->viewport()->grab().isNull());
        grid->setColumnWidth(0,160);
        grid->setFocus();
        QTest::keyClick(grid,Qt::Key_Right);
        QTRY_COMPARE(grid->currentIndex().column(),1);
        QVERIFY(!grid->viewport()->grab().isNull());
    }

    void manageRules() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady),ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("format.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        auto *grid=w.findChild<QTableView*>("grid");
        QVERIFY(grid);
        auto *model=w.model();
        auto cell=model->index(0,0);
        grid->setCurrentIndex(cell);
        w.submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",1},{"source","101"}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),2,10000);
        auto *action=w.findChild<QAction*>("conditionalFormatsAction");
        QVERIFY(action);
        auto dialog=[&]{return w.findChild<QDialog*>("conditionalFormats");};
        action->trigger();
        QTRY_VERIFY(dialog());
        QCOMPARE(dialog()->findChild<QLineEdit*>("conditionalAreas")->text(),QString("A1:A1"));
        dialog()->findChild<QLineEdit*>("conditionalFirst")->setText("100");
        dialog()->findChild<QLineEdit*>("conditionalTextColor")->setText("#9c0006");
        dialog()->findChild<QCheckBox*>("conditionalBold")->setChecked(true);
        dialog()->findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Save)->click();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),3,10000);
        QTRY_COMPARE(model->effectiveStyle(cell)["background"].toString(),QString("#ffc7ce"));
        QVERIFY(!model->cell(cell)["style"].toObject().contains("background"));
        QCOMPARE(model->effectiveStyle(cell)["text_color"].toString(),QString("#9c0006"));
        QVERIFY(model->effectiveStyle(cell)["bold"].toBool());
        action->trigger();
        QTRY_VERIFY(dialog());
        QCOMPARE(dialog()->findChild<QTableWidget*>("conditionalRules")->rowCount(),1);
        dialog()->findChild<QLineEdit*>("conditionalAreas")->setText("A3:A1");
        dialog()->findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Save)->click();
        QTRY_VERIFY(dialog() && dialog()->isVisible());
        QCOMPARE(dialog()->findChild<QLineEdit*>("conditionalAreas")->text(),QString("A3:A1"));
        dialog()->findChild<QPushButton*>("newConditionalRule")->click();
        auto *kind=dialog()->findChild<QComboBox*>("conditionalType");
        kind->setCurrentIndex(kind->findData("dataBar"));
        dialog()->findChild<QLineEdit*>("conditionalColor")->setText("#679BE2");
        dialog()->findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Save)->click();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),4,10000);
        QTRY_VERIFY(cell.data(Qt::AccessibleDescriptionRole).toString().contains("Data bar"));
        QVERIFY(!grid->viewport()->grab().isNull());
        w.findChild<QAction*>("freezeTopRowAction")->trigger();
        auto *pane=w.findChild<QTableView*>("frozenTopRow");
        QTRY_VERIFY(pane && pane->isVisible());
        QTRY_VERIFY(pane->model()->index(0,0).data(Qt::AccessibleDescriptionRole).toString().contains("Data bar"));
        QVERIFY(!pane->viewport()->grab().isNull());
        w.findChild<QAction*>("unfreezePanesAction")->trigger();
        grid->setCurrentIndex(cell);
        action->trigger();
        QTRY_VERIFY(dialog());
        if (qEnvironmentVariableIsSet("DATAHORIZON_FORMAT_CAPTURE")) {
            QTRY_VERIFY(dialog()->isVisible());
            QVERIFY(dialog()->grab().save(qEnvironmentVariable("DATAHORIZON_FORMAT_CAPTURE")));
        }
        dialog()->findChild<QPushButton*>("conditionalDown")->click();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),5,10000);
        action->trigger();
        QTRY_VERIFY(dialog());
        QVERIFY(dialog()->findChild<QTableWidget*>("conditionalRules")->item(0,0)->text().contains("Data bar"));
        dialog()->findChild<QPushButton*>("conditionalClear")->click();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),6,10000);
        QTRY_VERIFY(model->loaded(cell) && !model->effectiveStyle(cell).contains("background"));
        QVERIFY(!cell.data(Qt::AccessibleTextRole).toString().contains("Data bar"));
        w.submit({{"action","undo"}});
        QTRY_VERIFY(cell.data(Qt::AccessibleTextRole).toString().contains("Data bar"));
        action->trigger();
        QTRY_VERIFY(dialog());
        QTest::keyClick(dialog(),Qt::Key_Escape);
        QTRY_VERIFY(!dialog());
        QCOMPARE(ready.count(),7);
    }
};

QTEST_MAIN(ConditionalDesktop)
#include "test_conditional_formats_desktop.moc"
