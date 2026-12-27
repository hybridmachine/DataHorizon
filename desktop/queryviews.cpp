// SPDX-License-Identifier: GPL-3.0-only
// The SQL editor's part of sources and saved views: the schema list with its commands, and opening, saving,
// renaming, deleting and restoring a view.
#include "queryworkbench.h"
#include "pythonworkspace.h"
#include "sqlhighlighter.h"
#include "uiicons.h"
#include "viewdialogs.h"
#include <QLabel>
#include <QMenu>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QTableWidget>
#include <QTimer>
#include <QTreeWidget>
#include <utility>

static QString quotedName(QString name){name.replace('"',"\"\"");return '"'+name+'"';}

bool QueryWorkbench::writable()const {
    return !m_locked && !m_info.isEmpty() && !m_info.value("readonly").toBool() && !m_info.value("repair").toBool();
}
QString QueryWorkbench::historyNote(const QString &text)const {
    return m_info.value("undo").isString() || m_info.value("redo").isString()?text:QString();
}

// ---- The schema list ----------------------------------------------------------------------------

QJsonObject QueryWorkbench::object(const QString &id,QString *kind)const {
    if(!id.isEmpty())for(const char *list:{"tables","sources","views"})for(const auto &value:m_catalog.value(QLatin1String(list)).toArray())
        if(value.toObject()["id"].toString()==id){if(kind)*kind=QLatin1String(list);return value.toObject();}
    return {};
}
// The table, source or view of the selected line, also when a column is selected.
QTreeWidgetItem *QueryWorkbench::objectItem()const {
    auto *item=m_schema->currentItem();while(item && item->parent())item=item->parent();return item;
}
QStringList QueryWorkbench::readers(const QString &id)const {
    QStringList names;for(const auto &value:m_catalog.value("used_by").toObject()[id].toArray())names.append(value.toObject()["name"].toString());return names;
}
void QueryWorkbench::addObjects(const QString &kind) {
    const QIcon icon=UiIcons::icon(QStringLiteral("eye"));
    for(const auto &value:m_catalog.value(kind).toArray()) {
        const auto view=value.toObject();const auto name=view["name"].toString(),why=view["attention"].toString();
        auto *node=new QTreeWidgetItem(m_schema,{why.isEmpty()?tr("%1 (view)").arg(name):tr("%1 (view, needs attention)").arg(name)});node->setIcon(0,icon);
        node->setToolTip(0,why.isEmpty()?tr("Saved view. It always shows the current data."):why);
        node->setData(0,Qt::UserRole,quotedName(name));node->setData(0,Qt::UserRole+1,view["id"]);node->setChildIndicatorPolicy(QTreeWidgetItem::ShowIndicator);
    }
}
void QueryWorkbench::addNotes(QTreeWidgetItem *node,const QString &id) {
    QString kind;const auto entry=object(id,&kind);
    if(kind=="views")for(const auto &column:entry["columns"].toArray()) {
        auto *child=new QTreeWidgetItem(node,{column.toString()});child->setData(0,Qt::UserRole,quotedName(entry["name"].toString())+"."+quotedName(column.toString()));
    }
    for(const auto &value:m_catalog.value("used_by").toObject()[id].toArray()) {
        const auto view=value.toObject();auto *child=new QTreeWidgetItem(node,{tr("Used by %1").arg(view["name"].toString())});
        child->setIcon(0,UiIcons::icon(QStringLiteral("eye")));child->setToolTip(0,tr("Double-click to open the SQL of this view"));child->setData(0,ReaderRole,view["id"]);
    }
}
void QueryWorkbench::showObject(const QString &id) {
    for(int i=0;i<m_schema->topLevelItemCount();++i)if(auto *item=m_schema->topLevelItem(i);item->data(0,Qt::UserRole+1).toString()==id) {
        m_schema->setCurrentItem(item);m_schema->scrollToItem(item);return;
    }
    if(m_catalog.value("state")!=m_info.value("state"))m_showId=id;
}
void QueryWorkbench::updateDetails() {
    auto *item=objectItem();const auto id=item?item->data(0,Qt::UserRole+1).toString():QString();const auto entry=object(id);
    QStringList text;if(entry["attention"].isString())text.append(entry["attention"].toString());
    if(const auto names=readers(id);!names.isEmpty())text.append(tr("Used by %1: %2").arg(ViewText::viewCount(int(names.size())),ViewText::list(names,5)));
    m_details->setText(ViewText::breakable(text.join('\n')));m_details->setAccessibleName(text.join(' '));m_details->setVisible(!text.isEmpty());
    // The text takes room from the list, which can hide the selected line.
    if(item)QTimer::singleShot(0,m_schema,[this]{if(m_schema->currentItem())m_schema->scrollToItem(m_schema->currentItem());});
    m_repair->setVisible(writable() && canRepair(entry));m_repair->setAccessibleName(tr("Check and save view %1").arg(entry["name"].toString()));
    m_objectActions->setEnabled(!entry.isEmpty());
}
void QueryWorkbench::objectMenu(const QPoint &position) {
    auto *item=m_schema->itemAt(position);if(!item)return;
    m_schema->setCurrentItem(item);QMenu menu(this);menu.setObjectName("sourceMenu");
    objectActions(menu,objectItem()->data(0,Qt::UserRole+1).toString());menu.exec(m_schema->viewport()->mapToGlobal(position));
}
void QueryWorkbench::objectActions(QMenu &menu,const QString &id) {
    QString kind;const auto entry=object(id,&kind);if(entry.isEmpty())return;
    const auto name=entry["name"].toString();const bool allowed=writable(),source=kind=="sources",view=kind=="views";
    const auto add=[&](const QString &text,const char *key,bool enabled,const auto &run){auto *action=menu.addAction(text);action->setObjectName(key);action->setEnabled(enabled);connect(action,&QAction::triggered,this,run);};
    if(view){add(tr("Open view %1").arg(name),"openViewAction",!m_locked,[this,id]{emit viewOpenRequested(id);});add(tr("Edit SQL of %1 here").arg(name),"editViewSqlAction",!m_locked,[this,id]{loadView(id);});}
    if(canRepair(entry))add(tr("Check and save view…"),"repairViewAction",allowed,[this,id]{repairView(id);});
    auto sql=quotedName(name);if(auto *item=m_schema->currentItem();item && item->parent() && !item->data(0,Qt::UserRole).toString().isEmpty())sql=item->data(0,Qt::UserRole).toString();
    add(tr("Insert %1 in the SQL").arg(sql.size()>40?sql.left(39)+QChar(0x2026):sql).replace('&',"&&"),"insertNameAction",true,[this,sql]{m_sql->insertPlainText(sql);m_sql->setFocus();});
    if(entry["altered"].toBool())add(tr("Restore %1…").arg(name),"restoreViewAction",allowed,[this,id,name,view]{
        QMessageBox box(QMessageBox::Question,tr("Restore %1?").arg(name),tr("Another program changed or deleted the SQLite view of %1. Put back the definition that DataHorizon stored?").arg(name)
            +(historyNote(" ").isEmpty()?QString():QStringLiteral("\n\n")+tr("This clears Undo history.")),QMessageBox::Yes|QMessageBox::Cancel,this);
        box.setObjectName("restoreViewReview");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Yes);
        if(box.exec()==QMessageBox::Yes)submitView({{"action","view_restore"},{view?"view":"source",id}});
    });
    if(view) {
        add(tr("Rename view…"),"renameViewAction",allowed,[this,id]{renameView(id);});
        add(tr("Delete view…"),"deleteViewAction",allowed,[this,id]{deleteView(id);});
    }
    if(source) {
        add(tr("Change range…"),"sourceRangeMenuAction",allowed,[this,id]{emit sourceRangeRequested(id);});
        add(tr("Stop querying %1").arg(name),"removeSourceAction",allowed,[this,id]{
            if(!PythonWorkspace::confirmHistoryClear(this,m_info,tr("Removing this name clears Undo history for this workbook. The sheet data stays. Continue?"),QStringLiteral("sourceHistory")))return;
            emit submitRequested({{"action","source_delete"},{"source",id}});
        });
    }
}

// ---- The view in the editor ---------------------------------------------------------------------

void QueryWorkbench::loadView(const QString &id,bool save) {
    if(m_locked || m_info.isEmpty() || id.isEmpty())return;
    if(hasUnsavedDefinition()) {
        QMessageBox review(QMessageBox::Question,tr("Discard SQL draft?"),tr("The SQL in the editor is not saved. Discard it and open the view?"),QMessageBox::Yes|QMessageBox::Cancel,this);
        review.setObjectName("discardSqlOnOpen");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setDefaultButton(QMessageBox::Cancel);if(review.exec()!=QMessageBox::Yes)return;
    }
    const auto info=m_info;const auto revision=m_editorRevision;
    m_client->requestFor(this,"/v1/workbooks/"+info["id"].toString()+"/views/read",{{"view",id},{"expected_state",info["state"]}},[this,info,revision,save](QJsonObject result,QString error){
        if(info["id"]!=m_info.value("id") || info["state"]!=m_info.value("state") || revision!=m_editorRevision)return;
        if(!error.isEmpty()){m_status->setText(error);emit issue(error);return;}
        const auto view=result["view"].toObject();
        discardDefinition();m_view={{"id",view["id"]},{"name",view["name"]},{"sql",view["sql"]}};setDefinition({{"sql",view["sql"]}});showObject(view["id"].toString());
        m_status->setText(view["attention"].isString()?view["attention"].toString():tr("This is the SQL of view %1. Run shows its rows here, and Open view shows them in a tab. Save view stores your changes.").arg(view["name"].toString()));
        buttons();m_sql->setFocus(Qt::OtherFocusReason);
        if(save)QTimer::singleShot(0,this,[this,id=view["id"].toString()]{if(m_view.value("id").toString()==id)saveView(false);});
    });
}

// Another program put columns in another order, so only the user can say that the names in the SQL are right. Saving the
// view says so, also with the same SQL.
bool QueryWorkbench::canRepair(const QJsonObject &view)const {
    if(!view["attention"].isString() || view["altered"].toBool() || !view.contains("reads"))return false;
    for(const auto &value:view["reads"].toArray())if(object(value.toObject()["id"].toString())["attention"].isString())return false;
    return true;
}
void QueryWorkbench::repairView(const QString &id) {
    if(m_view.value("id").toString()==id)saveView(false);else loadView(id,true);
}

// An edit elsewhere can rename or delete the open view, or change its SQL, for example after a renamed column.
void QueryWorkbench::refreshView() {
    if(m_view.isEmpty())return;
    const auto id=m_view.value("id").toString();
    if(object(id).isEmpty()) {
        m_status->setText(tr("View %1 no longer exists. Its SQL stays here and is not saved.").arg(m_view.value("name").toString()));m_view={};buttons();return;
    }
    const auto info=m_info;
    m_client->requestFor(this,"/v1/workbooks/"+info["id"].toString()+"/views/read",{{"view",id},{"expected_state",info["state"]}},[this,info,id](QJsonObject result,QString error){
        if(!error.isEmpty() || info["id"]!=m_info.value("id") || info["state"]!=m_info.value("state") || m_view.value("id").toString()!=id)return;
        const auto view=result["view"].toObject();const auto before=m_view.value("sql").toString();const bool edited=m_sql->toPlainText()!=before;
        m_view={{"id",id},{"name",view["name"]},{"sql",view["sql"]}};
        if(view["sql"].toString()!=before) {
            if(edited)m_status->setText(tr("The saved SQL of %1 changed after an edit elsewhere. Your text is kept. Saving it replaces the stored SQL.").arg(view["name"].toString()));
            else{const auto text=m_status->text();setDefinition({{"sql",view["sql"]}});m_status->setText(text);}
        }
        buttons();
    });
}

void QueryWorkbench::saveView(bool copy) {
    if(!writable())return;
    if(m_parameters->rowCount()){const auto text=tr("A view cannot have parameters. Remove them, or save the SQL as a query definition.");m_status->setText(text);emit issue(text);return;}
    ViewDraft draft;draft.sql=m_sql->toPlainText();
    if(!copy){draft.view=m_view.value("id").toString();draft.name=m_view.value("name").toString();}
    else {
        if(!m_saved.isEmpty() && draft.sql==m_saved.value("sql").toString()){draft.query=m_saved.value("id").toString();draft.queryName=m_saved.value("name").toString();draft.queryDigest=m_savedDigest;}
        draft.name=ViewText::freeName(draft.queryName,m_catalog);
    }
    QStringList notes;if(canRepair(object(draft.view)))notes.append(tr("This view needs attention. Check that the names in its SQL mean the right columns. Then save it to use it again."));
    if(const auto note=ViewText::saveNote(m_info);!note.isEmpty())notes.append(note);
    draft.note=notes.join(' ');saveViewDraft(draft);
}

void QueryWorkbench::openInWizard() {
    if(m_parameters->rowCount()){const auto text=tr("A view cannot have parameters. Remove them to go on in the wizard.");m_status->setText(text);emit issue(text);return;}
    QJsonObject draft{{"sql",m_sql->toPlainText()}};
    // Text that nobody changed goes as it is stored. The editor can change line ends.
    if(!m_view.isEmpty()){draft["view"]=m_view.value("id");draft["name"]=m_view.value("name");if(!hasUnsavedDefinition())draft["sql"]=m_view.value("sql");}
    else if(!m_saved.isEmpty() && !hasUnsavedDefinition()){draft["query"]=m_saved.value("id");draft["query_name"]=m_saved.value("name");draft["query_digest"]=m_savedDigest;draft["sql"]=m_saved.value("sql");}
    emit wizardRequested(draft);
}
void QueryWorkbench::showSaved(const QString &view){discardDefinition();m_loadId=view;}

void QueryWorkbench::saveViewDraft(const ViewDraft &draft) {
    const auto info=m_info;const auto revision=m_editorRevision;
    SaveViewDialog dialog(m_client,"/v1/workbooks/"+info["id"].toString(),info["state"].toString(),draft,this);
    const bool accepted=dialog.exec()==QDialog::Accepted;
    if(!accepted) {
        if(dialog.problemPosition()>=0)showSqlPosition(m_sql,dialog.problemPosition());
        else if(!dialog.replacement().isEmpty()){m_sql->setPlainText(dialog.replacement());m_status->setText(tr("The suggested SQL is in the editor. It gives the same rows. Save it as a view when you are ready."));m_sql->setFocus();}
        return;
    }
    if(info["id"]!=m_info.value("id") || info["state"]!=m_info.value("state") || revision!=m_editorRevision){const auto text=tr("The workbook changed. Save the view again.");m_status->setText(text);emit issue(text);return;}
    submitView(dialog.operation());
}

void QueryWorkbench::renameView(const QString &id) {
    const auto view=object(id);if(!writable() || view.isEmpty())return;
    ViewDraft draft;draft.view=id;draft.name=view["name"].toString();draft.rename=true;draft.note=historyNote(tr("Renaming a view clears Undo history."));saveViewDraft(draft);
}

void QueryWorkbench::deleteView(const QString &id) {
    const auto view=object(id);if(!writable() || view.isEmpty())return;const auto name=view["name"].toString();
    auto text=tr("Delete the view %1? The data it reads stays.").arg(name);
    if(const auto names=readers(id);!names.isEmpty())text+=' '+tr("Views that read it: %1. You choose their fixes next.").arg(ViewText::list(names,5));
    if(const auto charts=ViewText::charts(view["charts"].toArray());!charts.isEmpty())text+=' '+tr("Charts that show it stay, but have no data: %1.").arg(charts);
    if(const auto note=historyNote(tr("This clears Undo history."));!note.isEmpty())text+="\n\n"+note;
    QMessageBox review(QMessageBox::Question,tr("Delete view?"),text,QMessageBox::Cancel,this);review.setObjectName("deleteViewReview");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setTextFormat(Qt::PlainText);
    auto *confirm=review.addButton(tr("Delete view"),QMessageBox::DestructiveRole);confirm->setObjectName("confirmDeleteView");review.setDefaultButton(QMessageBox::Cancel);
    review.exec();if(review.clickedButton()==confirm)submitView({{"action","view_delete"},{"view",id}});
}

void QueryWorkbench::submitView(QJsonObject operation) {
    operation["workbook"]=m_info.value("id");operation["expected_state"]=m_info.value("state");
    m_viewRequest=operation;m_awaitingView=true;emit submitRequested(operation);
}

bool QueryWorkbench::viewReceipt(const QJsonObject &receipt) {
    if(m_viewOperation.isEmpty() || receipt["operation_id"].toString()!=m_viewOperation)return false;
    const auto outcome=receipt["outcome"].toString(),action=m_viewRequest.value("action").toString();
    if(outcome=="unknown"){m_status->setText(tr("It is not known whether the change was saved. DataHorizon is checking operation %1.").arg(m_viewOperation));return true;}
    m_viewOperation.clear();
    if(outcome!="committed") {
        m_status->setText(receipt["code"]=="CANCELLED"?tr("Cancelled. The view is unchanged and your SQL is still here."):tr("Nothing was saved: %1 Your SQL is still here.").arg(receipt["message"].toString()+(receipt["message"].toString().endsWith('.')?"":".")));return true;
    }
    // The refresh that follows must not replace this message.
    m_changeState=receipt["state"].toString();const auto id=receipt["view_id"].toString();
    if(action=="view_save") {
        const auto name=receipt["name"].toString();const bool shown=m_viewRequest.contains("sql") || m_viewRequest.contains("query");
        if(shown){m_saved={};m_savedDigest.clear();m_saveDraft={};m_view={{"id",id},{"name",name},{"sql",m_sql->toPlainText()}};m_showId=id;}
        QStringList text{shown?tr("Saved view %1.").arg(name):tr("The view is now called %1.").arg(name)};
        if(receipt.contains("query_converted"))text.append(tr("It replaces the saved query."));
        if(const int charts=int(receipt["charts_converted"].toArray().size()))text.append(charts==1?tr("The chart that read the query reads the view now."):tr("The %1 charts that read the query read the view now.").arg(charts));
        m_status->setText(text.join(' '));
    }else if(action=="view_delete") {
        const bool open=m_view.value("id").toString()==id;if(open)m_view={};
        m_status->setText(open?tr("The view was deleted. Its SQL stays here and is not saved."):tr("The view was deleted."));
    }else m_status->setText(tr("The stored definition is back."));
    buttons();return true;
}
