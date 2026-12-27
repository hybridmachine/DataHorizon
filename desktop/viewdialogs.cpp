// SPDX-License-Identifier: GPL-3.0-only
#include "viewdialogs.h"
#include "sqlhighlighter.h"
#include <QAbstractItemView>
#include <QAccessible>
#include <QApplication>
#include <QCheckBox>
#include <QDialogButtonBox>
#include <QFontDatabase>
#include <QFormLayout>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QMetaMethod>
#include <QPushButton>
#include <QScrollArea>
#include <QShortcut>
#include <QSplitter>
#include <QTimer>
#include <QTreeWidget>
#include <QVBoxLayout>

namespace ViewText {
QString charts(const QJsonArray &charts) {
    QStringList names;for(const auto &value:charts)names.append(QObject::tr("%1 on %2").arg(value.toObject()["name"].toString(),value.toObject()["sheet"].toString()));
    return list(names,5);
}
QString breakable(const QString &text) {
    QString result;int run=0;
    for(const QChar c:text) {
        run=c.isSpace()?0:run+1;
        result+=c;
        // A break point after an underscore reads best. Without one, a very long run breaks anywhere.
        if((run>12 && c=='_') || run>=24){if(!c.isHighSurrogate()){result+=QChar(0x200B);run=0;}}
    }
    return result;
}
QString viewCount(int count) {
    return count==1?QObject::tr("1 view"):QObject::tr("%1 views").arg(count);
}
QString list(const QStringList &names,int limit) {
    if(names.size()<=limit)return names.join(QStringLiteral(", "));
    return QObject::tr("%1 and %2 more").arg(names.mid(0,limit).join(QStringLiteral(", "))).arg(names.size()-limit);
}
QString editPhrase(const QJsonObject &operation) {
    const auto action=operation["action"].toString();
    const bool one=operation["count"].toInt(1)==1;
    if(action=="columns_delete")return one?QObject::tr("Deleting the column"):QObject::tr("Deleting the columns");
    if(action=="columns_insert")return one?QObject::tr("Inserting the column"):QObject::tr("Inserting the columns");
    if(action=="rows_delete")return one?QObject::tr("Deleting the row"):QObject::tr("Deleting the rows");
    if(action=="rows_insert")return one?QObject::tr("Inserting the row"):QObject::tr("Inserting the rows");
    static const QHash<QString,const char *> phrases{
        {"sheet_delete",QT_TRANSLATE_NOOP("QObject","Deleting the sheet")},{"sheet_rename",QT_TRANSLATE_NOOP("QObject","Renaming the sheet")},
        {"sheet_table_save",QT_TRANSLATE_NOOP("QObject","Changing the table")},{"sheet_table_delete",QT_TRANSLATE_NOOP("QObject","Removing the table")},
        {"name_save",QT_TRANSLATE_NOOP("QObject","Changing the name")},{"name_delete",QT_TRANSLATE_NOOP("QObject","Deleting the name")},
        {"table_schema",QT_TRANSLATE_NOOP("QObject","Changing the columns of the table")},{"table_drop",QT_TRANSLATE_NOOP("QObject","Dropping the table")},
        {"source_save",QT_TRANSLATE_NOOP("QObject","Changing the source")},{"source_delete",QT_TRANSLATE_NOOP("QObject","Removing the source")},
        {"view_save",QT_TRANSLATE_NOOP("QObject","Changing the view")},{"view_delete",QT_TRANSLATE_NOOP("QObject","Deleting the view")},
        {"view_restore",QT_TRANSLATE_NOOP("QObject","Restoring the definition")},{"undo",QT_TRANSLATE_NOOP("QObject","Undo")},
        {"redo",QT_TRANSLATE_NOOP("QObject","Redo")},{"paste",QT_TRANSLATE_NOOP("QObject","Pasting the cells")},{"move",QT_TRANSLATE_NOOP("QObject","Moving the cells")},
        {"fill",QT_TRANSLATE_NOOP("QObject","Filling the cells")},{"replace_all",QT_TRANSLATE_NOOP("QObject","Replacing the text")},
        {"macro_run",QT_TRANSLATE_NOOP("QObject","Running the macro")},{"operation_job",QT_TRANSLATE_NOOP("QObject","The next batch of the job")}};
    if(const auto found=phrases.constFind(action);found!=phrases.cend())return QObject::tr(found.value());
    return QObject::tr("This edit");
}
QString saveNote(const QJsonObject &info) {
    QStringList notes;if(info["undo"].isString() || info["redo"].isString())notes.append(QObject::tr("Saving a view clears Undo history."));
    if(info["format_version"].toInt(18)<18)notes.append(QObject::tr("The first view changes the format of the workbook. Earlier versions of DataHorizon cannot open it afterwards."));
    return notes.join(' ');
}
QString freeName(QString base,const QJsonObject &catalog) {
    QStringList taken;for(const char *list:{"tables","sources","views","indexes"})for(const auto &value:catalog[QLatin1String(list)].toArray())taken.append(value.toObject()["name"].toString().toLower());
    static const QRegularExpression other("[^A-Za-z0-9_]");base.remove(other);
    if(base.isEmpty() || !base.at(0).isLetter())base="View"+base;
    auto name=base.left(60);for(int i=1;taken.contains(name.toLower()) || name=="View";++i)name=base.left(60)+QString::number(i);
    return name;
}
QLabel *plainLabel(const QString &name,const QString &text) {
    auto *label=new QLabel(text);label->setObjectName(name);label->setTextFormat(Qt::PlainText);label->setWordWrap(true);
    label->setTextInteractionFlags(Qt::TextSelectableByMouse);return label;
}
void setText(QLabel *label,const QString &text) {
    const bool changed=label->accessibleName()!=text;label->setText(breakable(text));label->setAccessibleName(text);
    if(changed && QAccessible::isActive()){QAccessibleEvent event(label,QAccessible::NameChanged);QAccessible::updateAccessibility(&event);}
}
QColor tone(const QWidget *widget,bool done) {
    const bool dark=widget->palette().color(QPalette::Window).lightness()<128;
    return done?QColor(dark?"#5EEAD4":"#0F766E"):QColor(dark?"#FCD34D":"#92400E");
}
void setColor(QLabel *label,const QColor &color) {
    // On a list background Qt draws labels in the Text colour.
    auto palette=label->palette();palette.setColor(QPalette::WindowText,color);palette.setColor(QPalette::Text,color);label->setPalette(palette);
}
}

void activateOnReturn(QAbstractItemView *view) {
    class Filter : public QObject {
    public:
        explicit Filter(QAbstractItemView *view):QObject(view),m_view(view){}
        bool eventFilter(QObject *,QEvent *event) override {
            if(event->type()!=QEvent::KeyPress)return false;
            const auto *key=static_cast<QKeyEvent *>(event);
            if((key->key()!=Qt::Key_Return && key->key()!=Qt::Key_Enter) || key->modifiers()&(Qt::ControlModifier|Qt::AltModifier|Qt::MetaModifier))return false;
            const auto index=m_view->currentIndex();if(index.isValid() && index.flags()&Qt::ItemIsEnabled)emit m_view->activated(index);
            return true;
        }
    private:
        QAbstractItemView *m_view;
    };
    view->installEventFilter(new Filter(view));
}

namespace {
using ViewText::plainLabel;
using ViewText::setText;
/// The status is always a word. The colour only helps to find it.
void setTone(QLabel *label,const QString &status) {ViewText::setColor(label,ViewText::tone(label,status=="fixed" || status=="deleted"));}
QStringList texts(const QJsonArray &values) {
    QStringList result;for(const auto &value:values)result.append(value.isObject()?value.toObject()["name"].toString():value.toString());return result;
}
QString sentence(QString text) {
    if(!text.isEmpty() && !text.endsWith('.') && !text.endsWith('?') && !text.endsWith('!') && !text.endsWith(QChar(0x2026)))text+='.';
    return text;
}
QString columnWord(int count){return count==1?QObject::tr("Remove column"):QObject::tr("Remove columns");}
}

// ---- The SQL of one view ------------------------------------------------------------------------

ViewSqlDialog::ViewSqlDialog(const QString &view,const QString &problem,const QString &sql,const QJsonArray &shapes,QWidget *parent):QDialog(parent) {
    setObjectName("viewSqlDialog");setWindowTitle(tr("Edit view %1").arg(view));resize(860,520);
    auto *layout=new QVBoxLayout(this);
    auto *about=plainLabel("viewSqlProblem");about->setVisible(!problem.isEmpty());setText(about,tr("Problem: %1").arg(sentence(problem)));layout->addWidget(about);
    auto *splitter=new QSplitter;splitter->setChildrenCollapsible(false);layout->addWidget(splitter,1);
    m_shapes=new QTreeWidget;m_shapes->setObjectName("viewSqlColumns");m_shapes->setHeaderLabel(tr("Columns after the change"));
    m_shapes->setAccessibleName(tr("Tables, sources and views with their columns after the change"));
    m_shapes->setToolTip(tr("Double-click a name, or press Enter on it, to insert it."));m_shapes->setTextElideMode(Qt::ElideMiddle);splitter->addWidget(m_shapes);
    const auto quoted=[](QString name){return '"'+name.replace('"',"\"\"")+'"';};
    for(const auto &value:shapes) {
        const auto shape=value.toObject();const auto name=shape["name"].toString(),note=shape["note"].toString();
        auto *node=new QTreeWidgetItem(m_shapes,{note.isEmpty()?name:tr("%1 (%2)").arg(name,note)});node->setToolTip(0,node->text(0));
        if(!shape["gone"].toBool())node->setData(0,Qt::UserRole,quoted(name));
        const auto moved=texts(shape["moved"].toArray());
        for(const auto &column:texts(shape["columns"].toArray())) {
            auto *child=new QTreeWidgetItem(node,{moved.contains(column)?tr("%1 (another column now)").arg(column):column});child->setData(0,Qt::UserRole,quoted(column));child->setToolTip(0,child->text(0));
        }
        node->setExpanded(shape["changed"].toBool());
    }
    activateOnReturn(m_shapes);connect(m_shapes,&QTreeWidget::itemActivated,this,[this](QTreeWidgetItem *item){
        const auto name=item->data(0,Qt::UserRole).toString();if(!name.isEmpty())m_sql->insertPlainText(name);});
    m_sql=new QPlainTextEdit(sql);m_sql->setObjectName("viewSqlText");m_sql->setAccessibleName(tr("SQL of view %1").arg(view));m_sql->setTabChangesFocus(true);
    m_sql->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));m_sql->setStyleSheet(sqlEditorStyle("QPlainTextEdit"));
    new SqlSyntaxHighlighter(m_sql->document());splitter->addWidget(m_sql);splitter->setSizes({260,600});splitter->setStretchFactor(1,1);
    m_status=plainLabel("viewSqlStatus");
    const auto hint=tr("Use only the columns listed on the left. The SQL is checked before it is used, and nothing is saved yet.");
    setText(m_status,hint);layout->addWidget(m_status);
    auto *buttons=new QDialogButtonBox;
    m_replace=buttons->addButton(tr("Use suggested SQL"),QDialogButtonBox::ActionRole);m_replace->setObjectName("viewSqlReplacement");m_replace->hide();
    buttons->addButton(QDialogButtonBox::Cancel)->setObjectName("cancelViewSql");
    m_use=buttons->addButton(tr("Use this SQL"),QDialogButtonBox::AcceptRole);m_use->setObjectName("useViewSql");m_use->setDefault(true);layout->addWidget(buttons);
    m_use->setToolTip(tr("Check the SQL and use it for this view (%1)").arg(QKeySequence(Qt::CTRL|Qt::Key_Return).toString(QKeySequence::NativeText)));
    connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
    connect(m_use,&QPushButton::clicked,this,&ViewSqlDialog::submit);
    connect(m_replace,&QPushButton::clicked,this,[this]{m_sql->setPlainText(m_replacement);m_replace->hide();m_sql->setFocus();});
    auto *key=new QShortcut(QKeySequence(Qt::CTRL|Qt::Key_Return),this);connect(key,&QShortcut::activated,m_use,&QPushButton::click);
    // Colouring the text also counts as a change of the document, so compare the text itself.
    connect(m_sql,&QPlainTextEdit::textChanged,this,[this,hint,before=sql]()mutable{if(m_sql->toPlainText()==before)return;before=m_sql->toPlainText();setText(m_status,hint);m_use->setEnabled(!m_sql->toPlainText().trimmed().isEmpty());});
    m_sql->setFocus();
}
QString ViewSqlDialog::sql() const{return m_sql->toPlainText();}
void ViewSqlDialog::submit() {
    m_use->setEnabled(false);m_sql->setReadOnly(true);setText(m_status,tr("Checking the SQL…"));emit submitRequested(sql());
}
void ViewSqlDialog::failed(const QJsonObject &error,const QString &message) {
    m_use->setEnabled(true);m_sql->setReadOnly(false);
    const auto text=error["message"].toString(message);setText(m_status,tr("This SQL does not work: %1").arg(sentence(text)));
    m_replacement=error["replacement"].toString();m_replace->setVisible(!m_replacement.isEmpty());
    if(error["position"].isDouble())showSqlPosition(m_sql,error["position"].toInt());else m_sql->setFocus();
}

// ---- The prompt ---------------------------------------------------------------------------------

ViewReviewDialog::ViewReviewDialog(RestClient *client,const QString &base,const QJsonObject &operation,const QJsonObject &catalog,QWidget *parent)
    :QDialog(parent),m_client(client),m_base(base),m_operation(operation),m_catalog(catalog) {
    setObjectName("viewReviewDialog");setWindowTitle(tr("Fix the affected views"));resize(880,480);setMinimumSize(560,320);
    auto *layout=new QVBoxLayout(this);
    m_headline=plainLabel("viewReviewHeadline");auto strong=m_headline->font();strong.setBold(true);strong.setPointSizeF(strong.pointSizeF()*1.15);m_headline->setFont(strong);layout->addWidget(m_headline);
    m_summary=plainLabel("viewReviewSummary");layout->addWidget(m_summary);
    m_notice=plainLabel("viewReviewNotice");auto heavy=font();heavy.setBold(true);m_notice->setFont(heavy);m_notice->hide();layout->addWidget(m_notice);
    const auto addBulk=[&](const char *action,const QString &name,const char *button) {
        Bulk bulk{action,new QWidget,plainLabel(name+"Hint"),new QPushButton};bulk.line->setObjectName(name);
        auto *line=new QHBoxLayout(bulk.line);line->setContentsMargins(0,0,0,0);line->setSpacing(12);line->addWidget(bulk.hint,1);
        bulk.all->setObjectName(button);bulk.all->setAutoDefault(true);line->addWidget(bulk.all,0,Qt::AlignTop);
        connect(bulk.all,&QPushButton::clicked,this,[this,action]{m_fixing=action;fixAll();});bulk.line->hide();layout->addWidget(bulk.line);m_bulk.append(bulk);
    };
    addBulk("match_names","viewReviewMatch","matchAllByName");addBulk("follow_renames","viewReviewRenamed","followAllRenames");
    m_scroll=new QScrollArea;m_scroll->setObjectName("viewReviewList");m_scroll->setWidgetResizable(true);m_scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_scroll->setAccessibleName(tr("Affected views, in the order in which they are fixed"));m_scroll->setFocusPolicy(Qt::NoFocus);
    auto *content=new QWidget;content->setObjectName("viewReviewContent");content->setBackgroundRole(QPalette::Base);content->setAutoFillBackground(true);
    m_grid=new QGridLayout(content);m_grid->setContentsMargins(10,8,10,8);m_grid->setHorizontalSpacing(16);m_grid->setVerticalSpacing(8);
    m_grid->setColumnStretch(0,3);m_grid->setColumnStretch(2,5);
    int column=0;for(const auto &title:{tr("View"),tr("Status"),tr("Problem"),tr("Fix")}){auto *label=new QLabel(title);label->setFont(heavy);m_grid->addWidget(label,0,column++,Qt::AlignTop|Qt::AlignLeft);}
    m_scroll->setWidget(content);layout->addWidget(m_scroll,1);
    m_followed=plainLabel("viewReviewFollowed");m_followed->hide();layout->addWidget(m_followed);
    m_status=plainLabel("viewReviewStatus");layout->addWidget(m_status);
    auto *buttons=new QDialogButtonBox;
    m_retry=buttons->addButton(tr("Check again"),QDialogButtonBox::ActionRole);m_retry->setObjectName("checkViewsAgain");m_retry->hide();
    m_cancel=buttons->addButton(QDialogButtonBox::Cancel);m_cancel->setObjectName("cancelViewReview");
    m_save=buttons->addButton(tr("Save changes"),QDialogButtonBox::AcceptRole);m_save->setObjectName("saveViewReview");m_save->setEnabled(false);layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::accepted,this,&QDialog::accept);connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
    connect(m_retry,&QPushButton::clicked,this,[this]{check();});
    // An answer that arrives after the user closed the prompt must not fix or open anything.
    connect(this,&QDialog::finished,this,[this]{++m_serial;m_checking=false;m_fixing.clear();});
}

QJsonArray ViewReviewDialog::fixes() const {
    QJsonArray result;for(const auto &fix:m_fixes)result.append(fix);return result;
}

QJsonObject ViewReviewDialog::work() const {
    QJsonObject drafts;for(auto it=m_drafts.begin();it!=m_drafts.end();++it)drafts[it.key()]=it.value();
    if(m_editor && m_editor->sql()!=m_editor->property("before").toString())drafts[m_editor->property("view").toString()]=m_editor->sql();
    if(m_fixes.isEmpty() && drafts.isEmpty())return {};
    return {{"fixes",fixes()},{"drafts",drafts}};
}

void ViewReviewDialog::setReview(const QJsonObject &review) {
    m_digest=review["digest"].toString();++m_serial;m_checking=false;m_fixing.clear();m_answered.clear();m_error.clear();
    if(m_editor)m_editor->failed({},tr("The views changed. Check the SQL again"));
    const bool again=review["stale"].toBool() || m_expired;m_expired=false;
    m_notice->setVisible(again);
    if(again)setText(m_notice,m_fixes.isEmpty()?tr("The list was read again."):tr("The views were read again since you chose these fixes. Look at them once more before you save."));
    present(review);
    for(auto it=m_fixes.begin();it!=m_fixes.end();)it=m_items.contains(it.key())?std::next(it):m_fixes.erase(it);
    if(!m_fixes.isEmpty())check();
    else focusNext();
}

void ViewReviewDialog::suggest(const QJsonObject &work) {
    const auto drafts=work["drafts"].toObject();bool typed=false;
    for(auto it=drafts.begin();it!=drafts.end();++it)if(m_items.contains(it.key()) && !m_drafts.contains(it.key())){m_drafts[it.key()]=it.value().toString();typed=true;}
    for(const auto &value:work["fixes"].toArray()) {
        const auto fix=value.toObject();const auto id=fix["view"].toString(fix["source"].toString());
        if(m_items.contains(id) && !m_fixes.contains(id))m_fixes[id]=fix;
    }
    if(m_fixes.isEmpty() && !typed)return;
    QStringList notes;if(!m_fixes.isEmpty())notes.append(tr("The fixes from your last attempt are filled in. Look at them before you save."));
    if(typed)notes.append(tr("The SQL that you typed is still there. Choose Edit view to go on with it."));
    m_notice->show();setText(m_notice,notes.join(' '));if(!m_fixes.isEmpty())check();
}

void ViewReviewDialog::refused(const QString &reason) {
    ++m_serial;m_checking=false;m_fixing.clear();m_error=reason;updateState();(m_retry->isHidden()?m_cancel:m_retry)->setFocus(Qt::OtherFocusReason);
}

// The open views that can have this fix. One that got it and still has a problem needs another fix.
QStringList ViewReviewDialog::fixable(const QString &action) const {
    QStringList result;
    for(const auto &id:m_order)if(m_items[id]["status"]=="needs_fix" && m_items[id]["fixes"].toArray().contains(action) && m_fixes.value(id)["action"]!=action)result.append(id);
    return result;
}
bool ViewReviewDialog::fixAll() {
    const auto views=m_fixing.isEmpty()?QStringList():fixable(m_fixing);
    if(views.isEmpty()){m_fixing.clear();return false;}
    for(const auto &id:views)m_fixes[id]={{"view",id},{"action",m_fixing}};
    check();return true;
}

// Which column has the place of which, for a source where every column has a new name. Only those that views use matter.
QString ViewReviewDialog::renames() const {
    QStringList used,result;int more=0;for(const auto &item:m_items)used+=texts(item["lost_columns"].toArray());
    for(const auto &value:m_review["changes"].toArray())for(const auto &pair:value.toObject()["replaced"].toArray()) {
        if(!used.contains(pair.toObject()["before"].toString()))continue;
        if(result.size()==8){++more;continue;}
        result.append(tr("%1 becomes %2").arg(pair.toObject()["before"].toString().left(40),pair.toObject()["after"].toString().left(40)));
    }
    if(more)result.append(tr("and %1 more").arg(more));
    return result.join(", ");
}

void ViewReviewDialog::check(const std::function<void(const QJsonObject &,const QString &)> &done,const QString &id,const QJsonObject &fix) {
    auto wanted=m_fixes;if(!id.isEmpty())wanted[id]=fix;
    QJsonArray list;for(const auto &entry:wanted)list.append(entry);
    const auto serial=++m_serial;m_checking=true;m_error.clear();updateState();
    m_client->requestFor(this,m_base+"/views/review",{{"digest",m_digest},{"fixes",list}},[this,serial,done,id,wanted](QJsonObject result,QString error){
        if(serial!=m_serial)return;
        m_checking=false;
        if(!error.isEmpty()) {
            if(result["code"]=="STALE_REVIEW" && !m_expired) {
                // Another service process, or many reviews later. The edit has to be asked about again.
                m_expired=true;if(!id.isEmpty())m_drafts[id]=wanted[id]["sql"].toString();
                updateState();emit reviewExpired();return;
            }
            m_fixing.clear();m_error=error;updateState();if(done)done(result,error);return;
        }
        m_expired=false;
        QJsonObject item;for(const auto &entry:result["views"].toArray())if(entry.toObject()["view"].toString()==id)item=entry.toObject();
        // SQL that does not work stays in its editor. It is not a chosen fix.
        if(done && item.contains("error")){updateState();done(item["error"].toObject(),item["error"].toObject()["message"].toString());return;}
        m_fixes=m_answered=wanted;present(result);if(done)done(item,{});
        if(!fixAll())focusNext();
    });
}

void ViewReviewDialog::choose(const QString &id,const QJsonObject &fix) {
    if(fix.isEmpty())m_fixes.remove(id);else m_fixes[id]=fix;
    check();
}

ViewReviewDialog::Row &ViewReviewDialog::row(const QString &id) {
    if(auto found=m_rows.find(id);found!=m_rows.end())return found.value();
    Row row;row.name=plainLabel("viewReviewName");auto strong=font();strong.setBold(true);row.name->setFont(strong);
    row.status=plainLabel("viewReviewState");row.status->setWordWrap(false);row.problem=plainLabel("viewReviewProblem");
    row.buttons=new QWidget;row.buttons->setProperty("viewId",id);auto *line=new QHBoxLayout(row.buttons);line->setContentsMargins(0,0,0,0);line->setSpacing(6);
    row.edit=new QPushButton(tr("Edit view…"));row.edit->setObjectName("editAffectedView");
    row.follow=new QPushButton(tr("Follow new names"));row.follow->setObjectName("followRenames");
    row.remove=new QPushButton;row.remove->setObjectName("quickFixView");
    row.undo=new QPushButton(tr("Undo fix"));row.undo->setObjectName("undoViewFix");
    for(auto *button:{row.edit,row.follow,row.remove,row.undo}){button->setAutoDefault(true);line->addWidget(button);}
    line->addStretch(1);
    auto *rule=new QFrame;rule->setFrameShape(QFrame::HLine);rule->setFrameShadow(QFrame::Plain);
    auto shade=rule->palette();const QColor quiet(palette().color(QPalette::Window).lightness()<128?"#4B5563":"#D1D5DB");shade.setColor(QPalette::WindowText,quiet);shade.setColor(QPalette::Text,quiet);rule->setPalette(shade);row.line=rule;
    connect(row.edit,&QPushButton::clicked,this,[this,id]{edit(id);});
    connect(row.undo,&QPushButton::clicked,this,[this,id]{choose(id,{});});
    connect(row.follow,&QPushButton::clicked,this,[this,id]{choose(id,{{"view",id},{"action","follow_renames"}});});
    connect(row.remove,&QPushButton::clicked,this,[this,id]{
        const auto action=m_rows[id].remove->property("fix").toString();
        choose(id,{{action=="leave_out"?"source":"view",id},{"action",action}});
    });
    return m_rows.insert(id,row).value();
}

void ViewReviewDialog::present(const QJsonObject &review) {
    m_review=review;m_items.clear();m_order.clear();QStringList followed;int affected=0;
    // One answer leaves out every column of a source that does not fit, so a source has one row.
    for(const auto &value:review["sources"].toArray()) {
        const auto entry=value.toObject();const auto id=entry["source"].toString();
        if(!m_items.contains(id)){m_order.append(id);m_items[id]=entry;m_items[id]["columns"]=QJsonArray();m_items[id]["problems"]=QJsonArray();}
        for(const auto &[list,field]:{std::pair{"columns","column"},std::pair{"problems","problem"}}) {
            auto all=m_items[id][QLatin1String(list)].toArray();all.append(entry[QLatin1String(field)]);m_items[id][QLatin1String(list)]=all;
        }
    }
    for(const auto &value:review["views"].toArray()) {
        const auto item=value.toObject();const auto status=item["status"].toString();
        if(status=="updated" || status=="healed"){followed.append(item["name"].toString());continue;}
        ++affected;const auto id=item["view"].toString();m_order.append(id);m_items[id]=item;
    }
    const auto phrase=ViewText::editPhrase(m_operation);
    setText(m_headline,affected?tr("%1 affects %2").arg(phrase,ViewText::viewCount(affected)):tr("%1 needs your decision").arg(phrase));
    setText(m_summary,sentence(review["summary"].toString().section(". This affects",0,0)));
    m_followed->setVisible(!followed.isEmpty());
    setText(m_followed,tr("DataHorizon updates these views for you: %1.").arg(ViewText::list(followed)));
    setUpdatesEnabled(false);
    for(auto it=m_rows.begin();it!=m_rows.end();) {
        if(m_items.contains(it.key())){++it;continue;}
        for(QWidget *widget:{static_cast<QWidget *>(it->name),static_cast<QWidget *>(it->status),static_cast<QWidget *>(it->problem),it->buttons,it->line}){m_grid->removeWidget(widget);widget->hide();widget->deleteLater();}
        it=m_rows.erase(it);
    }
    int line=1;QWidget *previous=nullptr;
    for(const auto &bulk:std::as_const(m_bulk)) {
        const bool match=qstrcmp(bulk.action,"match_names")==0;const auto views=fixable(bulk.action);
        bulk.line->setVisible(!views.isEmpty());bulk.all->setVisible(views.size()>1);
        bulk.all->setText(match?tr("Match all %1 by name").arg(views.size()):tr("Follow new names in all %1").arg(views.size()));
        setText(bulk.hint,match?tr("Match by name keeps the SQL of a view. The view then reads the columns that have its names now. After you paste a newer export, this is usually what you want.")
            :tr("Did you only rename the columns? Then choose Follow new names, and the views go on with the same columns: %1. Do not choose it when this is another table.").arg(renames()));
        bulk.all->setAccessibleDescription(bulk.hint->accessibleName());if(previous)setTabOrder(previous,bulk.all);previous=bulk.all;
    }
    for(const auto &id:std::as_const(m_order)) {
        showRow(id,m_items[id],m_items[id].contains("source"));
        auto &entry=m_rows[id];
        m_grid->addWidget(entry.line,line++,0,1,4);
        m_grid->addWidget(entry.name,line,0,Qt::AlignTop);m_grid->addWidget(entry.status,line,1,Qt::AlignTop|Qt::AlignLeft);
        m_grid->addWidget(entry.problem,line,2,Qt::AlignTop);m_grid->addWidget(entry.buttons,line++,3,Qt::AlignTop);
        for(QWidget *button:{entry.edit,entry.follow,entry.remove,entry.undo}){if(previous)setTabOrder(previous,button);previous=button;}
    }
    // The space below the last row is for no row. Giving a row a stretch also creates it, so count them first.
    for(int spare=0,rows=m_grid->rowCount();spare<rows;++spare)m_grid->setRowStretch(spare,0);
    m_grid->setRowStretch(line,1);
    if(previous){setTabOrder(previous,m_retry);setTabOrder(m_retry,m_cancel);setTabOrder(m_cancel,m_save);}
    setUpdatesEnabled(true);updateState();
}

void ViewReviewDialog::showRow(const QString &id,const QJsonObject &item,bool source) {
    auto &entry=row(id);const auto status=item["status"].toString();const auto name=item["name"].toString();
    if(status=="needs_fix")m_asked[id]=item;
    const auto asked=m_asked.value(id,item);const auto lost=texts(asked["lost_columns"].toArray());
    const auto fix=m_fixes.value(id)["action"].toString();
    setText(entry.name,source?tr("%1 (sheet)").arg(name):name);
    const QHash<QString,QString> words{{"needs_fix",tr("Needs a fix")},{"waiting",tr("Waiting")},{"fixed",tr("Fixed")},{"deleted",tr("Will be deleted")}};
    entry.status->setText(words.value(status,status));setTone(entry.status,status);
    QStringList text;
    if(source) {
        const auto problems=texts(item["problems"].toArray());
        if(status=="fixed")text.append(tr("Left out of %1: %2. The cells stay in the sheet.").arg(name,ViewText::list(texts(item["columns"].toArray()),3)));
        else {for(const auto &problem:problems.mid(0,3))text.append(sentence(problem));if(problems.size()>3)text.append(tr("The same applies to %1 more columns.").arg(problems.size()-3));}
    }else if(status=="fixed") {
        text.append(fix=="remove_column"?tr("The view no longer shows %1.").arg(ViewText::list(lost,5))
            :fix=="follow_renames"?tr("The view uses the new names of its columns.")
            :fix=="match_names"?item["sql"]==asked["sql"]?tr("Matched by name. Its SQL stays the same."):tr("Matched by name."):tr("The view uses your new SQL."));
        for(const auto &warning:texts(item["warnings"].toArray()))text.append(tr("Warning: %1").arg(sentence(warning)));
    }else if(status=="deleted")text.append(tr("The view is deleted together with your change."));
    else {
        text.append(sentence(item["problem"].toString()));
        if(item.contains("error"))text.append(tr("The chosen fix does not work: %1").arg(sentence(item["error"].toObject()["message"].toString())));
    }
    if(const auto charts=ViewText::charts(item["charts"].toArray());!charts.isEmpty())text.append(tr("Charts that lose what they show: %1.").arg(charts));
    setText(entry.problem,text.join('\n'));
    // A view that waits offers nothing. Its fix comes after the one it reads.
    const auto offered=asked["fixes"].toArray();const bool done=status=="fixed" || status=="deleted";
    entry.edit->setVisible(!source && status!="waiting" && status!="deleted" && offered.contains("edit"));
    entry.follow->setVisible(!done && status!="waiting" && offered.contains("follow_renames"));
    entry.follow->setAccessibleName(tr("Follow new names in view %1").arg(name));
    entry.follow->setToolTip(tr("The columns were only renamed. Put the new names in the SQL."));
    const auto quick=source?QStringLiteral("leave_out"):offered.contains("match_names")?QStringLiteral("match_names"):offered.contains("remove_column")?QStringLiteral("remove_column"):offered.contains("delete")?QStringLiteral("delete"):QString();
    entry.remove->setProperty("fix",quick);entry.remove->setVisible(!quick.isEmpty() && !done && status!="waiting");
    entry.remove->setText(quick=="match_names"?tr("Match by name"):quick=="leave_out"?(item["columns"].toArray().size()==1?tr("Leave out column"):tr("Leave out columns")):quick=="delete"?tr("Delete view"):columnWord(int(lost.size())));
    entry.undo->setVisible(!fix.isEmpty());
    entry.edit->setAccessibleName(tr("Edit view %1").arg(name));
    entry.remove->setAccessibleName(quick=="match_names"?tr("Match by name in view %1").arg(name):quick=="delete"?tr("Delete view %1").arg(name):quick=="leave_out"?tr("Leave the column out of %1").arg(name):tr("Remove %1 from view %2").arg(ViewText::list(lost,5),name));
    entry.remove->setToolTip(quick=="remove_column"?tr("Take %1 out of the view. The rest of the view stays.").arg(ViewText::list(lost,5))
        :quick=="match_names"?tr("Keep the SQL. The view reads the columns that have its names now."):QString());
    entry.undo->setAccessibleName(tr("Undo the fix for %1").arg(name));
    for(auto *button:{entry.edit,entry.follow,entry.remove,entry.undo})button->setAccessibleDescription(entry.status->text()+". "+text.join(' '));
}

void ViewReviewDialog::updateState() {
    int open=0;for(const auto &item:std::as_const(m_items)){const auto status=item["status"].toString();open+=status!="fixed" && status!="deleted";}
    const bool complete=m_review["complete"].toBool() && !m_checking && m_error.isEmpty() && !m_expired;
    setText(m_status,!m_error.isEmpty()?tr("The fixes could not be used: %1 Nothing has changed.").arg(sentence(m_error))
        :m_checking || m_expired?tr("Checking the fixes…")
        :complete?tr("Every view is fixed. Save changes saves your edit and the fixes together.")
        :open==1?tr("1 of %1 still needs a fix. Nothing is saved until every one is fixed.").arg(m_items.size())
        :tr("%1 of %2 still need a fix. Nothing is saved until every one is fixed.").arg(open).arg(m_items.size()));
    m_retry->setVisible(!m_error.isEmpty());
    if(m_save->isEnabled()!=complete)m_save->setEnabled(complete);
    m_save->setDefault(complete);
}

// Keeps the keyboard where the next decision is: the next open view, or Save.
void ViewReviewDialog::focusNext() {
    if(m_editor)return;
    for(const auto &id:std::as_const(m_order))if(m_items[id]["status"]=="needs_fix") {
        // Matching by name is almost always the answer when it is offered.
        const auto &entry=m_rows[id];auto *button=entry.edit->isHidden() || (!entry.remove->isHidden() && entry.remove->property("fix")=="match_names")?entry.remove:entry.edit;
        button->setFocus(Qt::OtherFocusReason);
        QTimer::singleShot(0,button,[this,widget=entry.buttons]{m_scroll->ensureWidgetVisible(widget,0,24);});return;
    }
    if(m_save->isEnabled())m_save->setFocus(Qt::OtherFocusReason);else m_cancel->setFocus(Qt::OtherFocusReason);
}

QJsonArray ViewReviewDialog::shapes(const QString &except) const {
    QJsonArray first,rest;QHash<QString,QJsonObject> changed;
    for(const auto &value:m_review["changes"].toArray()) {
        const auto change=value.toObject();changed[change["id"].toString()]=change;
        const auto gone=change["unavailable"].toString();
        first.append(QJsonObject{{"name",change["new_name"].isString()?change["new_name"]:change["name"]},{"columns",gone.isEmpty()?change["columns"].toArray():QJsonArray()},{"moved",change["moved"]},
            {"note",gone.isEmpty()?QString():tr("no longer available")},{"gone",!gone.isEmpty()},{"changed",true}});
    }
    for(const char *kind:{"tables","sources","views"})for(const auto &value:m_catalog[QLatin1String(kind)].toArray()) {
        const auto entry=value.toObject();const auto id=entry["id"].toString();if(changed.contains(id) || id==except)continue;
        auto columns=entry["columns"].toArray();const auto item=m_items.value(id);
        if(item["status"]=="deleted")continue;
        if(item["status"]=="fixed")columns=item["columns"].toArray();
        auto names=QJsonArray::fromStringList(texts(columns));
        if(qstrcmp(kind,"sources")==0){names.prepend("_row");names.append("_errors");}else if(qstrcmp(kind,"tables")==0)names.prepend("_dh_row_id");
        rest.append(QJsonObject{{"name",entry["name"]},{"columns",names},{"note",item["status"]=="needs_fix" || item["status"]=="waiting"?tr("not fixed yet"):QString()}});
    }
    for(const auto &value:std::as_const(rest))first.append(value);
    return first;
}

void ViewReviewDialog::edit(const QString &id) {
    const auto item=m_items.value(id);
    if(m_drafts.contains(id)){openEditor(id,m_drafts[id]);return;}
    const auto chosen=m_fixes.value(id);
    if(chosen["action"]=="edit"){openEditor(id,chosen["sql"].toString());return;}
    if(item["sql"].isString()){openEditor(id,item["sql"].toString());return;}
    // A review with a lot of SQL leaves it out.
    const auto serial=m_serial;
    m_client->requestFor(this,m_base+"/views/read",{{"view",id},{"expected_state",m_operation["expected_state"]}},[this,id,serial](QJsonObject result,QString error){
        if(serial!=m_serial)return;
        if(!error.isEmpty()){m_error=error;updateState();return;}
        openEditor(id,result["view"].toObject()["sql"].toString());
    });
}

void ViewReviewDialog::openEditor(const QString &id,const QString &sql) {
    if(m_editor)return;
    const auto item=m_items.value(id);
    auto *editor=new ViewSqlDialog(item["name"].toString(),m_asked.value(id,item)["problem"].toString(),sql,shapes(id),this);
    m_editor=editor;editor->setProperty("view",id);editor->setProperty("before",sql);editor->setAttribute(Qt::WA_DeleteOnClose);editor->setWindowModality(Qt::WindowModal);
    connect(editor,&ViewSqlDialog::submitRequested,this,[this,id,editor](const QString &text){
        check([this,id,editor=QPointer<ViewSqlDialog>(editor)](const QJsonObject &detail,const QString &error){
            if(!editor)return;
            if(!error.isEmpty()){editor->failed(detail,error);return;}
            m_drafts.remove(id);editor->accept();
        },id,{{"view",id},{"action","edit"},{"sql",text}});
    });
    connect(editor,&QDialog::finished,this,[this,id,sql,editor](int result){
        // Closing the editor does not lose what was typed.
        if(result!=QDialog::Accepted && editor->sql()!=sql)m_drafts[id]=editor->sql();
        m_editor=nullptr;
        if(result!=QDialog::Accepted && m_checking) {
            // The answer to a check of that SQL must not use it any more. An earlier check that it replaced has to run again.
            ++m_serial;m_checking=false;if(m_fixes!=m_answered)check();else updateState();
        }
        activateWindow();focusNext();
        if(result!=QDialog::Accepted && m_rows.contains(id))m_rows[id].edit->setFocus(Qt::OtherFocusReason);
    });
    editor->open();editor->activateWindow();
}

// ---- Saving a view ------------------------------------------------------------------------------

SaveViewDialog::SaveViewDialog(RestClient *client,const QString &base,const QString &state,const ViewDraft &draft,QWidget *parent)
    :QDialog(parent),m_client(client),m_base(base),m_state(state),m_draft(draft) {
    setObjectName("saveViewDialog");
    resize(620,draft.rename?200:460);
    auto *layout=new QVBoxLayout(this);
    if(!draft.rename) {
        auto *about=plainLabel("saveViewAbout",tr("A view is a saved query that always reads the current data. Other programs that open this file can read it by name."));layout->addWidget(about);
    }
    auto *form=new QFormLayout;layout->addLayout(form);
    m_name=new QLineEdit(draft.name);m_name->setObjectName("viewName");m_name->setMaxLength(64);m_name->selectAll();form->addRow(tr("Name in SQL"),m_name);
    m_convert=new QCheckBox;m_convert->setObjectName("convertSavedQuery");
    m_convert->setToolTip(tr("Delete the saved query once the view is saved. Charts that read it then read the view."));layout->addWidget(m_convert);
    m_result=plainLabel("saveViewResult");m_result->setAlignment(Qt::AlignTop|Qt::AlignLeft);
    auto *scroll=new QScrollArea;scroll->setObjectName("saveViewDetails");scroll->setWidgetResizable(true);scroll->setFrameShape(QFrame::NoFrame);scroll->setFocusPolicy(Qt::NoFocus);
    scroll->viewport()->setAutoFillBackground(false);scroll->setWidget(m_result);m_result->setAutoFillBackground(false);layout->addWidget(scroll,2);
    m_sqlLabel=new QLabel(tr("SQL that is saved"));m_sql=new QPlainTextEdit;m_sql->setObjectName("savedViewSql");m_sql->setReadOnly(true);m_sql->setTabChangesFocus(true);m_sql->setAccessibleName(tr("SQL that is saved"));
    m_sql->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));m_sql->setStyleSheet(sqlEditorStyle("QPlainTextEdit"));new SqlSyntaxHighlighter(m_sql->document());m_sqlLabel->setBuddy(m_sql);
    layout->addWidget(m_sqlLabel);layout->addWidget(m_sql,2);m_sqlLabel->setVisible(!draft.rename);m_sql->setVisible(!draft.rename);
    m_note=plainLabel("saveViewNote");layout->addWidget(m_note);describe();
    auto *buttons=new QDialogButtonBox;
    m_show=buttons->addButton(tr("Show in SQL"),QDialogButtonBox::ActionRole);m_show->setObjectName("showViewProblem");m_show->hide();
    m_use=buttons->addButton(tr("Use suggested SQL"),QDialogButtonBox::ActionRole);m_use->setObjectName("useSuggestedSql");m_use->hide();
    buttons->addButton(QDialogButtonBox::Cancel)->setObjectName("cancelSaveView");
    m_save=buttons->addButton(draft.rename?tr("Rename view"):tr("Save view"),QDialogButtonBox::AcceptRole);m_save->setObjectName("confirmSaveView");m_save->setDefault(true);m_save->setEnabled(false);layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::accepted,this,&QDialog::accept);connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
    connect(m_show,&QPushButton::clicked,this,[this]{m_goTo=m_position;reject();});connect(m_use,&QPushButton::clicked,this,[this]{m_useReplacement=true;reject();});
    m_timer=new QTimer(this);m_timer->setSingleShot(true);m_timer->setInterval(200);connect(m_timer,&QTimer::timeout,this,&SaveViewDialog::check);
    const auto changed=[this]{++m_serial;m_save->setEnabled(false);m_timer->start();};
    connect(m_name,&QLineEdit::textChanged,this,changed);connect(m_convert,&QCheckBox::toggled,this,changed);
    m_name->setFocus();check();
}

QJsonObject SaveViewDialog::definition() const {
    QJsonObject result{{"name",m_name->text().trimmed()}};
    if(!m_draft.view.isEmpty())result["view"]=m_draft.view;
    if(m_convert->isChecked() && !m_draft.query.isEmpty()){result["query"]=m_draft.query;if(!m_draft.queryDigest.isEmpty())result["definition_digest"]=m_draft.queryDigest;}
    if(!m_draft.rename)result["sql"]=m_draft.sql;
    return result;
}

QJsonObject SaveViewDialog::operation() const {
    auto result=definition();result["action"]="view_save";return result;
}

void SaveViewDialog::describe() {
    setWindowTitle(m_draft.rename?tr("Rename view %1").arg(m_draft.name):m_draft.view.isEmpty()?tr("Save as view"):tr("Save view %1").arg(m_draft.name));
    m_convert->setText(tr("Replace the saved query “%1”").arg(QString(m_draft.queryName).replace('&',"&&")));m_convert->setVisible(!m_draft.query.isEmpty());
    setText(m_note,m_draft.note);m_note->setVisible(!m_draft.note.isEmpty());
}
void SaveViewDialog::wait(){++m_serial;m_timer->stop();m_pressing=m_pressing || m_save->hasFocus();m_save->setEnabled(false);setText(m_result,tr("The workbook changed. The view is checked again…"));}
void SaveViewDialog::rebind(const QString &base,const QString &state,const ViewDraft &draft){m_base=base;m_state=state;m_draft=draft;describe();m_pressing=m_pressing || m_save->hasFocus();check();}

void SaveViewDialog::check() {
    const auto serial=++m_serial;m_save->setEnabled(false);m_show->hide();m_use->hide();
    const auto showSql=[this](bool shown){m_sqlLabel->setVisible(shown && !m_draft.rename);m_sql->setVisible(shown && !m_draft.rename);};
    static const QRegularExpression valid(QRegularExpression::anchoredPattern(QStringLiteral("[A-Za-z][A-Za-z0-9_]{0,63}")));
    if(!valid.match(m_name->text().trimmed()).hasMatch()) {
        setText(m_result,tr("Give the view a name of letters, digits and underscores that starts with a letter, such as SalesByRegion."));m_sql->clear();return;
    }
    if(m_draft.rename && m_name->text().trimmed()==m_draft.name){setText(m_result,tr("Type a new name. Views that read this one follow it."));return;}
    setText(m_result,tr("Checking…"));
    auto request=definition();request["expected_state"]=m_state;
    m_client->requestFor(this,m_base+"/views/preview",request,[this,serial,showSql](QJsonObject result,QString error){
        if(serial!=m_serial)return;
        if((result["code"]=="STALE_STATE" || result["code"]=="STALE_DEFINITION") && isSignalConnected(QMetaMethod::fromSignal(&SaveViewDialog::stale))){emit stale();return;}
        showSql(error.isEmpty());
        if(!error.isEmpty()) {
            m_sql->clear();setText(m_result,tr("This view cannot be saved: %1").arg(sentence(result["message"].toString(error))));
            m_position=result["position"].toInt(-1);m_show->setVisible(m_position>=0 && !m_draft.rename);
            m_replacement=result["replacement"].toString();m_use->setVisible(!m_replacement.isEmpty());return;
        }
        QStringList text;const auto columns=texts(result["columns"].toArray());
        if(!m_draft.rename) {
            text.append(columns.size()==1?tr("1 column: %1.").arg(columns.first()):tr("%1 columns: %2.").arg(columns.size()).arg(ViewText::list(columns,12)));
            const auto reads=texts(result["reads"].toArray());if(!reads.isEmpty())text.append(tr("Reads: %1.").arg(ViewText::list(reads,12)));
        }
        for(const auto &warning:texts(result["warnings"].toArray()))text.append(tr("Warning: %1").arg(sentence(warning)));
        QStringList followed,open;
        for(const auto &value:result["review"].toObject()["views"].toArray()) {
            const auto item=value.toObject();const auto status=item["status"].toString();
            if(status=="needs_fix" || status=="waiting")open.append(tr("%1 (%2)").arg(item["name"].toString(),item["problem"].toString()));else followed.append(item["name"].toString());
        }
        if(!followed.isEmpty())text.append(tr("Views that read this one are updated too: %1.").arg(ViewText::list(followed)));
        if(!open.isEmpty())text.append(tr("Views that read this one need a fix: %1. You choose the fixes next.").arg(ViewText::list(open)));
        if(const auto charts=ViewText::charts(result["charts"].toArray());!charts.isEmpty())text.append(tr("Charts show a column that this view would no longer have: %1.").arg(charts));
        if(text.isEmpty())text.append(tr("No other view reads this one."));
        setText(m_result,text.join('\n'));m_sql->setPlainText(result["sql"].toString());m_save->setEnabled(true);
        if(std::exchange(m_pressing,false))m_save->setFocus(Qt::OtherFocusReason);
    });
}
