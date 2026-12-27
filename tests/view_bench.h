// SPDX-License-Identifier: GPL-3.0-only
// What the desktop suites for views share: a window with a real service, a workbook with sources and views, and helpers
// that click through dialogs, make edits as another client and hold answers of the service back.
#pragma once
#include "chartlayer.h"
#include "inlinebanner.h"
#include "mainwindow.h"
#include "queryworkbench.h"
#include "restclient.h"
#include "sheettables.h"
#include "viewdialogs.h"
#include "viewtab.h"
#include <QAccessible>
#include <QAction>
#include <QHeaderView>
#include <QShortcut>
#include <QStackedWidget>
#include <QToolBar>
#include <QToolButton>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QDir>
#include <QDockWidget>
#include <QElapsedTimer>
#include <QFile>
#include <QInputDialog>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QMessageBox>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QPlainTextEdit>
#include <QProcess>
#include <QPushButton>
#include <QScrollArea>
#include <QScrollBar>
#include <QSignalSpy>
#include <QTabBar>
#include <QListWidget>
#include <QTabWidget>
#include <QTableView>
#include <QTableWidget>
#include <QTemporaryDir>
#include <QTreeWidget>
#include <QUuid>
#include <QtTest>
#include <memory>

constexpr int Wait=30000;
inline const QString ByRegion="SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region -- by place";

using Rows=QList<QStringList>;
inline const Rows Sales{{"Code","Region","Qty","Total","Note"},{"c1","West","2","=C2*5","x"},{"c2","East","3","=C3*5","y"},{"c1","West","4","=C4*5",""}};
inline const Rows People{{"Code","Name"},{"c1","Ann"},{"c2","Bo"}};

inline QJsonObject cellsEdit(const Rows &rows,int row=1,int col=1) {
    QJsonArray cells;
    for(int r=0;r<rows.size();++r)for(int c=0;c<rows[r].size();++c)cells.append(QJsonObject{{"row",row+r},{"col",col+c},{"source",rows[r][c]},{"kind","auto"}});
    return {{"action","edit"},{"label","Edit cells"},{"cells",cells}};
}

/// Clicks through the modal dialogs that come before an edit, in order. Each step returns false until its dialog is there.
class Steps {
public:
    explicit Steps(QList<std::function<bool(QWidget *)>> steps):m_steps(std::move(steps)){m_since.start();tick();}
    bool finished() const{return m_done==m_steps.size();}
private:
    void tick() {
        // A step can open the next dialog, which runs its own event loop inside the step. So the next tick comes first.
        QTimer::singleShot(5,&m_context,[this]{tick();});
        auto *modal=QApplication::activePopupWidget();if(!modal)modal=QApplication::activeModalWidget();
        if(!modal){m_since.restart();return;}
        // A dialog that no step expects must not block the test for ever.
        if(m_since.elapsed()>Wait){qWarning("Closing the unexpected dialog %s",qPrintable(modal->objectName()+' '+modal->windowTitle()));m_since.restart();modal->close();return;}
        if(m_done>=m_steps.size())return;
        const int step=m_done++;const auto run=m_steps[step];if(run(modal))m_since.restart();else m_done=step;
    }
    QObject m_context;QElapsedTimer m_since;QList<std::function<bool(QWidget *)>> m_steps;int m_done=0;
};
inline std::function<bool(QWidget *)> yes() {
    return [](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box || !box->button(QMessageBox::Yes))return false;box->button(QMessageBox::Yes)->click();return true;};
}
inline std::function<bool(QWidget *)> input(const QString &text) {
    return [text](QWidget *modal){auto *box=qobject_cast<QInputDialog *>(modal);if(!box)return false;box->setTextValue(text);box->accept();return true;};
}
inline std::function<bool(QWidget *)> press(const QString &dialog,const QString &button) {
    return [=](QWidget *modal){
        if(modal->objectName()!=dialog)return false;
        auto *found=modal->findChild<QPushButton *>(button);if(!found || !found->isEnabled())return false;found->click();return true;};
}
/// Runs a command of an open menu.
inline std::function<bool(QWidget *)> choose(const QString &action) {
    return [action](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);auto *found=menu?menu->findChild<QAction *>(action):nullptr;
        if(!found)return false;menu->close();found->trigger();return true;};
}

struct Bench {
    QTemporaryDir temp;
    QProcess service;QString url,token;  ///< Only for a service with other limits.
    QString handler;                     ///< Python file with required handlers.
    std::unique_ptr<MainWindow> window;
    std::unique_ptr<QSignalSpy> ready,finished,receipts;
    QString failure;

    ~Bench(){window.reset();if(service.state()!=QProcess::NotRunning){service.kill();service.waitForFinished(Wait);}}
    /// Runs the service with room for very little in the Undo history. An ordinary edit cannot reach the real limit.
    bool smallHistory(){return changed("engine.MAX_HISTORY_BYTES=120\n");}
    /// Runs a service that keeps its answers about views back while hold() is on, and that cannot read the catalog as often as
    /// failReads() says. It makes no other difference.
    bool slow() {
        return changed(QString("import time\nimport datahorizon.service as service\nfrom datahorizon import relational\nHOLD, FAIL = r'%1', r'%2'\n"
            "def text(path):\n    try:\n        with open(path) as file: return file.read()\n    except OSError: return ''\n"
            "def holds(answer):\n    what = text(HOLD)\n    return bool(what) and (what == '*' or what in repr(answer))\n"
            "def held(handler):\n    respond = handler.respond\n    def late(self, status, result, *more, **options):\n"
            "        while ('/views/' in self.path or '/queries/' in self.path) and holds(result): time.sleep(.02)\n        return respond(self, status, result, *more, **options)\n"
            "    handler.respond = late\n"
            "for item in list(vars(service).values()):\n    if isinstance(item, type) and 'respond' in vars(item): held(item)\n"
            "catalog = relational.catalog\ndef failing(book, request):\n    left = int(text(FAIL) or 0)\n"
            "    if left:\n        with open(FAIL, 'w') as file: file.write(str(left - 1))\n        raise engine.EngineError('TIMEOUT', 'The catalog was busy')\n    return catalog(book, request)\n"
            "relational.catalog = failing\n").arg(temp.filePath("hold"),temp.filePath("fail")));
    }
    /// Keeps back the answers that contain @p text, or all.
    void hold(const QString &text="*") {
        QFile file(temp.filePath("hold"));if(!file.open(QIODevice::WriteOnly) || file.write(text.toUtf8())<0)failure="not held";
        answers=std::make_unique<QSignalSpy>(client()->findChild<QNetworkAccessManager *>(),&QNetworkAccessManager::finished);
    }
    /// Lets the answers go, and waits until the window has @p count more of them.
    bool release(int count=1){letGo();return QTest::qWaitFor([&]{return answers->count()>=count;},Wait);}
    void letGo(){QFile file(temp.filePath("hold"));if(!file.open(QIODevice::WriteOnly))failure="still held";}  // An empty file holds nothing.
    void failReads(int count){QFile file(temp.filePath("fail"));if(!file.open(QIODevice::WriteOnly) || file.write(QByteArray::number(count))<0)failure="reads do not fail";}
    int failuresLeft(){QFile file(temp.filePath("fail"));return file.open(QIODevice::ReadOnly)?file.readAll().toInt():-1;}
    std::unique_ptr<QSignalSpy> answers;
    /// Runs the service after some Python that changes the module `engine` or others.
    bool changed(const QString &code) {
        service.start(DATAHORIZON_PYTHON,{"-B","-X","utf8","-c",QString("import sys\nsys.path.insert(0,r'%1')\nimport datahorizon.engine as engine\n%2"
            "import datahorizon.service as service\nsys.argv=['service']\nservice.main()").arg(DATAHORIZON_SERVICE_DIR,code)});
        QByteArray line;if(!QTest::qWaitFor([&]{line+=service.readAllStandardOutput();return line.contains('\n') || service.state()==QProcess::NotRunning;},Wait) || !line.contains('\n')){failure="the service did not start: "+service.readAllStandardError();return false;}
        const auto ready=QJsonDocument::fromJson(line.left(line.indexOf('\n'))).object();url=ready["url"].toString();token=ready["token"].toString();return true;
    }
    /// A workbook with two sources on Sheet1, views on them, and a view that reads another view.
    bool start(bool views=true) {
        open("views.dhwb",true);if(!failure.isEmpty())return false;
        if(!views)return true;
        return prepare({cellsEdit(Sales),cellsEdit(People,1,8),{{"action","source_save"},{"name","Sales"},{"reference","Sheet1!A1:E4"}},{{"action","source_save"},{"name","People"},{"reference","Sheet1!H1:I3"}},
            saveView("ByRegion",ByRegion),saveView("Lines","SELECT Code, Region, Qty FROM Sales"),saveView("Best","SELECT Region FROM ByRegion ORDER BY Total DESC LIMIT 1"),
            saveView("Joined","SELECT Name, sum(Qty) AS Qty FROM Sales JOIN People USING (Code) GROUP BY Name")});
    }
    static QJsonObject saveView(const QString &name,const QString &text){return {{"action","view_save"},{"name",name},{"sql",text}};}
    /// Makes edits as another client of the same service, and then refreshes the window once.
    bool prepare(const QList<QJsonObject> &operations) {
        auto state=info().value("state");
        for(auto operation:operations) {
            operation["operation_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);operation["expected_state"]=state;
            if(!operation.contains("sheet"))operation["sheet"]=window->model()->sheet();
            const auto receipt=request("/operations",operation);state=receipt.value("state");
            if(receipt["outcome"]!="committed"){failure="not prepared: "+receipt["message"].toString();return false;}
        }
        const auto before=ready->count();trigger("refreshStoredDataAction");if(!failure.isEmpty() || !committed(before))return false;
        // The window noticed another client, which is not what these tests are about.
        window->findChild<QPlainTextEdit *>("operationIssues")->clear();window->findChild<QDockWidget *>("issuesDock")->hide();banner("externalRefreshBanner")->clearBanner();return true;
    }
    void open(const QString &name,bool create=false) {
        ready.reset();window.reset();
        StartupOptions options;options.automaticWorkbook=false;options.viewStatePath=temp.filePath("views.ini");options.recoveryDirectory=temp.filePath("recovery");options.url=url;options.token=token;options.handler=handler;
        window=std::make_unique<MainWindow>(options);window->resize(1280,860);window->show();
        QSignalSpy connected(window.get(),&MainWindow::serviceReady);
        if(!QTest::qWaitFor([&]{return connected.count()>0;},Wait)){failure="the service did not start";return;}
        ready=std::make_unique<QSignalSpy>(window.get(),&MainWindow::workbookReady);finished=std::make_unique<QSignalSpy>(window.get(),&MainWindow::operationFinished);
        receipts=std::make_unique<QSignalSpy>(window.get(),&MainWindow::operationReceipt);
        window->openBook(temp.filePath(name),create);
        if(!QTest::qWaitFor([&]{return ready->count()>0;},Wait))failure="the workbook did not open";
        settle();
    }
    /// Waits until the names and the SQL catalog of the present state have arrived.
    bool settle() {
        const auto listed=[&]{return window->sqlCatalog()["state"].toString()==window->model()->state();};
        // On a busy computer a read of the catalog can fail. The window repeats it, which takes longer than one read.
        if(QTest::qWaitFor([&]{return !busy() && listed();},2*Wait))return true;
        failure=busy()?"the window stayed busy: "+status():QString("the window never read the views of its present state %1. It has those of %2, and the service is at %3")
            .arg(window->model()->state(),window->sqlCatalog()["state"].toString(),info()["state"].toString());
        return false;
    }
    bool busy() const{return !window->findChild<QTabBar *>("sheets")->isEnabled();}
    QString status() const{return !window?QString():window->findChild<QLabel *>("storageStatus")->text();}
    QString issues() const{return !window?QString():window->findChild<QPlainTextEdit *>("operationIssues")->toPlainText().right(600);}
    RestClient *client() const{return window->findChild<RestClient *>();}
    QString base() const{return "/v1/workbooks/"+window->model()->workbook();}
    QJsonObject request(const QString &path,const QJsonObject &body={},bool post=true) {
        for(int attempt=0;;++attempt) {
            struct Reply{bool done=false;QJsonObject body;};auto reply=std::make_shared<Reply>();
            client()->request(base()+path,body,[reply](QJsonObject result,QString){reply->body=result;reply->done=true;},post,Wait);
            (void)QTest::qWaitFor([reply]{return reply->done;},Wait);
            // A read that took too long says nothing about views. An operation is never repeated.
            if(path=="/operations" || attempt==3 || reply->body["code"]!="TIMEOUT")return reply->body;
            qWarning("Reading %s again: %s",qPrintable(path),qPrintable(reply->body["message"].toString()));
        }
    }
    QJsonObject info(){return request({}, {},false);}
    QJsonObject catalog(){return request("/tables",{{"expected_state",info()["state"]}});}
    QJsonObject find(const char *list,const QString &name) {
        for(const auto &value:catalog()[QLatin1String(list)].toArray())if(value.toObject()["name"].toString()==name)return value.toObject();
        return {};
    }
    QString id(const char *list,const QString &name){return find(list,name)["id"].toString();}
    QString sql(const QString &name){return request("/views/read",{{"view",name},{"expected_state",info()["state"]}})["view"].toObject()["sql"].toString();}
    QString source(int row,int col){return request("/range",{{"sheet",window->model()->sheet()},{"r1",row},{"r2",row},{"c1",col},{"c2",col}})["cells"].toArray().first().toObject()["source"].toString();}

    /// Submits an edit that needs no answer, and waits for the refreshed workbook.
    bool edit(const QJsonObject &operation) {
        const auto before=ready->count();
        if(!QTest::qWaitFor([&]{return !window->submit(operation).isEmpty();},Wait)){failure="not submitted: "+QString::fromUtf8(QJsonDocument(operation).toJson(QJsonDocument::Compact));return false;}
        return committed(before);
    }
    bool committed(qsizetype before) {
        if(!QTest::qWaitFor([&]{return ready->count()>before;},Wait)){failure="not committed: "+status();return false;}
        return settle();
    }
    bool view(const QString &name,const QString &text){return edit({{"action","view_save"},{"name",name},{"sql",text}});}
    /// Back to the sheet, where creating a source leaves the SQL editor open.
    bool sheets(){if(window->findChild<QTabWidget *>("relationalPages")->isVisible())window->findChild<QPushButton *>("returnToSheets")->click();return settle();}
    QueryWorkbench *queries() const{return window->findChild<QueryWorkbench *>();}
    /// Opens the SQL page and waits for its list.
    bool sqlPage() {
        auto *pages=window->findChild<QTabWidget *>("relationalPages");
        if(!pages->isVisible())window->findChild<QAction *>("relationalWorkbenchAction")->trigger();
        pages->setCurrentIndex(1);return listed();
    }
    QTreeWidget *schema() const{return window->findChild<QTreeWidget *>("querySchema");}
    bool listed() {
        const auto expected=info();const auto count=expected["views"].toArray().size()+expected["sources"].toArray().size();
        const bool done=QTest::qWaitFor([&]{int found=0;for(int i=0;i<schema()->topLevelItemCount();++i)found+=schema()->topLevelItem(i)->text(0).contains(" (");return found==count;},Wait);
        if(!done)failure="the schema list has not all sources and views";
        return done;
    }
    QTreeWidgetItem *item(const QString &name) const {
        for(int i=0;i<schema()->topLevelItemCount();++i)if(schema()->topLevelItem(i)->text(0).startsWith(name+" ("))return schema()->topLevelItem(i);
        return nullptr;
    }
    /// Runs a command for a name in the list, through the button that the keyboard reaches.
    void command(const QString &name,const QString &action,QList<std::function<bool(QWidget *)>> then={}) {
        schema()->setCurrentItem(item(name));then.prepend(choose(action));Steps steps(then);
        window->findChild<QPushButton *>("schemaActions")->click();
        if(!QTest::qWaitFor([&]{return steps.finished();},Wait))failure="a dialog after "+action+" did not appear";
    }
    void select(int r1,int c1,int r2,int c2) {
        auto *grid=window->findChild<QTableView *>("grid");auto *model=window->model();
        grid->selectionModel()->setCurrentIndex(model->index(r1-1,c1-1),QItemSelectionModel::NoUpdate);
        grid->selectionModel()->select(QItemSelection(model->index(r1-1,c1-1),model->index(r2-1,c2-1)),QItemSelectionModel::ClearAndSelect);
        if(!QTest::qWaitFor([&]{return model->sourceReady(model->index(r1-1,c1-1));},Wait))failure="the cell was not read";
    }
    void columns(int first,int count) {
        auto *grid=window->findChild<QTableView *>("grid");auto *model=window->model();
        grid->selectionModel()->select(QItemSelection(model->index(0,first-1),model->index(model->rowCount()-1,first+count-2)),QItemSelectionModel::ClearAndSelect);
        grid->selectionModel()->setCurrentIndex(model->index(0,first-1),QItemSelectionModel::NoUpdate);
    }
    void rows(int first,int count) {
        auto *grid=window->findChild<QTableView *>("grid");auto *model=window->model();
        grid->selectionModel()->select(QItemSelection(model->index(first-1,0),model->index(first+count-2,model->columnCount()-1)),QItemSelectionModel::ClearAndSelect);
        grid->selectionModel()->setCurrentIndex(model->index(first-1,0),QItemSelectionModel::NoUpdate);
    }
    void trigger(const char *action,QList<std::function<bool(QWidget *)>> dialogs={}) {
        Steps steps(dialogs);auto *found=window->findChild<QAction *>(action);
        if(!found || !found->isEnabled()){failure=QString("%1 is not available").arg(action);return;}
        found->trigger();if(!QTest::qWaitFor([&]{return steps.finished();},Wait))failure=QString("a dialog of %1 did not appear").arg(action);
    }
    void type(int row,int col,const QString &text) {
        select(row,col,row,col);auto *line=window->findChild<QLineEdit *>("source");
        line->setFocus();line->selectAll();QTest::keyClicks(line,text);QTest::keyClick(line,Qt::Key_Return);
    }

    /// Waits for the prompt, checked and ready for an answer.
    ViewReviewDialog *prompt() {
        ViewReviewDialog *found=nullptr;
        if(!QTest::qWaitFor([&]{found=nullptr;for(auto *dialog:window->findChildren<ViewReviewDialog *>())if(dialog->isVisible())found=dialog;return found && !checking(found);},Wait))
            failure="the prompt did not appear. "+status();
        return found;
    }
    static bool checking(ViewReviewDialog *dialog){return dialog->findChild<QLabel *>("viewReviewStatus")->text().startsWith("Checking");}
    static QPushButton *button(ViewReviewDialog *dialog,const QString &view,const char *kind) {
        for(auto *found:dialog->findChildren<QPushButton *>(kind))
            if(found->isVisibleTo(dialog) && (found->accessibleName().endsWith(' '+view)))return found;
        return nullptr;
    }
    /// What the prompt says about each view: "status | problem".
    static QMap<QString,QString> listed(ViewReviewDialog *dialog) {
        QMap<QString,QString> result;const auto names=dialog->findChildren<QLabel *>("viewReviewName"),states=dialog->findChildren<QLabel *>("viewReviewState"),problems=dialog->findChildren<QLabel *>("viewReviewProblem");
        for(int i=0;i<names.size();++i)if(!names[i]->isHidden())result[names[i]->accessibleName()]=states[i]->text()+" | "+problems[i]->accessibleName();
        return result;
    }
    bool fix(ViewReviewDialog *dialog,const QString &view,const char *kind="quickFixView") {
        auto *found=button(dialog,view,kind);if(!found){failure=QString("no %1 for %2").arg(kind,view);return false;}
        found->click();return QTest::qWaitFor([=]{return !checking(dialog);},Wait);
    }
    bool rewrite(ViewReviewDialog *dialog,const QString &view,const QString &text) {
        auto *edit=button(dialog,view,"editAffectedView");if(!edit){failure="no Edit view for "+view;return false;}
        edit->click();auto *editor=dialog->findChild<ViewSqlDialog *>();if(!editor){failure="the SQL editor did not open";return false;}
        editor->findChild<QPlainTextEdit *>("viewSqlText")->setPlainText(text);editor->findChild<QPushButton *>("useViewSql")->click();
        QPointer<ViewSqlDialog> open(editor);
        if(QTest::qWaitFor([&]{return !open || !open->isVisible() || open->findChild<QLabel *>("viewSqlStatus")->accessibleName().startsWith("This SQL does not");},Wait)
            && (!open || !open->isVisible()))return QTest::qWaitFor([=]{return !checking(dialog);},Wait);
        failure="the SQL was refused: "+(open?open->findChild<QLabel *>("viewSqlStatus")->accessibleName():QString());return false;
    }
    static QPushButton *save(ViewReviewDialog *dialog){return dialog->findChild<QPushButton *>("saveViewReview");}
    bool saved(ViewReviewDialog *dialog) {
        if(!save(dialog)->isEnabled()){failure="Save changes is not enabled: "+dialog->findChild<QLabel *>("viewReviewStatus")->accessibleName();return false;}
        const auto before=ready->count();save(dialog)->click();return committed(before);
    }
    bool cancelled(ViewReviewDialog *dialog) {
        const auto before=finished->count();dialog->findChild<QPushButton *>("cancelViewReview")->click();
        return QTest::qWaitFor([&]{return finished->count()>before;},Wait) && !finished->last().at(0).toBool() && settle();
    }
    // ---- The tabs of open views ----
    /// Opens a view with a double-click or Enter in the workbook dock, and waits for its rows.
    ViewTab *openTab(const QString &name) {
        auto *tree=window->findChild<QTreeWidget *>("workbookNavigatorTree");QTreeWidgetItem *found=nullptr;
        (void)QTest::qWaitFor([&]{for(auto *item:tree->findItems(name,Qt::MatchStartsWith|Qt::MatchRecursive))if(item->parent() && item->parent()->text(0).startsWith("Views"))found=item;return found!=nullptr;},Wait);
        if(!found){failure="the dock has no view "+name;return nullptr;}
        tree->setCurrentItem(found);QTest::keyClick(tree,Qt::Key_Return);
        auto *tab=shown();if(!tab || tab->name()!=name){failure="the tab did not open";return nullptr;}
        return rows(tab)?tab:nullptr;
    }
    ViewTab *shown() const {
        for(auto *tab:window->findChildren<ViewTab *>())if(tab->isVisible())return tab;
        return nullptr;
    }
    void toSheet(){auto *tabs=window->findChild<QTabBar *>("sheets");QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());}
    static QTableView *grid(ViewTab *tab){return tab->findChild<QTableView *>("viewGrid");}
    static InlineBanner *old(ViewTab *tab){return tab->findChild<InlineBanner *>("viewOutOfDateBanner");}
    static QString says(ViewTab *tab){return tab->findChild<QLabel *>("viewStatus")->text();}
    /// Waits until the present rows are there. Nothing is being read then.
    bool rows(ViewTab *tab) {
        const auto ready=[&]{auto *model=static_cast<ViewRows *>(grid(tab)->model());return grid(tab)->isVisible() && !tab->job().isEmpty() && !says(tab).startsWith("Reading") && !says(tab).contains("Checking")
            && (!model->rowCount() || model->loaded(qMax(0,grid(tab)->rowAt(0))));};
        if(QTest::qWaitFor(ready,Wait))return true;
        failure="the rows did not come: "+says(tab)+tab->findChild<QLabel *>("viewMessageHeading")->text()+tab->findChild<QLabel *>("viewMessageReason")->text();return false;
    }
    static Rows cells(ViewTab *tab) {
        Rows result;const auto *model=grid(tab)->model();
        for(int r=0;r<qMin(model->rowCount(),40);++r){QStringList line;for(int c=0;c<model->columnCount();++c)line.append(model->index(r,c).data().toString());result.append(line);}
        return result;
    }
    /// Makes an edit as another client. The window does not hear of it.
    bool elsewhere(QJsonObject operation) {
        operation["operation_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);operation["expected_state"]=info()["state"];if(!operation.contains("sheet"))operation["sheet"]=window->model()->sheet();
        const auto receipt=request("/operations",operation);if(receipt["outcome"]=="committed")return true;
        failure="not committed elsewhere: "+receipt["message"].toString();return false;
    }

    InlineBanner *banner(const char *name="viewNoticeBanner") const{return window->findChild<InlineBanner *>(name);}
    QString notice() const{return banner()->isHidden()?QString():banner()->message();}

    /// Everything an edit of data and views can change, as the service has it.
    QJsonObject everything() {
        const auto state=info(),lists=catalog();QJsonObject result{{"names",request("/names",{{"expected_state",state["state"]}})["names"]}};
        QJsonArray sheets,views,sources;
        for(const auto &value:state["sheets"].toArray()) {
            const auto sheet=value.toObject();QJsonArray cells;
            for(const auto &cell:request("/range",{{"sheet",sheet["id"]},{"r1",1},{"r2",12},{"c1",1},{"c2",12}})["cells"].toArray())
                if(const auto entry=cell.toObject();!entry["source"].toString().isEmpty())cells.append(QJsonArray{entry["row"],entry["col"],entry["source"]});
            sheets.append(QJsonArray{sheet["id"],sheet["name"],cells});
        }
        for(const auto &value:lists["views"].toArray()){const auto entry=value.toObject();views.append(QJsonArray{entry["id"],entry["name"],entry["columns"],sql(entry["name"].toString())});}
        for(const auto &value:lists["sources"].toArray()){const auto entry=value.toObject();sources.append(QJsonArray{entry["id"],entry["name"],entry["columns"],entry["excluded"],entry["target"]});}
        result["sheets"]=sheets;result["views"]=views;result["sources"]=sources;return result;
    }
    /// Pastes text as it comes from another program.
    void paste(const Rows &rows,int row=1,int col=1) {
        QStringList lines;for(const auto &line:rows)lines.append(line.join('\t'));
        QApplication::clipboard()->setText(lines.join('\n'));select(row,col,row,col);trigger("pasteAction");
    }
    bool matchAll(ViewReviewDialog *dialog) {
        auto *all=dialog->findChild<QPushButton *>("matchAllByName");if(!all->isVisible() || !all->isEnabled()){failure="Match all is not offered";return false;}
        all->click();return QTest::qWaitFor([=]{return !checking(dialog);},Wait);
    }
    bool undo(){const auto before=ready->count();trigger("undoAction");return failure.isEmpty() && committed(before);}
    bool redo(){const auto before=ready->count();trigger("redoAction");return failure.isEmpty() && committed(before);}
};

// Runs a statement in the file as another program does.
inline QString outside(const QString &path,const QString &statement) {
    QProcess python;python.start(DATAHORIZON_PYTHON,{"-c","import sqlite3,sys\nd=sqlite3.connect(sys.argv[1],timeout=20,isolation_level=None)\nd.execute(sys.argv[2])\nd.close()",path,statement});
    if(!python.waitForFinished(Wait))return "timed out";
    return python.exitCode()?QString::fromUtf8(python.readAllStandardError()):QString();
}
// The sorted rows of a view as another program reads them, once every result is stored.
inline QString readBy(const QString &path,const QString &view) {
    QProcess python;python.start(DATAHORIZON_PYTHON,{"-c","import sqlite3,sys,time\nfor i in range(300):\n    try:\n        d=sqlite3.connect(sys.argv[1],timeout=20)\n"
        "        print(sorted(d.execute('SELECT * FROM '+sys.argv[2]).fetchall()),end='')\n        break\n    except sqlite3.Error as e:\n        if i==299 or 'attention' in str(e): raise\n        time.sleep(.1)",path,view});
    if(!python.waitForFinished(2*Wait))return "timed out";
    return QString::fromUtf8(python.exitCode()?python.readAllStandardError():python.readAllStandardOutput());
}
/// The same data in a new export: Qty stands before Region.
inline const Rows Reordered{{"Code","Qty","Region","Total","Note"},{"c1","2","West","10","x"},{"c2","3","East","15","y"},{"c1","4","West","20",""}};
/// A dark theme, for pictures.
inline QPalette darkColors() {
    QPalette colors(QColor("#2b2b2b"));for(auto role:{QPalette::Window,QPalette::Button})colors.setColor(role,QColor("#2b2b2b"));
    colors.setColor(QPalette::Base,QColor("#1e1e1e"));colors.setColor(QPalette::AlternateBase,QColor("#252525"));
    for(auto role:{QPalette::WindowText,QPalette::Text,QPalette::ButtonText})colors.setColor(role,QColor("#f0f0f0"));
    for(auto role:{QPalette::WindowText,QPalette::Text,QPalette::ButtonText})colors.setColor(QPalette::Disabled,role,QColor("#8a8a8a"));
    colors.setColor(QPalette::Mid,QColor("#555555"));return colors;
}

#define OK(condition) QVERIFY2((condition),qPrintable((bench.failure.isEmpty()?bench.status():bench.failure)+"\nIssues: "+bench.issues()))
