// SPDX-License-Identifier: GPL-3.0-only
// What the main window does about saved views and sources: the prompt for an edit that views cannot follow,
// the notice about views that did follow, and giving a source another range.
#include "mainwindow.h"
#include "inlinebanner.h"
#include "namemanager.h"
#include "queryworkbench.h"
#include "relationalworkbench.h"
#include "uiicons.h"
#include "viewdialogs.h"
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>
#include <algorithm>
#include <utility>

bool MainWindow::runsInBackground(const QString &action) {
    static const QSet<QString> actions{"rows_insert","rows_delete","columns_insert","columns_delete","sheet_duplicate","sheet_delete"};
    return actions.contains(action);
}

// ---- The prompt ---------------------------------------------------------------------------------

bool MainWindow::reviewViews(const QJsonObject &operation,const QJsonObject &failure) {
    // A fix that the service refuses changes nothing, and the operation ID stays free. So the prompt can go on.
    if(failure["code"]=="INVALID_FIX" && m_viewReview && operation["operation_id"].toString()==m_pendingId) {
        m_largeStructurePending=false;m_cancelStructure->hide();m_viewReviewOpen=true;
        m_viewReview->refused(failure["message"].toString());
        setBusy(true,tr("Waiting for your answer about the affected views • Nothing is saved yet"));
        m_viewReview->open();m_viewReview->raise();m_viewReview->activateWindow();return true;
    }
    const auto review=failure["review"].toObject();
    if(failure["code"]!="VIEW_REVIEW_REQUIRED" || review.isEmpty() || operation["operation_id"].toString()!=m_pendingId)return false;
    // Nothing runs while the user decides. The answer starts a background edit again.
    m_largeStructurePending=false;m_cancelStructure->hide();m_viewReviewOpen=true;
    const bool first=!m_viewReview;
    if(first) {
        auto *dialog=new ViewReviewDialog(m_client,base(),operation,m_sqlCatalog,this);m_viewReview=dialog;
        // It may have to appear above another open dialog, such as the one that asked for the edit.
        dialog->setWindowModality(Qt::ApplicationModal);
        connect(dialog,&ViewReviewDialog::reviewExpired,this,[this,dialog]{
            // Naming the old review makes sure that this only asks: without a full answer the service never saves it.
            auto again=m_operation;again["view_review"]=QJsonObject{{"digest",dialog->answer()["digest"]},{"fixes",QJsonArray()}};
            m_largeStructurePending=again.value("confirm_large_structure").toBool() && runsInBackground(again.value("action").toString());
            sendOperation(again);
        });
        connect(dialog,&QDialog::finished,this,[this,dialog](int result){
            m_viewReviewOpen=false;
            if(m_operation.value("operation_id").toString()!=m_pendingId)return;
            if(result!=QDialog::Accepted){finishDeclined(tr("Cancelled. Nothing changed."),true);return;}
            auto answered=m_operation;answered["view_review"]=dialog->answer();
            m_largeStructurePending=answered.value("confirm_large_structure").toBool() && runsInBackground(answered.value("action").toString());
            setBusy(true,tr("Saving the change and the fixed views…"));sendOperation(answered);
        });
    }
    m_viewReview->setReview(review);
    if(first && !m_keptFixes.isEmpty())m_viewReview->suggest(m_keptFixes);
    m_keptFixes={};
    setBusy(true,tr("Waiting for your answer about the affected views • Nothing is saved yet"));
    if(!m_viewReview->isVisible())m_viewReview->open();
    m_viewReview->raise();m_viewReview->activateWindow();
    return true;
}

void MainWindow::closeViewReview() {
    if(!m_viewReview)return;
    auto *dialog=m_viewReview.data();m_viewReview=nullptr;m_viewReviewOpen=false;m_chosenFixes=dialog->work();
    dialog->disconnect(this);dialog->hide();dialog->deleteLater();
}

void MainWindow::finishDeclined(const QString &message,bool quiet) {
    // Without a service nobody can answer. That closes the prompt too, but the user turned nothing down.
    if(m_client->url().isEmpty() || (m_options.url.isEmpty() && m_service.state()==QProcess::NotRunning)) {
        const auto stopped=tr("The service stopped before you answered. Nothing was saved.");
        finishOperation(m_operation.value("action").toString(),{{"operation_id",m_pendingId},{"outcome","rejected"},{"code","SERVICE_STOPPED"},{"message",stopped}},stopped);return;
    }
    // The user turned the edit down, so its text is not a draft to correct.
    if(m_draftSubmissionId==m_pendingId)clearRecoveredDraft();
    finishOperation(m_operation.value("action").toString(),{{"operation_id",m_pendingId},{"outcome","rejected"},{"code","CANCELLED"},{"message",message},{"declined",quiet}},message);
}

void MainWindow::showKeptFixes() {
    if(!m_keptFixes.isEmpty())m_viewBanner->showBanner(InlineBanner::Tone::Warning,QStringLiteral("recalc"),
        tr("Your fixes for the views were not saved, and nothing has changed. Make the edit again: the fixes will be filled in."),
        {{QStringLiteral("dismiss"),tr("Dismiss"),QStringLiteral("dismissViewBannerButton")}});
}

bool MainWindow::keepViewFixes(const QJsonObject &failure) {
    const auto code=failure["code"].toString();const auto fixes=std::exchange(m_chosenFixes,{});
    if(fixes.isEmpty() || (code!="SERVICE_STOPPED" && code!="STALE_STATE" && code!="STALE_REVIEW"))return false;
    m_keptFixes=fixes;
    if(code=="SERVICE_STOPPED")return false;  // The notice comes when the workbook is open again.
    m_viewBanner->showBanner(InlineBanner::Tone::Warning,QStringLiteral("recalc"),
        code=="STALE_REVIEW"?tr("This edit no longer needs the fixes that you chose. Nothing was saved. Make the edit again.")
            :tr("The workbook changed while you were fixing the views. Nothing was saved. Make the edit again: your fixes will be filled in."),
        {{QStringLiteral("dismiss"),tr("Dismiss"),QStringLiteral("dismissViewBannerButton")}});
    return true;
}

// ---- Notices ------------------------------------------------------------------------------------

void MainWindow::setupViewBanners(QWidget *host,QVBoxLayout *layout) {
    m_viewBanner=new InlineBanner(host);m_viewBanner->setObjectName("viewNoticeBanner");
    m_attentionBanner=new InlineBanner(host);m_attentionBanner->setObjectName("viewAttentionBanner");
    for(auto *banner:{m_viewBanner,m_attentionBanner}) {
        banner->setMinimumHeight(38);  // Room for its buttons, also when the page below asks for more height.
        // A long notice must not make the window wider. The tooltip has all of it.
        banner->messageLabel()->setSizePolicy(QSizePolicy::Ignored,QSizePolicy::Preferred);layout->addWidget(banner);
    }
    connect(m_viewBanner,&InlineBanner::buttonClicked,this,[this](const QString &id){
        if(id!="views"){m_viewBanner->clearBanner();return;}
        if(m_changedViews.size()==1){openView(m_changedViews[0].toObject()["id"].toString());return;}
        auto *menu=new QMenu(this);menu->setObjectName("changedViewsMenu");menu->setAttribute(Qt::WA_DeleteOnClose);
        for(const auto &value:std::as_const(m_changedViews)) {
            const auto view=value.toObject();auto *open=menu->addAction(UiIcons::icon(QStringLiteral("eye")),view["name"].toString());
            connect(open,&QAction::triggered,this,[this,id=view["id"].toString()]{openView(id);});
        }
        auto *button=m_viewBanner->findChild<QPushButton *>("showChangedViewsButton");
        menu->popup(button?button->mapToGlobal(QPoint(0,button->height())):m_viewBanner->mapToGlobal(QPoint()));
        menu->setActiveAction(menu->actions().constFirst());
    });
    connect(m_attentionBanner,&InlineBanner::buttonClicked,this,[this](const QString &id){
        const auto wanted=m_attentionSeen;m_attentionBanner->clearBanner();
        if(id!="show" || wanted.isEmpty())return;
        // A view can need attention only because of another one that it reads. The user has to start with that one.
        QSet<QString> waiting;
        for(const auto &value:m_sqlCatalog.value("views").toArray())for(const auto &used:value.toObject()["reads"].toArray())
            if(wanted.contains(used.toObject()["id"].toString()))waiting.insert(value.toObject()["id"].toString());
        const auto first=std::find_if(wanted.begin(),wanted.end(),[&](const QString &entry){return !waiting.contains(entry);});
        showSqlObject(first==wanted.end()?wanted.first():*first);
    });
}

void MainWindow::showViewNotice(const QJsonObject &receipt) {
    // Window state that is saved in the background is no attempt to make the edit again.
    if(m_operation.value("action")!="sheet_properties_set")m_keptFixes={};
    m_chosenFixes={};
    QStringList notes;bool warning=false;
    if(const auto notice=receipt["view_notice"].toString();!notice.isEmpty())notes.append(notice);
    if(m_operation.value("action")=="source_save" && m_operation.contains("source") && m_operation.contains("reference"))
        notes.append(tr("%1 now reads %2.").arg(receipt["name"].toString(),m_operation.value("reference").toString()));
    for(const auto &value:receipt["source_notices"].toArray()) {
        auto text=value.toString();if(!text.endsWith('.'))text+='.';
        m_issues->appendPlainText(text);notes.append(text);warning=true;
    }
    // The dialogs showed these before the user saved.
    for(const auto &value:receipt["view_warnings"].toArray())m_issues->appendPlainText(value.toString());
    // Window state that is saved in the background is not an answer to the notice.
    if(notes.isEmpty()){if(m_operation.value("action")!="sheet_properties_set")m_viewBanner->clearBanner();return;}
    m_changedViews={};
    for(const auto &value:receipt["view_changes"].toArray())if(value.toObject()["change"]!="deleted")m_changedViews.append(value);
    QList<InlineBanner::ButtonSpec> buttons;
    if(!m_changedViews.isEmpty())buttons.append({QStringLiteral("views"),m_changedViews.size()==1?tr("Open view"):tr("Show views…"),QStringLiteral("showChangedViewsButton")});
    buttons.append({QStringLiteral("dismiss"),tr("Dismiss"),QStringLiteral("dismissViewBannerButton")});
    m_viewBanner->showBanner(warning?InlineBanner::Tone::Warning:InlineBanner::Tone::Info,QStringLiteral("eye"),notes.join(' '),buttons);
}

void MainWindow::updateViewAttention() {
    QStringList ids,names;QString reason;
    for(const char *kind:{"sources","views"})for(const auto &value:m_info.value(QLatin1String(kind)).toArray()) {
        const auto entry=value.toObject();const auto why=entry["attention"].toString();if(why.isEmpty())continue;
        ids.append(entry["id"].toString());names.append(entry["name"].toString());if(reason.isEmpty())reason=why;
    }
    if(ids==m_attentionSeen)return;
    m_attentionSeen=ids;
    if(ids.isEmpty()){m_attentionBanner->clearBanner();return;}
    if(!reason.endsWith('.'))reason+='.';
    m_attentionBanner->showBanner(InlineBanner::Tone::Warning,QStringLiteral("issues"),
        ids.size()==1?reason:tr("%1 sources and views need attention: %2. %3").arg(ids.size()).arg(ViewText::list(names,5),reason),
        {{QStringLiteral("show"),tr("Show…"),QStringLiteral("showAttentionButton")},{QStringLiteral("dismiss"),tr("Dismiss"),QStringLiteral("dismissAttentionButton")}});
}

void MainWindow::openView(const QString &id) {
    if(id.isEmpty() || m_info.isEmpty() || m_unknown)return;
    // A notice appears before the workbook has been read again.
    if(m_busy){m_viewToOpen=id;return;}
    if(!m_relationalActive)showRelational(true);
    if(!m_relationalActive)return;
    m_relational->showSql();m_relational->queries()->loadView(id);
}

void MainWindow::showSqlObject(const QString &id) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(!m_relationalActive)showRelational(true);
    if(!m_relationalActive)return;
    m_relational->showSql();m_relational->queries()->showObject(id);
}

// ---- What sources and views use -----------------------------------------------------------------

QJsonObject MainWindow::sourceOn(const QString &kind,const QString &id) const {
    if(!id.isEmpty())for(const auto &value:m_sqlCatalog.value("sources").toArray()) {
        const auto source=value.toObject(),target=source["target"].toObject();
        if(target["kind"].toString()==kind && target["id"].toString()==id)return source;
    }
    return {};
}

QString MainWindow::viewUse(const QString &kind,const QString &id) const {
    QStringList names;
    for(const auto &value:m_sqlCatalog.value("sources").toArray()) {
        const auto source=value.toObject(),target=source["target"].toObject();
        if(target["kind"].toString()!=kind || target["id"].toString()!=id)continue;
        for(const auto &view:m_sqlCatalog.value("used_by").toObject()[source["id"].toString()].toArray())names.append(view.toObject()["name"].toString());
    }
    names.removeDuplicates();
    return names.isEmpty()?QString():tr("Used by %1: %2").arg(ViewText::viewCount(int(names.size())),ViewText::list(names,5));
}

void MainWindow::publishViewUse() {
    if(!m_nameManager)return;
    QHash<QString,QString> use;
    for(const auto &value:std::as_const(m_names)) {
        const auto id=value.toObject()["id"].toString();const auto text=viewUse("name",id);
        if(!text.isEmpty())use[id]=text.section(tr("Used by "),1);
    }
    m_nameManager->setUse(use);
}

bool MainWindow::undoCoversSheet() const {
    if(m_sqlCatalog.value("state")!=m_info.value("state"))return false;
    for(const auto &value:m_sqlCatalog.value("sources").toArray())if(value.toObject()["sheet_id"].toString()==m_model->sheet())return true;
    return false;
}

QString MainWindow::undoNote() const {
    return undoCoversSheet()?tr("You can undo it."):tr("It clears Undo history.");
}

// ---- Another range for a source -----------------------------------------------------------------

void MainWindow::chooseSourceRange(const QString &id,const QJsonObject &draft) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(m_info.value("readonly").toBool()){issue(tr("This workbook is open read-only."));return;}
    const auto sources=m_sqlCatalog.value("sources").toArray();
    if(sources.isEmpty()){issue(tr("No sheet data has a name in SQL yet. Select the data and choose Data → Query selection with SQL."));return;}
    QJsonObject selected;QString selection;
    if(!m_model->projected() && selectionProblem(&selected).isEmpty() && !selected.isEmpty() && selected["r2"].toInt()>selected["r1"].toInt())
        selection=qualifiedReference(selected["r1"].toInt(),selected["c1"].toInt(),selected["r2"].toInt(),selected["c2"].toInt());
    const auto info=m_info;
    QDialog dialog(this);dialog.setObjectName("sourceRangeDialog");dialog.setWindowTitle(tr("Change range of SQL source"));dialog.resize(520,240);
    QVBoxLayout layout(&dialog);
    auto *problem=new QLabel(ViewText::breakable(draft["problem"].toString()));problem->setObjectName("sourceRangeProblem");problem->setTextFormat(Qt::PlainText);problem->setWordWrap(true);
    problem->setVisible(!draft.isEmpty());layout.addWidget(problem);
    auto *about=new QLabel(tr("The source keeps its name. The first row of the range holds the column names. Columns with the same names stay the same columns, so views that use them keep working."));about->setWordWrap(true);layout.addWidget(about);
    auto *form=new QFormLayout;layout.addLayout(form);
    auto *source=new QComboBox;source->setObjectName("sourceRangeSource");form->addRow(tr("Source"),source);
    auto *range=new QLineEdit;range->setObjectName("sourceRangeReference");range->setPlaceholderText(tr("'Sheet1'!A1:D20"));form->addRow(tr("Range"),range);
    auto *use=new QPushButton(tr("Use selection: %1").arg(QString(selection).replace('&',"&&")));use->setObjectName("useSelectionAsRange");use->setAutoDefault(false);use->setVisible(!selection.isEmpty());form->addRow(QString(),use);
    connect(use,&QPushButton::clicked,&dialog,[range,selection]{range->setText(selection);range->setFocus();});
    // The present range of the source, if it still has one.
    const auto current=[this,sources](int index){const auto target=sources[index].toObject()["target"].toObject();return target["kind"]=="name"?nameById(target["id"].toString())["reference"].toString():QString();};
    int chosen=-1;
    for(int i=0;i<sources.size();++i) {
        const auto entry=sources[i].toObject();const bool attention=entry["attention"].isString();
        source->addItem(attention?tr("%1 (needs attention)").arg(entry["name"].toString()):entry["name"].toString(),entry["id"].toString());
        if(entry["id"].toString()==id || (id.isEmpty() && chosen<0 && attention))chosen=i;
    }
    source->setCurrentIndex(qMax(0,chosen));
    const auto fill=[=](int index){range->setText(id.isEmpty() && !selection.isEmpty()?selection:current(index));range->selectAll();};
    fill(source->currentIndex());connect(source,&QComboBox::currentIndexChanged,&dialog,fill);
    if(!draft.isEmpty())range->setText(draft["reference"].toString());
    if(info["undo"].isString() || info["redo"].isString()){auto *note=new QLabel(tr("Saving the range clears Undo history."));note->setWordWrap(true);layout.addWidget(note);}
    layout.addStretch(1);
    auto *buttons=new QDialogButtonBox(QDialogButtonBox::Cancel);auto *save=buttons->addButton(tr("Change range"),QDialogButtonBox::AcceptRole);save->setObjectName("saveSourceRange");save->setDefault(true);layout.addWidget(buttons);
    const auto valid=[=]{save->setEnabled(!range->text().trimmed().isEmpty());};valid();connect(range,&QLineEdit::textChanged,&dialog,valid);
    connect(buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    range->setFocus();
    if(dialog.exec()!=QDialog::Accepted)return;
    if(info["id"]!=m_info.value("id") || info["state"]!=m_info.value("state")){issue(tr("The workbook changed. Choose the range again."));return;}
    const auto wanted=source->currentData().toString(),reference=range->text().trimmed();
    m_rangeOperation=submit({{"action","source_save"},{"source",wanted},{"reference",reference},{"label","Change source range"}});
    if(m_rangeOperation.isEmpty())return;
    // A range that the service refuses comes back with the reason, so nothing has to be typed again.
    connect(this,&MainWindow::operationReceipt,this,[this,wanted,reference](const QJsonObject &receipt){
        if(m_rangeOperation.isEmpty() || receipt["operation_id"].toString()!=m_rangeOperation)return;
        m_rangeOperation.clear();const auto code=receipt["code"].toString();
        if(receipt["outcome"]=="committed" || receipt["outcome"]=="unknown" || code=="CANCELLED" || code=="STALE_STATE")return;
        const QJsonObject again{{"reference",reference},{"problem",receipt["message"]}};
        QTimer::singleShot(0,this,[this,wanted,again]{chooseSourceRange(wanted,again);});
    },Qt::SingleShotConnection);
}
