// SPDX-License-Identifier: GPL-3.0-only
// The view wizard: the query, what the service says about it, its first rows, and saving. The steps are in wizardsteps.cpp.
#include "viewwizard.h"
#include "sqlhighlighter.h"
#include "viewtab.h"
#include <QApplication>
#include <QButtonGroup>
#include <QFontDatabase>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonDocument>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QScrollBar>
#include <QShortcut>
#include <QSplitter>
#include <QTableView>
#include <QTimer>
#include <QTreeWidget>
#include <QUuid>
#include <QVBoxLayout>
#include <utility>

using ViewText::plainLabel;
using ViewText::setText;

namespace {
enum Step {DataStep,JoinStep,ColumnsStep,FilterStep,SummarizeStep,SortStep};
QStringList stepNames(){return {QObject::tr("Data"),QObject::tr("Join"),QObject::tr("Columns"),QObject::tr("Filter"),QObject::tr("Summarize"),QObject::tr("Sort")};}
QStringList texts(const QJsonArray &values){QStringList found;for(const auto &value:values)found.append(value.isObject()?value.toObject().value("message").toString():value.toString());return found;}
QString sentence(QString text){return text.isEmpty() || QStringLiteral(".?!…").contains(text.back())?text:text+'.';}
QString key(const QJsonArray &parts){return QString::fromUtf8(QJsonDocument(parts).toJson(QJsonDocument::Compact));}
/// The text as it is in the editor. toPlainText() would turn a no-break space into a space.
QString editorText(const QPlainTextEdit *editor) {
    auto text=editor->document()->toRawText();for(auto &c:text)if(c==QChar::ParagraphSeparator || c==QChar::LineSeparator || c==QChar(0xfdd0) || c==QChar(0xfdd1))c='\n';
    return text;
}
int conditions(const QJsonObject &condition) {
    for(const char *kind:{"all","any"})if(condition.contains(QLatin1String(kind))){int count=0;for(const auto &entry:condition.value(QLatin1String(kind)).toArray())count+=conditions(entry.toObject());return count;}
    return condition.contains("not")?conditions(condition.value("not").toObject()):condition.isEmpty()?0:1;
}
bool hasTotal(const QJsonObject &draft){const auto columns=draft.value("columns").toArray();return std::any_of(columns.begin(),columns.end(),WizardSteps::isTotal);}
/// What the columns show. Their names say nothing about a join.
QJsonArray values(const QJsonValue &columns){QJsonArray found;for(const auto &column:columns.toArray())found.append(column.toObject().value("value"));return found;}
constexpr int Pause=250;        ///< After the last change of the user, before the wizard reads rows.
constexpr int Watch=2000;       ///< How often the wizard asks whether someone else changed the workbook, and how often it reads it again.
}

// ---- Background queries -------------------------------------------------------------------------

WizardJob::WizardJob(RestClient *client,QObject *parent):QObject(parent),m_client(client) {
    // After a restart no answer comes any more.
    connect(client,&RestClient::configured,this,[this]{if(m_running)finish({{"status","failed"},{"error",QJsonObject{{"code","SERVICE_CHANGED"}}}});});
}
void WizardJob::start(const QString &jobs,QJsonObject request,std::function<void(const QJsonObject &)> done) {
    // The service ends the earlier query of this kind by itself.
    ++m_serial;m_jobs=jobs;m_request=std::move(request);m_done=std::move(done);m_running=true;m_since.start();begin(0);
}
void WizardJob::begin(int attempt) {
    const auto serial=m_serial;const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);m_path=m_jobs+'/'+id;m_request["job_id"]=id;
    m_client->requestFor(this,m_jobs,m_request,[this,serial,attempt](QJsonObject result,QString error){
        if(serial!=m_serial)return;
        if(error.isEmpty()){poll();return;}
        if(result.value("code")=="JOB_BUSY" && attempt<40){QTimer::singleShot(250,this,[this,serial,attempt]{if(serial==m_serial)begin(attempt+1);});return;}
        result["message"]=error;finish({{"status","failed"},{"error",result}});
    });
}
void WizardJob::poll() {
    const auto serial=m_serial;
    m_client->requestFor(this,m_path,{},[this,serial](QJsonObject status,QString error){
        if(serial!=m_serial)return;
        if(!error.isEmpty()){status["message"]=error;finish({{"status","failed"},{"error",status}});return;}
        if(status.value("status")=="running"){QTimer::singleShot(80,this,[this,serial]{if(serial==m_serial)poll();});return;}
        finish(status);
    },false);
}
void WizardJob::finish(const QJsonObject &status){++m_serial;m_running=false;m_took=m_since.restart();if(auto done=std::exchange(m_done,{}))done(status);}
void WizardJob::stop() {
    if(!m_running)return;
    ++m_serial;m_running=false;m_done={};if(m_client && !m_client->url().isEmpty())m_client->request(m_path+"/cancel",{},[](QJsonObject,QString){});
}

// ---- The window ---------------------------------------------------------------------------------

ViewWizard::ViewWizard(RestClient *client,const ViewDraft &draft,QWidget *parent):QDialog(parent),m_client(client),m_view(draft) {
    setObjectName("viewWizard");resize(940,720);setMinimumSize(520,440);
    m_preview=new WizardJob(client,this);m_check=new WizardJob(client,this);m_suggest=new WizardJob(client,this);
    build();
    m_ask=new QTimer(this);m_ask->setSingleShot(true);connect(m_ask,&QTimer::timeout,this,&ViewWizard::send);
    // The first look at the rows copies the workbook, and a newer one stops that. So it waits for a short pause.
    m_look=new QTimer(this);m_look->setSingleShot(true);connect(m_look,&QTimer::timeout,this,&ViewWizard::look);
    m_slow=new QTimer(this);m_slow->setSingleShot(true);m_slow->setInterval(1500);connect(m_slow,&QTimer::timeout,this,&ViewWizard::updatePreview);
    m_idea=new QTimer(this);m_idea->setSingleShot(true);connect(m_idea,&QTimer::timeout,this,&ViewWizard::suggest);
    m_watch=new QTimer(this);m_watch->start(Watch);connect(m_watch,&QTimer::timeout,this,&ViewWizard::watch);
    connect(client,&RestClient::configured,this,[this]{
        // bind() goes on when the workbook is open again. Until then everything stays as it is.
        m_lost=true;m_stale=m_reading=m_watching=false;m_checked.clear();m_ideas.clear();m_shownState.clear();updateState();});
    updateState();
}

void ViewWizard::build() {
    auto *layout=new QVBoxLayout(this);layout->setSpacing(8);
    auto *top=new QHBoxLayout;layout->addLayout(top);m_title=plainLabel("wizardTitle");auto strong=m_title->font();strong.setBold(true);if(strong.pointSizeF()>0)strong.setPointSizeF(strong.pointSizeF()*1.15);m_title->setFont(strong);top->addWidget(m_title,1);
    m_modes=new QButtonGroup(this);
    for(const auto &[id,text,name,tip]:{std::tuple{0,tr("&Wizard"),"wizardMode",tr("Make the view in steps")},std::tuple{1,tr("S&QL"),"sqlMode",tr("Write the SQL of the view")}}) {
        auto *mode=new QPushButton(text);mode->setObjectName(name);mode->setCheckable(true);mode->setAutoDefault(false);mode->setToolTip(tip);mode->setChecked(!id);mode->setStyleSheet("QPushButton{padding:4px 14px;}QPushButton:checked{background-color:#2563EB;color:#FFFFFF;border:1px solid #1D4ED8;border-radius:4px;}QPushButton:checked:focus{border-color:#93C5FD;}");m_modes->addButton(mode,id);top->addWidget(mode,0,Qt::AlignTop);
    }
    connect(m_modes,&QButtonGroup::idClicked,this,[this](int id){setMode(id==1);if(id)m_text->setFocus(Qt::OtherFocusReason);else if(m_stepsPane->isVisibleTo(this))m_rail->setFocus(Qt::OtherFocusReason);});

    m_noticePane=new QWidget;auto *notice=new QVBoxLayout(m_noticePane);notice->setContentsMargins(0,0,0,0);notice->setSpacing(6);m_notice=plainLabel("wizardNotice");notice->addWidget(m_notice);
    auto *ways=new WizardRow;notice->addWidget(ways);
    const auto button=[](const char *name,const QString &text){auto *found=new QPushButton(text);found->setObjectName(name);found->setAutoDefault(false);return found;};
    m_edit=button("wizardEditSql",tr("Edit the SQL"));m_build=button("wizardBuild",tr("Build on this result…"));m_build->setToolTip(tr("Save this SQL as a view, and start a new view in the wizard that reads it"));ways->add(m_edit);ways->add(m_build);ways->add(new QWidget,1);
    connect(m_edit,&QPushButton::clicked,this,[this]{setMode(true);m_text->setFocus(Qt::OtherFocusReason);});
    connect(m_build,&QPushButton::clicked,this,[this]{
        // A view that was not changed is already saved with this SQL.
        if(!m_view.view.isEmpty() && m_sql==m_stored){const auto name=m_view.name;m_view={};startWith({{"data",QJsonArray{QJsonObject{{"relation",name},{"alias",name}}}}});m_message=tr("This is a new view that reads %1.").arg(name);updateState();}
        else save(true);});
    layout->addWidget(m_noticePane);

    m_split=new QSplitter(Qt::Vertical);m_split->setObjectName("wizardSplit");m_split->setChildrenCollapsible(false);layout->addWidget(m_split,1);
    m_stepsPane=new QWidget;auto *both=new QHBoxLayout(m_stepsPane);both->setContentsMargins(0,0,0,0);both->setSpacing(8);
    m_rail=new QListWidget;m_rail->setObjectName("wizardSteps");m_rail->setAccessibleName(tr("Steps"));m_rail->setTextElideMode(Qt::ElideRight);m_rail->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);both->addWidget(m_rail);
    m_rail->setFixedWidth(m_rail->fontMetrics().horizontalAdvance("5  Summarize  !")+56);for(const auto &name:stepNames())m_rail->addItem(name);
    auto *scroll=new QScrollArea;scroll->setObjectName("wizardPage");scroll->setWidgetResizable(true);scroll->setFocusPolicy(Qt::NoFocus);both->addWidget(scroll,1);
    m_pages={m_dataPage=new WizardDataPage(&m_data),m_joinPage=new WizardJoinPage(&m_data),m_columnsPage=new WizardColumnsPage(&m_data),new WizardFilterPage(&m_data),m_summarizePage=new WizardSummarizePage(&m_data),new WizardSortPage(&m_data)};
    // Only the present step decides how high the area is. A stack of pages would be as high as the highest one.
    auto *holder=new QWidget;auto *pages=new QVBoxLayout(holder);pages->setContentsMargins(0,0,0,0);scroll->setWidget(holder);
    for(auto *page:std::as_const(m_pages)){pages->addWidget(page);page->setVisible(page==m_dataPage);connect(page,&WizardPage::edited,this,&ViewWizard::change);}
    connect(qApp,&QApplication::focusChanged,this,[this,scroll](QWidget *,QWidget *now){if(now && page()->isAncestorOf(now))QTimer::singleShot(0,now,[scroll,now]{scroll->ensureWidgetVisible(now,0,12);});});
    connect(m_rail,&QListWidget::currentRowChanged,this,[this](int step){if(step>=0)goTo(step,false);});
    activateOnReturn(m_rail);connect(m_rail,&QListWidget::itemActivated,this,[this]{page()->start();});
    connect(m_dataPage,&WizardDataPage::added,this,[this](int count){if(count>1)goTo(JoinStep);});
    connect(m_dataPage,&WizardDataPage::rangeRequested,this,&ViewWizard::rangeRequested);

    m_previewPane=new QWidget;auto *preview=new QVBoxLayout(m_previewPane);preview->setContentsMargins(0,0,0,0);preview->setSpacing(4);
    m_warning=plainLabel("wizardWarning");m_warning->hide();preview->addWidget(m_warning);
    auto *line=new QHBoxLayout;preview->addLayout(line);m_previewStatus=plainLabel("wizardPreviewStatus");line->addWidget(m_previewStatus,1);m_again=button("wizardAgain",tr("Try again"));line->addWidget(m_again,0,Qt::AlignTop);
    m_rows=new ViewRows(m_client,this);m_grid=new QTableView;m_grid->setObjectName("wizardPreview");m_grid->setAccessibleName(tr("First rows of the view"));m_grid->setModel(m_rows);m_grid->setEditTriggers(QAbstractItemView::NoEditTriggers);m_grid->setTabKeyNavigation(false);m_grid->setWordWrap(false);
    m_grid->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft|Qt::AlignVCenter);m_grid->horizontalHeader()->setHighlightSections(false);m_grid->verticalHeader()->setDefaultSectionSize(m_grid->fontMetrics().height()+8);m_grid->setMinimumHeight(3*m_grid->fontMetrics().height());preview->addWidget(m_grid,1);
    const auto again=[this]{m_shownState.clear();m_previewError.clear();m_checked.clear();m_ideas.clear();m_message.clear();if(!m_error.isEmpty())ask();else{suggest();m_look->start(0);}updateState();};
    connect(m_again,&QPushButton::clicked,this,again);
    connect(m_rows,&ViewRows::failed,this,[this](const QString &code,const QString &message){
        if(!current())return;  // The service has dropped the rows of an earlier query.
        m_shownState.clear();if(code=="STALE_STATE" || code=="STALE_RESULT")stale();else if(code=="JOB_NOT_FOUND" || code=="QUERY_NOT_READY")m_look->start(Pause);else m_previewError=message;
        updateState();});

    m_sqlPane=new QWidget;auto *sql=new QVBoxLayout(m_sqlPane);sql->setContentsMargins(0,0,0,0);sql->setSpacing(4);m_sqlHint=plainLabel("wizardSqlHint");sql->addWidget(m_sqlHint);
    auto *editor=new QSplitter;editor->setChildrenCollapsible(false);sql->addWidget(editor,1);
    m_names=new QTreeWidget;m_names->setObjectName("wizardNames");m_names->setHeaderHidden(true);m_names->setAccessibleName(tr("Tables, sheets and views with their columns"));m_names->setToolTip(tr("Double-click a name, or press Enter on it, to insert it."));m_names->hide();editor->addWidget(m_names);
    activateOnReturn(m_names);connect(m_names,&QTreeWidget::itemActivated,this,[this](QTreeWidgetItem *item){if(!m_text->isReadOnly()){m_text->insertPlainText(item->data(0,Qt::UserRole).toString());}});
    m_text=new QPlainTextEdit;m_text->setObjectName("wizardSql");m_text->setAccessibleName(tr("SQL of the view"));m_text->setTabChangesFocus(true);m_text->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));m_text->setStyleSheet(sqlEditorStyle("QPlainTextEdit"));
    m_text->setMinimumHeight(3*m_text->fontMetrics().height());new SqlSyntaxHighlighter(m_text->document());editor->addWidget(m_text);editor->setStretchFactor(1,1);editor->setSizes({220,600});connect(m_text,&QPlainTextEdit::textChanged,this,&ViewWizard::typed);
    m_split->addWidget(m_stepsPane);m_split->addWidget(m_previewPane);m_split->addWidget(m_sqlPane);m_split->setStretchFactor(0,3);m_split->setStretchFactor(1,2);m_split->setStretchFactor(2,1);m_split->setSizes({300,190,100});

    m_status=plainLabel("wizardStatus");layout->addWidget(m_status);
    auto *buttons=new QHBoxLayout;layout->addLayout(buttons);m_restart=button("wizardRestart",tr("Restart service"));m_undo=button("wizardUndo",tr("Undo"));m_cancel=button("wizardCancel",tr("Cancel"));m_save=button("wizardSave",tr("Save view…"));
    m_undo->setToolTip(tr("Take back the last change of this view (%1)").arg(QKeySequence(QKeySequence::Undo).toString(QKeySequence::NativeText)));m_save->setToolTip(QKeySequence(Qt::CTRL|Qt::Key_Return).toString(QKeySequence::NativeText));
    buttons->addWidget(m_undo);buttons->addWidget(m_restart);buttons->addStretch(1);buttons->addWidget(m_cancel);buttons->addWidget(m_save);
    connect(m_undo,&QPushButton::clicked,this,&ViewWizard::undo);connect(m_restart,&QPushButton::clicked,this,&ViewWizard::restartRequested);connect(m_cancel,&QPushButton::clicked,this,&ViewWizard::reject);connect(m_save,&QPushButton::clicked,this,[this]{save();});
    const auto shortcut=[this](const QKeySequence &keys,auto run){connect(new QShortcut(keys,this),&QShortcut::activated,this,run);};
    shortcut(Qt::CTRL|Qt::Key_Return,[this]{if(m_save->isEnabled())save();});shortcut(QKeySequence::Undo,[this]{if(m_undo->isEnabled())undo();});shortcut(Qt::Key_F5,again);
    shortcut(Qt::CTRL|Qt::Key_PageDown,[this]{if(!m_stepsPane->isHidden())goTo(qMin(m_rail->currentRow()+1,int(SortStep)));});shortcut(Qt::CTRL|Qt::Key_PageUp,[this]{if(!m_stepsPane->isHidden())goTo(qMax(m_rail->currentRow()-1,0));});
    {const QSignalBlocker block(m_rail);m_rail->setCurrentRow(0);}
}

void ViewWizard::keyPressEvent(QKeyEvent *event) {
    // Return finishes what is typed. Only on a button it presses that button, never Save by surprise.
    if(event->key()==Qt::Key_Return || event->key()==Qt::Key_Enter){if(auto *button=qobject_cast<QPushButton *>(focusWidget()))button->click();return;}
    QDialog::keyPressEvent(event);
}

bool ViewWizard::focusNextPrevChild(bool next) {
    // The pages make lines as they are needed. Qt would put them behind the last button.
    QWidget *before=m_rail;for(auto *stop:WizardRow::stops(page())){setTabOrder(before,stop);before=stop;}
    for(QWidget *stop:std::initializer_list<QWidget *>{m_again,m_grid,m_names,m_text,m_undo,m_restart,m_cancel,m_save,m_modes->button(0),m_modes->button(1),m_edit,m_build}){setTabOrder(before,stop);before=stop;}
    return QDialog::focusNextPrevChild(next);
}

WizardPage *ViewWizard::page() const{return m_pages[m_step];}
bool ViewWizard::typing() const{auto *focus=QApplication::focusWidget();return qobject_cast<QLineEdit *>(focus) && page()->isAncestorOf(focus);}
QString ViewWizard::joinKey() const{return key({m_draft.value("data"),m_draft.value("joins"),values(m_draft.value("columns")),m_draft.value("summarize")});}
bool ViewWizard::writable() const{return !m_info.value("readonly").toBool() && !m_info.value("repair").toBool();}
QString ViewWizard::title() const {
    return m_view.view.isEmpty()?tr("New view"):writable()?tr("Edit view %1").arg(m_view.name):tr("View %1").arg(m_view.name);
}

// ---- The workbook -------------------------------------------------------------------------------

void ViewWizard::bind(const QJsonObject &info) {
    const bool first=m_info.isEmpty();
    // The window can only show another workbook if a program opens it. What the user made belongs to the first one.
    if(!first && info.value("workbook_id")!=m_info.value("workbook_id")){m_foreign=true;updateState();return;}
    const bool changed=first || m_foreign || m_lost || m_stale || info.value("id")!=m_info.value("id") || info.value("state")!=m_info.value("state");
    m_foreign=m_lost=m_stale=m_unread=false;m_info=info;
    const bool reads=!m_view.view.isEmpty() || !m_view.query.isEmpty();
    // What the dialog replaces can have changed too. The user has to see that before saving.
    if(changed && m_saveDialog){if(reads)m_saveDialog->wait();else m_saveDialog->rebind(base(),m_info.value("state").toString(),draft(m_saveBuild));}
    if(first && m_view.view.isEmpty() && !m_view.sql.isEmpty()){setSql(m_view.sql);m_hand=true;ask();}
    else if(first && !reads)startWith(m_view.source.isEmpty()?QJsonObject():QJsonObject{{"data",QJsonArray{QJsonObject{{"relation",m_view.source},{"alias",m_view.source}}}}});
    if(changed && reads)load();
    else if(changed && !first)ask(0,true);
    updateState();
}

void ViewWizard::setCatalog(const QJsonObject &catalog) {
    if(m_foreign)return;
    // Most edits change nothing here. Then every list, and whoever chooses from it, stays as it is.
    const auto before=m_data.entries();const bool first=m_catalog.isEmpty();m_catalog=catalog;m_data.setCatalog(catalog,m_view.view);if(!first && m_data.entries()==before)return;
    m_data.setData(data());
    m_names->clear();const auto quoted=[](QString name){return '"'+name.replace('"',"\"\"")+'"';};
    for(const auto &entry:m_data.entries()) {
        auto *item=new QTreeWidgetItem(m_names,{entry.name});item->setData(0,Qt::UserRole,quoted(entry.name));
        for(const auto &column:entry.columns){auto *child=new QTreeWidgetItem(item,{column});child->setData(0,Qt::UserRole,quoted(column));}
    }
    page()->present(m_draft,first);
    updateRail();
}

// The view or saved query as the workbook has it: at first, and again after every change of the workbook.
void ViewWizard::load() {
    const bool first=m_stored.isNull(),query=m_view.view.isEmpty();m_loading=first && !query;m_reading=!first;
    const auto go=[this](bool again){ask(0,again);if(m_saveDialog)m_saveDialog->rebind(base(),m_info.value("state").toString(),draft(m_saveBuild));};
    m_client->requestFor(this,base()+(query?"/queries/read":"/views/read"),{{query?"query":"view",query?m_view.query:m_view.view},{"expected_state",m_info.value("state")}},[this,first,query,go,state=m_info.value("state")](QJsonObject result,QString error){
        if(state!=m_info.value("state"))return;
        m_reading=false;if(result.value("code")=="STALE_STATE"){stale();return;}
        const auto code=result.value("code").toString();const bool gone=code=="VIEW_NOT_FOUND" || code=="QUERY_NOT_FOUND";m_loading=false;
        if(!error.isEmpty() && !gone){m_message=(query?tr("The saved query could not be read: %1"):tr("The view could not be read: %1")).arg(sentence(error));if(!first)go(true);updateState();return;}
        if(gone) {
            m_message=(query?tr("The saved query %1 was deleted. What you made is still here. Saving it makes a view.").arg(m_view.queryName):tr("The view %1 was deleted. Its steps are still here. Saving them makes a new view.").arg(m_view.name));
            m_view.view.clear();m_view.query.clear();m_stored=m_based=QString();m_data.setCatalog(m_catalog,{});go(!first);return;
        }
        const auto item=result.value(query?"query":"view").toObject();const auto sql=item.value("sql").toString();
        if(query){m_view.queryName=item.value("name").toString();m_view.queryDigest=result.value("definition_digest").toString();if(first)m_stored=m_based=m_view.sql;const bool same=sql==m_stored;stored(sql);if(!first || !same)go(!first);return;}
        m_view.name=item.value("name").toString();
        if(first) {
            // Text from the SQL editor belongs to the user, who has not saved it yet.
            m_stored=m_based=sql;setSql(m_view.sql.isEmpty()?sql:m_view.sql);m_hand=true;
            // Another program can have moved its columns. Then only a person can say that the names are right.
            if(const auto why=item.value("attention").toString();!why.isEmpty())m_message=tr("%1 Check the view, and save it to use it again.").arg(sentence(why));
        }else stored(sql);
        go(!first);
    });
}

/// The workbook has this SQL now. Whoever has not changed anything follows it.
void ViewWizard::stored(const QString &sql) {
    if(sql!=m_stored && !edited()){setSql(sql);m_hand=true;m_based=sql;}
    m_stored=sql;
}
QString ViewWizard::replaces() const {
    // Someone can also have put it back, or have saved just what the user made.
    if(m_stored==m_based || m_stored==m_sql)return {};
    return m_view.view.isEmpty()?tr("The saved query %1 changed after an edit elsewhere. What you made is kept. A view that replaces the query replaces that change too.").arg(m_view.queryName)
        :tr("The saved SQL of %1 changed after an edit elsewhere. What you made is kept. Saving it replaces the stored SQL.").arg(m_view.name);
}

void ViewWizard::startWith(const QJsonObject &draft) {
    m_history.clear();m_draft=draft;m_steps={};m_hand=false;m_loses.clear();m_problems={};m_warnings.clear();m_message.clear();m_stored=m_based=QString();setSql({});m_data.setCatalog(m_catalog,m_view.view);m_data.setData(data());
    setMode(false);goTo(DataStep);ask();
}

void ViewWizard::stale() {
    if(m_stale)return;
    // Someone who edits all the time must not make the wizard read all the time.
    m_stale=true;updateState();QTimer::singleShot(m_refreshed.isValid()?qMax<qint64>(100,Watch-m_refreshed.elapsed()):100,this,[this]{if(m_stale){m_refreshed.start();emit refreshRequested();}});
}
/// Asks whether the workbook is still the one whose rows are shown. The answer costs the service next to nothing.
void ViewWizard::watch() {
    if(!isVisible() || m_saving || m_lost || m_foreign || m_loading || m_watching || m_unread || m_info.isEmpty() || m_preview->running() || m_check->running() || m_suggest->running())return;
    if(m_stale){if(m_refreshed.isValid() && m_refreshed.elapsed()>=Watch){m_refreshed.start();emit refreshRequested();}return;}  // The window could not do it before.
    m_watching=true;const auto state=m_info.value("state");
    m_client->requestFor(this,base()+"/calculation/status",{},[this,state](QJsonObject result,QString error){
        m_watching=false;if(error.isEmpty() && state==m_info.value("state") && result.value("state")!=state && !m_saving && !m_lost && !m_foreign)stale();
    },false);
}
void ViewWizard::refreshFailed(const QString &error){if(m_saveDialog)m_saveDialog->reject();m_stale=false;m_unread=true;m_message=tr("The workbook could not be read: %1").arg(sentence(error));updateState();}

// ---- The query ----------------------------------------------------------------------------------

void ViewWizard::remember(bool typing) {
    // One Undo takes back what was typed in one go.
    const bool more=typing && m_typed.isValid() && m_typed.elapsed()<1500;if(typing)m_typed.start();else m_typed.invalidate();
    if(!more)m_history.append({m_draft,m_sql,m_hand,m_loses});
    if(m_history.size()>200)m_history.removeFirst();
}
void ViewWizard::undo() {
    if(m_history.isEmpty())return;
    const auto moment=m_history.takeLast();m_draft=moment.draft;m_hand=moment.hand;m_loses=moment.loses;m_steps=m_hand?WizardSteps::finished(m_draft).steps:m_steps;m_problems={};m_message.clear();m_typed.invalidate();setSql(moment.sql);m_data.setData(data());page()->present(m_draft);ask();
}

// SQL that a person wrote is written again by the first step that changes. The user has to know what that loses.
bool ViewWizard::rewrite() {
    if(!m_hand)return true;
    QStringList lost;if(m_loses.contains("comments"))lost.append(tr("The comments in the SQL are removed."));if(m_loses.contains("star"))lost.append(tr("The * becomes a list of the columns that it shows now."));
    if(lost.isEmpty())return true;
    lost.append(tr("The line breaks change too."));
    QMessageBox box(QMessageBox::Question,tr("Write this SQL again?"),tr("Someone wrote the SQL of this view by hand. A change in the steps writes it again:")+"\n\n"+lost.join('\n')+"\n\n"+tr("Undo brings the SQL back as it was."),QMessageBox::Cancel,this);
    box.setObjectName("wizardRewrite");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    auto *go=box.addButton(tr("Change the SQL"),QMessageBox::AcceptRole);go->setObjectName("confirmRewrite");box.exec();
    return box.clickedButton()==go;
}

void ViewWizard::change(const QJsonObject &draft,bool typing) {
    if(m_saving || !rewrite()){page()->present(m_draft);return;}
    // Choosing the first data of a new view is where it starts. Nothing is lost without it.
    if(!data().isEmpty() || !m_history.isEmpty() || !m_sql.isEmpty())remember(typing);
    const bool other=draft.value("data")!=m_draft.value("data");
    m_draft=draft;m_hand=false;m_loses.clear();m_message.clear();
    if(other)m_data.setData(data());
    ask(typing?300:0);
    if(data().isEmpty()){m_steps={};setSql({});updateState();}
}

void ViewWizard::typed() {
    const auto text=editorText(m_text);if(text==m_text->property("shown").toString())return;
    m_text->setProperty("shown",text);m_text->setProperty("text",text);remember(true);m_sql=text;m_hand=true;m_steps={};m_loses.clear();m_problems={};m_message.clear();
    // Without any text, the steps start again.
    if(text.trimmed().isEmpty()){m_hand=false;m_draft={};m_data.setData({});page()->present(m_draft);}
    ask(400);
}
void ViewWizard::setSql(const QString &text) {
    m_sql=text;if(text==m_text->property("text").toString() && editorText(m_text)==m_text->property("shown").toString())return;
    // The editor changes line ends. As long as nobody types, the query is the text that came, and not that of the editor.
    const QSignalBlocker block(m_text);m_text->setPlainText(text);m_text->setProperty("shown",editorText(m_text));m_text->setProperty("text",text);
}

/// The present query is another one, or another workbook has to answer it.
void ViewWizard::ask(int delay,bool again) {
    // What was said about a join only holds as long as nothing about it changes.
    if(const auto joined=joinKey();joined!=m_joined){m_joined=joined;m_checked.clear();m_joinWarnings.clear();m_repeats.clear();}
    // What was said about the same query stays until the answer comes.
    m_repeated=again && (m_repeated || m_answered==m_serial);++m_serial;if(!again)m_error={};
    m_previewError.clear();m_sent=m_hand?WizardSteps::Sent():WizardSteps::finished(m_draft);m_ask->start(delay);updateState();
    if(again)m_idea->start(m_suggest->rest());else{m_idea->stop();suggest();}
}

void ViewWizard::send() {
    if(m_lost || m_foreign || m_loading || m_stale || m_info.isEmpty())return;  // bind() asks again.
    QJsonObject request{{"expected_state",m_info.value("state")}};
    if(m_hand)request["sql"]=m_sql;else request["steps"]=m_sent.steps;
    if(m_hand?m_sql.trimmed().isEmpty():m_sent.steps.isEmpty())return;
    m_client->requestFor(this,base()+"/views/steps",request,[this,serial=m_serial](QJsonObject result,QString error){if(serial==m_serial)answered(result,error);});
}

void ViewWizard::answered(const QJsonObject &result,const QString &error) {
    if(result.value("code")=="STALE_STATE"){stale();return;}
    const bool opened=!m_answered && m_hand;m_answered=m_serial;
    if(!error.isEmpty()) {
        m_error=result;m_error["message"]=error;m_warnings.clear();m_saveNext=false;if(m_hand)m_problems={};
        if(opened)setMode(true);
        updateState();return;
    }
    m_error={};m_warnings=texts(result.value("warnings").toArray());m_problems=result.value("problems").toArray();m_columns=texts(result.value("columns").toArray());m_countsRows=result.value("counts_rows").toBool();
    const auto columns=result.value("steps").toObject().value("columns").toArray(),mine=m_draft.value("columns").toArray(),totals=result.value("totals").toArray();
    if(!m_hand){m_steps=result.value("steps").toObject();m_marked=WizardSteps::marked(columns,mine.size()==columns.size()?mine:QJsonArray(),totals);adopt();setSql(result.value("sql").toString());}
    else if(fits()) {
        m_loses=texts(result.value("loses").toArray());m_steps=result.value("steps").toObject();auto draft=m_steps;draft["columns"]=WizardSteps::marked(columns,columns,totals);
        // The page is only made again for other steps, because that takes the keyboard from the user.
        if(draft!=m_draft){m_draft=draft;m_data.setData(data());page()->present(m_draft);}
        m_sent=WizardSteps::finished(m_draft);
    }
    else {m_steps=m_draft={};if(opened)setMode(true);}
    m_look->start(m_repeated?qMax(m_preview->rest(),m_check->rest()):Pause);updateState();
    if(std::exchange(m_saveNext,false))QTimer::singleShot(0,this,[this]{save(m_saveBuild);});
}

// Takes over the form that the service gave the steps: names, and calculations that name their table. What is not finished stays,
// and so does what the user is typing on the page that is shown.
void ViewWizard::adopt() {
    const int step=m_step;auto *edit=QApplication::focusWidget();const bool typing=this->typing() && edit->objectName()=="valueText";
    const auto known=[this](const char *part){return !m_sent.parts.contains(QLatin1String(part));};
    for(const char *part:{"data","joins","distinct","limit"})if(known(part))m_draft[QLatin1String(part)]=m_steps.value(QLatin1String(part));
    if(known("filters") && step!=FilterStep)m_draft["filters"]=m_steps.value("filters");
    if(known("sort") && !(step==SortStep && typing))m_draft["sort"]=m_steps.value("sort");
    if(known("columns")) {
        auto columns=m_marked;const auto mine=m_draft.value("columns").toArray();
        if(typing && mine.size()==columns.size())for(int i=0;i<columns.size();++i){auto column=columns[i].toObject();column["value"]=mine[i].toObject().value("value");columns[i]=column;}
        m_draft["columns"]=columns;
    }
    if(known("summarize")) {
        auto summarize=m_steps.value("summarize").toObject();const auto mine=m_draft.value("summarize").toObject();
        if(step==SummarizeStep){summarize["filters"]=mine.value("filters");if(typing)summarize["group"]=mine.value("group");}
        m_draft["summarize"]=summarize;
    }
    m_joined=joinKey();
    if(data()!=m_data.data()){m_data.setData(data());page()->present(m_draft);}else page()->present(m_draft,false);
}

// ---- Rows, joins and ideas ----------------------------------------------------------------------

bool ViewWizard::current() const {
    return !m_shownState.isEmpty() && m_shownSql==m_sql && m_shownState==m_info.value("state").toString() && m_answered==m_serial && m_error.isEmpty() && !m_lost && !m_foreign && !m_stale;
}

void ViewWizard::look() {
    if(m_answered!=m_serial || !m_error.isEmpty() || m_lost || m_foreign || m_stale)return;
    check();if(current()){updatePreview();return;}
    const auto sql=m_sql,state=m_info.value("state").toString();m_previewError.clear();m_slow->start();
    m_preview->start(base()+"/queries/jobs",{{"expected_state",state},{"sql",sql},{"preview",true}},[this,sql,state](const QJsonObject &status){
        // An answer about an earlier query, or an earlier state of the workbook, says nothing about the present one.
        if(sql!=m_sql || state!=m_info.value("state").toString() || m_answered!=m_serial)return;
        const auto problem=status.value("error").toObject();const auto code=problem.value("code").toString();
        if(status.value("status")=="completed") {
            const auto result=status.value("result").toObject();auto columns=result.value("columns").toArray();QStringList before,now;for(int i=0;i<m_rows->columnCount();++i)before.append(m_rows->column(i));
            // A view gives columns with the same name a number. The rows of the plain query do not have it.
            for(int i=0;i<columns.size();++i){auto column=columns[i].toObject();if(m_columns.size()==columns.size())column["name"]=m_columns[i];now.append(column.value("name").toString());columns[i]=column;}
            m_rows->replace(m_preview->path(),columns,result.value("row_count").toInt(),state,[this,sql,state,result,before,now](const QString &code,const QString &message){
                if(sql!=m_sql || state!=m_info.value("state").toString() || m_answered!=m_serial)return;
                if(code=="STALE_STATE" || code=="STALE_RESULT")stale();
                else if(code=="JOB_NOT_FOUND" || code=="QUERY_NOT_READY")m_look->start(Pause);
                else if(!message.isEmpty())m_previewError=message;
                else {
                    m_shownSql=sql;m_shownState=state;m_rowsResult=result;m_rows->show(0,m_rows->rowCount()-1);
                    if(before!=now)for(int i=0;i<now.size();++i)m_grid->setColumnWidth(i,qBound(90,m_grid->fontMetrics().horizontalAdvance(now[i])+40,260));
                }
                updateState();
            });
        }else if(status.value("status")=="stale" || code=="STALE_STATE")stale();
        else if(code!="SERVICE_CHANGED")m_previewError=status.value("status")=="cancelled"?tr("Reading the rows was cancelled."):sentence(problem.value("message").toString());
        updateState();
    });
    updatePreview();
}

void ViewWizard::check() {
    if(!fits() || m_steps.value("joins").toArray().isEmpty()){m_checked.clear();m_checkedAbout.clear();m_joinWarnings.clear();m_repeats.clear();return;}
    const auto about=key({m_steps.value("data"),m_steps.value("joins"),values(m_steps.value("columns")),m_steps.value("summarize")}),wanted=m_info.value("state").toString()+about;if(wanted==m_checked)return;
    m_checked=wanted;const auto fill=[this](const QString &text){m_joinWarnings.clear();for(int i=0;i<m_steps.value("joins").toArray().size();++i)m_joinWarnings.append(QStringList{text});m_repeats=m_countsRows?text:QString();};
    // After an edit elsewhere the answer is mostly the same. It only gives way when the new one takes long.
    const auto checking=[this,wanted,fill]{if(wanted==m_checked && m_check->running()){fill(tr("Checking whether the join repeats rows…"));updateState();}};
    if(about==m_checkedAbout)QTimer::singleShot(1500,this,checking);else fill(tr("Checking whether the join repeats rows…"));
    m_checkedAbout.clear();
    m_check->start(base()+"/queries/jobs",{{"expected_state",m_info.value("state")},{"join_check",m_steps}},[this,wanted,about,fill](const QJsonObject &status){
        if(wanted!=m_checked)return;
        if(status.value("status")!="completed") {
            // Not known is never the same as fine.
            const auto reason=status.value("error").toObject().value("message").toString();fill(tr("It is not known whether this join repeats rows, so totals can be too high.")+(reason.isEmpty()?QString():' '+sentence(reason)));
        }else {
            m_checkedAbout=about;m_joinWarnings.clear();QStringList repeats;
            for(const auto &join:status.value("result").toObject().value("joins").toArray()) {
                QStringList lines;
                for(const auto &value:join.toObject().value("warnings").toArray()){const auto kind=value.toObject().value("kind").toString(),text=sentence(value.toObject().value("message").toString());lines.append(text);if(kind.endsWith("repeats") || kind=="unknown")repeats.append(text);}
                if(!join.toObject().value("known").toBool() && lines.isEmpty())lines.append(tr("It is not known whether this join repeats rows, so totals can be too high."));
                m_joinWarnings.append(lines);
            }
            m_repeats=m_countsRows?repeats.join('\n'):QString();
        }
        updateState();
    });
}

void ViewWizard::suggest() {
    int join=0;const auto joins=m_draft.value("joins").toArray();const auto all=data();
    const auto started=[&](int index){for(const auto &pair:joins.at(index).toObject().value("keys").toArray())if(!pair.toObject().value("left").toObject().isEmpty() || !pair.toObject().value("right").toObject().isEmpty())return true;return false;};
    while(join+1<all.size() && started(join))++join;
    if(join+1>=all.size() || m_hand){m_ideas.clear();m_ideasAbout.clear();m_suggest->stop();m_joinPage->suggest(-1,{},{});return;}
    if(m_lost || m_foreign || m_stale || m_info.isEmpty())return;
    QJsonArray part;for(int i=0;i<join+2;++i)part.append(all[i]);
    const auto about=key({part}),wanted=m_info.value("state").toString()+about;if(wanted==m_ideas)return;
    m_ideas=wanted;if(about!=m_ideasAbout)m_joinPage->suggest(join,{},tr("Looking for columns that belong together…"));
    m_ideasAbout=about;
    m_suggest->start(base()+"/queries/jobs",{{"expected_state",m_info.value("state")},{"join_suggestions",QJsonObject{{"data",part}}}},[this,wanted,join](const QJsonObject &status){
        if(wanted!=m_ideas)return;
        const auto ideas=status.value("result").toObject().value("suggestions").toArray();const bool done=status.value("status")=="completed";
        const bool late=done && status.value("result").toObject().value("timed_out").toBool();
        // After a change in the workbook the wizard asks again by itself. Every other reason is worth knowing.
        const auto reason=status.value("status")=="stale"?QString():status.value("error").toObject().value("message").toString();
        m_joinPage->suggest(join,ideas,late?ideas.isEmpty()?tr("DataHorizon had no time to compare all columns. Choose them yourself."):tr("DataHorizon had no time to compare all columns. If the right ones are not here, choose them yourself."):!done?tr("DataHorizon could not look for columns that belong together.")+' '+(reason.isEmpty()?QString():sentence(reason)+' ')+tr("Choose them yourself."):ideas.isEmpty()?tr("DataHorizon found no columns whose names and values clearly belong together. Choose them yourself, such as a customer number in both. Two columns that only number the rows of their own table, such as Id, are not suggested."):QString());
    });
}

// ---- What is shown ------------------------------------------------------------------------------

void ViewWizard::goTo(int step,bool focus) {
    const bool other=step!=m_step;
    if(other) {
        page()->hide();m_step=step;page()->show();findChild<QScrollArea *>("wizardPage")->verticalScrollBar()->setValue(0);if(m_answered==m_serial && !m_hand && m_error.isEmpty())adopt();
    }
    {const QSignalBlocker block(m_rail);m_rail->setCurrentRow(step);}
    if(other)page()->present(m_draft);
    updateState();if(focus)page()->start();
}

void ViewWizard::setMode(bool sql) {
    m_sqlMode=sql;m_modes->button(sql?1:0)->setChecked(true);m_names->setVisible(sql);
    // The editor is one and the same. Where people write SQL, it comes first.
    if((m_split->indexOf(m_sqlPane)==0)==sql){updateState();return;}
    m_split->insertWidget(sql?0:2,m_sqlPane);if(sql)m_split->setSizes({300,1,240});else m_split->setSizes({300,190,100});
    updateState();
}

void ViewWizard::mark() {
    QList<QTextEdit::ExtraSelection> marks;const auto shown=m_text->toPlainText();
    const auto add=[&](int from,int to) {
        // The service counts characters of the text it got. The editor has no carriage returns and counts UTF-16 units.
        const auto place=[&](int at){const int offset=sqlOffset(m_sql,at);return qBound(0,offset-int(m_sql.left(offset).count("\r\n")),int(shown.size()));};
        QTextEdit::ExtraSelection mark;mark.cursor=m_text->textCursor();mark.cursor.setPosition(place(from));mark.cursor.setPosition(qMax(place(to),qMin(place(from)+1,int(shown.size()))),QTextCursor::KeepAnchor);
        mark.format.setBackground(QColor("#5B3A0A"));mark.format.setUnderlineColor(QColor("#FBBF24"));mark.format.setUnderlineStyle(QTextCharFormat::WaveUnderline);marks.append(mark);
    };
    for(const auto &value:m_problems)add(value.toObject().value("position").toInt(),value.toObject().value("end").toInt());
    if(m_hand && m_error.value("position").isDouble())add(m_error.value("position").toInt(),m_error.value("position").toInt()+1);
    m_text->setExtraSelections(marks);
}

void ViewWizard::updateRail() {
    const auto names=stepNames();QStringList notes(6);const auto list=[](const QStringList &all){return ViewText::list(all,2);};QStringList parts;
    for(const auto &entry:data())parts.append(entry.toObject().value("alias").toString(entry.toObject().value("relation").toString()));
    notes[DataStep]=list(parts);parts.clear();
    for(const auto &join:m_draft.value("joins").toArray())for(const auto &pair:join.toObject().value("keys").toArray())if(const auto left=pair.toObject().value("left").toObject().value("column").toString(),right=pair.toObject().value("right").toObject().value("column").toString();!left.isEmpty() && !right.isEmpty())parts.append(left==right?left:left+" = "+right);
    notes[JoinStep]=list(parts);parts.clear();
    if(const int count=int(m_draft.value("columns").toArray().size()))notes[ColumnsStep]=count==1?tr("1 column"):tr("%1 columns").arg(count);
    if(const int count=conditions(m_draft.value("filters").toObject()))notes[FilterStep]=count==1?tr("1 condition"):tr("%1 conditions").arg(count);
    for(const auto &value:m_draft.value("summarize").toObject().value("group").toArray())parts.append(m_data.describe(value.toObject()));
    notes[SummarizeStep]=!parts.isEmpty()?tr("by %1").arg(list(parts)):hasTotal(m_draft)?tr("one row"):QString();parts.clear();
    for(const auto &value:m_draft.value("sort").toArray()){const auto term=value.toObject();parts.append((term.contains("column")?term.value("column").toString():m_data.describe(term.value("value").toObject()))+(term.value("direction")=="desc"?QStringLiteral(" ↓"):QStringLiteral(" ↑")));}
    if(m_draft.value("limit").isDouble())parts.append(tr("first %L1").arg(m_draft.value("limit").toInteger()));
    notes[SortStep]=list(parts);
    const int wrong=m_error.contains("path")?WizardSteps::stepOf(m_error.value("path").toString()):-1;
    for(int i=0;i<6;++i) {
        // The joins are looked at when a total or a join can be wrong. Everything else is said in the step itself.
        const bool attention=i==wrong || m_sent.missing.contains(i) || (i==JoinStep && std::any_of(m_joinWarnings.begin(),m_joinWarnings.end(),[](const QStringList &lines){return !lines.isEmpty() && !lines[0].endsWith(QChar(0x2026));}));
        const auto text=QString("%1  %2%3\n%4").arg(i+1).arg(names[i],data().isEmpty() || !attention?QString():QStringLiteral("  !"),notes[i].isEmpty()?QStringLiteral(" "):"    "+notes[i]);auto *item=m_rail->item(i);
        if(item->text()!=text)item->setText(text);
        item->setToolTip(notes[i]);item->setData(Qt::AccessibleTextRole,tr("Step %1: %2").arg(i+1).arg(names[i])+(notes[i].isEmpty()?QString():", "+notes[i])+(attention && !data().isEmpty()?", "+tr("needs attention"):QString()));
    }
}

void ViewWizard::updatePreview() {
    const bool now=current(),old=!now && m_rows->columnCount()>0,complete=m_hand?!m_sql.trimmed().isEmpty():!m_sent.steps.isEmpty(),waiting=complete && m_error.isEmpty() && (m_answered!=m_serial || m_look->isActive() || m_preview->running() || m_rows->replacing());QStringList text;
    if(now) {
        const int count=m_rows->rowCount();text.append(m_rowsResult.value("more").toBool()?tr("Preview: the first %1 rows. There are more.").arg(count):count==1?tr("Preview: 1 row."):tr("Preview: %1 rows.").arg(count));
        QStringList skipped;for(const auto &value:m_rowsResult.value("source_errors").toArray())if(value.toObject().value("count").toInt()>0)skipped.append(QStringLiteral("%1: %L2").arg(value.toObject().value("name").toString()).arg(value.toObject().value("count").toInt()));
        if(!skipped.isEmpty())text.append(tr("Cells with errors read as empty: %1.").arg(skipped.join(QStringLiteral(", "))));
        if(!m_sent.missing.isEmpty())text.append(tr("Parts that are not finished are left out."));
    }else {
        // One short sentence for all of it, because it comes and goes without the user doing anything.
        if(m_stale || m_reading || (m_repeated && waiting && old))text.append(tr("The workbook changed. The grey rows are read again…"));
        else if(m_lost || m_foreign)text.append(tr("The rows are read when the workbook is there again."));
        else if(!m_previewError.isEmpty())text.append(tr("The rows could not be read: %1").arg(m_previewError));
        else if(!m_error.isEmpty())text.append(tr("The rows follow when the problem is solved."));
        else if(!waiting)text.append(data().isEmpty() && m_sql.isEmpty()?m_sqlMode?tr("Write a SELECT to see its rows here."):tr("Choose data to see its rows here."):tr("The rows follow when this query is complete."));
        else text.append(m_slow->isActive() || !m_preview->running()?tr("Reading the first rows…"):tr("Reading the first rows… The first look at a large workbook can take some seconds."));
        if(old && !m_stale && !m_reading && !(m_repeated && waiting))text.append(tr("The grey rows below are from before the last change."));
    }
    setText(m_previewStatus,text.join(' '));m_rows->setFaded(old);m_grid->setAccessibleDescription(old?tr("These rows are from before the last change."):QString());
    m_again->setVisible(!m_lost && !m_foreign && !m_stale && (!m_previewError.isEmpty() || (!m_error.isEmpty() && !m_error.contains("path") && !m_error.contains("position"))));
}

void ViewWizard::updateState() {
    const bool broken=m_hand && !m_error.isEmpty(),steps=fits() && !broken,ready=!m_hand || !m_steps.isEmpty();
    setWindowTitle(title());setText(m_title,title());m_stepsPane->setVisible(!m_sqlMode && steps);m_stepsPane->setEnabled(!m_saving && !m_loading && ready);
    m_text->setReadOnly(!m_sqlMode || m_saving);m_names->setEnabled(!m_saving);
    m_noticePane->setVisible(!steps);m_edit->setVisible(!m_sqlMode);m_build->setVisible(!fits());m_build->setEnabled(writable() && !m_saving && !m_lost);
    if(!fits()) {
        QStringList lines{tr("The steps cannot show this SQL, so it stays exactly as you see it:")};const auto all=texts(m_problems);for(const auto &problem:all.mid(0,3))lines.append("• "+sentence(problem));if(all.size()>3)lines.append(tr("• and %1 more places").arg(all.size()-3));
        lines.append(writable()?tr("You can change and save it as SQL. Or save it, and build a new view on its result in the wizard."):tr("You can look at its rows."));setText(m_notice,lines.join('\n'));
    }else if(broken)setText(m_notice,tr("This SQL does not work yet: %1").arg(sentence(m_error.value("message").toString())));
    setText(m_sqlHint,m_sqlMode?tr("SQL. The steps in the wizard follow it as far as they can show it."):m_hand && !m_sql.isEmpty() && steps?tr("SQL, as it was written. It stays like this until you change a step."):steps && !m_sql.isEmpty() && (m_answered!=m_serial || !m_error.isEmpty())?tr("SQL of the last complete steps"):!steps?tr("SQL, exactly as it was written"):m_sql.isEmpty()?tr("SQL"):tr("SQL of these steps"));
    setText(m_warning,m_warnings.isEmpty()?QString():tr("Note: %1").arg([&]{QStringList all;for(const auto &warning:std::as_const(m_warnings))all.append(sentence(warning));return all.join(' ');}()));m_warning->setVisible(!m_warnings.isEmpty() && (m_answered==m_serial || m_repeated));
    // Each message stands where its part is. If another step has it, the line below the steps names that step.
    QString elsewhere;const int step=m_step;
    if(!m_hand) {
        bool here=false;
        if(!m_error.isEmpty()){here=page()->explain(m_error.contains("path")?m_sent.place(m_error.value("path").toString()):QString("?"),sentence(m_error.value("message").toString()));if(!here)elsewhere=(m_error.contains("path")?stepNames()[WizardSteps::stepOf(m_error.value("path").toString())]+": ":QString())+sentence(m_error.value("message").toString());}
        else page()->explain(m_sent.where.value(step).isEmpty() || data().isEmpty()?QString("?"):m_sent.where[step],m_sent.missing.value(step));
        if(m_error.isEmpty() && m_sent.steps.isEmpty() && !data().isEmpty() && !m_sent.missing.contains(step) && !m_sent.missing.isEmpty())elsewhere=stepNames()[m_sent.missing.firstKey()]+": "+m_sent.missing.first();
    }else page()->explain("?",{});
    m_joinPage->warn(m_joinWarnings);m_columnsPage->warn(m_repeats);m_summarizePage->warn(m_repeats);
    const bool stopped=m_lost && m_client->url().isEmpty();m_restart->setVisible(stopped);
    const auto status=m_foreign?tr("Another workbook is open, so this view cannot be saved now. You can copy its SQL."):stopped?tr("The service stopped. What you made is still here. Restart the service to go on."):m_lost && m_message.isEmpty()?tr("The workbook is being opened again. What you made is still here.")
        :m_saving && m_message.isEmpty()?tr("Saving the view…"):!m_message.isEmpty()?m_message:!elsewhere.isEmpty()?elsewhere
        :m_loading?tr("Reading the view…"):!m_info.isEmpty() && !writable()?tr("This workbook is open read-only. You can look at the steps and the rows, but you cannot save the view."):QString();
    // This stays, whatever else there is to say.
    setText(m_status,replaces()+(replaces().isEmpty() || status.isEmpty()?QString():QStringLiteral("\n"))+status);m_status->setVisible(!m_status->text().isEmpty());
    m_undo->setEnabled(!m_history.isEmpty() && !m_saving);m_save->setEnabled(writable() && !m_saving && !m_loading && !m_lost && !m_foreign);m_cancel->setText(writable()?tr("Cancel"):tr("Close"));m_cancel->setEnabled(!m_saving || m_lost || m_unsure);
    updateRail();updatePreview();mark();
}

// ---- Saving and closing -------------------------------------------------------------------------

ViewDraft ViewWizard::draft(bool build) const {
    auto draft=m_view;draft.sql=m_sql;QStringList notes{replaces(),ViewText::saveNote(m_info)};
    if(draft.name.isEmpty()) {
        // A name that says what the view shows, such as SalesByRegion.
        auto name=draft.queryName;if(name.isEmpty() && fits()){name=data().at(0).toObject().value("relation").toString();QStringList group;for(const auto &value:m_steps.value("summarize").toObject().value("group").toArray())group.append(value.toObject().value("column").toString());name+=group.isEmpty()?"View":"By"+group.join(QString());}
        draft.name=ViewText::freeName(name,m_catalog);
    }
    if(build)notes.append(tr("This view stays in the workbook. The wizard then starts a new view that reads it."));
    notes.removeAll(QString());draft.note=notes.join(' ');return draft;
}
void ViewWizard::save(bool build) {
    if(m_saving || m_lost || m_foreign || !writable())return;
    const auto refuse=[this](int step,const QString &text){if(step>=0 && !m_sqlMode)goTo(step);m_message=text;updateState();};
    if(m_sqlMode && m_sql.trimmed().isEmpty()){refuse(-1,tr("Write the SELECT of the view first."));return;}
    if(!m_hand && !m_sent.missing.isEmpty()){const int step=m_sent.missing.firstKey();refuse(step,tr("The step %1 is not finished: %2").arg(stepNames()[step],m_sent.missing.first()));return;}
    if(!m_error.isEmpty()){refuse(m_hand || !m_error.contains("path")?-1:WizardSteps::stepOf(m_error.value("path").toString()),tr("The view cannot be saved yet: %1").arg(sentence(m_error.value("message").toString())));return;}
    if(m_answered!=m_serial){m_saveNext=true;m_saveBuild=build;return;}
    m_saveBuild=build;SaveViewDialog dialog(m_client,base(),m_info.value("state").toString(),draft(build),this);m_saveDialog=&dialog;connect(&dialog,&SaveViewDialog::stale,this,&ViewWizard::stale);const bool accepted=dialog.exec()==QDialog::Accepted;
    if(accepted){submit(dialog.operation(),build);return;}
    if(dialog.problemPosition()>=0){setMode(true);showSqlPosition(m_text,dialog.problemPosition());}
    else if(!dialog.replacement().isEmpty()){setMode(true);m_text->setPlainText(dialog.replacement());m_message=tr("The suggested SQL is in the editor. It gives the same rows.");updateState();m_text->setFocus();}
}

void ViewWizard::submit(const QJsonObject &operation,bool build) {
    m_saving=true;m_unsure=false;m_building=build;m_message.clear();m_operation.clear();updateState();emit submitRequested(operation);
}
void ViewWizard::submitted(const QString &operation) {
    m_operation=operation;if(!operation.isEmpty())return;
    m_saving=false;m_message=tr("The view was not saved, because the workbook is busy. Try again in a moment.");updateState();
}

void ViewWizard::operationReceipt(const QJsonObject &receipt) {
    if(m_operation.isEmpty() || receipt.value("operation_id").toString()!=m_operation)return;
    if(receipt.value("outcome")=="unknown"){m_unsure=true;m_message=tr("It is not known whether the view was saved. DataHorizon is checking.");updateState();return;}
    m_operation.clear();m_saving=m_unsure=false;
    if(receipt.value("outcome")!="committed") {
        m_message=receipt.value("code")=="CANCELLED"?tr("Cancelled. Nothing was saved, and your view is still here."):tr("Nothing was saved: %1 Your view is still here.").arg(sentence(receipt.value("message").toString()));
        if(receipt.value("code")=="STALE_STATE" || receipt.value("code")=="STALE_DEFINITION")stale();
        updateState();return;
    }
    if(!m_building){accept();emit saved(receipt.value("view_id").toString());return;}
    const auto name=receipt.value("name").toString();m_view={};startWith({{"data",QJsonArray{QJsonObject{{"relation",name},{"alias",name}}}}});m_message=tr("Saved %1. This is a new view that reads it.").arg(name);updateState();
}

void ViewWizard::reject() {
    // The answer comes in a moment. When nobody knows whether one comes, the way out has to be open.
    if(m_saving && !m_lost && !m_unsure)return;
    if(edited() && isVisible()) {
        if(findChild<QMessageBox *>("discardWizard"))return;
        QMessageBox box(QMessageBox::Question,tr("Close without saving?"),tr("You have changed this view and not saved it. Close the wizard and lose the changes?"),QMessageBox::NoButton,this);box.setObjectName("discardWizard");box.setOption(QMessageBox::Option::DontUseNativeDialog);
        auto *keep=box.addButton(tr("Go on editing"),QMessageBox::RejectRole);auto *discard=box.addButton(tr("Close without saving"),QMessageBox::DestructiveRole);discard->setObjectName("confirmDiscardWizard");box.setDefaultButton(keep);box.setEscapeButton(keep);box.exec();
        if(box.clickedButton()!=discard)return;
    }
    QDialog::reject();
}
