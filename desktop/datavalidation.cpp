// SPDX-License-Identifier: GPL-3.0-only
#include "datavalidation.h"
#include "mainwindow.h"
#include "frozenpanes.h"
#include "inlinebanner.h"

#include <QAction>
#include <QCheckBox>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QLineEdit>
#include <QMenu>
#include <QMessageBox>
#include <QNetworkReply>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QTabWidget>
#include <QTimer>
#include <QToolButton>

void SheetValidationsIndex::setRules(const QJsonArray &items) {
    rules = items;
    areas.clear();
    for (int i = 0; i < rules.size(); ++i) {
        for (const auto &range : rules[i].toObject()["ranges"].toArray()) {
            auto box = range.toArray();
            if (box.size() == 4)
                areas.append({box[0].toInt(),box[1].toInt(),box[2].toInt(),box[3].toInt(),i});
        }
    }
}

QJsonObject SheetValidationsIndex::ruleAt(int row, int col) const {
    for (auto it = areas.crbegin(); it != areas.crend(); ++it)
        if (it->top <= row && row <= it->bottom && it->left <= col && col <= it->right)
            return rules[it->index].toObject();
    return {};
}

bool SheetValidationsIndex::mixed(const QJsonArray &area, const QJsonObject &current) const {
    int top = area[0].toInt(), left = area[1].toInt(), bottom = area[2].toInt(), right = area[3].toInt();
    qint64 covered = 0;
    for (const auto &r : areas) {
        const int rows = qMin(bottom,r.bottom)-qMax(top,r.top)+1;
        const int cols = qMin(right,r.right)-qMax(left,r.left)+1;
        if (rows <= 0 || cols <= 0) continue;
        if (rules[r.index].toObject()["id"] != current["id"]) return true;
        covered += qint64(rows)*cols;
    }
    return covered && covered != qint64(bottom-top+1)*(right-left+1);
}

static QString promptText(const QJsonObject &rule) {
    if (!rule["show_input_message"].toBool()) return {};
    return (rule["prompt_title"].toString()+"\n"+rule["prompt"].toString()).trimmed();
}

QString SheetValidationsIndex::description(int row, int col) const {
    const auto rule = ruleAt(row,col);
    QStringList result;
    if (invalid(row,col)) result << QObject::tr("Invalid data");
    if (rule["type"]=="list" && rule["show_dropdown"].toBool())
        result << QObject::tr("List choices (Alt+Down)");
    const auto text = promptText(rule);
    if (!text.isEmpty()) result << text;
    return result.join("\n");
}

ValidationPromptCard::ValidationPromptCard(QWidget *parent) : QLabel(parent) {
    setObjectName("validationPrompt");
    setFocusPolicy(Qt::NoFocus);
    setTextFormat(Qt::PlainText);
    setWordWrap(true);
    setMargin(7);
    setFrameShape(QFrame::StyledPanel);
    setAutoFillBackground(true);
    setBackgroundRole(QPalette::ToolTipBase);
    setForegroundRole(QPalette::ToolTipText);
    setAttribute(Qt::WA_TransparentForMouseEvents);
    hide();
}

void ValidationPromptCard::present(QWidget *viewport, const QRect &cell, const QString &message) {
    if (parentWidget()!=viewport) setParent(viewport);
    setText(message);
    setAccessibleDescription(message);
    setMaximumWidth(qMin(300,viewport->width()));
    adjustSize();
    int y = cell.bottom()+4;
    if (y+height()>viewport->height()) y = cell.top()-height()-4;
    if (y<0) { hide(); return; }
    move(qBound(0,cell.left(),qMax(0,viewport->width()-width())),y);
    show();
    raise();
}

DataValidationDialog::DataValidationDialog(QWidget *parent, QJsonArray target, QJsonObject rule,
                                         bool mixed, bool inspect)
    : QDialog(parent), area(target), initial(rule) {
    setWindowTitle(tr("Data Validation"));
    setObjectName("dataValidationDialog");
    auto *layout = new QVBoxLayout(this);
    auto addr = [](int row,int col){return SheetModel::columnName(col)+QString::number(row);};
    auto range = addr(area[0].toInt(),area[1].toInt())+":"+addr(area[2].toInt(),area[3].toInt());
    layout->addWidget(new QLabel(inspect ? tr("Inspecting %1 (read-only)").arg(range) :
        mixed ? tr("%1 contains different rules. Apply replaces the selected area.").arg(range) :
        tr("Applies to %1").arg(range),this));
    auto *tabs = new QTabWidget(this);
    layout->addWidget(tabs);
    auto tab = [&](const QString &text){
        auto *page = new QWidget(tabs);
        tabs->addTab(page,text);
        return new QFormLayout(page);
    };
    auto combo = [&](const QString &key, const QStringList &labels, const QStringList &keys){
        auto *box = new QComboBox(this);
        box->setObjectName("validation_"+key);
        for (int i=0;i<keys.size();++i) box->addItem(labels[i],keys[i]);
        box->setCurrentIndex(qMax(0,box->findData(rule[key].toString())));
        return box;
    };
    auto check = [&](const QString &key,const QString &text,bool fallback){
        auto *box = new QCheckBox(text,this);
        box->setChecked(rule[key].toBool(fallback));
        box->setObjectName("validation_"+key);
        return box;
    };
    auto line = [&](const QString &key,int limit){
        auto *field = new QLineEdit(rule[key].toString(),this);
        // Validate lengths on submit. QLineEdit truncates pasted text at
        // maxLength, which can silently change a formula.
        field->setMaxLength(4*1024*1024);
        field->setToolTip(tr("Up to %1 characters").arg(limit));
        field->setObjectName("validation_"+key);
        return field;
    };
    auto *settings = tab(tr("Settings"));
    type = combo("type",{tr("Any value"),tr("Whole number"),tr("Decimal"),tr("List"),tr("Date"),tr("Time"),tr("Text length"),tr("Custom")},
                {"any","whole","decimal","list","date","time","text_length","custom"});
    comparison = combo("operator",{tr("Between"),tr("Not between"),tr("Equal to"),tr("Not equal to"),
        tr("Greater than"),tr("Less than"),tr("Greater than or equal to"),tr("Less than or equal to")},
        {"between","not_between","equal","not_equal","greater_than","less_than","greater_than_or_equal","less_than_or_equal"});
    settings->addRow(tr("&Allow"),type);
    settings->addRow(tr("&Data"),comparison);
    first=line("formula1",8192);
    second=line("formula2",8192);
    auto *label=new QLabel(this);
    label->setBuddy(first);
    settings->addRow(label,first);
    settings->addRow(tr("Ma&ximum"),second);
    settings->addRow(allowBlank=check("allow_blank",tr("Ignore blank"),true));
    settings->addRow(dropdown=check("show_dropdown",tr("In-cell dropdown"),true));
    auto update = [this,settings,label]{
        const auto kind=type->currentData().toString();
        const bool cmp=kind!="any" && kind!="custom" && kind!="list";
        const bool two=cmp && comparison->currentIndex()<2;
        settings->setRowVisible(comparison,cmp);
        settings->setRowVisible(first,kind!="any");
        settings->setRowVisible(second,two);
        settings->setRowVisible(dropdown,kind=="list");
        label->setText(kind=="list"?tr("Source"):kind=="custom"?tr("Formula"):two?tr("Minimum"):tr("Value"));
        first->setPlaceholderText(kind=="list"?tr("Open,Closed or =Lists!$A$1:$A$10"):
                                  kind=="custom"?tr("=B2>A2"):tr("Value or formula"));
    };
    connect(type,&QComboBox::currentIndexChanged,this,update);
    connect(comparison,&QComboBox::currentIndexChanged,this,update);
    update();
    auto message = [&](const QString &key){
        auto *field = new QPlainTextEdit(rule[key].toString(),this);
        field->setObjectName("validation_"+key);
        field->setMaximumHeight(100);
        return field;
    };
    auto *help=tab(tr("Input Message"));
    help->addRow(showPrompt=check("show_input_message",tr("Show input message when cell is selected"),false));
    help->addRow(tr("Title (64)"),promptTitle=line("prompt_title",64));
    help->addRow(tr("Message (1024)"),prompt=message("prompt"));
    auto *errors=tab(tr("Error Alert"));
    errors->addRow(showAlert=check("show_error_message",tr("Show custom alert for invalid data"),true));
    severity=combo("error_style",{tr("Stop"),tr("Warning"),tr("Information")},{"stop","warning","information"});
    errors->addRow(tr("Style"),severity);
    errors->addRow(tr("Title (64)"),alertTitle=line("error_title",64));
    errors->addRow(tr("Message (1024)"),alert=message("error"));
    errors->addRow(new QLabel(tr("Stop blocks invalid entries even with the alert hidden."),this));
    auto *buttons=new QDialogButtonBox(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,this);
    auto *remove=buttons->addButton(tr("Clear All"),QDialogButtonBox::ResetRole);
    remove->setToolTip(tr("Remove validation from the selection. Keep cell values."));
    layout->addWidget(buttons);
    if (inspect) {
        for (int i=0;i<tabs->count();++i) tabs->widget(i)->setEnabled(false);
        remove->setEnabled(false);
        buttons->button(QDialogButtonBox::Ok)->setEnabled(false);
    }
    connect(remove,&QPushButton::clicked,this,[this]{ clear=true; accept(); });
    connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
    connect(buttons,&QDialogButtonBox::accepted,this,[this,tabs]{
        auto warn=[this,tabs](QWidget *field,const QString &message){
            tabs->setCurrentWidget(field->parentWidget());
            QMessageBox::warning(this,windowTitle(),message);
            field->setFocus();
        };
        for(auto *field:{first,second}) {
            if(!field->isHidden() && (field->text().toUcs4().size()>8192 || field->text().trimmed().isEmpty()))
                return warn(field,tr("Enter a value of 1 to 8192 characters."));
        }
        for(auto *field:{promptTitle,alertTitle}) {
            if(field->text().toUcs4().size()>64)
                return warn(field,tr("Titles can contain up to 64 characters."));
        }
        for(auto *field:{prompt,alert}) {
            if(field->toPlainText().toUcs4().size()>1024)
                return warn(field,tr("Messages can contain up to 1024 characters."));
        }
        clear=false;
        accept();
    });
    resize(450,340);
}

QJsonObject DataValidationDialog::operation() const {
    if(clear) return {{"action","validation_delete"},{"r1",area[0]},{"c1",area[1]},{"r2",area[2]},{"c2",area[3]}};
    const auto kind=type->currentData().toString();
    auto optionalText=[](const QString &text){
        return text.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(text);
    };
    QJsonObject op{{"action","validation_set"},{"type",kind},{"ranges",QJsonArray{QJsonValue(area)}},
        {"allow_blank",allowBlank->isChecked()},{"show_dropdown",dropdown->isChecked()},
        {"show_input_message",showPrompt->isChecked()},{"prompt_title",optionalText(promptTitle->text())},
        {"prompt",optionalText(prompt->toPlainText())},{"show_error_message",showAlert->isChecked()},
        {"error_style",severity->currentData().toString()},{"error_title",optionalText(alertTitle->text())},
        {"error",optionalText(alert->toPlainText())}};
    if (kind!="any") op["formula1"]=first->text();
    if (kind!="any" && kind!="custom" && kind!="list") {
        op["operator"]=comparison->currentData().toString();
        if (comparison->currentIndex()<2) op["formula2"]=second->text();
    }
    if (initial["ranges"].toArray()==QJsonArray{QJsonValue(area)}) op["id"]=initial["id"];
    if (initial.contains("anchor") && initial["type"]==kind &&
        (!op.contains("formula1") || initial["formula1"]==op.value("formula1")) &&
        (!op.contains("formula2") || initial["formula2"]==op.value("formula2")))
        op["anchor"]=initial["anchor"];
    return op;
}

void MainWindow::setupValidationGrid() {
    m_listTrigger = new QToolButton(m_grid->viewport());
    m_listTrigger->setObjectName("validationDropdown");
    m_listTrigger->setAccessibleName(tr("List choices"));
    m_listTrigger->setArrowType(Qt::DownArrow);
    m_listTrigger->setFocusPolicy(Qt::NoFocus);
    m_listTrigger->hide();
    m_promptCard = new ValidationPromptCard(m_grid->viewport());
    m_auditTimer = new QTimer(this);
    m_auditTimer->setObjectName("validationAuditTimer");
    m_auditTimer->setInterval(350);
    m_auditTimer->setSingleShot(true);
    connect(m_auditTimer,&QTimer::timeout,this,[this]{auditPage();});
    connect(m_listTrigger,&QToolButton::clicked,this,&MainWindow::validationChoices);
    auto *choices = new QAction(tr("List choices"),this);
    choices->setShortcut(QKeySequence(Qt::ALT | Qt::Key_Down));
    choices->setShortcutContext(Qt::WidgetShortcut);
    connect(choices,&QAction::triggered,this,&MainWindow::validationChoices);
    auto views=m_frozenTop->views();
    views.append(m_grid);
    for (auto *view:views) {
        view->addAction(choices);
        for (auto *bar:{view->horizontalScrollBar(),view->verticalScrollBar()})
            connect(bar,&QScrollBar::valueChanged,this,&MainWindow::updateValidationCue);
        for (auto *header:{view->horizontalHeader(),view->verticalHeader()})
            connect(header,&QHeaderView::geometriesChanged,this,&MainWindow::updateValidationCue);
    }
    connect(m_grid->selectionModel(),&QItemSelectionModel::currentChanged,this,[this]{
        ++m_choicesGeneration;
        updateValidationCue();
    });
    connect(m_model,&QAbstractItemModel::modelAboutToBeReset,this,[this]{
        ++m_choicesGeneration;
        m_listTrigger->hide();
        m_promptCard->hide();
    });
    connect(m_client,&RestClient::configured,this,[this]{
        ++m_rulesGeneration;
        m_auditActive=false;
        cancelAudit();
        m_validationBanner->clearBanner();
    });
}

void MainWindow::repaintValidationViews() {
    m_grid->viewport()->update();
    for (auto *view:m_frozenTop->views()) view->viewport()->update();
}

void MainWindow::fetchValidations() {
    const auto gen=++m_rulesGeneration;
    const auto target=targetContext();
    cancelAudit();
    if (m_model->workbook()!=m_auditWorkbook || m_model->sheet()!=m_auditSheet) m_auditActive=false;
    if (m_warningState!=m_model->state() || m_warningWorkbook!=m_model->workbook())
        m_validationBanner->clearBanner();
    m_rulesReady=m_info["format_version"].toInt()<15;
    m_model->validations.setRules({});
    updateValidationCue();
    if (!m_validationAvailable || m_rulesReady || m_model->workbook().isEmpty()) return;
    m_client->request(base()+"/validations",{{"sheet",target["sheet"]},{"expected_state",target["expected_state"]}},
        [this,gen,target](QJsonObject response,QString error){
            if(gen!=m_rulesGeneration || !matchesTarget(target)) return;
            if(!error.isEmpty()) {issue(error); return;}
            if(response["state"]!=target["expected_state"]) return;
            m_rulesReady=true;
            m_model->validations.setRules(response["rules"].toArray());
            repaintValidationViews();
            updateValidationCue();
            if(m_auditActive) m_auditTimer->start();
        });
}

void MainWindow::updateValidationCue() {
    if (!m_promptCard) return;
    m_promptCard->hide();
    m_listTrigger->hide();
    auto index=m_grid->currentIndex();
    if(!index.isValid() || !m_rulesReady || !m_validationAvailable) return;
    const int row=m_model->sourceRow(index.row())+1, col=index.column()+1;
    const auto rule=m_model->validations.ruleAt(row,col);
    if(rule.isEmpty()) return;
    const bool top=index.row()<m_frozenTop->frozenRows();
    const bool left=index.column()<m_frozenTop->frozenColumns();
    auto *view=top || left ? m_frozenTop->views().at(top && left?2:top?0:1) : m_grid;
    auto *port=view->viewport();
    auto rect=view->visualRect(view->model()->index(index.row(),index.column()));
    if (!port->rect().intersects(rect) || activeCellEditor()) return;
    if (rule["type"]=="list" && rule["show_dropdown"].toBool() && !m_info["readonly"].toBool()) {
        const int filter=m_model->sheetTablesIndex().cellCue(row,col).hasFilterChevron?20:0;
        if (rect.width()>=16+filter) {
            if (m_listTrigger->parentWidget()!=port) m_listTrigger->setParent(port);
            m_listTrigger->setGeometry(rect.right()-15-filter,rect.center().y()-8,16,16);
            m_listTrigger->show();
            m_listTrigger->raise();
        }
    }
    auto message=promptText(rule);
    if(!message.isEmpty()) m_promptCard->present(port,rect,message);
}

void MainWindow::editValidation() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_relationalActive) return;
    if (!m_validationAvailable || !m_rulesReady) { issue(tr("Validation rules are unavailable. Refresh the sheet.")); return; }
    captureGridDraft(false);
    if (!resolveDraft() || m_busy || m_unknown || !m_rulesReady) return;
    const auto idx=m_grid->currentIndex();
    if (!idx.isValid()) return;
    const int row=m_model->sourceRow(idx.row())+1,col=idx.column()+1;
    QJsonArray area{row,col,row,col};
    const auto ranges=m_grid->selectionModel()->selection();
    bool inspect=m_info["readonly"].toBool() || m_model->projected() || ranges.size()>1;
    if(!inspect && !ranges.isEmpty()) {
        const auto &r=ranges.first();
        area={r.top()+1,r.left()+1,r.bottom()+1,r.right()+1};
    }
    const auto rule=m_model->validations.ruleAt(row,col);
    const auto target=targetContext();
    auto *dialog=new DataValidationDialog(this,area,rule,m_model->validations.mixed(area,rule),inspect);
    connect(dialog,&QDialog::rejected,dialog,&QObject::deleteLater);
    dialog->setWindowModality(Qt::WindowModal);
    connect(dialog,&QDialog::accepted,this,[this,dialog,target,inspect,idx,ranges]{
        if(inspect) { dialog->deleteLater(); return; }
        if(!matchesTarget(target) || idx!=m_grid->currentIndex() || ranges!=m_grid->selectionModel()->selection()) { dialog->deleteLater(); issue(tr("Selection changed. Review validation again.")); return; }
        auto command=dialog->operation();
        auto id=submit(command);
        if(id.isEmpty()) { dialog->open(); return; }
        m_validationDialog=dialog;
    });
    dialog->open();
}

void MainWindow::validationChoices() {
    const auto idx=m_grid->currentIndex();
    if(!idx.isValid() || m_busy || m_unknown || m_info["readonly"].toBool() || !m_rulesReady) return;
    const int row=m_model->sourceRow(idx.row())+1,col=idx.column()+1;
    const auto rule=m_model->validations.ruleAt(row,col);
    if(rule["type"]!="list" || !rule["show_dropdown"].toBool()) return;
    captureGridDraft(false);
    if(!resolveDraft() || idx!=m_grid->currentIndex() || m_busy || m_unknown) return;
    const auto target=targetContext();
    const auto gen=++m_choicesGeneration;
    m_client->request(base()+"/validations/choices",
        {{"sheet",target["sheet"]},{"expected_state",target["expected_state"]},{"row",row},{"col",col},{"limit",1000}},
        [this,target,gen,row,col,rule](QJsonObject result,QString error){
            if (gen!=m_choicesGeneration || !matchesTarget(target) || m_busy || m_unknown) return;
            if(!error.isEmpty()) { issue(error); return; }
            if(result["rule_id"]!=rule["id"] || result["state"]!=target["expected_state"]) return;
            if(result["source_error"].isString()) { issue(result["source_error"].toString()); return; }
            auto *menu=new QMenu(m_grid);
            menu->setObjectName("validationChoices");
            menu->setAttribute(Qt::WA_DeleteOnClose);
            for(const auto &choice:result["choices"].toArray()) {
                auto item=choice.toObject();
                auto *act=menu->addAction(item["display"].toString().replace("&","&&"));
                if(item["kind"]=="error") act->setEnabled(false);
                connect(act,&QAction::triggered,this,[this,item,gen,target,row,col]{
                    if(gen!=m_choicesGeneration || !matchesTarget(target) || m_busy || m_unknown) return;
                    const auto val=item["value"];
                    const auto kind=item["kind"].toString();
                    const auto text=val.isDouble()?QString::number(val.toDouble(),'g',17):
                        val.isBool()?(val.toBool()?QStringLiteral("TRUE"):QStringLiteral("FALSE")):val.toString();
                    emit m_model->editRequested(row,col,text,kind);
                });
            }
            if (menu->isEmpty()) menu->addAction(tr("No choices"))->setEnabled(false);
            if (result["truncated"].toBool()) menu->addAction(tr("More choices exist. Type a value to enter it."))->setEnabled(false);
            menu->popup(m_listTrigger->isVisible()?m_listTrigger->mapToGlobal(QPoint(0,16)):
                        m_grid->viewport()->mapToGlobal(m_grid->visualRect(m_grid->currentIndex()).bottomLeft()));
        });
}

void MainWindow::cancelAudit() {
    ++m_auditGeneration;
    if(m_auditTimer) m_auditTimer->stop();
    RestClient::cancel(m_auditReply);
    m_auditReply=nullptr;
    if (!m_model->validations.circles.isEmpty()) {
        m_model->validations.circles.clear();
        repaintValidationViews();
    }
}

void MainWindow::auditPage(QJsonObject after) {
    if(!m_auditActive || m_unknown || m_model->workbook()!=m_auditWorkbook || m_model->sheet()!=m_auditSheet) return;
    if(m_auditReply) return;
    if(m_busy) {
        // Resume from the first page after an edit, without partial results.
        if(!after.isEmpty()) cancelAudit();
        m_auditTimer->start();
        return;
    }
    m_auditTimer->stop();
    const auto gen=++m_auditGeneration;
    const auto target=targetContext();
    QJsonObject request{{"sheet",target["sheet"]},{"expected_state",target["expected_state"]},
                        {"limit",qMin(200,1000-int(m_model->validations.circles.size()))}};
    if(!after.isEmpty()) request["after"]=after;
    m_status->setText(tr("Checking for invalid data…"));
    m_auditReply=m_client->request(base()+"/validations/audit",request,[this,target,gen,after](QJsonObject page,QString error){
        if(gen!=m_auditGeneration) return;
        m_auditReply=nullptr;
        if(!matchesTarget(target) || !m_auditActive) return;
        if(!error.isEmpty() || page["state"]!=target["expected_state"]) {
            cancelAudit();
            if(!error.isEmpty() && page["code"]=="STALE_STATE" && !m_auditRetried) {
                m_auditRetried=true;
                refresh();
            } else if(!error.isEmpty() && page["code"]=="CALCULATION_PENDING") {
                m_status->setText(tr("Checking invalid data after calculation…"));
                QTimer::singleShot(1000,this,[this,retry=m_auditGeneration]{
                    if(retry==m_auditGeneration) auditPage();
                });
            } else {
                m_auditActive=false;
                m_auditRetried=false;
                m_status->setText(tr("Validation audit failed"));
                issue(error.isEmpty()?tr("Validation audit returned a different workbook state."):error);
            }
            return;
        }
        auto &cells=m_model->validations.circles;
        for(const auto &v:page["violations"].toArray()) {
            auto item=v.toObject();
            cells.insert({item["row"].toInt(),item["col"].toInt()});
        }
        repaintValidationViews();
        const auto next=page["next_cursor"].toObject();
        const bool more=page["has_more"].toBool();
        if(more && !next.isEmpty() && next!=after && cells.size()<1000) {
            auditPage(next);
            return;
        }
        const bool partial=more || page["truncated_reason"].isString();
        m_status->setText((partial?tr("Partial audit · %1 invalid cells shown"):tr("%1 invalid cells")).arg(cells.size()));
        m_auditRetried=false;
    });
}

void MainWindow::validationReceipt(const QJsonObject &result) {
    const bool committed=result["outcome"]=="committed";
    if(m_validationDialog) {
        auto *dialog=m_validationDialog.data();
        m_validationDialog=nullptr;
        if(committed || result["code"]=="STALE_STATE") dialog->deleteLater();
        else dialog->open();
    }
    if (committed) m_validationBanner->clearBanner();
    const auto entries=result[committed?"validation_warnings":"validation_errors"].toArray();
    if(entries.isEmpty()) return;
    const auto item=entries.first().toObject();
    const bool show=item["show_error_message"].toBool();
    QString title=show?item["error_title"].toString():QString();
    if(title.isEmpty()) title=tr("Data validation");
    const auto location=item["sheet"].toString()+"!"+SheetModel::columnName(item["col"].toInt())+QString::number(item["row"].toInt());
    auto detail=show?item["error"].toString():QString();
    if(detail.isEmpty()) detail=tr("The value does not meet the validation rule.");
    auto text=location+" · "+detail;
    const auto count=result[committed?"validation_warning_count":"violation_count"].toInt();
    if(count>1) text+=tr(" (%1 violations)").arg(count);
    if(!committed) {
        // macOS sheets can hide window titles. Keep the configured title
        // in the visible plain-text message on every platform.
        auto *box=new QMessageBox(QMessageBox::Warning,tr("Data validation"),title+"\n"+text,
                                  QMessageBox::Ok,this);
        box->setObjectName("validationFailed");
        box->setAttribute(Qt::WA_DeleteOnClose);
        box->setTextFormat(Qt::PlainText);
        box->open();
        return;
    }
    QList<InlineBanner::ButtonSpec> buttons;
    bool warning=false;
    for(const auto &v:entries) if(v.toObject()["error_style"]=="warning") warning=true;
    m_warningState=result["state"].toString();
    m_warningWorkbook=m_model->workbook();
    if(warning && !m_info["readonly"].toBool()) buttons.append({"undo",tr("Undo"),"undoValidationWarning"});
    buttons.append({"dismiss",tr("Dismiss"),"dismissValidationWarning"});
    m_validationBanner->showBanner(warning?InlineBanner::Tone::Warning:InlineBanner::Tone::Info,
                                   "rules",title+" · "+text,buttons);
}
