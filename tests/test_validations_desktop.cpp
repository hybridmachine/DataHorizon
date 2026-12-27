// SPDX-License-Identifier: GPL-3.0-only
#include "mainwindow.h"
#include "datavalidation.h"
#include "inlinebanner.h"
#include <QAction>
#include <QClipboard>
#include <QComboBox>
#include <QLineEdit>
#include <QMimeData>
#include <QPlainTextEdit>
#include <QDialogButtonBox>
#include <QPushButton>
#include <QToolButton>
#include <QTableView>
#include <QMessageBox>
#include <QMenu>
#include <QTemporaryDir>
#include <QtTest>
#include <QLabel>
#include <QTabWidget>
#include <QTabBar>
#include <QScrollBar>
#include <QTcpServer>
#include <QTcpSocket>
#include <QNetworkReply>
#include "restclient.h"

class ValidationTests : public QObject {
    Q_OBJECT
private slots:
    void dialog() {
        const QJsonArray range{1,1,10,1};
        const QJsonObject rule{{"id","test"},{"type","list"},{"ranges",QJsonArray{QJsonValue(range)}},
                               {"formula1","\"Open,Closed\""},{"anchor",QJsonArray{1,1}},{"show_dropdown",true}};
        DataValidationDialog edit(nullptr,range,rule,false,false);
        QCOMPARE(edit.operation()["id"],rule["id"]);
        QCOMPARE(edit.operation()["formula1"],rule["formula1"]);
        DataValidationDialog subset(nullptr,{2,1,3,1},rule,false,false);
        QVERIFY(!subset.operation().contains("id"));
        QCOMPARE(subset.operation()["anchor"],rule["anchor"]);
        DataValidationDialog inspect(nullptr,range,rule,false,true);
        QVERIFY(!inspect.findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Ok)->isEnabled());
    }

    void subsetEdit() {
        const QJsonObject rule{{"type","whole"},{"operator","between"},{"anchor",QJsonArray{2,2}},
                               {"formula1","0"},{"formula2","100"}};
        DataValidationDialog edit(nullptr,{5,2,10,2},rule,false,false);
        QCOMPARE(edit.operation()["anchor"],rule["anchor"]);
        for(auto key:{"prompt_title","prompt","error_title","error"})
            QVERIFY(edit.operation().value(key).isNull());
        auto *first=edit.findChild<QLineEdit*>("validation_formula1");
        auto *second=edit.findChild<QLineEdit*>("validation_formula2");
        second->setText("=A5");
        QVERIFY(!edit.operation().contains("anchor"));
        second->setText("100");
        first->setText("=A5");
        QVERIFY(!edit.operation().contains("anchor"));
    }

    void invalidFieldTab() {
        DataValidationDialog edit(nullptr,{1,1,1,1},{{"type","list"}},false,false);
        edit.show();
        auto *tabs=edit.findChild<QTabWidget*>();
        auto *ok=edit.findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Ok);
        auto warning=[&]{
            QString text;
            QObject context;
            QTimer::singleShot(0,&context,[&]{
                if(auto *box=edit.findChild<QMessageBox*>()){
                    text=box->text();
                    box->accept();
                }
            });
            ok->click();
            return text;
        };
        tabs->setCurrentIndex(2);
        QVERIFY(warning().contains("8192"));
        QCOMPARE(tabs->currentIndex(),0);
        edit.findChild<QLineEdit*>("validation_formula1")->setText("X,Y");
        auto *title=edit.findChild<QLineEdit*>("validation_prompt_title");
        title->setText(QString(65,'X'));
        QVERIFY(warning().contains("up to 64"));
        QCOMPARE(tabs->currentIndex(),1);
        title->clear();
        edit.findChild<QPlainTextEdit*>("validation_error")->setPlainText(QString(1025,'X'));
        QVERIFY(warning().contains("1024"));
        QCOMPARE(tabs->currentIndex(),2);
    }

    void settings() {
        DataValidationDialog edit(nullptr,{2,2,5,2},{},false,false);
        auto *type=edit.findChild<QComboBox*>("validation_type");
        auto *op=edit.findChild<QComboBox*>("validation_operator");
        edit.findChild<QLineEdit*>("validation_formula1")->setText("1");
        edit.findChild<QLineEdit*>("validation_formula2")->setText("10");
        edit.findChild<QPlainTextEdit*>("validation_prompt")->setPlainText("数量 <b>1–10</b>");
        QCOMPARE(type->count(),8);
        QCOMPARE(op->count(),8);
        for (int i=0;i<type->count();++i) {
            type->setCurrentIndex(i);
            const auto kind=type->currentData();
            const bool cmp=kind!="any" && kind!="list" && kind!="custom";
            for(int j=0;j<op->count();++j) {
                op->setCurrentIndex(j);
                const auto command=edit.operation();
                QCOMPARE(command["type"].toString(),kind.toString());
                QCOMPARE(command.contains("operator"),cmp);
                QCOMPARE(command.contains("formula1"),kind!="any");
                QCOMPARE(command.contains("formula2"),cmp && j<2);
                QCOMPARE(command["prompt"].toString(),QString("数量 <b>1–10</b>"));
            }
        }
    }

    void importRules_data() {
        QTest::addColumn<QString>("format");
        QTest::newRow("xlsx") << QString("xlsx");
        QTest::newRow("ods") << QString("ods");
    }

    void importRules() {
        QFETCH(QString,format);
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        MainWindow w(opts);
        QSignalSpy start(&w,&MainWindow::serviceReady);
        w.show();
        QTRY_COMPARE_WITH_TIMEOUT(start.count(),1,10000);
        QSignalSpy opened(&w,&MainWindow::workbookReady);
        w.openBook(dir.filePath("import.dhwb"),true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(),1,10000);
        w.importWorkbookFile(QStringLiteral(DATAHORIZON_FIXTURES "/corpus/data-validation.")+format,format);
        QTRY_VERIFY_WITH_TIMEOUT(w.findChild<QDialog*>("largeImportReview"),20000);
        auto *apply=w.findChild<QDialog*>("largeImportReview")->findChild<QPushButton*>("importApply");
        QVERIFY(apply && apply->isEnabled());
        apply->click();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(),2,20000);
        auto *model=w.model();
        const int n=format=="xlsx"?2:1;
        QTRY_VERIFY(!model->validations.ruleAt(n,n).isEmpty());
        QCOMPARE(model->validations.ruleAt(n,n)["formula2"].toString(),QString("100"));
        if(format=="xlsx") {
            QCOMPARE(model->validations.ruleAt(2,1)["type"].toString(),QString("list"));
            QVERIFY(model->validations.ruleAt(11,1).isEmpty());
            QCOMPARE(model->validations.ruleAt(10,2)["prompt_title"].toString(),QString("Count"));
        } else {
            QVERIFY(model->validations.ruleAt(2,1).isEmpty());
        }
        auto send=[&](const QString &input){
            QSignalSpy received(&w,&MainWindow::operationReceipt);
            w.submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",n},{"col",n},{"source",input}}}}});
            if (!received.count() && !received.wait(5000)) return QJsonObject{};
            return received.first().first().toJsonObject();
        };
        QCOMPARE(send("100")["outcome"].toString(),QString("committed"));
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(),3,10000);
        const auto rejection=send("101");
        QCOMPARE(rejection["code"].toString(),QString("VALIDATION_FAILED"));
        auto *alert=w.findChild<QMessageBox*>("validationFailed");
        QVERIFY(alert);
        if(format=="ods") QVERIFY(alert->text().startsWith("Range\n"));
        QVERIFY(alert->text().contains(format=="ods"?"Validation!A1":"Validation!B2"));
        alert->accept();
        QTRY_COMPARE(model->index(n-1,n-1).data().toString(),QString("100"));
    }

    void delayedAudit() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        QTcpServer server;
        QVERIFY(server.listen(QHostAddress::LocalHost));
        MainWindow w(opts);
        QSignalSpy start(&w,&MainWindow::serviceReady);
        w.show();
        QTRY_COMPARE_WITH_TIMEOUT(start.count(),1,15000);
        QSignalSpy ready(&w,&MainWindow::workbookReady);
        w.openBook(dir.filePath("audit.dhwb"),true);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(),1,15000);
        auto *client=w.findChild<RestClient*>();
        auto *timer=w.findChild<QTimer*>("validationAuditTimer");
        auto *circle=w.findChild<QAction*>("circleInvalidDataAction");
        auto *clear=w.findChild<QAction*>("clearValidationCirclesAction");
        QVERIFY(client && timer && circle && clear);
        QLabel *status=nullptr;
        for(auto *label:w.findChildren<QLabel*>())
            if(label->accessibleName()=="Storage and calculation status") status=label;
        QVERIFY(status);
        client->configure(QString("http://127.0.0.1:%1").arg(server.serverPort()),"test");
        auto pending=[&]{
            int count=0;
            for(auto *reply:client->findChildren<QNetworkReply*>())
                if(reply->isRunning() && reply->url().path().endsWith("/validations/audit")) ++count;
            return count;
        };
        auto respond=[&](QByteArray code,QJsonObject body){
            QTcpSocket *socket=nullptr;
            QTRY_VERIFY(([&]{
                while(server.hasPendingConnections()) server.nextPendingConnection();
                for(auto *candidate:server.findChildren<QTcpSocket*>())
                    if(candidate->peek(1024).contains("/validations/audit ")){
                        socket=candidate;
                        return true;
                    }
                return false;
            })());
            socket->readAll();
            const auto json=QJsonDocument(body).toJson(QJsonDocument::Compact);
            socket->write("HTTP/1.1 "+code+"\r\nConnection: close\r\nContent-Length: "+
                          QByteArray::number(json.size())+"\r\n\r\n"+json);
            socket->disconnectFromHost();
        };
        circle->trigger();
        QCOMPARE(pending(),1);
        QVERIFY(QMetaObject::invokeMethod(timer,"timeout"));
        QCOMPARE(pending(),1);
        respond("409 Conflict",{{"code","CALCULATION_PENDING"},{"message","Pending"}});
        QTRY_VERIFY(status->text().contains("after calculation"));
        QCOMPARE(timer->interval(),350);
        QTRY_COMPARE(pending(),1);
        respond("200 OK",{{"state","old"}});
        QTRY_COMPARE(status->text(),QString("Validation audit failed"));
        QVERIFY(QMetaObject::invokeMethod(timer,"timeout"));
        QCOMPARE(pending(),0);
        circle->trigger();
        respond("200 OK",{{"state",w.model()->state()},{"has_more",true},
                          {"next_cursor",QJsonObject{{"row",1},{"col",1}}},
                          {"violations",QJsonArray{QJsonObject{{"row",1},{"col",1}}}}});
        QTRY_VERIFY(w.model()->validations.invalid(1,1));
        QCOMPARE(pending(),1);
        QVERIFY(QMetaObject::invokeMethod(timer,"timeout"));
        QCOMPARE(pending(),1);
        respond("408 Timeout",{{"code","TIMEOUT"},{"message","Timed out"}});
        QTRY_COMPARE(status->text(),QString("Validation audit failed"));
        QVERIFY(!w.model()->validations.invalid(1,1));
        QVERIFY(QMetaObject::invokeMethod(timer,"timeout"));
        QCOMPARE(pending(),0);
        circle->trigger();
        QCOMPARE(pending(),1);
        clear->trigger();
        QCOMPARE(pending(),0);
        QCOMPARE(status->text(),QString("Validation circles cleared"));
        circle->trigger();
        QCOMPARE(pending(),1); // Close with an outstanding request.
    }

    void ruleLifecycleAndFilteredOverlay() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("rules.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady),ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("rules.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        auto *model=w.model();
        auto *grid=w.findChild<QTableView*>("grid");
        auto submit=[&](QJsonObject cmd) {
            ready.clear();
            return !w.submit(cmd).isEmpty() && (ready.count() || ready.wait(5000));
        };
        QVERIFY(submit({{"action","edit"},{"cells",QJsonArray{
            QJsonObject{{"row",1},{"col",1},{"source","10"}},
            QJsonObject{{"row",2},{"col",1},{"source","200"}}}}}));
        for (const auto &name:QStringList{"any","whole","decimal","date","time","text_length","custom","list"}) {
            QJsonObject op{{"action","validation_set"},{"type",name},
                {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,2,1})}},
                {"prompt_title",QString(64,QChar(0x754C))},{"prompt",QString(1024,QChar(0x4E2D))},
                {"show_input_message",true}};
            if (name=="list") {
                op["formula1"]="Open,Closed";
                op["show_dropdown"]=false;
            } else if (name=="custom") op["formula1"]="=A1<100";
            else if (name!="any") {
                op["operator"]="between";
                op["formula1"]="=100";
                op["formula2"]="=1";
            }
            QVERIFY2(submit(op),qPrintable(name));
            QTRY_COMPARE(model->validations.ruleAt(1,1)["type"].toString(),name);
            if (name=="list") QVERIFY(!w.findChild<QToolButton*>("validationDropdown")->isVisible());
            op["id"]=model->validations.ruleAt(1,1)["id"];
            op["prompt"]="変更";
            QVERIFY(submit(op));
            QTRY_COMPARE(model->validations.ruleAt(2,1)["prompt"].toString(),QString("変更"));
            QVERIFY(submit({{"action","validation_delete"},{"id",op["id"]}}));
            QTRY_VERIFY(model->validations.ruleAt(1,1).isEmpty());
        }
        QVERIFY(submit({{"action","validation_set"},{"type","whole"},{"operator","less_than"},{"formula1","100"},
                        {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,2,1})}}}));
        ready.clear();
        w.showList({{"r1",1},{"r2",2},{"c1",1},{"c2",1},{"header",false},
                    {"filters",QJsonArray{QJsonObject{{"col",1},{"op",">"},{"value",100}}}}});
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),10000);
        QTRY_COMPARE(model->sourceRow(0),1);
        w.findChild<QAction*>("circleInvalidDataAction")->trigger();
        QTRY_VERIFY(model->validations.invalid(2,1));
        QVERIFY(!model->validations.invalid(1,1));
        QTRY_VERIFY(model->index(0,0).data(Qt::AccessibleDescriptionRole).toString().contains("Invalid data"));
        QPalette dark=grid->palette();
        dark.setColor(QPalette::Base,QColor("#202124"));
        dark.setColor(QPalette::Text,Qt::white);
        grid->setPalette(dark);
        QFont larger=grid->font();
        larger.setPointSize(18);
        grid->setFont(larger);
        grid->setRowHeight(0,42);
        grid->setColumnWidth(0,144);
        QVERIFY(!grid->viewport()->grab().isNull());
    }

    void typedChoicesAndPartialClear() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("typed.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady), ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("typed.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        auto submit=[&](QJsonObject cmd) {
            ready.clear();
            return !w.submit(cmd).isEmpty() && (ready.count() || ready.wait(10000));
        };
        QJsonArray inputs;
        for(const auto &pair:QList<QPair<QString,QString>>{{"001","text"},{"=A1","text"},{"TRUE","boolean"},
                {"1","number"},{"1","text"},{"2026-12-13","date"},
                {"12:30:00","time"},{"2026-12-13T12:30:00","datetime"}})
            inputs.append(QJsonObject{{"row",inputs.size()+1},{"col",3},{"source",pair.first},{"kind",pair.second}});
        QVERIFY(submit({{"action","edit"},{"cells",inputs}}));
        QVERIFY(submit({{"action","validation_set"},{"type","list"},{"formula1","=$C$1:$C$8"},
                        {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,3,1}),QJsonValue(QJsonArray{5,1,6,1})}}}));
        auto *model=w.model();
        auto *button=w.findChild<QToolButton*>("validationDropdown");
        for(int i=0;i<inputs.size();++i){
            QTRY_VERIFY(button && button->isVisible() && button->isEnabled());
            button->click();
            QTRY_VERIFY(w.findChild<QMenu*>("validationChoices"));
            auto *choices=w.findChild<QMenu*>("validationChoices");
            QCOMPARE(choices->actions().size(),inputs.size());
            ready.clear();
            choices->actions()[i]->trigger();
            choices->close();
            QTRY_VERIFY_WITH_TIMEOUT(ready.count(),10000);
            QTRY_COMPARE(model->cell(model->index(0,0))["input_kind"],inputs[i].toObject()["kind"]);
            QTRY_VERIFY(!w.findChild<QMenu*>("validationChoices"));
        }
        QVERIFY(submit({{"action","validation_delete"},{"r1",2},{"c1",1},{"r2",2},{"c2",1}}));
        QTRY_VERIFY(model->validations.ruleAt(2,1).isEmpty() && !model->validations.ruleAt(6,1).isEmpty());
        QVERIFY(submit({{"action","undo"}}));
        QTRY_VERIFY(!model->validations.ruleAt(2,1).isEmpty());
        QVERIFY(submit({{"action","redo"}}));
        QTRY_VERIFY(model->validations.ruleAt(2,1).isEmpty() && !model->validations.ruleAt(1,1).isEmpty());
        QVERIFY(submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",3},{"source","new"}}}}}));
        QVERIFY(submit({{"action","sheet_add"},{"name","Other"}}));
        auto *tabs=w.findChild<QTabBar*>("sheets");
        QTRY_COMPARE(tabs->count(),2);
        tabs->setCurrentIndex(0);
        QTRY_VERIFY(model->sheet()==tabs->tabData(0).toString() && button->isVisible() && button->isEnabled());
        button->click();
        QTRY_VERIFY(w.findChild<QMenu*>("validationChoices"));
        QPointer<QMenu> menu=w.findChild<QMenu*>("validationChoices");
        // cppcheck-suppress nullPointerRedundantCheck ; checked on an earlier line
        QCOMPARE(menu->actions().first()->text(),QString("new"));
        QSignalSpy admissions(&w,&MainWindow::operationAdmitted);
        tabs->setCurrentIndex(1);
        QTRY_COMPARE(model->sheet(),tabs->tabData(1).toString());
        if (menu) {
            menu->actions().first()->trigger();
            menu->close();
        }
        QCOMPARE(admissions.count(),0);
    }

    void clipboardHookRollback() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.handler=QString(DATAHORIZON_FIXTURES)+"/validation_hook.py";
        opts.viewStatePath=dir.filePath("paste.ini");
        MainWindow w(opts);
        QSignalSpy started(&w,&MainWindow::serviceReady), ready(&w,&MainWindow::workbookReady);
        w.show();
        QTRY_VERIFY_WITH_TIMEOUT(started.count(),15000);
        w.openBook(dir.filePath("paste.dhwb"),true);
        QTRY_VERIFY_WITH_TIMEOUT(ready.count(),15000);
        w.submit({{"action","validation_set"},{"type","whole"},{"operator","greater_than"},{"formula1","-10"},
                  {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,1,1})}}});
        QTRY_COMPARE(ready.count(),2);
        auto *grid=w.findChild<QTableView*>("grid");
        grid->setFocus();
        QTRY_VERIFY(!w.model()->validations.ruleAt(1,1).isEmpty());
        const auto state=w.model()->state();
        QSignalSpy receipt(&w,&MainWindow::operationReceipt);
        QApplication::clipboard()->setText("-1");
        w.findChild<QAction*>("pasteAction")->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(receipt.count(),10000);
        QCOMPARE(receipt.last().first().toJsonObject()["outcome"].toString(),QString("rolled_back"));
        QCOMPARE(w.model()->state(),state);
        QVERIFY(!w.model()->validations.ruleAt(1,1).isEmpty());
        ready.clear();
        w.submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",2},{"col",1},{"source","-2"},
                  {"style",QJsonObject{{"bold",true}}}}}}});
        QTRY_VERIFY(ready.count());
        grid->setCurrentIndex(w.model()->index(1,0));
        grid->setFocus();
        w.findChild<QAction*>("copyAction")->trigger();
        QTRY_VERIFY(QApplication::clipboard()->mimeData()->hasFormat("application/x-datahorizon-cells"));
        grid->setCurrentIndex(w.model()->index(0,0));
        auto pasteAction=[&](const QString &name) {
            for(auto *action:w.findChildren<QAction*>())
                if (action->text()==name) return action;
            return static_cast<QAction*>(nullptr);
        };
        auto *values=pasteAction("Paste values only");
        auto *formats=pasteAction("Paste formats only");
        QVERIFY(values && formats);
        receipt.clear();
        values->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(receipt.count(),10000);
        QCOMPARE(receipt.last().first().toJsonObject()["outcome"].toString(),QString("rolled_back"));
        QVERIFY(!w.model()->validations.ruleAt(1,1).isEmpty());
        receipt.clear();
        formats->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(receipt.count(),10000);
        QTRY_VERIFY(!w.model()->validations.ruleAt(1,1).isEmpty());
        const auto outcome=receipt.last().first().toJsonObject()["outcome"].toString();
        QCOMPARE(outcome,QString("committed"));
        QTRY_VERIFY(w.model()->effectiveStyle(w.model()->index(0,0))["bold"].toBool());
    }

    void liveSheet() {
        QTemporaryDir dir;
        StartupOptions opts;
        opts.automaticWorkbook=false;
        opts.viewStatePath=dir.filePath("view.ini");
        MainWindow w(opts);
        QSignalSpy start(&w,&MainWindow::serviceReady);
        w.show();
        QVERIFY(start.count() || start.wait(15000));
        QSignalSpy ready(&w,&MainWindow::workbookReady);
        w.openBook(dir.filePath("example.dhwb"),true);
        QVERIFY(ready.count() || ready.wait(15000));
        auto *model=w.model();
        auto *grid=w.findChild<QTableView*>("grid");
        QVERIFY(grid);
        auto submit=[&](QJsonObject command){
            ready.clear();
            if(w.submit(command).isEmpty()) return false;
            return ready.count() || ready.wait(15000);
        };
        QVERIFY(submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",1},{"source","bad"}}}}}));
        QJsonObject op{{"action","validation_set"},{"type","list"},{"formula1","\"Open,Closed\""},
                       {"ranges",QJsonArray{QJsonValue(QJsonArray{1,1,10,1})}},{"show_input_message",true},{"prompt","Choose status"}};
        QVERIFY(submit(op));
        QTRY_VERIFY_WITH_TIMEOUT(!model->validations.ruleAt(1,1).isEmpty(),5000);
        auto *circle=w.findChild<QAction*>("circleInvalidDataAction");
        QVERIFY(circle);
        circle->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(model->validations.invalid(1,1),5000);
        QVERIFY(model->index(0,0).data(Qt::ToolTipRole).toString().contains("Choose status"));
        w.findChild<QAction*>("freezeTopRowAction")->trigger();
        auto *frozen=w.findChild<QTableView*>("frozenTopRow");
        QTRY_VERIFY(frozen && frozen->isVisible());
        grid->verticalScrollBar()->setValue(40);
        QTRY_VERIFY(model->validations.invalid(1,1));
        QVERIFY(!frozen->viewport()->grab().isNull());
        grid->verticalScrollBar()->setValue(0);
        w.findChild<QAction*>("unfreezePanesAction")->trigger();
        grid->setCurrentIndex(model->index(0,0));
        grid->setFocus();
        QTest::keyClick(grid,Qt::Key_Right);
        QTRY_COMPARE(grid->currentIndex().column(),1);
        QTest::keyClick(grid,Qt::Key_Left);
        QTRY_COMPARE(grid->currentIndex().column(),0);
        QVERIFY(model->validations.invalid(1,1));
        w.findChild<QAction*>("clearValidationCirclesAction")->trigger();
        QVERIFY(!model->validations.invalid(1,1));
        auto *button=w.findChild<QToolButton*>("validationDropdown");
        QTRY_VERIFY(button && button->isVisible());
        button->click();
        QTRY_VERIFY(w.findChild<QMenu*>("validationChoices"));
        auto *choices=w.findChild<QMenu*>("validationChoices");
        QCOMPARE(choices->actions().size(),2);
        ready.clear();
        choices->actions().first()->trigger();
        choices->close();
        QVERIFY(ready.count() || ready.wait(15000));
        QTRY_COMPARE(model->index(0,0).data().toString(),QString("Open"));
        QSignalSpy received(&w,&MainWindow::operationReceipt);
        QVERIFY(!w.submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",1},{"source","bad"}}}}}).isEmpty());
        QVERIFY(received.count() || received.wait(5000));
        auto *alert=w.findChild<QMessageBox*>("validationFailed");
        QVERIFY(alert && alert->text().contains("Sheet1!A1"));
        alert->accept();
        QCOMPARE(model->index(0,0).data().toString(),QString("Open"));
        QTRY_COMPARE(model->cell(model->index(0,0))["source"].toString(),QString("Open"));

        w.findChild<QAction*>("dataValidationAction")->trigger();
        QTRY_VERIFY(w.findChild<DataValidationDialog*>());
        auto *dialog=w.findChild<DataValidationDialog*>();
        QCOMPARE(dialog->operation()["formula1"],op["formula1"]);
        dialog->reject();
        grid->setFocus();
        QApplication::clipboard()->clear();
        w.findChild<QAction*>("copyAction")->trigger();
        auto copied=[]{
            const auto *data=QApplication::clipboard()->mimeData();
            return data && data->data("application/x-datahorizon-cells").contains("clipboard_validations");
        };
        QTRY_VERIFY(copied());
        grid->setCurrentIndex(model->index(1,1));
        ready.clear();
        w.findChild<QAction*>("pasteAction")->trigger();
        QVERIFY(ready.count() || ready.wait(5000));
        QTRY_COMPARE(model->validations.ruleAt(2,2)["formula1"],op["formula1"]);
        QCOMPARE(model->validations.ruleAt(2,2)["anchor"].toArray(),QJsonArray({2,2}));
        grid->setCurrentIndex(model->index(1,1));
        grid->selectionModel()->select(QItemSelection(model->index(1,1),model->index(2,1)),QItemSelectionModel::ClearAndSelect);
        QApplication::clipboard()->clear();
        w.findChild<QAction*>("cutAction")->trigger();
        QTRY_VERIFY(QApplication::clipboard()->mimeData() &&
                    QApplication::clipboard()->mimeData()->data("application/x-datahorizon-cells").contains("\"cut\":true"));
        grid->setCurrentIndex(model->index(2,1));
        ready.clear();
        w.findChild<QAction*>("pasteAction")->trigger();
        QVERIFY(ready.count() || ready.wait(5000));
        QTRY_VERIFY(model->validations.ruleAt(2,2).isEmpty() && !model->validations.ruleAt(3,2).isEmpty());
        grid->setCurrentIndex(model->index(0,0));
        op["error_style"]="warning";
        QVERIFY(submit(op));
        QVERIFY(submit({{"action","edit"},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",1},{"source","bad"}}}}}));
        QTRY_VERIFY(w.findChild<QPushButton*>("undoValidationWarning"));
        ready.clear();
        w.findChild<QPushButton*>("undoValidationWarning")->click();
        QVERIFY(ready.count() || ready.wait(15000));
        QTRY_COMPARE(model->index(0,0).data().toString(),QString("Open"));
    }
};
QTEST_MAIN(ValidationTests)
#include "test_validations_desktop.moc"
