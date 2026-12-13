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

        w.findChild<QAction*>("dataValidationAction")->trigger();
        QTRY_VERIFY(w.findChild<DataValidationDialog*>());
        auto *dialog=w.findChild<DataValidationDialog*>();
        QCOMPARE(dialog->operation()["formula1"],op["formula1"]);
        dialog->reject();
        grid->setFocus();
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
