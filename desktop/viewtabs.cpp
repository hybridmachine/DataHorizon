// SPDX-License-Identifier: GPL-3.0-only
// The tabs of open views beside the sheet tabs, and the commands that lead to a view. While a view or the table workbench
// is shown, sheetCovered() is true: no command may act on the sheet behind it.
#include "mainwindow.h"
#include "chartlayer.h"
#include "chartpanel.h"
#include "commandband.h"
#include "gridchrome.h"
#include "queryworkbench.h"
#include "relationalworkbench.h"
#include "uiicons.h"
#include "viewdialogs.h"
#include "viewtab.h"
#include "viewwizard.h"
#include <QApplication>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QKeyEvent>
#include <QLabel>
#include <QMenu>
#include <QPushButton>
#include <QScrollBar>
#include <QStackedWidget>
#include <QTabBar>
#include <QTableView>
#include <QToolBar>
#include <QVBoxLayout>
#include <utility>

void MainWindow::setupViewTabs(QWidget *strip,QHBoxLayout *layout) {
    m_viewTabs=new QTabBar(strip);m_viewTabs->setObjectName("viewTabs");m_viewTabs->setAccessibleName(tr("Open views"));m_viewTabs->setTabsClosable(true);m_viewTabs->setIconSize(QSize(14,14));
    GridChrome::styleSheetTabBar(m_viewTabs,nullptr);m_viewTabs->setStyleSheet(m_viewTabs->styleSheet()+"QTabBar[dhSheetTabBar=\"true\"]::tab{max-width:200px;}");m_viewTabs->hide();layout->addWidget(m_viewTabs);
    // Each bar has a current tab, also while the other one decides what is shown. So clicking it again must work as well.
    const auto shown=[this](int index){if(index>=0 && index<m_viewTabs->count())showViewTab(viewTabAt(index));};
    connect(m_viewTabs,&QTabBar::currentChanged,this,shown);connect(m_viewTabs,&QTabBar::tabBarClicked,this,shown);
    connect(m_tabs,&QTabBar::tabBarClicked,this,[this](int index){if(index>=0 && m_viewTab && QApplication::mouseButtons()!=Qt::RightButton)showViewTab(nullptr);});
    connect(m_viewTabs,&QTabBar::tabCloseRequested,this,[this](int index){closeViewTab(viewTabAt(index));});
    m_viewTabs->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_viewTabs,&QWidget::customContextMenuRequested,this,[this](const QPoint &position){
        const int index=m_viewTabs->tabAt(position);auto *tab=viewTabAt(index<0?m_viewTabs->currentIndex():index);if(!tab)return;
        QMenu menu(this);menu.setObjectName("viewTabMenu");menu.addActions({tab->findChild<QAction *>("editViewAction"),tab->findChild<QAction *>("closeViewTabAction")});
        auto *others=menu.addAction(tr("Close all views"));others->setObjectName("closeAllViewsAction");connect(others,&QAction::triggered,this,&MainWindow::closeViewTabs);
        menu.exec(m_viewTabs->mapToGlobal(position));});
    for(auto *bar:{m_tabs,m_viewTabs})bar->installEventFilter(this);
}

bool MainWindow::viewTabKey(QObject *object,const QKeyEvent *event) {
    const int key=event->key();
    if((object!=m_tabs && object!=m_viewTabs) || (key!=Qt::Key_Return && key!=Qt::Key_Enter && key!=Qt::Key_Space))return false;
    showViewTab(object==m_viewTabs?viewTabAt(m_viewTabs->currentIndex()):nullptr);
    if(m_viewTab)m_viewTab->setFocus(Qt::OtherFocusReason);else m_grid->setFocus(Qt::OtherFocusReason);
    return true;
}

ViewTab *MainWindow::viewTabAt(int index) const {
    const auto id=m_viewTabs->tabData(index).toString();
    for(auto *tab:m_sheetStack->findChildren<ViewTab *>(QString(),Qt::FindDirectChildrenOnly))if(!id.isEmpty() && tab->id()==id)return tab;
    return nullptr;
}

void MainWindow::showViewTab(ViewTab *tab,bool refresh) {
    if(tab==m_viewTab){if(tab && refresh)tab->activate(true);return;}
    if(m_busy || m_unknown || (tab && m_info.isEmpty())){markViewTabs();return;}
    if(tab && !sheetCovered() && m_chartPanel) {
        // Text that was typed in the panel of a chart is saved when its field loses the focus. The view follows the save.
        if(auto *focus=QApplication::focusWidget();focus && m_chartPanel->isAncestorOf(focus))focus->clearFocus();
        if(m_busy){m_viewToOpen=tab->id();markViewTabs();return;}
    }
    if(tab && !m_viewTab) {
        // What was typed in a cell has to be decided before its sheet disappears.
        if(m_formulaCrossSheet || m_externalPicking || m_pickingReference){issue(tr("Finish or cancel the reference first. Then open the view."));markViewTabs();return;}
        captureGridDraft(false);if(!resolveDraft()){markViewTabs();return;}
        cancelChartPick();cancelFormatPainter();hideFunctionHelper(true);
    }
    const bool covered=sheetCovered();auto *before=std::exchange(m_viewTab,tab);
    if(before)before->suspend();
    m_sheetStack->setCurrentIndex(tab?m_sheetStack->indexOf(tab):0);
    if(tab)for(int i=0;i<m_viewTabs->count();++i)if(m_viewTabs->tabData(i).toString()==tab->id()){const QSignalBlocker block(m_viewTabs);m_viewTabs->setCurrentIndex(i);}
    markViewTabs();coverChanged(covered);
    if(tab && !m_relationalActive){tab->activate(refresh);tab->setFocus(Qt::OtherFocusReason);}
    setBusy(m_busy);updateNavigatorSnapshot();
}

void MainWindow::markViewTabs() {
    // Only the bar that decides what is shown marks its current tab.
    for(auto *bar:{m_tabs,m_viewTabs})GridChrome::setTabBarActive(bar,(bar==m_viewTabs)==(m_viewTab!=nullptr));
    m_viewTabs->setVisible(m_viewTabs->count()>0);
}

void MainWindow::coverChanged(bool before) {
    const bool covered=sheetCovered();
    if(covered && !before){m_toolbarWasVisible=m_toolbar && !m_toolbar->isHidden();stopCalculationStatusPolling(true);}
    if(m_toolbar && covered!=before)m_toolbar->setVisible(!covered && m_toolbarWasVisible);
    if(m_formulaBar)m_formulaBar->setVisible(!covered);
    if(m_commandBand) {
        m_commandBand->setWorkspaceMode(m_relationalActive?CommandBand::WorkspaceMode::TablesAndSql:CommandBand::WorkspaceMode::Sheets);
        const bool chart=!covered && m_charts && !m_charts->selectedChart().isEmpty();
        m_commandBand->setContextTab(m_relationalActive?CommandBand::ContextTab::TableAndSql:chart?CommandBand::ContextTab::ChartDesign:CommandBand::ContextTab::None,m_relationalActive || chart);
    }
    // The grid forgets its place while it holds no cells. People go back and forth between a sheet and its views.
    if(covered && !before) {
        const auto current=m_grid->currentIndex();const auto selection=m_grid->selectionModel()->selection();
        m_coverPlace={m_model->sheet(),current.isValid()?QPoint(current.column(),current.row()):QPoint(-1,-1),selection.size()==1?QRect(QPoint(selection[0].left(),selection[0].top()),QPoint(selection[0].right(),selection[0].bottom())):QRect(),
            QPoint(m_grid->horizontalScrollBar()->value(),m_grid->verticalScrollBar()->value())};
    }
    m_model->setSuspended(covered);
    if(!covered && !m_info.isEmpty()) {
        restoreViewState();applySheetSpans();startCalculationStatusPolling({},true);
        if(const auto place=std::exchange(m_coverPlace,{});before && place.current.x()>=0 && place.sheet==m_model->sheet() && !m_model->projected()) {
            m_grid->setCurrentIndex(m_model->index(place.current.y(),place.current.x()));
            if(place.selection.isValid())m_grid->selectionModel()->select(QItemSelection(m_model->index(place.selection.top(),place.selection.left()),m_model->index(place.selection.bottom(),place.selection.right())),QItemSelectionModel::ClearAndSelect);
            m_grid->horizontalScrollBar()->setValue(place.scroll.x());m_grid->verticalScrollBar()->setValue(place.scroll.y());
        }
    }
    for(auto *menu:m_sheetMenus)menu->setEnabled(!covered);
    updateListSummary();
}

bool MainWindow::showSheet(const QString &id) {
    if(m_busy || m_unknown || m_info.isEmpty())return false;
    if(m_relationalActive)showRelational(false);
    if(m_relationalActive)return false;
    showViewTab(nullptr);
    for(int i=0;i<m_tabs->count();++i)if(m_tabs->tabData(i).toString()==id)m_tabs->setCurrentIndex(i);
    return id.isEmpty() || m_model->sheet()==id;
}

void MainWindow::openView(const QString &id) {
    if(id.isEmpty() || m_info.isEmpty() || m_unknown)return;
    // A notice appears before the workbook has been read again.
    if(m_busy){m_viewToOpen=id;return;}
    if(m_relationalActive)showRelational(false);
    if(m_relationalActive)return;
    int index=0;while(index<m_viewTabs->count() && m_viewTabs->tabData(index).toString()!=id)++index;
    if(index==m_viewTabs->count()) {
        QJsonObject view;for(const auto &value:m_info["views"].toArray())if(value.toObject()["id"].toString()==id)view=value.toObject();
        if(view.isEmpty()){issue(tr("This view is no longer in the workbook. Refresh and try again."));return;}
        auto *tab=new ViewTab(m_client,id,m_sheetStack);m_sheetStack->addWidget(tab);
        {const QSignalBlocker block(m_viewTabs);m_viewTabs->addTab(UiIcons::icon("eye"),view["name"].toString());m_viewTabs->setTabData(index,id);}
        // macOS puts the button on the left.
        for(const auto side:{QTabBar::LeftSide,QTabBar::RightSide})if(auto *close=m_viewTabs->tabButton(index,side))close->setAccessibleName(tr("Close view"));
        connect(tab,&ViewTab::titleChanged,this,[this,tab]{for(int i=0;i<m_viewTabs->count();++i)if(m_viewTabs->tabData(i).toString()==tab->id()){m_viewTabs->setTabText(i,tab->title().replace('&',"&&"));m_viewTabs->setTabToolTip(i,tr("View: %1").arg(tab->title()));}});
        connect(tab,&ViewTab::closeRequested,this,[this,tab]{closeViewTab(tab);});
        connect(tab,&ViewTab::editRequested,this,[this,id]{editView(id);});
        connect(tab,&ViewTab::repairRequested,this,[this,id]{showAttention({id});});
        connect(tab,&ViewTab::chartRequested,this,[this,tab]{chartFromView(tab);});
        connect(tab,&ViewTab::issue,this,&MainWindow::issue);
        tab->bind(m_info);
    }
    showViewTab(viewTabAt(index),true);
}

void MainWindow::closeViewTab(ViewTab *tab) {
    if(!tab)return;
    const bool shown=tab==m_viewTab;
    if(shown){showViewTab(nullptr);if(m_viewTab==tab)return;}
    {const QSignalBlocker block(m_viewTabs);for(int i=m_viewTabs->count()-1;i>=0;--i)if(m_viewTabs->tabData(i).toString()==tab->id())m_viewTabs->removeTab(i);}
    m_sheetStack->removeWidget(tab);tab->hide();tab->setParent(nullptr);tab->deleteLater();markViewTabs();
    if(shown)m_grid->setFocus(Qt::OtherFocusReason);
}

void MainWindow::closeViewTabs() {
    while(m_viewTabs->count()) {
        const int count=m_viewTabs->count();closeViewTab(viewTabAt(count-1));
        if(m_viewTabs->count()==count)return;  // The window is busy.
    }
}

void MainWindow::bindViewTabs() {
    // The same file gets another handle after a restart of the service. Its open views stay. Another file starts without any.
    const auto workbook=m_info["workbook_id"].toString();
    if(workbook!=m_viewTabsWorkbook) {
        const bool covered=sheetCovered();m_viewTab=nullptr;m_viewTabsWorkbook=workbook;m_sheetStack->setCurrentIndex(0);closeViewTabs();
        if(covered!=sheetCovered())coverChanged(covered);
    }
    for(int i=0;i<m_viewTabs->count();++i)if(auto *tab=viewTabAt(i))tab->bind(m_info);
}

// ---- Making a view ------------------------------------------------------------------------------

void MainWindow::openWizard(const ViewDraft &draft,bool fromEditor) {
    if(m_unknown || m_info.isEmpty() || m_wizard)return;
    // A text that was typed in a cell or for a chart is decided first. The wizard follows when it is saved.
    if(!sheetCovered() && !m_busy) {
        if(auto *focus=QApplication::focusWidget();focus && m_chartPanel && m_chartPanel->isAncestorOf(focus))focus->clearFocus();
        if(!m_busy){captureGridDraft(false);if(!resolveDraft() && !m_busy)return;}
    }
    if(m_busy){m_wizardToOpen=[this,draft,fromEditor]{openWizard(draft,fromEditor);};return;}
    auto *wizard=new ViewWizard(m_client,draft,this);m_wizard=wizard;wizard->setAttribute(Qt::WA_DeleteOnClose);
    connect(wizard,&ViewWizard::submitRequested,this,[this,wizard](const QJsonObject &operation){wizard->submitted(submit(operation));});
    connect(this,&MainWindow::operationReceipt,wizard,&ViewWizard::operationReceipt);
    connect(wizard,&ViewWizard::refreshRequested,this,[this]{refresh();});connect(wizard,&ViewWizard::restartRequested,this,&MainWindow::restartService);
    connect(wizard,&ViewWizard::saved,this,[this,fromEditor](const QString &view){if(fromEditor && m_relationalActive)m_relational->queries()->showSaved(view);else openView(view);});
    connect(wizard,&ViewWizard::rangeRequested,this,[this,wizard]{wizard->reject();if(sheetCovered())showSheet();querySelection();});
    wizard->setCatalog(m_sqlCatalog);wizard->bind(m_info);wizard->open();
}

// Every "New view" command comes through this function.
void MainWindow::newView() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(m_info["readonly"].toBool()){issue(tr("This workbook is open read-only, so it cannot get a new view."));return;}
    openWizard({});
}

bool MainWindow::showSqlEditor() {
    if(m_busy || m_unknown || m_info.isEmpty())return false;
    if(!m_relationalActive)showRelational(true);
    if(!m_relationalActive)return false;
    m_relational->showSql();return true;
}

void MainWindow::chartFromView(ViewTab *tab) {
    if(m_busy || m_unknown || m_info["readonly"].toBool())return;
    QDialog dialog(this);dialog.setObjectName("viewChartDialog");dialog.setWindowTitle(tr("Create chart from %1").arg(tab->name()));dialog.setMinimumWidth(400);
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);connect(tab,&QObject::destroyed,&dialog,&QDialog::reject);
    auto *layout=new QVBoxLayout(&dialog);auto *form=new QFormLayout;auto *about=new QLabel(tr("The chart always shows the present rows of the view. It is placed at the current cell of the sheet."));about->setWordWrap(true);layout->addWidget(about);layout->addLayout(form);
    auto *type=new QComboBox;type->setObjectName("viewChartType");
    for(const auto &[key,name]:{std::pair{"column",tr("Column")},std::pair{"bar",tr("Bar")},std::pair{"line",tr("Line")},std::pair{"area",tr("Area")},std::pair{"pie",tr("Pie")},std::pair{"scatter",tr("Scatter")}})type->addItem(name,QString(key));
    form->addRow(tr("Type"),type);
    auto *sheet=new QComboBox;sheet->setObjectName("viewChartSheet");for(int i=0;i<m_tabs->count();++i)sheet->addItem(m_tabs->tabText(i),m_tabs->tabData(i));
    sheet->setCurrentIndex(sheet->findData(m_model->sheet()));form->addRow(tr("Sheet"),sheet);
    auto *problem=new QLabel;problem->setObjectName("viewChartProblem");problem->setTextFormat(Qt::PlainText);problem->setWordWrap(true);problem->hide();layout->addWidget(problem);layout->addStretch(1);
    auto *buttons=new QDialogButtonBox(QDialogButtonBox::Cancel);auto *create=buttons->addButton(tr("Create chart"),QDialogButtonBox::AcceptRole);create->setObjectName("createViewChart");create->setDefault(true);layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    QJsonObject spec;const QPointer<ViewTab> view(tab);
    const auto listed=tr("This sheet shows a sorted or filtered list, which cannot take a chart. Choose Clear Filter above the sheet first, or choose another sheet.");
    // The service proposes the columns, and says here when the view has none for this chart.
    connect(create,&QPushButton::clicked,&dialog,[&]{
        create->setEnabled(false);problem->hide();
        const auto fail=[&](const QString &text){problem->setText(text);problem->setAccessibleName(text);problem->show();create->setEnabled(true);dialog.adjustSize();};
        if(sheet->currentData().toString()==m_model->sheet() && m_model->projected()){fail(listed);return;}
        if(view->job().isEmpty()){fail(tr("The view is being read. Try again in a moment."));return;}
        m_client->requestFor(&dialog,base()+"/charts/suggest",{{"expected_state",m_info["state"]},{"job_id",view->job()},{"type",type->currentData().toString()}},[&,fail](QJsonObject result,QString error){
            // Another client changed something since the window last read the workbook.
            if(result["code"]=="STALE_STATE"){refresh();error=tr("The workbook was changed elsewhere and has been read again. Choose Create chart once more.");}
            if(!error.isEmpty()){fail(error);return;}
            spec=result["spec"].toObject();dialog.accept();
        });
    });
    type->setFocus();
    if(dialog.exec()!=QDialog::Accepted)return;
    if(!showSheet(sheet->currentData().toString())){issue(tr("The chart was not created, because its sheet could not be shown. Choose Create chart again."));return;}
    if(m_model->projected()){issue(listed);return;}
    const auto cell=m_grid->currentIndex();
    auto operation=targetContext();m_chartInsertTarget=operation;operation["action"]="chart_create";operation["spec"]=spec;
    operation["anchor"]=QJsonObject{{"row",cell.isValid()?cell.row()+1:1},{"col",cell.isValid()?cell.column()+1:1}};
    const auto target=m_chartInsertTarget;m_pendingChartSelect=submit(operation);
    if(!m_pendingChartSelect.isEmpty())m_chartInsertTarget=target;
}
