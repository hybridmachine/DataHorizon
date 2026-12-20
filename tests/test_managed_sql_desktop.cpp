// SPDX-License-Identifier: GPL-3.0-only
// Query Workbench "Run as Change…" (managed SQL DML) against a scripted local
// REST double: preview -> review dialog -> sql_execute submission -> receipt.
// liveMainWindowSqlChangeUndoRedo drives the same flow end to end through a real
// MainWindow and its owned local service.
#include "mainwindow.h"
#include "queryworkbench.h"
#include "restclient.h"
#include <QAccessible>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QMap>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QScopeGuard>
#include <QSignalSpy>
#include <QTabWidget>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTextBlock>
#include <QTextDocument>
#include <QTextLayout>
#include <QTimer>
#include <QtTest>
#include <memory>

namespace {

/// Minimal HTTP/1.1 responder: hands each complete JSON request to the test, which scripts the reply.
class FakeService {
public:
    FakeService(){server.listen(QHostAddress::LocalHost);}
    QString url()const{return QString("http://127.0.0.1:%1").arg(server.serverPort());}
    /// Waits for a complete request to @p path, consumes it and keeps its socket for respond().
    bool await(const QByteArray &path,QJsonObject *body=nullptr,int timeoutMs=5000){
        QElapsedTimer clock;clock.start();
        while(clock.elapsed()<timeoutMs){
            while(server.hasPendingConnections())server.nextPendingConnection();
            for(auto *candidate:server.findChildren<QTcpSocket*>()){
                const auto data=candidate->peek(1<<20);const int end=int(data.indexOf("\r\n\r\n"));
                if(end<0 || !data.left(end).contains(" "+path+" "))continue;
                const auto headers=data.left(end).toLower();int length=0;const int at=int(headers.indexOf("content-length:"));
                if(at>=0){int lineEnd=int(headers.indexOf("\r\n",at));if(lineEnd<0)lineEnd=int(headers.size());length=headers.mid(at+15,lineEnd-at-15).trimmed().toInt();}
                if(data.size()<end+4+length)continue;
                candidate->read(end+4+length);if(body)*body=QJsonDocument::fromJson(data.mid(end+4,length)).object();
                socket=candidate;return true;
            }
            QTest::qWait(5);
        }
        return false;
    }
    void respond(const QByteArray &status,const QJsonObject &payload){
        const auto json=QJsonDocument(payload).toJson(QJsonDocument::Compact);
        socket->write("HTTP/1.1 "+status+"\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "+QByteArray::number(json.size())+"\r\n\r\n"+json);
        socket->disconnectFromHost();socket=nullptr;
    }
    bool pending(const QByteArray &path){
        while(server.hasPendingConnections())server.nextPendingConnection();
        for(auto *candidate:server.findChildren<QTcpSocket*>())if(candidate->peek(1<<20).contains(" "+path+" "))return true;
        return false;
    }
    QTcpServer server;
    QTcpSocket *socket=nullptr;
};

const QByteArray previewPath="/v1/workbooks/wb-1/sql/preview";

QJsonObject info(const QString &state,const QJsonObject &extra={}){
    QJsonObject result{{"id","wb-1"},{"state",state},{"path","/tmp/managed-sql.dhwb"}};
    for(auto it=extra.begin();it!=extra.end();++it)result[it.key()]=it.value();
    return result;
}

QJsonObject catalog(){
    return {{"tables",QJsonArray{QJsonObject{{"id","t-1"},{"name","Orders"},{"columns",QJsonArray{
        QJsonObject{{"id","c-note"},{"name","Note"},{"type","text"}},
        QJsonObject{{"id","c-total"},{"name","Total"},{"type","number"}}}}}}}};
}

QJsonObject previewReply(const QString &state,bool canApply=true){
    const QJsonObject table{{"table_id","t-1"},{"table_name","Orders"},{"inserted",1},{"updated",1},{"deleted",0},{"net_rows",2}};
    return {{"state",state},{"can_apply",canApply},{"review_digest",QStringLiteral("d").repeated(64)},{"hooks_executed",false},
            {"summary",QJsonObject{{"raw_events",2},{"charged_bytes",300},{"inserted",1},{"updated",1},{"deleted",0},{"net_rows",2},{"tables",QJsonArray{table}}}},
            {"samples",QJsonArray{
                QJsonObject{{"table_id","t-1"},{"table_name","Orders"},{"row_id","7"},{"op","update"},
                            {"before",QJsonObject{{"c-note",QJsonValue(QJsonValue::Null)},{"c-total",5}}},{"after",QJsonObject{{"c-note",""},{"c-total",5}}}},
                QJsonObject{{"table_id","t-1"},{"table_name","Orders"},{"row_id","8"},{"op","insert"},
                            {"before",QJsonValue(QJsonValue::Null)},{"after",QJsonObject{{"c-note","new"},{"c-total",9}}}}}},
            {"returning",QJsonValue(QJsonValue::Null)},
            {"report",QJsonArray{"Preview ran inside a rolled-back savepoint. Required Python rules and event bindings do not run during preview and will run on Apply."}}};
}

struct Bench {
    FakeService service;
    RestClient client;
    std::unique_ptr<QueryWorkbench> view;
    Bench(){
        client.configure(service.url(),"test");
        view=std::make_unique<QueryWorkbench>(&client);
        view->bind(info("s1"));view->setCatalog(catalog());view->setLocked(false);view->show();
    }
    QPlainTextEdit *sql()const{return view->findChild<QPlainTextEdit*>("querySql");}
    QPushButton *runChange()const{return view->findChild<QPushButton*>("runSqlChange");}
    QTableWidget *grid()const{return view->findChild<QTableWidget*>("queryResults");}
    QLabel *status()const{return view->findChild<QLabel*>("queryStatus");}
};

/// What the review dialog showed when the test handler inspected it.
struct Review {
    int calls=0;
    QStringList summary,columns,changes,beforeRoles,afterRoles,afterText;
    QString notice,headline;
    bool cancelDefault=false,applyEnabled=false,applyDefault=true;
};

std::function<int(QDialog &)> reviewer(Review &seen,const char *button){
    return [&seen,button](QDialog &dialog){
        ++seen.calls;
        if(auto *summary=dialog.findChild<QTableWidget*>("sqlChangeSummary"))
            for(int row=0;row<summary->rowCount();++row){QStringList cells;for(int col=0;col<summary->columnCount();++col)cells.append(summary->item(row,col)->text());seen.summary.append(cells.join(','));}
        if(auto *samples=dialog.findChild<QTableWidget*>("sqlChangeSamples"))
            for(int row=0;row<samples->rowCount();++row){
                seen.changes.append(samples->item(row,2)->text());seen.columns.append(samples->item(row,3)->text());
                seen.beforeRoles.append(samples->item(row,4)->data(Qt::UserRole).toString());seen.afterRoles.append(samples->item(row,5)->data(Qt::UserRole).toString());
                seen.afterText.append(samples->item(row,5)->text());
            }
        if(auto *notice=dialog.findChild<QLabel*>("sqlChangePreviewNotice"))seen.notice=notice->text();
        if(auto *headline=dialog.findChild<QLabel*>("sqlChangeHeadline"))seen.headline=headline->text();
        auto *apply=dialog.findChild<QPushButton*>("applySqlChange");auto *cancel=dialog.findChild<QPushButton*>("cancelSqlChange");
        seen.applyEnabled=apply && apply->isEnabled();seen.applyDefault=apply && apply->isDefault();seen.cancelDefault=cancel && cancel->isDefault();
        if(qstrcmp(button,"force-accept")==0)return int(QDialog::Accepted);
        if(auto *target=dialog.findChild<QPushButton*>(button))target->click();
        return dialog.result();
    };
}

/// Synchronous request on @p client (GET when @p post is false). The shared reply outlives a timed-out wait.
QJsonObject restCall(RestClient *client,const QString &path,const QJsonObject &body,QString *error,bool post=true){
    struct Reply{bool done=false;QJsonObject payload;QString message;};
    auto reply=std::make_shared<Reply>();
    client->request(path,body,[reply](QJsonObject result,QString message){reply->done=true;reply->payload=result;reply->message=message;},post);
    if(!QTest::qWaitFor([reply]{return reply->done;},15000)){*error=QStringLiteral("Timed out waiting for ")+path;return {};}
    *error=reply->message;
    return reply->payload;
}

/// Stored Orders rows (code -> qty), read through REST at the workbook's current state.
QMap<QString,qint64> storedOrders(RestClient *client,const QString &workbook,QString *error){
    const auto info=restCall(client,QStringLiteral("/v1/workbooks/")+workbook,{},error,false);
    if(!error->isEmpty())return {};
    const auto page=restCall(client,QStringLiteral("/v1/workbooks/")+workbook+QStringLiteral("/tables/read"),
                             {{"table","Orders"},{"expected_state",info["state"]}},error);
    if(!error->isEmpty())return {};
    QString codeId,qtyId;
    for(const auto &entry:page["columns"].toArray()){
        const auto column=entry.toObject();
        if(column["name"].toString()==QLatin1String("code"))codeId=column["id"].toString();
        else if(column["name"].toString()==QLatin1String("qty"))qtyId=column["id"].toString();
    }
    QMap<QString,qint64> rows;
    for(const auto &entry:page["records"].toArray()){
        const auto values=entry.toObject()["values"].toObject();
        rows.insert(values[codeId].toString(),values[qtyId].toInteger());
    }
    return rows;
}

QString describe(const QMap<QString,qint64> &rows){
    QStringList parts;for(auto it=rows.cbegin();it!=rows.cend();++it)parts.append(it.key()+QStringLiteral("=")+QString::number(it.value()));
    return parts.join(QStringLiteral(", "));
}

/// Waits for the operation to finish, succeed and refresh the window.
bool finishedAndReady(QSignalSpy &done,QSignalSpy &ready,int timeoutMs){
    if(!QTest::qWaitFor([&]{return !done.isEmpty();},timeoutMs) || !done.last().at(0).toBool())return false;
    return QTest::qWaitFor([&]{return !ready.isEmpty();},timeoutMs);
}

/// MainWindow::submit, retried while the window is briefly busy, then waits for its commit and refresh.
bool submitAndWait(MainWindow &window,const QJsonObject &operation,int timeoutMs=15000){
    QSignalSpy done(&window,&MainWindow::operationFinished),ready(&window,&MainWindow::workbookReady);
    if(!QTest::qWaitFor([&]{return !window.submit(operation).isEmpty();},timeoutMs))return false;
    return finishedAndReady(done,ready,timeoutMs);
}

/// Triggers a MainWindow action (retried until the window admits its operation), then waits for commit and refresh.
bool triggerAndWait(MainWindow &window,QAction *action,int timeoutMs=15000){
    QSignalSpy admitted(&window,&MainWindow::operationAdmitted),done(&window,&MainWindow::operationFinished),ready(&window,&MainWindow::workbookReady);
    if(!QTest::qWaitFor([&]{if(admitted.isEmpty() && action->isEnabled())action->trigger();return !admitted.isEmpty();},timeoutMs))return false;
    return finishedAndReady(done,ready,timeoutMs);
}

} // namespace

class ManagedSqlDesktopTests : public QObject {
    Q_OBJECT
private slots:
    void highlightsChangeKeywords() {
        RestClient client;QueryWorkbench view(&client);auto *sql=view.findChild<QPlainTextEdit*>("querySql");QVERIFY(sql);
        const QString text="INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = excluded.a RETURNING a; DELETE FROM t; INSERT OR REPLACE INTO t VALUES (1) -- DO NOTHING";
        sql->setPlainText(text);
        QTest::qWait(20); // QSyntaxHighlighter defers its first pass after setDocument().
        const auto formats=sql->document()->firstBlock().layout()->formats();
        auto keywordAt=[&](qsizetype position){for(const auto &range:formats)if(range.start<=position && position<range.start+range.length)return range.format.foreground().color()==QColor(0x60,0xA5,0xFA) && range.format.fontWeight()==QFont::Bold;return false;};
        for(const auto *word:{"INSERT","INTO","CONFLICT","DO","UPDATE","SET","RETURNING","DELETE","REPLACE"})QVERIFY2(keywordAt(text.indexOf(QLatin1String(word))),word);
        QVERIFY2(keywordAt(text.indexOf(QLatin1String("excluded"))),"EXCLUDED is case-insensitive");
        QVERIFY2(!keywordAt(text.lastIndexOf(QLatin1String("NOTHING"))),"Keywords inside comments stay comment-formatted");
    }

    void runAsChangeEnablement() {
        RestClient client;QueryWorkbench view(&client);auto *change=view.findChild<QPushButton*>("runSqlChange");QVERIFY(change);
        QVERIFY2(!change->isEnabled(),"Locked and unbound by default");
        view.bind(info("s1"));view.setLocked(false);QVERIFY2(!change->isEnabled(),"Empty SQL");
        auto *sql=view.findChild<QPlainTextEdit*>("querySql");sql->setPlainText("   \n");QVERIFY2(!change->isEnabled(),"Whitespace-only SQL");
        sql->setPlainText("DELETE FROM Orders");QVERIFY(change->isEnabled());
        view.setLocked(true);QVERIFY2(!change->isEnabled(),"Workbook locked");
        view.setLocked(false);QVERIFY(change->isEnabled());
        view.bind(info("s1",{{"readonly",true}}));QVERIFY2(!change->isEnabled(),"Read-only workbook");
        view.bind(info("s1",{{"repair",true}}));QVERIFY2(!change->isEnabled(),"Restricted repair handle");
        view.bind(info("s1"));QVERIFY(change->isEnabled());
        QVERIFY2(view.findChild<QPushButton*>("runQuery")->isEnabled(),"Run Query stays available alongside Run as Change");
    }

    void previewReviewApplyAndReturning() {
        Bench bench;QVERIFY(bench.service.server.isListening());
        const QString statement="UPDATE Orders SET Note = '' WHERE Note IS NULL RETURNING _dh_row_id, Note";
        bench.sql()->setPlainText(statement);QVERIFY(bench.runChange()->isEnabled());
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"applySqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested),busy(bench.view.get(),&QueryWorkbench::busyRequested),
                   refreshed(bench.view.get(),&QueryWorkbench::refreshRequested),issues(bench.view.get(),&QueryWorkbench::issue);
        bench.runChange()->click();
        QJsonObject preview;QVERIFY(bench.service.await(previewPath,&preview));
        QCOMPARE(preview,(QJsonObject{{"sql",statement},{"parameters",QJsonArray{}},{"values",QJsonObject{}},{"sample_limit",20},{"expected_state","s1"}}));
        QVERIFY2(bench.view->hasPendingChange() && !bench.runChange()->isEnabled(),"Busy while the preview runs");
        QCOMPARE(busy.count(),1);QCOMPARE(busy.at(0).at(0).toBool(),true);
        bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(submitted.count(),1);
        QCOMPARE(busy.count(),2);QCOMPARE(busy.at(1).at(0).toBool(),false);
        // Review dialog contents.
        QCOMPARE(seen.calls,1);
        QCOMPARE(seen.summary,QStringList{"Orders,1,1,0,2"});
        QVERIFY(seen.headline.contains("2 net rows"));
        QVERIFY(seen.notice.contains("rolled-back savepoint"));QVERIFY(seen.notice.contains("will run on Apply"));
        QCOMPARE(seen.columns,(QStringList{"Note","Note","Total"}));
        QCOMPARE(seen.changes,(QStringList{"Update","Insert","Insert"}));
        QCOMPARE(seen.beforeRoles,(QStringList{"null","absent","absent"}));
        QCOMPARE(seen.afterRoles,(QStringList{"empty","value","value"}));
        QCOMPARE(seen.afterText.at(1),QString("new"));
        QVERIFY2(seen.cancelDefault && !seen.applyDefault,"Cancel is the safe default");QVERIFY(seen.applyEnabled);
        // Submitted operation.
        const auto operation=submitted.at(0).at(0).toJsonObject();
        QCOMPARE(operation["action"].toString(),QString("sql_execute"));
        QCOMPARE(operation["sql"].toString(),statement);
        QCOMPARE(operation["parameters"].toArray(),QJsonArray{});QCOMPARE(operation["values"].toObject(),QJsonObject{});
        QCOMPARE(operation["review_digest"].toString(),QStringLiteral("d").repeated(64));
        QCOMPARE(operation["expected_state"].toString(),QString("s1"));QCOMPARE(operation["workbook"].toString(),QString("wb-1"));
        QVERIFY2(!bench.runChange()->isEnabled(),"No second change before admission");
        // Admission and committed receipt with RETURNING rows.
        bench.view->operationAdmitted("op-1");QCOMPARE(bench.view->pendingChangeOperation(),QString("op-1"));
        bench.view->operationReceipt({{"operation_id","other"},{"outcome","committed"},{"state","sX"}});
        QCOMPARE(bench.view->pendingChangeOperation(),QString("op-1"));QCOMPARE(refreshed.count(),0);
        bench.view->operationReceipt({{"operation_id","op-1"},{"outcome","committed"},{"state","s2"},{"changed_cells",0},
            {"sql_summary",QJsonObject{{"inserted",0},{"updated",2},{"deleted",0},{"net_rows",2},{"tables",QJsonArray{}}}},
            {"returning",QJsonObject{{"columns",QJsonArray{"_dh_row_id","Note"}},{"rows",QJsonArray{QJsonArray{7,""},QJsonArray{9,QJsonValue(QJsonValue::Null)}}},{"truncated",false}}}});
        QVERIFY(!bench.view->hasPendingChange());QCOMPARE(refreshed.count(),1);QCOMPARE(issues.count(),0);
        QVERIFY(bench.status()->text().contains("SQL change applied: 2 net rows"));
        QVERIFY(bench.status()->text().contains("2 RETURNING rows"));
        auto *grid=bench.grid();QCOMPARE(grid->rowCount(),2);QCOMPARE(grid->columnCount(),2);
        QCOMPARE(grid->horizontalHeaderItem(1)->text(),QString("Note"));
        QCOMPARE(grid->item(0,0)->text(),QString("7"));
        QCOMPARE(grid->item(0,1)->data(Qt::UserRole).toString(),QString("empty"));
        QCOMPARE(grid->item(1,1)->data(Qt::UserRole).toString(),QString("null"));QCOMPARE(grid->item(1,1)->text(),QString("NULL"));
        QVERIFY(bench.runChange()->isEnabled());
        // The refresh to the committed state keeps the RETURNING rows; a later state change clears them.
        bench.view->bind(info("s2"));QCOMPARE(grid->rowCount(),2);QVERIFY(bench.status()->text().contains("SQL change applied"));
        bench.view->bind(info("s3"));QCOMPARE(grid->rowCount(),0);
    }

    void cancelLeavesStateUntouched() {
        Bench bench;bench.sql()->setPlainText("DELETE FROM Orders");
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"cancelSqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested),issues(bench.view.get(),&QueryWorkbench::issue),refreshed(bench.view.get(),&QueryWorkbench::refreshRequested);
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(seen.calls,1);
        QCOMPARE(submitted.count(),0);QCOMPARE(issues.count(),0);QCOMPARE(refreshed.count(),0);
        QVERIFY(!bench.view->hasPendingChange());QVERIFY(bench.runChange()->isEnabled());
        QVERIFY(bench.status()->text().contains("cancelled"));
        QCOMPARE(bench.sql()->toPlainText(),QString("DELETE FROM Orders"));
        QTest::qWait(50);QVERIFY2(!bench.service.pending("/v1/workbooks/wb-1/operations"),"Cancel sends nothing");
    }

    void blockedPreviewCannotApply() {
        Bench bench;bench.sql()->setPlainText("DELETE FROM Orders");
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"force-accept"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested);
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));bench.service.respond("200 OK",previewReply("s1",false));
        QTRY_COMPARE(seen.calls,1);
        QVERIFY(!seen.applyEnabled);QVERIFY(seen.notice.contains("Apply is blocked"));
        QCOMPARE(submitted.count(),0);QVERIFY(!bench.view->hasPendingChange());
    }

    void previewErrorSurfacesIssue() {
        Bench bench;bench.sql()->setPlainText("UPDATE cells SET value = 1");
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"applySqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested),issues(bench.view.get(),&QueryWorkbench::issue),busy(bench.view.get(),&QueryWorkbench::busyRequested);
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));
        bench.service.respond("400 Bad Request",{{"code","SQL_DENIED"},{"message","Writes to internal tables are denied."},{"outcome","rejected"}});
        QTRY_COMPARE(issues.count(),1);
        const auto message=issues.at(0).at(0).toString();QVERIFY(message.contains("SQL_DENIED"));QVERIFY(message.contains("Writes to internal tables are denied."));
        QCOMPARE(seen.calls,0);QCOMPARE(submitted.count(),0);QCOMPARE(busy.count(),2);QCOMPARE(busy.at(1).at(0).toBool(),false);
        QVERIFY(!bench.view->hasPendingChange());QVERIFY(bench.runChange()->isEnabled());QVERIFY(bench.status()->text().contains("SQL_DENIED"));
    }

    void stalePreviewIsNotReviewed() {
        Bench bench;bench.sql()->setPlainText("DELETE FROM Orders");
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"applySqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested),issues(bench.view.get(),&QueryWorkbench::issue);
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));
        bench.view->bind(info("s9"));
        bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(issues.count(),1);QVERIFY(issues.at(0).at(0).toString().contains("changed during preview"));
        QCOMPARE(seen.calls,0);QCOMPARE(submitted.count(),0);QVERIFY(!bench.view->hasPendingChange());
    }

    void admissionRejectedAndRolledBack() {
        Bench bench;bench.sql()->setPlainText("UPDATE Orders SET Total = -1");
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"applySqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested),issues(bench.view.get(),&QueryWorkbench::issue),refreshed(bench.view.get(),&QueryWorkbench::refreshRequested);
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(submitted.count(),1);
        bench.view->admissionRejected();
        QCOMPARE(issues.count(),1);QVERIFY(issues.at(0).at(0).toString().contains("not submitted"));
        QVERIFY(!bench.view->hasPendingChange());QVERIFY(bench.runChange()->isEnabled());
        // Second attempt: admitted, then rolled back by a required rule.
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(submitted.count(),2);
        bench.view->operationAdmitted("op-2");
        bench.view->operationReceipt({{"operation_id","op-2"},{"outcome","rolled_back"},{"code","RULE_FAILED"},{"message","Total must be positive"}});
        QCOMPARE(issues.count(),2);
        const auto message=issues.at(1).at(0).toString();QVERIFY(message.contains("rolled back"));QVERIFY(message.contains("RULE_FAILED"));QVERIFY(message.contains("Total must be positive"));
        QVERIFY(bench.status()->text().contains("Stored data is unchanged"));
        QCOMPARE(refreshed.count(),0);QCOMPARE(bench.grid()->rowCount(),0);QVERIFY(!bench.view->hasPendingChange());QVERIFY(bench.runChange()->isEnabled());
        // An unknown outcome keeps the operation pending for reconciliation.
        bench.runChange()->click();QVERIFY(bench.service.await(previewPath));bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(submitted.count(),3);bench.view->operationAdmitted("op-3");
        bench.view->operationReceipt({{"operation_id","op-3"},{"outcome","unknown"},{"message","Lost reply"}});
        QCOMPARE(bench.view->pendingChangeOperation(),QString("op-3"));QVERIFY(!bench.runChange()->isEnabled());
        QVERIFY(bench.status()->text().contains("op-3"));
    }

    void reusesParameterPrompt() {
        Bench bench;
        bench.view->setDefinition({{"sql","DELETE FROM Orders WHERE _dh_row_id = :id AND Note IS :note"},
                                   {"parameters",QJsonArray{QJsonObject{{"name","id"},{"type","integer"},{"nullable",false}},QJsonObject{{"name","note"},{"type","text"},{"nullable",true}}}}});
        Review seen;bench.view->setChangeReviewHandler(reviewer(seen,"applySqlChange"));
        QSignalSpy submitted(bench.view.get(),&QueryWorkbench::submitRequested);
        QTimer prompt;prompt.setInterval(10);
        connect(&prompt,&QTimer::timeout,bench.view.get(),[&]{
            auto *dialog=qobject_cast<QDialog*>(QApplication::activeModalWidget());if(!dialog || dialog->objectName()!="sqlChangeParameterValues")return;
            dialog->findChild<QLineEdit*>("recordInput_0")->setText("7");dialog->findChild<QCheckBox*>("recordNull_1")->setChecked(true);
            dialog->findChild<QDialogButtonBox*>()->button(QDialogButtonBox::Save)->click();
        });
        prompt.start();bench.runChange()->click();prompt.stop();
        QJsonObject preview;QVERIFY(bench.service.await(previewPath,&preview));
        QCOMPARE(preview["values"].toObject(),(QJsonObject{{"id","7"},{"note",QJsonValue(QJsonValue::Null)}}));
        QCOMPARE(preview["parameters"].toArray().size(),2);
        bench.service.respond("200 OK",previewReply("s1"));
        QTRY_COMPARE(submitted.count(),1);
        const auto operation=submitted.at(0).at(0).toJsonObject();
        QCOMPARE(operation["values"],preview["values"]);QCOMPARE(operation["parameters"],preview["parameters"]);
    }

    void cancelledParameterPromptSendsNothing() {
        Bench bench;
        bench.view->setDefinition({{"sql","DELETE FROM Orders WHERE _dh_row_id = :id"},{"parameters",QJsonArray{QJsonObject{{"name","id"},{"type","integer"},{"nullable",false}}}}});
        QTimer prompt;prompt.setInterval(10);
        connect(&prompt,&QTimer::timeout,bench.view.get(),[&]{auto *dialog=qobject_cast<QDialog*>(QApplication::activeModalWidget());if(dialog && dialog->objectName()=="sqlChangeParameterValues")dialog->reject();});
        prompt.start();bench.runChange()->click();prompt.stop();
        QTest::qWait(50);QVERIFY(!bench.service.pending(previewPath));QVERIFY(!bench.view->hasPendingChange());QVERIFY(bench.runChange()->isEnabled());
    }

    /// Real MainWindow + owned local service: Run as Change -> real preview -> review -> MainWindow::submit ->
    /// /operations receipt -> refresh with RETURNING rows -> Undo and Redo through the window's actions.
    void liveMainWindowSqlChangeUndoRedo() {
        QTemporaryDir temp;QVERIFY(temp.isValid());
        StartupOptions options;options.automaticWorkbook=false;options.viewStatePath=temp.filePath("views-live-sql.ini");
        MainWindow window(options);
        QSignalSpy started(&window,&MainWindow::serviceReady);window.show();
        QTRY_COMPARE_WITH_TIMEOUT(started.count(),1,15000);
        QSignalSpy opened(&window,&MainWindow::workbookReady);
        window.openBook(temp.filePath("live-sql.dhwb"),true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(),1,15000);
        auto *client=window.findChild<RestClient *>(QString(),Qt::FindDirectChildrenOnly);QVERIFY(client);

        // A native table seeded through MainWindow::submit, the path every desktop mutation takes.
        QVERIFY(submitAndWait(window,{{"action","table_create"},{"name","Orders"},{"columns",QJsonArray{
            QJsonObject{{"name","code"},{"type","text"},{"required",true},{"unique",true}},
            QJsonObject{{"name","qty"},{"type","integer"},{"required",true}}}}}));
        QVERIFY(submitAndWait(window,{{"action","table_insert"},{"table","Orders"},{"rows",QJsonArray{
            QJsonObject{{"code","A1"},{"qty",1}},QJsonObject{{"code","A2"},{"qty",2}},
            QJsonObject{{"code","B1"},{"qty",3}},QJsonObject{{"code","B2"},{"qty",4}}}}}));
        const auto workbook=window.model()->workbook();QVERIFY(!workbook.isEmpty());
        const QMap<QString,qint64> original{{"A1",1},{"A2",2},{"B1",3},{"B2",4}},changed{{"A1",11},{"A2",12},{"B1",3},{"B2",4}};
        QString error;auto stored=storedOrders(client,workbook,&error);
        QVERIFY2(error.isEmpty(),qPrintable(error));QVERIFY2(stored==original,qPrintable(describe(stored)));

        // Data > Tables and queries…, then the SQL page.
        auto *relational=window.findChild<QWidget *>("relationalWorkbench");auto *openRelational=window.findChild<QAction *>("relationalWorkbenchAction");
        QVERIFY(relational && openRelational);
        QVERIFY2(QTest::qWaitFor([&]{if(!relational->isVisible())openRelational->trigger();return relational->isVisible();},10000),"Tables and queries did not open");
        auto *pages=window.findChild<QTabWidget *>("relationalPages");QVERIFY(pages);pages->setCurrentIndex(1);
        auto *query=window.findChild<QueryWorkbench *>();QVERIFY(query);
        auto *runChange=query->findChild<QPushButton *>("runSqlChange");auto *grid=query->findChild<QTableWidget *>("queryResults");auto *status=query->findChild<QLabel *>("queryStatus");
        QVERIFY(runChange && grid && status);
        const QString statement="UPDATE Orders SET qty = qty + :delta WHERE qty <= :ceiling RETURNING code, qty";
        query->setDefinition({{"sql",statement},{"parameters",QJsonArray{QJsonObject{{"name","delta"},{"type","integer"},{"nullable",false}},
                                                                      QJsonObject{{"name","ceiling"},{"type","integer"},{"nullable",false}}}}});
        QTRY_VERIFY_WITH_TIMEOUT(runChange->isEnabled(),10000);

        int reviews=0;bool applyEnabled=false;QString headline,notice;
        bool appliedByKeyboard=false;
        query->setChangeReviewHandler([&](QDialog &dialog){
            ++reviews;
            if(auto *label=dialog.findChild<QLabel *>("sqlChangeHeadline"))headline=label->text();
            if(auto *label=dialog.findChild<QLabel *>("sqlChangePreviewNotice"))notice=label->text();
            auto *apply=dialog.findChild<QPushButton *>("applySqlChange");applyEnabled=apply && apply->isEnabled();
            if(!applyEnabled)return int(QDialog::Rejected);
            // Enter the real dialog loop so its default focus and accessible
            // controls are exercised before the operation is submitted.
            QTimer::singleShot(5000,&dialog,&QDialog::reject);
            QTimer::singleShot(0,&dialog,[&]{
                const auto cleanup=qScopeGuard([&]{if(dialog.isVisible())dialog.reject();});
                auto *cancel=dialog.findChild<QPushButton *>("cancelSqlChange");
                auto *summary=dialog.findChild<QTableWidget *>("sqlChangeSummary");
                auto *samples=dialog.findChild<QTableWidget *>("sqlChangeSamples");
                QVERIFY(cancel && cancel->isDefault() && summary && samples);
                QCOMPARE(dialog.focusWidget(),cancel);
                auto *counts=QAccessible::queryAccessibleInterface(summary);
                auto *changes=QAccessible::queryAccessibleInterface(samples);
                QVERIFY(counts && changes);
                QCOMPARE(counts->text(QAccessible::Name),QString("Rows changed per table"));
                QCOMPARE(changes->text(QAccessible::Name),QString("Sample rows before and after the change"));

                // Follow platform button order, then retrace the same focus path.
                QList<QWidget *> path;
                for(int i=0;i<4;++i){
                    auto *control=dialog.focusWidget();
                    QVERIFY(control && !path.contains(control));
                    path.append(control);
                    if(control==summary || control==samples){
                        auto *table=qobject_cast<QTableWidget *>(control);
                        QTest::keyClick(table,Qt::Key_Home);
                        QTest::keyClick(table,Qt::Key_Right);
                        QCOMPARE(table->currentColumn(),1);
                    }
                    QTest::keyClick(control,Qt::Key_Tab);
                }
                QCOMPARE(dialog.focusWidget(),cancel);
                QVERIFY(path.contains(summary) && path.contains(samples) && path.contains(apply));
                for(auto it=path.crbegin();it!=path.crend();++it){
                    QTest::keyClick(dialog.focusWidget(),Qt::Key_Backtab,Qt::ShiftModifier);
                    QCOMPARE(dialog.focusWidget(),*it);
                }
                for(int i=0;i<path.indexOf(apply);++i)
                    QTest::keyClick(dialog.focusWidget(),Qt::Key_Tab);
                QCOMPARE(dialog.focusWidget(),apply);
                appliedByKeyboard=true;
                QTest::keyClick(apply,Qt::Key_Space);
            });
            return dialog.exec();
        });
        bool prompted=false;QTimer prompt;prompt.setInterval(10);
        connect(&prompt,&QTimer::timeout,&window,[&]{
            auto *dialog=qobject_cast<QDialog *>(QApplication::activeModalWidget());
            if(prompted || !dialog || dialog->objectName()!="sqlChangeParameterValues")return;
            prompted=true;
            dialog->findChild<QLineEdit *>("recordInput_0")->setText("10");
            dialog->findChild<QLineEdit *>("recordInput_1")->setText("2");
            dialog->findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Save)->click();
        });
        QSignalSpy submitted(query,&QueryWorkbench::submitRequested),issues(query,&QueryWorkbench::issue);
        QSignalSpy finished(&window,&MainWindow::operationFinished),receipts(&window,&MainWindow::operationReceipt),ready(&window,&MainWindow::workbookReady);
        prompt.start();runChange->click();prompt.stop();
        QVERIFY2(prompted,"Run as Change prompts for typed parameter values");
        auto problem=[&]{return issues.isEmpty()?status->text():issues.last().at(0).toString();};
        QVERIFY2(QTest::qWaitFor([&]{return reviews==1;},15000),qPrintable(problem()));
        QVERIFY(applyEnabled);
        QVERIFY(appliedByKeyboard);
        QVERIFY2(headline.contains("2 net rows"),qPrintable(headline));
        QVERIFY2(notice.contains("will run on Apply"),qPrintable(notice));
        QVERIFY2(finishedAndReady(finished,ready,20000),qPrintable(problem()));

        QCOMPARE(submitted.count(),1);
        const auto operation=submitted.at(0).at(0).toJsonObject();
        QCOMPARE(operation["action"].toString(),QString("sql_execute"));
        QCOMPARE(operation["sql"].toString(),statement);
        QCOMPARE(operation["review_digest"].toString().size(),64);
        QVERIFY(!receipts.isEmpty());
        const auto receipt=receipts.last().at(0).toJsonObject();
        QCOMPARE(receipt["outcome"].toString(),QString("committed"));
        QCOMPARE(receipt["sql_summary"].toObject()["net_rows"].toInt(),2);

        // RETURNING rows survive the refresh to the committed state.
        QTRY_COMPARE_WITH_TIMEOUT(grid->rowCount(),2,5000);
        QCOMPARE(grid->columnCount(),2);
        QCOMPARE(grid->horizontalHeaderItem(0)->text(),QString("code"));QCOMPARE(grid->horizontalHeaderItem(1)->text(),QString("qty"));
        QStringList returned;for(int row=0;row<grid->rowCount();++row)returned.append(grid->item(row,0)->text()+QStringLiteral("=")+grid->item(row,1)->text());
        returned.sort();QCOMPARE(returned,(QStringList{"A1=11","A2=12"}));
        QVERIFY2(status->text().contains("SQL change applied: 2 net rows"),qPrintable(status->text()));
        stored=storedOrders(client,workbook,&error);QVERIFY2(error.isEmpty(),qPrintable(error));QVERIFY2(stored==changed,qPrintable(describe(stored)));

        // One Undo through MainWindow reverses the change; Redo reapplies it.
        auto *undo=window.findChild<QAction *>("undoAction");auto *redo=window.findChild<QAction *>("redoAction");QVERIFY(undo && redo);
        QTRY_VERIFY2_WITH_TIMEOUT(undo->text().contains("SQL change"),qPrintable(undo->text()),10000);
        QVERIFY2(triggerAndWait(window,undo),qPrintable(problem()));
        stored=storedOrders(client,workbook,&error);QVERIFY2(error.isEmpty(),qPrintable(error));QVERIFY2(stored==original,qPrintable(describe(stored)));
        QTRY_VERIFY2_WITH_TIMEOUT(redo->text().contains("SQL change"),qPrintable(redo->text()),10000);
        QVERIFY2(!undo->text().contains("SQL change"),qPrintable(undo->text()));
        QTRY_COMPARE_WITH_TIMEOUT(grid->rowCount(),0,5000); // RETURNING rows belong to the superseded state
        QVERIFY2(triggerAndWait(window,redo),qPrintable(problem()));
        stored=storedOrders(client,workbook,&error);QVERIFY2(error.isEmpty(),qPrintable(error));QVERIFY2(stored==changed,qPrintable(describe(stored)));
        QTRY_VERIFY2_WITH_TIMEOUT(undo->text().contains("SQL change"),qPrintable(undo->text()),10000);
        QCOMPARE(issues.count(),0);
    }
};

QTEST_MAIN(ManagedSqlDesktopTests)
#include "test_managed_sql_desktop.moc"
