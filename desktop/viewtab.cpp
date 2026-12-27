// SPDX-License-Identifier: GPL-3.0-only
#include "viewtab.h"
#include "excelkeys.h"
#include "gridchrome.h"
#include "inlinebanner.h"
#include "recordinputdialog.h"
#include "relationalexport.h"
#include "uiicons.h"
#include "viewdialogs.h"
#include <QAction>
#include <QApplication>
#include <QClipboard>
#include <QHeaderView>
#include <QKeyEvent>
#include <QLabel>
#include <QMenu>
#include <QMimeData>
#include <QPushButton>
#include <QScrollBar>
#include <QStackedWidget>
#include <QTableView>
#include <QTimer>
#include <QToolBar>
#include <QToolButton>
#include <QUuid>
#include <QVBoxLayout>
#include <algorithm>
#include <memory>
#include <utility>

namespace {
constexpr int MaxCopy=10000;
// The window has light surfaces in every theme, so the tab names its colours like the bars around it.
const char *const TabStyle=R"QSS(
QWidget#viewTab, QWidget#viewMessage { background-color: #F8FAFC; }
QLabel#viewStatus, QLabel#viewMessageHeading, QLabel#viewMessageReason { color: #0F172A; background: transparent; }
QToolBar#viewCommands { background-color: #F8FAFC; border: none; spacing: 2px; padding: 2px 4px; }
QToolBar#viewCommands QToolButton { color: #0F172A; background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 3px 6px; }
QToolBar#viewCommands QToolButton:hover { background-color: #E2E8F0; }
QToolBar#viewCommands QToolButton:focus { border-color: #0D9488; }
QToolBar#viewCommands QToolButton:disabled { color: #94A3B8; }
QWidget#viewMessage QPushButton { color: #1E293B; background-color: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 5px; padding: 4px 12px; font-weight: 600; }
QWidget#viewMessage QPushButton:hover { background-color: #EFF6FF; border-color: #93C5FD; }
QWidget#viewMessage QPushButton:focus { border-color: #0D9488; }
)QSS";
/// A large integer arrives as text with its type, so that no digit is lost.
QJsonValue plain(const QJsonValue &value) {
    return value.isObject()?value.toObject()["value"]:value;
}
QString valueText(const QJsonValue &value) {
    return value.isNull() || value.isUndefined()?QString():tableValueText(plain(value));
}
}

// ---- Rows ---------------------------------------------------------------------------------------

ViewRows::ViewRows(RestClient *client,QObject *parent):QAbstractTableModel(parent),m_client(client) {}

void ViewRows::setResult(const QString &path,const QJsonArray &columns,int rows,const QJsonArray &sort,const QString &state) {
    beginResetModel();
    m_next.clear();m_path=path;m_state=state;m_sort=sort;m_columns=columns;m_rows=path.isEmpty()?0:rows;m_block=blockSize(columns);
    m_blocks.clear();m_recent.clear();m_loading.clear();endResetModel();
}

void ViewRows::replace(const QString &path,const QJsonArray &columns,int rows,const QString &state,const std::function<void(const QString &,const QString &)> &done) {
    m_next=path;const int count=qMin(rows,blockSize(columns));
    const auto swap=[this,path,columns,rows,state](const QJsonArray &first) {
        const bool same=columns==m_columns && !m_path.isEmpty();const int before=m_rows;
        if(!same)beginResetModel();else if(rows<before)beginRemoveRows({},rows,before-1);else if(rows>before)beginInsertRows({},before,rows-1);
        m_next.clear();m_path=path;m_state=state;m_sort={};m_columns=columns;m_rows=rows;m_block=blockSize(columns);m_blocks.clear();m_recent.clear();m_loading.clear();
        if(rows){m_blocks[0]=first;m_recent.append(0);}
        if(!same)endResetModel();else if(rows<before)endRemoveRows();else if(rows>before)endInsertRows();
        if(same && rows)emit dataChanged(index(0,0),index(rows-1,int(columns.size())-1));
    };
    if(!rows){swap({});done({}, {});return;}
    fetch(path,columns,0,count,state,[this,path]{return path==m_next;},[this,swap,count,rows,done](const QJsonObject &result,QString error){
        if(error.isEmpty() && (result["rows"].toArray().size()!=count || result["row_count"].toInt()!=rows))error=tr("The service sent other rows than expected.");
        if(!error.isEmpty()){m_next.clear();done(result["code"].toString(),error);return;}
        swap(result["rows"].toArray());done({}, {});
    });
}

void ViewRows::fetch(const QString &path,const QJsonArray &columns,int first,int limit,const QString &state,const std::function<bool()> &wanted,const std::function<void(const QJsonObject &,const QString &)> &done) {
    QJsonArray ids;for(const auto &column:columns)ids.append(column.toObject()["id"]);
    QJsonObject request{{"offset",first},{"limit",limit},{"columns",ids},{"preview",true}};if(!state.isEmpty())request["expected_state"]=state;
    m_client->readFor(this,path+"/page",request,wanted,[wanted,done](QJsonObject result,QString error){if(wanted())done(result,error);});
}

void ViewRows::setFaded(bool faded) {
    if(faded==m_faded)return;
    m_faded=faded;if(m_rows && !m_columns.isEmpty())emit dataChanged(index(0,0),index(m_rows-1,int(m_columns.size())-1),{Qt::ForegroundRole});
}

void ViewRows::show(int first,int last) {
    if(m_path.isEmpty() || !m_rows)return;
    first=qMax(0,first)/m_block;last=qBound(0,last,m_rows-1)/m_block;
    for(int block=first;block<=last;++block) {
        if(m_blocks.contains(block)){m_recent.removeOne(block);m_recent.append(block);}else load(block);
    }
}

void ViewRows::load(int block) {
    if(m_loading.contains(block))return;
    m_loading.insert(block);const auto path=m_path;
    // The rows of an earlier read are not wanted.
    fetch(path,m_columns,block*m_block,m_block,m_state,[this,path]{return path==m_path;},[this,block](const QJsonObject &result,QString error){
        m_loading.remove(block);
        const auto rows=result["rows"].toArray();
        if(error.isEmpty() && (rows.size()!=qMin(m_block,m_rows-block*m_block) || result["row_count"].toInt()!=m_rows))error=tr("The service sent other rows than expected.");
        if(!error.isEmpty()){emit failed(result["code"].toString(),error);return;}
        m_blocks[block]=rows;m_recent.append(block);
        while(m_recent.size()>MaxBlocks)m_blocks.remove(m_recent.takeFirst());
        emit dataChanged(index(block*m_block,0),index(block*m_block+int(rows.size())-1,int(m_columns.size())-1));
        emit noted(result);
    });
}

QVariant ViewRows::data(const QModelIndex &index,int role) const {
    if(!index.isValid())return {};
    const auto found=m_blocks.constFind(index.row()/m_block);
    if(found==m_blocks.constEnd())return role==Qt::DisplayRole?QVariant(QString(QChar(0x2026))):role==Qt::AccessibleTextRole?QVariant(tr("Loading")):QVariant();
    const auto row=found->at(index.row()%m_block).toObject();const auto value=row["values"].toArray().at(index.column());
    const bool cut=row["omitted_columns"].toArray().contains(m_columns.at(index.column()).toObject()["id"]);
    switch(role) {
    case Qt::DisplayRole:return cut?valueText(value)+QChar(0x2026):valueText(value).replace('\n',' ');
    case Qt::ToolTipRole:return cut?QVariant(tr("Only the start is shown. Copy gives the complete text.")):QVariant();
    case Qt::TextAlignmentRole:return QVariant::fromValue(Qt::Alignment((value.isDouble() || value.isObject()?Qt::AlignRight:Qt::AlignLeft)|Qt::AlignVCenter));
    case Qt::ForegroundRole:return m_faded?QVariant(QColor(0x80,0x80,0x80)):QVariant();
    case Qt::AccessibleTextRole:return value.isNull()?tr("Empty"):valueText(value);
    case Qt::AccessibleDescriptionRole:return tr("%1, row %2").arg(column(index.column())).arg(index.row()+1);
    default:return {};
    }
}

QVariant ViewRows::headerData(int section,Qt::Orientation orientation,int role) const {
    if(role!=Qt::DisplayRole && role!=Qt::ToolTipRole)return {};
    if(orientation==Qt::Vertical)return role==Qt::DisplayRole?QVariant(section+1):QVariant();
    if(section>=m_columns.size())return {};
    const auto sort=m_sort.isEmpty()?QJsonObject():m_sort[0].toObject();const auto name=column(section);
    return sort["column"].toString().compare(name,Qt::CaseInsensitive)?name:name+(sort["direction"]=="desc"?QStringLiteral(" ↓"):QStringLiteral(" ↑"));
}

// ---- The tab ------------------------------------------------------------------------------------

ViewTab::ViewTab(RestClient *client,const QString &id,QWidget *parent):QWidget(parent),m_client(client),m_id(id) {
    setObjectName("viewTab");setAttribute(Qt::WA_StyledBackground);setStyleSheet(TabStyle);
    auto *layout=new QVBoxLayout(this);layout->setContentsMargins(0,0,0,0);layout->setSpacing(0);
    buildActions();layout->addWidget(m_bar);
    m_banner=new InlineBanner;m_banner->setObjectName("viewOutOfDateBanner");m_banner->setMinimumHeight(38);
    m_banner->messageLabel()->setSizePolicy(QSizePolicy::Ignored,QSizePolicy::Preferred);layout->addWidget(m_banner);
    connect(m_banner,&InlineBanner::buttonClicked,this,[this]{refresh();m_grid->setFocus(Qt::OtherFocusReason);});
    m_pages=new QStackedWidget;layout->addWidget(m_pages,1);
    m_rows=new ViewRows(client,this);
    m_grid=new QTableView;m_grid->setObjectName("viewGrid");GridChrome::styleGridView(m_grid);m_grid->setModel(m_rows);m_grid->setEditTriggers(QAbstractItemView::NoEditTriggers);
    m_grid->setSelectionMode(QAbstractItemView::ContiguousSelection);m_grid->setWordWrap(false);m_grid->setTabKeyNavigation(false);m_grid->setFrameShape(QFrame::NoFrame);
    m_grid->horizontalHeader()->setSectionsClickable(true);m_grid->horizontalHeader()->setHighlightSections(true);m_grid->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft|Qt::AlignVCenter);
    m_grid->horizontalHeader()->setDefaultSectionSize(130);m_grid->horizontalHeader()->setToolTip(tr("Click a column name to sort"));
    m_grid->verticalHeader()->setDefaultSectionSize(26);m_grid->setContextMenuPolicy(Qt::CustomContextMenu);m_grid->installEventFilter(this);m_pages->addWidget(m_grid);
    connect(m_grid,&QWidget::customContextMenuRequested,this,&ViewTab::showMenu);
    // A click on a column name goes through ascending, descending and the order of the view.
    connect(m_grid->horizontalHeader(),&QHeaderView::sectionClicked,this,[this](int column){
        const auto entry=m_sort.isEmpty()?QJsonObject():m_sort[0].toObject();const bool same=entry["column"].toString()==m_rows->column(column);
        sortBy(column,!same?"asc":entry["direction"]=="asc"?"desc":QString());
    });
    auto *message=new QWidget;m_message=message;message->setObjectName("viewMessage");message->setAttribute(Qt::WA_StyledBackground);auto *words=new QVBoxLayout(message);words->setContentsMargins(24,24,24,24);words->setSpacing(10);
    m_heading=new QLabel;m_heading->setObjectName("viewMessageHeading");auto strong=m_heading->font();strong.setBold(true);if(strong.pointSizeF()>0)strong.setPointSizeF(strong.pointSizeF()*1.2);m_heading->setFont(strong);
    m_reason=new QLabel;m_reason->setObjectName("viewMessageReason");
    for(auto *label:{m_heading,m_reason}){label->setTextFormat(Qt::PlainText);label->setWordWrap(true);label->setTextInteractionFlags(Qt::TextSelectableByMouse|Qt::TextSelectableByKeyboard);words->addWidget(label);}
    auto *buttons=new QHBoxLayout;
    for(const auto &[action,key]:{std::pair{m_repair,"repairViewButton"},std::pair{m_refresh,"readViewAgainButton"},std::pair{m_edit,"editViewSqlButton"},std::pair{m_close,"closeViewButton"}}) {
        auto *button=new QPushButton(action->text());button->setObjectName(key);button->setAutoDefault(true);buttons->addWidget(button);
        connect(button,&QPushButton::clicked,action,&QAction::trigger);
        // The buttons are only there when their command is.
        connect(action,&QAction::changed,button,[button,action=action]{button->setText(action->text());button->setVisible(action->isEnabled());});
    }
    buttons->addStretch();words->addLayout(buttons);words->addStretch();m_pages->addWidget(message);
    m_status=new QLabel;m_status->setObjectName("viewStatus");m_status->setTextFormat(Qt::PlainText);m_status->setWordWrap(true);m_status->setContentsMargins(10,5,10,5);
    m_status->setAccessibleName(tr("State of the view"));layout->addWidget(m_status);
    setFocusProxy(m_grid);

    m_visible=new QTimer(this);m_visible->setSingleShot(true);m_visible->setInterval(15);connect(m_visible,&QTimer::timeout,this,&ViewTab::loadVisible);
    for(auto *bar:{m_grid->verticalScrollBar(),m_grid->horizontalScrollBar()}){connect(bar,&QScrollBar::valueChanged,m_visible,qOverload<>(&QTimer::start));connect(bar,&QScrollBar::rangeChanged,m_visible,qOverload<>(&QTimer::start));}
    connect(m_rows,&QAbstractItemModel::modelReset,m_visible,qOverload<>(&QTimer::start));
    connect(m_rows,&ViewRows::noted,this,qOverload<const QJsonObject &>(&ViewTab::note));
    connect(m_rows,&ViewRows::failed,this,[this](const QString &code,const QString &message){
        // The service keeps the rows for some minutes after the last look at them.
        if(code=="JOB_NOT_FOUND" || code=="STALE_RESULT" || code=="QUERY_NOT_READY"){m_job.clear();if(m_shown)refresh();return;}
        say(tr("Some rows could not be read: %1 Scroll to try again.").arg(message));
    });
    connect(m_grid->selectionModel(),&QItemSelectionModel::currentChanged,this,&ViewTab::updateActions);
    // Another client can change the data at any time. Asking also tells the service that someone looks at the rows.
    m_watch=new QTimer(this);m_watch->setInterval(2000);connect(m_watch,&QTimer::timeout,this,&ViewTab::check);
    // Most checks after an edit end at once. Only when a second look has the same answer, the tab says it in a line of its own.
    m_patience=new QTimer(this);m_patience->setSingleShot(true);m_patience->setInterval(600);connect(m_patience,&QTimer::timeout,this,&ViewTab::check);
    // After a restart the service has no rows any more. bind() follows when the workbook is open again. The client drops the
    // answers of the old service, so nothing may wait for one. The timer goes on: without rows it asks nothing.
    connect(m_client,&RestClient::configured,this,[this]{
        ++m_serial;m_job.clear();m_reading.clear();m_base.clear();m_checking=m_again=false;m_stale=true;
        if(!std::exchange(m_then,{}).isEmpty())emit issue(tr("Nothing was exported: The connection to the service was lost."));
        note("unknown",tr("The connection to the service was lost"));updateActions();});
    explain(tr("Reading the view…"),{},false,false);
}

ViewTab::~ViewTab() {
    for(const auto &job:{m_job,m_reading})if(!job.isEmpty() && !m_base.isEmpty())dropJob(jobs()+'/'+job);
}

void ViewTab::dropJob(const QString &path) {
    if(!m_client)return;
    // Nothing here refers to the tab, which can be gone before the answers come.
    m_client->request(path+"/cancel",{},[client=m_client,path](QJsonObject,QString){if(client)client->request(path+"/release",{},[](QJsonObject,QString){});});
}

void ViewTab::buildActions() {
    m_bar=new QToolBar(tr("View commands"));m_bar->setObjectName("viewCommands");m_bar->setIconSize(QSize(16,16));m_bar->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    const auto add=[this](const QString &text,const char *key,const char *icon,const QString &tip,auto run,const QKeySequence &shortcut={}){
        // Since Qt 6.11 a button would lose the "…" that says that a dialog follows. The others follow setText().
        auto *action=new QAction(UiIcons::icon(QLatin1String(icon)),text,this);if(text.endsWith(QChar(0x2026)))action->setIconText(text);action->setObjectName(key);action->setToolTip(shortcut.isEmpty()?tip:tr("%1 (%2)").arg(tip,shortcut.toString(QKeySequence::NativeText)));
        if(!shortcut.isEmpty()){action->setShortcut(shortcut);action->setShortcutContext(Qt::WidgetWithChildrenShortcut);}
        connect(action,&QAction::triggered,this,run);addAction(action);return action;};
    m_refresh=add(tr("Refresh"),"refreshViewAction","recalc",tr("Read the view again"),[this]{refresh();},QKeySequence(Qt::Key_F5));
    m_ascending=add(tr("Sort ascending"),"sortViewAscendingAction","sort_filter",tr("Sort by the column of the current cell"),[this]{sortBy(m_grid->currentIndex().column(),"asc");});
    m_descending=add(tr("Sort descending"),"sortViewDescendingAction","sort_filter",tr("Sort by the column of the current cell"),[this]{sortBy(m_grid->currentIndex().column(),"desc");});
    m_unsorted=add(tr("Use the order of the view"),"unsortViewAction","sort_filter",tr("Show the rows in the order that the view gives them"),[this]{sortBy(-1,{});});
    m_copy=add(tr("Copy"),"copyViewAction","copy",tr("Copy the selected values"),[this]{copy();},QKeySequence::Copy);
    m_chart=add(tr("Create chart…"),"chartViewAction","chart_col",tr("Put a chart of this view on a sheet"),[this]{emit chartRequested();});
    m_export=add(tr("Export…"),"exportViewAction","export_file",tr("Save all rows as CSV, XLSX or ODS"),[this]{chooseExport();});
    m_edit=add(tr("Edit view…"),"editViewAction","sql",tr("Change this view in steps or as SQL"),[this]{emit editRequested();});
    m_repair=add(tr("Repair…"),"repairViewTabAction","issues",tr("Go to what has to be repaired"),[this]{emit repairRequested();});
    m_close=add(tr("Close view"),"closeViewTabAction","clear",tr("Close this tab. The view stays in the workbook."),[this]{emit closeRequested();});
    auto *menu=new QMenu(tr("Sort"),this);menu->setObjectName("viewSortMenu");menu->addActions({m_ascending,m_descending,m_unsorted});
    auto *sort=m_sortButton=new QToolButton;sort->setObjectName("sortViewButton");sort->setText(tr("Sort"));sort->setIcon(UiIcons::icon("sort_filter"));sort->setMenu(menu);sort->setPopupMode(QToolButton::InstantPopup);sort->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    sort->setToolTip(tr("Sort by the column of the current cell"));
    m_bar->addAction(m_refresh);m_bar->addWidget(sort);m_bar->addActions({m_copy,m_chart,m_export,m_edit,m_close});
    // StrongFocus: the default keyboard setting of macOS skips what takes only the Tab focus.
    for(auto *button:m_bar->findChildren<QToolButton *>())if(button->objectName()!="qt_toolbar_ext_button")button->setFocusPolicy(Qt::StrongFocus);
    connect(m_bar,&QToolBar::toolButtonStyleChanged,sort,&QToolButton::setToolButtonStyle);
}

void ViewTab::fitCommands() {
    // A narrow tab shows the commands as icons. Otherwise the last ones would only be behind the small arrow of the bar.
    m_bar->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    if(m_bar->sizeHint().width()>width())m_bar->setToolButtonStyle(Qt::ToolButtonIconOnly);
}

void ViewTab::resizeEvent(QResizeEvent *event){QWidget::resizeEvent(event);fitCommands();}

QString ViewTab::title() const {
    if(m_gone)return tr("%1 (deleted)").arg(m_name);
    if(!m_attention.isEmpty())return tr("%1 (needs attention)").arg(m_name);
    return m_freshness=="out_of_date"?tr("%1 (out of date)").arg(m_name):m_name;
}

void ViewTab::bind(const QJsonObject &info) {
    const bool moved=m_info["id"]!=info["id"],changed=moved || m_info["state"]!=info["state"];
    m_info=info;m_base="/v1/workbooks/"+info["id"].toString();
    if(moved){++m_serial;m_job.clear();m_reading.clear();m_stale=true;}
    QJsonObject view;for(const auto &value:info["views"].toArray())if(value.toObject()["id"].toString()==m_id)view=value.toObject();
    const bool back=m_gone && !view.isEmpty();m_gone=view.isEmpty();
    const auto attention=view.value("attention").toString();const bool repaired=!m_attention.isEmpty() && attention.isEmpty();
    m_attention=attention;if(!m_gone)m_name=view.value("name").toString();
    setAccessibleName(tr("View %1").arg(m_name));m_grid->setAccessibleName(tr("Rows of the view %1, read-only").arg(m_name));
    if(m_gone || !m_attention.isEmpty()) {
        ++m_serial;m_reading.clear();m_then.clear();m_stale=true;
        if(m_gone)explain(tr("The view %1 was deleted").arg(m_name),tr("The data it read is still there. If the view was deleted together with an edit, Undo on a sheet brings both back, and this tab shows it again."),false,false);
        else explain(tr("The view %1 needs attention").arg(m_name),m_attention,true,false);
    } else if(moved || back || repaired) {
        if(m_shown)refresh();else m_stale=true;
    } else if(changed) {
        m_stale=true;if(m_freshness!="out_of_date")check();  // Rows that are out of date stay so until they are read again.
    }
    updateActions();emit titleChanged();
}

void ViewTab::activate(bool refreshRows) {
    m_shown=true;m_watch->start();
    if(m_gone || !m_attention.isEmpty())return;
    if(m_job.isEmpty() || (refreshRows && (m_freshness=="out_of_date" || m_freshness=="unknown"))){if(m_reading.isEmpty())refresh();}
    else {
        // Whether the rows are current is not known until the service has answered.
        m_stale=m_stale || refreshRows;check();
    }
    m_visible->start();
}

void ViewTab::suspend(){m_shown=false;m_watch->stop();}

// ---- Reading ------------------------------------------------------------------------------------

void ViewTab::refresh(std::function<void()> then) {
    if(then)m_then.append(std::move(then));
    if(m_base.isEmpty() || m_gone || !m_attention.isEmpty()){m_then.clear();return;}
    ++m_serial;if(!m_reading.isEmpty())dropJob(jobs()+'/'+std::exchange(m_reading,{}));
    start(0);
}

void ViewTab::withCurrentRows(std::function<void()> then) {
    if(m_job.isEmpty() || !current() || !m_reading.isEmpty()){refresh(std::move(then));return;}
    then();
}

void ViewTab::start(int attempt) {
    const auto serial=m_serial;const auto job=QUuid::createUuid().toString(QUuid::WithoutBraces);
    m_reading=job;if(m_job.isEmpty())explain(tr("Reading the view %1…").arg(m_name),{},false,false);say({});updateActions();
    QJsonObject request{{"job_id",job},{"view",m_id}};if(!m_sort.isEmpty())request["sort"]=m_sort;
    m_client->requestFor(this,jobs(),request,[this,serial,attempt](QJsonObject result,QString error){
        if(serial!=m_serial)return;
        const auto code=result["code"].toString();
        if(error.isEmpty()){poll();return;}
        m_reading.clear();
        // The service reads one view at a time.
        if(code=="JOB_BUSY" && attempt<400){m_reading="waiting";updateStatus();QTimer::singleShot(200,this,[this,serial,attempt]{if(serial==m_serial){m_reading.clear();start(attempt+1);}});return;}
        // The view was changed and has no such column any more.
        if(code=="COLUMN_NOT_FOUND" && !m_sort.isEmpty()){m_sort={};start(attempt);return;}
        failed(code,error);
    });
}

void ViewTab::poll() {
    const auto serial=m_serial;
    m_client->requestFor(this,jobs()+'/'+m_reading,{},[this,serial](QJsonObject status,QString error){
        if(serial!=m_serial)return;
        if(!error.isEmpty()){m_reading.clear();failed(status["code"].toString(),error);return;}
        if(status["status"]=="running"){updateStatus();QTimer::singleShot(80,this,[this,serial]{if(serial==m_serial)poll();});return;}
        if(status["status"]=="completed"){present(status);return;}
        m_reading.clear();const auto problem=status["error"].toObject();failed(problem["code"].toString(),problem["message"].toString(tr("The view was not read.")));
    },false);
}

void ViewTab::present(const QJsonObject &status) {
    const auto old=std::exchange(m_job,std::exchange(m_reading,{}));if(!old.isEmpty())dropJob(jobs()+'/'+old);
    const auto result=status["result"].toObject(),view=status["view"].toObject();const auto columns=result["columns"].toArray();
    QStringList before;for(int i=0;i<m_rows->columnCount();++i)before.append(m_rows->column(i));
    const auto current=m_grid->currentIndex();const int top=m_grid->rowAt(0);
    m_errors=result["source_errors"].toArray();m_sort=view["sort"].toArray();
    m_rows->setResult(jobs()+'/'+m_job,columns,result["row_count"].toInt(),m_sort);
    QStringList now;for(int i=0;i<m_rows->columnCount();++i)now.append(m_rows->column(i));
    if(before!=now)for(int i=0;i<now.size();++i)m_grid->setColumnWidth(i,qBound(90,m_grid->fontMetrics().horizontalAdvance(now[i])+40,260));
    if(m_rows->rowCount()) {
        const bool same=current.isValid() && before==now;
        m_grid->setCurrentIndex(m_rows->index(same?qMin(current.row(),m_rows->rowCount()-1):0,same?current.column():0));
        if(same && top>0)m_grid->scrollTo(m_rows->index(qMin(top,m_rows->rowCount()-1),0),QAbstractItemView::PositionAtTop);
    }
    m_pages->setCurrentWidget(m_grid);if(m_message->isAncestorOf(QApplication::focusWidget()))m_grid->setFocus(Qt::OtherFocusReason);
    m_stale=false;m_said.clear();note(status);updateActions();
    // An edit during the read makes the rows old at once. What waits for current rows then reads once more.
    if(auto then=std::exchange(m_then,{});!then.isEmpty()){if(!this->current())refresh([then]{for(const auto &run:then)run();});else for(const auto &run:then)run();}
}

void ViewTab::failed(const QString &code,const QString &message) {
    m_then.clear();
    if(m_job.isEmpty() || code=="VIEW_BROKEN" || code=="SOURCE_BROKEN" || code=="VIEW_NOT_FOUND")
        explain(tr("The view %1 cannot be shown").arg(m_name),message,code=="VIEW_BROKEN" || code=="SOURCE_BROKEN",true);
    else {m_stale=true;note("unknown",tr("Reading the view again failed: %1").arg(message));}
    updateActions();
}

void ViewTab::explain(const QString &heading,const QString &text,bool repair,bool again) {
    const bool focused=isAncestorOf(QApplication::focusWidget());
    m_heading->setText(heading);m_reason->setText(ViewText::breakable(text));m_reason->setAccessibleName(text);m_reason->setVisible(!text.isEmpty());
    m_message->setProperty("repair",repair);m_message->setProperty("again",again);
    m_rows->setResult({}, {},0);if(!m_job.isEmpty())dropJob(jobs()+'/'+std::exchange(m_job,{}));
    note("current");m_pages->setCurrentWidget(m_message);updateActions();
    if(focused && repair)m_message->findChild<QPushButton *>("repairViewButton")->setFocus(Qt::OtherFocusReason);
}

void ViewTab::check() {
    if(m_job.isEmpty())return;
    // An answer that is under way can be from before the change that asks now.
    if(m_checking){m_again=true;return;}
    m_checking=true;m_again=false;updateStatus();const auto job=m_job;
    m_client->requestFor(this,jobs()+'/'+job,{},[this,job](QJsonObject status,QString error){
        m_checking=false;
        if(m_again){check();return;}
        if(job!=m_job)return;
        if(status["code"]=="JOB_NOT_FOUND" || status["status"]=="stale" || status["status"]=="cancelled"){m_job.clear();if(m_shown)refresh();return;}
        m_stale=!error.isEmpty();
        if(error.isEmpty())note(status);else note("unknown",error);
    },false);
}

void ViewTab::note(const QString &freshness,const QString &why) {
    const bool changed=freshness!=m_freshness || why!=m_why,waited=freshness==m_freshness && !m_patience->isActive();m_freshness=freshness;m_why=why;
    if(current())m_banner->clearBanner();
    else if(freshness=="checking") {
        // Nothing is known to be wrong with the rows. So the tab says it calmly, and at first only in the line below them.
        if(changed){m_banner->clearBanner();m_patience->start();}
        else if(waited && m_banner->isHidden())m_banner->showBanner(InlineBanner::Tone::Info,"recalc",tr("Checking whether these rows are current…"),{});
    }else if(changed || m_banner->isHidden()) {
        const auto reason=why.endsWith('.')?why.chopped(1):why;
        m_banner->showBanner(InlineBanner::Tone::Warning,"recalc",freshness=="out_of_date"?tr("Out of date. %1.").arg(reason):tr("It is not known whether these rows are current. %1.").arg(reason),{{"refresh",tr("Refresh"),"refreshViewButton"}});
    }
    if(freshness!="checking")m_patience->stop();
    updateStatus();if(changed)emit titleChanged();
}

void ViewTab::loadVisible() {
    if(!m_shown || !m_rows->rowCount())return;
    const int first=qMax(0,m_grid->rowAt(0)),last=m_grid->rowAt(m_grid->viewport()->height()-1);
    m_rows->show(first,last<0?m_rows->rowCount()-1:last);
}

// ---- Commands -----------------------------------------------------------------------------------

void ViewTab::sortBy(int column,const QString &direction) {
    if(m_job.isEmpty() || column>=m_rows->columnCount())return;
    m_sort={};if(column>=0 && !direction.isEmpty())m_sort.append(QJsonObject{{"column",m_rows->column(column)},{"direction",direction}});
    refresh();
}

void ViewTab::copy() {
    const auto selection=m_grid->selectionModel()->selection();
    if(selection.size()!=1 || m_job.isEmpty()){say(tr("Select one block of cells to copy."));return;}
    const auto range=selection.first();const int width=range.width();
    if(qint64(range.height())*width>MaxCopy){say(tr("The selection has more than %L1 cells. Export the view to get all of them.").arg(MaxCopy));return;}
    // The rows can be more than the grid has loaded, and long text is only previewed there.
    struct Copy{QStringList lines;QJsonArray cells;};auto found=std::make_shared<Copy>();
    QJsonArray columns;for(int c=range.left();c<=range.right();++c)columns.append(QString::number(c));
    const auto path=m_rows->path();const int last=range.bottom(),step=qBound(1,4096/width,256);
    auto next=std::make_shared<std::function<void(int)>>();const std::weak_ptr<std::function<void(int)>> weak=next;
    *next=[this,found,columns,path,last,step,weak](int row){
        const auto self=weak.lock();
        m_client->requestInSession(path+"/page",{{"offset",row},{"limit",qMin(step,last-row+1)},{"columns",columns}},[this,tab=QPointer<ViewTab>(this),found,last,step,row,self](QJsonObject result,QString error){
            if(!tab)return;
            if(!error.isEmpty()){const auto text=tr("Nothing was copied: %1").arg(error);say(text);emit issue(text);return;}
            for(const auto &value:result["rows"].toArray()) {
                QStringList line;QJsonArray cells;
                for(const auto &field:value.toObject()["values"].toArray()) {
                    auto text=valueText(field);
                    // On a sheet, text stays text, also when it looks like a formula or a number.
                    cells.append(QJsonObject{{"source",text},{"input_kind",field.isString()?"text":"auto"},{"value",plain(field)},{"calculation","current"}});
                    if(text.contains('\t') || text.contains('\n') || text.contains('"'))text='"'+text.replace('"',"\"\"")+'"';
                    line.append(text);
                }
                found->lines.append(line.join('\t'));found->cells.append(cells);
            }
            if(row+step<=last){(*self)(row+step);return;}
            auto *mime=new QMimeData;mime->setText(found->lines.join('\n'));
            mime->setData("application/x-datahorizon-cells",QJsonDocument(QJsonObject{{"rows",found->cells}}).toJson(QJsonDocument::Compact));QApplication::clipboard()->setMimeData(mime);
            say(found->lines.size()==1?tr("Copied 1 row."):tr("Copied %L1 rows.").arg(found->lines.size()));
        });
    };
    say(tr("Copying…"));(*next)(range.top());
}

void ViewTab::chooseExport() {
    if(m_job.isEmpty())return;
    const auto target=RelationalExport::destination(this);if(!target.first.isEmpty())exportTo(target.first,target.second);
}

void ViewTab::exportTo(const QString &path,const QString &format) {
    withCurrentRows([this,path,format]{
        // The window can have an older state than the service when another client edits. The export checks the present one.
        m_client->requestInSession(m_base,{},[this,tab=QPointer<ViewTab>(this),path,format](QJsonObject info,QString error){
            if(!tab)return;
            if(!error.isEmpty()){const auto text=tr("Nothing was exported: %1").arg(error);say(text);emit issue(text);return;}
            const auto job=m_job;say(tr("Exporting…"));
            RelationalExport::run(this,m_client,info,jobs()+'/'+job+"/export",{},path,format,[this,job]{return job==m_job && current();},[this](QString message){say(message);if(message!=tr("Complete values snapshot exported.") && message!=tr("Export cancelled."))emit issue(message);});
        },false);
    });
}

void ViewTab::showMenu(const QPoint &position) {
    QMenu menu(this);menu.setObjectName("viewContextMenu");
    menu.addActions({m_copy,m_ascending,m_descending,m_unsorted});menu.addSeparator();menu.addActions({m_refresh,m_chart,m_export,m_edit,m_close});
    const auto current=m_grid->visualRect(m_grid->currentIndex());
    menu.exec(m_grid->viewport()->mapToGlobal(position.isNull() && current.isValid()?current.center():position));
}

bool ViewTab::eventFilter(QObject *object,QEvent *event) {
    if(object==m_grid && event->type()==QEvent::KeyPress) {
        const auto *key=static_cast<QKeyEvent *>(event);const auto text=key->text();
        const bool types=!text.isEmpty() && text[0].isPrint() && !(key->modifiers()&(Qt::ControlModifier|Qt::AltModifier|Qt::MetaModifier));
        const bool command=key->matches(QKeySequence::Paste) || key->matches(QKeySequence::Cut) || key->matches(QKeySequence::Undo) || key->matches(QKeySequence::Redo) || key->matches(QKeySequence::Delete)
            || key->key()==Qt::Key_Backspace || key->key()==Qt::Key_F2 || (key->modifiers()==Qt::ControlModifier && (key->key()==Qt::Key_D || key->key()==Qt::Key_R))
            || ExcelKeys::matches(key,ExcelKeys::Command::InsertTable) || ExcelKeys::matches(key,ExcelKeys::Command::Redo);
        // The shortcuts of the sheet commands are off while a view is shown, so their keys arrive here.
        if(types || command){say(tr("A view is read-only. Change the data on the sheet or in the table that it reads."));return true;}
        if(key->key()==Qt::Key_Return || key->key()==Qt::Key_Enter){m_grid->setCurrentIndex(m_rows->index(qMin(m_grid->currentIndex().row()+1,m_rows->rowCount()-1),m_grid->currentIndex().column()));return true;}
    }
    if(object==m_grid && event->type()==QEvent::Resize)m_visible->start();
    return QWidget::eventFilter(object,event);
}

// ---- State --------------------------------------------------------------------------------------

void ViewTab::say(const QString &text){m_said=text;updateStatus();}

void ViewTab::updateActions() {
    const bool rows=!m_job.isEmpty() && m_pages->currentWidget()==m_grid,cell=rows && m_grid->currentIndex().isValid();
    const bool repair=m_message->property("repair").toBool(),again=m_message->property("again").toBool();
    m_refresh->setEnabled(rows || (!m_gone && m_attention.isEmpty() && again));m_refresh->setText(rows?tr("Refresh"):tr("Try again"));
    for(auto *action:{m_ascending,m_descending})action->setEnabled(cell);
    m_sortButton->setEnabled(cell);m_unsorted->setEnabled(rows && !m_sort.isEmpty());m_copy->setEnabled(cell);m_export->setEnabled(rows);
    m_chart->setEnabled(rows && !m_info["readonly"].toBool());m_chart->setToolTip(m_info["readonly"].toBool()?tr("This workbook is open read-only"):tr("Put a chart of this view on a sheet"));
    m_edit->setEnabled(!m_gone);m_repair->setEnabled(repair && !rows);fitCommands();
    updateStatus();
}

void ViewTab::updateStatus() {
    QStringList text;
    if(!m_reading.isEmpty())text.append(m_reading=="waiting"?tr("Waiting until another view has been read…"):tr("Reading the view…"));
    if(m_pages->currentWidget()==m_grid) {
        const int rows=m_rows->rowCount();text.append(rows==1?tr("1 row."):tr("%L1 rows.").arg(rows));
        if((m_checking && m_stale) || m_freshness=="checking")text.append(tr("Checking whether they are current…"));
        QStringList skipped;for(const auto &value:std::as_const(m_errors))if(value.toObject()["count"].toInt()>0)skipped.append(QStringLiteral("%1: %L2").arg(value.toObject()["name"].toString()).arg(value.toObject()["count"].toInt()));
        if(!skipped.isEmpty())text.append(tr("Cells with errors read as empty: %1.").arg(skipped.join(QStringLiteral(", "))));
        text.append(tr("Read-only."));
    }
    if(!m_said.isEmpty())text.append(m_said);
    m_status->setText(text.join(' '));m_status->setAccessibleDescription(text.join(' '));m_status->setVisible(!text.isEmpty());
}
