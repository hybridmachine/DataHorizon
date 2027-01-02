// SPDX-License-Identifier: GPL-3.0-only
#include "mainwindow.h"
#include "keyboardgrid.h"
#include "servicepaths.h"
#include "frozenpanes.h"
#include "chartlayer.h"
#include "chartpanel.h"
#include "chartspec.h"
#include "listcriteriadialog.h"
#include "namedlistviews.h"
#include "functionhelp.h"
#include "formulaeditor.h"
#include "functionsignature.h"
#include "functionhelper.h"
#include "altgrletters.h"
#include "appsettings.h"
#include "excelkeys.h"
#include "textredokeys.h"
#include "referencepickerdialog.h"
#include "tracenavigation.h"
#include "formatcellsdialog.h"
#include "cellborders.h"
#include "cellpaint.h"
#include "cellattachments.h"
#include "sheettables.h"
#include "formatpainter.h"
#include <QContextMenuEvent>
#include <QListWidget>
#include <cmath>
#include <limits>
#include <QGridLayout>
#include <QApplication>
#include <QClipboard>
#include <QCheckBox>
#include <QCloseEvent>
#include <QColorDialog>
#include <QCryptographicHash>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDir>
#include <QDockWidget>
#include <QElapsedTimer>
#include <QFileDialog>
#include <QFileInfo>
#include <QFormLayout>
#include <QHeaderView>
#include <QInputDialog>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QKeyEvent>
#include <QLineEdit>
#include <QMenu>
#include <QMenuBar>
#include <QMessageBox>
#include <QMimeData>
#include <QPlainTextEdit>
#include <QPainter>
#include <QPushButton>
#include <QPointer>
#include <QPersistentModelIndex>
#include <QProcessEnvironment>
#include <QProgressDialog>
#include <QRegularExpression>
#include <QResizeEvent>
#include <QScrollArea>
#include <QScrollBar>
#include <QScopedValueRollback>
#include <QScopeGuard>
#include <QSettings>
#include <QSaveFile>
#include <QSet>
#include <QStandardPaths>
#include <QSpinBox>
#include <QStyledItemDelegate>
#include <QSignalBlocker>
#include <QStatusBar>
#include <QTabBar>
#include <QTableView>
#include <QTreeWidget>
#include <QStandardItemModel>
#include <QNetworkReply>
#include <QLocale>
#include <QToolButton>
#include <QMouseEvent>
#include <QTimer>
#include <QToolBar>
#include <QUuid>
#include <QVBoxLayout>
#include "exportwriter.h"
#include "csvexport.h"
#include "conversionreportview.h"
#include "jobcloser.h"
#include "clipboarddata.h"
#include "relationalworkbench.h"
#include "queryworkbench.h"
#include "pythonworkspace.h"
#include "namemanager.h"
#include "viewdialogs.h"
#include "viewtab.h"
#include "viewwizard.h"
#include "uiicons.h"
#include "uitheme.h"
#include "inlinebanner.h"
#include "commandpalette.h"
#include "commandband.h"
#include "workbooknavigator.h"
#include "gridchrome.h"
#include <QStackedWidget>
#include <QTableWidget>
#include <QTabWidget>
#include <algorithm>

namespace {
QString stripMenuMnemonic(const QString &text) {
    QString out;
    out.reserve(text.size());
    for (qsizetype i = 0; i < text.size(); ++i) {
        if (text.at(i) == QLatin1Char('&')) {
            if (i + 1 < text.size() && text.at(i + 1) == QLatin1Char('&')) {
                out.append(QLatin1Char('&'));
                ++i;
            }
            continue;
        }
        out.append(text.at(i));
    }
    return out.trimmed();
}

using ExportWriter::conflictsWithNative;

class ExportFileDialog : public QFileDialog {
public:
    ExportFileDialog(QWidget *parent, const QStringList &filters) : QFileDialog(parent) {
        setObjectName("exportFileDialog");
        setOption(QFileDialog::DontUseNativeDialog);
        setAcceptMode(QFileDialog::AcceptSave); setFileMode(QFileDialog::AnyFile);
        setNameFilters(filters); setDefaultSuffix("csv"); selectFile("export.csv");
        setLabelText(QFileDialog::FileType,QObject::tr("Format:"));
        connect(this,&QFileDialog::filterSelected,this,[this]{
            setDefaultSuffix(format());
            const auto path=selectedFiles().value(0);
            if(!path.isEmpty() && !QFileInfo(path).isDir()) normalizeFile(path);
        });
    }
    QString format() const {
        return QStringList{"csv","xlsx","ods"}.value(nameFilters().indexOf(selectedNameFilter()),"csv");
    }
    void accept() override {
        const auto path=selectedFiles().value(0);
        if(path.isEmpty()) return;
        // Normalize before QFileDialog's overwrite confirmation, so it covers
        // the exact destination passed to the exporter.
        if(!QFileInfo(path).isDir()) normalizeFile(path);
        QFileDialog::accept();
    }
private:
    void normalizeFile(const QString &path) {
        const auto normalized=withFormat(path);
        if(normalized==path) return;
        // QFileDialog preserves a focused filename editor on selectFile().
        auto *editor=focusWidget();
        if(editor) editor->clearFocus();
        selectFile(normalized);
        if(editor) editor->setFocus(Qt::OtherFocusReason);
    }
    QString withFormat(const QString &path) const {
        const auto suffix=QFileInfo(path).suffix();
        if(suffix.compare(format(),Qt::CaseInsensitive)==0) return path;
        if(QStringList{"csv","xlsx","ods"}.contains(suffix.toLower())) return path.left(path.size()-suffix.size())+format();
        return path+"."+format();
    }
};

bool fixedArrayKey(const QKeyEvent *key) {
    return (key->key() == Qt::Key_Return || key->key() == Qt::Key_Enter)
        && (key->modifiers() & ~Qt::KeypadModifier) == (Qt::ControlModifier | Qt::ShiftModifier);
}

class CellDelegate : public QStyledItemDelegate {
public:
    explicit CellDelegate(QObject *parent) : QStyledItemDelegate(parent) {
        auto clear=[this](QWidget *editor) {
            if (editor==m_editor) { m_editor.clear(); m_index=QPersistentModelIndex{}; }
        };
        connect(this,&QAbstractItemDelegate::commitData,this,clear);
        connect(this,&QAbstractItemDelegate::closeEditor,this,[clear](QWidget *editor,QAbstractItemDelegate::EndEditHint){clear(editor);});
    }
    const SheetModel *sheetModel = nullptr;
    std::function<QJsonObject()> functionCatalog;
    std::function<void()> syntaxChanged;
    std::function<QList<QColor>(int,int)> referenceColors;
    std::function<void(QPainter *, const QRect &, int, int)> paintLivePoint;
    std::function<bool()> canEdit;
    std::function<void(const QModelIndex &,int)> enterPressed;
    std::function<void()> fixedArrayPressed;
    std::function<bool(const QModelIndex &,int)> tabPressed;
    std::function<bool()> escapePressed;
    std::function<bool(FormulaLineEdit *, QFocusEvent *)> keepOpenOnFocusOut;
    std::function<void()> editorDirectInteraction;
    std::function<void(FormulaLineEdit *, const QModelIndex &)> editorCreated;
    std::function<void(FormulaLineEdit *)> editorTextChanged;
    std::function<void(FormulaLineEdit *)> editorCursorChanged;
    std::function<QPair<int,int>()> activePointSpan;
    std::function<void(FormulaLineEdit *, int, int, int)> referenceCycled;
    bool hasEditor()const{return m_editor && m_index.isValid();}
    FormulaLineEdit *activeEditor()const{return hasEditor()?dynamic_cast<FormulaLineEdit *>(m_editor.data()):nullptr;}
    QModelIndex activeIndex()const{return m_index;}
    QString activeInputKind()const{return m_inputKind;}
    QString activeOriginal()const{return m_original;}
    void discardEditor() {
        if (!m_editor || !m_index.isValid()) return;
        auto *editor = m_editor.data();
        m_editor.clear();
        m_index = QPersistentModelIndex{};
        emit closeEditor(editor, QAbstractItemDelegate::RevertModelCache);
    }
    void setEditorData(QWidget *editor,const QModelIndex &index) const override {
        if(editor==m_editor && index==m_index) {
            // QAbstractItemView refreshes editor data even for display-only
            // dataChanged signals. An active editor owns its draft/caret until
            // commit, cancellation or the existing binding-reset lifecycle.
            if(m_editorInitialized)return;
            m_editorInitialized=true;
        }
        QStyledItemDelegate::setEditorData(editor,index);
    }
    void paint(QPainter *painter,const QStyleOptionViewItem &option,const QModelIndex &index) const override {
        const auto style = index.data(SheetModel::EffectiveStyleRole).toJsonObject();
        const auto *model = sheetModel ? sheetModel : qobject_cast<const SheetModel *>(index.model());
        SheetTablesIndex::CellCue tableCue;
        if (model && !model->projected() && !model->sheetTablesIndex().isEmpty()) {
            tableCue = model->sheetTablesIndex().cellCue(model->sourceRow(index.row()) + 1, index.column() + 1);
        }
        const auto cell = index.data(SheetModel::CellRole).toJsonObject();
        if (CellPaint::needsCustomCellPaint(style, cell) || tableCue.hasVisualCue()) {
            QStyleOptionViewItem opt = option;
            initStyleOption(&opt, index);
            const auto *view = qobject_cast<const QTableView *>(option.widget ? option.widget : parent());
            CellPaint::paintCellContent(painter, opt, index, model, style, view, tableCue);
        } else {
            QStyledItemDelegate::paint(painter, option, index);
        }
        if(model && model->validations.invalid(model->sourceRow(index.row())+1,index.column()+1)) {
            painter->save();
            painter->setRenderHint(QPainter::Antialiasing);
            painter->setBrush(Qt::NoBrush);
            painter->setPen(QPen(QColor(option.palette.base().color().lightness()<128?"#F87171":"#DC2626"),1.5));
            painter->drawEllipse(option.rect.adjusted(1,1,-1,-1));
            painter->restore();
        }
        if(referenceColors){int inset=3;for(const auto &color:referenceColors(index.row(),index.column())){painter->save();painter->setClipRect(option.rect);painter->setBrush(Qt::NoBrush);painter->setPen(QPen(color,1.5));painter->drawRect(option.rect.adjusted(inset,inset,-inset,-inset));painter->restore();inset+=3;}}
        if(paintLivePoint)paintLivePoint(painter,option.rect,index.row(),index.column());
        paintCellBorders(painter,option.rect,style,QApplication::palette().color(QPalette::Text));
    }
    QWidget *createEditor(QWidget *parent, const QStyleOptionViewItem &option, const QModelIndex &index) const override {
        if (canEdit && !canEdit()) return nullptr;
        Q_UNUSED(option);auto *editor=new FormulaLineEdit(parent);editor->setFrame(false);editor->syntaxChanged=syntaxChanged;if(functionCatalog)editor->setCatalog(functionCatalog());
        editor->activePointSpan=activePointSpan;
        if(referenceCycled)editor->referenceCycled=[cb=referenceCycled,editor](int s,int oldLen,int newLen){cb(editor,s,oldLen,newLen);};
        if (auto *line = qobject_cast<QLineEdit *>(editor)) {
            line->setMaxLength(65536); m_editor=line; m_index=index;m_editorInitialized=false;
            m_original=index.data(Qt::EditRole).toString();
            const auto item=index.data(SheetModel::CellRole).toJsonObject();
            m_inputKind=item["input_kind"].toString("auto");
            editor->setFormulaAllowed(m_inputKind!="text");
            line->setAccessibleName(tr("Cell %1%2 input").arg(SheetModel::columnName(index.column()+1))
                .arg(item["row"].toInt(index.row()+1)));
            if(editorTextChanged)connect(editor,&QLineEdit::textChanged,editor,[cb=editorTextChanged,editor]{cb(editor);});
            if(editorCursorChanged)connect(editor,&QLineEdit::cursorPositionChanged,editor,[cb=editorCursorChanged,editor](int,int){cb(editor);});
            if(editorCreated)editorCreated(editor,index);
        }
        return editor;
    }
    QJsonObject takeDraft(bool force) {
        if (!m_editor || !m_index.isValid()) return {};
        QJsonObject draft;
        if (force || m_editor->text()!=m_original)
            draft={{"view_row",m_index.row()},{"col",m_index.column()+1},{"source",m_editor->text()},{"input_kind",m_inputKind}};
        auto *editor=m_editor.data(); m_editor.clear(); m_index=QPersistentModelIndex{};
        emit closeEditor(editor,QAbstractItemDelegate::RevertModelCache);
        return draft;
    }
protected:
    void initStyleOption(QStyleOptionViewItem *option,const QModelIndex &index) const override {
        QStyledItemDelegate::initStyleOption(option,index);
        option->features.setFlag(QStyleOptionViewItem::WrapText,index.data(SheetModel::EffectiveStyleRole).toJsonObject()["wrap"].toBool());
    }
    bool eventFilter(QObject *object, QEvent *event) override {
        if(event->type()==QEvent::FocusOut)if(auto *line=dynamic_cast<FormulaLineEdit *>(object)){
            if(line->completionVisible())return false;
            if(keepOpenOnFocusOut && keepOpenOnFocusOut(line,static_cast<QFocusEvent *>(event)))return false;
        }
        if (object==m_editor && (event->type()==QEvent::MouseButtonPress || event->type()==QEvent::KeyPress)) {
            if (editorDirectInteraction) editorDirectInteraction();
        }
        if (object==m_editor && event->type()==QEvent::KeyPress) {
            const auto *key=static_cast<QKeyEvent *>(event);
            if (fixedArrayKey(key) && fixedArrayPressed) { fixedArrayPressed(); return true; }
            if(auto *line=dynamic_cast<FormulaLineEdit *>(object))if(line->completionKey(key))return true;
            if(key->key()==Qt::Key_Escape && escapePressed && escapePressed())return true;
            if((key->key()==Qt::Key_Tab || key->key()==Qt::Key_Backtab) && !(key->modifiers()&~Qt::ShiftModifier) && tabPressed
                && tabPressed(m_index,key->key()==Qt::Key_Backtab || key->modifiers().testFlag(Qt::ShiftModifier)?-1:1)) {
                QPointer<QLineEdit> editor=m_editor;emit commitData(editor);
                if(editor)emit closeEditor(editor,QAbstractItemDelegate::NoHint);return true;
            }
            if (key->key()==Qt::Key_Return || key->key()==Qt::Key_Enter) {
                if (enterPressed) enterPressed(m_index,key->modifiers().testFlag(Qt::ShiftModifier)?-1:1);
                QPointer<QLineEdit> editor=m_editor;
                emit commitData(editor);
                if (editor) emit closeEditor(editor,QAbstractItemDelegate::NoHint);
                return true;
            }
        }
        return QStyledItemDelegate::eventFilter(object,event);
    }
private:
    mutable QPointer<QLineEdit> m_editor;
    mutable bool m_editorInitialized=false;
    mutable QPersistentModelIndex m_index;
    mutable QString m_original, m_inputKind;
};
}

MainWindow::MainWindow(const StartupOptions &options, QWidget *parent)
    : QMainWindow(parent), m_options(options), m_client(new RestClient(this)), m_model(new SheetModel(m_client, this)) {
    setObjectName("mainWindow");
    UiIcons::ensureResources();
    UiTheme::apply(this);
    setWindowTitle("DataHorizon — Development preview");
    resize(1160, 760);
    m_service.setParent(this);
    m_service.setObjectName("ownedService");
    buildUi();
    connect(this,&MainWindow::serviceReady,this,&MainWindow::loadFunctionCatalog);
    connect(QApplication::clipboard(), &QClipboard::dataChanged, this, [this] { ++m_clipboardGeneration; });
    connect(m_model, &SheetModel::editRequested, this, [this](int row, int col, const QString &source, const QString &kind) {
        const auto destination=m_enterRequest; m_enterRequest={};
        if (m_busy || m_unknown) return;
        if (!m_model->projected()) {
            const auto anchor = m_sheetGeometry.anchorFor(row, col);
            row = anchor.first;
            col = anchor.second;
        }
        const QJsonObject target{{"workbook",m_info["id"]},{"sheet",m_model->sheet()},{"state",m_info["state"]},
                                 {"row",row},{"col",col},{"input_kind",kind},{"source",source},{"needs_review",false}};
        if (!resolveDraft()) return;
        QJsonObject cell{{"row", row}, {"col", col}};
        const auto index=m_model->index(m_model->viewRow(row-1),col-1);
        const auto original=m_model->cell(index);
        const bool hasRichText = original.contains(QStringLiteral("rich_text"))
            && !original.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty();
        const bool textChanged = (!m_model->sourceReady(index) || source!=original["source"].toString());
        if (hasRichText && textChanged) {
            if (!confirmRichTextEdit(row, col)) {
                syncSource();
                return;
            }
            if (m_busy || m_unknown || target["workbook"]!=m_info["id"]
                || target["sheet"].toString()!=m_model->sheet() || target["state"]!=m_info["state"]) {
                issue(tr("Edit target changed while confirming rich-text edit."));
                syncSource();
                return;
            }
        }
        if (!m_model->sourceReady(index) || source!=original["source"].toString() || kind!=original["input_kind"].toString("auto")) {
            cell["source"]=source; cell["kind"]=kind;
        }
        submit({{"action", "edit"}, {"label", "Edit cell"}, {"cells", QJsonArray{cell}},
                {"workbook",target["workbook"]},{"sheet",target["sheet"]},{"expected_state",target["state"]}});
        if (!m_pendingId.isEmpty()) {
            if (cell.contains("source") && !source.startsWith(QLatin1Char('=')) && kind != QLatin1String("formula")) {
                m_model->setPendingDisplay(row, col, source, kind == QLatin1String("text"));
            }
            m_recoveredDraft=target; m_draftSubmissionId=m_pendingId;
            if (!destination.isEmpty()) { m_enterNavigation=destination; m_enterNavigation["operation_id"]=m_pendingId; }
        }
    });
    connect(m_model, &SheetModel::issue, this, &MainWindow::issue);
    connect(m_model, &SheetModel::externalChange, this, [this] {
        if (!m_busy && !m_refreshing) {
            issue("Independent changes detected. Inputs refreshed; prior Undo history is unavailable.");
            if (m_refreshBanner) {
                m_refreshBanner->showBanner(
                    InlineBanner::Tone::Warning,
                    QStringLiteral("recalc"),
                    tr("Independent changes detected in SQLite. Stored inputs refreshed; prior Undo history is unavailable."),
                    {{QStringLiteral("dismiss"), tr("Dismiss"), QStringLiteral("dismissRefreshBannerButton")}});
            }
            refresh();
        }
    });
    connect(m_model, &SheetModel::tileLoaded, this, [this] {
        syncSource();
        flushDeferredStyleAction();
    });
    connect(m_model, &SheetModel::pendingTilesObserved, this, [this] {
        startCalculationStatusPolling({}, true);
    });
    if (!m_options.initialWorkbook.isEmpty()) {
        m_options.automaticWorkbook=false;
        connect(this,&MainWindow::serviceReady,this,[this]{openBook(m_options.initialWorkbook);},Qt::SingleShotConnection);
    }
    QTimer::singleShot(0, this, &MainWindow::startService);
}

MainWindow::~MainWindow() {
    saveViewState();
    m_shuttingDown = true;
    m_auditActive = false;
    cancelAudit();
    if (m_frozenTop) {
        auto views = m_frozenTop->views();
        views.append(m_grid);
        for (auto *view : views) {
            view->horizontalHeader()->disconnect(this);
            view->verticalHeader()->disconnect(this);
            view->horizontalScrollBar()->disconnect(this);
            view->verticalScrollBar()->disconnect(this);
        }
    }
    m_model->disconnect(this);
    stopCalculationStatusPolling(false);
    // A panel field losing focus as the widgets go must not reach the window,
    // nor the chart dock hiding, focus moving or the grid's selection
    // changing as they go.
    if (m_chartPanel) m_chartPanel->disconnect(this);
    if (m_chartDock) m_chartDock->disconnect(this);
    if (m_commentsPanel) m_commentsPanel->disconnect(this);
    if (m_navigatorDock) m_navigatorDock->disconnect(this);
    if (m_functionHelper) {
        m_functionHelper->disconnect(this);
        m_functionHelper->hide();
    }
    if (m_grid) m_grid->selectionModel()->disconnect(this);
    qApp->disconnect(this);
    if (m_service.state() != QProcess::NotRunning) {
        m_service.terminate();
        if (!m_service.waitForFinished(1500)) { m_service.kill(); m_service.waitForFinished(1000); }
    }
}

QString MainWindow::base() const { return "/v1/workbooks/" + m_info.value("id").toString(); }

void MainWindow::showRelational(bool visible) {
    if (visible && (m_busy || m_unknown || m_info.isEmpty())) {
        if (m_commandBand) {
            m_commandBand->setWorkspaceMode(m_relationalActive ? CommandBand::WorkspaceMode::TablesAndSql : CommandBand::WorkspaceMode::Sheets);
        }
        return;
    }
    if (!visible && m_info.value("repair").toBool()) {
        issue(tr("This handle is restricted to relationship repair. Reopen normally to edit sheets."));
        if (m_commandBand) {
            m_commandBand->setWorkspaceMode(CommandBand::WorkspaceMode::TablesAndSql);
        }
        return;
    }
    if (visible) {
        captureGridDraft(false);
        if (!resolveDraft()) {
            if (m_commandBand) {
                m_commandBand->setWorkspaceMode(CommandBand::WorkspaceMode::Sheets);
            }
            return;
        }
        cancelChartPick();
        hideFunctionHelper(true);
    }
    const bool covered = sheetCovered();
    m_relationalActive = visible;
    m_objectStack->setCurrentIndex(visible ? 1 : 0);
    coverChanged(covered);
    if (visible) m_relational->bind(m_info); else m_relational->suspend();
    if (m_viewTab) { if (visible) m_viewTab->suspend(); else m_viewTab->activate(false); }
    setBusy(m_busy);
    updateNavigatorSnapshot();
}

void MainWindow::showPythonWorkspace() {
    if(m_info.isEmpty()){issue(tr("Open a workbook before opening the Python workspace."));return;}
    m_workspace->setViewStatePath(viewSettingsPath());
    m_workspace->showWorkspace();
}

void MainWindow::showNameManager() {
    if(m_info.isEmpty()){issue(tr("Open a workbook before managing names."));return;}
    if(!m_nameManager) {
        m_nameManager=new NameManagerDialog(this);connectNamesPanel(m_nameManager->panel());
        connect(m_nameManager->panel(),&NamesPanel::insertRequested,this,[this](const QString &name){
            if(m_busy || m_unknown || m_info.isEmpty())return;
            const auto currentId=m_nameManager->panel()->currentId();
            const auto found=!currentId.isEmpty()?nameById(currentId):nameByText(name);
            if(found.isEmpty())return;
            if(sheetCovered()){issue(tr("Return to sheets before going to a name."));return;}
            if(m_model->projected()){issue("Clear the list view before navigating by source address.");return;}
            goToName(found);});
        m_nameManager->setNames(m_names);publishViewUse();updateNameControls();
    }
    m_nameManager->show();m_nameManager->raise();m_nameManager->activateWindow();
}

// Names are read for every accepted workbook state. A reply for an older
// state or handle is ignored, and a new handle clears the list first so names
// from another workbook are never shown.
void MainWindow::readNames(const QJsonObject &info) {
    if(info["id"].toString()!=m_namesHandle){clearNames();m_namesHandle=info["id"].toString();}
    m_namesReady=false;updateNameControls();updateAddress();
    const auto generation=++m_namesGeneration;
    m_client->request(base()+"/names",{{"expected_state",info["state"]}},[this,generation](QJsonObject result,QString error){
        if(generation!=m_namesGeneration)return;
        // A stale reply means the workbook changed outside this window: refresh
        // as other stale reads do, and the refreshed state reads names again.
        // Each stale reply asks for at most one refresh.
        if(!error.isEmpty()){
            if(result["code"]=="STALE_STATE"){m_model->externalChange();return;}
            m_namesReadFailed=true;nameMessage(tr("Names could not be read: %1. They are read again when the workbook refreshes.").arg(error));return;
        }
        if(m_namesReadFailed){m_namesReadFailed=false;nameMessage({});}
        QList<QJsonObject> sorted;for(const auto &value:result["names"].toArray())sorted.append(value.toObject());
        std::stable_sort(sorted.begin(),sorted.end(),[](const QJsonObject &a,const QJsonObject &b){return a["name"].toString().compare(b["name"].toString(),Qt::CaseInsensitive)<0;});
        QJsonArray names;for(const auto &name:sorted)names.append(name);
        m_names=names;m_namesReady=true;publishNames();
    });
}

void MainWindow::clearNames() {
    ++m_namesGeneration;m_namesHandle.clear();m_namesReady=false;
    if(!m_names.isEmpty()){m_names={};publishNames();}else updateNameControls();
}

void MainWindow::publishNames() {
    if(m_nameManager)m_nameManager->setNames(m_names);
    publishViewUse();
    m_workspace->setNames(m_names);
    updateNameControls();updateAddress();
    emit namesChanged();
}

bool MainWindow::nameWritable(QString *reason) const {
    if(m_info.isEmpty())*reason=tr("Open a workbook first.");
    else if(m_info["readonly"].toBool())*reason=tr("Read-only workbook: reopen it for editing to change names.");
    else if(m_busy || m_unknown)*reason=tr("Wait for the current operation to finish.");
    else if(!m_namesReady)*reason=tr("Names are being read from the workbook.");
    else return true;
    return false;
}

void MainWindow::updateNameControls() {
    QString reason;const bool writable=nameWritable(&reason);
    if(m_nameManager)m_nameManager->panel()->setWritable(writable,reason);
    m_workspace->namesPanel()->setWritable(writable,reason);
    m_workspace->setNamesReady(m_namesReady);
}

void MainWindow::nameMessage(const QString &text) {
    if(m_nameManager)m_nameManager->panel()->showMessage(text);
    m_workspace->namesPanel()->showMessage(text);
}

void MainWindow::connectNamesPanel(NamesPanel *panel) {
    connect(panel,&NamesPanel::createRequested,this,[this,panel]{createName(panel->window());});
    connect(panel,&NamesPanel::createDefinitionRequested,this,[this,panel]{createOrEditNameDefinition(panel->window());});
    connect(panel,&NamesPanel::editDefinitionRequested,this,[this,panel](const QString &id){createOrEditNameDefinition(panel->window(),id);});
    connect(panel,&NamesPanel::editRequested,this,[this,panel](const QString &id){renameName(panel->window(),id);});
    connect(panel,&NamesPanel::retargetRequested,this,[this,panel](const QString &id){retargetName(panel->window(),id);});
    connect(panel,&NamesPanel::deleteRequested,this,[this,panel](const QString &id){deleteName(panel->window(),id);});
}

QJsonObject MainWindow::nameById(const QString &id) const {
    for(const auto &value:m_names)if(value.toObject()["id"].toString()==id)return value.toObject();
    return {};
}

QJsonObject MainWindow::nameByText(const QString &text) const {
    if(text.isEmpty())return {};
    const auto activeSheet=m_model?m_model->sheet():QString();
    QJsonObject wbMatch,anyMatch;
    for(const auto &value:m_names) {
        const auto obj=value.toObject();
        if(obj["name"].toString().compare(text,Qt::CaseInsensitive)!=0)continue;
        const auto scope=obj["scope_sheet_id"].toString();
        if(!activeSheet.isEmpty() && scope==activeSheet)return obj;
        if(scope.isEmpty() && wbMatch.isEmpty())wbMatch=obj;
        else if(anyMatch.isEmpty())anyMatch=obj;
    }
    return !wbMatch.isEmpty()?wbMatch:anyMatch;
}

// The first name, in case-insensitive order, whose rectangle on the current
// sheet is exactly the selection.
QString MainWindow::selectionName() const {
    if(m_model->projected())return {};
    const auto ranges=m_grid->selectionModel()->selection();if(ranges.size()!=1)return {};
    const auto &range=ranges.first();
    return nameForRange(range.top()+1,range.left()+1,range.bottom()+1,range.right()+1);
}

// The first name, in case-insensitive order, whose rectangle on the current
// sheet is exactly these 1-based stored coordinates.
QString MainWindow::nameForRange(int r1,int c1,int r2,int c2) const {
    // Rectangles from before a pending read can be stale (a structural edit
    // moves them), so only names read for the current state are used.
    if(!m_namesReady || m_names.isEmpty())return {};
    const auto activeSheet=m_model->sheet();
    QString wbFallback;
    for(const auto &value:m_names) {
        const auto name=value.toObject();
        const auto scope=name["scope_sheet_id"].toString();
        if(!scope.isEmpty() && scope!=activeSheet)continue;
        if(!name["broken"].toBool() && name["sheet_id"].toString()==activeSheet && name["row1"].toInt()==r1 && name["row2"].toInt()==r2
            && name["col1"].toInt()==c1 && name["col2"].toInt()==c2) {
            if(scope==activeSheet)return name["name"].toString();
            if(wbFallback.isEmpty())wbFallback=name["name"].toString();
        }
    }
    return wbFallback;
}

QString MainWindow::addressText(const QModelIndex &index) const {
    const auto name=selectionName();if(!name.isEmpty())return name;
    return SheetModel::columnName(index.column()+1)+QString::number(m_model->sourceRow(index.row())+1);
}

void MainWindow::updateAddress() {
    const auto index=m_grid->currentIndex();
    if(!index.isValid() || (m_address->hasFocus() && m_address->isModified()))return;
    // A retained draft for another sheet keeps showing its own target.
    if(m_source->isModified() && m_draftTarget["sheet"].toString()!=m_model->sheet())return;
    m_address->setText(addressText(index));
}

bool MainWindow::selectionReference(QString *reference,QString *problem) const {
    if(sheetCovered()){*problem=tr("Return to sheets and select the cells to name.");return false;}
    if(m_model->projected()){*problem=tr("Clear the list view before naming cells; names refer to source cells.");return false;}
    const auto ranges=m_grid->selectionModel()->selection();
    QItemSelectionRange range;
    if(ranges.size()==1)range=ranges.first();
    else if(ranges.isEmpty() && m_grid->currentIndex().isValid())range=QItemSelectionRange(m_grid->currentIndex());
    else{*problem=tr("Select one cell or one rectangular range to name. Several separate areas cannot share a name.");return false;}
    *reference=qualifiedReference(range.top()+1,range.left()+1,range.bottom()+1,range.right()+1);
    if(reference->isEmpty()){*problem=tr("The current sheet is unavailable. Refresh and try again.");return false;}
    return true;
}

// The always-quoted qualified address on the current sheet, with apostrophes
// in the sheet name doubled: 'Supplies'!B3 or 'Supplies'!B2:B4. Empty when the
// current sheet is not listed.
QString MainWindow::qualifiedReference(int r1,int c1,int r2,int c2) const {
    QString sheet;for(const auto &value:m_info["sheets"].toArray())if(value.toObject()["id"].toString()==m_model->sheet())sheet=value.toObject()["name"].toString();
    if(sheet.isEmpty())return {};
    const auto first=SheetModel::columnName(c1)+QString::number(r1),last=SheetModel::columnName(c2)+QString::number(r2);
    return "'"+sheet.replace("'","''")+"'!"+(first==last?first:first+":"+last);
}

void MainWindow::createName(QWidget *parent) {
    QString problem,reference;
    if(!nameWritable(&problem) || !selectionReference(&reference,&problem)){nameMessage(problem);return;}
    const auto target=targetContext();
    QInputDialog input(parent);input.setObjectName("newNameInput");input.setWindowTitle(tr("New name"));input.setLabelText(tr("Name for %1").arg(reference));plainLabels(input);
    if(input.exec()!=QDialog::Accepted)return;
    const auto name=input.textValue().trimmed();if(name.isEmpty())return;
    submitName(parent,target,{{"action","name_save"},{"name",name},{"reference",reference},{"label","Create name"}},
        tr("Created %1 for %2.").arg(name,reference),tr("%1 was not created").arg(name));
}

void MainWindow::createOrEditNameDefinition(QWidget *parent,const QString &id) {
    QString problem;
    if(!nameWritable(&problem)){nameMessage(problem);return;}
    const QJsonObject existing=id.isEmpty()?QJsonObject{}:nameById(id);
    if(!id.isEmpty() && existing.isEmpty())return;
    QStringList sheets;
    for(const auto &val:m_info["sheets"].toArray()) sheets.append(val.toObject()["name"].toString());
    QString defaultRef,refErr;
    selectionReference(&defaultRef,&refErr);
    const auto target=targetContext();
    NameDefinitionDialog dlg(sheets,defaultRef,existing,parent);
    if(dlg.exec()!=QDialog::Accepted)return;
    const QJsonObject op=dlg.savePayload();
    const QString name=op["name"].toString();
    submitName(parent,target,op,
        existing.isEmpty()?tr("Created defined name %1.").arg(name):tr("Updated defined name %1.").arg(name),
        existing.isEmpty()?tr("%1 was not created").arg(name):tr("%1 was not updated").arg(name));
}

void MainWindow::renameName(QWidget *parent,const QString &id) {
    QString problem;const auto current=nameById(id);
    if(current.isEmpty())return;
    if(!nameWritable(&problem)){nameMessage(problem);return;}
    const auto target=targetContext();const auto old=current["name"].toString();
    QInputDialog input(parent);input.setObjectName("renameNameInput");input.setWindowTitle(tr("Rename name"));input.setLabelText(tr("New name for %1").arg(old));plainLabels(input);input.setTextValue(old);
    if(input.exec()!=QDialog::Accepted)return;
    const auto name=input.textValue().trimmed();if(name.isEmpty() || name==old)return;
    submitName(parent,target,{{"action","name_save"},{"name_id",id},{"name",name},{"label","Rename name"}},
        tr("Renamed %1 to %2.").arg(old,name),tr("%1 was not renamed").arg(old));
}

void MainWindow::retargetName(QWidget *parent,const QString &id) {
    QString problem,reference;const auto current=nameById(id);
    if(current.isEmpty())return;
    if(!nameWritable(&problem) || !selectionReference(&reference,&problem)){nameMessage(problem);return;}
    const auto name=current["name"].toString();
    submitName(parent,targetContext(),{{"action","name_save"},{"name_id",id},{"name",name},{"reference",reference},{"label","Retarget name"}},
        tr("%1 now refers to %2.").arg(name,reference),tr("%1 was not retargeted").arg(name));
}

void MainWindow::deleteName(QWidget *parent,const QString &id) {
    QString problem;const auto current=nameById(id);
    if(current.isEmpty())return;
    if(!nameWritable(&problem)){nameMessage(problem);return;}
    const auto target=targetContext();const auto name=current["name"].toString();
    auto text=tr("Delete name %1? Python code that uses it stops resolving it.").arg(name);
    // Rules scoped to the name are named only from a catalog already read.
    bool ready=false;QStringList rules;
    for(const auto &value:m_workspace->catalogBindings(&ready)) {
        const auto binding=value.toObject();const auto scope=binding["scope"].toObject();
        if(scope["kind"].toString()=="name" && scope["name_id"].toString()==id)rules.append(binding["module"].toString()+"."+binding["function"].toString());
    }
    rules.sort();
    if(ready && !rules.isEmpty())text+="\n"+tr("Rules that use this name will stop covering any cells: %1").arg(rules.join(", "));
    QMessageBox box(QMessageBox::Warning,tr("Delete name?"),text,QMessageBox::Yes|QMessageBox::Cancel,parent);
    box.setObjectName("deleteNameConfirm");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    if(box.exec()!=QMessageBox::Yes)return;
    submitName(parent,target,{{"action","name_delete"},{"name_id",id},{"label","Delete name"}},tr("Deleted %1.").arg(name),tr("%1 was not deleted").arg(name));
}

// Name changes clear Undo history: they share the workspace's session-wide
// "Don't ask again" choice, then go through submit() against the reviewed state.
void MainWindow::submitName(QWidget *parent,const QJsonObject &target,QJsonObject operation,const QString &success,const QString &failure) {
    // A change of a name that a source reads can be undone.
    if(sourceOn("name",operation.value("name_id").toString()).isEmpty() && !PythonWorkspace::confirmHistoryClear(parent,m_info,tr("Changing a name clears Undo history for this workbook. Continue?"),QStringLiteral("nameHistory")))return;
    QString problem;
    if(!nameWritable(&problem) || !matchesTarget(target)){nameMessage(tr("The workbook changed before the name change started. Review the names and try again."));return;}
    for(auto field=target.begin();field!=target.end();++field)operation[field.key()]=field.value();
    nameMessage({});submit(operation);
    if(m_pendingId.isEmpty()){nameMessage(tr("%1: the change did not start. Wait for the current operation to finish, then try again.").arg(failure));return;}
    m_nameOperation=m_pendingId;m_nameSuccess=success;m_nameFailure=failure;
}

void MainWindow::goToName(const QJsonObject &name) {
    if(!m_namesReady){issue(tr("Names are being read. Try again in a moment."));return;}
    const auto label=name["name"].toString();
    if(name["kind"].toString(QStringLiteral("range"))==QLatin1String("expression")){
        issue(tr("Defined name %1 is an expression (%2); use it in formulas.").arg(label,name["formula"].toString()));
        return;
    }
    if(name["broken"].toBool()){issue(tr("Name %1 no longer refers to any cells").arg(label));return;}
    const int r1=name["row1"].toInt(),c1=name["col1"].toInt(),r2=name["row2"].toInt(),c2=name["col2"].toInt();
    if(qint64(r2-r1+1)*(c2-c1+1)>10000){issue(tr("Name %1 refers to more cells than the 10,000-cell selection limit.").arg(label));return;}
    const auto sheet=name["sheet_id"].toString();
    if(sheet!=m_model->sheet()) {
        int tab=-1;for(int i=0;i<m_tabs->count();++i)if(m_tabs->tabData(i).toString()==sheet)tab=i;
        if(tab<0){issue(tr("Name %1 refers to a sheet that is not shown. Refresh and try again.").arg(label));return;}
        captureGridDraft(false);if(!resolveDraft())return;
        m_tabs->setCurrentIndex(tab);
        if(m_model->sheet()!=sheet)return;
    }
    goToRange(r1,c1,r2,c2,r1,c1);
}

// Selects a source rectangle on the current sheet with the address box's
// draft, hidden-cell and size guards.
QRect MainWindow::fixedArraySelection() const {
    if (m_model->projected()) return {};
    const auto ranges = m_grid->selectionModel()->selection();
    if (ranges.size() != 1) return {};
    const auto &range = ranges.first();
    if (qint64(range.height()) * range.width() > 65536
        || intersectsHidden(range.top()+1, range.left()+1, range.bottom()+1, range.right()+1)) return {};
    return QRect(range.left()+1, range.top()+1, range.width(), range.height());
}

void MainWindow::selectFixedArray() {
    if (m_busy || m_unknown || m_info.isEmpty() || sheetCovered() || m_formulaCrossSheet) return;
    if (m_model->projected()) { issue(tr("Clear the list view to select a fixed array.")); return; }
    const auto bounds = m_model->fixedArray(m_grid->currentIndex());
    if (!bounds.isValid()) { issue(tr("Choose a loaded cell in a fixed array.")); return; }
    goToRange(bounds.top(), bounds.left(), bounds.bottom(), bounds.right(), bounds.top(), bounds.left(), 65536);
}

static QJsonObject fixedArrayCommand(const QRect &bounds, const QString &action, const QString &label) {
    return {{"action",action}, {"label",label}, {"r1",bounds.top()}, {"c1",bounds.left()},
            {"r2",bounds.bottom()}, {"c2",bounds.right()}};
}

void MainWindow::goToRange(int r1,int c1,int r2,int c2,int row,int col,int limit) {
    if(qint64(r2-r1+1)*(c2-c1+1)>limit) {issue(tr("Address range exceeds the %L1-cell selection limit.").arg(limit));return;}
    if(intersectsHidden(r1,c1,r2,c2)) {issue("That address range includes hidden cells. Show hidden rows or columns before navigating there.");return;}
    const auto target=targetContext();captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(target)) {issue("Navigation target changed. Enter the address again.");return;}
    m_address->setModified(false);
    const auto current=m_model->index(row-1,col-1);
    m_grid->selectionModel()->setCurrentIndex(current,QItemSelectionModel::NoUpdate);
    m_grid->selectionModel()->select(QItemSelection(m_model->index(r1-1,c1-1),m_model->index(r2-1,c2-1)),QItemSelectionModel::ClearAndSelect);
    m_frozenTop->focusCurrent();
}

void MainWindow::createTableFromSelection() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool() || sheetCovered())return;
    if(m_model->projected()){issue(tr("Clear the list view before creating a table from source coordinates."));return;}
    const auto range=selectedRange();if(range.isEmpty())return;
    const auto target=targetContext(range);captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog options(this);options.setObjectName("tableSelectionOptions");options.setWindowTitle(tr("Create table from selection"));
    QFormLayout form(&options);QLineEdit name(m_tablePromotionDraft["name"].toString("NewTable"));name.setObjectName("selectionTableName");name.setMaxLength(64);
    QCheckBox header(tr("First selected row contains column names"));header.setObjectName("selectionTableHeader");header.setChecked(true);
    QComboBox conversion;conversion.setObjectName("selectionTableConversion");conversion.addItem(tr("Keep strict types"),"strict");conversion.addItem(tr("Convert using dot decimals and ISO dates"),"invariant");
    form.addRow(tr("Table name"),&name);form.addRow(&header);form.addRow(tr("Value conversion"),&conversion);
    QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel);form.addRow(&buttons);
    connect(&buttons,&QDialogButtonBox::accepted,&options,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&options,&QDialog::reject);
    if(m_info["format_version"].toInt()<4){auto *copy=buttons.addButton(tr("Save native copy…"),QDialogButtonBox::ActionRole);connect(copy,&QPushButton::clicked,&options,[this,&options]{options.reject();QTimer::singleShot(0,this,[this]{saveCopy(false);});});}
    if(options.exec()!=QDialog::Accepted || !matchesTarget(target))return;
    auto request=target;request.remove("workbook");request["name"]=name.text();request["header"]=header.isChecked();request["conversion_policy"]=conversion.currentData().toString();
    if(m_tablePromotionDraft["columns"].toArray().size()==range["c2"].toInt()-range["c1"].toInt()+1)request["columns"]=m_tablePromotionDraft["columns"];
    setBusy(true,tr("Preparing table values…"));
    m_client->request(base()+"/tables/preview",request,[this,target,request](QJsonObject preview,QString error)mutable{
        if(!error.isEmpty() || !matchesTarget(target)){setBusy(false);issue(error.isEmpty()?tr("Source selection changed. Review it again."):error);return;}
        QJsonObject definition{{"name",request["name"]},{"columns",preview["columns"]}};
        if(!RelationalWorkbench::editDefinition(this,definition,tr("Review table columns"),true) || !matchesTarget(target)){setBusy(false);return;}
        m_tablePromotionDraft=definition;request["name"]=definition["name"];request["columns"]=definition["columns"];request["preview_clock"]=preview["preview_clock"];
        m_client->request(base()+"/tables/preview",request,[this,target,request](QJsonObject result,QString failure){
            if(!failure.isEmpty() || !matchesTarget(target)){setBusy(false);issue(failure.isEmpty()?tr("Table review is stale; prepare it again."):failure);return;}
            QDialog review(this);review.setObjectName("tablePromotionReview");review.setWindowTitle(tr("Review independent table creation"));review.resize(700,450);QVBoxLayout layout(&review);
            QLabel summary(tr("Create %1 with %2 records? Formula results become values. The source selection is retained; session Undo/Redo clears.").arg(request["name"].toString()).arg(result["record_count"].toInt()));summary.setWordWrap(true);layout.addWidget(&summary);
            const auto cols=result["columns"].toArray(),rows=result["records_preview"].toArray();
            QTableWidget values(rows.size(),cols.size());values.setObjectName("tablePromotionValues");values.setAccessibleName(tr("Reviewed table values preview"));values.setEditTriggers(QAbstractItemView::NoEditTriggers);
            QStringList labels;for(const auto &col:cols)labels.append(col.toObject()["name"].toString());values.setHorizontalHeaderLabels(labels);
            for(int r=0;r<rows.size();++r)for(int c=0;c<cols.size();++c){const auto value=rows[r].toObject()[cols[c].toObject()["id"].toString()];const auto text=value.isNull()?tr("NULL"):value.toVariant().toString();values.setItem(r,c,new QTableWidgetItem(text.left(256)+(text.size()>256?QString("…"):QString{})));}
            layout.addWidget(&values,1);QStringList report;for(const auto &line:result["report"].toArray())report.append(line.toString());for(const auto &entry:result["issues"].toArray()){const auto item=entry.toObject();report.append(tr("Row %1, %2: %3").arg(item["row"].toInt()).arg(item["column"].toString(),item["message"].toString()));}
            QLabel details(report.join('\n'));details.setWordWrap(true);layout.addWidget(&details);
            QDialogButtonBox confirm(QDialogButtonBox::Apply|QDialogButtonBox::Cancel);confirm.button(QDialogButtonBox::Apply)->setEnabled(result["can_create"].toBool());layout.addWidget(&confirm);
            connect(confirm.button(QDialogButtonBox::Apply),&QPushButton::clicked,&review,&QDialog::accept);connect(&confirm,&QDialogButtonBox::rejected,&review,&QDialog::reject);
            const auto answer=review.exec();setBusy(false);
            if(answer!=QDialog::Accepted || !result["can_create"].toBool() || !matchesTarget(target))return;
            auto operation=request;operation["workbook"]=target["workbook"];operation["action"]="table_promote";operation["columns"]=result["columns"];operation["review_digest"]=result["review_digest"];operation["preview_clock"]=result["preview_clock"];submit(operation);
        });
    });
}

void MainWindow::querySelection() {
    if(m_busy || m_unknown || m_info.isEmpty() || sheetCovered())return;
    if(m_model->projected()){issue(tr("Clear the list view before querying a selection."));return;}
    const auto range=selectedRange();if(range.isEmpty())return;
    const int r1=range["r1"].toInt(),c1=range["c1"].toInt(),r2=range["r2"].toInt(),c2=range["c2"].toInt();
    // A selection inside a sheet table means the table, which grows with its rows.
    const auto table=m_model->sheetTablesIndex().tableAt(r1,c1);
    const bool inTable=table.isValid() && r2<=table.r2 && c2<=table.c2;
    // Data that already has a name in SQL is ready to query.
    auto known=inTable?sourceOn("sheet_table",table.id):QJsonObject();
    for(const auto &value:std::as_const(m_names)) {
        const auto name=value.toObject();if(!known.isEmpty() || inTable || name["sheet_id"].toString()!=m_model->sheet() || name["broken"].toBool())continue;
        if(name["row1"].toInt()==r1 && name["col1"].toInt()==c1 && name["row2"].toInt()==r2 && name["col2"].toInt()==c2)known=sourceOn("name",name["id"].toString());
    }
    if(!known.isEmpty()){ViewDraft draft;draft.source=known["name"].toString();openWizard(draft);return;}
    if(m_info.value("readonly").toBool()){issue(tr("This range has no name in SQL yet, and this workbook is open read-only."));return;}
    if(!inTable && r1==r2){issue(tr("Select the column names and the rows below them, then try again."));return;}
    const auto target=targetContext(range);captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog options(this);options.setObjectName("querySelectionOptions");options.setWindowTitle(tr("Query this range"));QFormLayout form(&options);
    auto sheet=m_tabs->tabText(m_tabs->currentIndex());
    QString suggested=inTable?table.name:sheet;suggested.remove(QRegularExpression("[^A-Za-z0-9_]"));if(suggested.isEmpty() || !suggested.at(0).isLetter())suggested.prepend("Data");
    QLineEdit name(suggested.left(64));name.setObjectName("sourceName");name.setMaxLength(64);name.selectAll();
    QLabel about(inTable?tr("SQL will read the table %1 by this name.").arg(table.name)
                        :tr("SQL will read %1 by this name. The first row holds the column names.").arg(qualifiedReference(r1,c1,r2,c2)));
    about.setTextFormat(Qt::PlainText);about.setWordWrap(true);
    QLabel live(tr("Queries always read the current sheet. Other programs that open this file can read the name as a SQLite view.")
                +(m_info["undo"].isString() || m_info["redo"].isString()?QStringLiteral("\n\n")+tr("Creating the name clears Undo history."):QString{}));live.setWordWrap(true);
    form.addRow(&about);form.addRow(tr("Name in SQL"),&name);form.addRow(&live);
    QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel);form.addRow(&buttons);
    connect(&buttons,&QDialogButtonBox::accepted,&options,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&options,&QDialog::reject);
    if(options.exec()!=QDialog::Accepted || !matchesTarget(target))return;
    QJsonObject operation{{"action","source_save"},{"name",name.text().trimmed()}};
    if(inTable)operation["sheet_table"]=table.id;else operation["reference"]=qualifiedReference(r1,c1,r2,c2);
    submit(operation);
}

void MainWindow::buildUi() {
    auto *file = menuBar()->addMenu(tr("&File"));
    auto *edit = menuBar()->addMenu(tr("&Edit"));
    auto *insertMenu = menuBar()->addMenu(tr("&Insert"));insertMenu->setObjectName("insertMenu");
    auto *formatMenu = menuBar()->addMenu(tr("F&ormat"));
    auto *sheetMenu = menuBar()->addMenu(tr("&Sheet"));
    auto *dataMenu = menuBar()->addMenu(tr("&Data"));
    auto *localized=dataMenu->addAction(tr("Enter localized value…"));localized->setObjectName("enterLocalizedAction");connect(localized,&QAction::triggered,this,&MainWindow::enterLocalized);
    auto *declare=dataMenu->addAction(tr("Declare selected list records…"));declare->setObjectName("declareRecordsAction");connect(declare,&QAction::triggered,this,&MainWindow::declareRecords);
    auto *records=dataMenu->addAction(tr("Work with declared records…"));records->setObjectName("recordCommandAction");connect(records,&QAction::triggered,this,&MainWindow::recordCommand);
    auto *jobs=dataMenu->addAction(tr("Operation jobs…"));jobs->setObjectName("operationJobsAction");jobs->setIcon(UiIcons::icon(QStringLiteral("jobs")));connect(jobs,&QAction::triggered,this,&MainWindow::operationJobs);
    auto *calculate=dataMenu->addAction(tr("Recalculate selection in background…"));calculate->setObjectName("calculateSelectionAction");calculate->setIcon(UiIcons::icon(QStringLiteral("recalc")));connect(calculate,&QAction::triggered,this,&MainWindow::calculateSelection);
    // Tools stays enabled while the relational workbench is shown so the
    // Python workspace can be opened whenever a workbook is open.
    auto *tools=menuBar()->addMenu(tr("&Tools"));
    auto *workspace=tools->addAction(tr("Python workspace"));workspace->setObjectName("pythonWorkspaceAction");workspace->setIcon(UiIcons::icon(QStringLiteral("python")));workspace->setShortcuts(ExcelKeys::keys(ExcelKeys::Command::PythonWorkspace));connect(workspace,&QAction::triggered,this,&MainWindow::showPythonWorkspace);
    m_commandPaletteAction=tools->addAction(UiIcons::icon(QStringLiteral("search")),tr("Quick command palette…"));
    m_commandPaletteAction->setObjectName("commandPaletteAction");
    m_commandPaletteAction->setShortcuts(ExcelKeys::keys(ExcelKeys::Command::CommandPalette));
    connect(m_commandPaletteAction,&QAction::triggered,this,&MainWindow::showCommandPalette);
    m_summonFunctionHelperAction=tools->addAction(UiIcons::icon(QStringLiteral("fx")),tr("Function helper"));
    m_summonFunctionHelperAction->setObjectName("functionHelperAction");
    m_summonFunctionHelperAction->setShortcut(QKeySequence(QStringLiteral("Ctrl+Shift+A")));
    connect(m_summonFunctionHelperAction,&QAction::triggered,this,&MainWindow::summonFunctionHelper);
    tools->addSeparator();
    m_settingsAction=tools->addAction(tr("Settings…"));
    m_settingsAction->setObjectName("appSettingsAction");
    m_settingsAction->setMenuRole(QAction::PreferencesRole);
    m_settingsAction->setShortcut(QKeySequence::Preferences);
    connect(m_settingsAction,&QAction::triggered,this,[this]{showAppSettings(static_cast<int>(AppSettingsDialog::Page::Formulas));});
    auto *view = menuBar()->addMenu(tr("&View"));
    auto *savePortable=view->addAction(tr("Save view in workbook"));savePortable->setObjectName("savePortableViewAction");savePortable->setIcon(UiIcons::icon(QStringLiteral("portable")));connect(savePortable,&QAction::triggered,this,[this]{portableView(true);});
    auto *loadPortable=view->addAction(tr("Load view from workbook"));loadPortable->setObjectName("loadPortableViewAction");loadPortable->setIcon(UiIcons::icon(QStringLiteral("open_book")));connect(loadPortable,&QAction::triggered,this,[this]{portableView(false);});
    auto *help = menuBar()->addMenu(tr("&Help"));
    m_sheetMenus={edit,insertMenu,formatMenu,sheetMenu,dataMenu,view};m_editingMenus={edit,insertMenu,formatMenu,sheetMenu,dataMenu};
    auto *tables=dataMenu->addAction(tr("Tables and queries…"));tables->setObjectName("relationalWorkbenchAction");tables->setIcon(UiIcons::icon(QStringLiteral("sql")));
    connect(tables,&QAction::triggered,this,[this]{showRelational(true);});
    auto *querySelected=dataMenu->addAction(tr("Query this range…"));querySelected->setObjectName("querySelectionAction");querySelected->setIcon(UiIcons::icon(QStringLiteral("sql")));
    connect(querySelected,&QAction::triggered,this,&MainWindow::querySelection);
    auto *newViewAction=dataMenu->addAction(tr("New view…"));newViewAction->setObjectName("newViewAction");newViewAction->setIcon(UiIcons::icon(QStringLiteral("eye")));
    connect(newViewAction,&QAction::triggered,this,&MainWindow::newView);
    auto *sourceRange=dataMenu->addAction(tr("Change range of SQL source…"));sourceRange->setObjectName("sourceRangeAction");sourceRange->setIcon(UiIcons::icon(QStringLiteral("sql")));
    connect(sourceRange,&QAction::triggered,this,[this]{chooseSourceRange();});
    auto *promote=dataMenu->addAction(tr("Create table from selection…"));promote->setObjectName("tableFromSelectionAction");promote->setIcon(UiIcons::icon(QStringLiteral("table")));
    connect(promote,&QAction::triggered,this,&MainWindow::createTableFromSelection);
    auto *nameManager=dataMenu->addAction(tr("Name manager…"));nameManager->setObjectName("nameManagerAction");nameManager->setIcon(UiIcons::icon(QStringLiteral("names")));nameManager->setShortcuts(ExcelKeys::keys(ExcelKeys::Command::NameManager));
    connect(nameManager,&QAction::triggered,this,&MainWindow::showNameManager);
    auto *functionHelp=help->addAction(tr("Formula functions…"));functionHelp->setObjectName("functionHelpAction");functionHelp->setIcon(UiIcons::icon(QStringLiteral("fx")));functionHelp->setShortcuts(ExcelKeys::keys(ExcelKeys::Command::InsertFunction));connect(functionHelp,&QAction::triggered,this,&MainWindow::showFunctionHelp);
    connect(m_client,&RestClient::configured,this,[this]{m_functionCatalog={};for(auto *line:findChildren<QLineEdit *>())if(auto *formula=dynamic_cast<FormulaLineEdit *>(line))formula->setCatalog({});});
    m_toolbar = addToolBar(tr("Workbook"));
    m_toolbar->setObjectName("workbookToolbar");
    auto add = [this](QMenu *menu, const QString &label, const QKeySequence &key, const auto &callback, bool toolbar = false) {
        auto *action = menu->addAction(label);
        if (!key.isEmpty()) action->setShortcut(key);
        connect(action, &QAction::triggered, this, callback);
        if (toolbar) m_toolbar->addAction(action);
        return action;
    };
    // The keys that Excel uses for a command, after those that the platform already gives it.
    const auto excelKeys = [](QAction *action, ExcelKeys::Command command) {
        auto keys = action->shortcuts();
        for (const auto &key : ExcelKeys::keys(command)) if (!keys.contains(key)) keys.append(key);
        action->setShortcuts(keys);
        return action;
    };
    auto *newBookAction = add(file, tr("&New workbook"), QKeySequence::New, [this] { if (!m_busy) newBook(); }, true);
    newBookAction->setIcon(UiIcons::icon(QStringLiteral("new_book")));
    auto *openBookAction = add(file, tr("&Open…"), QKeySequence::Open, [this] {
        if (m_busy) return;
        auto path = QFileDialog::getOpenFileName(this, tr("Open native workbook"), {}, tr("DataHorizon (*.dhwb);;All files (*)"));
        if (!path.isEmpty()) openBook(path);
    }, true);
    openBookAction->setIcon(UiIcons::icon(QStringLiteral("open_book")));
    m_recentMenu = file->addMenu(tr("Open &Recent"));
    m_recentMenu->setObjectName("openRecentMenu");
    m_recentMenu->setToolTipsVisible(true);
    // Another window can have changed the list.
    connect(m_recentMenu, &QMenu::aboutToShow, this, &MainWindow::updateRecentMenu);
    updateRecentMenu();
    add(file, tr("Open read-only…"), {}, [this] {
        if (m_busy) return;
        auto path = QFileDialog::getOpenFileName(this, tr("Open read-only workbook"), {}, tr("DataHorizon (*.dhwb)"));
        if (!path.isEmpty()) openBook(path, false, true);
    });
    auto *saveAction = add(file, tr("&Save"), QKeySequence::Save, [this] { save(false); }, true);
    saveAction->setObjectName("saveAction");
    saveAction->setIcon(UiIcons::icon(QStringLiteral("save")));
    excelKeys(add(file, tr("Save a &copy…"), QKeySequence::SaveAs, [this] { save(true); }), ExcelKeys::Command::SaveCopy)->setObjectName("saveCopyAction");
    file->addSeparator();
    auto *importAction=add(file, tr("Import…"), {}, [this] { importFile(); });importAction->setObjectName("importAction");importAction->setIcon(UiIcons::icon(QStringLiteral("import_file")));m_sheetFileActions.append(importAction);
    auto *exportAction=add(file, tr("Export…"), {}, [this] { exportFile(); });exportAction->setObjectName("exportAction");exportAction->setIcon(UiIcons::icon(QStringLiteral("export_file")));m_sheetFileActions.append(exportAction);
    add(file, tr("Recovery workbooks…"), {}, [this] {
        if (m_busy) return;
        auto path = QFileDialog::getOpenFileName(this, tr("Open recovery workbook"), QStandardPaths::writableLocation(QStandardPaths::AppDataLocation)+"/recovery", tr("DataHorizon (*.dhwb)"));
        if (!path.isEmpty()) openBook(path);
    });
    add(file,tr("Inspect native/recovery file…"),{},[this]{
        if(m_busy) return;
        const auto generation=m_client->generation();
        const auto path=QFileDialog::getOpenFileName(this,tr("Inspect native file without modifying it"),recoveryDirectory(),tr("DataHorizon (*.dhwb)"));
        if(!path.isEmpty() && generation==m_client->generation()) inspectNativeFile(path);
    });
    add(file,tr("Open for relationship repair…"),{},[this]{if((m_busy && !m_refreshFailed) || m_unknown)return;const auto path=QFileDialog::getOpenFileName(this,tr("Open native workbook for restricted relationship repair"),{},tr("DataHorizon (*.dhwb)"));if(!path.isEmpty())openBook(path,false,false,true);});
    file->addSeparator();
    add(file, tr("&Close"), QKeySequence::Close, [this] { close(); });
    add(file, tr("Restart local service"), {}, [this] { restartService(); })->setObjectName("restartServiceAction");
    m_undo = add(edit, tr("&Undo"), QKeySequence::Undo, [this] { submit({{"action", "undo"}}); }, true);m_undo->setObjectName("undoAction");m_undo->setIcon(UiIcons::icon(QStringLiteral("undo")));
    m_redo = add(edit, tr("&Redo"), QKeySequence::Redo, [this] { submit({{"action", "redo"}}); });m_redo->setObjectName("redoAction");m_redo->setShortcuts(QKeySequence::Redo);excelKeys(m_redo,ExcelKeys::Command::Redo);m_redo->setIcon(UiIcons::icon(QStringLiteral("redo")));
    edit->addSeparator();
    auto *cutAction = add(edit, tr("Cu&t"), QKeySequence::Cut, [this] { copy(true); });cutAction->setObjectName("cutAction");cutAction->setIcon(UiIcons::icon(QStringLiteral("cut")));
    auto *copyAction = add(edit, tr("&Copy"), QKeySequence::Copy, [this] { copy(); });copyAction->setObjectName("copyAction");copyAction->setIcon(UiIcons::icon(QStringLiteral("copy")));
    auto *pasteAction = add(edit, tr("&Paste"), QKeySequence::Paste, [this] { paste(); }, true);pasteAction->setObjectName("pasteAction");pasteAction->setIcon(UiIcons::icon(QStringLiteral("paste")));
    add(edit, tr("Paste values only"), QKeySequence(tr("Ctrl+Shift+V")), [this] { paste(true); });
    add(edit, tr("Paste formats only"), {}, [this] { paste(false, true); });
    add(edit, tr("Select fixed array"), {}, [this]{ selectFixedArray(); })->setObjectName("selectFixedArrayAction");
    auto *clearContentsAction = add(edit,tr("Clear contents"),{},[this]{clearCells("contents");});excelKeys(clearContentsAction,ExcelKeys::Command::ClearContents);clearContentsAction->setObjectName("clearContentsAction");clearContentsAction->setIcon(UiIcons::icon(QStringLiteral("clear")));
    auto *clearAllAction = add(edit,tr("Clear all (contents and formats)"),{},[this]{clearCells("all");});clearAllAction->setObjectName("clearAllAction");clearAllAction->setIcon(UiIcons::icon(QStringLiteral("clear")));
    add(edit, tr("Fill from top-left"), {}, [this] {
        auto command = selectedRange(); if (command.isEmpty()) return;
        command["action"] = "fill"; command["label"] = "Fill range"; submit(command);
    });
    QAction *fillDownAction = nullptr;
    for(const auto &mode:QStringList{"down","right"}) {
        auto *action=add(edit,mode=="down"?tr("Fill down"):tr("Fill right"),
            mode=="down"?QKeySequence(QStringLiteral("Ctrl+D")):ExcelKeys::keys(ExcelKeys::Command::FillRight).first(),[this,mode]{
                auto command=selectedRange();if(command.isEmpty())return;
                command=targetContext(command);command["action"]="fill";command["mode"]=mode;
                command["label"]=mode=="down"?tr("Fill down"):tr("Fill right");submit(command);
            });
        action->setObjectName(mode=="down"?"fillDownAction":"fillRightAction");
        action->setIcon(UiIcons::icon(QStringLiteral("fill_series")));
        if(mode=="down")fillDownAction=action;
    }
    auto *fillSeriesAction = add(edit, tr("Fill numeric series…"), {}, [this] {
        if (m_busy) return;
        auto command = selectedRange(); if (command.isEmpty()) return;
        command=targetContext(command);
        bool ok; auto step = QInputDialog::getDouble(this,tr("Numeric series"),tr("Step, in row-major order"),1,-1e12,1e12,4,&ok);
        if (ok) { command["action"]="fill"; command["mode"]="series"; command["step"]=step; command["label"]="Fill series"; submit(command); }
    });
    fillSeriesAction->setIcon(UiIcons::icon(QStringLiteral("fill_series")));
    auto *refreshStoredDataAction = add(edit, tr("Refresh stored data"), {}, [this] { if (!m_busy) refresh(); });excelKeys(refreshStoredDataAction,ExcelKeys::Command::RefreshStoredData);refreshStoredDataAction->setObjectName("refreshStoredDataAction");refreshStoredDataAction->setIcon(UiIcons::icon(QStringLiteral("recalc")));
    excelKeys(add(edit, tr("Go to cell or name…"), {}, [this] {
        // This works while the window is busy too. Otherwise the address that follows would be typed into the cell.
        if (m_info.isEmpty() || sheetCovered()) return;
        leaveFormulaForAddress();
        m_address->setFocus(Qt::ShortcutFocusReason); m_address->selectAll();
    }), ExcelKeys::Command::GoTo)->setObjectName("goToAction");
    auto *findAction = add(edit, tr("Find in selection…"), QKeySequence::Find, [this] { findDialog(false); });findAction->setObjectName("findAction");findAction->setIcon(UiIcons::icon(QStringLiteral("search")));
    m_findNext=add(edit,tr("Find next in results"),{},[this]{navigateFind(1);});
    m_findPrevious=add(edit,tr("Find previous in results"),{},[this]{navigateFind(-1);});
    excelKeys(m_findNext,ExcelKeys::Command::FindNext);excelKeys(m_findPrevious,ExcelKeys::Command::FindPrevious);
    m_findNext->setObjectName("findNextAction");m_findPrevious->setObjectName("findPreviousAction");
    auto *tracePrecedentsAction = add(edit,tr("Trace precedents…"),{},[this]{traceFormula("precedents");});tracePrecedentsAction->setObjectName("tracePrecedentsAction");excelKeys(tracePrecedentsAction,ExcelKeys::Command::TracePrecedents);tracePrecedentsAction->setIcon(UiIcons::icon(QStringLiteral("trace_prec")));
    auto *traceDependentsAction = add(edit,tr("Trace dependents…"),{},[this]{traceFormula("dependents");});traceDependentsAction->setObjectName("traceDependentsAction");excelKeys(traceDependentsAction,ExcelKeys::Command::TraceDependents);traceDependentsAction->setIcon(UiIcons::icon(QStringLiteral("trace_dep")));
    clearFindResults();
    connect(m_model,&SheetModel::bindingChanged,this,&MainWindow::clearFindResults);
    connect(m_client,&RestClient::configured,this,&MainWindow::clearFindResults);
    excelKeys(add(edit, tr("Replace all in selection…"), {}, [this] { findDialog(true); }), ExcelKeys::Command::Replace)->setObjectName("replaceAction");
    add(edit, tr("Reconcile unknown operation"), {}, [this] { reconcile(); })->setObjectName("reconcileAction");
    m_insertTableAction=add(insertMenu,tr("Table…"),{},[this]{insertOrEditTable();});m_insertTableAction->setObjectName("insertTableAction");excelKeys(m_insertTableAction,ExcelKeys::Command::InsertTable);m_insertTableAction->setIcon(UiIcons::icon(QStringLiteral("table")));
    m_insertChartAction=add(insertMenu,tr("Chart"),QKeySequence(tr("Alt+F1")),[this]{insertChart();});m_insertChartAction->setObjectName("insertChartAction");m_insertChartAction->setIcon(UiIcons::icon(QStringLiteral("chart_col")));
    m_insertLinkAction=add(insertMenu,tr("Link…"),QKeySequence(QStringLiteral("Ctrl+K")),[this]{insertOrEditHyperlink();});m_insertLinkAction->setObjectName("insertLinkAction");m_insertLinkAction->setIcon(UiIcons::icon(QStringLiteral("relations")));
    m_insertCommentAction=add(insertMenu,tr("Comment"),{},[this]{openCommentsForActiveCell(true);});excelKeys(m_insertCommentAction,ExcelKeys::Command::Comment);m_insertCommentAction->setObjectName("insertCommentAction");m_insertCommentAction->setIcon(UiIcons::icon(QStringLiteral("issues")));
    insertMenu->addSeparator();
    m_selectNextChartAction=excelKeys(add(insertMenu,tr("Select Next Chart"),{},[this]{m_charts->selectNext(1);}),ExcelKeys::Command::NextChart);m_selectNextChartAction->setObjectName("selectNextChartAction");
    m_selectPreviousChartAction=excelKeys(add(insertMenu,tr("Select Previous Chart"),{},[this]{m_charts->selectNext(-1);}),ExcelKeys::Command::PreviousChart);m_selectPreviousChartAction->setObjectName("selectPreviousChartAction");
    m_painterAction=add(formatMenu,tr("Format painter"),{},[this]{startFormatPainter();},true);m_painterAction->setObjectName("formatPainterAction");m_painterAction->setIcon(UiIcons::icon(QStringLiteral("painter")));m_painterAction->setCheckable(true);m_painterAction->setToolTip(tr("Copy the selected style pattern, then click a destination or drag an exact multiple. Escape cancels."));
    m_painterCancel=new QAction(this);m_painterCancel->setShortcut(QKeySequence(Qt::Key_Escape));m_painterCancel->setShortcutContext(Qt::WidgetWithChildrenShortcut);m_painterCancel->setEnabled(false);addAction(m_painterCancel);connect(m_painterCancel,&QAction::triggered,this,[this]{cancelFormatPainter();m_status->setText(tr("Format painter cancelled"));});
    m_externalPickCancel=new QAction(this);m_externalPickCancel->setObjectName("cancelExternalPickAction");m_externalPickCancel->setShortcut(QKeySequence(Qt::Key_Escape));m_externalPickCancel->setShortcutContext(Qt::WidgetWithChildrenShortcut);m_externalPickCancel->setEnabled(false);addAction(m_externalPickCancel);connect(m_externalPickCancel,&QAction::triggered,this,&MainWindow::cancelExternalReferencePick);
    // Enter and Escape during a chart range pick, with focus in the grid or the panel.
    m_chartPickApply=new QAction(this);m_chartPickApply->setObjectName("applyChartPickAction");m_chartPickApply->setShortcuts({QKeySequence(Qt::Key_Return),QKeySequence(Qt::Key_Enter)});m_chartPickApply->setShortcutContext(Qt::WidgetWithChildrenShortcut);m_chartPickApply->setEnabled(false);addAction(m_chartPickApply);connect(m_chartPickApply,&QAction::triggered,this,[this]{endChartPick(true);});
    m_chartPickCancel=new QAction(this);m_chartPickCancel->setObjectName("cancelChartPickAction");m_chartPickCancel->setShortcut(QKeySequence(Qt::Key_Escape));m_chartPickCancel->setShortcutContext(Qt::WidgetWithChildrenShortcut);m_chartPickCancel->setEnabled(false);addAction(m_chartPickCancel);connect(m_chartPickCancel,&QAction::triggered,this,[this]{endChartPick(false);});
    auto *conditionalAction=add(formatMenu,tr("Conditional Formatting…"),{},[this]{editConditionalFormats();});
    conditionalAction->setObjectName("conditionalFormatsAction");
    add(formatMenu,tr("Format Cells…"),QKeySequence("Ctrl+1"),[this]{showFormatCells();})->setObjectName("formatCellsAction");
    auto *enterTemporalAction = add(edit,tr("Enter date/time…"),{},[this]{enterTemporal();});enterTemporalAction->setObjectName("enterTemporalAction");enterTemporalAction->setIcon(UiIcons::icon(QStringLiteral("calendar")));
    auto *boldAction = add(formatMenu, tr("Bold"), QKeySequence::Bold, [this] {
        runWithLoadedCurrentStyle([this] { format({{"bold", !m_model->effectiveStyle(m_grid->currentIndex())["bold"].toBool()}}); });
    }, true);
    auto *italicAction = add(formatMenu, tr("Italic"), QKeySequence::Italic, [this] {
        runWithLoadedCurrentStyle([this] { format({{"italic", !m_model->effectiveStyle(m_grid->currentIndex())["italic"].toBool()}}); });
    });
    auto *underlineAction = add(formatMenu, tr("Underline"), QKeySequence::Underline, [this] {
        runWithLoadedCurrentStyle([this] {
            const auto ul = m_model->effectiveStyle(m_grid->currentIndex())["underline"].toString();
            format({{"underline", ul.isEmpty() || ul == "none" ? "single" : "none"}});
        });
    });
    underlineAction->setObjectName("underlineAction");
    excelKeys(boldAction,ExcelKeys::Command::Bold);excelKeys(italicAction,ExcelKeys::Command::Italic);excelKeys(underlineAction,ExcelKeys::Command::Underline);
    auto *strikeAction = add(formatMenu, tr("Strikethrough"), {}, [this] {
        runWithLoadedCurrentStyle([this] { format({{"strike", !m_model->effectiveStyle(m_grid->currentIndex())["strike"].toBool()}}); });
    });
    strikeAction->setObjectName("strikeAction");excelKeys(strikeAction,ExcelKeys::Command::Strikethrough);
    auto *wrapAction = add(formatMenu, tr("Wrap text"), {}, [this] {
        runWithLoadedCurrentStyle([this] { format({{"wrap", !m_model->effectiveStyle(m_grid->currentIndex())["wrap"].toBool()}}); });
    });wrapAction->setObjectName("wrapTextAction");wrapAction->setIcon(UiIcons::icon(QStringLiteral("wrap")));
    auto *allBordersAction = add(formatMenu, tr("All cell borders"), {}, [this] { format({{"border","box"}}); });allBordersAction->setObjectName("allBordersAction");allBordersAction->setIcon(UiIcons::icon(QStringLiteral("borders")));
    excelKeys(add(formatMenu, tr("Clear cell borders"), {}, [this] { format({{"border","none"}}); }), ExcelKeys::Command::ClearBorders)->setObjectName("clearBordersAction");
    auto *clearFormatsAction = add(formatMenu,tr("Clear formatting"),{},[this]{clearCells("formats");});clearFormatsAction->setObjectName("clearFormatsAction");clearFormatsAction->setIcon(UiIcons::icon(QStringLiteral("clear")));
    auto *generalFmtAction = add(formatMenu, tr("General"), {}, [this] { format({{"format", "general"}}); });
    generalFmtAction->setObjectName("generalFormatAction");excelKeys(generalFmtAction,ExcelKeys::Command::General);
    auto *numberFormats = formatMenu->addMenu(tr("Number format"));
    const auto addFormat = [&](const QString &label, const char *name, ExcelKeys::Command command, const QJsonObject &style) {
        excelKeys(add(numberFormats, label, {}, [this, style] { format(style); }), command)->setObjectName(name);
    };
    addFormat(tr("Number (1,234.00)"), "numberFormatAction", ExcelKeys::Command::Number, {{"format", "number"}, {"decimals", 2}, {"grouping", true}});
    addFormat(tr("Currency (1,234.00 USD)"), "currencyFormatAction", ExcelKeys::Command::Currency, {{"format", "currency"}, {"decimals", 2}, {"grouping", true}, {"currency", "USD"}});
    addFormat(tr("Percentage (12%)"), "wholePercentFormatAction", ExcelKeys::Command::Percentage, {{"format", "percent"}, {"decimals", 0}});
    addFormat(tr("Scientific (1.23E+03)"), "scientificFormatAction", ExcelKeys::Command::Scientific, {{"format", "custom"}, {"number_format", "0.00E+00"}});
    addFormat(tr("Date (YYYY-MM-DD)"), "dateFormatAction", ExcelKeys::Command::Date, {{"format", "date_iso"}});
    addFormat(tr("Time (24 hour)"), "timeFormatAction", ExcelKeys::Command::Time, {{"format", "time24"}});
    add(formatMenu, tr("Text"), {}, [this] { format({{"format", "text"}}); });
    auto *fixed2Action = add(formatMenu, tr("Two decimal places"), {}, [this] { format({{"format", "fixed2"}}); }, true);
    auto *percentAction=add(formatMenu,tr("Percentage (two decimal places)"),{},[this]{format({{"format","percent2"}});});
    percentAction->setObjectName("percentFormatAction"); percentAction->setToolTip(tr("Display numeric fractions: 0.125 becomes 12.50%. Stored values stay unchanged."));
    QAction *moreDecimalsAction = nullptr;
    QAction *fewerDecimalsAction = nullptr;
    for(const int change:{-1,1}){
        auto *action=add(formatMenu,change>0?tr("More decimal places"):tr("Fewer decimal places"),{},[this,change]{adjustDecimals(change);},true);
        action->setObjectName(change>0?"moreDecimalsAction":"fewerDecimalsAction");
        action->setToolTip(tr("Use the active cell's precision, adjusted by one (0–15), for the selection. Percentage categories stay percentages."));
        if(change>0)moreDecimalsAction=action;else fewerDecimalsAction=action;
    }
    QAction *alignLeftAction = nullptr;
    QAction *alignCenterAction = nullptr;
    QAction *alignRightAction = nullptr;
    for (const auto &align : {QString("left"), QString("center"), QString("right")}) {
        auto *action = add(formatMenu, tr("Align %1").arg(align), {}, [this, align] { format({{"align", align}}); });
        if (align == QLatin1String("left")) alignLeftAction = action;
        else if (align == QLatin1String("center")) alignCenterAction = action;
        else if (align == QLatin1String("right")) alignRightAction = action;
    }
    excelKeys(alignLeftAction, ExcelKeys::Command::AlignLeft); excelKeys(alignCenterAction, ExcelKeys::Command::AlignCenter);
    for (const auto &pair : QList<QPair<QString, QString>>{{"top", tr("Align top")}, {"middle", tr("Align middle")}, {"bottom", tr("Align bottom")}}) {
        auto *action = add(formatMenu, pair.second, {}, [this, v = pair.first] { format({{"valign", v}}); });
        action->setObjectName(QStringLiteral("valign") + pair.first.at(0).toUpper() + pair.first.mid(1) + QStringLiteral("Action"));
    }
    auto *fillColorAction = add(formatMenu, tr("Cell background…"), {}, [this] {
        if (m_busy) return;
        QString axis; QJsonArray axisRanges;
        if (selectedWholeAxis(&axis, &axisRanges)) {
            auto target = targetContext();
            auto color = QColorDialog::getColor(Qt::white, this);
            if (!color.isValid() || !matchesTarget(target)) return;
            target["action"] = "sheet_styles_set";
            target["axis"] = axis;
            target["ranges"] = axisRanges;
            target["style"] = QJsonObject{{"background", color.name().toLower()}};
            target["label"] = axis == "row" ? tr("Format rows") : tr("Format columns");
            submit(target);
            return;
        }
        auto target=selectedRange(); if (target.isEmpty()) return;
        target=targetContext(target);
        auto color = QColorDialog::getColor(Qt::white, this);
        if (color.isValid()) format({{"background", color.name()}},target);
    });
    fillColorAction->setIcon(UiIcons::icon(QStringLiteral("fill_color")));
    formatMenu->addSeparator();
    m_mergeCenterAction = add(formatMenu, tr("Merge && Center"), {}, [this] { mergeSelection(true); });
    m_mergeCenterAction->setObjectName("mergeCenterAction");
    m_mergeCenterAction->setIcon(UiIcons::icon(QStringLiteral("merge_cells")));
    m_mergeCellsAction = add(formatMenu, tr("Merge cells"), {}, [this] { mergeSelection(false); });
    m_mergeCellsAction->setObjectName("mergeCellsAction");
    m_mergeCellsAction->setIcon(UiIcons::icon(QStringLiteral("merge_cells")));
    m_unmergeCellsAction = add(formatMenu, tr("Unmerge cells"), {}, [this] { unmergeSelection(); });
    m_unmergeCellsAction->setObjectName("unmergeCellsAction");
    m_unmergeCellsAction->setIcon(UiIcons::icon(QStringLiteral("unmerge_cells")));
    auto *addSheetAction = add(sheetMenu, tr("Add sheet…"), {}, [this] {
        if (m_busy) return;
        auto command=targetContext({{"action","sheet_add"}});
        bool ok; auto name = QInputDialog::getText(this, tr("Add sheet"), tr("Name"), QLineEdit::Normal, "Sheet2", &ok);
        if (ok) { command["name"]=name; submit(command); }
    });
    addSheetAction->setObjectName("addSheetAction");excelKeys(addSheetAction, ExcelKeys::Command::AddSheet);
    addSheetAction->setIcon(UiIcons::icon(QStringLiteral("sheet")));
    add(sheetMenu, tr("Rename sheet…"), {}, [this] {
        if (m_busy) return;
        auto command=targetContext({{"action","sheet_rename"}});
        bool ok; auto name = QInputDialog::getText(this, tr("Rename sheet"), undoCoversSheet()?tr("New name (updates formula references)"):tr("New name (updates formula references and clears Undo history)"), QLineEdit::Normal, m_tabs->tabText(m_tabs->currentIndex()), &ok);
        if (ok) { command["name"]=name; submit(command); }
    })->setObjectName("renameSheetAction");
    add(sheetMenu, tr("Duplicate sheet…"), {}, [this] {
        if (m_busy) return;
        auto command=targetContext({{"action","sheet_duplicate"}});
        bool ok; auto name = QInputDialog::getText(this,tr("Duplicate sheet"),tr("New name (copies self-references and clears Undo history)"),QLineEdit::Normal,m_tabs->tabText(m_tabs->currentIndex())+" copy",&ok);
        if (ok) { command["name"]=name; submit(command); }
    })->setObjectName("duplicateSheetAction");
    add(sheetMenu, tr("Move sheet left"), {}, [this] {
        int index=m_tabs->currentIndex(); if(m_busy || index<=0) return;
        const QString currentId=m_tabs->tabData(index).toString();
        const QString prevVisibleId=m_tabs->tabData(index-1).toString();
        QStringList ids;
        for(const auto &v:m_info.value("sheets").toArray()) ids.append(v.toObject().value("id").toString());
        const int posA=ids.indexOf(currentId), posB=ids.indexOf(prevVisibleId);
        if(posA<0 || posB<0) return;
        ids.swapItemsAt(posA,posB);
        submit({{"action","sheet_reorder"},{"order",QJsonArray::fromStringList(ids)}});
    });
    m_sheetTabColorAction = add(sheetMenu, tr("Tab color…"), {}, [this] { chooseSheetTabColor(); });
    m_sheetTabColorAction->setObjectName("sheetTabColorAction");
    m_sheetTabColorAction->setIcon(UiIcons::icon(QStringLiteral("fill_color")));
    m_clearSheetTabColorAction = add(sheetMenu, tr("Clear tab color"), {}, [this] { clearSheetTabColor(); });
    m_clearSheetTabColorAction->setObjectName("clearSheetTabColorAction");
    m_hideSheetAction = add(sheetMenu, tr("Hide sheet"), {}, [this] { hideSheetById(); });
    m_hideSheetAction->setObjectName("hideSheetAction");
    m_unhideSheetAction = add(sheetMenu, tr("Unhide sheet…"), {}, [this] { unhideSheetDialog(); });
    m_unhideSheetAction->setObjectName("unhideSheetAction");
    m_unhideSheetAction->setIcon(UiIcons::icon(QStringLiteral("eye")));
    add(sheetMenu, tr("Delete sheet…"), {}, [this] {
        if (m_busy || m_info.isEmpty()) return;
        const auto command=targetContext({{"action","sheet_delete"}});
        if (QMessageBox::question(this, tr("Delete sheet"), tr("Delete this sheet and its cells? References to this sheet become #REF! and affected formulas are reported in Issues.")+QLatin1Char(' ')+undoNote(),QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel) == QMessageBox::Yes)
            submit(command);
    })->setObjectName("deleteSheetAction");
    sheetMenu->addSeparator();
    add(sheetMenu,tr("Row height…"),{},[this]{resizeSections(false);})->setObjectName("rowHeightAction");
    add(sheetMenu,tr("Column width…"),{},[this]{resizeSections(true);})->setObjectName("columnWidthAction");
    m_defaultRowHeightAction = add(sheetMenu,tr("Default row height…"),{},[this]{setDefaultSectionSizeDialog(false);});
    m_defaultRowHeightAction->setObjectName("defaultRowHeightAction");
    m_defaultColumnWidthAction = add(sheetMenu,tr("Default column width…"),{},[this]{setDefaultSectionSizeDialog(true);});
    m_defaultColumnWidthAction->setObjectName("defaultColumnWidthAction");
    auto *fitColumnsAction = add(sheetMenu,tr("Fit columns to visible text"),{},[this]{fitColumns();});fitColumnsAction->setObjectName("fitColumnsAction");fitColumnsAction->setIcon(UiIcons::icon(QStringLiteral("fit_cols")));
    add(sheetMenu,tr("Reset row and column sizes"),{},[this]{resetDimensions();})->setObjectName("resetDimensionsAction");
    excelKeys(add(sheetMenu,tr("Hide selected rows"),{},[this]{hideSections(false);}),ExcelKeys::Command::HideRows)->setObjectName("hideRowsAction");
    excelKeys(add(sheetMenu,tr("Hide selected columns"),{},[this]{hideSections(true);}),ExcelKeys::Command::HideColumns)->setObjectName("hideColumnsAction");
    auto *showRowsAction = add(sheetMenu,tr("Show all hidden rows"),{},[this]{showHidden(true,false);});showRowsAction->setObjectName("showRowsAction");excelKeys(showRowsAction,ExcelKeys::Command::ShowRows);showRowsAction->setIcon(UiIcons::icon(QStringLiteral("eye")));
    auto *showColumnsAction = add(sheetMenu,tr("Show all hidden columns"),{},[this]{showHidden(false,true);});showColumnsAction->setObjectName("showColumnsAction");excelKeys(showColumnsAction,ExcelKeys::Command::ShowColumns);showColumnsAction->setIcon(UiIcons::icon(QStringLiteral("eye")));
    sheetMenu->addSeparator();
    auto *insertRowsAction = add(sheetMenu, tr("Insert selected rows…"), {}, [this] { changeStructure(false,false); });insertRowsAction->setObjectName("insertRowsAction");insertRowsAction->setIcon(UiIcons::icon(QStringLiteral("rows_cols")));
    add(sheetMenu, tr("Delete selected rows…"), {}, [this] { changeStructure(false,true); })->setObjectName("deleteRowsAction");
    auto *insertColumnsAction = add(sheetMenu, tr("Insert selected columns…"), {}, [this] { changeStructure(true,false); });insertColumnsAction->setObjectName("insertColumnsAction");insertColumnsAction->setIcon(UiIcons::icon(QStringLiteral("rows_cols")));
    add(sheetMenu, tr("Delete selected columns…"), {}, [this] { changeStructure(true,true); })->setObjectName("deleteColumnsAction");
    excelKeys(add(sheetMenu, tr("Insert rows or columns…"), {}, [this] { changeSelectedStructure(false); }), ExcelKeys::Command::InsertCells)->setObjectName("insertCellsAction");
    excelKeys(add(sheetMenu, tr("Delete rows or columns…"), {}, [this] { changeSelectedStructure(true); }), ExcelKeys::Command::DeleteCells)->setObjectName("deleteCellsAction");
    auto *validationAction = add(dataMenu,tr("Data Validation…"),{},[this]{ editValidation(); });
    validationAction->setObjectName("dataValidationAction");
    auto *circleAction = add(dataMenu,tr("Circle Invalid Data"),{},[this]{
        if (m_busy || m_unknown || m_info.isEmpty() || !m_validationAvailable) return;
        cancelAudit();
        m_auditActive = true;
        m_auditRetried = false;
        m_auditWorkbook = m_model->workbook();
        m_auditSheet = m_model->sheet();
        auditPage();
    });
    circleAction->setObjectName("circleInvalidDataAction");
    auto *clearCircles = add(dataMenu,tr("Clear Validation Circles"),{},[this]{
        m_auditActive = false;
        cancelAudit();
        m_status->setText(tr("Validation circles cleared"));
    });
    clearCircles->setObjectName("clearValidationCirclesAction");
    m_toggleAutoFilterAction = add(dataMenu, tr("AutoFilter"), {}, [this] { toggleAutoFilter(); });m_toggleAutoFilterAction->setObjectName("toggleAutoFilterAction");excelKeys(m_toggleAutoFilterAction,ExcelKeys::Command::AutoFilter);m_toggleAutoFilterAction->setCheckable(true);m_toggleAutoFilterAction->setIcon(UiIcons::icon(QStringLiteral("sort_filter")));
    auto *listCriteriaAction = add(dataMenu, tr("Sort / filter selected list…"), {}, [this] { listDialog(); }, true);listCriteriaAction->setObjectName("listCriteriaAction");listCriteriaAction->setIcon(UiIcons::icon(QStringLiteral("sort_filter")));
    auto *saveNamedListViewAction = add(dataMenu,tr("Save named list view…"),{},[this]{namedListDialog(0);});saveNamedListViewAction->setObjectName("saveNamedListViewAction");saveNamedListViewAction->setIcon(UiIcons::icon(QStringLiteral("save")));
    auto *applyNamedListViewAction = add(dataMenu,tr("Apply named list view…"),{},[this]{namedListDialog(1);});applyNamedListViewAction->setObjectName("applyNamedListViewAction");applyNamedListViewAction->setIcon(UiIcons::icon(QStringLiteral("eye")));
    add(dataMenu,tr("Delete named list view…"),{},[this]{namedListDialog(2);})->setObjectName("deleteNamedListViewAction");
    add(dataMenu,tr("Export list result values…"),{},[this]{if(m_model->projected())exportFile();else issue("Apply a list view first.");})->setObjectName("exportListValuesAction");
    add(dataMenu,tr("Copy list result values"),{},[this]{copyListValues();},true)->setObjectName("copyListValuesAction");
    auto *clearListAction = add(dataMenu, tr("Clear list view"), {}, [this] { if (!m_busy) { m_listSpec = {}; refresh(); } }, true);clearListAction->setObjectName("clearListAction");clearListAction->setIcon(UiIcons::icon(QStringLiteral("clear")));

    auto *otherReference=add(edit,tr("Pick reference from another sheet…"),{},[this]{pickOtherSheetReference();});otherReference->setObjectName("pickOtherSheetReferenceAction");otherReference->setIcon(UiIcons::icon(QStringLiteral("sheet")));
    m_pickReferenceAction=add(edit,tr("Pick formula reference"),{},[this]{if(m_pickingReference)finishReferencePick(false);else startReferencePick();});m_pickReferenceAction->setCheckable(true);m_pickReferenceAction->setObjectName("pickReferenceAction");m_pickReferenceAction->setIcon(UiIcons::icon(QStringLiteral("pick")));
    auto *central = new QWidget(this); auto *layout = new QVBoxLayout(central);
    layout->setContentsMargins(0, 0, 0, 0); layout->setSpacing(0);
    m_formulaBar = new QWidget(central);
    m_formulaBar->setObjectName("formulaBarContainer");
    auto *formula = new QHBoxLayout(m_formulaBar);
    m_address = new QLineEdit("A1", m_formulaBar); m_address->setObjectName("address"); m_address->setAccessibleName(tr("Cell address or name")); m_address->setMaximumWidth(180); m_address->setToolTip(tr("Cell, range or name, for example B2:D20 or Quantities (up to 10,000 cells)"));
    m_address->installEventFilter(this);
    qApp->installEventFilter(new TextRedoKeys(this));
    qApp->installEventFilter(new AltGrLetters(this));
    auto *fxButton = new QToolButton(m_formulaBar);
    fxButton->setObjectName("formulaFxButton");
    fxButton->setToolTip(tr("Formula functions…"));
    fxButton->setAccessibleName(tr("Insert function"));
    fxButton->setFocusPolicy(Qt::NoFocus);
    connect(fxButton, &QToolButton::clicked, this, [this] {
        bool inCell = false;
        if (auto *editor = activeFormulaEditor(&inCell)) {
            const auto ctx = parseFormulaCallContext(editor->text(), editor->cursorPosition());
            if (ctx.valid() && !editor->functionEntry(ctx.innermost().functionName).isEmpty()) {
                summonFunctionHelper();
                return;
            }
        }
        showFunctionHelp();
    });
    m_source = new FormulaLineEdit(m_formulaBar); m_source->setObjectName("source"); m_source->setAccessibleName(tr("Cell input or formula")); m_source->setPlaceholderText(tr("Value or formula"));
    m_source->setMaxLength(65536);
    m_source->installEventFilter(this);
    formula->addWidget(m_address); formula->addWidget(fxButton); formula->addWidget(m_source, 1);
    auto *pickButton=new QToolButton(m_formulaBar);pickButton->setObjectName("pickReferenceButton");pickButton->setDefaultAction(m_pickReferenceAction);pickButton->setText(tr("Pick reference"));pickButton->setFocusPolicy(Qt::NoFocus);pickButton->setToolTip(tr("Insert a clicked cell or dragged range into this formula draft. Release to insert; Escape cancels picking."));formula->addWidget(pickButton);
    auto *otherPickButton=new QToolButton(m_formulaBar);otherPickButton->setDefaultAction(otherReference);otherPickButton->setText(tr("Other sheet…"));otherPickButton->setObjectName("pickOtherSheetReferenceButton");otherPickButton->setFocusPolicy(Qt::NoFocus);formula->addWidget(otherPickButton);
    GridChrome::styleFormulaBar(m_formulaBar, m_address, m_source, fxButton, pickButton, otherPickButton);
    layout->addWidget(m_formulaBar);
    connect(m_source,&QLineEdit::textEdited,this,[this]{
        ++m_referenceGeneration;
        if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source))onFormulaEditorTextChanged(line,false);
    });
    connect(m_source,&QLineEdit::cursorPositionChanged,this,[this](int,int){
        if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source))onFormulaEditorCursorChanged(line);
    });
    connect(m_source,&QLineEdit::textEdited,this,&MainWindow::cancelFormatPainter);connect(m_address,&QLineEdit::textEdited,this,&MainWindow::cancelFormatPainter);connect(m_client,&RestClient::configured,this,&MainWindow::cancelFormatPainter);
    auto *formulaCuesBar = new QWidget(central);
    formulaCuesBar->setObjectName("formulaCuesContainer");
    auto *cuesLayout = new QHBoxLayout(formulaCuesBar);
    cuesLayout->setContentsMargins(10, 0, 10, 0);
    cuesLayout->setSpacing(0);
    m_formulaCues = new QLabel(formulaCuesBar);
    m_formulaCues->setObjectName("formulaSyntaxCues");
    m_formulaCues->setAccessibleName(tr("Formula references and parentheses"));
    m_formulaCues->setTextFormat(Qt::PlainText);
    auto cuesPolicy = QSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    cuesPolicy.setRetainSizeWhenHidden(true);
    m_formulaCues->setSizePolicy(cuesPolicy);
    m_formulaCues->hide();
    cuesLayout->addWidget(m_formulaCues, 1);
    formulaCuesBar->setFixedHeight(qMax(24, m_formulaCues->fontMetrics().height() + 6));
    layout->addWidget(formulaCuesBar);
    if(auto *sourceFormula=dynamic_cast<FormulaLineEdit *>(m_source)) {
        sourceFormula->syntaxChanged=[this]{updateFormulaReferences();};
        sourceFormula->activePointSpan=[this]() -> QPair<int,int> {
            return m_pointSpan.active ? QPair<int,int>{m_pointSpan.start, m_pointSpan.length} : QPair<int,int>{-1, 0};
        };
        sourceFormula->referenceCycled=[this,sourceFormula](int s,int oldLen,int newLen){
            onFormulaReferenceCycled(sourceFormula,s,oldLen,newLen);
        };
    }
    m_pointAutoScrollTimer = new QTimer(this);
    m_pointAutoScrollTimer->setInterval(50);
    connect(m_pointAutoScrollTimer, &QTimer::timeout, this, &MainWindow::formulaPointAutoScrollTick);
    m_pointDashTimer = new QTimer(this);
    m_pointDashTimer->setInterval(160);
    connect(m_pointDashTimer, &QTimer::timeout, this, [this]{
        if(!livePointSourceRect().isValid()){m_pointDashTimer->stop();return;}
        m_pointDashOffset = std::fmod(m_pointDashOffset + 1.0, 7.0);
        if(m_frozenTop){
            auto views=m_frozenTop->views();views.append(m_grid);
            for(auto *v:views)if(v && v->isVisible())v->viewport()->update();
        }
    });
    m_filterBanner = new InlineBanner(central);
    m_filterBanner->setObjectName("activeFilterBanner");
    m_listSummary = m_filterBanner->messageLabel();
    m_listSummary->setObjectName("listCriteriaSummary");
    m_listSummary->setAccessibleName(tr("Active sort and filter criteria"));
    m_listSummary->setTextFormat(Qt::PlainText);
    m_listSummary->setMinimumWidth(0);
    m_listSummary->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    connect(m_filterBanner, &InlineBanner::buttonClicked, this, [this](const QString &id) {
        if (id == QLatin1String("edit")) {
            listDialog();
        } else if (id == QLatin1String("clear") && !m_busy) {
            m_listSpec = {};
            refresh();
        }
    });
    layout->addWidget(m_filterBanner);
    m_pickingBanner = new InlineBanner(central);
    m_pickingBanner->setObjectName("pickingBanner");
    connect(m_pickingBanner, &InlineBanner::buttonClicked, this, [this](const QString &id) {
        if (id == QLatin1String("cancel")) cancelExternalReferencePick();
    });
    layout->addWidget(m_pickingBanner);
    m_ruleBanner = new InlineBanner(central);
    m_ruleBanner->setObjectName("ruleRejectionBanner");
    connect(m_ruleBanner, &InlineBanner::buttonClicked, this, [this](const QString &id) {
        if (id == QLatin1String("inspect")) showPythonWorkspace();
        else if (id == QLatin1String("dismiss")) m_ruleBanner->clearBanner();
    });
    layout->addWidget(m_ruleBanner);
    m_validationBanner = new InlineBanner(central);
    m_validationBanner->setObjectName("validationBanner");
    layout->addWidget(m_validationBanner);
    connect(m_validationBanner,&InlineBanner::buttonClicked,this,[this](const QString &id){
        if (id=="undo" && m_warningState==m_model->state() && m_warningWorkbook==m_model->workbook()
            && !m_busy && !m_unknown && m_info["undo"].isString()) submit({{"action","undo"}});
        m_validationBanner->clearBanner();
    });
    m_refreshBanner = new InlineBanner(central);
    m_refreshBanner->setObjectName("externalRefreshBanner");
    connect(m_refreshBanner, &InlineBanner::buttonClicked, this, [this](const QString &id) {
        if (id == QLatin1String("dismiss")) m_refreshBanner->clearBanner();
    });
    layout->addWidget(m_refreshBanner);
    connect(m_model,&SheetModel::bindingChanged,this,&MainWindow::updateListSummary);
    m_grid = new KeyboardGridView; m_grid->setObjectName("grid"); m_grid->setAccessibleName(tr("Spreadsheet")); m_grid->setModel(m_model);
    m_grid->viewport()->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_grid->viewport(), &QWidget::customContextMenuRequested, this, [this](const QPoint &pos) { showCellContextMenu(m_grid, pos); });
    auto wireCellDelegate=[this](CellDelegate *delegate){
        delegate->sheetModel=m_model;
        delegate->functionCatalog=[this]{return m_functionCatalog;};
        delegate->syntaxChanged=[this]{updateFormulaReferences();};
        delegate->referenceColors=[this](int row,int col){return formulaReferenceColors(row,col);};
        delegate->paintLivePoint=[this](QPainter *painter,const QRect &rect,int row,int col){
            const QRect live=livePointSourceRect();
            if(!live.isValid())return;
            const int sr=m_model->sourceRow(row)+1,sc=col+1;
            if(!live.contains(sc,sr))return;
            painter->save();
            painter->setClipRect(rect);
            painter->fillRect(rect,QColor(0,114,178,24));
            QPen pen(QColor("#0072b2"),2.0,Qt::DashLine);
            pen.setDashPattern({4.0,3.0});
            pen.setDashOffset(m_pointDashOffset);
            painter->setPen(pen);
            const QRect r=rect.adjusted(1,1,-1,-1);
            if(sr==live.top())painter->drawLine(r.topLeft(),r.topRight());
            if(sr==live.bottom())painter->drawLine(r.bottomLeft(),r.bottomRight());
            if(sc==live.left())painter->drawLine(r.topLeft(),r.bottomLeft());
            if(sc==live.right())painter->drawLine(r.topRight(),r.bottomRight());
            painter->restore();
        };
        delegate->canEdit=[this]{return !m_source->isModified() && !m_formulaCrossSheet;};
        delegate->fixedArrayPressed=[this]{
            hideFunctionHelper(true);
            captureGridDraft(false, true);
            if (m_source->isModified()) submitDraft(false, 1, true);
        };
        delegate->enterPressed=[this](const QModelIndex &index,int direction){m_enterRequest=enterDestination(index,direction);};
        delegate->tabPressed=[this](const QModelIndex &index,int direction){
            const bool frozenActive = m_frozenTop && (m_frozenTop->active() || m_frozenTop->columnActive());
            const bool inMerge = !m_model->projected() && !m_sheetGeometry.isEmpty()
                && index.isValid() && m_sheetGeometry.mergeContaining(index.row() + 1, index.column() + 1).has_value();
            if(!frozenActive && !inMerge)return false;
            m_enterRequest=enterDestination(index,direction,true);return true;
        };
        delegate->escapePressed=[this]{
            hideFunctionHelper(true);
            return false;
        };
        delegate->keepOpenOnFocusOut=[this](FormulaLineEdit *editor,QFocusEvent *event){
            return shouldKeepCellEditorOnFocusOut(editor,event);
        };
        delegate->editorDirectInteraction=[this]{
            if(m_functionHelper)m_functionHelper->clearActiveParameterTarget();
            m_helperLiveSpanStart=-1;
            m_helperLiveSpanLength=0;
        };
        delegate->editorCreated=[this](FormulaLineEdit *editor,const QModelIndex &){
            m_pointSpan.clear();
            resetPointDragState();
            m_helperDismissedForEdit=false;
            m_helperManuallySummoned=false;
            m_helperSelectedStackIndex=-1;
            m_helperHasBounds=false;
            m_helperPrefix.clear();
            m_helperSuffix.clear();
            m_helperBoundStackIndex=-1;
            m_helperLiveSpanStart=-1;
            m_helperLiveSpanLength=0;
            if(m_functionHelper)m_functionHelper->resetUserDragOffset();
            updateLivePointVisuals();
            if(editor){
                editor->setTooltipSuppressed(m_showFunctionHelperOnEdit || !m_showTooltipWhenHelperOff);
                if(editor->formulaAllowed() && editor->text().startsWith('='))updateChartPassThrough();
                QPointer<FormulaLineEdit> guard(editor);
                QTimer::singleShot(0,this,[this,guard]{
                    if(guard && activeCellEditor()==guard.data() && guard->text().startsWith('=')){
                        syncFunctionHelperFromEditor(guard.data(),true);
                    }
                });
            }
        };
        delegate->editorTextChanged=[this](FormulaLineEdit *editor){onFormulaEditorTextChanged(editor,true);};
        delegate->editorCursorChanged=[this](FormulaLineEdit *editor){onFormulaEditorCursorChanged(editor);};
        delegate->activePointSpan=[this]() -> QPair<int,int> {
            return m_pointSpan.active ? QPair<int,int>{m_pointSpan.start, m_pointSpan.length} : QPair<int,int>{-1, 0};
        };
        delegate->referenceCycled=[this](FormulaLineEdit *editor,int s,int oldLen,int newLen){
            onFormulaReferenceCycled(editor,s,oldLen,newLen);
        };
        connect(delegate,&QAbstractItemDelegate::closeEditor,this,[this]{
            m_enterRequest={};
            if(!m_handingOffEditor){
                hideFunctionHelper(true);
                clearFormulaPointSession(false);
                QTimer::singleShot(0,this,[this]{
                    if(!activeCellEditor() && !m_source->isModified() && !m_formulaCrossSheet)syncSource();
                    updateFormulaReferences();
                    updateChartPassThrough();
                });
            }
        });
    };
    auto *delegate=new CellDelegate(m_grid);
    wireCellDelegate(delegate);
    m_grid->setItemDelegate(delegate);
    m_grid->setSelectionMode(QAbstractItemView::ContiguousSelection);
    m_grid->setSelectionBehavior(QAbstractItemView::SelectItems);
    m_grid->horizontalHeader()->setDefaultSectionSize(110);
    m_grid->verticalHeader()->setDefaultSectionSize(26);
    m_grid->horizontalHeader()->setMinimumSectionSize(30);
    m_grid->setAlternatingRowColors(false);
    GridChrome::styleGridView(m_grid);
    GridChrome::installActiveHeaderHighlight(m_grid);
    connect(m_model,&QAbstractItemModel::modelAboutToBeReset,this,[this]{
        QScopedValueRollback<bool> applying(m_applyingView,true);
        if(m_charts)m_charts->holdLayout();
        m_frozenTop->applySpans({},true);
        m_frozenTop->setFrozen(false);m_frozenTop->setFirstColumnFrozen(false);
        for(int row:m_hiddenViewRows) m_grid->setRowHidden(row,false);
        for(int col:m_hiddenViewColumns) m_grid->setColumnHidden(col,false);
        m_hiddenViewRows.clear(); m_hiddenViewColumns.clear();
        const int defRow=m_presentation.defaultRowHeight, defCol=m_presentation.defaultColumnWidth;
        for(int row:m_wrappedRows) m_grid->setRowHeight(row,defRow);
        m_wrappedRows.clear();
        for(int row:m_sizedRows) m_grid->setRowHeight(row,defRow);
        for(int col:m_sizedColumns) m_grid->setColumnWidth(col,defCol);
        m_sizedRows.clear(); m_sizedColumns.clear();
    });
    auto *viewSaveTimer=new QTimer(this); viewSaveTimer->setSingleShot(true); viewSaveTimer->setInterval(250);
    connect(viewSaveTimer,&QTimer::timeout,this,&MainWindow::saveViewState);
    m_presentationCommitTimer=new QTimer(this); m_presentationCommitTimer->setSingleShot(true); m_presentationCommitTimer->setInterval(80);
    connect(m_presentationCommitTimer,&QTimer::timeout,this,&MainWindow::commitNativePresentation);
    connect(this,&MainWindow::operationReceipt,this,[this](const QJsonObject &receipt){
        if(!m_pendingPresentationOp.isEmpty() && receipt["operation_id"].toString()==m_pendingPresentationOp) {
            const QString outcome=receipt["outcome"].toString();
            if(outcome=="unknown")return;
            m_pendingPresentationOp.clear();
            if(outcome=="committed") {
                m_lastNativePresentation=m_pendingPresentationPayload;
                m_hadNativePresentation=true;
                if(!m_viewKey.isEmpty()) m_nativePresentationKeys.insert(m_viewKey);
            }
            m_pendingPresentationPayload={};
        }
    });
    auto recordSize=[this,viewSaveTimer](bool columns,int section,int size){
        if(m_applyingView || m_viewKey.isEmpty() || size<=0) return;
        const int source=columns?section:m_model->sourceRow(section);
        if(source<0) return;
        size=qBound(columns?SheetPresentation::kMinColumnWidth:SheetPresentation::kMinRowHeight,
                    size,
                    columns?SheetPresentation::kMaxColumnWidth:SheetPresentation::kMaxRowHeight);
        const bool ok=columns
            ? m_presentation.setColumnSize(source,source,size)
            : m_presentation.setRowSize(source,source,size);
        if(!ok) {
            QScopedValueRollback<bool> applying(m_applyingView,true);
            const int fallback=columns?m_presentation.defaultColumnWidth:m_presentation.defaultRowHeight;
            if(m_frozenTop)m_frozenTop->resizeSection(columns,section,fallback);
            else if(columns)m_grid->setColumnWidth(section,fallback);else m_grid->setRowHeight(section,fallback);
            issue("Too many custom size ranges per axis. Reset sizes before adding more."); return;
        }
        auto &sizes=columns?m_columnSizes:m_rowSizes;
        if(size==(columns?m_presentation.defaultColumnWidth:m_presentation.defaultRowHeight)) sizes.remove(source);
        else sizes[source]=size;
        if(columns) m_sizedColumns.insert(section); else { m_sizedRows.insert(section); m_wrappedRows.remove(section); }
        QScopedValueRollback<bool> applying(m_applyingView,true);
        if(m_frozenTop)m_frozenTop->resizeSection(columns,section,size);
        else if(columns)m_grid->setColumnWidth(section,size);else m_grid->setRowHeight(section,size);
        viewSaveTimer->start();
        if(QApplication::mouseButtons().testFlag(Qt::LeftButton)) {
            m_headerResizeDirty=true;
        }
    };
    connect(m_grid->horizontalHeader(),&QHeaderView::sectionResized,this,[recordSize](int section,int,int size){recordSize(true,section,size);});
    connect(m_grid->verticalHeader(),&QHeaderView::sectionResized,this,[recordSize](int section,int,int size){recordSize(false,section,size);});
    auto *wrapTimer=new QTimer(this); wrapTimer->setSingleShot(true); wrapTimer->setInterval(0);
    connect(wrapTimer,&QTimer::timeout,this,&MainWindow::fitVisibleWrappedRows);
    connect(m_model,&SheetModel::tileLoaded,wrapTimer,qOverload<>(&QTimer::start));
    connect(m_grid->verticalScrollBar(),&QScrollBar::valueChanged,wrapTimer,qOverload<>(&QTimer::start));
    connect(m_grid->horizontalScrollBar(),&QScrollBar::valueChanged,wrapTimer,qOverload<>(&QTimer::start));
    connect(m_grid->horizontalHeader(),&QHeaderView::sectionResized,wrapTimer,qOverload<>(&QTimer::start));
    auto *gridArea=new QWidget(central); auto *gridLayout=new QGridLayout(gridArea);
    gridLayout->setContentsMargins(0,0,0,0); gridLayout->setSpacing(0);
    m_frozenTop=new FrozenPanes(m_grid,gridArea);
    for(auto *pane:m_frozenTop->views()) {
        GridChrome::styleGridView(pane);
        GridChrome::installActiveHeaderHighlight(pane, m_grid);
        connect(pane->horizontalHeader(),&QHeaderView::sectionResized,wrapTimer,qOverload<>(&QTimer::start));
        connect(pane->horizontalHeader(),&QHeaderView::sectionResized,this,[recordSize](int section,int,int size){recordSize(true,section,size);});
        connect(pane->verticalHeader(),&QHeaderView::sectionResized,this,[recordSize](int section,int,int size){recordSize(false,section,size);});
        auto *paneDelegate=new CellDelegate(pane);
        wireCellDelegate(paneDelegate);
        pane->setItemDelegate(paneDelegate);
        pane->viewport()->setContextMenuPolicy(Qt::CustomContextMenu);
        connect(pane->viewport(), &QWidget::customContextMenuRequested, this, [this, pane](const QPoint &pos) { showCellContextMenu(pane, pos); });
    }
    gridLayout->addWidget(m_frozenTop,0,1);gridLayout->addWidget(m_frozenTop->cornerView(),0,0);
    gridLayout->addWidget(m_frozenTop->leftWidget(),1,0);gridLayout->addWidget(m_grid,1,1);
    gridLayout->setRowStretch(1,1);gridLayout->setColumnStretch(1,1);
    // Open views take the place of the grid. Their tabs are beside those of the sheets.
    m_sheetStack=new QStackedWidget(central);m_sheetStack->setObjectName("sheetStack");m_sheetStack->addWidget(gridArea);layout->addWidget(m_sheetStack,1);
    // Charts follow every model bind and projection change: a sheet shown,
    // a new workbook state, a list view applied or cleared.
    setupValidationGrid();
    m_charts=new ChartLayer(m_client,m_grid,m_frozenTop,gridArea,this);
    connect(m_charts,&ChartLayer::failed,this,&MainWindow::issue);
    // A stale read refreshes, as other stale reads do; the refresh lists again.
    connect(m_charts,&ChartLayer::stale,m_model,&SheetModel::externalChange);
    connect(m_model,&SheetModel::bindingChanged,this,[this]{
        m_deferredStyleAction = {};
        // Another workbook, none, or a list view ends a chart pick; another sheet keeps it.
        if(chartPickActive() && (m_model->workbook()!=m_chartPickWorkbook || m_model->projected()))cancelChartPick();
        // Returning to the chart's sheet, another sheet shown instead ends the pick.
        if(chartPickActive() && m_chartPickReturning && m_model->sheet()!=m_chartPickSheet)cancelChartPick();
        // Another workbook or sheet shown ends the wait for an inserted chart.
        if(!m_chartToSelect.isEmpty() && (m_model->workbook()!=m_chartInsertTarget["workbook"].toString() || m_model->sheet()!=m_chartInsertTarget["sheet"].toString())){m_chartToSelect.clear();m_chartInsertTarget={};}
        const auto chartBase=m_model->workbook().isEmpty()?QString():"/v1/workbooks/"+m_model->workbook();
        // A key not yet listed holds the panel until the panel has taken its listing.
        if(!m_charts->listedFor(chartBase,m_model->sheet(),m_model->state()))m_chartCatalogStale=true;
        m_charts->bind(chartBase,m_model->sheet(),m_model->state(),m_model->projected());updateChartActions();});
    // An inserted chart is selected by the first listing after its committed
    // receipt (one of the state the create was sent at is an older read);
    // that listing ends the wait whatever it holds, as does any other
    // operation admitted. An unknown outcome waits for reconcile's receipt.
    connect(this,&MainWindow::operationReceipt,this,[this](const QJsonObject &receipt){
        if(m_pendingChartSelect.isEmpty() || receipt["operation_id"].toString()!=m_pendingChartSelect)return;
        const auto outcome=receipt["outcome"].toString();
        if(outcome=="unknown")return;
        m_pendingChartSelect.clear();
        if(outcome=="committed")m_chartToSelect=receipt["chart_id"].toString();else m_chartInsertTarget={};
    });
    connect(this,&MainWindow::operationAdmitted,this,[this](const QString &operationId){
        if(operationId!=m_pendingChartSelect){m_chartToSelect.clear();if(m_pendingChartSelect.isEmpty())m_chartInsertTarget={};}
    });
    connect(m_charts,&ChartLayer::listed,this,[this]{
        updateChartActions();
        if(m_chartToSelect.isEmpty() || m_model->state()==m_chartInsertTarget["expected_state"].toString())return;
        const auto id=std::exchange(m_chartToSelect,{});m_chartInsertTarget={};
        if(m_charts->chart(id).isEmpty())return;
        m_charts->select(id);showChartPanel();m_status->setText(tr("Chart inserted • Undo removes it"));
        // Focus goes to the chart, scrolled into view when it is not, not to the grid that inserted it.
        m_charts->focusChart(id);
    });
    // A new service session answers nothing asked of the last one.
    connect(m_client,&RestClient::configured,this,[this]{
        m_chartSuggesting=false;m_pendingChartSelect.clear();m_chartToSelect.clear();m_chartInsertTarget={};
        m_chartPlacement.clear();m_queryReads.clear();
        m_pendingCommentAddOp.clear();
        if (m_commentsPanel) m_commentsPanel->clear();
        ++m_chartSourcesGeneration;m_chartSourcesLoadedState.clear();m_chartSourcesPendingState.clear();
        if (m_ruleBanner) m_ruleBanner->clearBanner();
        if (m_refreshBanner) m_refreshBanner->clearBanner();
        updateChartActions();
    });
    // Each move, resize, reorder or delete of a chart is one operation. A
    // change not sent puts the chart back; a sent one is placed by the relist.
    // A refused or rolled-back one does not refresh, so its receipt puts the
    // chart back; an unknown one waits for reconcile's receipt.
    auto place=[this](const QJsonObject &operation){
        m_chartPlacement=submit(operation);
        if(m_chartPlacement.isEmpty())m_charts->relayout();
    };
    connect(m_charts,&ChartLayer::moveRequested,this,[place](const QString &id,const QJsonObject &anchor,const QJsonObject &offset){
        place({{"action","chart_update"},{"chart_id",id},{"anchor",anchor},{"offset",offset}});});
    connect(m_charts,&ChartLayer::resizeRequested,this,[place](const QString &id,const QJsonObject &anchor,const QJsonObject &offset,const QJsonObject &size){
        place({{"action","chart_update"},{"chart_id",id},{"anchor",anchor},{"offset",offset},{"size",size}});});
    connect(this,&MainWindow::operationReceipt,this,[this](const QJsonObject &receipt){
        if(m_chartPlacement.isEmpty() || receipt["operation_id"].toString()!=m_chartPlacement)return;
        const auto outcome=receipt["outcome"].toString();
        if(outcome=="unknown")return;
        m_chartPlacement.clear();
        if(outcome!="committed")m_charts->relayout();
    });
    connect(m_charts,&ChartLayer::orderRequested,this,[this](const QString &id,const QString &order){submit({{"action","chart_update"},{"chart_id",id},{"order",order}});});
    connect(m_charts,&ChartLayer::deleteRequested,this,[this](const QString &id){submit({{"action","chart_delete"},{"chart_id",id}});});
    // Enter, a double-click and Edit Chart open the panel and put focus on Name.
    connect(m_charts,&ChartLayer::editRequested,this,[this](const QString &id){
        m_chartPanel->setChart(panelChart(id));showChartPanel();
        if(auto *name=m_chartPanel->findChild<QLineEdit *>("chartName"))name->setFocus(Qt::OtherFocusReason);
    });
    connect(m_charts,&ChartLayer::refused,this,[this](const QString &status){m_status->setText(status);});
    // The context menu on the selected chart. Its commands act on the
    // selected chart through the layer, as the chart's own keys do.
    m_chartMenu=new QMenu(this);m_chartMenu->setObjectName("chartContextMenu");
    m_editChartAction=m_chartMenu->addAction(tr("Edit Chart"));m_editChartAction->setObjectName("editChartAction");m_editChartAction->setIcon(UiIcons::icon(QStringLiteral("chart_col")));
    m_chartToFrontAction=m_chartMenu->addAction(tr("Bring to Front"));m_chartToFrontAction->setObjectName("chartToFrontAction");m_chartToFrontAction->setIcon(UiIcons::icon(QStringLiteral("panels")));
    m_chartToBackAction=m_chartMenu->addAction(tr("Send to Back"));m_chartToBackAction->setObjectName("chartToBackAction");m_chartToBackAction->setIcon(UiIcons::icon(QStringLiteral("panels")));
    m_chartMenu->addSeparator();
    m_deleteChartAction=m_chartMenu->addAction(tr("Delete"));m_deleteChartAction->setObjectName("deleteChartAction");m_deleteChartAction->setIcon(UiIcons::icon(QStringLiteral("clear")));
    connect(m_editChartAction,&QAction::triggered,m_charts,&ChartLayer::requestEdit);
    connect(m_chartToFrontAction,&QAction::triggered,m_charts,[this]{m_charts->requestOrder("front");});
    connect(m_chartToBackAction,&QAction::triggered,m_charts,[this]{m_charts->requestOrder("back");});
    connect(m_deleteChartAction,&QAction::triggered,m_charts,&ChartLayer::requestDelete);
    connect(m_charts,&ChartLayer::contextMenuRequested,this,[this](const QString &,const QPoint &position){updateChartActions();m_chartMenu->popup(position);});
    updateChartActions();
    m_freezeAction=add(view,tr("Freeze top row"),{},[this]{
        if(m_busy || m_unknown || m_info.isEmpty() || m_model->projected() || m_hiddenRows.contains(0)) {
            QSignalBlocker blocker(m_freezeAction); m_freezeAction->setChecked(m_frozenTop->active());
            issue("Clear the list view and show row 1 before changing Freeze top row."); return;
        }
        const bool requested=m_freezeAction->isChecked(); const auto key=m_viewKey, state=m_info["state"].toString();
        captureGridDraft(false); if(!resolveDraft()) {updateFrozenRow(); return;}
        if(m_busy || m_unknown || key!=m_viewKey || state!=m_info["state"].toString() || m_model->projected() || m_hiddenRows.contains(0)) {
            updateFrozenRow(); issue("View changed. Review Freeze top row again."); return;
        }
        m_frozenRows=requested?1:0; m_presentation.frozenRows=m_frozenRows; updateFrozenRow(); saveViewState(); scheduleNativePresentationCommit();
    });
    m_freezeAction->setCheckable(true); m_freezeAction->setObjectName("freezeTopRowAction"); m_freezeAction->setIcon(UiIcons::icon(QStringLiteral("freeze")));
    m_freezeColumnAction=add(view,tr("Freeze first column"),{},[this]{
        const bool requested=m_freezeColumnAction->isChecked();const auto target=targetContext();const auto key=m_viewKey;
        if(m_busy || m_unknown || m_info.isEmpty() || m_model->projected() || m_hiddenColumns.contains(0)) {updateFrozenRow();issue("Clear the list view and show column A before changing Freeze first column.");return;}
        captureGridDraft(false);if(!resolveDraft()){updateFrozenRow();return;}
        if(m_busy || m_unknown || !matchesTarget(target) || key!=m_viewKey || m_model->projected() || m_hiddenColumns.contains(0)) {updateFrozenRow();issue("View changed. Review Freeze first column again.");return;}
        m_frozenColumns=requested?1:0;m_presentation.frozenColumns=m_frozenColumns;updateFrozenRow();saveViewState();scheduleNativePresentationCommit();
    });
    m_freezeColumnAction->setCheckable(true);m_freezeColumnAction->setObjectName("freezeFirstColumnAction");m_freezeColumnAction->setIcon(UiIcons::icon(QStringLiteral("freeze")));
    m_freezePanesAction=add(view,tr("Freeze panes above and left of active cell"),{},[this]{freezeAtCurrent();});
    m_freezePanesAction->setObjectName("freezePanesAction");m_freezePanesAction->setIcon(UiIcons::icon(QStringLiteral("freeze")));m_freezePanesAction->setToolTip(tr("Freeze up to 64 rows above and 26 columns left of the active cell."));
    m_unfreezePanesAction=add(view,tr("Unfreeze panes"),{},[this]{
        if(m_busy || m_unknown || m_info.isEmpty())return;
        const auto target=targetContext();captureGridDraft(false);if(!resolveDraft())return;
        if(m_busy || m_unknown || !matchesTarget(target))return;
        m_frozenRows=0;m_frozenColumns=0;m_presentation.frozenRows=0;m_presentation.frozenColumns=0;updateFrozenRow();saveViewState();scheduleNativePresentationCommit();m_frozenTop->focusCurrent();
    });m_unfreezePanesAction->setObjectName("unfreezePanesAction");m_unfreezePanesAction->setIcon(UiIcons::icon(QStringLiteral("freeze")));
    m_frozenTop->selectionController()->dataNavigation=[this](const QString &direction,bool extend){navigateData(direction,extend);};
    m_frozenTop->selectionController()->stepMergeCell=[this](const QModelIndex &from,int dr,int dc)->QModelIndex {
        if(!from.isValid() || m_model->projected()) return {};
        const auto next=m_sheetGeometry.stepCell(from.row()+1,from.column()+1,dr,dc,m_model->rowCount(),m_model->columnCount(),&m_presentation);
        return m_model->index(next.first-1,next.second-1);
    };
    m_frozenTop->selectionController()->stepExtendCell=[this](const QModelIndex &from,int dr,int dc)->QModelIndex {
        if(!from.isValid() || m_model->projected()) return {};
        const auto next=m_sheetGeometry.stepExtend(from.row()+1,from.column()+1,dr,dc,m_model->rowCount(),m_model->columnCount(),&m_presentation);
        return m_model->index(next.first-1,next.second-1);
    };
    m_frozenTop->selectionController()->anchorMergeCell=[this](const QModelIndex &cell)->QModelIndex {
        if(!cell.isValid() || m_model->projected() || m_sheetGeometry.isEmpty()) return {};
        const auto anchor=m_sheetGeometry.anchorFor(cell.row()+1,cell.column()+1);
        return m_model->index(anchor.first-1,anchor.second-1);
    };
    m_frozenTop->selectionController()->expandMergeRect=[this](int &r1,int &c1,int &r2,int &c2) {
        if(m_model->projected() || m_sheetGeometry.isEmpty()) return;
        const auto expanded=m_sheetGeometry.expandSelection(r1+1,c1+1,r2+1,c2+1);
        r1=expanded.r1-1; c1=expanded.c1-1; r2=expanded.r2-1; c2=expanded.c2-1;
    };
    auto *jumpMenu=view->addMenu(tr("Jump to data boundary"));auto *extendMenu=view->addMenu(tr("Extend to data boundary"));
    for(const auto &direction:QStringList{"up","down","left","right"})for(bool extend:{false,true}) {
        const auto label=direction.left(1).toUpper()+direction.mid(1);
        auto *action=add(extend?extendMenu:jumpMenu,label,QKeySequence((extend?QString("Ctrl+Shift+"):QString("Ctrl+"))+label),[this,direction,extend]{navigateData(direction,extend);});
        action->setObjectName("data"+QString(extend?"Extend":"Jump")+label+"Action");action->setShortcutContext(Qt::WidgetShortcut);
        m_grid->addAction(action);for(auto *pane:m_frozenTop->views())pane->addAction(action);m_navigationActions.append(action);
    }
    // Only with the focus in the grid: in a text field these keys belong to the text.
    const auto addGridAction=[&](const QString &label,const char *name,ExcelKeys::Command command,const auto &run) {
        auto *action=excelKeys(add(view,label,{},run),command);action->setObjectName(name);action->setShortcutContext(Qt::WidgetShortcut);
        m_grid->addAction(action);for(auto *pane:m_frozenTop->views())pane->addAction(action);m_navigationActions.append(action);
    };
    // The delete key must not clear cells while the focus is in a panel or on a tab.
    clearContentsAction->setShortcutContext(Qt::WidgetShortcut);
    m_grid->addAction(clearContentsAction);for(auto *pane:m_frozenTop->views())pane->addAction(clearContentsAction);
    addGridAction(tr("Go to start of sheet"),"goToStartAction",ExcelKeys::Command::GoToStart,[this]{navigateToStart(false);});
    addGridAction(tr("Extend to start of sheet"),"extendToStartAction",ExcelKeys::Command::ExtendToStart,[this]{navigateToStart(true);});
    addGridAction(tr("Select entire rows"),"selectRowsAction",ExcelKeys::Command::SelectRow,[this]{selectWholeSections(false);});
    addGridAction(tr("Select entire columns"),"selectColumnsAction",ExcelKeys::Command::SelectColumn,[this]{selectWholeSections(true);});
    excelKeys(add(view,tr("Next sheet"),{},[this]{showNeighborSheet(1);}),ExcelKeys::Command::NextSheet)->setObjectName("nextSheetAction");
    excelKeys(add(view,tr("Previous sheet"),{},[this]{showNeighborSheet(-1);}),ExcelKeys::Command::PreviousSheet)->setObjectName("previousSheetAction");
    connect(m_grid->selectionModel(),&QItemSelectionModel::selectionChanged,this,[this]{++m_navigationGeneration;if(!m_applyingNavigation)m_navigationExtending=false;});
    connect(m_model,&SheetModel::bindingChanged,this,[this]{if(m_painterPending || m_painterDragging || (!m_painterRows.isEmpty() && (m_model->workbook()!=m_painterOrigin["workbook"].toString() || m_model->state()!=m_painterOrigin["expected_state"].toString() || m_model->projected())))cancelFormatPainter();++m_navigationGeneration;m_navigationExtending=false;});
    connect(m_client,&RestClient::configured,this,[this]{++m_navigationFlight;++m_navigationGeneration;m_navigationPending=false;m_navigationExtending=false;});
    auto *sheetTabStrip = new QWidget(central);
    sheetTabStrip->setObjectName("sheetTabStrip");
    auto *sheetTabLayout = new QHBoxLayout(sheetTabStrip);
    sheetTabLayout->setContentsMargins(0, 0, 4, 0);
    sheetTabLayout->setSpacing(2);
    m_tabs = new QTabBar(sheetTabStrip); m_tabs->setObjectName("sheets"); m_tabs->setAccessibleName(tr("Worksheets")); m_tabs->setExpanding(false);
    m_tabs->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_tabs, &QWidget::customContextMenuRequested, this, &MainWindow::showSheetTabContextMenu);
    auto *addSheetTabBtn = new QToolButton(sheetTabStrip);
    addSheetTabBtn->setObjectName("addSheetTabButton");
    addSheetTabBtn->setToolTip(tr("Add sheet…"));
    connect(addSheetTabBtn, &QToolButton::clicked, addSheetAction, &QAction::trigger);
    GridChrome::styleSheetTabBar(m_tabs, addSheetTabBtn);
    sheetTabLayout->addWidget(m_tabs);
    sheetTabLayout->addWidget(addSheetTabBtn, 0, Qt::AlignVCenter);
    setupViewTabs(sheetTabStrip, sheetTabLayout);
    sheetTabLayout->addStretch(1);
    layout->addWidget(sheetTabStrip);
    m_objectStack=new QStackedWidget(this);m_objectStack->setSizePolicy(QSizePolicy::Ignored,QSizePolicy::Ignored);m_objectStack->addWidget(central);
    // Ignore the wide workbench's size hint, but reserve enough space for
    // the formula bar, sheet tabs, headers and four default rows on small screens.
    m_objectStack->setMinimumSize(240, 260);
    m_relational=new RelationalWorkbench(m_client,this);m_objectStack->addWidget(m_relational);
    m_commandBand = new CommandBand(this);
    auto *windowHost = new QWidget(this);
    windowHost->setObjectName("mainWorkspaceHost");
    auto *windowLayout = new QVBoxLayout(windowHost);
    windowLayout->setContentsMargins(0, 0, 0, 0);
    windowLayout->setSpacing(0);
    windowLayout->addWidget(m_commandBand);
    setupViewBanners(windowHost, windowLayout);
    windowLayout->addWidget(m_objectStack, 1);
    setCentralWidget(windowHost);
    connect(m_relational,&RelationalWorkbench::submitRequested,this,[this](QJsonObject request){submit(request);if(m_pendingId.isEmpty())m_relational->admissionRejected();});
    connect(this,&MainWindow::operationAdmitted,m_relational,&RelationalWorkbench::operationAdmitted);
    connect(this,&MainWindow::operationReceipt,m_relational,&RelationalWorkbench::operationReceipt);
    connect(m_relational,&RelationalWorkbench::reconcileRequested,this,&MainWindow::reconcile);
    connect(m_relational,&RelationalWorkbench::cancelOperationRequested,this,[this]{cancelPendingOperation(m_pendingId);});
    connect(m_relational,&RelationalWorkbench::issue,this,&MainWindow::issue);
    connect(m_relational,&RelationalWorkbench::busyRequested,this,[this](bool busy){setBusy(busy || m_client->url().isEmpty());});
    connect(m_relational->queries(),&QueryWorkbench::viewOpenRequested,this,&MainWindow::openView);
    connect(m_relational->queries(),&QueryWorkbench::wizardRequested,this,[this](const QJsonObject &wanted){
        ViewDraft draft;draft.view=wanted["view"].toString();draft.name=wanted["name"].toString();draft.sql=wanted["sql"].toString();draft.query=wanted["query"].toString();draft.queryName=wanted["query_name"].toString();draft.queryDigest=wanted["query_digest"].toString();openWizard(draft,true);});
    connect(m_relational->queries(),&QueryWorkbench::sourceRangeRequested,this,[this](const QString &id){chooseSourceRange(id);});
    connect(m_relational,&RelationalWorkbench::sheetsRequested,this,[this]{showRelational(false);});
    m_workspace=new PythonWorkspace(m_client,this);
    connect(m_workspace,&PythonWorkspace::submitRequested,this,&MainWindow::submit);
    connect(m_workspace,&PythonWorkspace::issue,this,&MainWindow::issue);
    // Approval is sent only over the owned service's private channel.
    m_workspace->setApprovalOwner([this]{return ownsService();},[this](const QString &key){return grantCodeApproval(key);});
    connect(m_workspace,&PythonWorkspace::refreshRequested,this,[this]{m_model->externalChange();});
    connect(this,&MainWindow::operationAdmitted,m_workspace,&PythonWorkspace::operationAdmitted);
    connect(this,&MainWindow::operationReceipt,m_workspace,&PythonWorkspace::operationReceipt);
    connect(m_workspace,&PythonWorkspace::cancelRunRequested,this,&MainWindow::cancelPendingOperation);
    connectNamesPanel(m_workspace->namesPanel());
    connect(m_workspace,&PythonWorkspace::pickFromSheetRequested,this,[this](bool on){
        if(!on){cancelExternalReferencePick();return;}
        QString problem;
        if(!startExternalReferencePick({[this](const QString &text){m_workspace->insertPickedReference(text);},[this]{return m_workspace->pickStillValid();}},&problem))m_workspace->pickFinished(problem);
    });
    connect(this,&MainWindow::externalPickFinished,m_workspace,[this]{m_workspace->pickFinished();});
    // The Events tab's scope pick fills the scope field once, then ends.
    connect(m_workspace,&PythonWorkspace::scopePickRequested,this,[this](bool on){
        if(!on){cancelExternalReferencePick();return;}
        QString problem;
        if(!startExternalReferencePick({[this](const QString &text){m_workspace->insertPickedScope(text);cancelExternalReferencePick();},[this]{return m_workspace->scopePickStillValid();}},&problem))m_workspace->pickFinished(problem);
    });
    // Once per opened handle: required rules that cannot run block edits in their scope.
    connect(m_workspace,&PythonWorkspace::codeCatalogRead,this,[this](const QString &handle,const QJsonObject &catalog){
        if(handle.isEmpty() || handle!=m_info.value("id").toString())return;
        m_codeCatalog=catalog;
        updateCommandBandPythonBadge();
        updateNavigatorSnapshot();
        if(handle==m_ruleNoticeHandle)return;
        m_ruleNoticeHandle=handle;
        if(catalog["approved"].toBool())return;
        for(const auto &value:catalog["bindings"].toArray())if(value.toObject()["required"].toBool() && !value.toObject()["broken"].toBool()) {
            issue(tr("This workbook has rules that are not approved. Edits to the cells they cover are blocked until its Python code is approved (Tools ▸ Python workspace)."));return;
        }
    });
    connect(this,&MainWindow::operationReceipt,this,[this](QJsonObject receipt){
        if(m_nameOperation.isEmpty() || receipt["operation_id"].toString()!=m_nameOperation)return;
        const auto outcome=receipt["outcome"].toString();
        if(outcome=="unknown"){nameMessage(tr("The outcome of the name change is unknown. It is reconciled before editing continues."));return;}
        m_nameOperation.clear();
        nameMessage(outcome=="committed"?m_nameSuccess:tr("%1 (%2): %3").arg(m_nameFailure,receipt["code"].toString(),receipt["message"].toString()));
    });
    connect(m_relational,&RelationalWorkbench::refreshRequested,this,[this]{refresh();});connect(m_relational,&RelationalWorkbench::sheetSelected,this,[this](const QString &id){showSheet(id);});
    m_status = new QLabel(tr("Starting local service…")); m_status->setAccessibleName(tr("Storage and calculation status"));
    // Status text can carry service and workbook-code messages: never markup.
    m_status->setTextFormat(Qt::PlainText);
    m_status->setObjectName("storageStatus");
    m_status->setMinimumWidth(0);
    m_status->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    statusBar()->addWidget(m_status, 1);
    m_cancelStructure=new QPushButton(tr("Cancel edit"),this);
    m_cancelStructure->setObjectName("cancelLargeStructure");
    m_cancelStructure->setAccessibleName(tr("Cancel large structural edit"));
    statusBar()->addPermanentWidget(m_cancelStructure);
    m_cancelStructure->hide();
    connect(m_cancelStructure,&QPushButton::clicked,this,[this]{
        m_cancelStructure->setEnabled(false);
        m_status->setText(tr("Requesting cancellation of the large structural edit…"));
        cancelPendingOperation(m_pendingId);
    });
    m_cancelCopy=new QPushButton(tr("Cancel copy"),this);
    m_cancelCopy->setObjectName("cancelCopy");
    statusBar()->addPermanentWidget(m_cancelCopy);
    m_cancelCopy->hide();
    connect(m_cancelCopy,&QPushButton::clicked,this,[this]{
        m_cancelCopy->setEnabled(false);
        m_status->setText(tr("Cancelling the copy…"));
        cancelCopy();
    });
    m_summary=new QLabel(this);m_summary->setObjectName("selectionSummary");m_summary->setAccessibleName(tr("Selection summary"));m_summary->setTextFormat(Qt::PlainText);
    m_summary->setMinimumWidth(0);m_summary->setSizePolicy(QSizePolicy::Ignored,QSizePolicy::Preferred);
    GridChrome::setPillTone(m_summary, GridChrome::PillTone::Neutral);
    statusBar()->addPermanentWidget(m_summary,1);
    m_summaryTimer=new QTimer(this);m_summaryTimer->setSingleShot(true);m_summaryTimer->setInterval(250);
    connect(m_summaryTimer,&QTimer::timeout,this,&MainWindow::requestSummary);
    m_calcStatusTimer=new QTimer(this);m_calcStatusTimer->setSingleShot(true);m_calcStatusTimer->setInterval(100);
    connect(m_calcStatusTimer,&QTimer::timeout,this,&MainWindow::pollCalculationStatus);
    connect(m_grid->selectionModel(),&QItemSelectionModel::selectionChanged,this,&MainWindow::queueSummary);
    connect(m_grid->selectionModel(),&QItemSelectionModel::selectionChanged,this,&MainWindow::updateAddress);
    connect(m_grid->selectionModel(),&QItemSelectionModel::selectionChanged,this,&MainWindow::updateTableActions);
    connect(m_grid->selectionModel(), &QItemSelectionModel::selectionChanged, this, [this]{
        if (m_model->fixedArray(m_grid->currentIndex()).isValid() && !m_source->isModified()) syncSource();
    });
    connect(m_grid->selectionModel(),&QItemSelectionModel::currentChanged,this,[this](const QModelIndex &, const QModelIndex &) {
        m_deferredStyleAction = {};
        syncCommentsPanel(false);
        updateAttachmentActions();
    });
    connect(m_model,&SheetModel::bindingChanged,this,&MainWindow::queueSummary);
    connect(m_client,&RestClient::configured,this,[this]{
        ++m_summaryFlight;m_summaryInFlight=false;m_summaryKey={};queueSummary();
        stopCalculationStatusPolling(false, true);
    });
    m_hiddenButton=new QPushButton(this); m_hiddenButton->setObjectName("showHiddenButton");
    m_hiddenButton->hide(); statusBar()->addPermanentWidget(m_hiddenButton);
    connect(m_hiddenButton,&QPushButton::clicked,this,[this]{showHidden(true,true);});
    auto *issuesDock = new QDockWidget(tr("Issues"), this); issuesDock->setObjectName("issuesDock");
    issuesDock->toggleViewAction()->setIcon(UiIcons::icon(QStringLiteral("issues")));
    m_issues = new QPlainTextEdit; m_issues->setObjectName("operationIssues");m_issues->setReadOnly(true); m_issues->setAccessibleName(tr("Operation and calculation issues")); issuesDock->setWidget(m_issues);
    addDockWidget(Qt::BottomDockWidgetArea, issuesDock); issuesDock->hide(); view->addAction(issuesDock->toggleViewAction());
    // The chart panel: a right-hand dock showing the selected chart. It
    // scrolls vertically when the window is short and never sideways.
    m_chartPanel=new ChartPanel;
    auto *chartScroll=new QScrollArea;chartScroll->setWidget(m_chartPanel);chartScroll->setWidgetResizable(true);
    chartScroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);chartScroll->setFrameShape(QFrame::NoFrame);
    m_chartDock=new QDockWidget(tr("Chart"),this);m_chartDock->setObjectName("chartDock");m_chartDock->setWidget(chartScroll);
    m_chartDock->toggleViewAction()->setIcon(UiIcons::icon(QStringLiteral("chart_col")));
    addDockWidget(Qt::RightDockWidgetArea,m_chartDock);m_chartDock->hide();view->addAction(m_chartDock->toggleViewAction());
    connect(m_chartDock,&QDockWidget::visibilityChanged,this,[this](bool visible){if(visible)readChartSources();else cancelChartPick();});
    m_commentsPanel = new CommentsPanel(m_client, this);
    m_commentsPanel->toggleViewAction()->setIcon(UiIcons::icon(QStringLiteral("issues")));
    addDockWidget(Qt::RightDockWidgetArea, m_commentsPanel);
    m_commentsPanel->hide();
    view->addAction(m_commentsPanel->toggleViewAction());
    connect(m_commentsPanel, &CommentsPanel::navigateToCell, this, [this](int row1, int col1) {
        if (!showSheet(m_model->sheet())) return;
        if (m_model->projected()) {
            const int vr = m_model->viewRow(row1 - 1);
            if (vr < 0) {
                issue(tr("Cell %1%2 is hidden by the active filter.").arg(SheetModel::columnName(col1)).arg(row1));
                return;
            }
            const auto idx = m_model->index(vr, col1 - 1);
            m_grid->setCurrentIndex(idx);
            m_grid->scrollTo(idx);
            m_frozenTop->focusCurrent();
            return;
        }
        goToRange(row1, col1, row1, col1, row1, col1);
    });
    connect(m_commentsPanel, &CommentsPanel::operationRequested, this, [this](QJsonObject op) {
        if (m_busy || m_unknown || sheetCovered()
            || m_formulaCrossSheet || m_externalPicking || chartPickActive()
            || !m_model || op.value(QStringLiteral("sheet")).toString() != m_model->sheet()) {
            return;
        }
        const QString action = op.value(QStringLiteral("action")).toString();
        const QString opId = submit(std::move(op));
        if (!opId.isEmpty() && action == QLatin1String("comment_add")) {
            m_pendingCommentAddOp = opId;
        }
    });
    connect(m_commentsPanel, &CommentsPanel::staleState, this, [this] {
        if (!m_busy && !m_refreshing) emit m_model->externalChange();
    });
    connect(this, &MainWindow::operationReceipt, this, [this](const QJsonObject &receipt) {
        if (m_pendingCommentAddOp.isEmpty()
            || receipt.value(QStringLiteral("operation_id")).toString() != m_pendingCommentAddOp) {
            return;
        }
        const QString outcome = receipt.value(QStringLiteral("outcome")).toString();
        if (outcome == QLatin1String("unknown")) return;
        m_pendingCommentAddOp.clear();
        if (outcome == QLatin1String("committed") && m_commentsPanel) {
            m_commentsPanel->clearComposer();
        }
    });
    m_chartPanel->installEventFilter(this);
    connect(m_chartPanel,&ChartPanel::queryColumnsWanted,this,&MainWindow::readQueryColumns);
    connect(m_chartPanel,&ChartPanel::pickRequested,this,&MainWindow::beginChartPick);
    connect(m_chartPanel,&ChartPanel::pickEnded,this,[this]{cancelChartPick();});
    // A selection shows its chart at once; only a listing, the catalog read
    // after a change, lets the panel ask again (settle). Whenever the layer
    // has not listed the state the window is bound to (a commit of this
    // window or another client, a refresh, a stale read) the panel keeps its
    // chart, locked; after a failed chart read it shows no chart. Either
    // way it takes no chart from the layer and stays locked until that
    // listing, so it never builds a specification from a catalog older than
    // the workbook; text held meanwhile is applied against the listed chart.
    // During a chart pick the panel keeps its chart by id, also while
    // another sheet is shown: the selection the layer drops then is not the
    // panel's. A listing of the chart's sheet without it ends the pick.
    connect(m_charts,&ChartLayer::selectionChanged,m_chartPanel,[this](const QString &id){if(!chartPickActive())m_chartPanel->setChart(panelChart(id));});
    connect(m_charts,&ChartLayer::listed,m_chartPanel,[this]{
        m_chartCatalogStale=false;
        if(chartPickActive() && m_model->sheet()==m_chartPickSheet) {
            if(m_charts->chart(m_chartPickChart).isEmpty())cancelChartPick();
            else {
                // Drawn selected again once its sheet is shown (binding another sheet cleared it).
                m_charts->select(m_chartPickChart);
                m_chartPanel->setChart(panelChart(m_chartPickChart));
            }
        }
        if(!chartPickActive())m_chartPanel->setChart(panelChart(m_charts->selectedChart()));
        // Unlocked only once the panel shows the listed chart.
        updateChartActions();
        // A pick ended on another sheet ends here, its chart's sheet listed again.
        if(chartPickActive() && m_model->sheet()==m_chartPickSheet && m_chartPickReturning)finishChartPick(m_chartPickApplyOnReturn,true);
        if(m_chartPanelOperation.isEmpty())m_chartPanel->settle();
    });
    connect(m_charts,&ChartLayer::failed,m_chartPanel,[this]{cancelChartPick();m_chartCatalogStale=true;m_chartPanel->setChart({});updateChartActions();});
    // A stale read or render means the workbook moved on: the refresh that
    // follows binds the new state, and the panel keeps its chart, locked,
    // until that state is listed (text held meanwhile is kept for it).
    connect(m_charts,&ChartLayer::stale,m_chartPanel,[this]{cancelChartPick();m_chartCatalogStale=true;updateChartActions();});
    // A committed operation sets the window's state before the refresh binds
    // it, so the catalog stops being current at once (chartCatalogCurrent).
    connect(this,&MainWindow::operationReceipt,m_chartPanel,[this](const QJsonObject &receipt){
        if(receipt["outcome"]=="committed")updateChartActions();
    });
    // Each panel change is one chart_update. One not sent puts its field
    // back at once; a refused or rolled-back one when its receipt comes,
    // with the service's message beside the field (submit also reports it
    // in Issues). An unknown outcome waits for reconcile's receipt.
    connect(m_chartPanel,&ChartPanel::changeRequested,this,[this](const QString &id,const QJsonObject &changes,const QString &field){
        QJsonObject operation{{"action","chart_update"},{"chart_id",id}};
        for(auto change=changes.begin();change!=changes.end();++change)operation[change.key()]=change.value();
        m_chartPanelOperation=submit(operation);m_chartPanelField=field;m_chartPanelChart=id;
        if(m_chartPanelOperation.isEmpty()){m_chartPanel->refused(field,{});updateChartActions();}
    });
    connect(this,&MainWindow::operationReceipt,m_chartPanel,[this](const QJsonObject &receipt){
        if(m_chartPanelOperation.isEmpty() || receipt["operation_id"].toString()!=m_chartPanelOperation)return;
        const auto outcome=receipt["outcome"].toString();
        if(outcome=="unknown")return;
        m_chartPanelOperation.clear();
        const auto field=std::exchange(m_chartPanelField,{});const auto chart=std::exchange(m_chartPanelChart,{});
        if(outcome=="committed")return;
        // The message goes beside the field only while the panel still shows that chart.
        if(m_chartPanel->chartId()==chart)m_chartPanel->refused(field,receipt["message"].toString());
        else m_chartPanel->settle();
        updateChartActions();
    });
    connect(m_client,&RestClient::configured,m_chartPanel,[this]{
        cancelChartPick();m_chartCatalogStale=true;m_chartPanel->setChart({});
        if(!m_chartPanelOperation.isEmpty()){m_chartPanelOperation.clear();m_chartPanelChart.clear();m_chartPanel->refused(std::exchange(m_chartPanelField,{}),{});}
        updateChartActions();
    });
    updateChartActions();
    view->addAction(m_toolbar->toggleViewAction());
    m_navigatorDock = new QDockWidget(tr("Workbook"), this);
    m_navigatorDock->setObjectName("workbookNavigatorDock");
    m_navigator = new WorkbookNavigator(m_navigatorDock);
    m_navigatorDock->setWidget(m_navigator);
    addDockWidget(Qt::LeftDockWidgetArea, m_navigatorDock);
    m_navigatorDock->toggleViewAction()->setIcon(UiIcons::icon(QStringLiteral("panels")));
    view->addAction(m_navigatorDock->toggleViewAction());
    m_navigatorDock->installEventFilter(this);
    connect(m_navigator, &WorkbookNavigator::collapseRequested, this, [this] {
        m_navigatorUserOverridden = true;
        m_navigatorUserVisible = false;
        {
            QScopedValueRollback<bool> guard(m_applyingNavigatorVisibility, true);
            m_navigatorDock->hide();
        }
        saveModernUiState();
    });
    connect(m_navigatorDock->toggleViewAction(), &QAction::triggered, this, [this](bool checked) {
        if (m_applyingNavigatorVisibility || m_shuttingDown) return;
        m_navigatorUserOverridden = true;
        m_navigatorUserVisible = checked;
        saveModernUiState();
    });
    connect(m_navigator, &WorkbookNavigator::sheetActivated, this, [this](const QString &sheetId) {
        showSheet(sheetId);
    });
    connect(m_navigator, &WorkbookNavigator::tableActivated, this, [this](const QString &tableId) {
        if (m_busy || m_unknown || m_info.isEmpty()) return;
        const bool wasActive = m_relationalActive;
        if (!wasActive) showRelational(true);
        if (!m_relationalActive) return;
        m_relational->selectTable(tableId);
        if (auto *pages = m_relational->findChild<QTabWidget *>("relationalPages")) {
            pages->setCurrentIndex(0);
        }
        if (wasActive) {
            m_relational->refreshCatalog();
        }
    });
    connect(m_navigator, &WorkbookNavigator::queryActivated, this, [this](const QString &queryId) {
        if (m_busy || m_unknown || m_info.isEmpty()) return;
        if (!m_relationalActive) showRelational(true);
        if (!m_relationalActive) return;
        if (auto *pages = m_relational->findChild<QTabWidget *>("relationalPages")) {
            pages->setCurrentIndex(1);
        }
        if (auto *qw = m_relational->findChild<QueryWorkbench *>()) {
            qw->loadSavedQuery(queryId);
        }
    });
    connect(m_navigator, &WorkbookNavigator::viewActivated, this, &MainWindow::openView);
    connect(m_navigator, &WorkbookNavigator::viewEditRequested, this, &MainWindow::editView);
    connect(m_navigator, &WorkbookNavigator::newViewRequested, this, &MainWindow::newView);
    connect(m_navigator, &WorkbookNavigator::pythonModuleActivated, this, [this](const QString &moduleName) {
        showPythonWorkspace();
        if (m_workspace && !moduleName.isEmpty()) {
            if (auto *list = m_workspace->findChild<QListWidget *>("moduleList")) {
                const QString draftPrefix = moduleName + QStringLiteral(" •");
                const QString foreignPrefix = moduleName + QStringLiteral(" (");
                for (int i = 0; i < list->count(); ++i) {
                    const QListWidgetItem *item = list->item(i);
                    if (!item) continue;
                    const QString text = item->text();
                    if (item->data(Qt::UserRole).toString() == moduleName
                        || text == moduleName
                        || text.startsWith(draftPrefix)
                        || text.startsWith(foreignPrefix)) {
                        list->setCurrentRow(i);
                        break;
                    }
                }
            }
        }
    });
    connect(m_navigator, &WorkbookNavigator::addSheetRequested, this, [this, addSheetAction] {
        if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool() || sheetCovered()) return;
        addSheetAction->trigger();
    });
    connect(m_navigator, &WorkbookNavigator::newQueryRequested, this, [this] {
        if (m_busy || m_unknown || m_info.isEmpty()) return;
        if (!m_relationalActive) showRelational(true);
        if (!m_relationalActive) return;
        if (!discardQueryDraft()) return;
        if (auto *pages = m_relational->findChild<QTabWidget *>("relationalPages")) {
            pages->setCurrentIndex(1);
        }
        if (auto *qw = m_relational->findChild<QueryWorkbench *>()) {
            qw->discardDefinition();
            if (auto *sql = qw->findChild<QPlainTextEdit *>("querySql")) {
                sql->setFocus(Qt::OtherFocusReason);
            }
        }
    });
    m_toggleCommandBandDensityAction = tools->addAction(UiIcons::icon(QStringLiteral("density")), tr("Cycle Command Band density"));
    m_toggleCommandBandDensityAction->setObjectName("toggleCommandBandDensityAction");
    m_toggleCommandBandDensityAction->setShortcuts(ExcelKeys::keys(ExcelKeys::Command::CommandBand));
    m_toggleCommandBandDensityAction->setShortcutContext(Qt::WindowShortcut);
    addAction(m_toggleCommandBandDensityAction);
    connect(m_toggleCommandBandDensityAction, &QAction::triggered, m_commandBand, &CommandBand::cycleDensity);

    auto *showHiddenAllAction = new QAction(UiIcons::icon(QStringLiteral("eye")), tr("Show Hidden"), this);
    showHiddenAllAction->setObjectName("showHiddenAllCommandAction");
    connect(showHiddenAllAction, &QAction::triggered, this, [this] { showHidden(true, true); });
    auto *relationshipsAction = new QAction(UiIcons::icon(QStringLiteral("relations")), tr("Relationships"), this);
    relationshipsAction->setObjectName("relationshipsCommandAction");
    connect(relationshipsAction, &QAction::triggered, this, [this] {
        if (m_busy || m_unknown || m_info.isEmpty()) return;
        if (!m_relationalActive) showRelational(true);
        if (m_relationalActive && m_relational) {
            m_relational->openRelationshipsWhenReady();
        }
    });
    auto *runMacroAction = new QAction(UiIcons::icon(QStringLiteral("run_macro")), tr("Run Macro"), this);
    runMacroAction->setObjectName("runMacroCommandAction");
    connect(runMacroAction, &QAction::triggered, this, [this] { showPythonWorkspace(); });
    auto *approveCodeAction = new QAction(UiIcons::icon(QStringLiteral("approve")), tr("Review & Approve"), this);
    approveCodeAction->setObjectName("approveCodeCommandAction");
    connect(approveCodeAction, &QAction::triggered, this, [this] {
        showPythonWorkspace();
        if (m_workspace) {
            if (auto *act = m_workspace->findChild<QAction *>("reviewApproveAction")) {
                if (act->isEnabled()) act->trigger();
            }
        }
    });

    CommandBand::ActionSet bandActions;
    bandActions.byKey.insert(QStringLiteral("save"), saveAction);
    bandActions.byKey.insert(QStringLiteral("undo"), m_undo);
    bandActions.byKey.insert(QStringLiteral("redo"), m_redo);
    bandActions.byKey.insert(QStringLiteral("paste"), pasteAction);
    bandActions.byKey.insert(QStringLiteral("copy"), copyAction);
    bandActions.byKey.insert(QStringLiteral("cut"), cutAction);
    bandActions.byKey.insert(QStringLiteral("painter"), m_painterAction);
    bandActions.byKey.insert(QStringLiteral("bold"), boldAction);
    bandActions.byKey.insert(QStringLiteral("italic"), italicAction);
    bandActions.byKey.insert(QStringLiteral("underline"), underlineAction);
    bandActions.byKey.insert(QStringLiteral("strike"), strikeAction);
    bandActions.byKey.insert(QStringLiteral("borders"), allBordersAction);
    bandActions.byKey.insert(QStringLiteral("fillColor"), fillColorAction);
    bandActions.byKey.insert(QStringLiteral("alignLeft"), alignLeftAction);
    bandActions.byKey.insert(QStringLiteral("alignCenter"), alignCenterAction);
    bandActions.byKey.insert(QStringLiteral("alignRight"), alignRightAction);
    bandActions.byKey.insert(QStringLiteral("wrap"), wrapAction);
    bandActions.byKey.insert(QStringLiteral("mergeCenter"), m_mergeCenterAction);
    bandActions.byKey.insert(QStringLiteral("unmerge"), m_unmergeCellsAction);
    bandActions.byKey.insert(QStringLiteral("generalFmt"), generalFmtAction);
    bandActions.byKey.insert(QStringLiteral("fixed2"), fixed2Action);
    bandActions.byKey.insert(QStringLiteral("percent2"), percentAction);
    bandActions.byKey.insert(QStringLiteral("moreDecimals"), moreDecimalsAction);
    bandActions.byKey.insert(QStringLiteral("fewerDecimals"), fewerDecimalsAction);
    bandActions.byKey.insert(QStringLiteral("fillDown"), fillDownAction);
    bandActions.byKey.insert(QStringLiteral("clearContents"), clearContentsAction);
    bandActions.byKey.insert("conditionalFormats",conditionalAction);
    bandActions.byKey.insert("dataValidation",validationAction);
    bandActions.byKey.insert("circleInvalid",circleAction);
    bandActions.byKey.insert("clearCircles",clearCircles);
    bandActions.byKey.insert(QStringLiteral("sortFilter"), listCriteriaAction);
    bandActions.byKey.insert(QStringLiteral("find"), findAction);
    bandActions.byKey.insert(QStringLiteral("insertChart"), m_insertChartAction);
    bandActions.byKey.insert(QStringLiteral("insertLink"), m_insertLinkAction);
    bandActions.byKey.insert(QStringLiteral("insertComment"), m_insertCommentAction);
    bandActions.byKey.insert(QStringLiteral("pythonWorkspace"), workspace);
    bandActions.byKey.insert(QStringLiteral("tableFromSelection"), promote);
    bandActions.byKey.insert(QStringLiteral("insertRows"), insertRowsAction);
    bandActions.byKey.insert(QStringLiteral("insertCols"), insertColumnsAction);
    bandActions.byKey.insert(QStringLiteral("addSheet"), addSheetAction);
    bandActions.byKey.insert(QStringLiteral("nameManager"), nameManager);
    bandActions.byKey.insert(QStringLiteral("enterTemporal"), enterTemporalAction);
    bandActions.byKey.insert(QStringLiteral("functionHelp"), functionHelp);
    bandActions.byKey.insert(QStringLiteral("pickReference"), m_pickReferenceAction);
    bandActions.byKey.insert(QStringLiteral("tracePrecedents"), tracePrecedentsAction);
    bandActions.byKey.insert(QStringLiteral("traceDependents"), traceDependentsAction);
    bandActions.byKey.insert(QStringLiteral("calculateSelection"), calculate);
    bandActions.byKey.insert(QStringLiteral("operationJobs"), jobs);
    bandActions.byKey.insert(QStringLiteral("saveNamedView"), saveNamedListViewAction);
    bandActions.byKey.insert(QStringLiteral("applyNamedView"), applyNamedListViewAction);
    bandActions.byKey.insert(QStringLiteral("clearList"), clearListAction);
    bandActions.byKey.insert(QStringLiteral("relationalWorkbench"), tables);
    bandActions.byKey.insert(QStringLiteral("relationships"), relationshipsAction);
    bandActions.byKey.insert(QStringLiteral("importFile"), importAction);
    bandActions.byKey.insert(QStringLiteral("exportFile"), exportAction);
    bandActions.byKey.insert(QStringLiteral("refreshStored"), refreshStoredDataAction);
    bandActions.byKey.insert(QStringLiteral("runMacro"), runMacroAction);
    bandActions.byKey.insert(QStringLiteral("approveCode"), approveCodeAction);
    bandActions.byKey.insert(QStringLiteral("issuesToggle"), issuesDock->toggleViewAction());
    bandActions.byKey.insert(QStringLiteral("freezeTopRow"), m_freezeAction);
    bandActions.byKey.insert(QStringLiteral("freezeFirstColumn"), m_freezeColumnAction);
    bandActions.byKey.insert(QStringLiteral("freezePanes"), m_freezePanesAction);
    bandActions.byKey.insert(QStringLiteral("unfreezePanes"), m_unfreezePanesAction);
    bandActions.byKey.insert(QStringLiteral("fitColumns"), fitColumnsAction);
    bandActions.byKey.insert(QStringLiteral("showHidden"), showHiddenAllAction);
    bandActions.byKey.insert(QStringLiteral("savePortableView"), savePortable);
    bandActions.byKey.insert(QStringLiteral("loadPortableView"), loadPortable);
    bandActions.byKey.insert(QStringLiteral("navigatorToggle"), m_navigatorDock->toggleViewAction());
    bandActions.byKey.insert(QStringLiteral("chartDockToggle"), m_chartDock->toggleViewAction());
    bandActions.byKey.insert(QStringLiteral("commentsDockToggle"), m_commentsPanel->toggleViewAction());
    bandActions.byKey.insert(QStringLiteral("issuesDockToggle"), issuesDock->toggleViewAction());
    bandActions.byKey.insert(QStringLiteral("editChart"), m_editChartAction);
    bandActions.byKey.insert(QStringLiteral("chartToFront"), m_chartToFrontAction);
    bandActions.byKey.insert(QStringLiteral("chartToBack"), m_chartToBackAction);
    bandActions.byKey.insert(QStringLiteral("selectPrevChart"), m_selectPreviousChartAction);
    bandActions.byKey.insert(QStringLiteral("selectNextChart"), m_selectNextChartAction);
    bandActions.byKey.insert(QStringLiteral("deleteChart"), m_deleteChartAction);
    m_commandBand->bindActions(bandActions);

    connect(m_commandBand, &CommandBand::workspaceModeRequested, this, [this](CommandBand::WorkspaceMode mode) {
        showRelational(mode == CommandBand::WorkspaceMode::TablesAndSql);
    });
    connect(m_commandBand, &CommandBand::commandPaletteRequested, this, &MainWindow::showCommandPalette);
    connect(m_commandBand, &CommandBand::densityChanged, this, [this](CommandBand::Density) {
        saveModernUiState();
    });
    connect(m_commandBand, &CommandBand::chartTypeQuickRequested, this, [this](const QString &type) {
        if (m_busy || m_unknown || m_info.isEmpty() || sheetCovered()
            || m_info.value("readonly").toBool() || m_model->projected()
            || chartPickActive() || m_externalPicking || m_pickingReference) {
            updateChartActions();
            return;
        }
        if (m_charts && !m_charts->selectedChart().isEmpty() && m_chartPanel) {
            if (m_chartPanel->chartId() != m_charts->selectedChart()) {
                m_chartPanel->setChart(panelChart(m_charts->selectedChart()));
            }
            if (auto *btn = m_chartPanel->findChild<QToolButton *>(QStringLiteral("chartType_") + type)) {
                if (btn->isEnabled()) {
                    btn->click();
                    updateChartActions();
                    return;
                }
            }
            updateChartActions();
            return;
        }
        insertChart();
        updateChartActions();
    });
    connect(m_charts, &ChartLayer::selectionChanged, this, [this](const QString &selectedId) {
        if (!m_commandBand || sheetCovered()) return;
        const bool hasChart = !selectedId.isEmpty();
        m_commandBand->setContextTab(hasChart ? CommandBand::ContextTab::ChartDesign : CommandBand::ContextTab::None, hasChart);
        updateChartActions();
    });

    m_commandPalette = new CommandPaletteDialog(this);
    m_functionHelper = new FunctionHelperDialog(this);
    m_functionHelper->hide();
    connect(m_functionHelper, &FunctionHelperDialog::parametersEdited, this, &MainWindow::onFunctionHelperEdited);
    connect(m_functionHelper, &FunctionHelperDialog::breadcrumbSelected, this, [this](int stackIndex) {
        m_helperSelectedStackIndex = stackIndex;
        m_helperHasBounds = false;
        m_helperLiveSpanStart = -1;
        m_helperLiveSpanLength = 0;
        bool inCell = false;
        if (auto *editor = activeFormulaEditor(&inCell)) {
            syncFunctionHelperFromEditor(editor, inCell);
        }
    });
    connect(m_functionHelper, &FunctionHelperDialog::applyRequested, this, &MainWindow::onFunctionHelperApply);
    connect(m_functionHelper, &FunctionHelperDialog::dismissRequested, this, &MainWindow::onFunctionHelperDismiss);
    connect(m_functionHelper, &FunctionHelperDialog::showOnFunctionEditToggled, this, &MainWindow::onFunctionHelperShowOnEditToggled);
    connect(m_functionHelper, &FunctionHelperDialog::activeParameterChanged, this, [this](int) {
        if (m_pointSpan.active) {
            m_pointSpan.clear();
            updateLivePointVisuals();
        }
        m_helperLiveSpanStart = -1;
        m_helperLiveSpanLength = 0;
        updateChartPassThrough();
    });
    connect(m_grid->verticalScrollBar(), &QScrollBar::valueChanged, this, [this] { repositionFunctionHelper(); });
    connect(m_grid->horizontalScrollBar(), &QScrollBar::valueChanged, this, [this] { repositionFunctionHelper(); });
    add(help, tr("Preview capabilities"), {}, [this] {
        m_client->request("/v1/capabilities", {}, [this](QJsonObject, QString error) {
            if (!error.isEmpty()) issue(error);
            else QMessageBox::information(this, tr("Development preview"), tr("Qt Widgets/C++ desktop • SQLite • Python REST service\n\nAvailable: cell entry, bounded viewports, the published formula tier, copy/paste, fill, wrap/borders, cell Undo/Redo, bounded sheet and row/column edits, list views, scoped search, CSV and bounded XLSX/ODS selection/workbook interchange. Sheet sizes, hiding and frozen panes use local desktop preferences.\n\nUnavailable: unrestricted reference transforms, managed SQL, workbook code authoring and remote binding.\n\nThese limits are recorded in docs/design/implementation-status.md."));
        }, false);
    });
    add(help, tr("About DataHorizon"), {}, [this] { QMessageBox::about(this, tr("DataHorizon"), tr("DataHorizon 0.1 development preview\nAll DataHorizon components: GNU GPL version 3 only.\nThird-party dependencies retain their licenses.\nSee repository licensing materials.")); });

    add(view,tr("Read current cell…"),QKeySequence(tr("Ctrl+Shift+I")),[this]{
        const auto index=m_grid->currentIndex();
        const auto text=index.isValid()?m_model->data(index,Qt::AccessibleTextRole).toString():tr("No current cell");
        QMessageBox dialog(QMessageBox::Information,tr("Current cell"),text,QMessageBox::Ok,this);
        dialog.setTextFormat(Qt::PlainText);dialog.setObjectName("currentCellDescription");dialog.exec();
    })->setObjectName("readCurrentCellAction");
    connect(m_grid->selectionModel(), &QItemSelectionModel::currentChanged, this, [this](const QModelIndex &, const QModelIndex &previous) {
        ++m_navigationGeneration;if(!m_applyingNavigation)m_navigationExtending=false;
        if (m_source->isModified() && !resolveDraft()) {
            if (previous.isValid()) { QSignalBlocker blocker(m_grid->selectionModel()); m_grid->setCurrentIndex(previous); }
            syncSource();
            return;
        }
        if (!m_formulaCrossSheet) {
            hideFunctionHelper(true);
        }
        syncSource();
    });
    connect(m_tabs, &QTabBar::currentChanged, this, &MainWindow::changeSheet);
    connect(m_source, &QLineEdit::returnPressed, this, [this] {
        hideFunctionHelper(true);
        submitDraft();
    });
    connect(m_address,&QLineEdit::returnPressed,this,[this] {
        if(m_busy || m_unknown || m_info.isEmpty()) return;
        if(m_model->projected()) {issue("Clear the list view before navigating by source address.");return;}
        // A cell address always wins; anything else is looked up as a name.
        const auto text=m_address->text().trimmed();
        const auto match=QRegularExpression("^\\$?([A-Za-z]{1,3})\\$?([1-9][0-9]{0,6})(?::\\$?([A-Za-z]{1,3})\\$?([1-9][0-9]{0,6}))?$").match(text);
        if(!match.hasMatch()) {
            if(!m_namesReady){issue(tr("Names are being read. Try again in a moment."));return;}
            const auto name=nameByText(text);
            if(!name.isEmpty()){goToName(name);return;}
            static const QRegularExpression identifier(QStringLiteral("^[A-Za-z_][A-Za-z0-9_]*$"));
            if(identifier.match(text).hasMatch()){issue(tr("No cell address or name matches %1. Use a cell, a range such as B2:D20, or a name from the Name manager.").arg(text));return;}
            issue("Use a cell or rectangular range within A1:XFD1048576, such as B2:D20.");return;
        }
        auto column=[](const QString &name){int value=0;for(auto ch:name.toUpper())value=value*26+ch.unicode()-'A'+1;return value;};
        const int row=match.captured(2).toInt(),col=column(match.captured(1));
        const int endRow=match.captured(4).isEmpty()?row:match.captured(4).toInt();
        const int endCol=match.captured(3).isEmpty()?col:column(match.captured(3));
        if(qMax(row,endRow)>1048576 || qMax(col,endCol)>16384) {
            issue("Use a cell or rectangular range within A1:XFD1048576, such as B2:D20.");return;
        }
        goToRange(qMin(row,endRow),qMin(col,endCol),qMax(row,endRow),qMax(col,endCol),row,col);
    });
    auto referenceViews=m_frozenTop->views();referenceViews.append(m_grid);for(auto *pane:referenceViews){pane->installEventFilter(this);pane->viewport()->installEventFilter(this);pane->horizontalHeader()->viewport()->installEventFilter(this);pane->verticalHeader()->viewport()->installEventFilter(this);}
    connect(m_model,&QAbstractItemModel::modelAboutToBeReset,this,[this]{finishReferencePick(false);if(!m_switchingFormulaSheet){hideFunctionHelper(true);clearFormulaPointSession(true);}if(!m_changingSheet)cancelExternalReferencePick();});
    // A chart range pick follows the grid's selection on any sheet, and ends
    // when a cell edit starts in the formula bar or in a cell, or focus goes
    // to another text field outside the chart panel.
    connect(m_grid->selectionModel(),&QItemSelectionModel::selectionChanged,this,[this]{
        normalizeMergeSelection();
        if(chartPickActive() && !m_chartPickReturning)updateChartPick(true);
    });
    connect(qApp,&QApplication::focusChanged,this,[this](QWidget *old,QWidget *now){
        if (m_functionHelper && m_functionHelper->isVisible()) {
            auto *cellEd = activeCellEditor();
            if (now && m_functionHelper->isHelperWidget(now)) {
                const QVariant idx = now->property("dhParamIndex");
                if (idx.isValid()) {
                    m_functionHelper->rememberFocusedParameter(idx.toInt());
                }
            } else if (old && m_functionHelper->isHelperWidget(old)) {
                const QVariant idx = old->property("dhParamIndex");
                if (idx.isValid()) {
                    m_functionHelper->rememberFocusedParameter(idx.toInt());
                }
                if (now == m_source) {
                    m_functionHelper->clearActiveParameterTarget();
                    m_helperLiveSpanStart = -1;
                    m_helperLiveSpanLength = 0;
                } else if (now && now->window() == this && now != cellEd
                           && !isFormulaCompanionWidget(now) && !m_formulaCrossSheet) {
                    m_sourceFormulaEditing = false;
                    m_pointSpan.clear();
                    m_helperLiveSpanStart = -1;
                    m_helperLiveSpanLength = 0;
                    hideFunctionHelper(true);
                    updateLivePointVisuals();
                    updateChartPassThrough();
                }
            } else if (now && now == m_source) {
                m_functionHelper->clearActiveParameterTarget();
                m_helperLiveSpanStart = -1;
                m_helperLiveSpanLength = 0;
            } else if (old == m_source && now && now->window() == this && now != cellEd
                       && !isFormulaCompanionWidget(now) && !m_formulaCrossSheet) {
                m_sourceFormulaEditing = false;
                m_pointSpan.clear();
                m_helperLiveSpanStart = -1;
                m_helperLiveSpanLength = 0;
                hideFunctionHelper(true);
                updateLivePointVisuals();
                updateChartPassThrough();
            }
        }
        if(!chartPickActive() || !now)return;
        // Any text field outside the chart panel (the formula bar, the
        // address box) takes Enter itself; so does a cell editor.
        bool editor=qobject_cast<QLineEdit *>(now) && !m_chartPanel->isAncestorOf(now);
        auto views=m_frozenTop->views();views.append(m_grid);
        for(auto *view:views)editor=editor || (now!=view->viewport() && view->viewport()->isAncestorOf(now));
        if(editor)cancelChartPick();
    });
    connect(m_client,&RestClient::configured,this,[this]{
        finishReferencePick(false);hideFunctionHelper(true);clearFormulaPointSession(true);cancelExternalReferencePick();
        ++m_geometryGeneration;
        if(m_presentationCommitTimer)m_presentationCommitTimer->stop();
        m_presentationDirty=false;m_headerResizeDirty=false;m_presentationFetchPending=false;
        m_pendingPresentationOp.clear();m_pendingPresentationPayload={};
        m_hadNativePresentation=false;m_lastNativePresentation={};m_nativePresentationKeys.clear();
        m_geometryWorkbook.clear();m_geometrySheet.clear();
        m_sheetGeometry.clear();applySheetSpans();
        if(m_mergeDiscardReview)m_mergeDiscardReview->reject();
        if(m_viewReviewOpen)m_viewReview->reject();
    });
    m_toolbar->hide();
    restoreModernUiState();
    updateCommandBandInfo();
    updateNavigatorSnapshot();
    setBusy(true);
}

void MainWindow::fitVisibleWrappedRows() {
    updateVisibleCalculations();
    QScopedValueRollback<bool> applying(m_applyingView,true);
    // Only inspect loaded visible cells; never resize a million-row model to
    // contents or fetch full sources to measure presentation.
    QList<int> rows,columns;
    for(int row=0;row<m_frozenTop->frozenRows();++row)rows.append(row);
    for(int col=0;col<m_frozenTop->frozenColumns();++col)columns.append(col);
    for(int row=qMax(0,m_grid->rowAt(0));row<m_model->rowCount() && rows.size()<64;++row) {
        if(m_grid->rowViewportPosition(row)>m_grid->viewport()->height())break;
        if(!m_grid->isRowHidden(row) && !rows.contains(row))rows.append(row);
    }
    for(int col=qMax(0,m_grid->columnAt(0));col<m_model->columnCount() && columns.size()<16;++col) {
        if(m_grid->columnViewportPosition(col)>m_grid->viewport()->width())break;
        if(!m_grid->isColumnHidden(col) && !columns.contains(col))columns.append(col);
    }
    const int defRow=m_presentation.defaultRowHeight;
    const auto previous=m_wrappedRows;
    for(int row:previous)if(!rows.contains(row)){m_frozenTop->resizeSection(false,row,defRow);m_wrappedRows.remove(row);}
    for(int row:rows) {
        const int srcRow = m_model->sourceRow(row);
        if(m_presentation.isRowHidden(srcRow) && !m_grid->isRowHidden(row) && row >= m_frozenTop->frozenRows()) {
            m_grid->setRowHidden(row, true);
            m_hiddenViewRows.insert(row);
            continue;
        }
        if(m_presentation.hasCustomRowHeight(srcRow)) {
            const int customH = m_presentation.rowHeight(srcRow);
            if(m_grid->rowHeight(row) != customH) {
                m_frozenTop->resizeSection(false, row, customH);
                m_sizedRows.insert(row);
            }
            continue;
        }
        int height=defRow;bool loaded=false;
        for(int col:columns) {
            const auto index=m_model->index(row,col);
            if(!m_model->loaded(index)) continue;
            loaded=true;
            if(!m_model->effectiveStyle(index)["wrap"].toBool()) continue;
            const QFontMetrics metrics(qvariant_cast<QFont>(m_model->data(index,Qt::FontRole)));
            const auto bounds=metrics.boundingRect(QRect(0,0,qMax(1,m_frozenTop->sectionSize(true,col)-8),0),Qt::TextWordWrap,
                                                  m_model->data(index).toString());
            height=qMax(height,qMin(260,bounds.height()+8));
        }
        if(loaded && (height>defRow || m_wrappedRows.contains(row))) {
            if(m_grid->rowHeight(row)!=height) m_frozenTop->resizeSection(false,row,height);
            if(height>defRow) m_wrappedRows.insert(row); else m_wrappedRows.remove(row);
        }
    }
}

void MainWindow::updateVisibleCalculations() {
    if(!m_frozenTop)return;
    auto views=m_frozenTop->views();views.append(m_grid);QList<QRect> ranges;
    for(auto *view:views) {
        if(!view->isVisible() || m_model->rowCount()==0)continue;
        const int firstRow=qMax(0,view->rowAt(0)),firstCol=qMax(0,view->columnAt(0));
        int lastRow=view->rowAt(view->viewport()->height()-1),lastCol=view->columnAt(view->viewport()->width()-1);
        if(lastRow<0)lastRow=qMin(m_model->rowCount()-1,firstRow+512);
        if(lastCol<0)lastCol=qMin(m_model->columnCount()-1,firstCol+256);
        ranges.append(QRect(firstCol,firstRow,lastCol-firstCol+1,lastRow-firstRow+1));
    }
    m_model->setVisibleRanges(ranges);
}

QString MainWindow::viewSettingsPath() const {
    if(!m_options.viewStatePath.isEmpty()) return m_options.viewStatePath;
    return qEnvironmentVariable("DATAHORIZON_VIEW_STATE",QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation)+"/views.ini");
}

void MainWindow::portableView(bool save) {
    if(m_busy || m_unknown || m_info.isEmpty() || (save && m_info["readonly"].toBool()))return;
    const auto target=targetContext();const auto key=m_viewKey;captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    if(save){
        m_presentationCommitTimer->stop();
        m_presentationDirty=false;
        saveViewState();
        const auto payload=m_presentation.encode();
        auto request=target;request["action"]="metadata_set";request["namespace"]="presentation";request["id"]="view";request["payload"]=payload;request["label"]="Save portable view";
        m_pendingPresentationOp=submit(request);
        if(!m_pendingPresentationOp.isEmpty()) m_pendingPresentationPayload=payload;
        return;
    }
    auto request=target;request.remove("workbook");request["expected_state"]=target["expected_state"];
    m_client->request(base()+"/metadata/read",request,[this,target,key](QJsonObject result,QString error){
        if(!error.isEmpty()){issue(error);return;}if(!matchesTarget(target) || m_viewKey!=key || m_source->isModified())return;
        QJsonObject view;bool found=false;for(const auto &value:result["objects"].toArray()){const auto item=value.toObject();if(item["namespace"]=="presentation" && item["id"]=="view"){view=item["payload"].toObject();found=true;}}
        if(!found){issue("No portable view is stored for this sheet.");return;}
        m_presentationCommitTimer->stop();
        m_presentationDirty=false;
        bool invalidNamed=false;
        const auto decoded=SheetPresentation::decode(view,&invalidNamed,[](const QString &name,const QJsonObject &raw,QJsonObject &norm){
            return validListViewName(name) && normalizedListView(raw,norm);
        });
        if(invalidNamed) issue("Invalid saved list view preferences were ignored. Workbook data is unchanged.");
        m_lastNativePresentation=view;
        m_hadNativePresentation=true;
        applyPresentationState(decoded,true);
        m_status->setText(tr("Loaded portable view and named lists • Inputs retained"));
    });
}

void MainWindow::saveModernUiState() {
    if (m_applyingModernUiState) return;
    QSettings settings(viewSettingsPath() + QStringLiteral(".ui.ini"), QSettings::IniFormat);
    if (m_commandBand) {
        QString densityStr = QStringLiteral("expanded");
        if (m_commandBand->density() == CommandBand::Density::Compact) {
            densityStr = QStringLiteral("compact");
        } else if (m_commandBand->density() == CommandBand::Density::Hidden) {
            densityStr = QStringLiteral("hidden");
        }
        settings.setValue(QStringLiteral("modernUi/commandBandDensity"), densityStr);
    }
    if (m_navigatorUserOverridden) {
        settings.setValue(QStringLiteral("modernUi/navigatorVisible"), m_navigatorUserVisible);
    }
    settings.sync();
}

void MainWindow::restoreModernUiState() {
    QScopedValueRollback<bool> guard(m_applyingModernUiState, true);
    QSettings settings(viewSettingsPath() + QStringLiteral(".ui.ini"), QSettings::IniFormat);
    if (m_commandBand) {
        const QString densityStr = settings.value(QStringLiteral("modernUi/commandBandDensity"),
                                                  QStringLiteral("expanded")).toString().toLower();
        CommandBand::Density density = CommandBand::Density::Expanded;
        if (densityStr == QLatin1String("compact")) {
            density = CommandBand::Density::Compact;
        } else if (densityStr == QLatin1String("hidden")) {
            density = CommandBand::Density::Hidden;
        }
        m_commandBand->setDensity(density);
    }
    if (m_navigatorDock) {
        QScopedValueRollback<bool> navGuard(m_applyingNavigatorVisibility, true);
        if (settings.contains(QStringLiteral("modernUi/navigatorVisible"))) {
            m_navigatorUserOverridden = true;
            m_navigatorUserVisible = settings.value(QStringLiteral("modernUi/navigatorVisible")).toBool();
            m_navigatorDock->setVisible(m_navigatorUserVisible);
        } else {
            m_navigatorUserOverridden = false;
            m_navigatorUserVisible = false;
            m_navigatorDock->hide();
        }
    }
    AppSettings appSettings(viewSettingsPath() + QStringLiteral(".ui.ini"));
    m_showFunctionHelperOnEdit = appSettings.showFunctionHelperOnEdit();
    m_showTooltipWhenHelperOff = appSettings.showCompactTooltipWhenHelperOff();
    applyFunctionHelperTooltipPolicy();
}

void MainWindow::updateCommandBandInfo() {
    if (!m_commandBand) return;
    if (m_info.isEmpty()) {
        m_commandBand->setWorkbookInfo(tr("No workbook"), tr("Local SQLite"), false);
        m_commandBand->setCalculationBadge(QString(), true);
        return;
    }
    const QString path = m_info.value("path").toString();
    const QString title = path.isEmpty() ? tr("Untitled") : QFileInfo(path).fileName();
    const bool readOnly = m_info.value("readonly").toBool();
    const bool repair = m_info.value("repair").toBool();
    const QString pill = repair
        ? tr("SQLite · Repair")
        : readOnly
            ? tr("SQLite · Read-only")
            : isRecoveryPath(path)
                ? tr("SQLite · Draft")
                : tr("SQLite · Auto-saved");
    m_commandBand->setWorkbookInfo(title, pill, readOnly || repair);
    if (m_unknown) {
        m_commandBand->setCalculationBadge(tr("Reconcile needed"), false);
    } else if (m_busy) {
        m_commandBand->setCalculationBadge(tr("Calculating…"), false);
    } else {
        m_commandBand->setCalculationBadge(tr("Calc: Background"), true);
    }
}

void MainWindow::updateCommandBandPythonBadge() {
    if (!m_commandBand) return;
    const QJsonArray modules = m_codeCatalog.value("modules").toArray();
    if (m_info.isEmpty() || modules.isEmpty()) {
        m_commandBand->setPythonApprovalBadge(QString(), true);
        return;
    }
    const bool approved = m_codeCatalog.value("approved").toBool();
    m_commandBand->setPythonApprovalBadge(
        approved ? tr("Python: Approved") : tr("Python: Approval required"),
        approved);
}

void MainWindow::updateStatusPillTone() {
    if (!m_status) return;
    const QString text = m_status->text();
    const bool hasBook = !m_info.isEmpty();
    const bool readOnly = hasBook && m_info.value("readonly").toBool();
    const bool repair = hasBook && m_info.value("repair").toBool();
    if (m_unknown || m_refreshFailed || !m_bindingRejection.isEmpty()
        || text.contains(QLatin1String("failed"), Qt::CaseInsensitive)
        || text.contains(QLatin1String("Rejected"))
        || text.contains(QLatin1String("Rolled back"))
        || text.contains(QLatin1String("Outcome unknown"))
        || text.contains(QLatin1String("Service stopped"))) {
        GridChrome::setPillTone(m_status, GridChrome::PillTone::Error);
    } else if (m_externalPicking || readOnly || repair
               || text.contains(QLatin1String("Recovered draft"))
               || text.contains(QLatin1String("Draft target unavailable"))) {
        GridChrome::setPillTone(m_status, GridChrome::PillTone::Warning);
    } else if (m_busy || m_model->projected() || m_calcPending || m_calcVerifying
               || text.contains(QLatin1String("Background snapshot"))
               || text.contains(QLatin1String("Calculating…"))
               || text.contains(QLatin1String("Verifying stored results"))) {
        GridChrome::setPillTone(m_status, GridChrome::PillTone::Info);
    } else if (hasBook) {
        GridChrome::setPillTone(m_status, GridChrome::PillTone::Ok);
    } else {
        GridChrome::setPillTone(m_status, GridChrome::PillTone::Neutral);
    }
}

QString MainWindow::readyStorageStatusText() const {
    return m_info["readonly"].toBool()
        ? tr("Read-only • Visible formulas calculate in background")
        : tr("Stored automatically • Visible formulas calculate in background");
}

bool MainWindow::canShowCalculationStatus() const {
    if (!m_status || m_info.isEmpty() || m_busy || m_unknown || m_refreshFailed
        || m_externalPicking || m_releasing || m_shuttingDown || sheetCovered()) return false;
    if (m_model && m_model->projected()) return false;
    if (m_pickingReference || m_formulaCrossSheet || chartPickActive()
        || m_painterPending || !m_painterRows.isEmpty()) return false;
    if (!m_bindingRejection.isEmpty() || !m_recoveredDraft.isEmpty()) return false;
    const QString current = m_status->text();
    if (m_calcStatusActive) return current == m_calcStatusText;
    return current == readyStorageStatusText();
}

void MainWindow::stopCalculationStatusPolling(bool restoreStatus, bool resetSession) {
    ++m_calcPollSerial;
    if (m_calcStatusTimer) m_calcStatusTimer->stop();
    m_calcStatusInFlight = false;
    m_calcPollCount = 0;
    m_calcPending = false;
    m_calcVerifying = false;
    if (resetSession) {
        m_calcLastGeneration = 0;
        m_calcErrorCount = 0;
        m_calcSettledAttempted = false;
        m_calcSettledGen = 0;
        m_calcSettledState.clear();
    }
    if (restoreStatus && m_calcStatusActive && canShowCalculationStatus()) {
        m_status->setText(readyStorageStatusText());
    }
    m_calcStatusActive = false;
    m_calcStatusText.clear();
    updateStatusPillTone();
}

void MainWindow::startCalculationStatusPolling(const QJsonObject &initialStatus, bool forcePoll) {
    if (m_shuttingDown || m_releasing || m_unknown || m_refreshFailed || sheetCovered() || m_info.isEmpty()) return;
    if (!initialStatus.isEmpty()) {
        applyCalculationStatus(initialStatus, m_info.value("state").toString(), true);
        return;
    }
    if (!forcePoll) return;
    if (m_calcSettledAttempted && m_calcSettledState == m_info.value("state").toString()
        && m_calcSettledGen == m_calcLastGeneration && !m_calcPending && !m_calcVerifying) return;
    if (m_calcErrorCount >= 20) return;
    if (m_calcStatusInFlight || (m_calcStatusTimer && m_calcStatusTimer->isActive())) return;
    if (!m_calcPending && !m_calcVerifying) m_calcPollCount = 0;
    if (m_calcStatusTimer) {
        m_calcStatusTimer->setInterval(100);
        m_calcStatusTimer->start();
    }
}

void MainWindow::pollCalculationStatus() {
    if (m_shuttingDown || m_releasing || m_unknown || m_refreshFailed || sheetCovered()
        || m_info.isEmpty() || m_calcStatusInFlight) return;
    if (m_busy) {
        if ((m_calcPending || m_calcVerifying) && m_calcStatusTimer) {
            m_calcStatusTimer->setInterval(250);
            m_calcStatusTimer->start();
        }
        return;
    }
    const auto serial = m_calcPollSerial;
    const auto workbook = m_info.value("id").toString();
    const auto state = m_info.value("state").toString();
    const auto service = m_client->url();
    m_calcStatusInFlight = true;
    ++m_calcPollCount;
    QPointer<MainWindow> self = this;
    m_client->request(base() + "/calculation/status", {}, [self, serial, workbook, state, service](QJsonObject reply, QString error) {
        if (!self || serial != self->m_calcPollSerial || service != self->m_client->url()
            || workbook != self->m_info.value("id").toString()
            || self->m_shuttingDown || self->m_releasing || self->m_unknown
            || self->m_refreshFailed || self->sheetCovered()) return;
        self->m_calcStatusInFlight = false;
        if (!error.isEmpty()) {
            ++self->m_calcErrorCount;
            if (self->m_model->hasPendingVisibleTiles() && self->m_calcErrorCount < 20 && self->m_calcStatusTimer) {
                self->m_calcStatusTimer->setInterval(250);
                self->m_calcStatusTimer->start();
            } else {
                self->stopCalculationStatusPolling(true);
            }
            return;
        }
        self->m_calcErrorCount = 0;
        const auto replyState = reply.value("state").toString();
        if (!replyState.isEmpty() && replyState != state) {
            self->stopCalculationStatusPolling(false);
            if (replyState != self->m_info.value("state").toString()) {
                emit self->m_model->externalChange();
            }
            return;
        }
        self->applyCalculationStatus(reply.value("calculation_status").toObject(), replyState, false);
    }, false);
}

void MainWindow::applyCalculationStatus(const QJsonObject &status, const QString &state, bool initial) {
    if (m_shuttingDown || m_releasing || m_unknown || m_refreshFailed || sheetCovered() || m_info.isEmpty()) return;
    const QString currentState = m_info.value("state").toString();
    if (!state.isEmpty() && state != currentState) return;
    const quint64 generation = status.value("generation").toVariant().toULongLong();
    const bool verifying = status.value("verifying").toBool();
    const int pendingCount = qMax(0, status.value("pending_count").toInt());
    bool generationAdvanced = false;
    if (initial) {
        m_calcLastGeneration = generation;
    } else if (generation > m_calcLastGeneration) {
        m_calcLastGeneration = generation;
        generationAdvanced = true;
    }
    const bool canShowStatus = canShowCalculationStatus();
    if (verifying || pendingCount > 0) {
        m_calcSettledAttempted = false;
        m_calcVerifying = verifying;
        m_calcPending = pendingCount > 0;
        if (canShowStatus) {
            m_calcStatusActive = true;
            m_calcStatusText = verifying
                ? tr("Verifying stored results…")
                : tr("Calculating… %n cell(s)", nullptr, pendingCount);
            m_status->setText(m_calcStatusText);
            updateStatusPillTone();
        }
        if (!initial) {
            m_model->refreshPendingVisibleTiles(generation, false);
        }
        if (!m_calcStatusInFlight && m_calcStatusTimer) {
            m_calcStatusTimer->setInterval(m_calcPollCount < 5 ? 100 : 250);
            m_calcStatusTimer->start();
        }
        return;
    }
    const bool hadPending = m_calcPending || m_calcVerifying || m_model->hasPendingVisibleTiles() || generationAdvanced;
    m_calcVerifying = false;
    m_calcPending = false;
    if (m_calcStatusTimer) m_calcStatusTimer->stop();
    const bool alreadySettled = m_calcSettledAttempted && m_calcSettledState == currentState && m_calcSettledGen == generation;
    if (hadPending && !initial && !alreadySettled) {
        m_calcSettledAttempted = true;
        m_calcSettledState = currentState;
        m_calcSettledGen = generation;
        m_model->refreshPendingVisibleTiles(generation, true);
        m_summaryKey = {};
        queueSummary();
    } else if (!initial && generation > 0) {
        m_model->refreshPendingVisibleTiles(generation, false);
    }
    if (m_calcStatusActive && canShowStatus) {
        m_status->setText(readyStorageStatusText());
    }
    m_calcStatusActive = false;
    m_calcStatusText.clear();
    updateStatusPillTone();
}

void MainWindow::updateNavigatorSnapshot() {
    if (!m_navigator) return;
    if (m_info.isEmpty()) {
        m_navigator->clear();
        if (m_navigatorDock && !m_navigatorUserOverridden) {
            QScopedValueRollback<bool> guard(m_applyingNavigatorVisibility, true);
            m_navigatorDock->hide();
        }
        return;
    }
    WorkbookNavigator::Snapshot snap;
    snap.sheets = m_info.value("sheets").toArray();
    snap.activeSheetId = m_model->sheet();
    snap.tables = m_chartTables;
    snap.queries = m_chartQueries;
    snap.views = m_sqlCatalog.value("views").toArray();
    snap.usedBy = m_sqlCatalog.value("used_by").toObject();

    const bool approved = m_codeCatalog.value("approved").toBool();
    const QJsonArray bindings = m_codeCatalog.value("bindings").toArray();
    QJsonArray navModules;
    for (const auto &modVal : m_codeCatalog.value("modules").toArray()) {
        const auto mod = modVal.toObject();
        const QString name = mod["name"].toString();
        if (name.isEmpty()) continue;
        QJsonArray rules;
        for (const auto &bindVal : bindings) {
            const auto bind = bindVal.toObject();
            if (bind["module"].toString() == name) {
                rules.append(bind["function"].toString());
            }
        }
        QJsonArray macros;
        for (const auto &macroVal : mod["macros"].toArray()) {
            const auto macroObj = macroVal.toObject();
            const QString macroName = macroObj["name"].toString(macroObj["function"].toString());
            if (!macroName.isEmpty()) macros.append(macroName);
        }
        navModules.append(QJsonObject{
            {"name", name},
            {"approved", approved},
            {"rules", rules},
            {"macros", macros}
        });
    }
    snap.modules = navModules;
    snap.activeObjectKind = m_relationalActive ? QStringLiteral("table") : m_viewTab ? QStringLiteral("view") : QStringLiteral("sheet");
    snap.activeObjectId = m_relationalActive ? QString() : m_viewTab ? m_viewTab->id() : m_model->sheet();
    m_navigator->setSnapshot(snap);

    if (m_navigatorDock && !m_navigatorUserOverridden) {
        QScopedValueRollback<bool> guard(m_applyingNavigatorVisibility, true);
        if (m_navigator->hasRichObjects()) {
            m_navigatorDock->show();
        } else {
            m_navigatorDock->hide();
        }
    }
}

void MainWindow::showCommandPalette() {
    if (!m_commandPalette) {
        m_commandPalette = new CommandPaletteDialog(this);
    }
    const bool noBookOrBusy = m_busy || m_unknown || m_info.isEmpty();
    const bool readOnly = !m_info.isEmpty() && m_info.value("readonly").toBool();
    static const QSet<QString> kReadOnlySafeEditInsertSheetActions{
        QStringLiteral("copyAction"),
        QStringLiteral("goToAction"),
        QStringLiteral("findAction"),
        QStringLiteral("findNextAction"),
        QStringLiteral("findPreviousAction"),
        QStringLiteral("tracePrecedentsAction"),
        QStringLiteral("traceDependentsAction"),
        QStringLiteral("refreshStoredDataAction"),
        QStringLiteral("selectNextChartAction"),
        QStringLiteral("selectPreviousChartAction"),
        QStringLiteral("rowHeightAction"),
        QStringLiteral("columnWidthAction"),
        QStringLiteral("defaultRowHeightAction"),
        QStringLiteral("defaultColumnWidthAction"),
        QStringLiteral("fitColumnsAction"),
        QStringLiteral("resetDimensionsAction"),
        QStringLiteral("hideRowsAction"),
        QStringLiteral("hideColumnsAction"),
        QStringLiteral("showRowsAction"),
        QStringLiteral("showColumnsAction"),
    };
    static const QSet<QString> kReadOnlyBlockedOtherActions{
        QStringLiteral("tableFromSelectionAction"),
        QStringLiteral("newViewAction"),
        QStringLiteral("sourceRangeAction"),
        QStringLiteral("savePortableViewAction"),
        QStringLiteral("enterLocalizedAction"),
        QStringLiteral("declareRecordsAction"),
        QStringLiteral("importAction"),
        QStringLiteral("saveAction"),
        QStringLiteral("functionHelperAction"),
    };

    updateRecentMenu();
    QList<CommandPaletteDialog::Entry> entries;
    std::function<void(QMenu *, const QString &)> collectMenu = [&](QMenu *menu, const QString &category) {
        if (!menu || !menu->isEnabled()) return;
        for (QAction *act : menu->actions()) {
            if (!act || act->isSeparator() || !act->isVisible() || act == m_commandPaletteAction) continue;
            if (QMenu *sub = act->menu()) {
                collectMenu(sub, category);
                continue;
            }
            if (!act->isEnabled()) continue;
            const QString objName = act->objectName();
            if (noBookOrBusy) {
                if (category == tr("Edit") || category == tr("Format")
                    || category == tr("Sheet") || category == tr("Insert")
                    || category == tr("Data")) {
                    continue;
                }
                if (category == tr("Tools") && act != m_toggleCommandBandDensityAction && act != m_settingsAction) {
                    continue;
                }
                if (objName == QLatin1String("savePortableViewAction")
                    || objName == QLatin1String("loadPortableViewAction")) {
                    continue;
                }
            }
            if (readOnly) {
                if ((category == tr("Edit") || category == tr("Format")
                     || category == tr("Sheet") || category == tr("Insert"))
                    && !kReadOnlySafeEditInsertSheetActions.contains(objName)) {
                    continue;
                }
                if (kReadOnlyBlockedOtherActions.contains(objName)) {
                    continue;
                }
            }
            // The entries of Open Recent have numbers in the menu.
            const QString recent = act->property("recentWorkbook").toString();
            const QString label = recent.isEmpty() ? stripMenuMnemonic(act->text()) : tr("Open recent: %1").arg(recent);
            if (label.isEmpty()) continue;
            CommandPaletteDialog::Entry entry;
            entry.id = !objName.isEmpty() ? objName : (category + QLatin1Char(':') + label);
            entry.label = label;
            entry.category = category;
            entry.shortcutText = act->shortcut().toString(QKeySequence::NativeText);
            entry.icon = act->icon();
            entry.action = act;
            entries.append(entry);
        }
    };
    if (QMenuBar *bar = menuBar()) {
        for (QAction *top : bar->actions()) {
            if (!top || !top->isVisible()) continue;
            if (QMenu *menu = top->menu()) {
                collectMenu(menu, stripMenuMnemonic(menu->title()));
            }
        }
    }
    if (m_tabs && !noBookOrBusy) {
        const QIcon sheetIcon = UiIcons::icon(QStringLiteral("sheet"));
        for (int i = 0; i < m_tabs->count(); ++i) {
            const QString sheetId = m_tabs->tabData(i).toString();
            const QString sheetName = m_tabs->tabText(i);
            CommandPaletteDialog::Entry entry;
            entry.id = QStringLiteral("sheet:") + sheetId;
            entry.label = tr("Go to sheet: %1").arg(sheetName);
            entry.category = tr("Sheets");
            entry.icon = sheetIcon;
            entry.callback = [this, sheetId]() {
                showSheet(sheetId);
            };
            entries.append(entry);
        }
    }
    if (!noBookOrBusy && !m_chartTables.isEmpty()) {
        const QIcon tableIcon = UiIcons::icon(QStringLiteral("table"));
        for (const auto &val : m_chartTables) {
            const auto obj = val.toObject();
            const QString id = obj.value("id").toString();
            const QString name = obj.value("name").toString();
            if (id.isEmpty() && name.isEmpty()) continue;
            CommandPaletteDialog::Entry entry;
            entry.id = QStringLiteral("table:") + id;
            entry.label = tr("Open table: %1").arg(name.isEmpty() ? id : name);
            entry.category = tr("Tables & SQL");
            entry.icon = tableIcon;
            entry.callback = [this, id]() {
                if (m_busy || m_unknown || m_info.isEmpty()) return;
                const bool wasActive = m_relationalActive;
                if (!wasActive) showRelational(true);
                if (!m_relationalActive) return;
                if (auto *pages = m_relational->findChild<QTabWidget *>("relationalPages")) {
                    pages->setCurrentIndex(0);
                }
                m_relational->selectTable(id);
                if (wasActive) {
                    m_relational->refreshCatalog();
                }
            };
            entries.append(entry);
        }
    }
    if (!noBookOrBusy && !m_chartQueries.isEmpty()) {
        const QIcon sqlIcon = UiIcons::icon(QStringLiteral("sql"));
        for (const auto &val : m_chartQueries) {
            const auto obj = val.toObject();
            const QString id = obj.value("id").toString();
            const QString name = obj.value("name").toString();
            if (id.isEmpty() && name.isEmpty()) continue;
            CommandPaletteDialog::Entry entry;
            entry.id = QStringLiteral("query:") + id;
            entry.label = tr("Open query: %1").arg(name.isEmpty() ? id : name);
            entry.category = tr("Tables & SQL");
            entry.icon = sqlIcon;
            entry.callback = [this, id]() {
                if (m_busy || m_unknown || m_info.isEmpty()) return;
                if (!m_relationalActive) showRelational(true);
                if (!m_relationalActive) return;
                if (auto *pages = m_relational->findChild<QTabWidget *>("relationalPages")) {
                    pages->setCurrentIndex(1);
                }
                if (auto *qw = m_relational->findChild<QueryWorkbench *>()) {
                    qw->loadSavedQuery(id);
                }
            };
            entries.append(entry);
        }
    }
    if (!noBookOrBusy) for (const auto &value : m_sqlCatalog.value("views").toArray()) {
        const auto view = value.toObject();
        const QString id = view.value("id").toString();
        CommandPaletteDialog::Entry entry;
        entry.id = QStringLiteral("view:") + id;
        entry.label = tr("Open view: %1").arg(view.value("name").toString());
        entry.category = tr("Tables & SQL");
        entry.icon = UiIcons::icon(QStringLiteral("eye"));
        entry.callback = [this, id] { openView(id); };
        entries.append(entry);
    }
    m_commandPalette->setEntries(entries);
    m_commandPalette->openPalette();
}

void MainWindow::syncPresentationMirrors() {
    m_rowSizes.clear();
    int rowCount = 0;
    for (const SizeRange &r : m_presentation.rowRanges) {
        for (int idx = r.start; idx <= r.end && rowCount < 16384; ++idx, ++rowCount) {
            m_rowSizes[idx] = r.size;
        }
    }
    m_columnSizes.clear();
    for (const SizeRange &r : m_presentation.columnRanges) {
        for (int idx = r.start; idx <= r.end; ++idx) {
            m_columnSizes[idx] = r.size;
        }
    }
    m_hiddenRows = m_presentation.expandedHiddenRows(65536);
    m_hiddenColumns = m_presentation.expandedHiddenColumns(SheetPresentation::kMaxColumns);
    m_frozenRows = m_presentation.frozenRows;
    m_frozenColumns = m_presentation.frozenColumns;
    m_namedViews = m_presentation.namedViews;
}

void MainWindow::saveViewState() {
    if(m_viewKey.isEmpty()) return;
    m_presentation.namedViews = m_namedViews;
    m_presentation.frozenRows = m_frozenRows;
    m_presentation.frozenColumns = m_frozenColumns;
    QSettings settings(viewSettingsPath(),QSettings::IniFormat);
    settings.setValue(m_viewKey,QJsonDocument(m_presentation.encode()).toJson(QJsonDocument::Compact));
    settings.sync();
    if(settings.status()!=QSettings::NoError && !m_shuttingDown) issue("Could not save desktop view preferences. Workbook data remains stored.");
}

void MainWindow::applyPresentationState(const SheetPresentation &presentation, bool syncSettings) {
    QScopedValueRollback<bool> applying(m_applyingView, true);
    const int newDefRow = presentation.defaultRowHeight;
    const int newDefCol = presentation.defaultColumnWidth;
    if (m_frozenTop) {
        m_frozenTop->setDefaultSectionSizes(newDefRow, newDefCol);
    } else {
        m_grid->verticalHeader()->setDefaultSectionSize(newDefRow);
        m_grid->horizontalHeader()->setDefaultSectionSize(newDefCol);
    }
    for (int row : m_wrappedRows) m_grid->setRowHeight(row, newDefRow);
    m_wrappedRows.clear();
    for (int row : m_sizedRows) m_grid->setRowHeight(row, newDefRow);
    for (int col : m_sizedColumns) m_grid->setColumnWidth(col, newDefCol);
    m_sizedRows.clear();
    m_sizedColumns.clear();

    m_presentation = presentation;
    syncPresentationMirrors();
    int appliedRows = 0;
    for (const SizeRange &r : m_presentation.rowRanges) {
        for (int source = r.start; source <= r.end && appliedRows < 16384; ++source, ++appliedRows) {
            const int row = m_model->viewRow(source);
            if (row >= 0 && row < m_model->rowCount()) {
                m_grid->setRowHeight(row, r.size);
                m_sizedRows.insert(row);
            }
        }
    }
    for (const SizeRange &r : m_presentation.columnRanges) {
        for (int col = r.start; col <= r.end && col < m_model->columnCount(); ++col) {
            m_grid->setColumnWidth(col, r.size);
            m_sizedColumns.insert(col);
        }
    }
    applyVisibility();
    if (syncSettings) {
        saveViewState();
    }
}

void MainWindow::restoreViewState() {
    QScopedValueRollback<bool> applying(m_applyingView,true);
    const auto identity=m_info["path"].toString()+"/"+m_info["workbook_id"].toString()+"/"+m_model->sheet();
    const auto key="views/v1/"+QString::fromLatin1(QCryptographicHash::hash(identity.toUtf8(),QCryptographicHash::Sha256).toHex());
    if(key!=m_viewKey) {
        saveViewState();
        m_presentationCommitTimer->stop();
        m_presentationDirty=false;
        m_headerResizeDirty=false;
        m_hadNativePresentation=false;
        m_lastNativePresentation={};
        m_viewKey=key;
        QSettings settings(viewSettingsPath(),QSettings::IniFormat);
        const auto bytes=settings.value(key).toByteArray();
        const auto state=bytes.size()<=512*1024?QJsonDocument::fromJson(bytes).object():QJsonObject{};
        bool invalid=false;
        m_presentation=SheetPresentation::decode(state,&invalid,[](const QString &name,const QJsonObject &raw,QJsonObject &norm){
            return validListViewName(name) && normalizedListView(raw,norm);
        });
        if(invalid)issue("Invalid saved list view preferences were ignored. Workbook data is unchanged.");
        syncPresentationMirrors();
    }
    if (m_frozenTop) {
        m_frozenTop->setDefaultSectionSizes(m_presentation.defaultRowHeight, m_presentation.defaultColumnWidth);
    } else {
        m_grid->verticalHeader()->setDefaultSectionSize(m_presentation.defaultRowHeight);
        m_grid->horizontalHeader()->setDefaultSectionSize(m_presentation.defaultColumnWidth);
    }
    int appliedRows = 0;
    for (const SizeRange &r : m_presentation.rowRanges) {
        for (int source = r.start; source <= r.end && appliedRows < 16384; ++source, ++appliedRows) {
            const int row = m_model->viewRow(source);
            if (row >= 0 && row < m_model->rowCount()) {
                m_grid->setRowHeight(row, r.size);
                m_sizedRows.insert(row);
            }
        }
    }
    for (const SizeRange &r : m_presentation.columnRanges) {
        for (int col = r.start; col <= r.end && col < m_model->columnCount(); ++col) {
            m_grid->setColumnWidth(col, r.size);
            m_sizedColumns.insert(col);
        }
    }
    applyVisibility();
}

void MainWindow::scheduleNativePresentationCommit() {
    if (m_shuttingDown || m_applyingView || m_info.isEmpty() || m_info.value("readonly").toBool()
        || m_model->projected() || !m_listSpec.isEmpty() || sheetCovered()) {
        return;
    }
    if (m_info.value("format_version").toInt(10) < 3) {
        return;
    }
    m_presentationDirty = true;
    if (m_presentationCommitTimer) {
        m_presentationCommitTimer->start();
    }
}

void MainWindow::commitNativePresentation() {
    if (!m_presentationDirty) return;
    if (m_shuttingDown || m_info.isEmpty() || m_info.value("readonly").toBool()
        || m_model->projected() || !m_listSpec.isEmpty() || sheetCovered()
        || m_info.value("format_version").toInt(10) < 3) {
        m_presentationDirty = false;
        return;
    }
    if (m_busy || m_unknown || m_releasing || m_jobClosing || m_largeClosing || m_queryClosing
        || m_presentationFetchPending || m_traceReviewPending || m_source->isModified() || activeCellEditor()
        || m_painterPending || !m_painterRows.isEmpty()
        || m_pickingReference || m_externalPicking || chartPickActive()
        || m_chartSuggesting || !m_pendingChartSelect.isEmpty() || !m_chartToSelect.isEmpty()
        || !m_chartPlacement.isEmpty() || (m_charts && m_charts->dragInProgress())
        || QApplication::mouseButtons() != Qt::NoButton) {
        // Wait until the active edit, pick, chart interaction, or operation finishes, then retry.
        if (m_presentationCommitTimer && !m_shuttingDown && !m_unknown) {
            m_presentationCommitTimer->start(120);
        }
        return;
    }
    m_presentationDirty = false;
    m_presentation.namedViews = m_namedViews;
    m_presentation.frozenRows = m_frozenRows;
    m_presentation.frozenColumns = m_frozenColumns;
    const QJsonObject payload = m_presentation.encode();
    if (!m_hadNativePresentation && m_presentation == SheetPresentation{}) {
        return;
    }
    if (m_hadNativePresentation && payload == m_lastNativePresentation) {
        return;
    }
    QJsonObject request = targetContext();
    request["action"] = "metadata_set";
    request["namespace"] = "presentation";
    request["id"] = "view";
    request["payload"] = payload;
    request["label"] = "Update sheet view";
    const QString opId = submit(request);
    if (!opId.isEmpty()) {
        m_pendingPresentationOp = opId;
        m_pendingPresentationPayload = payload;
    }
}

void MainWindow::applySheetSpans() {
    if (!m_grid) return;
    const bool projected = m_model->projected();
    if (m_frozenTop) {
        m_frozenTop->applySpans(m_sheetGeometry.merges(), projected);
    } else {
        SheetGeometry::applySpansToView(m_grid, m_sheetGeometry.merges(), projected);
    }
}

void MainWindow::fetchSheetGeometry() {
    fetchValidations();
    const quint64 generation = ++m_geometryGeneration;
    if (m_info.isEmpty() || m_model->workbook().isEmpty() || m_model->sheet().isEmpty()) {
        m_geometryWorkbook.clear();
        m_geometrySheet.clear();
        m_sheetGeometry.clear();
        m_model->setSheetTables({}, {});
        updateTableActions();
        applySheetSpans();
        return;
    }
    const QString workbook = m_model->workbook();
    const QString sheet = m_model->sheet();
    if (workbook != m_geometryWorkbook || sheet != m_geometrySheet) {
        m_geometryWorkbook = workbook;
        m_geometrySheet = sheet;
        m_sheetGeometry.clear();
        m_model->setSheetTables({}, {});
        updateTableActions();
    }
    applySheetSpans();
    const QString state = m_model->state();
    const QString viewKey = m_viewKey;
    const QString service = m_client->url();
    const quint64 clientGen = m_client->generation();
    const QJsonObject request{{"sheet", sheet}, {"expected_state", state}};
    m_presentationFetchPending = true;

    m_client->request(base() + "/merges", request,
        [this, generation, workbook, sheet, state, service, clientGen](QJsonObject result, QString error) {
            if (generation != m_geometryGeneration || m_client->url() != service
                || m_client->generation() != clientGen || m_model->workbook() != workbook
                || m_model->sheet() != sheet || m_model->state() != state) {
                return;
            }
            if (!error.isEmpty()) {
                if (result["code"] == "STALE_STATE") m_model->externalChange();
                emit sheetGeometryLoaded();
                return;
            }
            m_sheetGeometry.setMerges(result["ranges"].toArray());
            applySheetSpans();
            normalizeMergeSelection();
            emit sheetGeometryLoaded();
        });

    const QJsonObject wbStateReq{{"expected_state", state}};
    m_client->request(base() + "/sheet-tables", wbStateReq,
        [this, generation, workbook, sheet, state, service, clientGen](QJsonObject result, QString error) {
            if (generation != m_geometryGeneration || m_client->url() != service
                || m_client->generation() != clientGen || m_model->workbook() != workbook
                || m_model->sheet() != sheet || m_model->state() != state) {
                return;
            }
            if (!error.isEmpty()) {
                if (result["code"] == "STALE_STATE") m_model->externalChange();
                updateTableActions();
                emit sheetTablesLoaded();
                return;
            }
            QSet<QString> allNames;
            QJsonArray sheetTables;
            for (const auto &entry : result["tables"].toArray()) {
                const QJsonObject obj = entry.toObject();
                const QString tname = obj["name"].toString();
                if (!tname.isEmpty()) allNames.insert(tname.toLower());
                if (obj["sheet_id"].toString() == sheet || obj["sheet"].toString() == sheet) {
                    sheetTables.append(obj);
                }
            }
            m_workbookTableNames = allNames;
            QJsonObject afObj;
            for (const auto &entry : result["auto_filters"].toArray()) {
                const QJsonObject obj = entry.toObject();
                if (obj["sheet_id"].toString() == sheet || obj["sheet"].toString() == sheet) {
                    afObj = obj;
                    break;
                }
            }
            m_model->setSheetTables(sheetTables, afObj);
            updateTableActions();
            if (m_grid && m_grid->viewport()) m_grid->viewport()->update();
            if (m_frozenTop) {
                for (auto *pane : m_frozenTop->views()) {
                    if (pane && pane->viewport()) pane->viewport()->update();
                }
            }
            emit sheetTablesLoaded();
        });

    m_client->request(base() + "/metadata/read", request,
        [this, generation, workbook, sheet, state, viewKey, service, clientGen](QJsonObject result, QString error) {
            if (generation != m_geometryGeneration || m_client->url() != service
                || m_client->generation() != clientGen || m_model->workbook() != workbook
                || m_model->sheet() != sheet || m_model->state() != state || m_viewKey != viewKey) {
                return;
            }
            m_presentationFetchPending = false;
            if (!error.isEmpty()) {
                if (result["code"] == "STALE_STATE") m_model->externalChange();
                emit sheetPresentationLoaded();
                return;
            }
            QJsonObject view;
            bool found = false;
            for (const auto &value : result["objects"].toArray()) {
                const auto item = value.toObject();
                if (item["namespace"] == "presentation" && item["id"] == "view") {
                    view = item["payload"].toObject();
                    found = true;
                    break;
                }
            }
            if (found) {
                m_hadNativePresentation = true;
                if (!viewKey.isEmpty()) m_nativePresentationKeys.insert(viewKey);
                m_lastNativePresentation = view;
                if (!m_presentationDirty && !m_source->isModified()) {
                    auto decoded = SheetPresentation::decode(view, nullptr,
                        [](const QString &name, const QJsonObject &raw, QJsonObject &norm) {
                            return validListViewName(name) && normalizedListView(raw, norm);
                        });
                    if (decoded.namedViews.isEmpty() && !m_namedViews.isEmpty()) {
                        decoded.namedViews = m_namedViews;
                    }
                    if (decoded != m_presentation) {
                        applyPresentationState(decoded, true);
                    }
                }
            } else if ((m_hadNativePresentation || m_nativePresentationKeys.contains(viewKey))
                       && !m_presentationDirty && !m_source->isModified()) {
                // Native presentation was removed (e.g., via Undo of the first view edit on this or another sheet).
                m_hadNativePresentation = false;
                m_nativePresentationKeys.remove(viewKey);
                m_lastNativePresentation = {};
                SheetPresentation reset;
                reset.namedViews = m_namedViews;
                applyPresentationState(reset, true);
            }
            emit sheetPresentationLoaded();
        });
}

void MainWindow::normalizeMergeSelection() {
    if (m_normalizingMergeSelection || m_applyingView || m_changingSheet || !m_grid
        || !m_grid->selectionModel() || m_model->projected() || m_sheetGeometry.isEmpty()) {
        return;
    }
    if (m_frozenTop && m_frozenTop->selectionController()->isSelecting()) {
        return;
    }
    QScopedValueRollback<bool> guard(m_normalizingMergeSelection, true);
    auto *selModel = m_grid->selectionModel();
    const auto ranges = selModel->selection();
    const bool singleCellSelection = ranges.isEmpty()
        || (ranges.size() == 1 && ranges.first().height() == 1 && ranges.first().width() == 1);
    const QModelIndex current = m_grid->currentIndex();
    if (current.isValid() && singleCellSelection) {
        const auto anchor = m_sheetGeometry.anchorFor(current.row() + 1, current.column() + 1);
        if (anchor.first - 1 != current.row() || anchor.second - 1 != current.column()) {
            selModel->setCurrentIndex(m_model->index(anchor.first - 1, anchor.second - 1),
                                      QItemSelectionModel::NoUpdate);
        }
    }
    if (ranges.size() == 1) {
        const auto &r = ranges.first();
        const int r1 = r.top() + 1, c1 = r.left() + 1, r2 = r.bottom() + 1, c2 = r.right() + 1;
        const MergeRange expanded = m_sheetGeometry.expandSelection(r1, c1, r2, c2);
        if (expanded.r1 != r1 || expanded.c1 != c1 || expanded.r2 != r2 || expanded.c2 != c2) {
            selModel->select(QItemSelection(m_model->index(expanded.r1 - 1, expanded.c1 - 1),
                                            m_model->index(expanded.r2 - 1, expanded.c2 - 1)),
                             QItemSelectionModel::ClearAndSelect);
        }
    }
}

QPair<int,int> MainWindow::selectedSections(bool columns) {
    if(m_busy || m_unknown || m_info.isEmpty()) return {-1,-1};
    const auto ranges=m_grid->selectionModel()->selection();
    if(ranges.isEmpty()) return {-1,-1};
    const int first=columns?ranges.first().left():ranges.first().top();
    const int last=columns?ranges.last().right():ranges.last().bottom();
    if(last-first>=1024) { issue("Select at most 1,024 rows or columns for this view operation."); return {-1,-1}; }
    return {first,last};
}

void MainWindow::resizeSections(bool columns) {
    const auto sections=selectedSections(columns); if(sections.first<0) return;
    QList<int> sources;
    for(int section=sections.first;section<=sections.second;++section) {
        sources.append(columns?section:m_model->sourceRow(section));
    }
    // Capture the source identity across the modal event loop.
    const auto key=m_viewKey; const auto state=m_info.value("state");
    bool ok=false;
    const int size=QInputDialog::getInt(this,columns?tr("Column width"):tr("Row height"),
        tr("Logical pixels"),m_frozenTop->sectionSize(columns,sections.first),
        columns?SheetPresentation::kMinColumnWidth:SheetPresentation::kMinRowHeight,
        columns?SheetPresentation::kMaxColumnWidth:SheetPresentation::kMaxRowHeight,1,&ok);
    if(!ok) return;
    if(key!=m_viewKey || state!=m_info.value("state") || m_busy || m_unknown) { issue("View changed while the size dialog was open. Select the rows or columns again."); return; }
    for(int section=sections.first;section<=sections.second;++section)
        if(!columns && m_model->sourceRow(section)!=sources[section-sections.first]) { issue("List order changed. Select the rows again."); return; }
    {
        QScopedValueRollback<bool> applying(m_applyingView,true);
        for(int section=sections.first;section<=sections.second;++section) {
            const int source=sources[section-sections.first];
            if(columns) {
                if(!m_presentation.setColumnSize(source,source,size)) { issue("Too many custom size ranges per axis. Reset sizes first."); return; }
                m_frozenTop->resizeSection(true,section,size);
                m_sizedColumns.insert(section);
            } else {
                if(!m_presentation.setRowSize(source,source,size)) { issue("Too many custom size ranges per axis. Reset sizes first."); return; }
                m_frozenTop->resizeSection(false,section,size);
                m_sizedRows.insert(section);
                m_wrappedRows.remove(section);
            }
        }
    }
    syncPresentationMirrors();
    saveViewState();
    scheduleNativePresentationCommit();
}

void MainWindow::setDefaultSectionSizeDialog(bool columns) {
    if(m_busy || m_unknown || m_info.isEmpty()) return;
    const auto key=m_viewKey; const auto state=m_info.value("state");
    bool ok=false;
    const int current=columns?m_presentation.defaultColumnWidth:m_presentation.defaultRowHeight;
    const int size=QInputDialog::getInt(this,
        columns?tr("Default column width"):tr("Default row height"),
        tr("Sheet default logical pixels"),
        current,
        columns?SheetPresentation::kMinColumnWidth:SheetPresentation::kMinRowHeight,
        columns?SheetPresentation::kMaxColumnWidth:SheetPresentation::kMaxRowHeight,1,&ok);
    if(!ok) return;
    if(key!=m_viewKey || state!=m_info.value("state") || m_busy || m_unknown) return;
    SheetPresentation next = m_presentation;
    if(columns) next.defaultColumnWidth = size;
    else next.defaultRowHeight = size;
    applyPresentationState(next, true);
    scheduleNativePresentationCommit();
}

void MainWindow::fitColumns() {
    const auto sections=selectedSections(true); if(sections.first<0) return;
    if(sections.second-sections.first>=16) { issue("Fit at most 16 columns using loaded visible text."); return; }
    const int first=qMax(0,m_grid->rowAt(0));
    QMap<int,int> widths;
    for(int col=sections.first;col<=sections.second;++col) {
        int width=m_grid->fontMetrics().horizontalAdvance(SheetModel::columnName(col+1))+16;
        bool loaded=false;
        for(int row=first;row<qMin(first+64,m_model->rowCount());++row) {
            if(m_grid->rowViewportPosition(row)>m_grid->viewport()->height()) break;
            const auto index=m_model->index(row,col); if(!m_model->loaded(index)) continue;
            loaded=true;
            const QFontMetrics metrics(qvariant_cast<QFont>(m_model->data(index,Qt::FontRole)));
            for(const auto &line:m_model->data(index).toString().split('\n')) width=qMax(width,metrics.horizontalAdvance(line)+16);
        }
        if(!loaded) { issue("Load the selected columns before fitting. Fit samples only visible preview text."); return; }
        widths[col]=qBound(30,width,1000);
    }
    SheetPresentation next = m_presentation;
    for(auto it=widths.begin();it!=widths.end();++it) {
        if(!next.setColumnSize(it.key(),it.key(),it.value())) { issue("Fit exceeds custom width range limit. Reset sizes first."); return; }
    }
    m_presentation = next;
    {
        QScopedValueRollback<bool> applying(m_applyingView,true);
        for(auto it=widths.begin();it!=widths.end();++it){m_frozenTop->resizeSection(true,it.key(),it.value());m_sizedColumns.insert(it.key());}
    }
    syncPresentationMirrors();
    saveViewState();
    scheduleNativePresentationCommit();
}

void MainWindow::resetDimensions() {
    if(m_busy || m_unknown || m_info.isEmpty()) return;
    {
        QScopedValueRollback<bool> applying(m_applyingView,true);
        m_presentation.resetSizes();
        m_frozenTop->setDefaultSectionSizes(m_presentation.defaultRowHeight, m_presentation.defaultColumnWidth);
        for(int row:m_sizedRows) m_frozenTop->resizeSection(false,row,m_presentation.defaultRowHeight);
        for(int col:m_sizedColumns) m_frozenTop->resizeSection(true,col,m_presentation.defaultColumnWidth);
        m_sizedRows.clear(); m_sizedColumns.clear();
    }
    syncPresentationMirrors();
    saveViewState(); fitVisibleWrappedRows();
    updateFrozenRow();
    scheduleNativePresentationCommit();
}

bool MainWindow::intersectsHidden(int r1,int c1,int r2,int c2) const {
    return m_presentation.intersectsHidden(r1, c1, r2, c2);
}

void MainWindow::ensureVisibleCurrent() {
    const auto current=m_grid->currentIndex(); if(!current.isValid()) return;
    int row=current.row(), col=current.column();
    auto hiddenRow=[this](int index){return m_grid->isRowHidden(index) && !(index<m_frozenTop->frozenRows());};
    auto hiddenColumn=[this](int index){return m_grid->isColumnHidden(index) && !(index<m_frozenTop->frozenColumns());};
    if(!hiddenRow(row) && !hiddenColumn(col)) return;
    for(int attempts=0;attempts<=1024 && hiddenRow(row);++attempts) row=(row+1)%qMax(1,m_model->rowCount());
    for(int attempts=0;attempts<=1024 && hiddenColumn(col);++attempts) col=(col+1)%m_model->columnCount();
    m_grid->setCurrentIndex(m_model->index(row,col));
}

void MainWindow::applyVisibility() {
    QScopedValueRollback<bool> applying(m_applyingView,true);
    QSet<int> nextHiddenRows, nextHiddenCols;
    for(int source:m_hiddenRows) {
        const int row=m_model->viewRow(source);
        if(row>=0 && row<m_model->rowCount()) nextHiddenRows.insert(row);
    }
    // A projection can exclude every visible source row. Keep one displayed row
    // reachable without changing the stored source-coordinate preferences.
    if(m_model->rowCount()>0 && nextHiddenRows.size()==m_model->rowCount()) {
        const int row=0; const int src=m_model->sourceRow(row);
        m_hiddenRows.remove(src); m_presentation.unhideRow(src);
        nextHiddenRows.remove(row);
        issue("This list would hide every row. Its first source row was shown.");
    }
    for(int col:m_hiddenColumns) {
        if(col>=0 && col<m_model->columnCount()) nextHiddenCols.insert(col);
    }
    for(int row:m_hiddenViewRows) if(!nextHiddenRows.contains(row)) m_grid->setRowHidden(row,false);
    for(int col:m_hiddenViewColumns) if(!nextHiddenCols.contains(col)) m_grid->setColumnHidden(col,false);
    for(int row:nextHiddenRows) if(!m_hiddenViewRows.contains(row)) m_grid->setRowHidden(row,true);
    for(int col:nextHiddenCols) if(!m_hiddenViewColumns.contains(col)) m_grid->setColumnHidden(col,true);
    m_hiddenViewRows=nextHiddenRows; m_hiddenViewColumns=nextHiddenCols;
    m_model->setHiddenSections(m_hiddenRows,m_hiddenColumns);
    const int hiddenRowTotal=m_presentation.hiddenRowCount();
    const int hiddenColTotal=m_presentation.hiddenColumnCount();
    const bool any=hiddenRowTotal>0 || hiddenColTotal>0;
    QStringList sections;
    if(hiddenRowTotal>0) sections.append(hiddenRowTotal==1?tr("1 row"):tr("%1 rows").arg(hiddenRowTotal));
    if(hiddenColTotal>0) sections.append(hiddenColTotal==1?tr("1 column"):tr("%1 columns").arg(hiddenColTotal));
    m_hiddenButton->setText(tr("Show hidden: %1").arg(sections.join(", ")));
    m_hiddenButton->setAccessibleName(m_hiddenButton->text());
    m_hiddenButton->setToolTip(tr("Show all hidden rows and columns on this sheet.")); m_hiddenButton->setVisible(any);
    if (auto *act = findChild<QAction *>("showHiddenAllCommandAction")) {
        act->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !sheetCovered() && any);
    }
    updateFrozenRow();
    ensureVisibleCurrent();queueSummary();
}

void MainWindow::navigateData(const QString &direction,bool extend) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_navigationPending)return;
    if(m_model->projected()){issue("Clear the list view before source data-boundary navigation.");return;}
    const auto start=m_grid->currentIndex();if(!start.isValid())return;
    const auto target=targetContext();captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || m_unknown || !matchesTarget(target) || m_grid->currentIndex()!=start)return;
    const auto generation=m_navigationGeneration,flight=++m_navigationFlight;
    if(!extend || !m_navigationExtending)m_navigationAnchor=start;
    const auto anchor=m_navigationAnchor;m_navigationPending=true;
    auto request=target;request.remove("workbook");request["row"]=start.row()+1;request["col"]=start.column()+1;request["direction"]=direction;
    m_client->request(base()+"/navigate",request,[this,target,start,anchor,generation,flight,extend,direction](QJsonObject result,QString error){
        if(flight!=m_navigationFlight)return;m_navigationPending=false;
        if(generation!=m_navigationGeneration || m_busy || m_unknown || !matchesTarget(target) || m_grid->currentIndex()!=start || m_source->isModified())return;
        QList<QTableView *> views=m_frozenTop->views();views.append(m_grid);
        for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->hasEditor())return;
        if(!error.isEmpty()){issue(error);if(result["code"]=="STALE_STATE")m_model->externalChange();return;}
        const int row=result["row"].toInt(),col=result["col"].toInt();
        const bool vertical=direction=="up" || direction=="down";
        if(result["state"]!=target["expected_state"] || result["sheet"]!=target["sheet"] || result["basis"]!="stored_inputs"
            || !result["row"].isDouble() || result["row"].toDouble()!=row || !result["col"].isDouble() || result["col"].toDouble()!=col
            || row<1 || row>1048576 || col<1 || col>16384 || (vertical?col!=start.column()+1:row!=start.row()+1)) {issue("Invalid or stale navigation result. Refresh and try again.");return;}
        if(intersectsHidden(row,col,row,col)){issue("The data boundary is hidden. Show its row/column before navigating there.");return;}
        QScopedValueRollback<bool> applying(m_applyingNavigation,true);
        if(m_frozenTop->selectionController()->navigateTo(m_model->index(row-1,col-1),extend,extend?QModelIndex(anchor):QModelIndex()))m_navigationExtending=extend;
    });
}

void MainWindow::navigateToStart(bool extend) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_model->projected())return;
    const auto start=m_grid->currentIndex();if(!start.isValid())return;
    // As in Excel, the start is the first cell that scrolls. Hidden sections are passed over.
    int row=m_frozenTop->frozenRows(),column=m_frozenTop->frozenColumns();
    while(row<m_model->rowCount()-1 && m_presentation.isRowHidden(row))++row;
    while(column<m_model->columnCount()-1 && m_presentation.isColumnHidden(column))++column;
    if(!extend || !m_navigationExtending)m_navigationAnchor=start;
    const auto anchor=m_navigationAnchor;
    QScopedValueRollback<bool> applying(m_applyingNavigation,true);
    if(m_frozenTop->selectionController()->navigateTo(m_model->index(row,column),extend,extend?QModelIndex(anchor):QModelIndex()))m_navigationExtending=extend;
}

void MainWindow::selectWholeSections(bool columns) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_model->projected())return;
    auto *selection=m_grid->selectionModel();const auto current=m_grid->currentIndex();
    auto ranges=selection->selection();if(ranges.isEmpty() && current.isValid())ranges.select(current,current);
    QItemSelection whole;
    for(const auto &range:ranges)
        whole.merge(columns?QItemSelection(m_model->index(0,range.left()),m_model->index(m_model->rowCount()-1,range.right()))
                           :QItemSelection(m_model->index(range.top(),0),m_model->index(range.bottom(),m_model->columnCount()-1)),QItemSelectionModel::Select);
    if(!whole.isEmpty())selection->select(whole,QItemSelectionModel::ClearAndSelect);
}

void MainWindow::showNeighborSheet(int step) {
    if(m_busy || m_unknown || m_info.isEmpty() || sheetCovered())return;
    const int next=m_tabs->currentIndex()+step;
    if(next>=0 && next<m_tabs->count())m_tabs->setCurrentIndex(next);
}

void MainWindow::freezeAtCurrent() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(m_model->projected()){issue("Clear the list view before freezing panes.");return;}
    const auto cell=m_grid->currentIndex();if(!cell.isValid())return;
    const int rows=cell.row(),columns=cell.column();
    if(rows>SheetPresentation::kMaxFrozenRows || columns>SheetPresentation::kMaxFrozenColumns){issue("Freeze at most 64 rows and 26 columns. Select a cell nearer the top-left.");return;}
    if(m_presentation.hasHiddenRowBefore(rows)){issue("Show hidden rows in the frozen prefix first.");return;}
    if(m_presentation.hasHiddenColumnBefore(columns)){issue("Show hidden columns in the frozen prefix first.");return;}
    int height=0,width=0;
    for(int row=0;row<rows;++row)height+=m_frozenTop->sectionSize(false,row);
    for(int col=0;col<columns;++col)width+=m_frozenTop->sectionSize(true,col);
    if((rows && height+m_grid->horizontalHeader()->height()+54>m_grid->parentWidget()->height()) ||
       (columns && width+m_grid->verticalHeader()->width()+82>m_grid->parentWidget()->width())) {
        issue("The frozen prefix would leave too little scrolling space. Resize the window or freeze fewer rows/columns.");return;
    }
    const auto target=targetContext();const auto key=m_viewKey;
    const auto prevPresentation=m_presentation;
    const auto area=m_grid->parentWidget()->size();
    captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || m_unknown || !matchesTarget(target) || key!=m_viewKey || m_model->projected()
        || prevPresentation!=m_presentation || area!=m_grid->parentWidget()->size()) {
        issue("View changed. Select the freeze position again.");return;
    }
    m_frozenRows=rows;m_frozenColumns=columns;m_presentation.frozenRows=rows;m_presentation.frozenColumns=columns;
    updateFrozenRow();saveViewState();scheduleNativePresentationCommit();m_frozenTop->focusCurrent();
}

void MainWindow::updateFrozenRow() {
    QScopedValueRollback<bool> applying(m_applyingView,true);
    bool rows=m_frozenRows>0 && !m_model->projected(),columns=m_frozenColumns>0 && !m_model->projected();
    if(m_presentation.hasHiddenRowBefore(m_frozenRows))rows=false;
    if(m_presentation.hasHiddenColumnBefore(m_frozenColumns))columns=false;
    int height=0,width=0;
    if(rows)for(int row=0;row<m_frozenRows;++row)height+=m_frozenTop->sectionSize(false,row);
    if(columns)for(int col=0;col<m_frozenColumns;++col)width+=m_frozenTop->sectionSize(true,col);
    const bool rowRoom=!(rows && m_frozenRows>1 && height+m_grid->horizontalHeader()->height()+54>m_grid->parentWidget()->height());
    const bool columnRoom=!(columns && m_frozenColumns>1 && width+m_grid->verticalHeader()->width()+82>m_grid->parentWidget()->width());
    if(!rowRoom || !columnRoom){
        if(!m_frozenSizeIssue)issue("Saved frozen prefixes do not fit this window. Enlarge it and reapply freezing, or choose Unfreeze panes.");
        m_frozenSizeIssue=true;
    } else m_frozenSizeIssue=false;
    rows=rows && rowRoom;columns=columns && columnRoom;
    m_frozenTop->setFrozenCounts(rows?m_frozenRows:0,columns?m_frozenColumns:0);
    m_frozenTop->setHiddenRows(m_hiddenViewRows);m_frozenTop->setHiddenColumns(m_hiddenColumns);
    applySheetSpans();
    if(m_freezePanesAction)m_freezePanesAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected());
    if(m_unfreezePanesAction)m_unfreezePanesAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && (m_frozenRows>0 || m_frozenColumns>0));
    if(m_freezeAction){QSignalBlocker blocker(m_freezeAction);m_freezeAction->setChecked(rows && m_frozenRows==1);
        m_freezeAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected() && !m_presentation.isRowHidden(0));}
    if(m_freezeColumnAction){QSignalBlocker blocker(m_freezeColumnAction);m_freezeColumnAction->setChecked(columns && m_frozenColumns==1);
        m_freezeColumnAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected() && !m_presentation.isColumnHidden(0));}
}

void MainWindow::hideSections(bool columns) {
    const auto sections=selectedSections(columns); if(sections.first<0) return;
    const auto key=m_viewKey, state=m_info["state"].toString();
    QSet<int> sources;
    for(int section=sections.first;section<=sections.second;++section) sources.insert(columns?section:m_model->sourceRow(section));
    captureGridDraft(false); if(!resolveDraft()) return;
    if(m_busy || m_unknown || key!=m_viewKey || state!=m_info["state"].toString()) {issue("View changed. Select the rows or columns again."); return;}
    SheetPresentation next = m_presentation;
    for(int source:sources) {
        const bool ok=columns ? next.hideColumns(source,source) : next.hideRows(source,source);
        if(!ok) {issue("Too many hidden ranges per axis."); return;}
    }
    int displayed=0;
    if(columns) {
        displayed=next.hiddenColumnCount();
    } else if(!m_model->projected()) {
        displayed=next.hiddenRowCount();
    } else {
        for(int row=0;row<m_model->rowCount();++row) {
            if(next.isRowHidden(m_model->sourceRow(row))) ++displayed;
        }
    }
    if(displayed>=(columns?m_model->columnCount():m_model->rowCount())) {issue("Keep at least one displayed row or column visible."); return;}
    m_presentation = next;
    syncPresentationMirrors();
    applyVisibility(); saveViewState(); scheduleNativePresentationCommit();
}

void MainWindow::showHidden(bool rows,bool columns) {
    if(m_busy || m_unknown || m_info.isEmpty()) return;
    const bool hadChanges=(rows && m_presentation.hasHiddenRows()) || (columns && m_presentation.hasHiddenColumns());
    if(rows) m_presentation.clearHiddenRows();
    if(columns) m_presentation.clearHiddenColumns();
    syncPresentationMirrors();
    applyVisibility(); saveViewState();
    if(hadChanges) scheduleNativePresentationCommit();
}

QList<QColor> MainWindow::formulaReferenceColors(int row,int column) const {
    QList<QColor> result;if(!m_tabs || m_info.isEmpty())return result;const int sourceRow=m_model->sourceRow(row)+1;const auto name=m_tabs->tabText(m_tabs->currentIndex());
    const QRect liveRect = livePointSourceRect();
    const bool onOriginSheet = !m_formulaCrossSheet || m_formulaOriginSheet == m_model->sheet();
    for(const auto &cue:m_formulaReferences) {
        if (liveRect.isValid() && m_pointSpan.start >= cue.start && m_pointSpan.end() <= cue.start + cue.length
            && liveRect.contains(column + 1, sourceRow)) continue;
        const bool sheetMatches = (cue.sheet.isEmpty() && onOriginSheet)
            || (!cue.sheet.isEmpty() && (cue.sheet == m_model->sheet() || cue.sheet.toCaseFolded() == name.toCaseFolded()));
        if(sheetMatches && sourceRow>=cue.r1 && sourceRow<=cue.r2 && column+1>=cue.c1 && column+1<=cue.c2 && !result.contains(cue.color)){result.append(cue.color);if(result.size()==3)break;}
    }
    return result;
}

void MainWindow::updateFormulaReferences() {
    if(m_shuttingDown || !m_formulaCues || !m_frozenTop)return;auto *line=dynamic_cast<FormulaLineEdit *>(m_source);auto views=m_frozenTop->views();views.append(m_grid);
    for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->activeEditor())line=delegate->activeEditor();
    const auto syntax=line?line->syntaxCues():FormulaSyntaxCues{};m_formulaReferences=syntax.references;QStringList references;
    for(int i=0;i<qMin(8,syntax.references.size());++i)references.append(syntax.references[i].source);QString text;if(!references.isEmpty())text=tr("References: %1").arg(references.join(" • "));if(syntax.references.size()>8)text+=tr(" • +%1 more").arg(syntax.references.size()-8);
    if(!syntax.parentheses.isEmpty())text+=(text.isEmpty()?QString():QString(" • "))+syntax.parentheses;if(syntax.truncated)text+=tr(" • Visual cue limit reached (64 references / nesting 128)");m_formulaCues->setText(text.left(300));m_formulaCues->setToolTip(plainToolTip(text));m_formulaCues->setVisible(!text.isEmpty());m_grid->setProperty("formulaReferenceCount",syntax.references.size());for(auto *view:views)view->viewport()->update();
    updateChartPassThrough();
}

QRect MainWindow::livePointSourceRect() const {
    if (!m_pointSpan.active || !m_model || m_model->projected() || m_pointSpan.sheetId != m_model->sheet()) return {};
    if (m_pointSpan.anchorRow < 1 || m_pointSpan.anchorCol < 1 || m_pointSpan.endRow < 1 || m_pointSpan.endCol < 1) return {};
    const int r1 = qMin(m_pointSpan.anchorRow, m_pointSpan.endRow);
    const int r2 = qMax(m_pointSpan.anchorRow, m_pointSpan.endRow);
    const int c1 = qMin(m_pointSpan.anchorCol, m_pointSpan.endCol);
    const int c2 = qMax(m_pointSpan.anchorCol, m_pointSpan.endCol);
    return QRect(QPoint(c1, r1), QPoint(c2, r2));
}

QString MainWindow::sheetNameForId(const QString &sheetId) const {
    for (const auto &value : m_info["sheets"].toArray()) {
        const auto obj = value.toObject();
        if (obj["id"].toString() == sheetId) return obj["name"].toString();
    }
    return {};
}

FormulaLineEdit *MainWindow::activeCellEditor(QModelIndex *index) const {
    if (!m_grid) return nullptr;
    QList<QTableView *> views;
    if (m_frozenTop) views = m_frozenTop->views();
    views.append(m_grid);
    for (auto *view : views) {
        if (!view) continue;
        if (auto *delegate = dynamic_cast<CellDelegate *>(view->itemDelegate())) {
            if (auto *editor = delegate->activeEditor()) {
                if (index) *index = delegate->activeIndex();
                return editor;
            }
        }
    }
    return nullptr;
}

FormulaLineEdit *MainWindow::activeFormulaEditor(bool *inCell) const {
    if (inCell) *inCell = false;
    if (auto *cell = activeCellEditor()) {
        if (cell->isEnabled() && !cell->isReadOnly() && cell->formulaAllowed() && cell->text().startsWith('=')) {
            if (inCell) *inCell = true;
            return cell;
        }
        return nullptr;
    }
    if (auto *source = dynamic_cast<FormulaLineEdit *>(m_source)) {
        if (source->isEnabled() && !source->isReadOnly() && source->formulaAllowed()
            && source->text().startsWith('=')
            && (source->hasFocus() || focusWidget() == source || m_sourceFormulaEditing || m_formulaCrossSheet)) {
            return source;
        }
    }
    return nullptr;
}

bool MainWindow::canPointFormula() const {
    if (m_shuttingDown || m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()
        || sheetCovered() || !m_model || m_model->projected()) {
        return false;
    }
    if (m_pickingReference || m_externalPicking || chartPickActive()
        || m_painterPending || !m_painterRows.isEmpty()) {
        return false;
    }
    return true;
}

bool MainWindow::formulaPointingEligible(bool shiftHeld, bool ctrlHeld) const {
    if (!canPointFormula()) return false;
    auto *editor = activeFormulaEditor();
    if (!editor) return false;
    if (m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasActiveParameterTarget()) {
        return true;
    }
    const auto slot = formulaPointSlot(editor->text(), editor->cursorPosition(),
                                       editor->selectionStart(), editor->selectedText().size(),
                                       m_pointSpan, shiftHeld, ctrlHeld, m_model->sheet());
    return slot.valid();
}

void MainWindow::updateLivePointVisuals() {
    const bool liveOnCurrentSheet = livePointSourceRect().isValid();
    if (m_pointDashTimer) {
        if (liveOnCurrentSheet) {
            if (!m_pointDashTimer->isActive()) m_pointDashTimer->start();
        } else {
            m_pointDashTimer->stop();
            m_pointDashOffset = 0.0;
        }
    }
    if (m_frozenTop && m_grid) {
        auto views = m_frozenTop->views();
        views.append(m_grid);
        for (auto *v : views) if (v && v->isVisible()) v->viewport()->update();
    }
}

bool MainWindow::isFormulaCompanionWidget(QWidget *w) const {
    if (!w) return false;
    if (w == m_tabs || (m_tabs && m_tabs->isAncestorOf(w))) return true;
    if (m_grid && (w == m_grid->verticalScrollBar() || w == m_grid->horizontalScrollBar())) return true;
    QList<QTableView *> views;
    if (m_frozenTop) views = m_frozenTop->views();
    if (m_grid) views.append(m_grid);
    for (auto *v : views) {
        if (!v) continue;
        if (w == v || w == v->viewport()
            || w == v->horizontalHeader() || w == v->horizontalHeader()->viewport()
            || w == v->verticalHeader() || w == v->verticalHeader()->viewport()) {
            return true;
        }
    }
    return false;
}

void MainWindow::resetPointDragState() {
    m_pointDragging = false;
    m_pointDragMoved = false;
    m_pointDragHadUndo = false;
    m_pointDragReplaceStart = -1;
    m_pointDragReplaceLength = 0;
    m_pointDragPrependComma = false;
    m_pointDragAfterColon = false;
    m_pointDragSheetId.clear();
    m_pointDragBaseText.clear();
    m_helperPointParamIndex = -1;
    m_helperPointBaseText.clear();
    m_helperPointReplaceStart = -1;
    m_helperPointReplaceLength = 0;
    if (m_pointAutoScrollTimer) m_pointAutoScrollTimer->stop();
}

void MainWindow::clearFormulaPointSession(bool clearCrossSheet) {
    m_pointSpan.clear();
    resetPointDragState();
    m_helperLiveSpanStart = -1;
    m_helperLiveSpanLength = 0;
    if (clearCrossSheet) {
        m_formulaCrossSheet = false;
        m_sourceFormulaEditing = false;
        m_formulaOriginSheet.clear();
        m_formulaOriginRow = 0;
        m_formulaOriginCol = 0;
        hideFunctionHelper(true);
    }
    updateLivePointVisuals();
    updateChartPassThrough();
}

bool MainWindow::shouldKeepCellEditorOnFocusOut(FormulaLineEdit *editor, QFocusEvent *event) {
    if (!editor || !event || !canPointFormula()) return false;
    if (!editor->isEnabled() || editor->isReadOnly() || !editor->formulaAllowed() || !editor->text().startsWith('=')) {
        return false;
    }
    const auto reason = event->reason();
    if (reason == Qt::PopupFocusReason) return editor->completionVisible();
    if (reason != Qt::MouseFocusReason && reason != Qt::OtherFocusReason) return false;
    if (reason == Qt::MouseFocusReason && QApplication::mouseButtons().testFlag(Qt::RightButton)) return false;

    QWidget *next = focusWidget();
    if (!next) next = QApplication::focusWidget();
    // Keep cell editor open whenever focus moves into the Function Helper overlay
    // (parameter fields, documentation, checkbox, or Apply/Close buttons).
    if (m_functionHelper && m_functionHelper->isVisible()) {
        if (m_functionHelper->isHelperWidget(next)) return true;
        if (reason == Qt::MouseFocusReason) {
            if (QWidget *under = QApplication::widgetAt(QCursor::pos())) {
                if (m_functionHelper->isHelperWidget(under)) return true;
            }
        }
    }
    // Clicking the formula bar while editing in-cell hands the draft cleanly to m_source.
    if (next == m_source || QApplication::focusWidget() == m_source) {
        handoffCellEditorToSource(true);
        return true;
    }
    if (m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasActiveParameterTarget()) {
        if (next && isFormulaCompanionWidget(next)) return true;
        if (reason == Qt::MouseFocusReason) {
            if (QWidget *under = QApplication::widgetAt(QCursor::pos())) {
                if (isFormulaCompanionWidget(under)) return true;
            }
        }
    }
    const auto mods = QApplication::keyboardModifiers();
    const bool shiftHeld = mods.testFlag(Qt::ShiftModifier);
    const bool ctrlHeld = mods.testFlag(Qt::ControlModifier);
    const auto slot = formulaPointSlot(editor->text(), editor->cursorPosition(),
                                       editor->selectionStart(), editor->selectedText().size(),
                                       m_pointSpan, shiftHeld, ctrlHeld, m_model->sheet());
    if (!slot.valid()) return false;
    if (next) return isFormulaCompanionWidget(next);
    if (reason == Qt::MouseFocusReason) {
        if (QWidget *under = QApplication::widgetAt(QCursor::pos())) {
            return isFormulaCompanionWidget(under);
        }
    }
    return false;
}

bool MainWindow::handoffCellEditorToSource(bool preservePointSpan) {
    if (!m_grid || !m_source) return false;
    QList<QTableView *> views;
    if (m_frozenTop) views = m_frozenTop->views();
    views.append(m_grid);
    CellDelegate *ownerDelegate = nullptr;
    FormulaLineEdit *editor = nullptr;
    for (auto *view : views) {
        if (auto *d = dynamic_cast<CellDelegate *>(view->itemDelegate())) {
            if (auto *e = d->activeEditor()) {
                ownerDelegate = d;
                editor = e;
                break;
            }
        }
    }
    if (!ownerDelegate || !editor) return false;

    const QModelIndex idx = ownerDelegate->activeIndex();
    const QString text = editor->text();
    const int cursor = editor->cursorPosition();
    const int selStart = editor->selectionStart();
    const int selLen = editor->selectedText().size();
    const QString inputKind = ownerDelegate->activeInputKind();
    const bool changed = (text != ownerDelegate->activeOriginal());
    const FormulaPointSpan savedSpan = preservePointSpan ? m_pointSpan : FormulaPointSpan{};

    QScopedValueRollback<bool> handingOff(m_handingOffEditor, true);
    ownerDelegate->discardEditor();

    m_draftTarget = {
        {"workbook", m_info["id"]},
        {"sheet", m_model->sheet()},
        {"state", m_info["state"]},
        {"row", m_model->sourceRow(idx.row()) + 1},
        {"col", idx.column() + 1},
        {"input_kind", inputKind},
    };
    if (auto *src = dynamic_cast<FormulaLineEdit *>(m_source)) {
        src->setFormulaAllowed(inputKind != "text");
    }
    {
        QSignalBlocker block(m_source);
        m_source->setText(text);
        m_source->setModified(changed);
    }
    if (selStart >= 0 && selLen > 0) {
        m_source->setSelection(selStart, selLen);
    } else {
        m_source->setCursorPosition(cursor);
    }
    m_sourceFormulaEditing = text.startsWith('=') && inputKind != "text";
    m_pointSpan = savedSpan;
    if (auto *src = dynamic_cast<FormulaLineEdit *>(m_source)) src->updateSyntax();
    updateFormulaReferences();
    updateLivePointVisuals();
    updateChartPassThrough();
    return true;
}

void MainWindow::onFormulaEditorTextChanged(FormulaLineEdit *editor, bool inCell) {
    if (!editor || m_shuttingDown) return;
    if (inCell && m_source && !m_handingOffEditor) {
        QSignalBlocker block(m_source);
        m_source->setText(editor->text());
        m_source->setModified(false);
        m_source->update();
    }
    if (!inCell && editor == m_source) {
        if (editor->hasFocus() || focusWidget() == editor || m_formulaCrossSheet || !editor->isProgrammaticEdit()) {
            m_sourceFormulaEditing = editor->isEnabled() && !editor->isReadOnly()
                && editor->formulaAllowed() && editor->text().startsWith('=');
        }
    }
    if (!editor->isProgrammaticEdit()) {
        if (m_pointSpan.active) {
            m_pointSpan.clear();
            updateLivePointVisuals();
        }
    }
    if (!m_syncingFunctionHelper) {
        if (m_functionHelper) m_functionHelper->clearActiveParameterTarget();
        m_helperSelectedStackIndex = -1;
        m_helperHasBounds = false;
        m_helperLiveSpanStart = -1;
        m_helperLiveSpanLength = 0;
        if (!editor->text().startsWith('=')) {
            hideFunctionHelper(true);
        } else {
            syncFunctionHelperFromEditor(editor, inCell);
        }
    }
    updateChartPassThrough();
}

void MainWindow::onFormulaEditorCursorChanged(FormulaLineEdit *editor) {
    if (!editor || m_shuttingDown) return;
    if (!editor->isProgrammaticEdit() && m_pointSpan.active) {
        const int pos = editor->cursorPosition();
        const int selStart = editor->selectionStart();
        const int selLen = editor->selectedText().size();
        const bool matchesEnd = (selLen == 0 && pos == m_pointSpan.end());
        const bool matchesSel = (selLen > 0 && selStart == m_pointSpan.start && selLen == m_pointSpan.length);
        if (!matchesEnd && !matchesSel) {
            m_pointSpan.clear();
            updateLivePointVisuals();
        }
    }
    if (!m_syncingFunctionHelper) {
        m_helperSelectedStackIndex = -1;
        m_helperHasBounds = false;
        const bool inCell = (editor == activeCellEditor());
        if (editor == activeFormulaEditor()) {
            syncFunctionHelperFromEditor(editor, inCell);
        }
    }
    updateChartPassThrough();
}

void MainWindow::onFormulaReferenceCycled(FormulaLineEdit *editor, int start, int oldLength, int newLength) {
    if (!editor || !m_pointSpan.active) return;
    if (start >= m_pointSpan.start && start + oldLength <= m_pointSpan.end()) {
        m_pointSpan.length += (newLength - oldLength);
        updateLivePointVisuals();
    }
}

bool MainWindow::canSwitchSheetForFormula() const {
    if (!canPointFormula() || m_draftNeedsReview) return false;
    auto *editor = activeFormulaEditor();
    if (!editor) return false;
    if (m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasActiveParameterTarget()) {
        return true;
    }
    const auto slot = formulaPointSlot(editor->text(), editor->cursorPosition(),
                                       editor->selectionStart(), editor->selectedText().size(),
                                       m_pointSpan, false, false, m_model->sheet());
    if (slot.afterColon) return false;
    if (m_formulaCrossSheet) return true;
    return slot.valid();
}

void MainWindow::cancelCrossSheetFormula() {
    if (!m_formulaCrossSheet) return;
    const QString originSheet = m_formulaOriginSheet;
    const int originRow = m_formulaOriginRow;
    const int originCol = m_formulaOriginCol;
    m_source->setModified(false);
    clearRecoveredDraft();
    clearFormulaPointSession(true);
    if (!originSheet.isEmpty() && originSheet != m_model->sheet()) {
        for (int i = 0; i < m_tabs->count(); ++i) {
            if (m_tabs->tabData(i).toString() == originSheet) {
                QSignalBlocker block(m_tabs);
                m_tabs->setCurrentIndex(i);
                break;
            }
        }
        m_model->bind(m_info["id"].toString(), originSheet, m_info["state"].toString(), m_info["readonly"].toBool());
        restoreViewState();
        fetchSheetGeometry();
        updateSheetTabActions();
    }
    if (originRow >= 1 && originCol >= 1) {
        const auto target = m_model->index(originRow - 1, originCol - 1);
        if (target.isValid()) {
            m_grid->setCurrentIndex(target);
            m_grid->scrollTo(target);
        }
    }
    syncSource();
    m_frozenTop->focusCurrent();
    updateFormulaReferences();
    updateNavigatorSnapshot();
    updateChartPassThrough();
}

bool MainWindow::applyFormulaPointCell(const QModelIndex &cell, bool isPress, bool shiftHeld, bool ctrlHeld) {
    if (!cell.isValid() || !canPointFormula()) return false;
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (!editor) return false;

    const QString currentSheetId = m_model->sheet();
    const QString originSheetId = m_formulaCrossSheet && !m_formulaOriginSheet.isEmpty()
        ? m_formulaOriginSheet
        : (m_draftTarget.contains("sheet") && !inCell ? m_draftTarget["sheet"].toString() : currentSheetId);
    const int cellRow = m_model->sourceRow(cell.row()) + 1;
    const int cellCol = cell.column() + 1;
    if (cellRow < 1 || cellCol < 1) return false;

    int anchorRow = cellRow, anchorCol = cellCol;
    int endRow = cellRow, endCol = cellCol;
    int replaceStart = -1, replaceLength = 0;
    bool prependComma = false;
    bool afterColon = false;

    if (isPress) {
        const auto slot = formulaPointSlot(editor->text(), editor->cursorPosition(),
                                           editor->selectionStart(), editor->selectedText().size(),
                                           m_pointSpan, shiftHeld, ctrlHeld, currentSheetId);
        if (!slot.valid()) return false;
        replaceStart = slot.start;
        replaceLength = slot.length;
        prependComma = slot.prependComma;
        afterColon = slot.afterColon;
        if (slot.kind == FormulaPointSlot::Kind::ExtendLive) {
            anchorRow = m_pointSpan.anchorRow;
            anchorCol = m_pointSpan.anchorCol;
        }
        m_pointDragReplaceStart = replaceStart;
        m_pointDragReplaceLength = replaceLength;
        m_pointDragPrependComma = prependComma;
        m_pointDragAfterColon = afterColon;
        m_pointDragSheetId = currentSheetId;
        m_pointDragBaseText = editor->text();
        m_pointDragHadUndo = false;
    } else {
        if (!m_pointDragging || m_pointDragSheetId != currentSheetId || m_pointDragReplaceStart < 1) return false;
        if (m_pointSpan.active && m_pointSpan.endRow == cellRow && m_pointSpan.endCol == cellCol) return true;
        anchorRow = m_pointSpan.active ? m_pointSpan.anchorRow : cellRow;
        anchorCol = m_pointSpan.active ? m_pointSpan.anchorCol : cellCol;
        replaceStart = m_pointDragReplaceStart;
        replaceLength = m_pointDragReplaceLength;
        prependComma = m_pointDragPrependComma;
        afterColon = m_pointDragAfterColon;
    }

    int r1 = anchorRow, c1 = anchorCol, r2 = endRow, c2 = endCol;
    QString ref;
    if (afterColon) {
        r1 = endRow; c1 = endCol; r2 = endRow; c2 = endCol;
        const QString leftSheet = colonLeftSheetName(isPress ? editor->text() : m_pointDragBaseText, replaceStart);
        const QString currentSheetName = sheetNameForId(currentSheetId);
        const bool sameSheetAsLeft = leftSheet.isEmpty()
            ? (currentSheetId == originSheetId)
            : (leftSheet.toCaseFolded() == currentSheetName.toCaseFolded());
        if (!sameSheetAsLeft) {
            m_status->setText(tr("Range endpoints must be on the same sheet."));
            return false;
        }
        ref = formatPointReference(currentSheetId, currentSheetId, currentSheetName, r1, c1, r2, c2);
    } else {
        const qint64 area = qint64(qAbs(r2 - r1) + 1) * (qAbs(c2 - c1) + 1);
        if (area > 4194304) {
            m_status->setText(tr("Picked reference exceeds the 4,194,304-cell formula limit."));
            return !isPress;
        }
        ref = formatPointReference(originSheetId, currentSheetId, sheetNameForId(currentSheetId), r1, c1, r2, c2);
    }
    if (ref.isEmpty()) return false;
    const QString insertion = prependComma ? (QStringLiteral(",") + ref) : ref;

    // Validate against pre-drag base text before undoing so hitting the size limit never corrupts state.
    const QString &baseText = (!isPress && m_pointDragHadUndo) ? m_pointDragBaseText : editor->text();
    if (replaceStart < 1 || replaceStart + replaceLength > baseText.size()) return false;
    const QString candidate = baseText.left(replaceStart) + insertion + baseText.mid(replaceStart + replaceLength);
    if (candidate.size() > editor->maxLength() || candidate.toUtf8().size() > 65536) {
        m_status->setText(tr("Picked reference exceeds the formula input limit."));
        return !isPress;
    }

    // Coalesce drag moves into one undoable text edit on the QLineEdit stack.
    if (!isPress && m_pointDragHadUndo) {
        editor->undoProgrammatically();
        m_pointDragHadUndo = false;
    }

    editor->dismissAssistance();
    const QString currentSlice = editor->text().mid(replaceStart, replaceLength);
    if (insertion != currentSlice) {
        editor->replaceSpanProgrammatically(replaceStart, replaceLength, insertion);
        if (!inCell) m_source->setModified(true);
        m_pointDragHadUndo = true;
    } else {
        editor->setCursorPositionProgrammatically(replaceStart + insertion.size());
    }

    m_pointSpan.active = true;
    m_pointSpan.start = replaceStart + (prependComma ? 1 : 0);
    m_pointSpan.length = ref.size();
    m_pointSpan.sheetId = currentSheetId;
    m_pointSpan.anchorRow = afterColon ? endRow : anchorRow;
    m_pointSpan.anchorCol = afterColon ? endCol : anchorCol;
    m_pointSpan.endRow = endRow;
    m_pointSpan.endCol = endCol;

    if (inCell && m_source) {
        QSignalBlocker block(m_source);
        m_source->setText(editor->text());
        m_source->setModified(false);
        m_source->update();
    }
    if (editor->window()->focusWidget() != editor) {
        editor->setFocus(Qt::OtherFocusReason);
    }
    if (m_formulaCrossSheet) {
        const QString originName = sheetNameForId(originSheetId);
        const QString originAddr = (originName.isEmpty() ? QString() : originName + QStringLiteral("!"))
            + SheetModel::columnName(m_formulaOriginCol) + QString::number(m_formulaOriginRow);
        m_status->setText(tr("Pointing reference for %1 (%2) • Enter to apply, Esc to cancel").arg(originAddr, ref));
    } else {
        m_status->setText(tr("Formula reference %1 • Type operator, click another cell, or press Enter").arg(ref));
    }
    updateLivePointVisuals();
    updateChartPassThrough();
    return true;
}

void MainWindow::formulaPointAutoScrollTick() {
    if (!m_pointDragging || !m_grid || !m_grid->viewport()
        || !QApplication::mouseButtons().testFlag(Qt::LeftButton)) {
        resetPointDragState();
        return;
    }
    const QPoint local = m_grid->viewport()->mapFromGlobal(m_pointDragLastGlobal);
    const QRect vr = m_grid->viewport()->rect();
    int dy = 0, dx = 0;
    if (local.y() < vr.top()) dy = -1;
    else if (local.y() > vr.bottom()) dy = 1;
    if (local.x() < vr.left()) dx = -1;
    else if (local.x() > vr.right()) dx = 1;
    if (dy == 0 && dx == 0) {
        m_pointAutoScrollTimer->stop();
        return;
    }
    if (dy != 0) {
        auto *sb = m_grid->verticalScrollBar();
        sb->setValue(qBound(sb->minimum(), sb->value() + dy * qMax(1, sb->singleStep()), sb->maximum()));
    }
    if (dx != 0) {
        auto *sb = m_grid->horizontalScrollBar();
        sb->setValue(qBound(sb->minimum(), sb->value() + dx * qMax(1, sb->singleStep()), sb->maximum()));
    }
    const QPoint clamped(qBound(vr.left() + 2, local.x(), qMax(vr.left() + 2, vr.right() - 2)),
                         qBound(vr.top() + 2, local.y(), qMax(vr.top() + 2, vr.bottom() - 2)));
    const QModelIndex cell = m_grid->indexAt(clamped);
    if (cell.isValid()) {
        if (m_helperPointParamIndex >= 0) applyHelperParameterPointCell(cell, false, false);
        else applyFormulaPointCell(cell, false, false, false);
    }
}

bool MainWindow::formulaPointMouseEvent(QObject *object, QEvent *event) {
    const auto type = event->type();
    if (type != QEvent::MouseButtonPress && type != QEvent::MouseMove
        && type != QEvent::MouseButtonRelease && type != QEvent::MouseButtonDblClick) {
        return false;
    }
    if (!canPointFormula()) {
        if (m_pointDragging) resetPointDragState();
        return false;
    }

    QList<QTableView *> views;
    if (m_frozenTop) views = m_frozenTop->views();
    views.append(m_grid);

    bool isViewport = false;
    bool isHeader = false;
    for (auto *view : views) {
        if (!view) continue;
        if (object == view->viewport()) { isViewport = true; break; }
        if (object == view->horizontalHeader()->viewport() || object == view->verticalHeader()->viewport()) {
            isHeader = true;
            break;
        }
    }
    if (!isViewport && !isHeader) return false;

    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (!editor) {
        if (m_pointDragging) resetPointDragState();
        return false;
    }

    const auto *mouse = static_cast<QMouseEvent *>(event);
    const bool shiftHeld = mouse->modifiers().testFlag(Qt::ShiftModifier);
    const bool ctrlHeld = mouse->modifiers().testFlag(Qt::ControlModifier);

    // Whole-row/column references are not yet supported by the formula parser:
    // swallow header clicks during eligible formula pointing so selection never shifts.
    if (isHeader) {
        if (formulaPointingEligible(shiftHeld, ctrlHeld) || m_pointDragging) {
            if (editor->window()->focusWidget() != editor) editor->setFocus(Qt::OtherFocusReason);
            return true;
        }
        return false;
    }

    if (type == QEvent::MouseButtonDblClick) {
        if (mouse->button() == Qt::LeftButton && (formulaPointingEligible(shiftHeld, ctrlHeld) || m_pointDragging)) {
            if (editor->window()->focusWidget() != editor) editor->setFocus(Qt::OtherFocusReason);
            return true;
        }
        return false;
    }

    auto cellAtGlobal = [&](const QPoint &globalPos) -> QModelIndex {
        for (auto *view : views) {
            if (!view || !view->isVisible()) continue;
            const QPoint pt = view->viewport()->mapFromGlobal(globalPos);
            if (view->viewport()->rect().contains(pt)) {
                const QModelIndex idx = view->indexAt(pt);
                if (idx.isValid()) return m_model->index(idx.row(), idx.column());
                return {};
            }
        }
        return {};
    };

    const bool helperFieldPicking = m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasActiveParameterTarget();
    if (type == QEvent::MouseButtonPress) {
        if (mouse->button() != Qt::LeftButton) return false;
        if (helperFieldPicking) {
            const QModelIndex cell = cellAtGlobal(mouse->globalPosition().toPoint());
            if (!cell.isValid()) return true;
            m_pointDragMoved = false;
            m_pointDragPressGlobal = mouse->globalPosition().toPoint();
            m_pointDragLastGlobal = m_pointDragPressGlobal;
            m_pointDragging = applyHelperParameterPointCell(cell, true, shiftHeld);
            return true;
        }
        const auto slot = formulaPointSlot(editor->text(), editor->cursorPosition(),
                                           editor->selectionStart(), editor->selectedText().size(),
                                           m_pointSpan, shiftHeld, ctrlHeld, m_model->sheet());
        if (!slot.valid()) {
            // Cursor is not expecting an operand (e.g. "=1+2|"): end formula edit like Excel.
            if (!inCell) {
                const QModelIndex clicked = cellAtGlobal(mouse->globalPosition().toPoint());
                const bool wasCrossSheet = m_formulaCrossSheet;
                const bool onOriginSheet = !wasCrossSheet || m_formulaOriginSheet == m_model->sheet();
                const bool shouldCommit = m_source->isModified() && !m_draftNeedsReview
                    && m_source->text().startsWith('=')
                    && m_draftTarget["workbook"] == m_info["id"]
                    && m_draftTarget["state"] == m_info["state"]
                    && (m_draftTarget["sheet"].toString() == m_model->sheet() || wasCrossSheet);
                if (shouldCommit) {
                    m_sourceFormulaEditing = false;
                    m_pointSpan.clear();
                    updateLivePointVisuals();
                    updateChartPassThrough();
                    submitDraft(false);
                    if (onOriginSheet && !m_pendingId.isEmpty() && clicked.isValid()) {
                        m_enterNavigation = {
                            {"workbook", m_info["id"]},
                            {"sheet", m_model->sheet()},
                            {"row", m_model->sourceRow(clicked.row()) + 1},
                            {"col", clicked.column() + 1},
                            {"operation_id", m_pendingId},
                        };
                    }
                    return true;
                }
                if (wasCrossSheet) {
                    if (!m_source->isModified()) {
                        clearFormulaPointSession(true);
                        syncSource();
                        return false;
                    }
                    if (!resolveDraft()) return true;
                    return false;
                }
                m_sourceFormulaEditing = false;
                m_pointSpan.clear();
                hideFunctionHelper(true);
                updateLivePointVisuals();
                updateChartPassThrough();
            }
            return false;
        }
        const QModelIndex cell = cellAtGlobal(mouse->globalPosition().toPoint());
        if (!cell.isValid()) {
            if (editor->window()->focusWidget() != editor) editor->setFocus(Qt::OtherFocusReason);
            return true;
        }
        m_pointDragMoved = false;
        m_pointDragPressGlobal = mouse->globalPosition().toPoint();
        m_pointDragLastGlobal = m_pointDragPressGlobal;
        m_pointDragging = applyFormulaPointCell(cell, true, shiftHeld, ctrlHeld);
        return true;
    }

    if (type == QEvent::MouseMove) {
        if (!m_pointDragging) return false;
        if (!mouse->buttons().testFlag(Qt::LeftButton)) {
            resetPointDragState();
            return false;
        }
        m_pointDragLastGlobal = mouse->globalPosition().toPoint();
        if (!m_pointDragMoved) {
            if ((m_pointDragLastGlobal - m_pointDragPressGlobal).manhattanLength() < 4) return true;
            m_pointDragMoved = true;
        }
        const QModelIndex cell = cellAtGlobal(m_pointDragLastGlobal);
        if (cell.isValid()) {
            if (m_pointAutoScrollTimer && m_pointAutoScrollTimer->isActive()) m_pointAutoScrollTimer->stop();
            if (m_helperPointParamIndex >= 0) {
                applyHelperParameterPointCell(cell, false, false);
            } else {
                applyFormulaPointCell(cell, false, false, false);
            }
        } else if (m_grid && m_grid->viewport() && m_pointAutoScrollTimer) {
            const QPoint local = m_grid->viewport()->mapFromGlobal(m_pointDragLastGlobal);
            if (!m_grid->viewport()->rect().contains(local)) {
                if (!m_pointAutoScrollTimer->isActive()) m_pointAutoScrollTimer->start();
            }
        }
        return true;
    }

    if (type == QEvent::MouseButtonRelease) {
        if (!m_pointDragging) return false;
        const bool wasHelperPick = (m_helperPointParamIndex >= 0);
        const QPoint releaseGlobal = mouse->globalPosition().toPoint();
        if (m_pointDragMoved || (releaseGlobal - m_pointDragPressGlobal).manhattanLength() >= 4) {
            const QModelIndex cell = cellAtGlobal(releaseGlobal);
            if (cell.isValid()) {
                if (wasHelperPick) applyHelperParameterPointCell(cell, false, false);
                else applyFormulaPointCell(cell, false, false, false);
            }
        }
        resetPointDragState();
        if (wasHelperPick) {
            if (m_functionHelper) {
                if (auto *paramEdit = m_functionHelper->focusedParameterEdit()) {
                    if (paramEdit->window()->focusWidget() != paramEdit) {
                        paramEdit->setFocus(Qt::OtherFocusReason);
                    }
                }
            }
        } else if (editor->window()->focusWidget() != editor) {
            editor->setFocus(Qt::OtherFocusReason);
        }
        return true;
    }

    return false;
}

void MainWindow::startReferencePick() {
    cancelFormatPainter();cancelExternalReferencePick();cancelChartPick();hideFunctionHelper(true);clearFormulaPointSession(false);
    ++m_referenceGeneration;
    QSignalBlocker blocker(m_pickReferenceAction);m_pickReferenceAction->setChecked(false);
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_model->projected()){issue("Reference picking needs an editable source sheet.");return;}
    auto *line=dynamic_cast<FormulaLineEdit *>(m_source);auto views=m_frozenTop->views();views.append(m_grid);
    for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->activeEditor())line=delegate->activeEditor();
    if(!line || !line->isEnabled() || !line->formulaAllowed() || !line->text().startsWith('=')){issue("Edit a formula first, then place the cursor at an operand or select text to replace.");return;}
    int start=line->selectionStart();int length=start<0?0:line->selectedText().size();if(start<0)start=line->cursorPosition();if(start==0 && length>0){start=1;--length;}const auto context=formulaCursorContext(line->text(),start);
    if(context.quoted || (length==0 && context.start<0)){issue("Place the formula cursor outside quoted text at an operand, or select the reference to replace.");return;}
    if(length==0){start=context.start;length=context.end-context.start;}
    line->dismissAssistance();captureGridDraft(false);syncSource();
    if(!m_source->isEnabled() || m_draftTarget["workbook"]!=m_info["id"] || m_draftTarget["state"]!=m_info["state"] || m_draftTarget["input_kind"].toString()=="text")return;
    m_referenceTarget=targetContext();m_referenceCurrent=m_grid->currentIndex();m_referenceText=m_source->text();m_referenceStart=start;m_referenceLength=length;m_referencePreview.clear();m_referenceIssue.clear();m_referenceDragging=false;m_pickingReference=true;m_pickReferenceAction->setChecked(true);updateChartPassThrough();
    m_source->setFocus();m_source->setSelection(start,length);m_status->setText("Pick a cell or drag a range • Release inserts into the original formula draft • Escape cancels picking");
}

void MainWindow::pickOtherSheetReference() {
    if(m_info["sheets"].toArray().size()<2 || m_info["sheets"].toArray().size()>64){issue("Reference picking needs 2–64 sheets in this tier.");return;}
    startReferencePick();if(!m_pickingReference)return;
    const auto scope=m_referenceTarget;const auto current=m_referenceCurrent;const auto source=m_referenceText;const int start=m_referenceStart,length=m_referenceLength;const bool modified=m_source->isModified();const auto service=m_client->url();const auto generation=m_referenceGeneration;finishReferencePick(false);
    ReferencePickerDialog dialog(m_client,m_info["id"].toString(),m_info["state"].toString(),m_info["sheets"].toArray(),m_model->sheet(),this);
    if(dialog.exec()!=QDialog::Accepted){m_source->setFocus();return;}
    const auto range=dialog.range();const auto sheet=dialog.sheet(),reference=dialog.reference();if(range.isEmpty() || reference.isEmpty())return;
    m_status->setText("Checking picked reference…");
    m_client->request(base()+"/range",{{"sheet",sheet},{"r1",range["r1"]},{"r2",range["r1"]},{"c1",range["c1"]},{"c2",range["c1"]},{"preview",true}},[this,scope,current,source,start,length,modified,service,generation,sheet,reference](QJsonObject result,QString error){
        if(generation!=m_referenceGeneration || service!=m_client->url())return;
        if(m_busy || m_unknown || !matchesTarget(scope) || current!=m_grid->currentIndex() || m_model->projected() || !m_source->isEnabled() || m_source->text()!=source || m_source->isModified()!=modified || m_source->cursorPosition()!=start+length || m_source->selectionStart()!=(length?start:-1))return;
        if(!error.isEmpty() || result["state"]!=scope["expected_state"] || result["sheet"].toString()!=sheet){issue(error.isEmpty()?"Workbook changed. Refresh and pick the reference again.":error);return;}
        const auto replacement=source.left(start)+reference+source.mid(start+length);if(replacement.size()>m_source->maxLength() || replacement.toUtf8().size()>65536){issue("Picked reference exceeds the formula input limit. Nothing inserted.");return;}
        m_source->setFocus();m_source->setCursorPosition(0);m_source->setSelection(start,length);m_source->insert(reference);m_source->setModified(true);m_status->setText("Cross-sheet reference inserted into original draft • Enter to submit, Escape to discard");
    });
}

void MainWindow::finishReferencePick(bool insert) {
    if(!m_pickingReference)return;m_pickingReference=false;m_referenceDragging=false;QSignalBlocker blocker(m_pickReferenceAction);m_pickReferenceAction->setChecked(false);updateChartPassThrough();
    const bool valid=!m_busy && !m_unknown && !m_model->projected() && matchesTarget(m_referenceTarget) && m_referenceCurrent==m_grid->currentIndex() && m_source->text()==m_referenceText && m_source->cursorPosition()==m_referenceStart+m_referenceLength && m_source->selectionStart()==(m_referenceLength?m_referenceStart:-1) && m_source->isEnabled();
    if(insert && valid && m_referenceIssue.isEmpty() && !m_referencePreview.isEmpty()){
        m_source->setFocus();m_source->setCursorPosition(0);m_source->setSelection(m_referenceStart,m_referenceLength);m_source->insert(m_referencePreview);m_source->setModified(true);if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source))line->updateAssistance(false);m_status->setText("Reference inserted into formula draft • Enter to submit, Escape to discard");
    }else if(insert && !m_referenceIssue.isEmpty())issue(m_referenceIssue);
    else if(insert && !valid)issue("Reference picking inputs changed. No reference inserted; review the draft.");
    else m_status->setText("Reference picking cancelled • Draft retained");
    m_referenceTarget={};m_referencePreview.clear();m_referenceIssue.clear();
}

bool MainWindow::referenceMouseEvent(QObject *object,QEvent *event) {
    if(event->type()!=QEvent::MouseButtonPress && event->type()!=QEvent::MouseButtonRelease && event->type()!=QEvent::MouseMove)return false;
    auto views=m_frozenTop->views();views.append(m_grid);bool viewport=false;for(auto *view:views)if(object==view->viewport())viewport=true;if(!viewport)return false;
    const auto *mouse=static_cast<QMouseEvent *>(event);if(event->type()==QEvent::MouseButtonPress && mouse->button()!=Qt::LeftButton)return false;
    if(event->type()==QEvent::MouseMove && !m_referenceDragging)return false;
    if(event->type()==QEvent::MouseButtonRelease && !m_referenceDragging)return false;
    QModelIndex cell;for(auto *view:views){if(!view->isVisible())continue;const auto point=view->viewport()->mapFromGlobal(mouse->globalPosition().toPoint());if(view->viewport()->rect().contains(point)){cell=view->indexAt(point);break;}}
    if(event->type()==QEvent::MouseButtonPress){if(!cell.isValid())return true;m_referenceAnchor=QPoint(cell.column()+1,cell.row()+1);m_referenceDragging=true;}
    if(cell.isValid() && m_referenceDragging){const int r1=qMin(m_referenceAnchor.y(),cell.row()+1),r2=qMax(m_referenceAnchor.y(),cell.row()+1),c1=qMin(m_referenceAnchor.x(),cell.column()+1),c2=qMax(m_referenceAnchor.x(),cell.column()+1);
        m_referenceIssue=qint64(r2-r1+1)*(c2-c1+1)>10000?tr("Picked reference exceeds 10,000 cells. Nothing inserted."):intersectsHidden(r1,c1,r2,c2)?tr("Show hidden cells before picking this range. Nothing inserted."):QString();
        if (m_formulaCrossSheet && !m_formulaOriginSheet.isEmpty() && m_formulaOriginSheet != m_model->sheet()) {
            m_referencePreview = formatPointReference(m_formulaOriginSheet, m_model->sheet(), sheetNameForId(m_model->sheet()), r1, c1, r2, c2);
        } else {
            m_referencePreview=SheetModel::columnName(c1)+QString::number(r1);if(r1!=r2 || c1!=c2)m_referencePreview+=":"+SheetModel::columnName(c2)+QString::number(r2);
        }
        m_status->setText(m_referenceIssue.isEmpty()?tr("Reference preview %1 • Release to insert").arg(m_referencePreview):m_referenceIssue);
    }
    if(event->type()==QEvent::MouseButtonRelease){
        if(!cell.isValid())m_referenceIssue="Release over a visible cell. Nothing inserted.";
        if(!m_externalPicking){finishReferencePick(true);return true;}
        // External picking stays armed for the next click or drag.
        m_referenceDragging=false;const auto problem=m_referenceIssue;m_referenceIssue.clear();m_referencePreview.clear();
        if(!problem.isEmpty()){issue(problem);m_status->setText(tr("Picking a reference for Python · Esc to cancel"));return true;}
        const int r1=qMin(m_referenceAnchor.y(),cell.row()+1),r2=qMax(m_referenceAnchor.y(),cell.row()+1),c1=qMin(m_referenceAnchor.x(),cell.column()+1),c2=qMax(m_referenceAnchor.x(),cell.column()+1);
        insertExternalReference(m_model->sourceRow(r1-1)+1,c1,m_model->sourceRow(r2-1)+1,c2);
    }
    return true;
}

bool MainWindow::startExternalReferencePick(ReferencePickTarget target,QString *refusal) {
    finishReferencePick(false);clearFormulaPointSession(false);cancelFormatPainter();cancelExternalReferencePick();cancelChartPick();
    bool editing=false;auto views=m_frozenTop->views();views.append(m_grid);
    for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->activeEditor())editing=true;
    QString problem;
    if(m_busy)problem=tr("Wait for the current operation to finish before picking a reference.");
    else if(m_unknown)problem=tr("Reconcile the unknown operation before picking a reference.");
    else if(m_info.isEmpty())problem=tr("Open a workbook before picking a reference.");
    else if(sheetCovered())problem=tr("Return to sheets before picking a reference.");
    else if(editing || m_source->isModified() || m_formulaCrossSheet)problem=tr("Enter or discard the cell draft before picking a reference.");
    else if(m_model->projected())problem=tr("Clear the list view before picking a reference; references name stored cells.");
    else if(!target.insert || !target.stillValid)problem=tr("Nothing can receive a picked reference.");
    if(!problem.isEmpty()){issue(problem);if(refusal)*refusal=problem;return false;}
    m_externalTarget=std::move(target);m_externalPicking=true;m_externalInserted=false;updateChartPassThrough();
    // Shortcuts reach actions without a key press in the grid: every command
    // that could change the workbook is off until picking ends.
    for(auto *action:pickBlockedActions()){if(!m_pickSuspended.contains(action))m_pickSuspended.insert(action,action->isEnabled());action->setEnabled(false);}
    m_externalWorkbook=m_info["id"].toString();m_externalSheet=m_model->sheet();
    m_externalCurrent=m_grid->currentIndex();m_externalSelection=m_grid->selectionModel()->selection();m_externalStatus=m_status->text();
    m_referenceDragging=false;m_referencePreview.clear();m_referenceIssue.clear();m_externalPickCancel->setEnabled(true);
    m_status->setText(tr("Picking a reference for Python · Esc to cancel"));
    if (m_pickingBanner) {
        m_pickingBanner->showBanner(
            InlineBanner::Tone::Picking,
            QStringLiteral("pick"),
            tr("Picking a cell or range reference for Python · Click or drag cells · Esc to cancel"),
            {{QStringLiteral("cancel"), tr("Cancel"), QStringLiteral("cancelPickingBannerButton")}});
    }
    updateStatusPillTone();
    return true;
}

void MainWindow::insertExternalReference(int r1,int c1,int r2,int c2) {
    // The target is asked first: its editor or module may have changed since
    // the previous pick.
    if(m_busy || m_unknown || sheetCovered() || m_model->projected() || m_info["id"].toString()!=m_externalWorkbook || !m_externalTarget.stillValid()) {
        issue(tr("The Python editor or workbook changed, so picking ended. Nothing inserted."));cancelExternalReferencePick();return;
    }
    auto text=nameForRange(r1,c1,r2,c2);if(text.isEmpty())text=qualifiedReference(r1,c1,r2,c2);
    if(text.isEmpty()){issue(tr("The current sheet is unavailable. Refresh and try again."));return;}
    m_externalInserted=true;const auto insert=m_externalTarget.insert;insert(text);
    if(m_externalPicking)m_status->setText(tr("Picking a reference for Python · Esc to cancel"));
}

QList<QAction *> MainWindow::pickBlockedActions() const {
    // View-only commands (copying, finding, tracing, refreshing, sizing and
    // hiding sections, list views, opening other views), and the formula
    // picks, which end Python picking before they start.
    static const QSet<QString> viewOnly{"pickReferenceAction","pickOtherSheetReferenceAction","copyAction","goToAction","findAction","findNextAction","findPreviousAction","tracePrecedentsAction","traceDependentsAction",
        "refreshStoredDataAction","reconcileAction","rowHeightAction","columnWidthAction","defaultRowHeightAction","defaultColumnWidthAction","fitColumnsAction","resetDimensionsAction","hideRowsAction",
        "hideColumnsAction","showRowsAction","showColumnsAction","listCriteriaAction","applyNamedListViewAction","exportListValuesAction",
        "copyListValuesAction","clearListAction","calculateSelectionAction","relationalWorkbenchAction","nameManagerAction"};
    QList<QAction *> result;
    std::function<void(QMenu *)> collect=[&](QMenu *menu){
        for(auto *action:menu->actions()) {
            if(action->isSeparator())continue;
            if(action->menu()){collect(action->menu());continue;}
            if(!viewOnly.contains(action->objectName()))result.append(action);
        }
    };
    for(auto *menu:m_editingMenus)collect(menu);
    for(const char *name:{"importAction","savePortableViewAction"})if(auto *action=findChild<QAction *>(name))result.append(action);
    return result;
}

void MainWindow::setEditingEnabled(QAction *action,bool enabled) {
    if(m_pickSuspended.contains(action))m_pickSuspended[action]=enabled;
    else action->setEnabled(enabled);
}

void MainWindow::cancelExternalReferencePick() {
    if(!m_externalPicking)return;
    m_externalPicking=false;m_referenceDragging=false;m_referencePreview.clear();m_referenceIssue.clear();m_externalPickCancel->setEnabled(false);updateChartPassThrough();
    const auto suspended=std::exchange(m_pickSuspended,{});
    for(auto action=suspended.begin();action!=suspended.end();++action)action.key()->setEnabled(action.value());
    // Picking never moves the selection, but navigation during it may; it is
    // put back unless the user switched sheets meanwhile.
    auto *selection=m_grid->selectionModel();
    if(m_model->sheet()==m_externalSheet && m_externalCurrent.isValid()) {
        if(selection->currentIndex()!=m_externalCurrent)selection->setCurrentIndex(m_externalCurrent,QItemSelectionModel::NoUpdate);
        if(selection->selection()!=m_externalSelection)selection->select(m_externalSelection,QItemSelectionModel::ClearAndSelect);
    }
    m_status->setText(m_externalStatus);
    if (m_pickingBanner) m_pickingBanner->clearBanner();
    updateStatusPillTone();
    const bool inserted=m_externalInserted;m_externalTarget={};m_externalInserted=false;m_externalCurrent=QPersistentModelIndex();m_externalSelection.clear();
    emit externalPickFinished(inserted);
}

void MainWindow::loadFunctionCatalog() {
    m_client->request("/v1/functions",{},[this](QJsonObject catalog,QString error){
        if(!error.isEmpty() || !validFunctionCatalog(catalog))return;
        m_functionCatalog=catalog;for(auto *line:findChildren<QLineEdit *>())if(auto *formula=dynamic_cast<FormulaLineEdit *>(line))formula->setCatalog(catalog);
    },false);
}

void MainWindow::showAppSettings(int initialPage) {
    AppSettingsDialog dialog(viewSettingsPath() + QStringLiteral(".ui.ini"), this);
    dialog.openPage(static_cast<AppSettingsDialog::Page>(qBound(0, initialPage, 2)));
    connect(&dialog, &AppSettingsDialog::showFunctionHelperChanged, this, [this](bool enabled) {
        m_showFunctionHelperOnEdit = enabled;
        if (m_functionHelper) {
            m_functionHelper->setShowOnFunctionEdit(enabled, false);
        }
        applyFunctionHelperTooltipPolicy();
    });
    connect(&dialog, &AppSettingsDialog::showTooltipWhenOffChanged, this, [this](bool enabled) {
        m_showTooltipWhenHelperOff = enabled;
        applyFunctionHelperTooltipPolicy();
    });
    dialog.exec();
}

void MainWindow::applyFunctionHelperTooltipPolicy() {
    if (m_shuttingDown) return;
    const bool suppress = (m_showFunctionHelperOnEdit && !m_helperDismissedForEdit)
        || (m_functionHelper && m_functionHelper->isVisible())
        || !m_showTooltipWhenHelperOff;
    if (auto *sourceFormula = dynamic_cast<FormulaLineEdit *>(m_source)) {
        sourceFormula->setTooltipSuppressed(suppress);
    }
    if (auto *cellFormula = activeCellEditor()) {
        cellFormula->setTooltipSuppressed(suppress);
    }
}

void MainWindow::summonFunctionHelper() {
    if (!canPointFormula() || !m_functionHelper) return;
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (!editor) return;
    m_helperDismissedForEdit = false;
    m_helperManuallySummoned = true;
    m_helperHasBounds = false;
    syncFunctionHelperFromEditor(editor, inCell);
}

void MainWindow::hideFunctionHelper(bool resetDismissed) {
    if (m_functionHelper && m_functionHelper->isVisible()) {
        m_functionHelper->hide();
        m_functionHelper->setShowOnFunctionEdit(m_showFunctionHelperOnEdit, false);
    }
    m_helperSelectedStackIndex = -1;
    m_helperManuallySummoned = false;
    m_helperHasBounds = false;
    m_helperPrefix.clear();
    m_helperSuffix.clear();
    m_helperBoundStackIndex = -1;
    m_helperLiveSpanStart = -1;
    m_helperLiveSpanLength = 0;
    if (resetDismissed) {
        m_helperDismissedForEdit = false;
        if (m_functionHelper) m_functionHelper->resetUserDragOffset();
    }
    applyFunctionHelperTooltipPolicy();
}

QRect MainWindow::computeFunctionHelperAnchorRect(FormulaLineEdit *editor, bool inCell) const {
    if (inCell && editor && editor->isVisible()) {
        const QPoint topLeft = editor->mapTo(this, QPoint(0, 0));
        return QRect(topLeft, editor->size());
    }
    if (!m_formulaCrossSheet && m_grid && m_grid->isVisible()) {
        const QModelIndex current = m_grid->currentIndex();
        if (current.isValid()) {
            QList<QTableView *> views;
            if (m_frozenTop) views = m_frozenTop->views();
            views.append(m_grid);
            for (auto *view : views) {
                if (!view || !view->isVisible()) continue;
                const QRect vr = view->visualRect(current);
                if (vr.isValid() && view->viewport()->rect().intersects(vr)) {
                    const QPoint topLeft = view->viewport()->mapTo(this, vr.topLeft());
                    return QRect(topLeft, vr.size());
                }
            }
        }
    }
    if (m_source && m_source->isVisible()) {
        const QPoint topLeft = m_source->mapTo(this, QPoint(0, 0));
        return QRect(topLeft, m_source->size());
    }
    return QRect(24, 120, 140, 26);
}

void MainWindow::repositionFunctionHelper() {
    if (m_shuttingDown || !m_functionHelper || !m_functionHelper->isVisible()) return;
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    const QRect anchor = computeFunctionHelperAnchorRect(editor, inCell);
    m_functionHelper->anchorToRect(anchor, rect());
    m_functionHelper->raise();
}

void MainWindow::syncFunctionHelperFromEditor(FormulaLineEdit *editor, bool inCell) {
    if (!m_functionHelper || m_shuttingDown || m_syncingFunctionHelper) return;
    if (!editor || !canPointFormula() || !editor->isEnabled() || editor->isReadOnly()
        || !editor->formulaAllowed() || !editor->text().startsWith('=')) {
        hideFunctionHelper(true);
        return;
    }
    if (editor->completionVisible()) {
        if (m_functionHelper->isVisible()) m_functionHelper->hide();
        return;
    }

    const auto ctx = parseFormulaCallContext(editor->text(), editor->cursorPosition(), true);
    if (!ctx.hasCalls()) {
        hideFunctionHelper(false);
        return;
    }
    if (ctx.inQuotes && !m_functionHelper->isVisible()) {
        hideFunctionHelper(false);
        return;
    }

    const int stackSize = static_cast<int>(ctx.stack.size());
    int targetIdx = stackSize - 1;
    if (m_helperSelectedStackIndex >= 0 && m_helperSelectedStackIndex < stackSize) {
        targetIdx = m_helperSelectedStackIndex;
    }

    const QString fnName = ctx.stack.at(targetIdx).functionName;
    const QJsonObject entry = editor->functionEntry(fnName);
    if (entry.isEmpty()) {
        hideFunctionHelper(false);
        return;
    }

    if (m_helperDismissedForEdit) {
        if (m_functionHelper->isVisible()) m_functionHelper->hide();
        applyFunctionHelperTooltipPolicy();
        return;
    }

    if (!m_showFunctionHelperOnEdit && !m_helperManuallySummoned && !m_functionHelper->isVisible()) {
        applyFunctionHelperTooltipPolicy();
        return;
    }

    const QString text = editor->text();
    const FormulaCallSpan &targetCall = ctx.stack.at(targetIdx);
    m_helperPrefix = text.left(targetCall.openParen + 1);
    m_helperSuffix = (targetCall.closeParen >= 0) ? text.mid(targetCall.closeParen) : QString();
    m_helperBoundStackIndex = targetIdx;
    m_helperHasBounds = true;

    const bool wasVisible = m_functionHelper->isVisible();
    m_functionHelper->setFunctionContext(entry, ctx, targetIdx, m_showFunctionHelperOnEdit);
    const QRect anchor = computeFunctionHelperAnchorRect(editor, inCell);
    m_functionHelper->anchorToRect(anchor, rect());
    if (!wasVisible) {
        m_functionHelper->show();
    }
    m_functionHelper->raise();
    editor->setTooltipSuppressed(true);
}

void MainWindow::onFunctionHelperEdited(int stackIndex, const QStringList &values, int activeArgIndex) {
    if (m_syncingFunctionHelper || m_shuttingDown || !m_functionHelper) return;
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (!editor) return;

    int newCursor = editor->cursorPosition();
    QString updated;
    if (m_helperHasBounds && m_helperBoundStackIndex == stackIndex) {
        updated = buildFormulaFromCachedBounds(m_helperPrefix, m_helperSuffix, values, false, activeArgIndex, &newCursor);
    } else {
        const auto ctx = parseFormulaCallContext(editor->text(), editor->cursorPosition(), true);
        if (!ctx.hasCalls()) return;
        const int idx = qBound(0, stackIndex, static_cast<int>(ctx.stack.size()) - 1);
        const auto &call = ctx.stack.at(idx);
        m_helperPrefix = editor->text().left(call.openParen + 1);
        m_helperSuffix = (call.closeParen >= 0) ? editor->text().mid(call.closeParen) : QString();
        m_helperBoundStackIndex = idx;
        m_helperHasBounds = true;
        updated = buildFormulaFromCachedBounds(m_helperPrefix, m_helperSuffix, values, false, activeArgIndex, &newCursor);
    }

    if (updated.size() > editor->maxLength() || updated.toUtf8().size() > 65536) {
        if (m_status) {
            m_status->setText(tr("Formula exceeds the 64 KiB input limit."));
        }
        const auto revertCtx = parseFormulaCallContext(editor->text(), editor->cursorPosition(), true);
        if (revertCtx.hasCalls()) {
            const int rIdx = qBound(0, stackIndex, static_cast<int>(revertCtx.stack.size()) - 1);
            QStringList revertVals;
            for (const auto &arg : revertCtx.stack.at(rIdx).args) {
                revertVals.append(arg.trimmed);
            }
            m_functionHelper->updateParameterValues(revertVals, activeArgIndex);
        }
        return;
    }

    if (!m_applyingHelperPoint) {
        if (m_pointSpan.active) {
            m_pointSpan.clear();
            updateLivePointVisuals();
        }
        m_helperLiveSpanStart = -1;
        m_helperLiveSpanLength = 0;
    }

    QScopedValueRollback<bool> guard(m_syncingFunctionHelper, true);
    if (updated != editor->text()) {
        editor->replaceSpanProgrammatically(0, static_cast<int>(editor->text().size()), updated);
        if (!inCell) m_source->setModified(true);
    }
    editor->setCursorPositionProgrammatically(newCursor);
    if (inCell && m_source && !m_handingOffEditor) {
        QSignalBlocker block(m_source);
        m_source->setText(editor->text());
        m_source->setModified(false);
        m_source->update();
    }
    updateFormulaReferences();
    updateChartPassThrough();
}

void MainWindow::onFunctionHelperApply() {
    if (!m_functionHelper || m_shuttingDown) return;
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (editor) {
        const int selectedIdx = m_functionHelper->selectedStackIndex();
        int newCursor = editor->cursorPosition();
        QString finalized;
        bool haveFinalized = false;
        if (m_helperHasBounds && m_helperBoundStackIndex == selectedIdx) {
            finalized = buildFormulaFromCachedBounds(
                m_helperPrefix, m_helperSuffix, m_functionHelper->parameterValues(), true, -1, &newCursor);
            haveFinalized = true;
        } else {
            const auto ctx = parseFormulaCallContext(editor->text(), editor->cursorPosition(), true);
            if (ctx.hasCalls()) {
                const int idx = qBound(0, selectedIdx, static_cast<int>(ctx.stack.size()) - 1);
                const auto &call = ctx.stack.at(idx);
                finalized = buildFormulaFromCachedBounds(
                    editor->text().left(call.openParen + 1),
                    (call.closeParen >= 0) ? editor->text().mid(call.closeParen) : QString(),
                    m_functionHelper->parameterValues(),
                    true,
                    -1,
                    &newCursor);
                haveFinalized = true;
            }
        }
        if (haveFinalized) {
            if (finalized.size() > editor->maxLength() || finalized.toUtf8().size() > 65536) {
                if (m_status) {
                    m_status->setText(tr("Formula exceeds the 64 KiB input limit."));
                }
                return;
            }
            QScopedValueRollback<bool> guard(m_syncingFunctionHelper, true);
            if (finalized != editor->text()) {
                editor->replaceSpanProgrammatically(0, static_cast<int>(editor->text().size()), finalized);
                if (!inCell) m_source->setModified(true);
            }
            editor->setCursorPositionProgrammatically(newCursor);
            if (inCell && m_source) {
                QSignalBlocker block(m_source);
                m_source->setText(editor->text());
                m_source->setModified(false);
            }
        }
    }
    hideFunctionHelper(true);
    if (inCell && editor) {
        QList<QTableView *> views;
        if (m_frozenTop) views = m_frozenTop->views();
        views.append(m_grid);
        for (auto *view : views) {
            if (!view) continue;
            if (auto *delegate = dynamic_cast<CellDelegate *>(view->itemDelegate())) {
                if (delegate->activeEditor() == editor) {
                    QPointer<QLineEdit> ed(editor);
                    emit delegate->commitData(ed);
                    if (ed) emit delegate->closeEditor(ed, QAbstractItemDelegate::NoHint);
                    return;
                }
            }
        }
    } else if (editor == m_source) {
        submitDraft(false);
    }
}

void MainWindow::onFunctionHelperDismiss() {
    m_helperDismissedForEdit = true;
    m_helperManuallySummoned = false;
    if (m_functionHelper) m_functionHelper->hide();
    applyFunctionHelperTooltipPolicy();
    bool inCell = false;
    if (auto *editor = activeFormulaEditor(&inCell)) {
        editor->setFocus(Qt::OtherFocusReason);
    }
}

void MainWindow::onFunctionHelperShowOnEditToggled(bool enabled) {
    m_showFunctionHelperOnEdit = enabled;
    AppSettings settings(viewSettingsPath() + QStringLiteral(".ui.ini"));
    settings.setShowFunctionHelperOnEdit(enabled);
    applyFunctionHelperTooltipPolicy();
}

bool MainWindow::applyHelperParameterPointCell(const QModelIndex &cell, bool isPress, bool shiftHeld) {
    if (!cell.isValid() || !m_functionHelper || !m_functionHelper->isVisible() || !canPointFormula()) {
        return false;
    }
    bool inCell = false;
    auto *editor = activeFormulaEditor(&inCell);
    if (!editor) return false;

    const int paramIndex = isPress ? m_functionHelper->focusedParameterIndex() : m_helperPointParamIndex;
    auto *paramEdit = m_functionHelper->focusedParameterEdit();
    if (paramIndex < 0 || !paramEdit) return false;

    const QString currentSheetId = m_model->sheet();
    const QString originSheetId = m_formulaCrossSheet && !m_formulaOriginSheet.isEmpty()
        ? m_formulaOriginSheet
        : (m_draftTarget.contains("sheet") && !inCell ? m_draftTarget["sheet"].toString() : currentSheetId);
    const int cellRow = m_model->sourceRow(cell.row()) + 1;
    const int cellCol = cell.column() + 1;
    if (cellRow < 1 || cellCol < 1) return false;

    int anchorRow = cellRow, anchorCol = cellCol;
    if (isPress) {
        const bool sameSheetLive = m_pointSpan.active && m_pointSpan.sheetId == currentSheetId;
        if (shiftHeld && sameSheetLive) {
            anchorRow = m_pointSpan.anchorRow;
            anchorCol = m_pointSpan.anchorCol;
        }
        m_helperPointParamIndex = paramIndex;
        m_helperPointBaseText = paramEdit->text();
        const int baseLen = static_cast<int>(m_helperPointBaseText.size());
        const bool validLiveSpan = m_pointSpan.active
            && m_helperLiveSpanStart >= 0
            && m_helperLiveSpanLength >= 0
            && m_helperLiveSpanStart + m_helperLiveSpanLength <= baseLen;
        if (paramEdit->hasSelectedText()) {
            m_helperPointReplaceStart = paramEdit->selectionStart();
            m_helperPointReplaceLength = static_cast<int>(paramEdit->selectedText().size());
        } else if (validLiveSpan && (sameSheetLive || !shiftHeld)) {
            m_helperPointReplaceStart = m_helperLiveSpanStart;
            m_helperPointReplaceLength = m_helperLiveSpanLength;
        } else {
            // Clicking a cell replaces a pure existing reference, or inserts at cursor after an operator (skipping spaces).
            const QString trimmed = m_helperPointBaseText.trimmed();
            const int cur = qBound(0, paramEdit->cursorPosition(), baseLen);
            int prevIdx = cur - 1;
            while (prevIdx >= 0 && m_helperPointBaseText.at(prevIdx).isSpace()) {
                --prevIdx;
            }
            const bool atOp = (prevIdx >= 0 && QStringLiteral("+-*/^&=<>:(,").contains(m_helperPointBaseText.at(prevIdx)));
            if (trimmed.isEmpty() || !atOp) {
                m_helperPointReplaceStart = 0;
                m_helperPointReplaceLength = baseLen;
            } else {
                m_helperPointReplaceStart = cur;
                m_helperPointReplaceLength = 0;
            }
        }
    } else {
        anchorRow = m_pointSpan.active ? m_pointSpan.anchorRow : cellRow;
        anchorCol = m_pointSpan.active ? m_pointSpan.anchorCol : cellCol;
    }

    const qint64 area = qint64(qAbs(cellRow - anchorRow) + 1) * (qAbs(cellCol - anchorCol) + 1);
    if (area > 4194304) {
        m_status->setText(tr("Picked reference exceeds the 4,194,304-cell formula limit."));
        return !isPress;
    }
    const QString ref = formatPointReference(originSheetId, currentSheetId, sheetNameForId(currentSheetId),
                                             anchorRow, anchorCol, cellRow, cellCol);
    if (ref.isEmpty()) return false;

    const int baseLen = static_cast<int>(m_helperPointBaseText.size());
    const int start = qBound(0, m_helperPointReplaceStart, baseLen);
    const int len = qBound(0, m_helperPointReplaceLength, baseLen - start);
    const QString nextValue = m_helperPointBaseText.left(start) + ref + m_helperPointBaseText.mid(start + len);
    const int nextCursor = start + static_cast<int>(ref.size());

    QStringList candidateVals = m_functionHelper->parameterValues();
    while (static_cast<int>(candidateVals.size()) <= paramIndex) {
        candidateVals.append(QString());
    }
    candidateVals[paramIndex] = nextValue;
    const QString candidateFormula = m_helperHasBounds
        ? buildFormulaFromCachedBounds(m_helperPrefix, m_helperSuffix, candidateVals, false, paramIndex)
        : nextValue;
    if (nextValue.size() > paramEdit->maxLength() || nextValue.toUtf8().size() > 65536
        || candidateFormula.size() > editor->maxLength() || candidateFormula.toUtf8().size() > 65536) {
        m_status->setText(tr("Formula exceeds the 64 KiB input limit."));
        return !isPress;
    }

    {
        QScopedValueRollback<bool> pointGuard(m_applyingHelperPoint, true);
        m_functionHelper->setParameterValue(paramIndex, nextValue, nextCursor, true);
    }

    int argOffsetInArgs = 0;
    const QStringList currentVals = m_functionHelper->parameterValues();
    for (int i = 0; i < paramIndex && i < static_cast<int>(currentVals.size()); ++i) {
        argOffsetInArgs += static_cast<int>(currentVals.at(i).trimmed().size()) + 2;
    }
    int leadingSpaces = 0;
    while (leadingSpaces < static_cast<int>(nextValue.size()) && nextValue.at(leadingSpaces).isSpace()) {
        ++leadingSpaces;
    }
    const int refOffsetInTrimmed = qMax(0, start - leadingSpaces);
    const int formulaStart = m_helperHasBounds
        ? qBound(1,
                 static_cast<int>(m_helperPrefix.size()) + argOffsetInArgs + refOffsetInTrimmed,
                 qMax(1, static_cast<int>(editor->text().size())))
        : 1;

    m_helperLiveSpanStart = start;
    m_helperLiveSpanLength = static_cast<int>(ref.size());

    m_pointSpan.active = true;
    m_pointSpan.start = formulaStart;
    m_pointSpan.length = static_cast<int>(ref.size());
    m_pointSpan.sheetId = currentSheetId;
    m_pointSpan.anchorRow = anchorRow;
    m_pointSpan.anchorCol = anchorCol;
    m_pointSpan.endRow = cellRow;
    m_pointSpan.endCol = cellCol;
    if (paramEdit->window()->focusWidget() != paramEdit) {
        paramEdit->setFocus(Qt::OtherFocusReason);
    }
    updateLivePointVisuals();
    return true;
}

void MainWindow::resizeEvent(QResizeEvent *event) {
    QMainWindow::resizeEvent(event);
    repositionFunctionHelper();
}

void MainWindow::showFunctionHelp() {
    if(m_client->url().isEmpty()){issue("Connect to a service to read its implemented function catalog.");return;}
    m_client->request("/v1/functions",{},[this](QJsonObject catalog,QString error){
        if(!error.isEmpty() || !validFunctionCatalog(catalog)){issue(error.isEmpty()?"Invalid function catalog response.":error);return;}
        m_functionCatalog=catalog;for(auto *line:findChildren<QLineEdit *>())if(auto *formula=dynamic_cast<FormulaLineEdit *>(line))formula->setCatalog(catalog);FunctionHelpDialog dialog(catalog,this);dialog.exec();
    },false);
}

void MainWindow::startService() {
    if (!m_options.url.isEmpty()) {
        auto url = QUrl(m_options.url);
        if (url.scheme() != "http" || (url.host() != "127.0.0.1" && url.host() != "localhost") || m_options.token.isEmpty()) {
            const QString message = "Attach requires a localhost HTTP URL and DATAHORIZON_TOKEN. Remote connections are unavailable.";
            issue(message);
            emit serviceStartupFailed(message);
            return;
        }
        m_client->configure(m_options.url, m_options.token);
        m_client->request("/v1/capabilities", {}, [this](QJsonObject info, QString error) {
            if (!error.isEmpty() || info["api_version"].toInt() != 1) {
                issue("Incompatible or unavailable service: " + error);
                emit serviceStartupFailed("Incompatible or unavailable service. Check the localhost URL and credentials.");
                return;
            }
            m_validationAvailable = info["data_validation"].toBool();
            setBusy(false, "Connected to independently running service"); emit serviceReady();
            if (m_options.automaticWorkbook) newBook();
        }, false);
        return;
    }
    m_service.disconnect(this);
    m_startup.clear();
    m_client->configure({},{});
    const auto paths=resolveServicePaths(QCoreApplication::applicationDirPath(),qEnvironmentVariable("DATAHORIZON_PYTHON"));
    if (!paths.error.isEmpty()) {
        issue(paths.error);
        emit serviceStartupFailed(paths.error);
        return;
    }
    m_service.setProcessEnvironment(QProcessEnvironment::systemEnvironment());
    connect(&m_service, &QProcess::readyReadStandardOutput, this, [this] {
        if(!m_client->url().isEmpty()) { m_service.readAllStandardOutput(); return; }
        m_startup += m_service.readAllStandardOutput();
        int newline = m_startup.indexOf('\n'); if (newline < 0) return;
        auto ready = QJsonDocument::fromJson(m_startup.left(newline)).object();
        m_startup.clear();
        if (ready["api_version"].toInt() != 1 || ready["token"].toString().isEmpty() || ready["url"].toString().isEmpty()) {
            const QString message = "Service startup protocol is incompatible.";
            issue(message);
            emit serviceStartupFailed(message);
            return;
        }
        m_client->configure(ready["url"].toString(), ready["token"].toString());
        setBusy(false, "Local service ready"); emit serviceReady();
        if (!m_restartPath.isEmpty()) {
            const auto path = m_restartPath; m_restartPath.clear();
            setBusy(true,"Reopening workbook after service restart…");
            m_client->request("/v1/open",{{"path",path},{"readonly",m_info["readonly"]}},[this](QJsonObject info,QString error){
                if (!error.isEmpty()) { issue(error); if(m_wizard)m_wizard->refreshFailed(error); return; }
                m_handleGeneration=m_client->generation();
                if (m_pendingId.isEmpty()) acceptInfo(info);
                else { m_info=info; reconcile(); }
            });
        } else if (m_options.automaticWorkbook) newBook();
    });
    connect(&m_service, &QProcess::readyReadStandardError, this, [this] { issue(QString::fromUtf8(m_service.readAllStandardError())); });
    const auto runtimeHint = QString("Check the %1 interpreter. DataHorizon requires Python 3.11+ with SQLite. "
                                     "Set DATAHORIZON_PYTHON to select a trusted interpreter.").arg(paths.runtimeSource);
    connect(&m_service, &QProcess::errorOccurred, this, [this, runtimeHint](QProcess::ProcessError error) {
        issue("Service startup failed: " + m_service.errorString());
        if (error == QProcess::FailedToStart && !m_shuttingDown)
            emit serviceStartupFailed("Could not start the local service. " + runtimeHint);
    });
    connect(&m_service, &QProcess::finished, this, [this, runtimeHint](int code, QProcess::ExitStatus) {
        if (m_shuttingDown) return;
        if (m_client->url().isEmpty())
            emit serviceStartupFailed(QString("Local service exited before startup (code %1). ").arg(code) + runtimeHint);
        if(m_largeStructureReview)m_largeStructureReview->reject();
        if(m_mergeDiscardReview)m_mergeDiscardReview->reject();
        if(m_viewReviewOpen)m_viewReview->reject();
        if(m_presentationCommitTimer)m_presentationCommitTimer->stop();
        m_presentationDirty=false;m_headerResizeDirty=false;m_presentationFetchPending=false;
        m_cancelStructure->hide();
        m_largeStructurePending=false;
        m_workspace->serviceStopped();
        m_enterRequest={}; m_enterNavigation={};
        captureGridDraft();
        m_unknown = !m_pendingId.isEmpty();
        if (m_unknown) preserveUnknownOperation();
        m_client->configure({}, {});
        setBusy(true, "Service stopped • Restart local service or close the window");
        issue(m_unknown ? "The local service exited. Operation outcome is unknown: "+m_pendingId
                        : "The local service exited. Restart it to reopen stored data; unsubmitted drafts are retained.");
    });
    // The owner channel is this process's private standard input: only this
    // window can approve code for the service it started.
    QStringList args{"-I", "-B", "-X", "utf8", paths.launcher, "--owner-channel"};
    if (!m_options.handler.isEmpty()) args << "--handler" << m_options.handler;
    m_service.start(paths.python, args);
}

bool MainWindow::grantCodeApproval(const QString &key) {
    static const QRegularExpression valid(QRegularExpression::anchoredPattern(QStringLiteral("[0-9a-f-]{36}:[0-9a-f]{64}")));
    if (!ownsService() || m_service.state() != QProcess::Running) return false;
    if (!valid.match(key).hasMatch() || m_info.isEmpty() || key.section(':', 0, 0) != m_info["workbook_id"].toString()) return false;
    const auto line = QJsonDocument(QJsonObject{{"approve", key}}).toJson(QJsonDocument::Compact) + '\n';
    return m_service.write(line) == line.size();
}

void MainWindow::newBook() {
    const auto dir = recoveryDirectory();
    if (!QDir().mkpath(dir)) { issue("Cannot create recovery directory: " + dir); return; }
    openBook(dir + "/untitled-" + QUuid::createUuid().toString(QUuid::WithoutBraces) + ".dhwb", true);
}

void MainWindow::openBook(const QString &path, bool create, bool readonly,bool repair) {
    if(repair && m_refreshFailed && !m_unknown && m_pendingId.isEmpty())setBusy(false);
    if (m_busy || m_unknown) return;
    // A large import or export belongs to the open workbook: end it as Cancel does.
    if (auto run=m_largeImport) finishLargeImport(run,tr("Another workbook was opened, so the import was cancelled. Nothing was imported."));
    if (auto run=m_largeExport) finishLargeExport(run,tr("Another workbook was opened, so the export was cancelled. No file was written."));
    // Python drafts are decided first, but a Discard only takes effect once the
    // other workbook has actually opened; every earlier return keeps them.
    const bool otherWorkbook=!m_info.isEmpty() && QFileInfo(path).canonicalFilePath()!=QFileInfo(m_info["path"].toString()).canonicalFilePath();
    if(otherWorkbook && !m_workspace->resolveDrafts())return;
    auto keepDrafts=qScopeGuard([this]{m_workspace->keepDrafts();});
    if(!discardQueryDraft())return;
    if(m_queryClosing)return;
    if(m_relational->hasQueryJob()){
        keepDrafts.dismiss();
        m_queryClosing=true;m_relational->closeQuery([this,path,create,readonly,repair](QString error){m_queryClosing=false;if(!error.isEmpty()){m_workspace->keepDrafts();issue(error);return;}openBook(path,create,readonly,repair);});return;
    }
    if(m_relational->hasActiveEditor())return;
    if(!m_relational->retainedDraft().isEmpty()){
        if(QMessageBox::question(this,tr("Discard table draft?"),tr("Discard the retained table draft before opening another workbook?"))!=QMessageBox::Yes)return;
        m_relational->restoreDraft({});
    }
    captureGridDraft(false);
    if (m_source->isModified() || !m_recoveredDraft.isEmpty() || m_formulaCrossSheet) {
        if (m_source->isModified() || !m_recoveredDraft.isEmpty()) {
            if (QMessageBox::question(this,tr("Discard editor draft?"),tr("Discard the unsubmitted formula-bar draft before opening another workbook? Stored edits remain in the current workbook."))!=QMessageBox::Yes) return;
        }
        m_source->setModified(false); clearRecoveredDraft(); clearFormulaPointSession(true);
    }
    m_enterRequest={}; m_enterNavigation={};
    if(!m_info.isEmpty() && m_handleGeneration==m_client->generation()
       && QFileInfo(path).canonicalFilePath()==QFileInfo(m_info.value("path").toString()).canonicalFilePath()
       && (m_info.value("repair").toBool()!=repair || m_info.value("readonly").toBool()!=readonly)){
        stopCalculationStatusPolling(false);
        if(m_presentationCommitTimer)m_presentationCommitTimer->stop();
        ++m_geometryGeneration;m_presentationDirty=false;m_headerResizeDirty=false;m_presentationFetchPending=false;
        m_hadNativePresentation=false;m_lastNativePresentation={};m_nativePresentationKeys.clear();
        m_geometryWorkbook.clear();m_geometrySheet.clear();
        m_sheetGeometry.clear();applySheetSpans();m_viewKey.clear();
        setBusy(true,tr("Releasing the previous workbook mode…"));
        m_client->requestInSession(base()+"/close",{},[this,path,create,readonly,repair](QJsonObject,QString error){
            if(!error.isEmpty()){setBusy(m_client->url().isEmpty());issue(error);return;}
            m_info={};m_codeCatalog={};m_chartTables={};m_chartQueries={};m_sqlCatalog={};m_workbookTableNames.clear();
            m_viewBanner->clearBanner();m_attentionBanner->clearBanner();
            m_chartSourcesWorkbook.clear();m_chartSourcesLoadedState.clear();m_chartSourcesPendingState.clear();
            if(m_ruleBanner)m_ruleBanner->clearBanner();
            if(m_refreshBanner)m_refreshBanner->clearBanner();
            if(m_commentsPanel)m_commentsPanel->clear();
            clearNames();m_model->bind({},{},{},true);m_relational->bind({});m_workspace->bind({});
            updateCommandBandInfo();updateCommandBandPythonBadge();updateNavigatorSnapshot();
            setBusy(false);openBook(path,create,readonly,repair);
        });
        return;
    }
    keepDrafts.dismiss();
    setBusy(true, "Opening workbook…");
    m_client->requestInSession("/v1/open", {{"path", path}, {"create", create}, {"readonly", readonly},{"repair",repair}}, [this](QJsonObject info, QString error) {
        if (!error.isEmpty()) { m_workspace->keepDrafts(); setBusy(m_client->url().isEmpty(), "Open failed"); issue(error); return; }
        m_workspace->commitDiscard();
        if (!m_info.isEmpty() && m_handleGeneration==m_client->generation())
            m_client->request(base()+"/close",{},[](QJsonObject,QString){});
        m_handleGeneration=m_client->generation();
        rememberWorkbook(info["path"].toString());
        m_listSpec = {}; acceptInfo(info);
    });
}

void MainWindow::rememberWorkbook(const QString &path) {
    const QFileInfo file(path);
    static const QRegularExpression generated(QRegularExpression::anchoredPattern(QStringLiteral("untitled-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\\.dhwb")));
    const bool untitled = generated.match(file.fileName()).hasMatch()
        || (file.fileName().startsWith(QLatin1String("untitled-")) && (isRecoveryPath(path) || file.absoluteDir() == QDir(recoveryDirectory())));
    if (path.isEmpty() || untitled) return;
    AppSettings(viewSettingsPath() + QStringLiteral(".ui.ini")).addRecentWorkbook(path);
    updateRecentMenu();
}

void MainWindow::openRecentWorkbook(const QString &path) {
    if (m_busy || m_unknown) return;
    const QFileInfo file(path);
    if (!file.isFile() || !file.isReadable()) {
        AppSettings(viewSettingsPath() + QStringLiteral(".ui.ini")).removeRecentWorkbook(path);
        updateRecentMenu();
        issue((file.exists() ? tr("Cannot read %1. It was removed from Open Recent.")
                             : tr("Cannot find %1. It was moved, renamed or deleted, so it was removed from Open Recent."))
                  .arg(QDir::toNativeSeparators(path)));
        return;
    }
    openBook(path);
}

void MainWindow::updateRecentMenu() {
    const auto paths = AppSettings(viewSettingsPath() + QStringLiteral(".ui.ini")).recentWorkbooks();
    QHash<QString, int> names;
    for (const auto &path : paths) ++names[QFileInfo(path).fileName().toCaseFolded()];
    m_recentMenu->clear();
    int number = 0;
    for (const auto &path : paths) {
        const QFileInfo file(path);
        QString label = file.fileName();
        if (names.value(label.toCaseFolded()) > 1) {
            QString folder = file.absolutePath();
            if (const auto home = QDir::homePath(); folder == home || folder.startsWith(home + QLatin1Char('/'))) folder.replace(0, home.size(), QStringLiteral("~"));
            label += QStringLiteral(" — ") + QDir::toNativeSeparators(folder);
        }
        const QString name = label;
        auto *action = m_recentMenu->addAction(QStringLiteral("&%1 %2").arg(++number).arg(label.replace(QLatin1Char('&'), QLatin1String("&&"))));
        action->setProperty("recentWorkbook", name);
        action->setObjectName(QStringLiteral("openRecentAction%1").arg(number));
        action->setData(path);
        action->setToolTip(QDir::toNativeSeparators(path));
        // Opening changes this menu, so it has to wait until the action is done.
        connect(action, &QAction::triggered, this, [this, path] { openRecentWorkbook(path); }, Qt::QueuedConnection);
    }
    if (paths.isEmpty()) {
        auto *none = m_recentMenu->addAction(tr("No recent workbooks"));
        none->setObjectName("noRecentWorkbooksAction");
        none->setEnabled(false);
    }
    m_recentMenu->addSeparator();
    auto *clear = m_recentMenu->addAction(tr("Clear Recent"));
    clear->setObjectName("clearRecentAction");
    clear->setEnabled(!paths.isEmpty());
    connect(clear, &QAction::triggered, this, [this] {
        AppSettings(viewSettingsPath() + QStringLiteral(".ui.ini")).clearRecentWorkbooks();
        updateRecentMenu();
    }, Qt::QueuedConnection);
}

void MainWindow::acceptInfo(const QJsonObject &info, const QString &selectSheet) {
    m_refreshFailed=false;
    QScopedValueRollback<bool> applying(m_applyingView,true);
    auto oldSheet = m_restoreDraft ? m_recoveredDraft["sheet"].toString() : selectSheet.isEmpty() ? m_model->sheet() : selectSheet;
    if (!m_selectSheetName.isEmpty() && !m_restoreDraft && info["id"].toString()==m_selectSheetWorkbook) {
        for (const auto &value : info["sheets"].toArray())
            if (value.toObject()["name"].toString().compare(m_selectSheetName,Qt::CaseInsensitive)==0) { oldSheet=value.toObject()["id"].toString(); break; }
    }
    m_selectSheetName.clear(); m_selectSheetWorkbook.clear();
    if (m_restoreDraft) m_listSpec={};
    const auto previous = m_grid->currentIndex();
    const int previousRow=previous.isValid()?m_model->sourceRow(previous.row()):0;
    const int previousColumn=previous.isValid()?previous.column():0;
    if (info.value("id")!=m_info.value("id")) {
        m_released=false;
        m_nativePresentationKeys.clear();
        m_codeCatalog={};
        m_chartTables={};
        m_chartQueries={};
        m_chartSourcesWorkbook.clear();
        m_chartSourcesLoadedState.clear();
        m_chartSourcesPendingState.clear();
        if (m_ruleBanner) m_ruleBanner->clearBanner();
        if (m_refreshBanner) m_refreshBanner->clearBanner();
        m_sqlCatalog={};m_attentionSeen.clear();m_viewToOpen.clear();m_wizardToOpen={};
        m_viewBanner->clearBanner();m_attentionBanner->clearBanner();
        // The same workbook gets another handle after a restart of the service.
        if(info.value("workbook_id")==m_info.value("workbook_id"))showKeptFixes();else m_keptFixes={};
    }
    if(m_info.value("id")!=info.value("id") && m_relationalActive)showRelational(false);
    m_info = info;
    updateCommandBandInfo();
    updateCommandBandPythonBadge();
    m_relational->bind(info);
    m_workspace->bind(info);
    readNames(info);
    m_tabs->blockSignals(true);
    while (m_tabs->count()) m_tabs->removeTab(0);
    int current = 0;
    QHash<QString, QColor> tabColors;
    for (const auto &value : info["sheets"].toArray()) {
        const auto sheet = value.toObject();
        if (sheet["hidden"].toBool()) continue;
        const QString id = sheet["id"].toString();
        const int index = m_tabs->addTab(sheet["name"].toString());
        m_tabs->setTabData(index, id);
        const QString colorText = sheet["tab_color"].toString();
        if (!colorText.isEmpty()) {
            const QColor color(colorText);
            if (color.isValid()) tabColors.insert(id, color);
        }
        if (id == oldSheet) current = index;
    }
    GridChrome::setSheetTabColors(m_tabs, tabColors);
    m_tabs->setCurrentIndex(current); m_tabs->blockSignals(false);
    if (!oldSheet.isEmpty() && m_tabs->tabData(current).toString()!=oldSheet) m_listSpec={};
    const bool sameSheet = !m_model->projected() && info["id"].toString() == m_model->workbook()
                           && m_tabs->tabData(current).toString() == m_model->sheet();
    m_model->bind(info["id"].toString(), m_tabs->tabData(current).toString(), info["state"].toString(), info["readonly"].toBool());
    restoreViewState();
    fetchSheetGeometry();
    const QModelIndex targetIdx = m_model->index(previousRow, previousColumn);
    if (!sameSheet || m_grid->currentIndex() != targetIdx) {
        m_grid->setCurrentIndex(targetIdx);
    }
    m_undo->setText(info["undo"].isString() ? "Undo " + info["undo"].toString() : "Undo");
    m_redo->setText(info["redo"].isString() ? "Redo " + info["redo"].toString() : "Redo");
    setBusy(false, readyStorageStatusText());
    updateSheetTabActions();
    stopCalculationStatusPolling(false, true);
    setEditingEnabled(m_undo,info["undo"].isString() && !info["readonly"].toBool());
    setEditingEnabled(m_redo,info["redo"].isString() && !info["readonly"].toBool());
    setWindowTitle(QFileInfo(info["path"].toString()).fileName() + " — DataHorizon development preview");
    syncSource();
    syncCommentsPanel(true);
    readChartSources();
    updateNavigatorSnapshot();
    updateStatusPillTone();
    updateViewAttention();
    bindViewTabs();
    if(info["repair"].toBool() && !m_relationalActive)showRelational(true);
    if (m_restoreDraft) restoreRecoveredDraft();
    if(!m_relationalAfterWrite.isEmpty()) {
        const bool open=m_relationalAfterWrite==info["id"].toString();m_relationalAfterWrite.clear();
        if(open && !m_relationalActive)showRelational(true);
    }
    if(const auto view=std::exchange(m_viewToOpen,{});!view.isEmpty())openView(view);
    if(m_wizard)m_wizard->bind(m_info);
    if(const auto open=std::exchange(m_wizardToOpen,{}))open();
    startCalculationStatusPolling(info.value("calculation_status").toObject(), false);
    if (!m_listSpec.isEmpty()) applyList(); else { applyEnterNavigation(); emit workbookReady(); }
    if (m_saveMode) QTimer::singleShot(0,this,[this]{save(m_saveMode==2);});
}

void MainWindow::refresh(const QString &selectSheet) {
    if (m_info.isEmpty() || m_unknown || m_refreshing || m_largeStructureReview || m_mergeDiscardReview || m_viewReviewOpen || m_largeStructurePending) return;
    captureGridDraft(false);
    if (!resolveDraft()) return;
    m_refreshing = true; setBusy(true, "Refreshing stored inputs…");
    const auto workbook=m_info["id"].toString();
    m_client->request(base(), {}, [this, selectSheet, workbook](QJsonObject info, QString error) {
        if (m_info["id"].toString()!=workbook) return;
        m_refreshing = false;
        if (!error.isEmpty()) { m_refreshFailed=true;m_bindingRejection.clear();setBusy(true, "Refresh failed • Editing stopped"); issue(error); if(m_wizard)m_wizard->refreshFailed(error); return; }
        acceptInfo(info, selectSheet);
    }, false);
}

QString MainWindow::submit(QJsonObject operation) {
    m_deferredStyleAction = {};
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return {};
    const auto action=operation["action"].toString();
    if(sheetCovered() && !action.startsWith("module_") && action!="binding_save" && action!="binding_delete" && !action.startsWith("name_") && action!="macro_run" && !(action.startsWith("table_") || action.startsWith("index_") || action.startsWith("relationship_") || action.startsWith("query_") || action.startsWith("source_") || action.startsWith("view_") || action=="sql_execute" || (m_relationalActive && (action=="undo" || action=="redo")))) {
        issue(tr("Return to sheets before applying a sheet operation."));return {};
    }
    if (action == "undo" || action == "redo") {
        if (m_presentationCommitTimer) m_presentationCommitTimer->stop();
        m_presentationDirty = false;
    }
    const bool explicitSheetTarget = (action == "sheet_properties_set" && !operation.value("sheet").toString().isEmpty());
    const auto defaults=targetContext();
    for (auto field=defaults.begin(); field!=defaults.end(); ++field)
        if (!operation.contains(field.key())) operation[field.key()]=field.value();
    captureGridDraft(false);
    if (!resolveDraft()) return {};
    const bool targetOk = explicitSheetTarget
        ? (operation["workbook"] == m_info["id"] && operation["expected_state"] == m_info["state"])
        : matchesTarget(operation);
    if (!targetOk) {
        issue("Reviewed inputs changed. Review the target and state again before submitting."); return {};
    }
    operation.remove("workbook");
    m_pendingId = QUuid::createUuid().toString(QUuid::WithoutBraces);
    emit operationAdmitted(m_pendingId);
    operation["operation_id"] = m_pendingId; operation["expected_state"] = m_info["state"];
    if (!explicitSheetTarget) operation["sheet"] = m_model->sheet();
    setBusy(true, "Submitting • " + m_pendingId);
    const auto operationId=m_pendingId;
    sendOperation(operation);
    return operationId;
}

void MainWindow::sendOperation(const QJsonObject &operation) {
    cancelAudit();
    const auto operationId=operation["operation_id"].toString();
    const auto action=operation["action"].toString();
    // A whole-workbook import can take minutes; its answer is awaited longer.
    // A lost answer is still reconciled through the operation ID below.
    // The first source or view of a large workbook copies all of its cells.
    const int timeout=action=="workbook_import"?330000:action=="source_save" || action=="view_save"?150000:15000;
    m_operation=operation;
    m_client->request(base()+"/operations", operation, [this,operation,operationId,action](QJsonObject result, QString error) {
        if (m_pendingId!=operationId) return;
        const auto committed=RestClient::validReceipt(result,operationId,true);
        const auto refused=!error.isEmpty() && !committed && RestClient::validReceipt(result,operationId);
        // Any edit can need fixes for the views that read what it changes, and any edit of a source or view can be too
        // large for Undo. Both leave no receipt: the answer is the same operation with the same ID.
        if (refused && !m_unknown && reviewViews(operation,result)) return;
        if (refused && !m_unknown && !operation["confirm_large_structure"].toBool()
            && result["outcome"]=="rejected" && result["code"]=="LARGE_STRUCTURE_CONFIRMATION_REQUIRED"
            && result["expected_state"]==operation["expected_state"] && result["clears_history"].toBool()) {
            reviewLargeStructure(operation);
            return;
        }
        if (refused && !m_unknown && (action=="merge_cells" || action=="paste") && !operation.value("confirm_discard").toBool()
            && (result["outcome"]=="rejected" || result["outcome"]=="rolled_back")
            && result["code"]=="MERGE_DISCARD_REQUIRED") {
            reviewMergeDiscard(operation, result);
            return;
        }
        if (m_largeStructurePending && !m_unknown && !refused && !(error.isEmpty() && committed)) {
            if(error.isEmpty() && result["operation_id"].toString()==operationId && result["status"]=="running")
                showLargeStructureProgress(result["phase"].toString());
            // A missing submission acknowledgement can still leave a running job.
            pollLargeStructure(operationId);
            return;
        }
        finishOperation(action,result,error);
    },true,timeout);
}

void MainWindow::reviewLargeStructure(QJsonObject operation) {
    const auto action=operation["action"].toString();
    const auto sheet=m_tabs->tabText(m_tabs->currentIndex());
    // Whole rows, columns and sheets can also be too large to change at once. Those run in the background.
    const bool background=runsInBackground(action);
    QString edit;
    if(action=="sheet_duplicate")edit=tr("Duplicate “%1” as “%2”.").arg(sheet,operation["name"].toString());
    else if(action=="sheet_delete")edit=tr("Delete the sheet “%1”.").arg(sheet);
    else if(background) {
        const bool columns=action.startsWith("columns_");
        const auto verb=action.endsWith("_insert")?tr("Insert"):tr("Delete");
        const int count=operation["count"].toInt(1);
        const auto dimension=columns?(count==1?tr("column"):tr("columns")):(count==1?tr("row"):tr("rows"));
        edit=tr("%1 %2 %3 starting at %4 on “%5”.").arg(verb).arg(count).arg(dimension).arg(operation["start"].toInt()).arg(sheet);
    }
    auto *review=new QMessageBox(QMessageBox::Warning,background?tr("Run large structural edit?"):tr("Save without Undo?"),
        background?tr("%1\n\nThis edit exceeds the size limit for immediate editing. If it succeeds, the workbook’s Undo and Redo history will be cleared and the edit cannot be undone. You can request cancellation while it runs.").arg(edit)
            :tr("%1 is too large for the Undo history. If you save it, Undo and Redo are cleared and you cannot undo this change.").arg(ViewText::editPhrase(operation)),
        QMessageBox::Cancel,this);
    m_largeStructureReview=review;
    review->setObjectName("largeStructureReview");
    review->setOption(QMessageBox::Option::DontUseNativeDialog);
    review->setAttribute(Qt::WA_DeleteOnClose);
    review->setTextFormat(Qt::PlainText);
    auto *run=review->addButton(background?tr("Run in Background"):tr("Save without Undo"),QMessageBox::AcceptRole);
    run->setObjectName("confirmLargeStructure");
    review->setDefaultButton(QMessageBox::Cancel);
    connect(review,&QMessageBox::finished,this,[this,review,run,operation,background]() mutable {
        m_largeStructureReview=nullptr;
        if (operation["operation_id"].toString()!=m_pendingId) return;
        if (review->clickedButton()!=run) {
            if(background)finishDeclined(tr("Large structural edit declined."));
            else finishDeclined(tr("Cancelled. Nothing changed."),true);
            return;
        }
        m_largeStructurePending=background;
        m_status->setText(background?tr("Starting large structural edit…"):tr("Saving the change…"));
        operation["confirm_large_structure"]=true;
        sendOperation(operation);
    });
    review->open();
}

void MainWindow::reviewMergeDiscard(QJsonObject operation, const QJsonObject &receipt) {
    const int discardCount = receipt["discard_count"].toInt(0);
    const bool isPaste = operation.value("action").toString() == QLatin1String("paste");
    QStringList sampleList;
    const auto samples = receipt["samples"].toArray();
    for (int i = 0; i < qMin(5, int(samples.size())); ++i) {
        const auto s = samples[i].toObject();
        const QString cellRef = s["cell"].toString();
        const QString preview = s["preview"].toString();
        sampleList.append(preview.isEmpty() ? cellRef : tr("%1 (“%2”)").arg(cellRef, preview.left(40)));
    }
    QString detail;
    if (isPaste) {
        detail = discardCount == 1
            ? tr("Pasting merged cells keeps only each merge’s top-left cell and will discard 1 populated cell.")
            : tr("Pasting merged cells keeps only each merge’s top-left cell and will discard %1 populated cells.").arg(discardCount);
    } else {
        detail = discardCount == 1
            ? tr("Merging keeps only the top-left cell value and will discard 1 non-anchor cell.")
            : tr("Merging keeps only the top-left cell value and will discard %1 non-anchor cells.").arg(discardCount);
    }
    if (!sampleList.isEmpty()) {
        detail += tr("\n\nExamples: %1").arg(sampleList.join(QStringLiteral(", ")));
        if (discardCount > sampleList.size()) {
            detail += tr(" (+%1 more)").arg(discardCount - sampleList.size());
        }
    }
    detail += isPaste ? tr("\n\nYou can undo this paste afterwards.") : tr("\n\nYou can undo this merge afterwards.");
    auto *review = new QMessageBox(QMessageBox::Warning,
                                   isPaste ? tr("Paste merges and discard values?") : tr("Merge cells and discard values?"),
                                   detail, QMessageBox::Cancel, this);
    m_mergeDiscardReview = review;
    review->setObjectName("mergeDiscardReview");
    review->setOption(QMessageBox::Option::DontUseNativeDialog);
    review->setAttribute(Qt::WA_DeleteOnClose);
    review->setTextFormat(Qt::PlainText);
    auto *confirm = review->addButton(isPaste ? tr("Paste and Discard") : tr("Merge and Discard"), QMessageBox::AcceptRole);
    confirm->setObjectName("confirmMergeDiscard");
    review->setDefaultButton(QMessageBox::Cancel);
    const QJsonObject target = targetContext();
    const QString originalOpId = operation["operation_id"].toString();
    const QString opAction = operation.value("action").toString();
    connect(review, &QMessageBox::finished, this, [this, review, confirm, operation, target, originalOpId, opAction]() mutable {
        m_mergeDiscardReview = nullptr;
        if (m_unknown || originalOpId != m_pendingId) return;
        if (review->clickedButton() != confirm) {
            const auto message = opAction == QLatin1String("paste") ? tr("Paste cancelled.") : tr("Merge cancelled.");
            finishOperation(opAction, {{"operation_id", m_pendingId},
                {"outcome", "rejected"}, {"code", "CANCELLED"}, {"message", message}}, message);
            return;
        }
        if (!matchesTarget(target)) {
            const auto message = tr("Workbook state changed while reviewing discard. Select the range and try again.");
            finishOperation(opAction, {{"operation_id", m_pendingId},
                {"outcome", "rejected"}, {"code", "STALE_STATE"}, {"message", message}}, message);
            return;
        }
        // Finish the rejected unconfirmed operation cleanly, then submit a new
        // confirmed operation with a fresh operation_id.
        clearRecoveryRecord();
        m_pendingId.clear();
        m_unknown = false;
        setBusy(false);
        operation.remove("operation_id");
        operation["confirm_discard"] = true;
        operation["workbook"] = target["workbook"];
        operation["expected_state"] = target["expected_state"];
        submit(operation);
    });
    review->open();
}

void MainWindow::mergeSelection(bool center) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    if (m_model->projected()) { issue(tr("Clear the list view before merging cells.")); return; }
    const auto range = selectedRange();
    if (range.isEmpty()) return;
    if (range["r1"].toInt() == range["r2"].toInt() && range["c1"].toInt() == range["c2"].toInt()) {
        issue(tr("Select at least two cells to merge."));
        return;
    }
    auto command = targetContext(range);
    command["action"] = "merge_cells";
    command["center"] = center;
    command["confirm_discard"] = false;
    command["label"] = center ? tr("Merge and center") : tr("Merge cells");
    submit(command);
}

void MainWindow::unmergeSelection() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    if (m_model->projected()) { issue(tr("Clear the list view before unmerging cells.")); return; }
    const auto range = selectedRange();
    if (range.isEmpty()) return;
    auto command = targetContext(range);
    command["action"] = "unmerge_cells";
    command["label"] = tr("Unmerge cells");
    submit(command);
}

int MainWindow::visibleSheetCount() const {
    int count = 0;
    for (const auto &v : m_info.value("sheets").toArray()) {
        if (!v.toObject().value("hidden").toBool()) ++count;
    }
    return count;
}

int MainWindow::hiddenSheetCount() const {
    int count = 0;
    for (const auto &v : m_info.value("sheets").toArray()) {
        if (v.toObject().value("hidden").toBool()) ++count;
    }
    return count;
}

void MainWindow::updateSheetTabActions() {
    const bool hasBook = !m_info.isEmpty();
    const bool editable = !m_busy && !m_unknown && hasBook && !m_info.value("readonly").toBool() && !sheetCovered();
    const bool canMerge = editable && !m_model->projected();
    if (m_mergeCenterAction) setEditingEnabled(m_mergeCenterAction, canMerge);
    if (m_mergeCellsAction) setEditingEnabled(m_mergeCellsAction, canMerge);
    if (m_unmergeCellsAction) setEditingEnabled(m_unmergeCellsAction, canMerge);
    if (m_sheetTabColorAction) setEditingEnabled(m_sheetTabColorAction, editable);
    QString currentColor;
    const QString activeSheet = m_model ? m_model->sheet() : QString();
    if (hasBook) {
        for (const auto &v : m_info.value("sheets").toArray()) {
            const auto obj = v.toObject();
            if (obj.value("id").toString() == activeSheet) {
                currentColor = obj.value("tab_color").toString();
                break;
            }
        }
    }
    if (m_clearSheetTabColorAction) setEditingEnabled(m_clearSheetTabColorAction, editable && !currentColor.isEmpty());
    if (m_hideSheetAction) setEditingEnabled(m_hideSheetAction, editable && visibleSheetCount() > 1);
    if (m_unhideSheetAction) setEditingEnabled(m_unhideSheetAction, editable && hiddenSheetCount() > 0);
}

void MainWindow::chooseSheetTabColor(const QString &sheetId) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    const QString targetId = sheetId.isEmpty() ? m_model->sheet() : sheetId;
    if (targetId.isEmpty()) return;
    QColor initial(QStringLiteral("#0D9488"));
    for (const auto &v : m_info.value("sheets").toArray()) {
        const auto obj = v.toObject();
        if (obj.value("id").toString() == targetId) {
            const QColor c(obj.value("tab_color").toString());
            if (c.isValid()) initial = c;
            break;
        }
    }
    const auto target = targetContext();
    const QString service = m_client->url();
    const QColor chosen = QColorDialog::getColor(initial, this, tr("Sheet tab color"), QColorDialog::DontUseNativeDialog);
    if (!chosen.isValid()) return;
    if (m_busy || m_unknown || service != m_client->url()
        || target["workbook"] != m_info.value("id") || target["expected_state"] != m_info.value("state")) {
        issue(tr("Workbook changed while choosing tab color."));
        return;
    }
    submit({{"action", "sheet_properties_set"},
            {"sheet", targetId},
            {"tab_color", chosen.name(QColor::HexRgb).toUpper()},
            {"label", tr("Set sheet tab color")}});
}

void MainWindow::clearSheetTabColor(const QString &sheetId) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    const QString targetId = sheetId.isEmpty() ? m_model->sheet() : sheetId;
    if (targetId.isEmpty()) return;
    submit({{"action", "sheet_properties_set"},
            {"sheet", targetId},
            {"tab_color", QJsonValue::Null},
            {"label", tr("Clear sheet tab color")}});
}

void MainWindow::hideSheetById(const QString &sheetId) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    if (visibleSheetCount() <= 1) {
        issue(tr("Cannot hide the last visible sheet."));
        return;
    }
    const QString targetId = sheetId.isEmpty() ? m_model->sheet() : sheetId;
    if (targetId.isEmpty()) return;
    submit({{"action", "sheet_properties_set"},
            {"sheet", targetId},
            {"visibility", "hidden"},
            {"label", tr("Hide sheet")}});
}

void MainWindow::unhideSheetDialog() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool()) return;
    QList<QPair<QString, QString>> hiddenSheets;
    for (const auto &v : m_info.value("sheets").toArray()) {
        const auto obj = v.toObject();
        if (obj.value("hidden").toBool()) {
            hiddenSheets.append({obj.value("id").toString(), obj.value("name").toString()});
        }
    }
    if (hiddenSheets.isEmpty()) {
        issue(tr("There are no hidden sheets in this workbook."));
        return;
    }
    const auto target = targetContext();
    const QString service = m_client->url();
    QDialog dialog(this);
    dialog.setObjectName("unhideSheetDialog");
    dialog.setWindowTitle(tr("Unhide sheet"));
    connect(m_client, &RestClient::configured, &dialog, &QDialog::reject);
    auto *layout = new QVBoxLayout(&dialog);
    auto *prompt = new QLabel(tr("Choose a hidden sheet to show:"), &dialog);
    layout->addWidget(prompt);
    auto *list = new QListWidget(&dialog);
    list->setObjectName("hiddenSheetsList");
    for (const auto &pair : hiddenSheets) {
        auto *item = new QListWidgetItem(pair.second, list);
        item->setData(Qt::UserRole, pair.first);
    }
    list->setCurrentRow(0);
    layout->addWidget(list);
    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, &dialog);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, &QDialog::accept);
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(list, &QListWidget::itemDoubleClicked, &dialog, &QDialog::accept);
    layout->addWidget(buttons);
    if (dialog.exec() != QDialog::Accepted) return;
    auto *selected = list->currentItem();
    if (!selected) return;
    if (m_busy || m_unknown || service != m_client->url()
        || target["workbook"] != m_info.value("id") || target["expected_state"] != m_info.value("state")) {
        issue(tr("Workbook changed while selecting sheet to unhide."));
        return;
    }
    const QString chosenId = selected->data(Qt::UserRole).toString();
    const QString chosenName = selected->text();
    const QString workbookId = m_info.value("id").toString();
    const QString opId = submit({{"action", "sheet_properties_set"},
                                 {"sheet", chosenId},
                                 {"visibility", "visible"},
                                 {"label", tr("Unhide sheet")}});
    if (!opId.isEmpty()) {
        m_selectSheetName = chosenName;
        m_selectSheetWorkbook = workbookId;
    }
}

void MainWindow::showSheetTabContextMenu(const QPoint &pos) {
    if (m_busy || m_unknown || m_info.isEmpty() || sheetCovered()
        || m_externalPicking || chartPickActive() || m_pickingReference
        || m_formulaCrossSheet || m_painterPending || !m_painterRows.isEmpty()) {
        return;
    }
    const int tabIndex = m_tabs->tabAt(pos);
    const QString sheetId = (tabIndex >= 0) ? m_tabs->tabData(tabIndex).toString() : m_model->sheet();
    const bool editable = !m_info.value("readonly").toBool();
    QString currentColor;
    for (const auto &v : m_info.value("sheets").toArray()) {
        const auto obj = v.toObject();
        if (obj.value("id").toString() == sheetId) {
            currentColor = obj.value("tab_color").toString();
            break;
        }
    }
    QMenu menu(this);
    menu.setObjectName("sheetTabContextMenu");
    if (tabIndex >= 0 && editable) {
        auto *colorAct = menu.addAction(UiIcons::icon(QStringLiteral("fill_color")), tr("Tab color…"));
        connect(colorAct, &QAction::triggered, this, [this, sheetId] { chooseSheetTabColor(sheetId); });
        auto *clearColorAct = menu.addAction(tr("Clear tab color"));
        clearColorAct->setEnabled(!currentColor.isEmpty());
        connect(clearColorAct, &QAction::triggered, this, [this, sheetId] { clearSheetTabColor(sheetId); });
        menu.addSeparator();
        auto *hideAct = menu.addAction(tr("Hide sheet"));
        hideAct->setEnabled(visibleSheetCount() > 1);
        connect(hideAct, &QAction::triggered, this, [this, sheetId] { hideSheetById(sheetId); });
    }
    auto *unhideAct = menu.addAction(UiIcons::icon(QStringLiteral("eye")), tr("Unhide sheet…"));
    unhideAct->setEnabled(editable && hiddenSheetCount() > 0);
    connect(unhideAct, &QAction::triggered, this, &MainWindow::unhideSheetDialog);
    menu.addSeparator();
    menu.addAction(findChild<QAction *>("newViewAction"));
    menu.exec(m_tabs->mapToGlobal(pos));
}

void MainWindow::showLargeStructureProgress(const QString &phase) {
    if (m_cancelStructure->isHidden()) {
        m_cancelStructure->setEnabled(true);
        m_cancelStructure->show();
    }
    if (!m_cancelStructure->isEnabled()) return;
    const QHash<QString,QString> phases{
        {"queued",tr("Queued")},{"planning",tr("Planning")},{"staging_cells",tr("Preparing cells")},
        {"rewriting_references",tr("Updating formula references")},{"validating_cells",tr("Validating cells")},
        {"applying_cells",tr("Moving cells")},{"updating_metadata",tr("Updating workbook objects")},
        {"running_hooks",tr("Running handlers")},{"committing",tr("Saving changes")}};
    m_status->setText(tr("Large structural edit · %1").arg(phases.value(phase,tr("Working…"))));
}

void MainWindow::pollLargeStructure(const QString &operationId, int attempts) {
    if (m_pendingId!=operationId || m_unknown) return;
    const auto path=base()+"/operations/"+QString::fromLatin1(QUrl::toPercentEncoding(operationId))+"/status";
    m_client->request(path,{},[this,operationId,attempts](QJsonObject result,QString error) {
        if (m_pendingId!=operationId || m_unknown) return;
        if (error.isEmpty() && result["operation_id"].toString()==operationId) {
            if (result["status"]=="running") {
                showLargeStructureProgress(result["phase"].toString());
                QTimer::singleShot(250,this,[this,operationId]{pollLargeStructure(operationId);});
                return;
            }
            if (result["status"]=="completed") {
                finishOperation({},result["receipt"].toObject(),{});
                return;
            }
            const auto failure=result["error"].toObject();
            if (result["status"]=="failed" && RestClient::validReceipt(failure,operationId)
                && failure["outcome"]!="committed") {
                if(reviewViews(m_operation,failure))return;
                finishOperation({},failure,failure["message"].toString());
                return;
            }
        }
        if (attempts>1) {
            QTimer::singleShot(250,this,[this,operationId,attempts]{pollLargeStructure(operationId,attempts-1);});
            return;
        }
        finishOperation({}, {},error.isEmpty()?tr("The structural edit status has no valid receipt."):error);
    },false,5000);
}

void MainWindow::finishOperation(const QString &action, const QJsonObject &result, QString error) {
    const auto operationId=m_pendingId;
    const bool largeStructure=std::exchange(m_largeStructurePending,false);
    m_cancelStructure->hide();
    closeViewReview();
    const bool invalidAcknowledgement = error.isEmpty() && !RestClient::validReceipt(result, operationId, true);
    if (invalidAcknowledgement) error = "Invalid mutation acknowledgement; reconcile its operation ID";
    if (!error.isEmpty()) {
        m_model->clearPendingDisplay();
        m_enterNavigation={};
        const auto outcome = result["outcome"].toString();
        if (!invalidAcknowledgement && (outcome == "rolled_back" || outcome == "rejected")
            && RestClient::validReceipt(result,operationId)) {
            m_saveMode = 0;
            clearRecoveryRecord(); m_pendingId.clear(); m_unknown=false;
            const bool restoreDraft=m_draftSubmissionId==operationId && !m_recoveredDraft.isEmpty();
            if (restoreDraft) {
                m_draftSubmissionId.clear(); m_restoreDraft=true;
                if (result["code"]=="STALE_STATE") m_recoveredDraft["needs_review"]=true;
            }
            const bool stopped=m_options.url.isEmpty() && m_service.state()==QProcess::NotRunning;
            const auto rule=bindingRejection(result);
            m_viewToOpen.clear();m_wizardToOpen={};  // The message is beside what was refused.
            m_bindingRejection=restoreDraft?rule:QString();
            if (!rule.isEmpty() && m_ruleBanner) {
                m_ruleBanner->showBanner(
                    InlineBanner::Tone::Error,
                    QStringLiteral("rules"),
                    rule,
                    {
                        {QStringLiteral("inspect"), tr("Inspect Rule"), QStringLiteral("inspectRuleBannerButton")},
                        {QStringLiteral("dismiss"), tr("Dismiss"), QStringLiteral("dismissRuleBannerButton")},
                    });
            }
            const bool declined=result["declined"].toBool();
            setBusy(stopped, stopped ? "Service stopped • Edit rejected • Restart local service" : declined ? error : !rule.isEmpty() ? rule : outcome == "rolled_back" ? "Rolled back • No cells changed" : "Rejected • No cells changed");
            // Cancelling a prompt is an answer. It needs no entry in Issues.
            if (!declined) issue(rule.isEmpty()?error:rule);
            const bool outdated=keepViewFixes(result);
            validationReceipt(result);
            if (m_auditActive) m_auditTimer->start();
            if (largeStructure && result["code"]=="STALE_STATE")
                issue(tr("The workbook changed after review. Run the structural command again to review the current workbook."));
            // Without a service, the restart reads the workbook and restores the draft.
            if (result["code"]!="SERVICE_STOPPED" && (result["code"] == "STALE_STATE" || outdated || restoreDraft)) refresh();
        } else {
            m_unknown = true; stopCalculationStatusPolling(false); setBusy(true, "Outcome unknown • Reconcile before editing");
            preserveUnknownOperation();
            issue("Operation " + m_pendingId + ": " + error); reconcile();
        }
        emit operationReceipt(m_unknown?QJsonObject{{"operation_id",operationId},{"outcome","unknown"},{"message",error}}:result);
        emit operationFinished(false);
        return;
    }
    if (m_enterNavigation["operation_id"].toString()==operationId) m_enterNavigation["ready"]=true;
    if (m_draftSubmissionId==operationId) clearRecoveredDraft();
    clearRecoveryRecord(); m_pendingId.clear(); m_unknown = false; m_info["state"] = result["state"];
    if (m_ruleBanner) m_ruleBanner->clearBanner();
    if(action=="table_promote" || action=="table_create") {
        m_relational->selectTable(result["table"].toObject()["id"].toString());m_relationalAfterWrite=m_info["id"].toString();
        if(action=="table_promote")m_tablePromotionDraft={};
    }
    // A new source is ready to query. A changed one leaves the user where they are.
    if(action=="source_save" && !m_operation.contains("source")) {
        ViewDraft draft;draft.source=result["name"].toString();m_wizardToOpen=[this,draft]{openWizard(draft);};
    }
    reportReferenceWarnings(result);
    showViewNotice(result);
    validationReceipt(result);
    QString returnSheet;
    if (m_enterNavigation["ready"].toBool() && m_enterNavigation["workbook"] == m_info["id"]
        && !m_enterNavigation["sheet"].toString().isEmpty()
        && m_enterNavigation["sheet"].toString() != m_model->sheet()) {
        returnSheet = m_enterNavigation["sheet"].toString();
    }
    refresh(returnSheet); emit operationReceipt(result);emit operationFinished(true);
}

void MainWindow::insertChart() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || sheetCovered() || m_model->projected() || m_chartSuggesting)return;
    const auto range=selectedRange();if(range.isEmpty())return;
    const auto target=targetContext(range);
    QJsonObject request{{"expected_state",m_info["state"]},{"sheet",m_model->sheet()}};
    for(const char *key:{"r1","c1","r2","c2"})request[key]=range[key];
    m_chartSuggesting=true;updateChartActions();
    const auto generation=m_client->generation();
    m_client->request(base()+"/charts/suggest",request,[this,target,generation](QJsonObject result,QString error){
        if(generation!=m_client->generation())return;
        m_chartSuggesting=false;updateChartActions();
        // An answer for another workbook, sheet or state is dropped.
        if(!matchesTarget(target))return;
        if(m_busy || m_unknown || m_info["readonly"].toBool() || sheetCovered() || m_model->projected()){issue(tr("The chart was not inserted • Insert again"));return;}
        if(!error.isEmpty()){issue(error);return;}
        // One column to the right of the selection; the selection's own
        // top-left cell when that column does not exist or is hidden.
        const int r1=target["r1"].toInt(),c1=target["c1"].toInt(),c2=target["c2"].toInt();
        const int col=c2<m_model->columnCount() && !m_hiddenColumns.contains(c2)?c2+1:c1;
        auto operation=target;for(const char *key:{"r1","c1","r2","c2"})operation.remove(key);
        operation["action"]="chart_create";operation["spec"]=result["spec"];operation["anchor"]=QJsonObject{{"row",r1},{"col",col}};
        m_pendingChartSelect=submit(operation);
        if(!m_pendingChartSelect.isEmpty())m_chartInsertTarget=target;
    });
}

bool MainWindow::chartCatalogCurrent() const {
    return !m_chartCatalogStale && m_charts && !m_info.isEmpty()
        && m_charts->listedFor("/v1/workbooks/"+m_info["id"].toString(),m_model->sheet(),m_info["state"].toString());
}

QJsonObject MainWindow::panelChart(const QString &chartId) const {
    return chartCatalogCurrent()?m_charts->chart(chartId):QJsonObject();
}

void MainWindow::readChartSources() {
    if (m_info.isEmpty()) return;
    QJsonArray sheets;
    for (const auto &value : m_info.value("sheets").toArray()) {
        const auto obj = value.toObject();
        sheets.append(QJsonObject{{"id", obj.value("id")}, {"name", obj.value("name")}});
    }
    const QString workbook = m_info.value("id").toString();
    const QJsonValue state = m_info.value("state");
    const QString stateKey = workbook + QLatin1Char('\n') + state.toString();
    if (m_chartSourcesWorkbook != workbook) {
        m_chartSourcesWorkbook = workbook;
        m_chartTables = {};
        m_chartQueries = {};
        m_chartSourcesLoadedState.clear();
        m_chartSourcesPendingState.clear();
    }
    const bool dockVisible = m_chartPanel && m_chartDock && m_chartDock->isVisible();
    // A saved query's columns are read for one workbook state; another state forgets them.
    if (dockVisible && m_chartColumnsState != stateKey) {
        m_chartColumnsState = stateKey;
        m_chartPanel->queryColumnsObsolete();
    }
    // The panel's lists are refilled only when the chart dock is visible and
    // what they offer changed: the sheets at once when they changed, the tables
    // and queries when read. An ordinary edit's refresh refills nothing.
    auto give = [this](const QJsonArray &sheetsList) {
        if (!m_chartPanel || !m_chartDock || !m_chartDock->isVisible()) return;
        const auto views = m_sqlCatalog.value("views").toArray();
        if (sheetsList == m_chartGivenSheets && m_chartTables == m_chartGivenTables && m_chartQueries == m_chartGivenQueries && views == m_chartGivenViews) return;
        m_chartGivenSheets = sheetsList;
        m_chartGivenTables = m_chartTables;
        m_chartGivenQueries = m_chartQueries;
        m_chartGivenViews = views;
        m_chartPanel->setCatalog(sheetsList, m_chartTables, m_chartQueries, views);
    };
    if (dockVisible) {
        give(sheets);
    }
    if (m_chartSourcesLoadedState == stateKey || m_chartSourcesPendingState == stateKey) {
        return;
    }
    m_chartSourcesPendingState = stateKey;
    const int generation = ++m_chartSourcesGeneration;
    auto current = [this, generation, workbook, state] {
        return generation == m_chartSourcesGeneration
            && m_info.value("id").toString() == workbook
            && m_info.value("state") == state;
    };
    m_client->readFor(this, base() + "/tables", {{"expected_state", state}}, current,
        [this, current, sheets, state, stateKey, give](QJsonObject result, QString error) {
            if (m_chartSourcesPendingState == stateKey) {
                m_chartSourcesPendingState.clear();
            }
            if (!current() || !error.isEmpty() || result.value("state") != state) {
                if (current() && result["code"].isString() && result["code"]!="STALE_STATE")
                    issue(tr("The list of tables, sources and views could not be read. It is read again when the workbook changes or is refreshed. %1").arg(error));
                return;
            }
            m_chartSourcesLoadedState = stateKey;
            // A saved query's columns are read only when the panel asks for them.
            m_chartTables = result.value("tables").toArray();
            m_chartQueries = result.value("queries").toArray();
            m_sqlCatalog = result;
            if(m_wizard)m_wizard->setCatalog(result);
            publishViewUse();
            give(sheets);
            updateNavigatorSnapshot();
        });
}

void MainWindow::readQueryColumns(const QString &queryId) {
    if (!m_chartPanel || !m_chartDock || !m_chartDock->isVisible() || m_info.isEmpty()) return;
    const auto workbook = m_info.value("id").toString();
    const auto state = m_info.value("state");
    // Asked again while the same read is answered (the panel asks once per catalog it is given), it is read once.
    const auto key = workbook + '\n' + state.toString() + '\n' + queryId;
    if (m_queryReads.contains(key)) return;
    m_queryReads.insert(key);
    m_client->request(base() + "/queries/read", {{"query", queryId}, {"expected_state", state}},
        [this, workbook, state, queryId, key](QJsonObject result, QString error) {
            m_queryReads.remove(key);
            // An answer for another workbook or state is dropped and the panel may ask again.
            if (m_info.value("id").toString() != workbook || m_info.value("state") != state) {
                m_chartPanel->queryColumnsFailed(queryId);
                return;
            }
            // A failed read is reported; the columns are asked for again when next wanted.
            if (!error.isEmpty()) {
                issue(tr("The columns of a saved query could not be read: %1").arg(error));
                m_chartPanel->queryColumnsFailed(queryId);
                return;
            }
            if (result.value("state") != state) {
                m_chartPanel->queryColumnsFailed(queryId);
                return;
            }
            QStringList columns;
            for (const auto &column : result.value("query").toObject().value("shape").toArray()) {
                columns << column.toObject().value("name").toString();
            }
            m_chartPanel->setQueryColumns(queryId, columns);
        });
}

void MainWindow::showChartPanel() {
    m_chartDock->show();m_chartDock->raise();
}

void MainWindow::updateChartActions() {
    if(!m_insertChartAction)return;
    const bool sheet=!m_info.isEmpty() && !sheetCovered() && !m_model->projected();
    const bool readOnly = !m_info.isEmpty() && m_info.value("readonly").toBool();
    setEditingEnabled(m_insertChartAction,sheet && !m_busy && !m_unknown && !readOnly && !m_chartSuggesting);
    const bool charts=sheet && m_charts && !m_charts->overlays().isEmpty();
    setEditingEnabled(m_selectNextChartAction,charts);setEditingEnabled(m_selectPreviousChartAction,charts);
    // Charts are moved, resized, reordered and deleted only while the sheet
    // takes edits; they are still selected, and edited in the panel (locked).
    const bool editable=sheet && !m_busy && !m_unknown && !readOnly;
    if(m_charts){m_charts->setInteractive(editable);m_charts->setHeld(editable && !chartCatalogCurrent());}
    if(m_chartPanel)m_chartPanel->setLocked(!editable || !chartCatalogCurrent());
    if (m_commandBand) {
        const bool canQuickChart = editable && !m_chartSuggesting && !chartPickActive() && !m_externalPicking && !m_pickingReference;
        const bool hasSelectedChart = charts && m_charts && !m_charts->selectedChart().isEmpty();
        m_commandBand->setChartTypeControlsEnabled(canQuickChart && (!hasSelectedChart || chartCatalogCurrent()));
        QString activeType;
        if (hasSelectedChart) {
            const auto selectedObj = panelChart(m_charts->selectedChart());
            activeType = selectedObj.value("spec").toObject().value("type").toString();
        }
        m_commandBand->setActiveChartType(activeType);
    }
    if(!m_chartMenu)return;
    m_editChartAction->setEnabled(charts);
    for(auto *action:{m_chartToFrontAction,m_chartToBackAction,m_deleteChartAction})action->setEnabled(charts && editable);
}

void MainWindow::cancelPendingOperation(const QString &operation) {
    if(operation.isEmpty() || operation!=m_pendingId)return;
    const auto handle=m_info["id"].toString();
    m_client->request(base()+"/operations/"+QString::fromLatin1(QUrl::toPercentEncoding(operation))+"/cancel",{},[this,operation,handle](QJsonObject result,QString error){
        if(m_pendingId!=operation || m_info["id"].toString()!=handle)return;
        if(!error.isEmpty()){
            if(m_largeStructurePending && !m_unknown)m_cancelStructure->setEnabled(true);
            issue(error);return;
        }
        if(!result["cancel_requested"].toBool()) {
            // The request may have arrived before the service registered the
            // operation: ask again while that same operation is in flight.
            QTimer::singleShot(100,this,[this,operation,handle]{if(m_pendingId==operation && !m_unknown && m_info["id"].toString()==handle)cancelPendingOperation(operation);});
            return;
        }
        if(m_largeStructurePending && !m_unknown)m_status->setText(tr("Cancellation requested · Waiting for the edit receipt…"));
        issue(tr("Cancellation requested for %1. Wait for its final receipt.").arg(operation));
    });
}

void MainWindow::reconcile() {
    if (m_pendingId.isEmpty()) return;
    const auto operationId=m_pendingId;
    m_client->request(base()+"/operations/"+QString::fromLatin1(QUrl::toPercentEncoding(m_pendingId)), {}, [this,operationId](QJsonObject result, QString error) {
        if(m_pendingId!=operationId) return;
        if (!error.isEmpty()) {
            // A running background edit answers at once; ask again until its receipt exists.
            if (result["code"]=="OUTCOME_UNKNOWN" && result["running"].toBool()) {
                QTimer::singleShot(500,this,[this,operationId]{if(m_pendingId==operationId)reconcile();});
                return;
            }
            issue("Outcome remains unknown for " + m_pendingId + ". " + error); return;
        }
        if (!RestClient::validReceipt(result, m_pendingId)) { issue("Unrecognized operation receipt; editing remains stopped."); return; }
        if (m_draftSubmissionId==operationId) {
            if (result["outcome"]=="committed") clearRecoveredDraft();
            else { m_draftSubmissionId.clear(); m_restoreDraft=true; m_recoveredDraft["needs_review"]=true; }
        }
        clearRecoveryRecord(); m_pendingId.clear(); m_unknown = false;
        issue(result["outcome"]=="committed" ? "Reconciled committed operation without repeating Python handlers." : "Reconciled rollback without repeating Python handlers: "+result["message"].toString());
        closeViewReview();
        if (result["outcome"]!="committed") { m_keptFixes=std::exchange(m_chosenFixes,{}); showKeptFixes(); }
        reportReferenceWarnings(result);
        if (result["outcome"]=="committed") showViewNotice(result);
        validationReceipt(result);
        emit operationReceipt(result);
        refresh();
    }, false);
}

QString MainWindow::recoveryDirectory() const {
    return m_options.recoveryDirectory.isEmpty() ? QStandardPaths::writableLocation(QStandardPaths::AppDataLocation)+"/recovery" : m_options.recoveryDirectory;
}

bool MainWindow::preserveUnknownOperation() {
    if (m_pendingId.isEmpty()) return false;
    const auto dir=recoveryDirectory();
    if (!QDir().mkpath(dir)) { issue("Cannot create operation recovery directory: "+dir); return false; }
    if (m_recoveryRecord.isEmpty()) m_recoveryRecord=dir+"/operation-"+QUuid::createUuid().toString(QUuid::WithoutBraces)+".json";
    QSaveFile file(m_recoveryRecord);
    const auto data=QJsonDocument(QJsonObject{{"workbook_path",m_info["path"]},{"operation_id",m_pendingId},{"outcome","unknown"},{"editor_draft",m_recoveredDraft},{"table_draft",m_relational->retainedDraft()},{"query_draft",m_relational->queryDraft()},
        {"instructions","Reopen the workbook and look up this operation ID before retrying any mutation."}}).toJson();
    if (!file.open(QIODevice::WriteOnly)) { issue(file.errorString()); return false; }
    file.setPermissions(QFileDevice::ReadOwner|QFileDevice::WriteOwner);
    if (file.write(data)!=data.size() || !file.commit()) { issue(file.errorString()); return false; }
    return true;
}

bool MainWindow::preserveJobRecovery(const QJsonObject &workbook,const QString &job,const QJsonObject &status) {
    const auto dir=recoveryDirectory();
    if(!QDir().mkpath(dir)){issue("Cannot create job recovery directory: "+dir);return false;}
    if(m_jobRecoveryRecord.isEmpty())m_jobRecoveryRecord=dir+"/job-"+QUuid::createUuid().toString(QUuid::WithoutBraces)+".json";
    QSaveFile file(m_jobRecoveryRecord);
    const auto data=QJsonDocument(QJsonObject{{"workbook_path",workbook["path"]},{"workbook_id",workbook["workbook_id"]},{"handle",workbook["id"]},{"job_id",job},{"status",status},{"outcome","unknown"},{"instructions","Inspect this native file's retained job journal and native receipts before resuming. Closing did not confirm cancellation or handle release."}}).toJson();
    if(!file.open(QIODevice::WriteOnly)){issue(file.errorString());return false;}
    file.setPermissions(QFileDevice::ReadOwner|QFileDevice::WriteOwner);
    if(file.write(data)!=data.size() || !file.commit()){issue(file.errorString());return false;}
    return true;
}

void MainWindow::clearRecoveryRecord() {
    if (!m_recoveryRecord.isEmpty()) QFile::remove(m_recoveryRecord);
    m_recoveryRecord.clear();
}

void MainWindow::restartService() {
    if (!m_options.url.isEmpty()) { issue("Restart the independently running service separately; this window does not own it."); return; }
    if (m_service.state()!=QProcess::NotRunning) return;
    if (m_source->isModified()) {
        m_recoveredDraft=m_draftTarget; m_recoveredDraft["source"]=m_source->text(); m_recoveredDraft["needs_review"]=true;
        m_source->setModified(false);
    }
    if (!m_recoveredDraft.isEmpty()) { m_restoreDraft=true; m_recoveredDraft["needs_review"]=true; }
    m_restartPath=m_info["path"].toString();
    m_refreshing=false;
    setBusy(true,"Restarting local service…");
    startService();
}

void MainWindow::setBusy(bool busy, const QString &message) {
    busy=busy || !m_activeOperationJob.isEmpty() || m_largeStructureReview || m_mergeDiscardReview || m_viewReviewOpen || m_largeStructurePending;
    if(busy){finishReferencePick(false);hideFunctionHelper(true);clearFormulaPointSession(false);cancelExternalReferencePick();cancelFormatPainter();cancelChartPick();}
    m_busy = busy || m_releasing || m_largeClosing;
    if(m_busy){clearFindResults();++m_navigationGeneration;m_navigationExtending=false;}
    for(auto *action:m_navigationActions)action->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected());
    m_model->setBusy(m_busy); m_toolbar->setEnabled(!m_busy && !sheetCovered()); m_tabs->setEnabled(!m_busy); m_viewTabs->setEnabled(!m_busy);
    const bool hasBook = !m_info.isEmpty();
    const bool readOnly = hasBook && m_info.value("readonly").toBool();
    for (auto *action : m_sheetFileActions) {
        const bool exports = action->objectName()=="exportAction";
        // Export saves the rows of the view that is shown.
        setEditingEnabled(action, hasBook && (!readOnly || exports) && !m_busy && !m_unknown && (!sheetCovered() || (exports && !m_relationalActive)));
    }
    if (auto *action=findChild<QAction*>("conditionalFormatsAction"))
        action->setEnabled(hasBook && !m_busy && !m_unknown && !sheetCovered() && !m_model->projected());
    for (const auto *key : {"dataValidationAction", "circleInvalidDataAction", "clearValidationCirclesAction"}) {
        if (auto *action = findChild<QAction *>(key))
            action->setEnabled(hasBook && !m_busy && !m_unknown && !sheetCovered() && m_validationAvailable);
    }
    if (m_commandBand) {
        const bool canSave = !m_busy && !m_unknown && hasBook && !readOnly;
        const bool canSheetUndoRedo = canSave && !sheetCovered();
        m_commandBand->setQuickAccessEnabled(canSave, canSheetUndoRedo);
        m_commandBand->setSheetCommandsEnabled(!m_busy && !sheetCovered());
        m_commandBand->setRelationalCommandsEnabled(!m_busy && !m_unknown && hasBook);
        m_commandBand->setViewDocksGroupEnabled(!m_busy);
        m_commandBand->setWorkspaceModeSwitchEnabled(!m_busy && !m_unknown && hasBook);
    }
    const bool canSaveView = !m_busy && !m_unknown && hasBook && !readOnly && !m_info.value("repair").toBool();
    if (auto *action = findChild<QAction *>("newViewAction")) action->setEnabled(canSaveView);
    if (m_navigator) {
        m_navigator->setQuickActionsEnabled(
            !m_busy && !m_unknown && hasBook && !readOnly && !sheetCovered(),
            !m_busy && !m_unknown && hasBook,
            canSaveView);
    }
    if (auto *addBtn = findChild<QToolButton *>("addSheetTabButton")) {
        addBtn->setEnabled(!m_busy && !m_unknown && hasBook && !readOnly && !sheetCovered());
    }
    if (auto *act = findChild<QAction *>("showHiddenAllCommandAction")) {
        act->setEnabled(!m_busy && !m_unknown && hasBook && !sheetCovered() && (!m_hiddenRows.isEmpty() || !m_hiddenColumns.isEmpty()));
    }
    if (auto *act = findChild<QAction *>("relationshipsCommandAction")) {
        act->setEnabled(!m_busy && !m_unknown && hasBook);
    }
    if (auto *act = findChild<QAction *>("runMacroCommandAction")) {
        act->setEnabled(!m_busy && !m_unknown && hasBook);
    }
    if (auto *act = findChild<QAction *>("approveCodeCommandAction")) {
        act->setEnabled(!m_busy && !m_unknown && hasBook);
    }
    if(m_relational)m_relational->setLocked(m_busy || m_unknown);
    if(m_workspace)m_workspace->setLocked(m_busy || m_unknown,m_unknown);
    if(m_commentsPanel)m_commentsPanel->setBusy(m_busy || m_unknown || sheetCovered() || m_formulaCrossSheet || m_externalPicking || chartPickActive());
    if(m_workspace)updateNameControls();
    if(m_freezePanesAction)m_freezePanesAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected());
    if(m_unfreezePanesAction)m_unfreezePanesAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && (m_frozenRows>0 || m_frozenColumns>0));
    if(m_freezeColumnAction)m_freezeColumnAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected() && !m_hiddenColumns.contains(0));
    if(m_freezeAction) m_freezeAction->setEnabled(!m_busy && !m_unknown && !m_info.isEmpty() && !m_model->projected() && !m_hiddenRows.contains(0));
    syncSource();
    if (!message.isEmpty()) m_status->setText(m_releasing ? "Closing workbook…" : message);
    updateCommandBandInfo();
    updateStatusPillTone();
    updateSheetTabActions();
    queueSummary();updateListSummary();updateChartActions();updateTableActions();updateAttachmentActions();
}

void MainWindow::issue(const QString &message) {
    m_issues->appendPlainText(message);
    if (auto *dock = qobject_cast<QDockWidget *>(m_issues->parentWidget())) dock->show();
}

void MainWindow::syncSource() {
    ensureVisibleCurrent();
    const bool addressDraft=m_address->hasFocus() && m_address->isModified();
    auto index = m_grid->currentIndex();
    m_grid->setAccessibleDescription(index.isValid()?m_model->data(index,Qt::AccessibleTextRole).toString():tr("No current cell"));
    if (activeCellEditor()) {
        return;
    }
    if (m_formulaCrossSheet) {
        m_source->setEnabled(!m_busy && !m_info["readonly"].toBool());
        if (!addressDraft && m_formulaOriginRow >= 1 && m_formulaOriginCol >= 1) {
            const QString cellAddr = SheetModel::columnName(m_formulaOriginCol) + QString::number(m_formulaOriginRow);
            if (m_formulaOriginSheet != m_model->sheet()) {
                const QString originName = sheetNameForId(m_formulaOriginSheet);
                m_address->setText(originName.isEmpty() ? cellAddr : (originName + QStringLiteral("!") + cellAddr));
            } else {
                m_address->setText(cellAddr);
            }
        }
        return;
    }
    if (!index.isValid()) {
        m_source->clear(); m_source->setModified(false); m_source->setEnabled(false); m_draftTarget={};
        if(!addressDraft){m_address->clear();m_address->setModified(false);}
        return;
    }
    const auto owner = m_model->fixedArray(index);
    const bool wholeArray = owner.isValid() && owner == fixedArraySelection();
    if (wholeArray) index = m_model->index(owner.top()-1, owner.left()-1);
    if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source))line->setFormulaAllowed(m_model->cell(index)["input_kind"].toString()!="text");
    m_model->ensureSource(index);
    const bool ready=m_model->sourceReady(index);
    m_source->setEnabled(!m_busy && !m_info["readonly"].toBool() && ready
                         && (!owner.isValid() || wholeArray || m_source->isModified()));
    if(!addressDraft) m_address->setText(addressText(index));
    if (!m_source->isModified()) {
        if (!ready) { m_source->clear(); m_source->setModified(false); m_draftTarget={}; m_source->setPlaceholderText("Loading cell input…"); return; }
        m_source->setPlaceholderText(owner.isValid()
            ? tr("Fixed array %1 · Use Edit → Select fixed array").arg(SheetModel::fixedArrayAddress(owner))
            : tr("Value or formula"));
        m_source->setText(m_model->cell(index)["source"].toString()); m_source->setModified(false);
        m_draftTarget = {{"workbook", m_info["id"]}, {"sheet", m_model->sheet()}, {"state", m_info["state"]},
                         {"row", m_model->sourceRow(index.row())+1}, {"col", index.column()+1}, {"input_kind",m_model->cell(index)["input_kind"]}};
        if (wholeArray) m_draftTarget["fixed_array"] = QJsonArray{owner.bottom(), owner.right()};
    }
    if (m_source->isModified() && m_draftTarget["sheet"].toString()!=m_model->sheet()) {
        if(!addressDraft) m_address->setText(SheetModel::columnName(m_draftTarget["col"].toInt())+QString::number(m_draftTarget["row"].toInt()));
        m_status->setText("Draft target unavailable • Copy the retained input or press Escape to discard it");
        return;
    }
    auto cell = m_model->cell(index);
    if (!m_largeStructurePending && cell.contains("error")) {
        if (cell["kind"].toString() == QLatin1String("error")) {
            m_status->setText(tr("Error value %1").arg(cell["source"].toString()));
        } else {
            m_status->setText(cell["display"].toString() + " • " + cell["error"].toString() + " • Input retained");
        }
    }
    updateTableActions();
}

QJsonObject MainWindow::enterDestination(const QModelIndex &index, int direction, bool horizontal) const {
    if (!index.isValid()) return {};
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto nextCell = m_sheetGeometry.stepCell(
            index.row() + 1, index.column() + 1,
            horizontal ? 0 : direction, horizontal ? direction : 0,
            m_model->rowCount(), m_model->columnCount(), &m_presentation);
        return {{"workbook", m_info.value("id")}, {"sheet", m_model->sheet()},
                {"row", nextCell.first}, {"col", nextCell.second}};
    }
    const auto next=m_model->index(index.row()+(horizontal?0:direction),index.column()+(horizontal?direction:0));
    if (!next.isValid()) return {};
    return {{"workbook",m_info.value("id")},{"sheet",m_model->sheet()},
            {"row",m_model->sourceRow(next.row())+1},{"col",next.column()+1}};
}

void MainWindow::applyEnterNavigation() {
    if (!m_enterNavigation["ready"].toBool()) return;
    const auto target=m_enterNavigation; m_enterNavigation={};
    if (target["workbook"]!=m_info["id"] || target["sheet"].toString()!=m_model->sheet() || m_source->isModified()) return;
    const auto next=m_model->index(m_model->viewRow(target["row"].toInt()-1),target["col"].toInt()-1);
    if (next.isValid()) { m_grid->setCurrentIndex(next); m_frozenTop->focusCurrent(); syncSource(); }
}

void MainWindow::submitDraft(bool advance, int direction, bool asArray) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    const bool crossSheet = m_formulaCrossSheet && m_draftTarget["sheet"].toString() == m_formulaOriginSheet;
    if ((!crossSheet && !m_grid->currentIndex().isValid()) || m_draftTarget["row"].toInt()<1 || m_draftTarget["col"].toInt()<1) {
        issue("Select a cell with a loaded input before editing."); return;
    }
    if (m_draftTarget["workbook"] != m_info["id"]
        || (!crossSheet && m_draftTarget["sheet"].toString() != m_model->sheet())
        || m_draftTarget["state"] != m_info["state"]) {
        issue("The draft target changed. Copy the draft text or press Escape, then review the current cell before submitting."); return;
    }
    const auto draft=m_draftTarget;
    const auto source=m_source->text();
    QJsonObject destination;
    if (crossSheet) {
        const int targetRow = advance ? qBound(1, draft["row"].toInt() + direction, 1048576) : draft["row"].toInt();
        destination = {{"workbook", draft["workbook"]}, {"sheet", draft["sheet"]},
                       {"row", targetRow}, {"col", draft["col"]}};
    } else if (advance) {
        destination = enterDestination(m_grid->currentIndex(), direction);
    }
    if (m_draftNeedsReview) {
        const auto target=m_model->index(m_draftTarget["row"].toInt()-1,m_draftTarget["col"].toInt()-1);
        if (!m_model->sourceReady(target)) { m_model->ensureSource(target); issue("Wait for the reopened cell input before reviewing the draft."); return; }
        const auto current=m_model->cell(target)["source"].toString();
        const auto answer=QMessageBox::question(this,tr("Review recovered draft"),
            tr("The workbook was reopened. Current input at %1%2:\n%3\n\nApply the recovered draft to this cell?\n%4")
                .arg(SheetModel::columnName(target.column()+1)).arg(target.row()+1).arg(current.left(256),m_source->text().left(256)),
            QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel);
        if (answer!=QMessageBox::Yes) return;
        if (m_draftTarget!=draft || m_source->text()!=source || draft["workbook"]!=m_info["id"]
            || draft["sheet"].toString()!=m_model->sheet() || draft["state"]!=m_info["state"]) {
            issue("Reviewed draft inputs changed. Review the current target again before applying it."); return;
        }
        m_draftNeedsReview=false;
    }
    auto restoreOrigin = [&] {
        if (!crossSheet || draft["sheet"].toString() == m_model->sheet()) return;
        const QString originSheet = draft["sheet"].toString();
        for (int i = 0; i < m_tabs->count(); ++i) {
            if (m_tabs->tabData(i).toString() == originSheet) {
                QSignalBlocker block(m_tabs);
                m_tabs->setCurrentIndex(i);
                break;
            }
        }
        m_model->bind(m_info["id"].toString(), originSheet, m_info["state"].toString(), m_info["readonly"].toBool());
        restoreViewState();
        fetchSheetGeometry();
        updateSheetTabActions();
        syncCommentsPanel(true);
    };
    const auto current = m_grid->currentIndex();
    const auto recorded = draft.value("fixed_array").toArray();
    if (asArray || !recorded.isEmpty()) {
        const QPoint target(draft["col"].toInt(), draft["row"].toInt());
        const bool existingDraft = recorded.size() == 2;
        const auto bounds = existingDraft
            ? QRect(target, QPoint(recorded[1].toInt(), recorded[0].toInt()))
            : fixedArraySelection();
        const auto anchor = m_model->index(bounds.top()-1, bounds.left()-1);
        const auto owner = m_model->fixedArray(current);
        if (!bounds.isValid() || (!existingDraft && (crossSheet || !bounds.contains(target)
            || !bounds.contains(current.column()+1, current.row()+1)
            || !m_model->sourceReady(anchor) || (owner.isValid() && bounds != owner)))) {
            issue(tr("Select a visible rectangle of up to 65,536 cells on the source sheet. "
                     "For an existing array use Edit → Select fixed array."));
            return;
        }
        if (!source.startsWith('=')) {
            issue(tr("Enter a formula starting with =. Use Clear contents to remove a fixed array."));
            return;
        }
        auto command = fixedArrayCommand(bounds, "fixed_array_set", tr("Set fixed array"));
        command["formula"] = source;
        command["sheet"] = draft["sheet"];
        command["workbook"] = draft["workbook"];
        command["expected_state"] = draft["state"];
        clearFormulaPointSession(true);
        m_recoveredDraft = draft;
        m_recoveredDraft["row"] = bounds.top();
        m_recoveredDraft["col"] = bounds.left();
        m_recoveredDraft["fixed_array"] = QJsonArray{bounds.bottom(), bounds.right()};
        m_recoveredDraft["source"] = source;
        m_recoveredDraft["needs_review"] = false;
        m_source->setModified(false);
        restoreOrigin();
        m_draftSubmissionId = submit(command);
        m_frozenTop->focusCurrent();
        return;
    }
    clearFormulaPointSession(true);
    m_recoveredDraft=m_draftTarget; m_recoveredDraft["source"]=m_source->text(); m_recoveredDraft["needs_review"]=false;
    int targetRow1 = draft["row"].toInt(), targetCol1 = draft["col"].toInt();
    const bool sameSheet = (draft["sheet"].toString() == m_model->sheet());
    if (sameSheet && !m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(targetRow1, targetCol1);
        targetRow1 = anchor.first;
        targetCol1 = anchor.second;
    }
    auto cell = QJsonObject{{"row",targetRow1},{"col",targetCol1}};
    const auto index=sameSheet ? m_model->index(m_model->viewRow(targetRow1-1),targetCol1-1) : QModelIndex{};
    const auto original=sameSheet ? m_model->cell(index) : QJsonObject{};
    const auto inputKind=draft["input_kind"].toString("auto");
    const bool sameSource=sameSheet && m_model->sourceReady(index) && source==original["source"].toString();
    const bool hasRichText = sameSheet && original.contains(QStringLiteral("rich_text"))
        && !original.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty();
    if (hasRichText && !sameSource) {
        if (!confirmRichTextEdit(targetRow1, targetCol1)) {
            m_source->setModified(false);
            clearRecoveredDraft();
            syncSource();
            m_frozenTop->focusCurrent();
            return;
        }
        if (m_busy || m_unknown || draft["workbook"] != m_info["id"]
            || draft["sheet"].toString() != m_model->sheet()
            || draft["state"] != m_info["state"]) {
            issue(tr("Edit target changed while confirming rich-text edit."));
            m_source->setModified(false);
            clearRecoveredDraft();
            syncSource();
            return;
        }
    }
    if (inputKind=="unmaintained") {
        cell["source"]=source; cell["kind"]=QString("auto"); // Re-entering clears the unmaintained state.
    } else if (!sameSource || inputKind!=original["input_kind"].toString("auto")) {
        cell["source"]=source; cell["kind"]=sameSource || QStringList{"text","date","time","datetime"}.contains(inputKind)?inputKind:QString("auto");
    }
    m_source->setModified(false);
    restoreOrigin();
    submit({{"action","edit"},{"label","Edit cell"},{"cells",QJsonArray{cell}},
            {"workbook",draft["workbook"]},{"sheet",draft["sheet"]},{"expected_state",draft["state"]}});
    if (!m_pendingId.isEmpty()) {
        m_draftSubmissionId=m_pendingId;
        if (!destination.isEmpty()) { m_enterNavigation=destination; m_enterNavigation["operation_id"]=m_pendingId; }
    }
    m_frozenTop->focusCurrent();
}

bool MainWindow::resolveDraft() {
    if(m_pickingReference)finishReferencePick(false);
    clearFormulaPointSession(false);
    if (!m_source->isModified() && !m_formulaCrossSheet) return true;
    const auto answer = QMessageBox::question(this,tr("Resolve editor draft"),
        tr("Save or discard the draft for %1%2 before changing its target?")
            .arg(SheetModel::columnName(m_draftTarget["col"].toInt())).arg(m_draftTarget["row"].toInt()),
        QMessageBox::Save | QMessageBox::Discard | QMessageBox::Cancel, QMessageBox::Cancel);
    if (answer == QMessageBox::Discard) { m_source->setModified(false); clearRecoveredDraft(); clearFormulaPointSession(true); return true; }
    if (answer == QMessageBox::Save) submitDraft();
    return false;
}

void MainWindow::clearRecoveredDraft() {
    m_recoveredDraft={}; m_restoreDraft=false; m_draftNeedsReview=false; m_draftSubmissionId.clear();
}

void MainWindow::captureGridDraft(bool needsReview, bool force) {
    if (!m_pendingId.isEmpty() || m_source->isModified()) return;
    auto *delegate=dynamic_cast<CellDelegate *>(m_grid->itemDelegate());
    auto draft=delegate?delegate->takeDraft(force):QJsonObject{};
    for(auto *pane:m_frozenTop->views())if(draft.isEmpty())if(auto *paneDelegate=dynamic_cast<CellDelegate *>(pane->itemDelegate()))draft=paneDelegate->takeDraft(force);
    if (draft.isEmpty()) return;
    m_draftTarget={{"workbook",m_info["id"]},{"sheet",m_model->sheet()},{"state",m_info["state"]},
                   {"row",m_model->sourceRow(draft["view_row"].toInt())+1},{"col",draft["col"]},{"input_kind",draft["input_kind"]}};
    m_recoveredDraft=m_draftTarget; m_recoveredDraft["source"]=draft["source"]; m_recoveredDraft["needs_review"]=needsReview;
    m_source->setText(draft["source"].toString()); m_source->setModified(true);
    m_draftNeedsReview=needsReview;
}

void MainWindow::restoreRecoveredDraft() {
    m_restoreDraft=false;const auto rule=std::exchange(m_bindingRejection,QString());
    const auto sheet=m_recoveredDraft["sheet"].toString();
    auto retainUnavailable=[this,sheet] {
        m_draftTarget={{"workbook",m_info["id"]},{"sheet",sheet},{"state",m_info["state"]},
                       {"row",m_recoveredDraft["row"]},{"col",m_recoveredDraft["col"]},{"input_kind",m_recoveredDraft["input_kind"]}};
        m_source->setText(m_recoveredDraft["source"].toString()); m_source->setModified(true);
        m_draftNeedsReview=true;
        m_status->setText("Draft target unavailable • Copy the retained input or press Escape to discard it");
    };
    if (sheet!=m_model->sheet()) {
        retainUnavailable();
        issue("The original draft sheet is unavailable. Copy this retained draft before discarding it:\n"+m_recoveredDraft["source"].toString());
        return;
    }
    const auto target=m_model->index(m_recoveredDraft["row"].toInt()-1,m_recoveredDraft["col"].toInt()-1);
    if (!target.isValid()) { retainUnavailable(); issue("The recovered draft target is unavailable; the draft remains retained."); return; }
    if(m_presentation.isRowHidden(target.row()) || m_presentation.isColumnHidden(target.column())) {
        m_presentation.unhideRow(target.row()); m_presentation.unhideColumn(target.column());
        syncPresentationMirrors();
        applyVisibility(); saveViewState(); scheduleNativePresentationCommit();
        issue("Shown the recovered draft's original row and column for review.");
    }
    const auto extent = m_recoveredDraft.value("fixed_array").toArray();
    {
        QSignalBlocker blocker(m_grid->selectionModel()); m_grid->setCurrentIndex(target); m_grid->scrollTo(target);
        if (extent.size() == 2) {
            const auto end = m_model->index(extent[0].toInt()-1, extent[1].toInt()-1);
            if (end.isValid()) m_grid->selectionModel()->select(QItemSelection(target, end), QItemSelectionModel::ClearAndSelect);
        }
    }
    syncSource();
    m_draftTarget={{"workbook",m_info["id"]},{"sheet",sheet},{"state",m_info["state"]},{"row",target.row()+1},{"col",target.column()+1},
                   {"input_kind",m_recoveredDraft["input_kind"]}};
    if (!extent.isEmpty()) m_draftTarget["fixed_array"] = extent;
    m_source->setText(m_recoveredDraft["source"].toString()); m_source->setModified(true);
    m_draftNeedsReview=m_recoveredDraft["needs_review"].toBool();
    m_status->setText(m_draftNeedsReview ? "Recovered draft • Review against reopened input before applying" : !rule.isEmpty() ? rule : "Rejected edit • Draft restored for correction");
}

bool MainWindow::isRecoveryPath(QString path) {
    return QDir::fromNativeSeparators(path).replace('\\','/').contains("/recovery/");
}

void MainWindow::changeSheet(int index) {
    if (m_busy || index < 0 || m_info.isEmpty()) return;
    if (m_viewTab) showViewTab(nullptr);
    const QString targetSheetId = m_tabs->tabData(index).toString();
    if (targetSheetId == m_model->sheet()) return;
    if (canSwitchSheetForFormula()) {
        if (activeCellEditor()) {
            handoffCellEditorToSource(true);
        }
        if (!m_formulaCrossSheet) {
            m_formulaOriginSheet = m_draftTarget["sheet"].toString();
            if (m_formulaOriginSheet.isEmpty()) m_formulaOriginSheet = m_model->sheet();
            m_formulaOriginRow = m_draftTarget["row"].toInt();
            m_formulaOriginCol = m_draftTarget["col"].toInt();
            if (m_formulaOriginRow < 1 || m_formulaOriginCol < 1) {
                const auto cur = m_grid->currentIndex();
                m_formulaOriginRow = cur.isValid() ? m_model->sourceRow(cur.row()) + 1 : 1;
                m_formulaOriginCol = cur.isValid() ? cur.column() + 1 : 1;
                m_draftTarget = {
                    {"workbook", m_info["id"]},
                    {"sheet", m_formulaOriginSheet},
                    {"state", m_info["state"]},
                    {"row", m_formulaOriginRow},
                    {"col", m_formulaOriginCol},
                    {"input_kind", m_model->cell(cur)["input_kind"].toString("auto")},
                };
            }
            m_formulaCrossSheet = true;
        }
        m_listSpec = {};
        {
            QScopedValueRollback<bool> switchingFormula(m_switchingFormulaSheet, true);
            QScopedValueRollback<bool> switching(m_changingSheet, true);
            m_model->bind(m_info["id"].toString(), targetSheetId, m_info["state"].toString(), m_info["readonly"].toBool());
            restoreViewState();
            fetchSheetGeometry();
            updateSheetTabActions();
        }
        {
            QSignalBlocker block(m_grid->selectionModel());
            m_grid->setCurrentIndex(m_model->index(0, 0));
        }
        const bool helperHadFocus = m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasActiveParameterTarget();
        QPointer<QLineEdit> savedHelperParam = helperHadFocus ? m_functionHelper->focusedParameterEdit() : nullptr;
        syncSource();
        m_source->setEnabled(!m_busy && !m_info["readonly"].toBool());
        m_sourceFormulaEditing = true;
        if (savedHelperParam) {
            repositionFunctionHelper();
            savedHelperParam->setFocus(Qt::OtherFocusReason);
        } else {
            m_source->setFocus(Qt::OtherFocusReason);
            repositionFunctionHelper();
        }
        const QString originName = sheetNameForId(m_formulaOriginSheet);
        const QString originAddr = (originName.isEmpty() ? QString() : originName + QStringLiteral("!"))
            + SheetModel::columnName(m_formulaOriginCol) + QString::number(m_formulaOriginRow);
        m_status->setText(tr("Pointing reference for %1 • Click or drag cells • Enter to apply, Esc to cancel").arg(originAddr));
        updateFormulaReferences();
        updateLivePointVisuals();
        updateChartPassThrough();
        updateNavigatorSnapshot();
        return;
    }
    captureGridDraft(false);
    if (!resolveDraft()) {
        QSignalBlocker blocker(m_tabs);
        for (int i=0; i<m_tabs->count(); ++i) if (m_tabs->tabData(i).toString()==m_model->sheet()) m_tabs->setCurrentIndex(i);
        return;
    }
    m_listSpec = {};
    {
        // A sheet switch keeps external picking armed on the new sheet.
        QScopedValueRollback switching(m_changingSheet,true);
        m_model->bind(m_info["id"].toString(), m_tabs->tabData(index).toString(), m_info["state"].toString(), m_info["readonly"].toBool());
        restoreViewState();
        fetchSheetGeometry();
        updateSheetTabActions();
    }
    m_grid->setCurrentIndex(m_model->index(0, 0)); syncSource();
    syncCommentsPanel(true);
    updateNavigatorSnapshot();
}

bool MainWindow::canChangeStructure() {
    if(!m_hiddenRows.isEmpty() || !m_hiddenColumns.isEmpty()) {issue("Show hidden rows and columns before structural edits."); return false;}
    if (m_model->projected()) { issue("Clear the list view before changing rows or columns."); return false; }
    if (m_grid->selectionModel()->selection().size()!=1) { issue("Select one contiguous range of rows or columns."); return false; }
    return true;
}

void MainWindow::changeStructure(bool columns, bool remove) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    if (!canChangeStructure()) return;
    const auto range=m_grid->selectionModel()->selection().first();
    const int start=(columns?range.left():range.top())+1;
    const int count=columns?range.width():range.height();
    auto command=targetContext({{"action",QString(columns?"columns_":"rows_")+(remove?"delete":"insert")},
                                {"start",start},{"count",count}});
    // Capture context before both draft resolution and the confirmation dialog.
    captureGridDraft(false);
    if (!resolveDraft()) return;
    if (QMessageBox::question(this,remove?tr("Delete rows or columns"):tr("Insert rows or columns"),
        tr("%1 %2 %3 starting at %4? This changes whole rows or columns and updates formula references across the workbook. %5 Deleted references become #REF!. Required handlers and unsupported formulas can reject the entire operation.")
            .arg(remove?tr("Delete"):tr("Insert")).arg(count).arg(columns?tr("columns"):tr("rows")).arg(start).arg(undoNote()),
        QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel)!=QMessageBox::Yes) return;
    submit(command);
}

void MainWindow::changeSelectedStructure(bool remove) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    if (!canChangeStructure()) return;
    QString axis;
    if (selectedWholeAxis(&axis,nullptr)) { changeStructure(axis==QLatin1String("column"),remove); return; }
    const auto target=targetContext();const auto selection=m_grid->selectionModel()->selection();
    QMessageBox choice(QMessageBox::Question,remove?tr("Delete rows or columns"):tr("Insert rows or columns"),
        remove?tr("Delete the entire rows or the entire columns of the selection?"):tr("Insert entire rows or entire columns at the selection?"),QMessageBox::Cancel,this);
    choice.setObjectName("rowsOrColumnsDialog");choice.setOption(QMessageBox::Option::DontUseNativeDialog);
    auto *rows=choice.addButton(tr("Entire &rows"),QMessageBox::AcceptRole);rows->setObjectName("entireRowsButton");
    auto *columns=choice.addButton(tr("Entire &columns"),QMessageBox::AcceptRole);columns->setObjectName("entireColumnsButton");
    choice.setDefaultButton(rows);choice.exec();
    if (choice.clickedButton()!=rows && choice.clickedButton()!=columns) return;
    if (!matchesTarget(target) || m_grid->selectionModel()->selection()!=selection) { issue(tr("The selection changed. Select the rows or columns again.")); return; }
    changeStructure(choice.clickedButton()==columns,remove);
}

// A rejection by a rule names the rule from the error's binding object, never
// from its message; empty for any other rejection.
QString MainWindow::bindingRejection(const QJsonObject &result) {
    const auto code=result["code"].toString();const auto binding=result["binding"].toObject();
    if(!(code=="BINDING_FAILED" || code=="BINDING_TIMEOUT" || code=="BINDING_NOT_APPROVED" || code=="BINDING_UNAVAILABLE") || !binding["module"].isString() || !binding["function"].isString())return {};
    const auto rule=binding["module"].toString()+QLatin1Char('.')+binding["function"].toString();
    QString reason;
    if(code=="BINDING_NOT_APPROVED")reason=tr("its code is not approved");
    else if(code=="BINDING_UNAVAILABLE")reason=tr("its code could not be loaded");
    else {
        reason=result["message"].toString();const auto prefix=QStringLiteral("Binding %1: ").arg(rule);
        if(reason.startsWith(prefix))reason=reason.mid(prefix.size());
    }
    return tr("Rejected by %1: %2 · nothing stored").arg(rule,reason);
}

void MainWindow::reportReferenceWarnings(const QJsonObject &receipt) {
    QStringList chartsLeftOut;for(const auto &value:receipt["charts_left_out"].toArray())chartsLeftOut.append(value.toString().simplified().left(64));
    if(!chartsLeftOut.isEmpty())issue(tr("Charts left out because a workbook holds at most 64 charts: %1").arg(chartsLeftOut.join(", ")));
    for(const auto &value:receipt["binding_notices"].toArray()) {
        const auto notice=value.toObject();const auto reason=notice["reason"].toString();
        issue(tr("Rule skipped: %1 (%2)").arg(notice["function"].toString(),PythonWorkspace::skippedReason(reason)));
    }
    QStringList rules;for(const auto &value:receipt["broken_bindings"].toArray())rules.append(value.toString());
    if(!rules.isEmpty())issue(tr("Rules that no longer cover any cells: %1").arg(rules.join(", ")));
    QStringList broken;for(const auto &value:receipt["broken_names"].toArray())broken.append(value.toString());
    if(!broken.isEmpty())issue(tr("Names that no longer refer to any cells: %1").arg(broken.join(", ")));
    QStringList tables;
    for (const auto &value : receipt["broken_table_formulas"].toArray()) tables.append(value.toString());
    if (!tables.isEmpty()) issue(tr("New #REF! errors in column or totals formulas for %1").arg(tables.join(", ")));
    if (receipt["reference_warnings"].toInt()<=0) return;
    QStringList locations;
    for (const auto &value:receipt["reference_issues"].toArray()) {
        const auto cell=value.toObject();
        locations.append(cell["sheet"].toString()+"!"+SheetModel::columnName(cell["col"].toInt())+QString::number(cell["row"].toInt()));
    }
    issue(tr("Structure change committed: %1 reference expressions became #REF!. Affected formulas (first 100): %2")
        .arg(receipt["reference_warnings"].toInt()).arg(locations.join(", ")));
}

QJsonObject MainWindow::selectedRange() const {
    QJsonObject range;
    const auto problem=selectionProblem(&range);
    if(!problem.isEmpty())const_cast<MainWindow *>(this)->issue(problem);
    return range;
}

bool MainWindow::selectedWholeAxis(QString *axis, QJsonArray *ranges, QString *label) const {
    if (m_model->projected() || !m_grid || !m_grid->selectionModel()) return false;
    const auto selection = m_grid->selectionModel()->selection();
    if (selection.isEmpty()) return false;
    const int totalRows = m_model->rowCount();
    const int totalCols = m_model->columnCount();
    if (totalRows <= 0 || totalCols <= 0) return false;
    bool allWholeRows = true;
    bool allWholeCols = true;
    for (const auto &r : selection) {
        if (r.left() != 0 || r.right() != totalCols - 1) allWholeRows = false;
        if (r.top() != 0 || r.bottom() != totalRows - 1) allWholeCols = false;
    }
    if (allWholeRows == allWholeCols) return false; // neither, or entire sheet
    QJsonArray out;
    QStringList parts;
    if (allWholeRows) {
        for (const auto &r : selection) {
            out.append(QJsonArray{r.top() + 1, r.bottom() + 1});
            parts.append(r.top() == r.bottom()
                ? QString::number(r.top() + 1)
                : QString("%1:%2").arg(r.top() + 1).arg(r.bottom() + 1));
        }
        if (axis) *axis = QStringLiteral("row");
        if (ranges) *ranges = out;
        if (label) *label = (selection.size() == 1 && selection.first().top() == selection.first().bottom())
            ? tr("Row %1").arg(parts.first()) : tr("Rows %1").arg(parts.join(QStringLiteral(", ")));
        return true;
    }
    for (const auto &r : selection) {
        out.append(QJsonArray{r.left() + 1, r.right() + 1});
        parts.append(r.left() == r.right()
            ? SheetModel::columnName(r.left() + 1)
            : QString("%1:%2").arg(SheetModel::columnName(r.left() + 1), SheetModel::columnName(r.right() + 1)));
    }
    if (axis) *axis = QStringLiteral("column");
    if (ranges) *ranges = out;
    if (label) *label = (selection.size() == 1 && selection.first().left() == selection.first().right())
        ? tr("Column %1").arg(parts.first()) : tr("Columns %1").arg(parts.join(QStringLiteral(", ")));
    return true;
}

QString MainWindow::selectionProblem(QJsonObject *result) const {
    *result={};
    if (m_model->projected()) return "Clear the list view before range operations. Single-cell edits target the original source row.";
    auto ranges = m_grid->selectionModel()->selection();
    if (ranges.isEmpty()) return {};
    const auto &range = ranges.first();
    if(intersectsHidden(range.top()+1,range.left()+1,range.bottom()+1,range.right()+1))return "Show hidden rows and columns in this rectangle before range operations.";
    if (qint64(range.height())*range.width() > 10000) return "Selection exceeds the 10,000-cell ordinary operation limit.";
    *result={{"r1", range.top()+1}, {"c1", range.left()+1}, {"r2", range.bottom()+1}, {"c2", range.right()+1}};
    return {};
}

QJsonObject MainWindow::targetContext(QJsonObject arguments) const {
    arguments["workbook"]=m_info["id"]; arguments["sheet"]=m_model->sheet(); arguments["expected_state"]=m_info["state"];
    return arguments;
}

bool MainWindow::matchesTarget(const QJsonObject &target) const {
    return target["workbook"]==m_info["id"] && target["sheet"].toString()==m_model->sheet()
        && target["expected_state"]==m_info["state"];
}

void MainWindow::clearCells(const QString &mode) {
    if(m_busy || m_unknown || m_info.isEmpty()) return;
    if(m_info["readonly"].toBool()) {issue("Workbook is read-only. Clearing is unavailable.");return;}
    if(!QStringList{"contents","formats","all"}.contains(mode)) {issue("Unknown clear action.");return;}
    const auto owner = m_model->fixedArray(m_grid->currentIndex());
    if (mode != "formats" && owner.isValid()) {
        if (mode != "contents" || fixedArraySelection() != owner) {
            issue(tr("Use Edit → Select fixed array, then Clear contents to remove the complete array."));
            return;
        }
        submit(fixedArrayCommand(owner, "fixed_array_delete", tr("Clear fixed array")));
        return;
    }
    if(mode=="formats") {
        QString axis; QJsonArray axisRanges;
        if (selectedWholeAxis(&axis, &axisRanges)) {
            auto command = targetContext();
            command["action"] = "sheet_styles_set";
            command["axis"] = axis;
            command["ranges"] = axisRanges;
            command["style"] = QJsonObject{};
            command["replace_style"] = true;
            command["label"] = axis == "row" ? tr("Clear row formatting") : tr("Clear column formatting");
            submit(command);
            return;
        }
    }
    const auto range=selectedRange(); if(range.isEmpty()) return;
    auto command=targetContext(range); QJsonArray cells;
    for(int row=range["r1"].toInt();row<=range["r2"].toInt();++row)
        for(int col=range["c1"].toInt();col<=range["c2"].toInt();++col) {
            if(!m_model->projected() && m_sheetGeometry.isCovered(row,col)) continue;
            QJsonObject item{{"row",row},{"col",col}};
            if(mode=="all") item["clear"]=true;
            else if(mode=="formats") {item["style"]=QJsonObject{};item["replace_style"]=true;}
            else item["clear_input"]=true;
            cells.append(item);
        }
    if(cells.isEmpty()) return;
    command["action"]="edit";command["cells"]=cells;
    command["label"]=mode=="all"?tr("Clear all"):mode=="formats"?tr("Clear formatting"):tr("Clear contents");
    submit(command);
}

void MainWindow::cancelFormatPainter() {
    ++m_painterGeneration;m_painterPending=false;m_painterDragging=false;m_painterRows={};m_painterOrigin={};m_painterDestination={};
    if(m_painterAction){m_painterAction->setChecked(false);m_painterAction->setProperty("ready",false);}if(m_painterCancel)m_painterCancel->setEnabled(false);
    if(m_frozenTop){auto views=m_frozenTop->views();views.append(m_grid);for(auto *view:views)view->viewport()->unsetCursor();}
    updateChartPassThrough();
}

void MainWindow::updateChartPassThrough() {
    if(m_charts)m_charts->setPassThrough(m_pickingReference || m_externalPicking || m_painterPending || !m_painterRows.isEmpty() || chartPickActive() || formulaPointingEligible() || m_pointDragging);
    // Only a chart range pick keeps the chart selected through a click on the grid.
    if(m_charts)m_charts->setKeepSelection(chartPickActive());
    if(m_commentsPanel)m_commentsPanel->setBusy(m_busy || m_unknown || sheetCovered() || m_formulaCrossSheet || m_externalPicking || chartPickActive());
}

bool MainWindow::chartPickActive() const { return !m_chartPickField.isEmpty(); }

void MainWindow::beginChartPick(const QString &field) {
    // Pick on the field being picked ends its pick; on another field starts
    // that one for the same chart, on whatever sheet is shown.
    QString carriedChart,carriedSheet;
    if(chartPickActive()) {
        if(field==m_chartPickField){endChartPick(false);return;}
        if(!m_chartPickReturning){carriedChart=m_chartPickChart;carriedSheet=m_chartPickSheet;}
        cancelChartPick();
    }
    finishReferencePick(false);hideFunctionHelper(true);clearFormulaPointSession(false);cancelFormatPainter();cancelExternalReferencePick();
    bool editing=false;auto views=m_frozenTop->views();views.append(m_grid);
    for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->activeEditor())editing=true;
    const auto chartId=m_chartPanel->chartId();const auto chart=m_charts->chart(chartId);
    QString problem;
    if(m_busy)problem=tr("Wait for the current operation to finish before picking a range.");
    else if(m_unknown)problem=tr("Reconcile the unknown operation before picking a range.");
    else if(m_info.isEmpty() || sheetCovered() || m_model->projected())problem=tr("Show the sheet's cells before picking a range.");
    else if(editing || m_source->isModified() || m_formulaCrossSheet)problem=tr("Enter or discard the cell draft before picking a range.");
    else if(chartId.isEmpty() || (carriedChart.isEmpty()?chart.isEmpty():chartId!=carriedChart))problem=tr("Select the chart before picking a range.");
    if(!problem.isEmpty()){issue(problem);return;}
    m_chartPanel->beginPick(field);
    if(m_chartPanel->pickField()!=field)return;
    m_chartPickField=field;m_chartPickChart=chartId;m_chartPickWorkbook=m_info["id"].toString();
    m_chartPickSheet=carriedSheet.isEmpty()?chart.value("sheet_id").toString(m_model->sheet()):carriedSheet;
    m_chartPickStatus = m_calcStatusActive ? readyStorageStatusText() : m_status->text();
    updateChartPassThrough();
    // As for a Python pick, every command that could change the workbook is
    // off until the pick ends; Insert Chart and Select Next/Previous Chart too.
    for(auto *action:pickBlockedActions()){if(!m_pickSuspended.contains(action))m_pickSuspended.insert(action,action->isEnabled());action->setEnabled(false);}
    m_chartPickApply->setEnabled(true);m_chartPickCancel->setEnabled(true);
    // The grid keeps the keyboard, so the arrows extend the selection.
    m_frozenTop->focusCurrent();
    updateChartPick(false);
}

void MainWindow::endChartPick(bool apply) {
    if(!chartPickActive() || m_chartPickReturning)return;
    // Enter does nothing while the selection cannot be applied.
    if(apply && !m_chartPickReady)return;
    if(m_model->sheet()==m_chartPickSheet){finishChartPick(apply,true);return;}
    // From another sheet, back to the chart's first. The pick ends once that
    // sheet is listed, so the chart is known to be there and nothing is sent
    // while that listing is read; the panel holds its chart meanwhile.
    m_chartPickReturning=true;m_chartPickApplyOnReturn=apply;
    m_chartPickApply->setEnabled(false);m_chartPickCancel->setEnabled(false);
    for(int i=0;i<m_tabs->count();++i)if(m_tabs->tabData(i).toString()==m_chartPickSheet){m_tabs->setCurrentIndex(i);break;}
    if(m_model->sheet()!=m_chartPickSheet)cancelChartPick();
}

void MainWindow::cancelChartPick() {
    if(chartPickActive())finishChartPick(false,false);
}

void MainWindow::finishChartPick(bool apply,bool settle) {
    const auto field=std::exchange(m_chartPickField,{});const auto chart=std::exchange(m_chartPickChart,{});
    m_chartPickSheet.clear();m_chartPickWorkbook.clear();m_chartPickReady=false;m_chartPickReturning=false;
    m_chartPickApply->setEnabled(false);m_chartPickCancel->setEnabled(false);
    const auto suspended=std::exchange(m_pickSuspended,{});
    for(auto action=suspended.begin();action!=suspended.end();++action)action.key()->setEnabled(action.value());
    updateChartPassThrough();
    m_status->setText(std::exchange(m_chartPickStatus,{}));
    if(m_chartPanel->pickField()!=field)return;
    // A chart no longer there (its sheet listed without it, or the panel
    // showing another) ends the pick with nothing sent and nothing selected.
    if(!settle || m_chartPanel->chartId()!=chart || m_charts->chart(chart).isEmpty()){m_chartPanel->endPick(false,false);return;}
    m_charts->select(chart);
    m_chartPanel->endPick(apply,true);
}

void MainWindow::updateChartPick(bool fill) {
    QJsonObject range;const auto problem=selectionProblem(&range);
    const auto label=ChartPanel::fieldLabel(m_chartPickField);
    m_chartPickReady=false;
    // Shown, not reported: the selection changes as the person drags it.
    if(!problem.isEmpty()){m_status->setText(problem);return;}
    const int r1=range["r1"].toInt(),c1=range["c1"].toInt(),r2=range["r2"].toInt(),c2=range["c2"].toInt();
    // A series name takes one cell (owner question 10).
    if(!range.isEmpty() && m_chartPickField.endsWith("Name") && (r1!=r2 || c1!=c2)){m_status->setText(tr("Pick one cell for %1 • Enter applies • Escape cancels").arg(label));return;}
    m_chartPickReady=true;
    m_status->setText(tr("Pick a range for %1 • Enter applies • Escape cancels").arg(label));
    if(fill && !range.isEmpty())m_chartPanel->setPicked(m_chartPickField,ChartSpec::rangeSource(m_model->sheet(),r1,c1,r2,c2));
}

void MainWindow::startFormatPainter() {
    if(m_painterPending || !m_painterRows.isEmpty()){cancelFormatPainter();return;}
    cancelFormatPainter();cancelExternalReferencePick();cancelChartPick();if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool())return;
    if(m_address->isModified()){issue("Finish address entry before copying formatting.");return;}
    const auto range=selectedRange();if(range.isEmpty() || m_grid->selectionModel()->selection().size()!=1)return;const auto target=targetContext(range);const auto selection=m_grid->selectionModel()->selection();const auto current=QPersistentModelIndex(m_grid->currentIndex());const auto service=m_client->url();
    captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target) || current!=m_grid->currentIndex() || selection!=m_grid->selectionModel()->selection())return;
    const auto generation=++m_painterGeneration,navigation=m_navigationGeneration,reference=m_referenceGeneration;m_painterPending=true;updateChartPassThrough();m_painterAction->setChecked(true);m_painterCancel->setEnabled(true);auto request=target;request.remove("workbook");m_status->setText(tr("Reading selected formatting…"));
    m_client->request(base()+"/styles",request,[this,target,selection,current,service,generation,navigation,reference](QJsonObject result,QString error){
        if(generation!=m_painterGeneration)return;
        if(m_busy || m_unknown || !matchesTarget(target) || service!=m_client->url() || navigation!=m_navigationGeneration || reference!=m_referenceGeneration || current!=m_grid->currentIndex() || selection!=m_grid->selectionModel()->selection() || m_source->isModified() || m_address->isModified() || m_model->projected()){cancelFormatPainter();return;}
        auto views=m_frozenTop->views();views.append(m_grid);for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))if(delegate->hasEditor()){cancelFormatPainter();return;}
        const auto rows=result["rows"].toArray();const QJsonArray rectangle{target["r1"],target["c1"],target["r2"],target["c2"]};
        if(!error.isEmpty() || result["state"]!=target["expected_state"] || result["sheet"]!=target["sheet"] || (!result["range"].isArray() || result["range"].toArray()!=rectangle) || !validStylePattern(rows,target["r2"].toInt()-target["r1"].toInt()+1,target["c2"].toInt()-target["c1"].toInt()+1)){cancelFormatPainter();issue(error.isEmpty()?tr("Invalid or stale style snapshot. Copy formatting again."):error);return;}
        m_painterPending=false;m_painterRows=rows;m_painterOrigin=target;m_painterAction->setProperty("ready",true);for(auto *view:views)view->viewport()->setCursor(Qt::CrossCursor);m_frozenTop->focusCurrent();m_status->setText(tr("Format painter ready • Click a destination or drag a multiple of %1 × %2 cells • Escape cancels").arg(rows.size()).arg(rows.first().toArray().size()));
    });
}

bool MainWindow::formatPainterMouseEvent(QObject *object,QEvent *event) {
    if(event->type()!=QEvent::MouseButtonPress && event->type()!=QEvent::MouseButtonRelease && event->type()!=QEvent::MouseMove)return false;
    auto views=m_frozenTop->views();views.append(m_grid);bool viewport=false;for(auto *view:views)if(object==view->viewport())viewport=true;if(!viewport)return false;
    const auto *mouse=static_cast<QMouseEvent *>(event);if(event->type()==QEvent::MouseButtonPress && mouse->button()!=Qt::LeftButton){cancelFormatPainter();return false;}
    if(event->type()!=QEvent::MouseButtonPress && !m_painterDragging)return false;
    QModelIndex cell;for(auto *view:views){if(!view->isVisible())continue;const auto point=view->viewport()->mapFromGlobal(mouse->globalPosition().toPoint());if(view->viewport()->rect().contains(point)){cell=view->indexAt(point);break;}}
    if(event->type()==QEvent::MouseButtonPress){if(!cell.isValid())return true;m_painterAnchor=QPoint(cell.column()+1,cell.row()+1);m_painterDestination=targetContext();m_painterDragGeneration=m_navigationGeneration;m_painterDragging=true;}
    if(event->type()!=QEvent::MouseButtonRelease)return true;
    const auto rows=m_painterRows;const auto origin=m_painterOrigin,destination=m_painterDestination;const auto anchor=m_painterAnchor;const auto navigation=m_painterDragGeneration;cancelFormatPainter();
    bool editor=false;for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))editor|=delegate->hasEditor();
    if(!cell.isValid() || m_busy || m_unknown || m_info["readonly"].toBool() || m_model->projected() || !matchesTarget(destination) || origin["workbook"]!=m_info["id"] || origin["expected_state"]!=m_info["state"] || navigation!=m_navigationGeneration || m_source->isModified() || m_address->isModified() || editor){issue("Format painter inputs changed. No formatting applied.");return true;}
    const int r1=qMin(anchor.y(),cell.row()+1),c1=qMin(anchor.x(),cell.column()+1);int r2=qMax(anchor.y(),cell.row()+1),c2=qMax(anchor.x(),cell.column()+1);
    if(r1==r2 && c1==c2){r2+=rows.size()-1;c2+=rows.first().toArray().size()-1;}
    const auto rawEdits=formatPainterEdits(rows,r1,c1,r2,c2);if(rawEdits.isEmpty() || intersectsHidden(r1,c1,r2,c2)){issue("Choose a visible in-grid destination of at most 10,000 cells, with exact multiples of the copied pattern. No formatting applied.");return true;}
    QJsonArray edits;
    for(const auto &val:rawEdits) {
        const auto item=val.toObject();
        if(!m_model->projected() && m_sheetGeometry.isCovered(item["row"].toInt(),item["col"].toInt())) continue;
        edits.append(item);
    }
    if(edits.isEmpty()) return true;
    auto command=destination;command["action"]="edit";command["cells"]=edits;command["label"]="Paint cell formatting";
    if(QJsonDocument(command).toJson(QJsonDocument::Compact).size()>4*1024*1024-4096){issue("Formatting request exceeds the ordinary request budget. Choose a smaller destination.");return true;}
    submit(command);return true;
}

void MainWindow::recordCommand() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    const auto generation=m_client->generation();
    const auto target=targetContext();const auto criteria=m_listSpec;const auto hidden=m_hiddenRows;captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog dialog(this);dialog.setObjectName("recordCommandDialog");dialog.setWindowTitle(tr("Work with declared records"));QFormLayout layout(&dialog);QLineEdit name("Records",&dialog);name.setObjectName("recordCommandName");name.setMaxLength(64);QComboBox action(&dialog);action.setObjectName("recordCommandMode");
    const QList<QPair<QString,QString>> actions{{tr("Copy formulas"),"copy"},{tr("Paste all"),"all"},{tr("Paste values"),"values"},{tr("Paste formats"),"formats"},{tr("Fill down from first visible record"),"fill"},{tr("Clear contents"),"clear_contents"},{tr("Clear formats"),"clear_formats"},{tr("Clear all"),"clear_all"},{tr("Export XLSX formulas"),"xlsx_formulas"},{tr("Export XLSX values"),"xlsx_values"},{tr("Export ODS formulas"),"ods_formulas"},{tr("Export ODS values"),"ods_values"},{tr("Reconcile: retain positions"),"retain_positions"},{tr("Reconcile: regenerate IDs"),"regenerate"}};for(const auto &item:actions)action.addItem(item.first,item.second);
    QSpinBox first(&dialog),last(&dialog);first.setObjectName("recordFirstColumn");last.setObjectName("recordLastColumn");first.setRange(1,16384);last.setRange(1,16384);first.setValue(m_grid->currentIndex().column()+1);last.setValue(first.value());layout.addRow(tr("Declared list"),&name);layout.addRow(tr("Operation"),&action);layout.addRow(tr("First source column"),&first);layout.addRow(tr("Last source column"),&last);QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog);layout.addRow(&buttons);connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
    if(generation!=m_client->generation() || dialog.exec()!=QDialog::Accepted || generation!=m_client->generation()
       || !matchesTarget(target) || criteria!=m_listSpec || hidden!=m_hiddenRows)return;
    if(first.value()>last.value()){issue("Choose ordered source columns.");return;}
    QJsonArray columns,excluded;for(int col=first.value();col<=last.value();++col)columns.append(col);for(int row:hidden)excluded.append(row+1);
    auto request=target;request.remove("workbook");request["id"]=name.text();request["columns"]=columns;request["exclude_rows"]=excluded;if(m_model->projected()){request["sort"]=criteria["sort"];request["filters"]=criteria["filters"];}
    const auto operation=action.currentData().toString();const auto clipboardGeneration=m_clipboardGeneration;
    m_client->requestInSession(base()+"/records/read",request,[this,target,criteria,hidden,request,operation,clipboardGeneration,generation](QJsonObject review,QString error) mutable {
        if(!error.isEmpty()){issue(error);return;}if(!matchesTarget(target) || criteria!=m_listSpec || hidden!=m_hiddenRows || m_source->isModified())return;
        const auto spec=review["spec"].toObject();if(m_model->projected())for(const auto &key:QStringList{"r1","c1","r2","c2"})if(criteria[key]!=spec[key]){issue("The active projection does not match this declared list.");return;}
        QJsonArray ids;for(const auto &item:review["records"].toArray())ids.append(item.toObject()["id"]);
        const bool reconcile=operation=="retain_positions" || operation=="regenerate";if(!review["verified"].toBool() && !reconcile){issue("Declared identities are unverified. Reconcile explicitly before editing or copying.");return;}
        QMessageBox confirm(QMessageBox::Question,tr("Review record operation"),
            tr("Apply %1 to %2 reviewed visible records in %3? Targets use stable IDs. Reconciliation does not replay skipped handlers.")
                .arg(operation).arg(ids.size()).arg(request["id"].toString()),QMessageBox::Yes|QMessageBox::Cancel,this);
        confirm.setTextFormat(Qt::PlainText); confirm.setDefaultButton(QMessageBox::Cancel);
        connect(m_client,&RestClient::configured,&confirm,&QDialog::reject);
        if(confirm.exec()!=QMessageBox::Yes || generation!=m_client->generation() || !matchesTarget(target)
           || criteria!=m_listSpec || hidden!=m_hiddenRows || m_source->isModified())return;
        if(reconcile){auto command=target;command["action"]="list_reconcile";command["id"]=request["id"];command["mode"]=operation;submit(command);return;}
        if(operation.contains('_') && !operation.startsWith("clear_")){
            const auto parts=operation.split('_');const auto path=QFileDialog::getSaveFileName(this,tr("Export declared records"),{},parts[0].toUpper()+" (*."+parts[0]+")");
            const auto current=[this,generation,target,criteria,hidden]{
                return generation==m_client->generation() && matchesTarget(target) && criteria==m_listSpec
                    && hidden==m_hiddenRows && !m_source->isModified();
            };
            if(path.isEmpty() || !current())return;
            const auto native=m_info["path"].toString();
            if (conflictsWithNative(path,native)) {issue(ExportWriter::conflictMessage());return;}
            request["mode"]=parts[1];
            m_client->requestInSession(base()+"/records/export/"+parts[0],request,[this,target,path,native,current,generation](QJsonObject result,QString issueText){
                if(!issueText.isEmpty()){issue(issueText);return;}
                if(!current() || result["state"]!=target["expected_state"])return;
                QStringList report;for(const auto &line:result["report"].toArray())report.append(line.toString());
                QMessageBox review(QMessageBox::Question,tr("Review declared-record export"),tr("Save this projection snapshot?"),QMessageBox::Yes|QMessageBox::Cancel,this);
                review.setObjectName("recordExportReview");review.setOption(QMessageBox::Option::DontUseNativeDialog);
                review.setTextFormat(Qt::PlainText);review.setDefaultButton(QMessageBox::Cancel);review.setDetailedText(report.join('\n'));
                connect(m_client,&RestClient::configured,&review,&QDialog::reject);
                const auto choice=review.exec();
                if(generation!=m_client->generation()) { issue(tr("The service session changed during export review. No file was written.")); return; }
                if(choice!=QMessageBox::Yes || !current())return;
                QString failure;
                if(!ExportWriter::save(path,native,result,failure))issue(failure);
                else m_status->setText("Declared records exported • Native IDs retained in workbook");
            });return;
        }
        auto apply=[this,target,request,ids](QJsonArray rows,const QString &mode,bool repeat=false,const QString &scope=QString()){auto command=target;command["action"]="list_edit";command["id"]=request["id"];command["record_ids"]=ids;command["columns"]=request["columns"];command["mode"]=mode;command["rows"]=rows;command["repeat"]=repeat;if(!scope.isEmpty())command["clear_scope"]=scope;command["label"]="Edit reviewed records";submit(command);};
        if(operation.startsWith("clear_")){apply({},"clear",false,operation.mid(6));return;}
        if(operation=="all" || operation=="values" || operation=="formats"){
            QJsonObject payload;QString failure;
            if(!ClipboardData::decode(QApplication::clipboard()->mimeData(),payload,failure,3*1024*1024)){issue(failure);return;}
            if(payload["cut"].toBool()){issue("Use Copy for record-target paste.");return;}
            apply(payload["rows"].toArray(),operation);return;
        }
        request["include_header"]=false;request["mode"]="all";m_client->request(base()+"/records/copy",request,[this,target,criteria,hidden,request,operation,clipboardGeneration,apply](QJsonObject result,QString error){if(!error.isEmpty()){issue(error);return;}if(!matchesTarget(target) || criteria!=m_listSpec || hidden!=m_hiddenRows || m_source->isModified() || result["state"]!=target["expected_state"])return;const auto rows=result["rows"].toArray();if(operation=="fill"){if(!rows.isEmpty())apply(QJsonArray{rows.first()},"all",true);return;}if(m_clipboardGeneration!=clipboardGeneration)return;QJsonObject payload{{"rows",rows},{"origin_row",1},{"origin_col",1},{"record_projection",true},{"cut",false}};QStringList lines;for(const auto &line:rows){QStringList fields;for(const auto &cell:line.toArray())fields.append(cell.toObject()["display"].toString());lines.append(fields.join('\t'));}auto *mime=new QMimeData;mime->setText(lines.join('\n'));mime->setData("application/x-datahorizon-cells",QJsonDocument(payload).toJson(QJsonDocument::Compact));QApplication::clipboard()->setMimeData(mime);m_status->setText("Copied declared record formulas with source coordinates");});
    });
}

void MainWindow::declareRecords() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_model->projected())return;
    auto range=selectedRange();if(range.isEmpty())return;const auto target=targetContext(range);captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog dialog(this);dialog.setWindowTitle(tr("Declare persistent list records"));dialog.setObjectName("declareRecordsDialog");QFormLayout layout(&dialog);QLineEdit name(&dialog);name.setObjectName("recordListName");name.setMaxLength(64);name.setText("Records");QCheckBox header(tr("First row is a header"),&dialog);layout.addRow(tr("List name"),&name);layout.addRow(&header);QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog);layout.addRow(&buttons);connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    if(dialog.exec()!=QDialog::Accepted || !matchesTarget(target) || selectedRange()!=range)return;
    range["header"]=header.isChecked();auto request=target;request["action"]="list_declare";request["id"]=name.text();request["spec"]=range;request["label"]="Declare persistent list";submit(request);
}

void MainWindow::operationJobs() {
    if(m_jobClosing || m_info.isEmpty() || m_unknown || (m_busy && m_activeOperationJob.isEmpty()))return;
    captureGridDraft(false);if(!resolveDraft())return;
    const auto resource=base()+"/operation-jobs",workbook=m_info["id"].toString();
    const auto session=m_client->generation();
    QDialog dialog(this);dialog.setWindowTitle(tr("Reviewed operation jobs"));dialog.setObjectName("operationJobsDialog");dialog.resize(780,620);QFormLayout layout(&dialog);layout.setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    QLabel explanation(tr("Prepare first, review the sealed plan, then execute. Batches commit separately. Cancellation keeps committed batches. Journals remain beside the native file for explicit recovery."),&dialog);explanation.setWordWrap(true);layout.addRow(&explanation);
    QComboBox mode(&dialog);mode.setObjectName("operationJobMode");mode.addItem(tr("Stage CSV — explicit batches, Text columns"),"csv");mode.addItem(tr("Find in stored source"),"find");mode.addItem(tr("List rows, ascending first column"),"list");
    QLineEdit identifier(m_activeOperationJob.isEmpty()?QUuid::createUuid().toString(QUuid::WithoutBraces):m_activeOperationJob,&dialog),source(&dialog);identifier.setObjectName("operationJobId");source.setObjectName("operationJobSource");identifier.setMaxLength(64);
    QSpinBox rows(&dialog);rows.setObjectName("operationJobRows");rows.setRange(1,100000);rows.setValue(10000);layout.addRow(tr("Preparation"),&mode);layout.addRow(tr("Job ID (keep for recovery)"),&identifier);layout.addRow(tr("CSV path or find Text"),&source);layout.addRow(tr("Read rows from A1 (one column)"),&rows);
    QPlainTextEdit result(&dialog);result.setObjectName("operationJobReport");result.setReadOnly(true);result.setAccessibleName(tr("Job plan, progress and durable receipts"));layout.addRow(&result);
    QLabel question(&dialog);question.setObjectName("operationJobQuestion");question.setTextFormat(Qt::PlainText);question.setWordWrap(true);question.hide();layout.addRow(&question);
    QWidget controls(&dialog);QHBoxLayout buttons(&controls);QPushButton prepare(tr("Prepare"),&controls),inspect(tr("Inspect / retry status"),&controls),start(tr("Execute / resume…"),&controls),cancel(tr("Cancel job"),&controls),release(tr("Release journal"),&controls),next(tr("Next page"),&controls),close(tr("Close review"),&controls);prepare.setObjectName("prepareOperationJob");inspect.setObjectName("inspectOperationJob");start.setObjectName("startOperationJob");cancel.setObjectName("cancelOperationJob");close.setObjectName("closeOperationJob");for(auto *button:{&prepare,&inspect,&start,&cancel,&release,&next,&close})buttons.addWidget(button);layout.addRow(&controls);
    QJsonObject plan;QTimer timer(&dialog);timer.setInterval(150);QPointer<QDialog> guard(&dialog);bool requesting=false;int offset=0;
    // A batch can ask like every other edit. The answers go with the resumed job, and only to that batch.
    QJsonObject answers;int answered=-1;QPointer<ViewReviewDialog> prompt;std::function<void()> ask;
    const auto asks=[&]{const auto code=plan["error"].toObject()["code"].toString();return plan["status"]=="failed" && (code=="VIEW_REVIEW_REQUIRED" || code=="LARGE_STRUCTURE_CONFIRMATION_REQUIRED");};
    auto show=[&,guard](QJsonObject value,QString error){
        if(!guard || session!=m_client->generation() || m_info["id"].toString()!=workbook)return;requesting=false;
        if(!error.isEmpty()){if(prompt)prompt->reject();result.setPlainText(tr("Status unavailable. Keep job ID %1 and inspect again. A lost reply does not prove rollback.\n%2").arg(identifier.text(),error));timer.stop();start.setEnabled(false);return;}
        plan=value;if(m_activeOperationJob==identifier.text())m_activeJobStatus=value;
        result.setPlainText(QString::fromUtf8(QJsonDocument(value).toJson(QJsonDocument::Indented)));const auto status=value["status"].toString();const bool active=status=="running" || status=="staging";
        identifier.setEnabled(!active && m_activeOperationJob.isEmpty());next.setEnabled(value["has_more"].toBool());
        prepare.setEnabled(!active && m_activeOperationJob.isEmpty());start.setEnabled(!active && !value["plan_digest"].toString().isEmpty() && status!="completed");
        if(active)timer.start();else timer.stop();
        const int saved=value["committed_batches"].toInt();
        question.setVisible(asks());start.setText(asks()?tr("Answer and resume…"):tr("Execute / resume…"));
        question.setText((value["error"].toObject()["code"]=="VIEW_REVIEW_REQUIRED"?tr("The job stopped at a batch that saved views cannot follow."):tr("The job stopped at a batch that is too large for the Undo history."))
            +' '+(!saved?tr("Nothing is saved yet."):saved==1?tr("1 earlier batch is saved and stays."):tr("%1 earlier batches are saved and stay.").arg(saved))+' '+tr("Choose “Answer and resume…” to go on."));
        if(!active && status!="unknown" && status!="interrupted" && m_activeOperationJob==identifier.text()) {
            m_activeOperationJob.clear();refresh();
            if(asks())QTimer::singleShot(0,&dialog,[&]{if(asks())ask();});else if(prompt)prompt->reject();
        }
    };
    auto inspectJob=[&,guard,show]{if(!guard || requesting)return;requesting=true;m_client->requestFor(&dialog,resource+"/"+identifier.text()+"/status",{{"offset",offset}},show);};
    connect(&timer,&QTimer::timeout,&dialog,inspectJob);connect(&inspect,&QPushButton::clicked,&dialog,inspectJob);
    connect(&prepare,&QPushButton::clicked,&dialog,[&,guard,show]{if(requesting || !m_activeOperationJob.isEmpty())return;auto request=QJsonObject{{"job_id",identifier.text()},{"expected_state",m_info["state"]},{"sheet",m_model->sheet()}};if(mode.currentData()=="csv"){if(m_info["readonly"].toBool())return;request["action"]="edit";request["mode"]="batches";request["source_path"]=source.text();}else{request["action"]=mode.currentData().toString();request["r2"]=rows.value();request["c2"]=1;if(mode.currentData()=="find")request["needle"]=source.text();else request["sort"]=QJsonArray{QJsonObject{{"col",1}}};}requesting=true;m_client->requestFor(&dialog,resource,request,show);});
    const auto execute=[&,guard,show](const QJsonObject &answer){
        if(requesting || plan["plan_digest"].toString().isEmpty() || plan["job_id"].toString()!=identifier.text())return;
        const auto reviewed=plan;const auto job=identifier.text();requesting=true;timer.stop();
        const auto stop=[&]{if(prompt && prompt->isVisible())prompt->reject();};  // It waits for a review that will not come.
        m_client->requestFor(&dialog,base(),{},[&,guard,show,reviewed,job,answer,stop](QJsonObject current,QString error){
            if(!guard || session!=m_client->generation() || m_info["id"].toString()!=workbook)return;
            requesting=false;
            if(!error.isEmpty()){show({},error);return;}
            if(current["id"].toString()!=workbook || current["workbook_id"]!=m_info["workbook_id"] || !current["state"].isString() || job!=identifier.text() || plan!=reviewed){stop();issue("Job review context changed; inspect again.");return;}
            if(current["readonly"].toBool() && reviewed["action"]=="edit"){stop();issue("Open the native file writable before executing an edit job.");return;}
            const bool resume=reviewed["status"]!="prepared" || reviewed["expected_state"]!=current["state"];
            const auto localState=m_info["state"];
            QMessageBox review(QMessageBox::Question,resume?tr("Resume against current inputs?"):tr("Execute reviewed job?"),
                tr("Job %1: %2 targets; %3 mode.\n%4 batches already committed; %5 targets remain. Cancellation retains commits.\n\nOriginal state: %6\nCurrent state: %7\n\n%8")
                    .arg(job).arg(reviewed["total"].toInt()).arg(reviewed["mode"].toString()).arg(reviewed["committed_batches"].toInt())
                    .arg(reviewed["total"].toInt()-reviewed["next"].toInt()).arg(reviewed["expected_state"].toString(),current["state"].toString(),resume?tr("Explicitly resume this sealed plan against the current inputs?"):tr("Execute this unchanged sealed plan?")),
                QMessageBox::Yes|QMessageBox::Cancel,&dialog);
            review.setObjectName("operationJobExecutionReview");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setTextFormat(Qt::PlainText);review.setDefaultButton(QMessageBox::Cancel);
            review.setDetailedText(QString::fromUtf8(QJsonDocument(reviewed).toJson(QJsonDocument::Indented)));
            // An answer to the job is the confirmation, unless somebody else edited the workbook since the job asked.
            const auto choice=answer.isEmpty() || reviewed["expected_state"]!=current["state"]?review.exec():int(QMessageBox::Yes);
            if(!guard)return;
            if(choice!=QMessageBox::Yes || session!=m_client->generation() || m_info["id"].toString()!=workbook || m_info["state"]!=localState || job!=identifier.text() || plan!=reviewed){stop();return;}
            QJsonObject request{{"expected_state",current["state"]},{"plan_digest",reviewed["plan_digest"]}};
            if(reviewed.contains("execution_id"))request["execution_id"]=reviewed["execution_id"];
            for(auto it=answer.begin();it!=answer.end();++it)request[it.key()]=it.value();
            m_activeOperationJob=job;m_activeJobStatus=reviewed;setBusy(true,tr("Job running • keep ID %1").arg(job));requesting=true;
            m_client->requestFor(&dialog,resource+"/"+job+(resume?"/resume":"/start"),request,show);
        },false);
    };
    connect(&start,&QPushButton::clicked,&dialog,[&]{if(asks())ask();else execute({});});
    ask=[&]{
        const auto failure=plan["error"].toObject();const int batch=plan["next"].toInt();
        if(answered!=batch){answers={};answered=batch;}  // Another batch asks something else.
        if(failure["code"]!="VIEW_REVIEW_REQUIRED") {
            if(prompt)prompt->reject();
            QMessageBox box(QMessageBox::Warning,tr("Save without Undo?"),tr("The next batch of the job is too large for the Undo history. If you save it, Undo and Redo are cleared and you cannot undo this change."),QMessageBox::Cancel,&dialog);
            box.setObjectName("operationJobWithoutUndo");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
            auto *save=box.addButton(tr("Save without Undo"),QMessageBox::AcceptRole);save->setObjectName("confirmJobWithoutUndo");box.exec();
            if(box.clickedButton()==save && guard){answers["confirm_large_structure"]=true;execute(answers);}
            return;
        }
        if(prompt && prompt->isVisible()){prompt->setReview(failure["review"].toObject());return;}
        prompt=new ViewReviewDialog(m_client,base(),{{"action","operation_job"},{"expected_state",failure["expected_state"]}},m_sqlCatalog,&dialog);
        prompt->setAttribute(Qt::WA_DeleteOnClose);prompt->setWindowModality(Qt::WindowModal);
        connect(m_client,&RestClient::configured,prompt,[&]{m_keptFixes=prompt->work();prompt->reject();});  // The service stopped.
        connect(prompt,&ViewReviewDialog::reviewExpired,&dialog,[&]{
            // The old review without fixes only asks again.
            auto again=answers;again["view_review"]=QJsonObject{{"digest",prompt->answer()["digest"]},{"fixes",QJsonArray()}};execute(again);
        });
        connect(prompt,&QDialog::accepted,&dialog,[&]{answers["view_review"]=prompt->answer();execute(answers);});
        prompt->setReview(failure["review"].toObject());
        if(const auto fixes=answers["view_review"].toObject()["fixes"].toArray();!fixes.isEmpty())prompt->suggest({{"fixes",fixes}});
        else if(const auto kept=std::exchange(m_keptFixes,{});!kept.isEmpty())prompt->suggest(kept);
        prompt->open();prompt->activateWindow();
    };
    connect(&cancel,&QPushButton::clicked,&dialog,[&,guard,show]{if(!guard || requesting)return;requesting=true;m_client->requestFor(&dialog,resource+"/"+identifier.text()+"/cancel",{},show);});
    connect(&next,&QPushButton::clicked,&dialog,[&]{if(!requesting){offset+=100;inspectJob();}});
    connect(&release,&QPushButton::clicked,&dialog,[&,guard,show]{if(requesting || !m_activeOperationJob.isEmpty())return;requesting=true;m_client->requestFor(&dialog,resource+"/"+identifier.text()+"/release",{},show);});
    connect(&identifier,&QLineEdit::textChanged,&dialog,[&]{offset=0;plan={};});
    connect(&close,&QPushButton::clicked,&dialog,&QDialog::accept);
    if(!m_activeOperationJob.isEmpty())QTimer::singleShot(0,&dialog,inspectJob);
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
    dialog.exec();timer.stop();delete prompt;
}

void MainWindow::calculateSelection() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    auto range=selectedRange();if(range.isEmpty())return;const auto target=targetContext(range);const auto service=m_client->url();const auto generation=++m_calculationGeneration;
    m_model->setBackgroundEnabled(false);
    auto request=range;request["sheet"]=m_model->sheet();request["expected_state"]=m_info["state"];request["job_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);
    const auto resource=base()+"/calculation/jobs/"+request["job_id"].toString();
    auto *progress=new QProgressDialog(tr("Calculating stored selection…"),tr("Cancel"),0,0,this);progress->setObjectName("backgroundCalculationProgress");progress->setWindowModality(Qt::NonModal);progress->setMinimumDuration(0);progress->show();
    auto *timer=new QTimer(progress);timer->setInterval(100);
    // The service runs one calculation job per workbook, and a viewport job that was just told to stop may
    // still hold that place. Ask again with the same job ID until it is free, for at most ten seconds.
    // Cancel can arrive before the job exists: it stops a pending attempt, and a start request already
    // sent is cancelled as soon as its answer admits the job. A cancelled command never shows a snapshot.
    struct Admission { bool admitted=false,cancelled=false,cancelSent=false,posting=true; QElapsedTimer waited; };
    auto admission=std::make_shared<Admission>();admission->waited.start();
    auto finish=[this,target,service,generation,resource,progress,timer,admission](QJsonObject result,QString error){
        admission->posting=false;
        if(error.isEmpty())admission->admitted=true;
        if(admission->admitted && admission->cancelled && !admission->cancelSent){admission->cancelSent=true;m_client->request(resource+"/cancel",{},[](QJsonObject,QString){});}
        if(error.isEmpty() && result["status"]=="running"){progress->setLabelText(result["phase"].toString());timer->start();return;}
        const bool busy=!admission->admitted && result["code"]=="JOB_BUSY";
        if(busy && !admission->cancelled && admission->waited.elapsed()<10000 && service==m_client->url() && generation==m_calculationGeneration){timer->start();return;}
        if(busy && admission->cancelled){error.clear();result=QJsonObject{{"status","cancelled"}};}
        if(admission->cancelled && error.isEmpty() && result["status"]=="completed")result["status"]="cancelled";
        timer->stop();progress->hide();progress->deleteLater();if(admission->admitted)m_client->request(resource+"/release",{},[](QJsonObject,QString){});
        if(service==m_client->url() && generation==m_calculationGeneration)m_model->setBackgroundEnabled(true);
        if(service!=m_client->url() || generation!=m_calculationGeneration || !matchesTarget(target))return;
        if(!error.isEmpty()){issue(error);return;}const auto status=result["status"].toString();
        if(status=="completed"){m_calcStatusActive=false;m_calcStatusText.clear();const auto snapshot=result["result"].toObject();int errors=0;for(const auto &cell:snapshot["cells"].toArray())errors+=cell.toObject()["calculation"]=="error";m_status->setText(tr("Background snapshot: %1 cells, %2 formula errors • UTC %3").arg(snapshot["cells"].toArray().size()).arg(errors).arg(result["clock"].toString()));}
        else {m_calcStatusActive=false;m_calcStatusText.clear();m_status->setText(tr("Background calculation: %1").arg(status));}
        updateStatusPillTone();
    };
    const auto jobs=base()+"/calculation/jobs";
    connect(timer,&QTimer::timeout,this,[this,timer,resource,jobs,request,finish,admission]{timer->stop();if(admission->admitted)m_client->request(resource,{},finish,false);else{admission->posting=true;m_client->request(jobs,request,finish);}});
    connect(progress,&QProgressDialog::canceled,this,[finish,admission,progress]{
        if(admission->cancelled)return;
        admission->cancelled=true;
        // Not admitted and nothing in flight: the job was never created, so end here. Otherwise the next
        // answer sends the cancel.
        if(!admission->admitted && !admission->posting)finish(QJsonObject{{"code","JOB_BUSY"}},QStringLiteral("cancelled"));
        else if(admission->admitted)finish(QJsonObject{{"status","running"},{"phase",progress->labelText()}},{});
    });
    m_client->request(jobs,request,finish);
}

void MainWindow::enterLocalized() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool())return;const auto current=QPersistentModelIndex(m_grid->currentIndex());if(!current.isValid())return;
    const int row=m_model->sourceRow(current.row())+1,col=current.column()+1;const auto target=targetContext(QJsonObject{{"r1",row},{"r2",row},{"c1",col},{"c2",col}});captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog dialog(this);dialog.setObjectName("localizedEntryDialog");dialog.setWindowTitle(tr("Enter localized value"));QFormLayout layout(&dialog);QLineEdit source(&dialog);source.setObjectName("localizedSource");source.setMaxLength(65536);QComboBox kind(&dialog),profile(&dialog);kind.setObjectName("localizedKind");profile.setObjectName("localizedProfile");for(const auto &value:QStringList{"number","date","time","datetime","timestamp_utc"})kind.addItem(value,value);for(const auto &value:QStringList{"invariant","en_US","de_DE","fr_FR"})profile.addItem(value,value);layout.addRow(tr("Source value"),&source);layout.addRow(tr("Type"),&kind);layout.addRow(tr("Conversion profile"),&profile);QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog);layout.addRow(&buttons);connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    if(dialog.exec()!=QDialog::Accepted || !matchesTarget(target) || m_grid->currentIndex()!=current)return;
    m_client->request("/v1/convert/value",{{"source",source.text()},{"kind",kind.currentData().toString()},{"locale",profile.currentData().toString()}},[this,target,current,row,col](QJsonObject result,QString error){if(!error.isEmpty()){issue(error);return;}if(!matchesTarget(target) || m_grid->currentIndex()!=current || m_source->isModified())return;QStringList report;for(const auto &line:result["report"].toArray())report.append(line.toString());QMessageBox review(QMessageBox::Question,tr("Review value conversion"),tr("Store %1 as %2?").arg(result["cell"].toObject()["source"].toString(),result["cell"].toObject()["kind"].toString()),QMessageBox::Yes|QMessageBox::Cancel,this);review.setDetailedText(report.join('\n'));if(review.exec()!=QMessageBox::Yes || !matchesTarget(target) || m_grid->currentIndex()!=current || m_source->isModified())return;auto cell=result["cell"].toObject();cell["row"]=row;cell["col"]=col;auto command=target;command["action"]="edit";command["cells"]=QJsonArray{cell};command["label"]="Enter localized value";submit(command);});
}

void MainWindow::enterTemporal() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_address->isModified())return;
    const auto current=QPersistentModelIndex(m_grid->currentIndex());if(!current.isValid())return;
    const auto selection=m_grid->selectionModel()->selection();const auto service=m_client->url();
    const QJsonObject range{{"r1",m_model->sourceRow(current.row())+1},{"r2",m_model->sourceRow(current.row())+1},{"c1",current.column()+1},{"c2",current.column()+1}};
    const auto target=targetContext(range);captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    QDialog dialog(this);dialog.setObjectName("temporalEntryDialog");dialog.setWindowTitle(tr("Enter date/time"));QFormLayout layout(&dialog);
    QComboBox kind(&dialog);kind.setObjectName("temporalKind");kind.addItem(tr("Date"),"date");kind.addItem(tr("Time"),"time");kind.addItem(tr("Date and time"),"datetime");layout.addRow(tr("Type"),&kind);
    QLineEdit source(&dialog);source.setObjectName("temporalSource");source.setMaxLength(32);source.setText(m_model->cell(current)["source"].toString());layout.addRow(tr("ISO value"),&source);
    QLabel help(tr("Date: YYYY-MM-DD\nTime: HH:MM:SS[.ffffff]\nDate and time: YYYY-MM-DDTHH:MM:SS[.ffffff]\nCivil values without timezone offsets."),&dialog);layout.addRow(&help);
    QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog);layout.addRow(&buttons);connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    if(dialog.exec()!=QDialog::Accepted)return;
    if(m_busy || m_unknown || service!=m_client->url() || !matchesTarget(target) || m_grid->currentIndex()!=current || m_grid->selectionModel()->selection()!=selection || m_source->isModified() || m_address->isModified()){issue("Date/time target changed. Open entry again.");return;}
    auto command=target;command["action"]="edit";command["label"]="Enter date/time";command["cells"]=QJsonArray{QJsonObject{{"row",range["r1"]},{"col",range["c1"]},{"source",source.text()},{"kind",kind.currentData().toString()}}};submit(command);
}

void MainWindow::showFormatCells() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(m_info["readonly"].toBool()){issue("Workbook is read-only. Formatting is unavailable.");return;}
    if(m_address->isModified()){issue("Finish or cancel address entry before formatting.");return;}
    QString axis, axisLabel; QJsonArray axisRanges;
    const bool wholeAxis = selectedWholeAxis(&axis, &axisRanges, &axisLabel);
    QJsonObject range;
    if (!wholeAxis) {
        range = selectedRange();
        if (range.isEmpty()) return;
    }
    const auto target = targetContext(range);
    const auto selection = m_grid->selectionModel()->selection();
    const auto current = QPersistentModelIndex(m_grid->currentIndex());
    const auto service = m_client->url();
    captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target))return;
    const QString scopeLabel = wholeAxis
        ? axisLabel
        : [&] {
            const auto first=SheetModel::columnName(range["c1"].toInt())+QString::number(range["r1"].toInt());
            const auto last=SheetModel::columnName(range["c2"].toInt())+QString::number(range["r2"].toInt());
            return first + (first == last ? QString() : ":" + last);
        }();
    FormatCellsDialog dialog(scopeLabel, this);
    if (m_client) {
        QJsonValue sampleVal(-1234.5);
        QString sampleKind;
        if (current.isValid() && m_model->loaded(current)) {
            const auto cellObj = m_model->cell(current);
            if (!cellObj.isEmpty()) {
                const QString vk = cellObj.value(QStringLiteral("value_kind")).toString();
                const QString ck = cellObj.value(QStringLiteral("kind")).toString();
                if (cellObj.contains(QStringLiteral("value")) && !cellObj.value(QStringLiteral("value")).isNull()) {
                    sampleVal = cellObj.value(QStringLiteral("value"));
                    if (QStringList{"date", "time", "datetime"}.contains(vk)) {
                        sampleKind = vk;
                    }
                } else if (QStringList{"date", "time", "datetime"}.contains(vk) || QStringList{"date", "time", "datetime"}.contains(ck)) {
                    const QString tk = QStringList{"date", "time", "datetime"}.contains(vk) ? vk : ck;
                    sampleKind = tk;
                    if (!cellObj.value(QStringLiteral("source_omitted")).toBool() && ck == tk && !cellObj.value(QStringLiteral("source")).toString().isEmpty()) {
                        sampleVal = cellObj.value(QStringLiteral("source"));
                    } else if (tk == QLatin1String("time")) {
                        sampleVal = QStringLiteral("14:30:45");
                    } else if (tk == QLatin1String("datetime")) {
                        sampleVal = QStringLiteral("2026-12-07T14:30:45");
                    } else {
                        sampleVal = QStringLiteral("2026-12-07");
                    }
                } else if (ck == QLatin1String("text") || vk == QLatin1String("text")) {
                    sampleKind = QStringLiteral("text");
                    sampleVal = !cellObj.value(QStringLiteral("source_omitted")).toBool()
                        ? cellObj.value(QStringLiteral("source"))
                        : cellObj.value(QStringLiteral("display"));
                }
            }
            const bool singleCell = !wholeAxis && range["r1"].toInt() == range["r2"].toInt() && range["c1"].toInt() == range["c2"].toInt();
            if (singleCell) {
                const auto eff = m_model->effectiveStyle(current);
                if (eff.value(QStringLiteral("format")).toString() == QLatin1String("custom")) {
                    dialog.setInitialCustomFormat(eff.value(QStringLiteral("number_format")).toString());
                }
            }
        }
        dialog.setPreviewHandler(
            [this](const QString &code, const QJsonValue &val, const QString &vk, std::function<void(QJsonObject, QString)> done) {
                QJsonObject body{{"code", code}, {"value", val}};
                if (!vk.isEmpty()) body["value_kind"] = vk;
                m_client->request("/v1/format/preview", body, std::move(done), true);
            },
            sampleVal,
            sampleKind);
    }
    if(dialog.exec()!=QDialog::Accepted)return;
    bool editor=false;auto views=m_frozenTop->views();views.append(m_grid);for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))editor|=delegate->hasEditor();
    if(m_busy || m_unknown || service!=m_client->url() || !matchesTarget(target) || m_grid->currentIndex()!=current || m_grid->selectionModel()->selection()!=selection || m_source->isModified() || m_address->isModified() || editor){issue("Formatting target changed. Review the selection and open Format Cells again.");return;}
    const auto style=dialog.patch();if(style.isEmpty() && !dialog.replaceStyle())return;
    if (wholeAxis) {
        auto command = target;
        command["action"] = "sheet_styles_set";
        command["axis"] = axis;
        command["ranges"] = axisRanges;
        command["style"] = style;
        command["replace_style"] = dialog.replaceStyle();
        command["label"] = axis == "row" ? tr("Format rows") : tr("Format columns");
        submit(command);
        return;
    }
    format(style,target,dialog.replaceStyle());
}

void MainWindow::runWithLoadedCurrentStyle(std::function<void()> fn) {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    const QModelIndex current = m_grid->currentIndex();
    if (!current.isValid()) return;
    if (m_model->loaded(current)) {
        fn();
        return;
    }
    m_model->cell(current);
    m_deferredStyleAction = DeferredStyleAction{
        m_model->workbook(), m_model->sheet(), m_model->state(),
        QPersistentModelIndex(current), std::move(fn)
    };
}

void MainWindow::flushDeferredStyleAction() {
    if (!m_deferredStyleAction.run) return;
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    if (m_model->workbook() != m_deferredStyleAction.workbook
        || m_model->sheet() != m_deferredStyleAction.sheet
        || m_model->state() != m_deferredStyleAction.state
        || !m_deferredStyleAction.current.isValid()
        || m_grid->currentIndex() != m_deferredStyleAction.current) {
        m_deferredStyleAction = {};
        return;
    }
    if (!m_model->loaded(m_deferredStyleAction.current)) return;
    auto fn = std::move(m_deferredStyleAction.run);
    m_deferredStyleAction = {};
    fn();
}

void MainWindow::adjustDecimals(int change) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool())return;
    if(m_address->isModified() || !m_model->loaded(m_grid->currentIndex())){issue("Finish address entry and wait for the active cell before adjusting decimals.");return;}
    auto range=selectedRange();if(range.isEmpty())return;const auto target=targetContext(range);const auto current=QPersistentModelIndex(m_grid->currentIndex());const auto style=m_model->effectiveStyle(current);const auto mode=style["format"].toString();const bool configurable=QStringList{"number","percent","currency"}.contains(mode) || (mode.isEmpty() && (style.contains("decimals") || style.contains("grouping")));const int places=configurable?style["decimals"].toInt(2):2;const int next=qBound(0,places+change,15);
    captureGridDraft(false);if(!resolveDraft() || !matchesTarget(target) || current!=m_grid->currentIndex())return;
    format({{"decimals",next}},target);
}

void MainWindow::format(const QJsonObject &style, QJsonObject target, bool replaceStyle) {
    if (m_busy) return;
    if (target.isEmpty()) {
        QString axis; QJsonArray axisRanges;
        if (selectedWholeAxis(&axis, &axisRanges)) {
            auto command = targetContext();
            command["action"] = "sheet_styles_set";
            command["axis"] = axis;
            command["ranges"] = axisRanges;
            command["style"] = style;
            command["replace_style"] = replaceStyle;
            command["label"] = axis == "row" ? tr("Format rows") : tr("Format columns");
            submit(command);
            return;
        }
        target=selectedRange(); if (target.isEmpty()) return;
        target=targetContext(target);
    }
    QJsonArray edits;
    for (int row = target["r1"].toInt(); row <= target["r2"].toInt(); ++row)
        for (int col = target["c1"].toInt(); col <= target["c2"].toInt(); ++col) {
            if (!m_model->projected() && m_sheetGeometry.isCovered(row, col)) continue;
            edits.append(QJsonObject{{"row", row}, {"col", col}, {"style", style}, {"replace_style",replaceStyle}});
        }
    if (edits.isEmpty()) return;
    target["action"]="edit"; target["label"]="Format cells"; target["cells"]=edits; submit(target);
}

void MainWindow::saveCopy(bool firstSave) {
    if (m_busy || m_unknown || m_info.isEmpty()) return;
    if (m_source->isModified()) { issue("Submit or cancel the formula-bar draft before saving a copy."); return; }
    if (m_handleGeneration!=m_client->generation()) {
        issue(tr("The service session changed. Reopen the workbook before saving a copy."));
        return;
    }
    const auto sourceHandle = base();
    const auto generation=m_client->generation();
    auto path = QFileDialog::getSaveFileName(this, tr("Save native copy"), {}, tr("DataHorizon (*.dhwb)"));
    if (path.isEmpty()) return;
    if (generation!=m_client->generation()) {
        issue(tr("The service session changed while choosing a destination. No copy was requested."));
        return;
    }
    if (m_busy || m_unknown || m_info.isEmpty() || base()!=sourceHandle || m_source->isModified()) {
        issue(tr("The workbook changed while choosing a destination. Review it before saving a copy."));
        return;
    }
    if (!path.endsWith(".dhwb", Qt::CaseInsensitive)) path += ".dhwb";
    setBusy(true, "Creating consistent native snapshot…");
    const auto copyId=QUuid::createUuid().toString(QUuid::WithoutBraces);
    m_copyId=copyId;
    QTimer::singleShot(1000,this,[this,copyId]{ // Most copies are done by then.
        if(m_copyId==copyId){m_cancelCopy->setEnabled(true);m_cancelCopy->show();}
    });
    m_client->requestInSession(sourceHandle+"/snapshot", {{"path", path},{"operation_id",copyId}}, [this, path, firstSave](QJsonObject result, QString error) {
        m_copyId.clear();
        m_cancelCopy->hide();
        if(result["code"].toString()=="CANCELLED" && result["destination_requires_inspection"]==QJsonValue(false)) {
            setBusy(false, tr("Copy cancelled • The workbook is unchanged"));
            return;
        }
        const QFileInfo chosen(path), reported(result["path"].toString());
        if (!error.isEmpty() || result["outcome"].toString()!="committed" || !reported.isAbsolute()
            || !chosen.isFile() || chosen.isSymLink() || reported!=chosen) {
            setBusy(m_client->url().isEmpty(), tr("Native copy unconfirmed • Source retained"));
            const auto reason=error.isEmpty() ? tr("The service did not confirm the chosen file.") : error;
            issue(tr("%1\nThe original workbook is still open. Inspect any file at %2 before using it or retrying.")
                  .arg(reason, QDir::toNativeSeparators(path)));
            return;
        }
        setBusy(false, tr("Native copy stored"));
        if (firstSave) openBook(path); else rememberWorkbook(path);
    }, true, 930000); // The service stops its copy after 900 seconds at the latest.
}

void MainWindow::cancelCopy() {
    const auto copyId=m_copyId;
    if(copyId.isEmpty())return;
    m_client->request(base()+"/operations/"+copyId+"/cancel",{},[this,copyId](QJsonObject result,QString error){
        if(m_copyId!=copyId)return; // The copy itself reports how it ended.
        if(!error.isEmpty()){
            m_cancelCopy->setEnabled(true);
            issue(tr("The copy could not be cancelled: %1").arg(error));
        } else if(!result["cancel_requested"].toBool())
            QTimer::singleShot(100,this,[this,copyId]{if(m_copyId==copyId)cancelCopy();}); // The service has not started it yet.
    });
}

void MainWindow::save(bool copy) {
    if (m_unknown || m_info.isEmpty()) return;
    m_saveMode = copy ? 2 : 1;
    if (m_busy) { if (m_pendingId.isEmpty()) m_saveMode=0; return; }
    captureGridDraft(false);
    if (m_source->isModified()) { m_source->returnPressed(); return; }
    m_saveMode=0;
    if (copy || isRecoveryPath(m_info["path"].toString())) saveCopy(!copy);
    else m_status->setText("Stored automatically • Save confirmed");
}

void MainWindow::copy(bool cut) {
    if (m_busy) return;
    const auto generation=++m_clipboardGeneration;
    if (m_source->hasFocus()) { if (cut) m_source->cut(); else m_source->copy(); return; }
    if(m_model->projected()){if(cut)issue("Cut is unavailable in a list view. Copy list values or clear the list first.");else copyListValues(true);return;}
    auto range = selectedRange(); if (range.isEmpty()) return;
    range["sheet"] = m_model->sheet();
    const auto sourceWorkbook = m_info["id"].toString();
    m_client->request(base()+"/clipboard", range, [this, range, cut, sourceWorkbook, generation](QJsonObject result, QString error) {
        if (generation!=m_clipboardGeneration) return;
        if (!error.isEmpty()) { issue(error); return; }
        QHash<quint64, QJsonObject> cells;
        for (const auto &cell : result["cells"].toArray()) { auto c = cell.toObject(); cells.insert((quint64(c["row"].toInt()) << 32) | quint32(c["col"].toInt()), c); }
        QJsonArray rows; QStringList lines;
        for (int r = range["r1"].toInt(); r <= range["r2"].toInt(); ++r) {
            QJsonArray row; QStringList values;
            for (int c = range["c1"].toInt(); c <= range["c2"].toInt(); ++c) {
                auto cell = cells.value((quint64(r)<<32)|quint32(c)); row.append(cell); values.append(cell["display"].toString());
            }
            rows.append(row); lines.append(values.join('\t'));
        }
        auto *mime = new QMimeData;
        mime->setText(lines.join('\n'));
        QJsonObject payload{{"rows", rows}, {"origin_row", range["r1"]}, {"origin_col", range["c1"]},
                            {"r1",range["r1"]},{"c1",range["c1"]},{"r2",range["r2"]},{"c2",range["c2"]},
                            {"cut",cut},{"cut_state",result["state"]},{"source_workbook",sourceWorkbook},{"source_sheet",range["sheet"]}};
        if (!cut && result.contains("clipboard_conditional_formats"))
            payload["clipboard_conditional_formats"]=result["clipboard_conditional_formats"];
        if (!cut && result.contains("clipboard_validations"))
            payload["clipboard_validations"]=result["clipboard_validations"];
        if (result.contains("merges") && result["merges"].isArray() && !result["merges"].toArray().isEmpty()) {
            payload["merges"] = result["merges"].toArray();
        }
        const auto bytes=QJsonDocument(payload).toJson(QJsonDocument::Compact);
        if (bytes.size()>ClipboardData::maxBytes) {
            delete mime;
            issue(tr("Clipboard exceeds 4 MiB. Copy a smaller selection."));
            return;
        }
        mime->setData("application/x-datahorizon-cells", bytes);
        QApplication::clipboard()->setMimeData(mime);
        if(cut) m_status->setText("Cut pending • Source retained until a managed paste commits • References follow moved cells");
    });
}

QJsonObject MainWindow::listValuesRequest(bool selectionOnly) {
    if(!m_model->projected() || m_listSpec.isEmpty()){issue("Apply a list view first.");return {};}
    auto request=targetContext(m_listSpec);const auto spec=m_listSpec;
    if(selectionOnly){
        const auto ranges=m_grid->selectionModel()->selection();if(ranges.size()!=1){issue("Select one rectangle of list values.");return {};}
        const auto range=ranges.first();
        if(range.left()+1<spec["c1"].toInt() || range.right()+1>spec["c2"].toInt()){issue("Select columns inside the list source scope.");return {};}
        request["view_r1"]=range.top()+1;request["view_r2"]=range.bottom()+1;request["select_c1"]=range.left()+1;request["select_c2"]=range.right()+1;
    }
    QJsonArray rows,columns;
    const int specR1=spec["r1"].toInt()-1, specR2=spec["r2"].toInt()-1;
    const int specC1=spec["c1"].toInt()-1, specC2=spec["c2"].toInt()-1;
    for(const IndexRange &rng:m_presentation.hiddenRowRanges) {
        const int s=qMax(rng.start,specR1), e=qMin(rng.end,specR2);
        for(int row=s;row<=e;++row) rows.append(row+1);
    }
    for(const IndexRange &rng:m_presentation.hiddenColumnRanges) {
        const int s=qMax(rng.start,specC1), e=qMin(rng.end,specC2);
        for(int col=s;col<=e;++col) columns.append(col+1);
    }
    request["exclude_rows"]=rows;request["exclude_columns"]=columns;return request;
}

void MainWindow::copyListValues(bool selectionOnly) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    const auto target=listValuesRequest(selectionOnly);if(target.isEmpty())return;
    const auto criteria=m_listSpec;const auto hiddenRows=m_hiddenRows,hiddenColumns=m_hiddenColumns;
    captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(target) || !m_model->projected() || m_listSpec!=criteria)return;
    const auto generation=++m_clipboardGeneration;const auto service=m_client->url();
    auto request=target;request.remove("workbook");
    m_client->request(base()+"/list/values",request,[this,target,criteria,hiddenRows,hiddenColumns,generation,service](QJsonObject result,QString error){
        if(service!=m_client->url() || generation!=m_clipboardGeneration || !matchesTarget(target) || !m_model->projected() || m_listSpec!=criteria || m_hiddenRows!=hiddenRows || m_hiddenColumns!=hiddenColumns)return;
        if(!error.isEmpty()){issue(error);return;}if(result["state"]!=target["expected_state"]){issue("List inputs changed; refresh before copying.");return;}
        const auto rows=result["rows"].toArray();if(rows.isEmpty() || rows.first().toArray().isEmpty()){issue("No visible list values to copy. Clipboard retained.");return;}
        QStringList lines;for(const auto &value:rows){QStringList fields;for(const auto &cell:value.toArray()){
            auto text=cell.toObject()["display"].toString();if(text.contains('\t') || text.contains('\n') || text.contains('\r') || text.contains('"')){text.replace("\"","\"\"");text='"'+text+'"';}fields.append(text);
        }lines.append(fields.join('\t'));}
        const auto text=lines.join('\n');
        const auto bytes=QJsonDocument(QJsonObject{{"rows",rows},{"origin_row",1},{"origin_col",1},{"cut",false},{"list_values",true}}).toJson(QJsonDocument::Compact);
        if(bytes.size()+text.toUtf8().size()>4*1024*1024){issue("List clipboard exceeds 4 MiB. Narrow the source scope.");return;}
        auto *mime=new QMimeData;mime->setText(text);mime->setData("application/x-datahorizon-cells",bytes);QApplication::clipboard()->setMimeData(mime);
        m_status->setText(tr("Copied %1 visible list rows in display order • Values and styles; formulas converted to values").arg(rows.size()));
    });
}

void MainWindow::paste(bool valuesOnly, bool formatsOnly) {
    if (m_busy) return;
    if (m_model->projected()) { issue("Paste into a sorted or filtered projection is unavailable. Clear the list view first."); return; }
    if (m_source->hasFocus()) { m_source->paste(); return; }
    const auto *mime = QApplication::clipboard()->mimeData();
    if (!mime || !m_grid->currentIndex().isValid()) return;
    QJsonObject command;
    constexpr int maxCells=ClipboardData::maxCells;QString failure;
    if(!ClipboardData::decode(mime,command,failure)){issue(failure);return;}
    if(command["cut"].toBool()) {
        if (valuesOnly || formatsOnly) { issue("Cut supports full paste only. Use Copy for values-only or formats-only paste."); return; }
        const qint64 rows=qint64(command["r2"].toInt())-command["r1"].toInt()+1;
        const qint64 cols=qint64(command["c2"].toInt())-command["c1"].toInt()+1;
        if (rows>maxCells || cols>maxCells || (rows>0 && cols>0 && rows*cols>maxCells)) { issue("Clipboard exceeds the 10,000-cell limit. Copy a smaller selection."); return; }
        if(command["source_workbook"]!=m_info["id"] || command["source_sheet"].toString()!=m_model->sheet()) { issue("Cut currently supports a move within the same sheet. Use Copy for other sheets or workbooks."); return; }
        command["action"]="move"; command["label"]="Move cells";
    } else { command["action"] = "paste"; command["label"] = "Paste cells"; }
    command["row"] = m_grid->currentIndex().row()+1; command["col"] = m_grid->currentIndex().column()+1;
    int rows=0,cols=0;
    if(command["cut"].toBool()) {
        rows=command["r2"].toInt()-command["r1"].toInt()+1; cols=command["c2"].toInt()-command["c1"].toInt()+1;
        if(intersectsHidden(command["r1"].toInt(),command["c1"].toInt(),command["r2"].toInt(),command["c2"].toInt())) {issue("Show hidden cells in the cut source before moving it."); return;}
    } else {
        const auto matrix=command["rows"].toArray(); rows=matrix.size();
        for(const auto &row:matrix) cols=qMax(cols,int(row.toArray().size()));
    }
    const int row=command["row"].toInt(),col=command["col"].toInt();
    if(intersectsHidden(row,col,row+rows-1,col+cols-1)) {issue("Show hidden rows and columns in the paste destination first."); return;}
    if(valuesOnly || command["cut"].toBool()) command.remove("clipboard_conditional_formats");
    if(valuesOnly) command.remove("merges");
    if(valuesOnly || formatsOnly || command["cut"].toBool()) command.remove("clipboard_validations");
    command["mode"] = valuesOnly ? "values" : formatsOnly ? "formats" : "all"; submit(command);
}

void MainWindow::importFile() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool()) return;
    if (m_model->projected()) { issue("Clear the list view before importing."); return; }
    const auto target=csvImportTarget(); if (target.isEmpty()) return;
    captureGridDraft(false);
    if (!resolveDraft()) return;
    auto validTarget=[this,target,generation=m_client->generation()]{
        return generation==m_client->generation() && matchesTarget(target) && !m_model->projected();
    };
    if (!validTarget()) { issue("Import target changed; import cancelled."); return; }
    const auto path=QFileDialog::getOpenFileName(this,tr("Import at selected cell"),{},
        tr("Supported files (*.csv *.tsv *.txt *.xlsx *.ods)"));
    if (path.isEmpty()) return;
    if (!validTarget()) { issue("Import target changed; import cancelled."); return; }
    const auto extension=QFileInfo(path).suffix().toLower();
    if (!QStringList{"csv","tsv","txt","xlsx","ods"}.contains(extension)) {
        issue("Unsupported import extension. Choose CSV, TSV, TXT, XLSX or ODS."); return;
    }
    if (extension=="xlsx" || extension=="ods") { importSpreadsheetOptions(path,extension,target); return; }
    constexpr int maxBytes=3*1024*1024;
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly) || file.size()>maxBytes) { issue("Import file must be readable and at most 3 MiB."); return; }
    const auto bytes=file.read(maxBytes+1);
    if (file.error()!=QFileDevice::NoError || bytes.size()>maxBytes) { issue("Import file read failed or exceeds 3 MiB."); return; }
    {
        QJsonObject schema;
        QFile companion(path+".dh-types.json");
        if(companion.exists() || QFileInfo(companion).isSymLink()) {
            constexpr int maxCompanion=1024*1024;
            if(!QFileInfo(companion).isFile() || !companion.open(QIODevice::ReadOnly) || companion.size()>maxCompanion) {
                issue("CSV temporal companion must be readable and at most 1 MiB."); return;
            }
            const auto metadata=companion.read(maxCompanion+1);
            if(companion.error()!=QFileDevice::NoError || metadata.size()>maxCompanion) {
                issue("CSV temporal companion read failed or exceeds 1 MiB."); return;
            }
            schema=QJsonDocument::fromJson(metadata).object();
            if(schema.isEmpty()) { issue("Invalid or empty CSV temporal companion JSON."); return; }
        }
        importCsvOptions(bytes,target,extension=="tsv"?"\t":",",schema);
    }
}

void MainWindow::importCsvOptions(const QByteArray &bytes, QJsonObject target, const QString &defaultDelimiter, QJsonObject temporalSchema) {
    const auto generation=m_client->generation();
    QDialog dialog(this); dialog.setWindowTitle(tr("CSV import options")); dialog.setObjectName("csvOptionsDialog");
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
    QFormLayout layout(&dialog);
    QComboBox encoding(&dialog); encoding.setObjectName("csvEncoding");
    encoding.addItem(tr("UTF-8 (BOM accepted)"),"utf-8-sig"); encoding.addItem(tr("UTF-16 (BOM required)"),"utf-16");
    encoding.addItem(tr("Windows-1252"),"cp1252"); encoding.addItem(tr("Latin-1"),"latin-1");
    QComboBox delimiter(&dialog); delimiter.setObjectName("csvDelimiter");
    delimiter.addItem(tr("Comma"),","); delimiter.addItem(tr("Semicolon"),";");
    delimiter.addItem(tr("Tab"),"\t"); delimiter.addItem(tr("Pipe"),"|");
    delimiter.setCurrentIndex(delimiter.findData(defaultDelimiter));
    layout.addRow(tr("Encoding"),&encoding); layout.addRow(tr("Delimiter"),&delimiter);
    QCheckBox restore(tr("Restore date/time types from the companion file"),&dialog);restore.setChecked(!temporalSchema.isEmpty());restore.setVisible(!temporalSchema.isEmpty());layout.addRow(&restore);
    QLabel note(tr("Choose the file's encoding. Invalid bytes stop the import. Review parsed Text cells before applying."),&dialog);
    note.setWordWrap(true); layout.addRow(&note);
    QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog); layout.addRow(&buttons);
    connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);
    connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    const auto choice=dialog.exec();
    if(generation!=m_client->generation()) {
        issue(tr("The service session changed while choosing CSV options. Nothing was imported."));
        return;
    }
    if(choice!=QDialog::Accepted) return;
    if (!matchesTarget(target) || m_model->projected()) { issue("CSV import target changed; import cancelled."); return; }
    importCsvBytes(bytes,encoding.currentData().toString(),delimiter.currentData().toString(),target,restore.isChecked()?temporalSchema:QJsonObject{});
}

QJsonObject MainWindow::csvImportTarget() const {
    if(!m_hiddenRows.isEmpty() || !m_hiddenColumns.isEmpty()) {const_cast<MainWindow *>(this)->issue("Show hidden rows and columns before importing."); return {};}
    const auto start = m_grid->currentIndex();
    if (!start.isValid()) return {};
    const int row=m_model->sourceRow(start.row())+1, col=start.column()+1;
    const auto targetName=QFileInfo(m_info["path"].toString()).fileName()+" / "+m_tabs->tabText(m_tabs->currentIndex())
        +"!"+SheetModel::columnName(col)+QString::number(row);
    return targetContext({{"row",row},{"col",col},{"name",targetName}});
}

void MainWindow::importCsvText(const QString &text, QJsonObject target) {
    previewCsv({{"csv",text}},target);
}

void MainWindow::importCsvBytes(const QByteArray &bytes, const QString &encoding, const QString &delimiter, QJsonObject target, QJsonObject temporalSchema) {
    if(bytes.size()>3*1024*1024) { issue("CSV source exceeds 3 MiB."); return; }
    auto request=QJsonObject{{"csv_base64",QString::fromLatin1(bytes.toBase64())},{"encoding",encoding},{"delimiter",delimiter}};if(!temporalSchema.isEmpty())request["temporal_schema"]=temporalSchema;previewCsv(request,target);
}

void MainWindow::prepareImport(QJsonObject request, const RestClient::Callback &callback, const QString &format) {
    const auto label=format.toUpper();
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
    const auto resource="/v1/jobs/"+id;
    auto *progress=new QProgressDialog(tr("Preparing %1…").arg(label),tr("Cancel"),0,0,this);
    progress->setObjectName(format+"PreparationProgress"); progress->setWindowModality(Qt::WindowModal);
    progress->setMinimumDuration(0); progress->setAutoClose(false); progress->setAutoReset(false);
    // Show it now. Left alone, QProgressDialog shows itself from a timer four
    // seconds after construction, and hide() does not stop that timer: a
    // preparation that finished sooner would resurface its stale progress over
    // the review that the callback opens.
    progress->show();
    auto cancelled=std::make_shared<bool>(false);
    // Cancel can be clicked before the start request has created the job; the
    // service then answers JOB_NOT_FOUND and the job starts afterwards. The
    // cancel is therefore sent again, one request at a time, for as long as
    // the job reports running and the service has not accepted one.
    struct CancelRequest { bool pending=false, accepted=false; };
    auto cancelRequest=std::make_shared<CancelRequest>();
    auto sendCancel=[this,resource,cancelRequest,generation=m_client->generation()]{
        if(generation!=m_client->generation() || cancelRequest->pending || cancelRequest->accepted) return;
        cancelRequest->pending=true;
        m_client->request(resource+"/cancel",{},[cancelRequest](QJsonObject,QString error){
            cancelRequest->pending=false; cancelRequest->accepted=error.isEmpty();
        });
    };
    connect(progress,&QProgressDialog::canceled,this,[cancelled,sendCancel]{ *cancelled=true; sendCancel(); });
    auto *timer=new QTimer(progress); timer->setInterval(100);
    // The client drops replies from a previous session. Stop polling and leave
    // any unreachable job to expire on the service that created it.
    auto session=std::make_shared<QMetaObject::Connection>();
    *session=connect(m_client,&RestClient::configured,progress,[this,progress,timer,session]{
        QObject::disconnect(*session);
        timer->stop(); progress->hide(); progress->deleteLater();
        if(!m_unknown && m_pendingId.isEmpty() && !m_refreshing && !m_client->url().isEmpty()) setBusy(false);
        issue(tr("The service session changed during preparation. Nothing was imported."));
    });
    auto finish=[this,progress,timer,resource,cancelled,sendCancel,callback,label,session](QJsonObject job,QString error) {
        if(error.isEmpty() && job["status"]=="running") {
            if(*cancelled) sendCancel();
            progress->setLabelText(tr("%1 • %2 processed").arg(job["phase"].toString()).arg(job["completed"].toInt()));
            timer->start(); return;
        }
        QObject::disconnect(*session);
        timer->stop(); progress->hide(); progress->deleteLater();
        if(error.isEmpty()) {
            m_client->request(resource+"/release",{},[](QJsonObject,QString){});
            if(*cancelled || job["status"]=="cancelled") error=tr("%1 preparation cancelled. No workbook changes were made.").arg(label);
            else if(job["status"]!="completed") error=job["error"].toObject()["message"].toString(tr("%1 preparation failed.").arg(label));
        }
        callback(error.isEmpty()?job["result"].toObject():QJsonObject{},error);
    };
    connect(timer,&QTimer::timeout,this,[this,timer,resource,finish]{
        timer->stop(); m_client->request(resource,{},finish,false);
    });
    request["job_id"]=id;
    m_client->request("/v1/import/"+format+"/jobs",request,finish);
}

void MainWindow::previewCsv(QJsonObject request, QJsonObject target) {
    if(!m_hiddenRows.isEmpty() || !m_hiddenColumns.isEmpty()) {issue("Show hidden rows and columns before importing."); return;}
    if (m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_model->projected()) return;
    if (target.isEmpty()) target=csvImportTarget();
    if (target.isEmpty()) return;
    captureGridDraft(false);
    if (!resolveDraft()) return;
    auto validTarget=[this,target,generation=m_client->generation()]{
        return generation==m_client->generation() && matchesTarget(target) && !m_model->projected();
    };
    if (!validTarget()) { issue("CSV import target changed; import cancelled."); return; }
    const int row=target["row"].toInt(), col=target["col"].toInt();
    const auto targetName=target["name"].toString();
    setBusy(true,"Previewing CSV for "+targetName);
    prepareImport(request, [this,row,col,targetName,validTarget,target,request](QJsonObject preview, QString error) mutable {
        auto releasePreview = [this] {
            if (!m_unknown && m_pendingId.isEmpty() && !m_refreshing && !m_client->url().isEmpty())
                setBusy(false);
        };
        if (!error.isEmpty() || !validTarget()) { releasePreview(); issue(error.isEmpty()?"CSV import target changed; import cancelled.":error); return; }
        QStringList lines,shortLines;
        const auto rows = preview["rows"].toArray();
        if(row+rows.size()-1>1048576 || col+preview["columns"].toInt()-1>16384) {
            releasePreview(); issue("CSV destination exceeds the supported grid. Choose a different starting cell."); return;
        }
        const auto inputs=preview["inputs"].toArray();
        for (int i=0; i<qMin(8, int(rows.size())); ++i) {
            const auto fields=rows[i].toArray(); QStringList values;
            const auto typedRow=i<inputs.size()?inputs[i].toArray():QJsonArray{};
            for (int c=0;c<qMin(8,int(fields.size()));++c) {
                const auto item=c<typedRow.size()?typedRow[c].toObject():QJsonObject{};
                values.append((item.isEmpty()?fields[c].toString():item["source"].toString()).left(120));
            }
            lines.append(values.join(" | "));
            if(i<2) {
                QStringList shortValues;
                for(int c=0;c<qMin(4,int(values.size()));++c) shortValues.append(values[c].left(40));
                shortLines.append(shortValues.join(" | "));
            }
        }
        QStringList report; for(const auto &line:preview["report"].toArray()) report.append(line.toString());
        const auto conversionIssues=preview["conversion_issues"].toArray(),dateExamples=preview["date_examples"].toArray();
        for(int i=0;i<qMin(10,int(conversionIssues.size()));++i) {
            const auto cell=conversionIssues[i].toObject(); report.append(tr("CSV row %1, column %2: %3 (%4)")
                .arg(cell["row"].toInt()).arg(cell["col"].toInt()).arg(cell["message"].toString()).arg(cell["code"].toString()));
        }
        for(int i=0;i<qMin(10,int(dateExamples.size()));++i) {
            const auto cell=dateExamples[i].toObject(); report.append(tr("CSV row %1, column %2: %3 → %4")
                .arg(cell["row"].toInt()).arg(cell["col"].toInt()).arg(cell["source"].toString()).arg(cell["result"].toString()));
        }
        QMessageBox review(QMessageBox::Question,tr("Review CSV import"),
            tr("Import %1 cells at %2?").arg(preview["cells"].toInt()).arg(targetName),
            QMessageBox::Yes|QMessageBox::Cancel,this);
        connect(m_client,&RestClient::configured,&review,&QDialog::reject);
        // This review has a custom column-type action; keep its button identity
        // and disabled Apply state in the Qt widget on every platform.
        review.setOption(QMessageBox::Option::DontUseNativeDialog);
        review.setTextFormat(Qt::PlainText); review.setDefaultButton(QMessageBox::Cancel);
        QString summary=tr("%1 converted values; %2 conversion errors.\n%3 ambiguous slash dates use your selected date order. Dates/times retain native ISO types.\n\nPreview (first 2 rows / 4 columns, 40 characters per field):\n%4\n\nOpen Details for encoding, column types, conversion issues and more preview rows.")
            .arg(preview["converted_cells"].toInt()).arg(preview["conversion_errors"].toInt())
            .arg(preview["ambiguous_dates"].toInt()).arg(shortLines.join('\n'));
        review.setInformativeText(summary);
        review.setDetailedText(report.join('\n')+tr("\n\nPreview (first 8 rows/columns, 120 characters per field):\n")+lines.join('\n'));
        review.button(QMessageBox::Yes)->setText(tr("Import"));
        auto *typesButton=review.addButton(tr("Column types…"),QMessageBox::ActionRole); typesButton->setObjectName("csvTypesButton");
        typesButton->setEnabled(preview["columns"].toInt()>0 && !request.contains("temporal_schema"));
        const bool canImport=preview["can_import"].toBool(); review.button(QMessageBox::Yes)->setEnabled(canImport);
        const auto choice=review.exec();
        if (!validTarget()) { releasePreview(); issue("CSV import target changed; import cancelled."); return; }
        if(review.clickedButton()==typesButton) {
            csvTypesDialog(request,preview);
            if (!validTarget()) { releasePreview(); issue("CSV import target changed; import cancelled."); return; }
            releasePreview(); previewCsv(request,target); return;
        }
        releasePreview();
        if (choice != QMessageBox::Yes || !canImport) return;
        QJsonArray edits;
        for (int r=0; r<rows.size(); ++r) {
            auto values = rows[r].toArray();
            const auto typedRow=r<inputs.size()?inputs[r].toArray():QJsonArray{};
            for (int c=0; c<values.size(); ++c) {
                auto item=c<typedRow.size()?typedRow[c].toObject():QJsonObject{};
                if(item.isEmpty()) item={{"source",values[c]},{"kind","text"}};
                item["row"]=row+r; item["col"]=col+c; edits.append(item);
            }
        }
        submit({{"action", "edit"}, {"label", "Import CSV"}, {"cells", edits},
                {"workbook",target["workbook"]},{"sheet",target["sheet"]},{"expected_state",target["expected_state"]}});
    });
}

bool MainWindow::csvTypesDialog(QJsonObject &request, const QJsonObject &preview) {
    QDialog dialog(this); dialog.setWindowTitle(tr("CSV column types")); dialog.setObjectName("csvTypesDialog");
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
    QFormLayout layout(&dialog);
    QSpinBox column(&dialog); column.setObjectName("csvTypeColumn"); column.setRange(1,preview["columns"].toInt());
    QComboBox type(&dialog); type.setObjectName("csvColumnType");
    type.addItem(tr("Text (preserve exactly)"),"text"); type.addItem(tr("Number (invariant decimal)"),"number");
    type.addItem(tr("Boolean (TRUE/FALSE)"),"boolean"); type.addItem(tr("Date YYYY-MM-DD → native date"),"date_iso");
    type.addItem(tr("Date M/D/YYYY → native date"),"date_mdy"); type.addItem(tr("Date D/M/YYYY → native date"),"date_dmy"); type.addItem(tr("Time HH:MM:SS"),"time_iso"); type.addItem(tr("Datetime YYYY-MM-DDTHH:MM:SS"),"datetime_iso");type.addItem(tr("Date in conversion profile"),"date_locale");type.addItem(tr("Datetime in conversion profile"),"datetime_locale");type.addItem(tr("Timestamp normalized to UTC"),"timestamp_utc");
    QCheckBox header(tr("First record is a header; keep it as Text"),&dialog); header.setObjectName("csvHeader");
    header.setChecked(request["header"].toBool());
    QComboBox profile(&dialog);profile.setObjectName("csvLocaleProfile");for(const auto &value:QStringList{"invariant","en_US","de_DE","fr_FR"})profile.addItem(value,value);profile.setCurrentIndex(qMax(0,profile.findData(request["locale"].toString("invariant"))));layout.addRow(tr("Explicit conversion profile"),&profile);
    QLabel sample(&dialog); sample.setTextFormat(Qt::PlainText); sample.setWordWrap(true);
    QJsonObject types=request["column_types"].toObject();
    auto load=[&] {
        QSignalBlocker blocker(&type); const auto kind=types.value(QString::number(column.value())).toString("text");
        type.setCurrentIndex(qMax(0,type.findData(kind)));
        QStringList values; const auto rows=preview["rows"].toArray();
        for(int r=0;r<qMin(4,int(rows.size()));++r) {
            const auto fields=rows[r].toArray();
            values.append(column.value()<=fields.size()?fields[column.value()-1].toString().left(120):QString{});
        }
        sample.setText(tr("Source sample:\n%1").arg(values.join('\n')));
    };
    connect(&column,&QSpinBox::valueChanged,&dialog,[&]{load();});
    connect(&type,&QComboBox::currentIndexChanged,&dialog,[&]{
        const auto key=QString::number(column.value()),kind=type.currentData().toString();
        if(kind=="text") types.remove(key); else types[key]=kind;
    });
    layout.addRow(&header); layout.addRow(tr("CSV column (1-based)"),&column); layout.addRow(tr("Type"),&type); layout.addRow(&sample);
    QLabel note(tr("Unspecified columns remain Text. Dates/times retain native ISO types. Empty converted fields become blank. Invalid conversions block Apply; review the result before importing."),&dialog);
    note.setWordWrap(true); layout.addRow(&note);
    QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog); layout.addRow(&buttons);
    connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept); connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    load();
    if(dialog.exec()!=QDialog::Accepted) return false;
    request["column_types"]=types; request["header"]=header.isChecked();request["locale"]=profile.currentData().toString(); return true;
}

void MainWindow::exportCsvTo(const QString &path, QJsonObject target) {
    if (m_busy || path.isEmpty()) return;
    if (target.isEmpty()) {
        target=selectedRange(); if (target.isEmpty()) return;
        target=targetContext(target);
    }
    if(intersectsHidden(target["r1"].toInt(1),target["c1"].toInt(1),target["r2"].toInt(target["r1"].toInt(1)),target["c2"].toInt(target["c1"].toInt(1)))) {issue("Show hidden cells in the export rectangle first."); return;}
    if (!matchesTarget(target)) { issue("Reviewed export inputs changed. Review the selection again."); return; }
    auto range=target; range.remove("workbook"); range.remove("expected_state");
    const auto workbookPath=m_info["path"].toString();
    if (conflictsWithNative(path,workbookPath)) { issue("CSV destination is the open native workbook or one of its SQLite recovery files. Choose a different file."); return; }
    range["sheet"] = m_model->sheet(); setBusy(true, "Exporting consistent values…");
    m_client->requestInSession(base()+"/export/csv", range, [this, path, workbookPath, target](QJsonObject result, QString error) {
        setBusy(m_client->url().isEmpty(), error.isEmpty() ? "CSV snapshot ready" : "Export blocked");
        if (!error.isEmpty()) { issue(error); return; }
        if (!matchesTarget(target) || result["state"]!=target["expected_state"]) { issue("Reviewed export inputs changed. Export cancelled."); return; }
        if (conflictsWithNative(path,workbookPath)) { issue(ExportWriter::conflictMessage()); return; }
        CsvExport::Snapshot snapshot;
        if(!CsvExport::decode(result,snapshot)) { issue(CsvExport::invalidSnapshot()); return; }
        QString failure;
        if(!CsvExport::save(path,snapshot,workbookPath,failure)) issue(failure);
        else m_status->setText(result.contains("temporal_schema")?"CSV and date/time companion exported":"CSV exported • Native workbook retained");
    });
}

void MainWindow::saveNamedListView(const QString &name,bool replace) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    if(!m_model->projected() || m_listSpec.isEmpty()){issue("Apply a list view before saving its criteria.");return;}
    if(!validListViewName(name)){issue("View names need 1–64 printable characters without surrounding spaces.");return;}
    if(m_namedViews.contains(name) && !replace){issue("A view with this name already exists. Choose another name or explicitly replace it.");return;}
    QJsonObject scope;if(!normalizedListView(m_listSpec,scope)){issue("These list criteria cannot be saved by the desktop tier.");return;}
    const auto target=targetContext();const auto criteria=m_listSpec;captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(target) || !m_model->projected() || criteria!=m_listSpec)return;
    auto views=m_namedViews;views[name]=scope;if(views.size()>16 || QJsonDocument(views).toJson(QJsonDocument::Compact).size()>128*1024){issue("Saved views exceed 16 names or 128 KiB total. Remove a view or narrow its criteria.");return;}
    m_namedViews=views;saveViewState();m_status->setText("Named list view saved on this computer • Source coordinates; criteria only");
}

void MainWindow::applyNamedListView(const QString &name) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    QJsonObject scope;if(!m_namedViews.contains(name) || !normalizedListView(m_namedViews.value(name).toObject(),scope)){issue("Saved list view is unavailable or invalid.");return;}
    scope=targetContext(scope);const auto saved=m_namedViews.value(name);const auto key=m_viewKey;const auto service=m_client->url();
    captureGridDraft(false);if(!resolveDraft())return;
    if(service!=m_client->url() || m_busy || !matchesTarget(scope) || key!=m_viewKey || saved!=m_namedViews.value(name))return;
    ListCriteriaDialog dialog(scope,this);dialog.setWindowTitle(tr("Apply saved view: %1 (review source coordinates)").arg(name));
    if(dialog.exec()==QDialog::Accepted && service==m_client->url() && !m_busy && key==m_viewKey && matchesTarget(scope) && saved==m_namedViews.value(name))showList(dialog.scope());
}

void MainWindow::removeNamedListView(const QString &name) {
    if(m_busy || m_unknown || m_info.isEmpty() || !m_namedViews.contains(name))return;
    m_namedViews.remove(name);saveViewState();m_status->setText("Named list view deleted on this computer • Current projection retained");
}

void MainWindow::namedListDialog(int action) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    const auto target=targetContext();const auto key=m_viewKey;const auto views=m_namedViews;bool ok=false;QString name;
    if(action==0) {
        if(!m_model->projected()){issue("Apply a list view before saving it.");return;}
        name=QInputDialog::getText(this,tr("Save named list view on this computer"),tr("Name (source coordinates and criteria; at most 16 views per sheet)"),QLineEdit::Normal,{},&ok).trimmed();
    } else {if(views.isEmpty()){issue("No named list views saved for this sheet on this computer.");return;}name=QInputDialog::getItem(this,action==1?tr("Apply named list view"):tr("Delete named list view"),tr("Saved view"),views.keys(),0,false,&ok);}
    if(!ok || name.isEmpty() || m_busy || !matchesTarget(target) || m_viewKey!=key || m_namedViews!=views)return;
    if(action==0){bool replace=false;if(views.contains(name)){replace=QMessageBox::question(this,tr("Replace named view"),tr("Replace the saved criteria for %1?").arg(name),QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel)==QMessageBox::Yes;if(!replace || !matchesTarget(target) || key!=m_viewKey || views!=m_namedViews)return;}saveNamedListView(name,replace);}
    else if(action==1)applyNamedListView(name);else removeNamedListView(name);
}

void MainWindow::listDialog() {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    auto scope=m_model->projected()?m_listSpec:selectedRange();if(scope.isEmpty())return;
    if(!m_model->projected())scope["header"]=true;
    const int r1=scope["r1"].toInt(1),c1=scope["c1"].toInt(1);
    scope["r1"]=r1;scope["c1"]=c1;scope["r2"]=scope["r2"].toInt(r1);scope["c2"]=scope["c2"].toInt(c1);
    scope=targetContext(scope);captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(scope)){issue("List inputs changed. Review the source scope again.");return;}
    for(const auto &value:scope["filters"].toArray())if(value.toObject()["value"].isString() && value.toObject()["value"].toString().toUtf8().size()>65536){issue("This filter value exceeds the desktop editor's 64 KiB limit. Clear the list or manage its criteria through REST.");return;}
    ListCriteriaDialog dialog(scope,this);if(dialog.exec()==QDialog::Accepted)showList(dialog.scope());
}

void MainWindow::updateListSummary() {
    if (!m_filterBanner || !m_listSummary) return;
    const bool visible = !m_busy && !sheetCovered() && m_model->projected() && !m_listSpec.isEmpty();
    if (!visible) {
        m_filterBanner->clearBanner();
        m_listSummary->setToolTip({});
        m_listSummary->setAccessibleName(tr("Active sort and filter criteria"));
        return;
    }
    const auto spec=m_listSpec;QStringList keys,filters;
    for(const auto &value:spec["sort"].toArray()){const auto key=value.toObject();keys.append(SheetModel::columnName(key["col"].toInt())+(key["descending"].toBool()?QString("↓"):QString("↑")));}
    for(const auto &value:spec["filters"].toArray()) {
        const auto filter=value.toObject();const QJsonValue scalar=filter.contains("value")?filter["value"]:QJsonValue(QJsonValue::Null);
        const QString type=filter.contains("value_kind")?filter["value_kind"].toString():scalar.isNull()?"NULL":scalar.isBool()?"Boolean":scalar.isDouble()?"Number":"Text";
        const auto encoded=QString::fromUtf8(QJsonDocument(QJsonArray{scalar}).toJson(QJsonDocument::Compact));
        filters.append(SheetModel::columnName(filter["col"].toInt())+" "+filter["op"].toString()+" "+type+" "+encoded.mid(1,encoded.size()-2).left(120));
    }
    const auto range=tr("%1%2:%3%4").arg(SheetModel::columnName(spec["c1"].toInt())).arg(spec["r1"].toInt()).arg(SheetModel::columnName(spec["c2"].toInt())).arg(spec["r2"].toInt());
    const auto text=tr("List %1 • Header %2 • Sort %3 • Filters (AND): %4").arg(range,spec["header"].toBool()?tr("yes"):tr("no"),keys.isEmpty()?tr("source order"):keys.join(", "),filters.isEmpty()?tr("none"):filters.join("; "));
    const auto tooltip=QStringLiteral("<qt>%1</qt>").arg((text+tr("\nValues are previewed to 120 characters. Open Sort/filter to inspect or edit full criteria. Local hiding is separate from these source criteria.")).toHtmlEscaped().replace(QLatin1Char('\n'),QStringLiteral("<br>")));
    m_filterBanner->showBanner(
        InlineBanner::Tone::Filter,
        QStringLiteral("sort_filter"),
        text,
        {
            {QStringLiteral("edit"), tr("Edit Criteria…"), QStringLiteral("editFilterBannerButton")},
            {QStringLiteral("clear"), tr("Clear Filter"), QStringLiteral("clearFilterBannerButton")},
        });
    m_listSummary->setToolTip(tooltip);
    m_listSummary->setAccessibleName(tr("Active sort and filter criteria"));
}

void MainWindow::showList(QJsonObject scope) {
    if (m_busy || m_unknown) return;
    const auto defaults=targetContext();
    for (auto field=defaults.begin(); field!=defaults.end(); ++field)
        if (!scope.contains(field.key())) scope[field.key()]=field.value();
    captureGridDraft(false);if (!resolveDraft()) return;
    if (!matchesTarget(scope)) { issue("Reviewed list inputs changed. Review the scope again."); return; }
    scope.remove("workbook"); scope.remove("expected_state"); scope.remove("sheet");
    m_listSpec=scope; applyList();
}

void MainWindow::applyList() {
    if (m_listSpec.isEmpty()) return;
    const auto selected=m_grid->currentIndex();
    const int selectedRow=selected.isValid()?m_model->sourceRow(selected.row()):-1;
    const int selectedColumn=selected.isValid()?selected.column():0;
    const QString workbook=m_info["id"].toString(),sheet=m_model->sheet();const auto service=m_client->url();
    auto request = m_listSpec; request["sheet"] = m_model->sheet(); setBusy(true, "Evaluating full list scope…");
    m_client->request(base()+"/list", request, [this,selectedRow,selectedColumn,workbook,sheet,service](QJsonObject result, QString error) {
        if(m_info["id"].toString()!=workbook || m_model->sheet()!=sheet || m_client->url()!=service)return;
        if (!error.isEmpty() || result["state"] != m_info["state"]) {
            const bool stale=error.isEmpty();m_listSpec={};
            m_model->bind(m_info["id"].toString(),sheet,m_info["state"].toString(),m_info["readonly"].toBool());restoreViewState();fetchSheetGeometry();
            m_grid->setCurrentIndex(m_model->index(qMax(0,selectedRow),selectedColumn));setBusy(false,"List not applied • Source sheet");
            issue(stale?"List inputs changed. Refreshing source data; review the scope again.":error);
            if(stale)refresh();else emit workbookReady();return;
        }
        const auto scope=result["scope"].toArray();
        if(scope.size()==4){m_listSpec["r1"]=scope[0];m_listSpec["c1"]=scope[1];m_listSpec["r2"]=scope[2];m_listSpec["c2"]=scope[3];}
        m_listSpec["header"]=m_listSpec["header"].toBool(false);
        QList<int> rows; for (const auto &row : result["rows"].toArray()) rows.append(row.toInt()-1);
        m_model->setProjection(rows);
        restoreViewState();
        if (!rows.isEmpty()) m_grid->setCurrentIndex(m_model->index(qMax(0,m_model->viewRow(selectedRow)),selectedColumn));
        setBusy(false, tr("List view • %1 / %2 records • Edits target original source rows • Clear list view to restore sheet")
            .arg(result["matching"].toInt()).arg(result["total"].toInt()));
        applyEnterNavigation();
        syncSource(); syncCommentsPanel(false); emit workbookReady();
    });
}

void MainWindow::queueSummary() {
    if(!m_summary || !m_summaryTimer)return;
    QJsonObject key;QString reason;
    if(m_busy || m_unknown || m_info.isEmpty())reason=tr("Summary unavailable while workbook state is changing.");
    else if(sheetCovered())reason=tr("Return to a sheet to summarize its cells.");
    else if(m_model->projected())reason=tr("Clear the list view to summarize one source rectangle.");
    else {
        const auto ranges=m_grid->selectionModel()->selection();
        if(ranges.size()!=1)reason=tr("Select one rectangle to summarize stored cells.");
        else {
            const auto &range=ranges.first();
            if(qint64(range.height())*range.width()>10000)reason=tr("Summary selection exceeds 10,000 cells.");
            else if(intersectsHidden(range.top()+1,range.left()+1,range.bottom()+1,range.right()+1))reason=tr("Show hidden cells in this rectangle before summarizing it.");
            else key=targetContext({{"r1",range.top()+1},{"c1",range.left()+1},{"r2",range.bottom()+1},{"c2",range.right()+1}});
        }
    }
    if(!key.isEmpty() && key==m_summaryKey)return;
    ++m_summaryGeneration;m_summaryTimer->stop();m_summaryKey=key;
    if(key.isEmpty()) {m_summary->setText(tr("Summary unavailable"));m_summary->setToolTip(plainToolTip(reason));return;}
    m_summary->setText(tr("Summary…"));m_summary->setToolTip(tr("Reading stored selection; unsubmitted drafts are excluded."));m_summaryTimer->start();
}

void MainWindow::requestSummary() {
    const auto key=m_summaryKey;const auto generation=m_summaryGeneration;
    if(key.isEmpty() || m_busy || m_unknown || m_summaryInFlight || !matchesTarget(key))return;
    m_summaryInFlight=true;const auto flight=++m_summaryFlight;
    auto request=key;request.remove("workbook");request.remove("expected_state");
    m_client->request(base()+"/summary",request,[this,key,generation,flight](QJsonObject result,QString error){
        if(flight!=m_summaryFlight)return;
        m_summaryInFlight=false;
        if(generation!=m_summaryGeneration || key!=m_summaryKey || m_busy || m_unknown || !matchesTarget(key)) {
            if(!m_summaryKey.isEmpty() && !m_busy && !m_unknown)m_summaryTimer->start();
            return;
        }
        if(!error.isEmpty()) {m_summary->setText(tr("Summary unavailable"));m_summary->setToolTip(plainToolTip(error));return;}
        if(!result["state"].isString()) {
            m_summary->setText(tr("Summary unavailable"));m_summary->setToolTip(tr("Invalid selection summary response."));return;
        }
        if(result["state"]!=key["expected_state"]) {
            m_summary->setText(tr("Summary unavailable"));m_summary->setToolTip(tr("Stored data changed. Refreshing the workbook."));
            m_model->externalChange();return;
        }
        const QJsonArray rectangle{key["r1"],key["c1"],key["r2"],key["c2"]};
        const bool unavailable=result["error_count"].toInt()>0 || result["numeric_error"].isString();
        if((!unavailable && (!result["sum"].isDouble() || (result["numeric_count"].toInt()>0 && !result["average"].isDouble())))
            || result["sheet"]!=key["sheet"] || result["range"].toArray()!=rectangle || !result["count"].isDouble()
            || !result["numeric_count"].isDouble() || !result["selected_cells"].isDouble() || !result["error_count"].isDouble()
            || !(result["sum"].isDouble() || result["sum"].isNull()) || !(result["average"].isDouble() || result["average"].isNull())
            || !(result["numeric_error"].isString() || result["numeric_error"].isNull())) {
            m_summary->setText(tr("Summary unavailable"));m_summary->setToolTip(tr("Invalid selection summary response."));return;
        }
        QString text;
        if(result["error_count"].toInt()>0 || !result["numeric_error"].isNull())
            text=tr("Count %1 • Sum/average unavailable").arg(result["count"].toInt());
        else text=tr("Count %1 • Sum %2 • Average %3").arg(result["count"].toInt())
            .arg(QString::number(result["sum"].toDouble(),'g',12))
            .arg(result["average"].isNull()?tr("—"):QString::number(result["average"].toDouble(),'g',12));
        m_summary->setText(text);
        m_summary->setToolTip(text+tr("\n%1 selected cells; %2 numeric values; %3 formula errors. Stored values, excluding unsubmitted drafts; Text/Booleans excluded from numeric summary. Percentage fractions stay unscaled.")
            .arg(result["selected_cells"].toInt()).arg(result["numeric_count"].toInt()).arg(result["error_count"].toInt())
            +(result["numeric_error"].isString()?tr("\nNumeric subtotal overflow (#NUM!)."):QString()));
    });
}

void MainWindow::traceFormula(const QString &direction) {
    if(m_busy || m_traceReviewPending || m_unknown || m_info.isEmpty() || m_model->projected())return;
    const auto current=QPersistentModelIndex(m_grid->currentIndex());if(!current.isValid())return;
    const auto scope=targetContext();const auto service=m_client->url();captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(scope) || m_grid->currentIndex()!=current)return;
    auto request=scope;request.remove("workbook");request["row"]=current.row()+1;request["col"]=current.column()+1;request["direction"]=direction;
    setBusy(true,"Tracing stored formula references…");
    m_client->request(base()+"/trace",request,[this,scope,service,current,direction](QJsonObject result,QString error){
        if(service!=m_client->url() || scope["workbook"]!=m_info["id"])return;
        setBusy(false);
        bool editor=false;for(auto *view:m_frozenTop->views())if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))editor|=delegate->hasEditor();
        if(auto *delegate=dynamic_cast<CellDelegate *>(m_grid->itemDelegate()))editor|=delegate->hasEditor();
        if(!matchesTarget(scope) || m_grid->currentIndex()!=current || m_model->projected() || m_source->isModified() || editor)return;
        if(!error.isEmpty()){issue(error);return;}
        if(result["state"]!=scope["expected_state"] || result["sheet"]!=scope["sheet"] || result["row"].toInt()!=current.row()+1 || result["col"].toInt()!=current.column()+1 || result["direction"].toString()!=direction || result["semantics"]!="direct_syntactic" || !result["targets"].isArray() || !result["issues"].isArray() || result["targets"].toArray().size()>1000 || result["issues"].toArray().size()>1000){issue("Invalid formula trace response. Refresh and try again.");return;}
        for(const auto &value:result["targets"].toArray())if(!value.isObject() || !validTraceTarget(value.toObject(),m_info["sheets"].toArray())){issue("Invalid formula trace target. Refresh and try again.");return;}
        QDialog dialog(this);dialog.setObjectName("formulaTraceDialog");dialog.setWindowTitle(direction=="precedents"?tr("Direct precedents"):tr("Direct dependents"));dialog.resize(620,520);auto *layout=new QVBoxLayout(&dialog);
        auto *description=new QLabel(tr("Direct stored references, including unexecuted branches. Go to selected shows the first cell of a range and reveals its row and column if hidden."),&dialog);description->setWordWrap(true);layout->addWidget(description);
        auto *details=new QPlainTextEdit(&dialog);details->setObjectName("formulaTraceDetails");details->setReadOnly(true);details->setMaximumHeight(130);QStringList lines;
        for(const auto &value:result["targets"].toArray()){const auto target=value.toObject();lines.append(target["sheet_name"].toString()+"!"+target["address"].toString());}
        if(lines.isEmpty())lines.append(tr("No direct references found."));
        for(const auto &value:result["issues"].toArray()){const auto problem=value.toObject();lines.append(tr("Broken reference at %1: %2").arg(problem["sheet_name"].toString()+"!"+problem["address"].toString(),problem["message"].toString()));}
        details->setPlainText(lines.join('\n'));layout->addWidget(details);
        auto *targets=new QListWidget(&dialog);targets->setObjectName("traceTargets");targets->setAccessibleName(tr("Navigable trace targets"));for(const auto &value:result["targets"].toArray()){const auto target=value.toObject();auto *item=new QListWidgetItem(target["sheet_name"].toString()+"!"+target["address"].toString(),targets);item->setData(Qt::UserRole,QVariant::fromValue(target));}layout->addWidget(targets,1);if(targets->count())targets->setCurrentRow(0);
        auto *buttons=new QDialogButtonBox(QDialogButtonBox::Close,&dialog);auto *go=buttons->addButton(tr("Go to selected"),QDialogButtonBox::ActionRole);go->setObjectName("traceGoButton");go->setEnabled(targets->count()>0);QJsonObject chosen;
        connect(go,&QPushButton::clicked,&dialog,[&]{if(auto *item=targets->currentItem()){chosen=item->data(Qt::UserRole).toJsonObject();dialog.accept();}});connect(targets,&QListWidget::itemDoubleClicked,&dialog,[go]{go->click();});connect(buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);layout->addWidget(buttons);
        // A pending hide/resize would commit a new workbook state inside
        // the modal event loop, expiring the trace before Go can use it.
        m_traceReviewPending=true;
        const auto accepted=dialog.exec()==QDialog::Accepted;
        m_traceReviewPending=false;
        if(accepted && !chosen.isEmpty())navigateTrace(chosen,scope);
    });
}

void MainWindow::navigateTrace(const QJsonObject &target,const QJsonObject &scope) {
    if(m_busy || m_unknown || !matchesTarget(scope) || m_model->projected() || m_source->isModified() || !validTraceTarget(target,m_info["sheets"].toArray()))return;
    const auto current=QPersistentModelIndex(m_grid->currentIndex());const auto generation=m_navigationGeneration,editorGeneration=m_referenceGeneration;const auto service=m_client->url();
    m_status->setText("Checking trace navigation…");
    m_traceReviewPending=true;
    m_client->requestInSession(base(),{},[this,target,scope,current,generation,editorGeneration,service](QJsonObject info,QString error){
        m_traceReviewPending=false;
        if(info["code"]=="SERVICE_CHANGED")return;
        if(service!=m_client->url() || generation!=m_navigationGeneration || editorGeneration!=m_referenceGeneration)return;
        bool editor=false;auto views=m_frozenTop->views();views.append(m_grid);for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))editor|=delegate->hasEditor();
        if(m_busy || m_unknown || !matchesTarget(scope) || m_grid->currentIndex()!=current || m_model->projected() || m_source->isModified() || m_address->isModified() || editor)return;
        if(!error.isEmpty() || info["id"]!=scope["workbook"] || info["state"]!=scope["expected_state"] || !validTraceTarget(target,info["sheets"].toArray())){issue(error.isEmpty()?"Trace results expired. Refresh and trace again.":error);return;}
        int tab=-1;for(int i=0;i<m_tabs->count();++i)if(m_tabs->tabData(i).toString()==target["sheet"].toString())tab=i;if(tab<0){issue("Trace target sheet is unavailable. Refresh and trace again.");return;}
        m_tabs->setCurrentIndex(tab);if(m_model->sheet()!=target["sheet"].toString())return;
        const int row=target["r1"].toInt()-1,col=target["c1"].toInt()-1;
        const bool rowShown=m_presentation.isRowHidden(row), columnShown=m_presentation.isColumnHidden(col);
        if(rowShown || columnShown){
            m_presentation.unhideRow(row); m_presentation.unhideColumn(col);
            syncPresentationMirrors(); applyVisibility(); saveViewState(); scheduleNativePresentationCommit();
        }
        const auto cell=m_model->index(row,col);m_grid->setCurrentIndex(cell);m_grid->selectionModel()->select(cell,QItemSelectionModel::ClearAndSelect);m_grid->scrollTo(cell);m_frozenTop->focusCurrent();m_status->setText(tr("Trace target %1!%2 • Showing the first cell").arg(target["sheet_name"].toString(),target["address"].toString()));
    },false);
}

void MainWindow::clearFindResults() {
    ++m_findGeneration;m_findLoading=false;m_findScope={};m_findMatches={};m_findIndex=-1;m_findTotal=0;m_findPageOffset=0;
    if(m_findNext)m_findNext->setEnabled(false);
    if(m_findPrevious)m_findPrevious->setEnabled(false);
}

bool MainWindow::validFindPage(const QJsonObject &result,const QJsonObject &scope,int offset) const {
    auto integer=[](QJsonValue value,int low,int high){return value.isDouble() && value.toDouble()==value.toInt(-1) && value.toInt()>=low && value.toInt()<=high;};
    if(result["state"]!=scope["expected_state"] || !integer(result["count"],0,10000) || !integer(result["offset"],offset,offset) || !integer(result["limit"],500,500) || !result["matches"].isArray())return false;
    const auto matches=result["matches"].toArray();if(matches.size()!=qMin(500,qMax(0,result["count"].toInt()-offset)))return false;
    int lastRow=0,lastCol=0;
    for(const auto &value:matches){const auto cell=value.toObject();if(!value.isObject() || !integer(cell["row"],scope["r1"].toInt(),scope["r2"].toInt()) || !integer(cell["col"],scope["c1"].toInt(),scope["c2"].toInt()))return false;
        const int row=cell["row"].toInt(),col=cell["col"].toInt();if(row<lastRow || (row==lastRow && col<=lastCol))return false;lastRow=row;lastCol=col;
    }
    return true;
}

void MainWindow::showFindMatch(int index) {
    const int local=index-m_findPageOffset;if(local<0 || local>=m_findMatches.size())return;
    const auto match=m_findMatches[local].toObject();const int row=match["row"].toInt(),col=match["col"].toInt();
    if(intersectsHidden(row,col,row,col)){issue("The next match is hidden. Show its row/column before navigating to it.");return;}
    const auto cell=m_model->index(row-1,col-1);m_grid->setCurrentIndex(cell);m_grid->selectionModel()->select(cell,QItemSelectionModel::ClearAndSelect);if(m_grid->currentIndex()!=cell)return;
    m_findIndex=index;m_frozenTop->focusCurrent();m_status->setText(tr("Find %1 of %2 matches • Wraparound within searched selection").arg(index+1).arg(m_findTotal));
}

void MainWindow::navigateFind(int direction) {
    if(m_busy || m_unknown || m_findLoading || m_findTotal<=0)return;
    if(m_model->projected() || !matchesTarget(m_findScope)){clearFindResults();issue("Find results expired. Search the selection again.");return;}
    const auto scope=m_findScope;captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || m_unknown || !matchesTarget(scope) || scope!=m_findScope){clearFindResults();return;}
    const int next=m_findIndex<0?(direction<0?m_findTotal-1:0):(m_findIndex+direction+m_findTotal)%m_findTotal;
    if(next>=m_findPageOffset && next<m_findPageOffset+m_findMatches.size()){showFindMatch(next);return;}
    const int offset=(next/500)*500;const auto generation=m_findGeneration;const auto service=m_client->url();const auto current=QPersistentModelIndex(m_grid->currentIndex());const auto selection=m_grid->selectionModel()->selection();
    m_findLoading=true;m_findNext->setEnabled(false);m_findPrevious->setEnabled(false);m_status->setText("Loading next Find page…");auto request=scope;request.remove("workbook");request["offset"]=offset;request["limit"]=500;
    m_client->request(base()+"/find",request,[this,scope,generation,service,current,selection,offset,next](QJsonObject result,QString error){
        if(generation!=m_findGeneration || service!=m_client->url())return;
        m_findLoading=false;
        if(m_busy || m_unknown || m_model->projected() || !matchesTarget(scope) || scope!=m_findScope){clearFindResults();return;}
        if(!error.isEmpty() || !validFindPage(result,scope,offset) || result["count"].toInt()!=m_findTotal){clearFindResults();issue(error.isEmpty()?"Find results changed or the page is invalid. Refresh and search again.":error);return;}
        m_findNext->setEnabled(true);m_findPrevious->setEnabled(true);
        bool editor=false;auto views=m_frozenTop->views();views.append(m_grid);for(auto *view:views)if(auto *delegate=dynamic_cast<CellDelegate *>(view->itemDelegate()))editor|=delegate->hasEditor();
        if(m_grid->currentIndex()!=current || m_grid->selectionModel()->selection()!=selection || m_source->isModified() || editor){m_status->setText("Find navigation cancelled • Selection or draft changed");return;}
        m_findMatches=result["matches"].toArray();m_findPageOffset=offset;showFindMatch(next);
    });
}

void MainWindow::findDialog(bool replace) {
    if(m_busy || m_unknown || m_info.isEmpty())return;
    auto scope = selectedRange(); if (scope.isEmpty()) return;
    scope=targetContext(scope);
    const auto workbook=m_info["id"].toString();const auto service=m_client->url();
    captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || !matchesTarget(scope)) {issue("Search target changed. Review the scope again.");return;}
    bool ok;
    auto needle = QInputDialog::getText(this, tr("Find in selected rectangle"), tr("Case-sensitive text"), QLineEdit::Normal, {}, &ok);
    if (!ok || needle.isEmpty()) return;
    auto field = QInputDialog::getItem(this, tr("Search field"), tr("Search"), {tr("Stored input / formula source"), tr("Displayed value")}, 0, false, &ok);
    if (!ok) return;
    if (m_busy || service!=m_client->url() || workbook!=m_info["id"].toString() || scope["expected_state"]!=m_info["state"]
        || scope["sheet"].toString()!=m_model->sheet()) { issue("Search inputs changed. Refresh and review the scope again."); return; }
    scope["needle"] = needle; scope["field"] = field == tr("Displayed value") ? "display" : "source";
    setBusy(true, "Finding within declared scope…");
    const auto generation=m_findGeneration;
    auto request=scope; request.remove("workbook");request["offset"]=0;request["limit"]=500;
    m_client->request(base()+"/find", request, [this, scope, replace, workbook,generation,service](QJsonObject result, QString error) mutable {
        if (generation!=m_findGeneration || service!=m_client->url() || m_info["id"].toString()!=workbook) return;
        setBusy(false);
        if (!error.isEmpty()) { issue(error); return; }
        if (result["state"] != scope["expected_state"] || result["state"]!=m_info["state"]
            || scope["sheet"].toString()!=m_model->sheet()) { issue("Search inputs changed. Refresh and review the scope again."); return; }
        if(!validFindPage(result,scope,0)){issue("Invalid Find page. Refresh and search again.");return;}
        QStringList locations; for (const auto &value : result["matches"].toArray()) locations.append(value.toObject()["address"].toString());
        issue(tr("%1 matching cells: %2%3").arg(result["count"].toInt()).arg(locations.join(", ")).arg(result["truncated"].toBool() ? " (first 500 shown)" : ""));
        if(!replace) {
            m_findScope=scope;m_findMatches=result["matches"].toArray();m_findTotal=result["count"].toInt();m_findIndex=-1;m_findPageOffset=0;
            m_findNext->setEnabled(!m_findMatches.isEmpty());m_findPrevious->setEnabled(!m_findMatches.isEmpty());
            if(!m_findMatches.isEmpty())navigateFind(1);
            return;
        }
        if(result["count"].toInt()==0)return;
        bool ok; auto replacement = QInputDialog::getText(this, tr("Replace all"), tr("Replacement text"), QLineEdit::Normal, {}, &ok);
        if (!ok) return;
        if (QMessageBox::question(this, tr("Review Replace All"), tr("Replace text in %1 matching cells as one atomic operation? Required rules can reject the entire change. Formula result replacement is blocked; use formula source to edit a formula.").arg(result["count"].toInt())) != QMessageBox::Yes) return;
        scope["replacement"] = replacement; scope["action"] = "replace_all"; scope["label"] = "Replace all"; submit(scope);
    });
}

void MainWindow::closeEvent(QCloseEvent *event) {
    if (m_presentationCommitTimer) m_presentationCommitTimer->stop();
    m_presentationDirty = false;
    m_headerResizeDirty = false;
    if(m_allowJobClose){
        if(!m_workspace->resolveDrafts()){m_allowJobClose=false;event->ignore();return;}
        stopCalculationStatusPolling(false);
        m_workspace->commitDiscard();m_workspace->close();m_shuttingDown=true;event->accept();return;
    }
    if(m_queryClosing){event->ignore();return;}
    const bool skipQueryCleanup=m_skipQueryCleanup;m_skipQueryCleanup=false;
    if(!skipQueryCleanup && !m_released && m_relational->hasQueryJob()){
        event->ignore();m_queryClosing=true;m_relational->closeQuery([this](QString error){m_queryClosing=false;if(!error.isEmpty()){
            const auto draft=m_relational->queryDraft();const auto job=draft["query_job"].toString();if(!preserveJobRecovery(m_info,job,{{"kind","read-only query"},{"error",error},{"query_draft",draft}}))return;
            QMessageBox review(QMessageBox::Warning,tr("Close with unconfirmed query cleanup?"),tr("Query cancellation or private storage release was not confirmed. The query is read-only. Keep its job ID and recovery record before closing.\nWorkbook: %1\nQuery: %2\nRecovery: %3\n%4").arg(m_info["path"].toString(),job,m_jobRecoveryRecord,error),QMessageBox::Yes|QMessageBox::Cancel,this);review.setObjectName("unconfirmedQueryClose");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setDefaultButton(QMessageBox::Cancel);if(review.exec()!=QMessageBox::Yes)return;m_skipQueryCleanup=true;
        }close();});return;
    }
    if(m_jobClosing){event->ignore();return;}
    if(!m_activeOperationJob.isEmpty()){
        event->ignore();
        const auto answer=QMessageBox::warning(this,tr("Cancel job and close?"),tr("Request cancellation of job %1, inspect its outcome, then release this window's workbook handle? Committed batches remain stored.\nWorkbook: %2").arg(m_activeOperationJob,m_info["path"].toString()),QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel);
        if(answer!=QMessageBox::Yes)return;
        const auto workbook=m_info;const auto job=m_activeOperationJob;const auto session=m_client->generation();
        stopCalculationStatusPolling(false);
        m_jobClosing=true;m_releasing=true;setBusy(true,"Cancelling job and confirming handle release…");
        auto *closer=new JobCloser(m_client,base(),job,m_activeJobStatus,[this,workbook,job,session](QJsonObject status,QString error){
            m_jobClosing=false;m_releasing=false;
            if(session!=m_client->generation() || workbook["id"]!=m_info["id"])error="Service or workbook changed during close; inspect the captured job.";
            if(error.isEmpty()){
                m_released=true;m_activeOperationJob.clear();
                if(!m_jobRecoveryRecord.isEmpty()){QFile::remove(m_jobRecoveryRecord);m_jobRecoveryRecord.clear();}
                m_allowJobClose=true;close();return;
            }
            setBusy(false,"Job close unresolved • Inspect retained journal");issue(error);
            if(!preserveJobRecovery(workbook,job,status))return;
            QMessageBox review(QMessageBox::Warning,tr("Close with unresolved job cleanup?"),tr("Cancellation or handle release could not be confirmed. Closing does not prove rollback or stop further commits.\nJob: %1\nWorkbook: %2\nRecovery record: %3\n\nClose anyway and inspect the retained journal before resuming?").arg(job,workbook["path"].toString(),m_jobRecoveryRecord),QMessageBox::Yes|QMessageBox::Cancel,this);
            review.setObjectName("unresolvedJobCloseReview");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setTextFormat(Qt::PlainText);review.setDefaultButton(QMessageBox::Cancel);
            if(review.exec()==QMessageBox::Yes){m_allowJobClose=true;close();}
        },this);
        closer->start();return;
    }

    if (m_unknown && !m_pendingId.isEmpty()) {
        if (!preserveUnknownOperation()) { issue("Keep the workbook path and operation ID before exiting: "+m_pendingId); event->ignore(); return; }
        const auto answer=QMessageBox::warning(this,tr("Close with an unknown operation outcome?"),
            tr("The edit may have committed. Closing does not discard stored data.\n\nWorkbook: %1\nOperation: %2\nRecovery record: %3\n\nReopen and look up this ID before retrying the edit.")
                .arg(m_info["path"].toString(),m_pendingId,m_recoveryRecord),QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel);
        if (answer==QMessageBox::Yes) {
            if(!m_workspace->resolveDrafts()){event->ignore();return;}
            stopCalculationStatusPolling(false);
            m_workspace->commitDiscard(); m_workspace->close(); m_shuttingDown=true; event->accept(); return;
        }
        event->ignore(); return;
    }
    if (!m_pendingId.isEmpty() || m_unknown || m_releasing) {
        issue("Wait for a known operation outcome before closing. Committed work remains in the native workbook."); event->ignore(); return;
    }
    if (m_largeClosing) { event->ignore(); return; }
    if (m_largeImport || m_largeExport) {
        // Release what a large import or export created on the service, as
        // Cancel does, then close. The wait is bounded like other releases.
        event->ignore();
        stopCalculationStatusPolling(false);
        m_largeClosing=true;
        auto pending=std::make_shared<int>(int(bool(m_largeImport))+int(bool(m_largeExport)));
        // Deferred: the cleanup can finish synchronously inside this closeEvent,
        // where a nested close() would be ignored and the close lost.
        const auto generation=m_client->generation();
        auto session=std::make_shared<QMetaObject::Connection>();
        auto resume=[this,session,generation]{
            if(!*session) return;
            QObject::disconnect(*session);
            QTimer::singleShot(0,this,[this,generation]{
                m_largeClosing=false;
                if(!m_unknown && m_pendingId.isEmpty() && !m_refreshing && !m_client->url().isEmpty()) setBusy(false);
                if(m_client->generation()!=generation) {
                    issue(tr("The service session changed during transfer cleanup. The window remains open."));
                    return;
                }
                close();
            });
        };
        *session=connect(m_client,&RestClient::configured,this,resume);
        auto cleaned=[pending,resume]{ if(--*pending==0) resume(); };
        QTimer::singleShot(5000,this,resume);
        // Copies: finishing resets the members these would otherwise alias.
        if (auto run=m_largeImport) finishLargeImport(run,tr("The window closed, so the import was cancelled. Nothing was imported."),cleaned);
        if (auto run=m_largeExport) finishLargeExport(run,tr("The window closed, so the export was cancelled. No file was written."),cleaned);
        return;
    }
    if(!discardQueryDraft()){event->ignore();return;}
    captureGridDraft(false);
    if(!m_relational->retainedDraft().isEmpty()){
        if(QMessageBox::question(this,tr("Discard table draft?"),tr("Discard the retained table input before closing? Stored records remain in the workbook."))!=QMessageBox::Yes){event->ignore();return;}
        m_relational->restoreDraft({});
    }
    // A Python Discard takes effect only when the close is accepted below.
    if(!m_workspace->resolveDrafts()){event->ignore();return;}
    if (m_source->isModified() || !m_recoveredDraft.isEmpty() || m_formulaCrossSheet) {
        if (m_source->isModified() || !m_recoveredDraft.isEmpty()) {
            if (QMessageBox::question(this, tr("Discard editor draft?"), tr("Discard the unsubmitted formula-bar draft? Already stored edits remain in the workbook.")) != QMessageBox::Yes) { m_workspace->keepDrafts(); event->ignore(); return; }
        }
        m_source->setModified(false); clearRecoveredDraft(); clearFormulaPointSession(true);
    }
    if (!m_options.url.isEmpty() && !m_info.isEmpty() && !m_released && m_handleGeneration==m_client->generation()) {
        const auto workbook=m_info["id"].toString();
        stopCalculationStatusPolling(false);
        m_releasing=true; setBusy(true,"Closing workbook…"); event->ignore();
        m_client->requestInSession(base()+"/close",{},[this,workbook](QJsonObject result,QString error){
            if (!m_releasing) { m_workspace->keepDrafts(); return; }
            m_releasing=false;
            if (m_info["id"].toString()!=workbook || result["code"]=="SERVICE_CHANGED") {
                m_workspace->keepDrafts();
                setBusy(m_client->url().isEmpty(),"Current workbook remains open");
                if(!error.isEmpty()) issue(error);
                return;
            }
            m_released=true; close();
        });
        return;
    }
    stopCalculationStatusPolling(false);
    m_workspace->commitDiscard();
    m_workspace->close();
    m_shuttingDown = true;
    event->accept();
}

void MainWindow::leaveFormulaForAddress() {
    if (!m_functionHelper || !m_functionHelper->isVisible() || m_formulaCrossSheet) return;
    m_sourceFormulaEditing = false;
    m_pointSpan.clear();
    hideFunctionHelper(true);
    updateLivePointVisuals();
    updateChartPassThrough();
}

bool MainWindow::discardQueryDraft(){
    if(!m_relational->hasUnsavedQuery())return true;
    QMessageBox review(QMessageBox::Question,tr("Discard SQL definition draft?"),tr("Discard the unsubmitted SQL and parameter definition? Saved native queries and stored data remain."),QMessageBox::Yes|QMessageBox::Cancel,this);review.setObjectName("discardQueryDraft");review.setOption(QMessageBox::Option::DontUseNativeDialog);review.setDefaultButton(QMessageBox::Cancel);
    if(review.exec()!=QMessageBox::Yes)return false;m_relational->discardQueryDraft();return true;
}

bool MainWindow::eventFilter(QObject *object, QEvent *event) {
    if (event->type() == QEvent::KeyPress && viewTabKey(object, static_cast<QKeyEvent *>(event))) return true;
    if (object == m_navigatorDock && event->type() == QEvent::Close
        && !m_applyingNavigatorVisibility && !m_shuttingDown) {
        m_navigatorUserOverridden = true;
        m_navigatorUserVisible = false;
        saveModernUiState();
    }
    // The chart panel never scrolls sideways: its dock stays as wide as the
    // panel needs, as its Data group grows and shrinks (laid out once the
    // request is handled).
    if(object==m_chartPanel && event->type()==QEvent::LayoutRequest)
        QTimer::singleShot(0,this,[this]{
            auto *scroll=qobject_cast<QScrollArea *>(m_chartDock->widget());
            scroll->setMinimumWidth(m_chartPanel->minimumSizeHint().width()+scroll->verticalScrollBar()->sizeHint().width()+2*scroll->frameWidth());
        });
    if(event->type()==QEvent::Resize || event->type()==QEvent::Show || event->type()==QEvent::Hide) {
        if(object==m_grid || (m_frozenTop && m_frozenTop->views().contains(qobject_cast<QTableView *>(object))))
            QTimer::singleShot(0,this,[this]{updateVisibleCalculations();});
    }
    // Qt makes a context menu event of Shift+F10 and the Menu key, but not on macOS.
    const auto isMenuKey=[event] {
        if(event->type()==QEvent::ContextMenu) return static_cast<QContextMenuEvent *>(event)->reason()==QContextMenuEvent::Keyboard;
        if(!ExcelKeys::Mac || event->type()!=QEvent::KeyPress) return false;
        const auto *key=static_cast<QKeyEvent *>(event);
        return (key->key()==Qt::Key_F10 && key->modifiers()==Qt::ShiftModifier) || (key->key()==Qt::Key_Menu && key->modifiers()==Qt::NoModifier);
    };
    // While a chart is selected, the key opens the menu of the chart.
    if(isMenuKey() && m_frozenTop && m_charts->selectedChart().isEmpty()) {
        // The event arrives at the focused pane, not at its viewport.
        auto views=m_frozenTop->views();views.append(m_grid);
        for(auto *view:views)if(object==view) {showCurrentCellMenu();return true;}
    }
    if(m_painterPending || !m_painterRows.isEmpty()) {
        if(event->type()==QEvent::KeyPress){const auto key=static_cast<QKeyEvent *>(event)->key();cancelFormatPainter();if(key==Qt::Key_Escape)return true;}
        else if(!m_painterRows.isEmpty() && formatPainterMouseEvent(object,event))return true;
    }
    if(m_frozenTop && chartPickActive() && event->type()==QEvent::KeyPress) {
        // In the grid Enter and Escape belong to a chart pick; other keys navigate.
        auto views=m_frozenTop->views();views.append(m_grid);bool pane=false;
        for(auto *view:views)if(object==view || object==view->viewport())pane=true;
        const int key=static_cast<QKeyEvent *>(event)->key();
        if(pane && (key==Qt::Key_Return || key==Qt::Key_Enter)){endChartPick(true);return true;}
        if(pane && key==Qt::Key_Escape){endChartPick(false);return true;}
    }
    if(m_frozenTop && m_externalPicking){
        // The grid neither edits nor navigates while picking for Python.
        auto views=m_frozenTop->views();views.append(m_grid);bool pane=false;
        for(auto *view:views)if(object==view || object==view->viewport())pane=true;
        if(event->type()==QEvent::KeyPress){if(static_cast<QKeyEvent *>(event)->key()==Qt::Key_Escape){cancelExternalReferencePick();return true;}if(pane)return true;}
        else if(event->type()==QEvent::MouseButtonDblClick && pane)return true;
        else if(referenceMouseEvent(object,event))return true;
    }
    if(m_frozenTop && m_pickingReference){
        if(object==m_source && event->type()==QEvent::MouseButtonPress)finishReferencePick(false);
        if(event->type()==QEvent::KeyPress){const auto *key=static_cast<QKeyEvent *>(event);finishReferencePick(false);if(key->key()==Qt::Key_Escape)return true;}
        else if(referenceMouseEvent(object,event))return true;
    }
    if (object == m_address && event->type() == QEvent::MouseButtonPress) leaveFormulaForAddress();
    if(object==m_source) {
        if(event->type()==QEvent::MouseButtonPress && activeCellEditor()) {
            handoffCellEditorToSource(true);
        } else if(event->type()==QEvent::FocusIn) {
            if(activeCellEditor()) handoffCellEditorToSource(true);
            if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source)) {
                m_sourceFormulaEditing = line->isEnabled() && !line->isReadOnly() && line->formulaAllowed() && line->text().startsWith('=');
            }
            updateChartPassThrough();
        } else if(event->type()==QEvent::FocusOut) {
            const auto *fe = static_cast<QFocusEvent *>(event);
            QWidget *nextFocus = focusWidget();
            if (!nextFocus) nextFocus = QApplication::focusWidget();
            auto *sourceLine = dynamic_cast<FormulaLineEdit *>(m_source);
            const bool nextKnown = (nextFocus != nullptr && nextFocus != m_source);
            const bool keepHelper = m_sourceFormulaEditing && m_functionHelper && m_functionHelper->isVisible()
                && (nextKnown
                    ? m_functionHelper->isHelperWidget(nextFocus)
                    : (fe->reason() == Qt::MouseFocusReason && m_functionHelper->isHelperWidget(QApplication::widgetAt(QCursor::pos()))));
            const bool keepPopup = fe->reason() == Qt::PopupFocusReason && sourceLine && sourceLine->completionVisible();
            const bool keepMouse = m_sourceFormulaEditing && fe->reason() == Qt::MouseFocusReason
                && !QApplication::mouseButtons().testFlag(Qt::RightButton)
                && (nextKnown ? isFormulaCompanionWidget(nextFocus) : isFormulaCompanionWidget(QApplication::widgetAt(QCursor::pos())));
            const bool keep = m_formulaCrossSheet || m_pickingReference || keepHelper || keepPopup || keepMouse;
            if (!keep) {
                m_sourceFormulaEditing = false;
                hideFunctionHelper(true);
                if (m_pointSpan.active) {
                    m_pointSpan.clear();
                    updateLivePointVisuals();
                }
                updateChartPassThrough();
            }
        }
    }
    if(!m_pickingReference && !m_externalPicking && !chartPickActive()
       && !m_painterPending && m_painterRows.isEmpty()
       && formulaPointMouseEvent(object,event)) {
        return true;
    }
    if(!m_pickingReference && !m_externalPicking && !chartPickActive()
       && !m_painterPending && m_painterRows.isEmpty()
       && !sheetCovered() && !m_busy && !activeCellEditor() && !m_sourceFormulaEditing
       && hyperlinkClickEvent(object, event)) {
        return true;
    }
    if (object == m_source && event->type() == QEvent::KeyPress) {
        const auto *key=static_cast<QKeyEvent *>(event);
        ++m_referenceGeneration;
        if (fixedArrayKey(key)) {
            hideFunctionHelper(true);
            submitDraft(false, 1, true);
            return true;
        }
        if(auto *line=dynamic_cast<FormulaLineEdit *>(m_source))if(line->completionKey(key))return true;
        if (key->key()==Qt::Key_Return || key->key()==Qt::Key_Enter) {
            hideFunctionHelper(true);
            submitDraft(true,key->modifiers().testFlag(Qt::ShiftModifier)?-1:1); return true;
        }
        if (key->key()==Qt::Key_Escape) {
            hideFunctionHelper(true);
            if (m_formulaCrossSheet) {
                cancelCrossSheetFormula();
                return true;
            }
            m_source->setModified(false); clearRecoveredDraft(); clearFormulaPointSession(true); syncSource(); m_frozenTop->focusCurrent(); return true;
        }
    }
    if(m_headerResizeDirty && (event->type()==QEvent::WindowDeactivate || event->type()==QEvent::UngrabMouse)) {
        m_headerResizeDirty=false;
        saveViewState();
        scheduleNativePresentationCommit();
    }
    if(event->type()==QEvent::MouseButtonRelease && m_headerResizeDirty
        && static_cast<QMouseEvent *>(event)->button()==Qt::LeftButton) {
        QList<QTableView *> views;
        if(m_frozenTop) views=m_frozenTop->views();
        if(m_grid) views.append(m_grid);
        for(auto *v:views) {
            if(v && (object==v->horizontalHeader()->viewport() || object==v->verticalHeader()->viewport())) {
                m_headerResizeDirty=false;
                saveViewState();
                scheduleNativePresentationCommit();
                break;
            }
        }
    }
    if(object==m_grid && event->type()==QEvent::KeyPress && !m_model->projected() && !m_sheetGeometry.isEmpty()
        && (!m_frozenTop || (!m_frozenTop->active() && !m_frozenTop->columnActive())) && !activeCellEditor()) {
        const auto *key=static_cast<QKeyEvent *>(event);
        if(!(key->modifiers() & ~Qt::ShiftModifier)) {
            int dr=0, dc=0;
            const bool tab=(key->key()==Qt::Key_Tab || key->key()==Qt::Key_Backtab);
            if(tab) dc=(key->key()==Qt::Key_Backtab || key->modifiers().testFlag(Qt::ShiftModifier))?-1:1;
            else if(key->key()==Qt::Key_Down) dr=1;
            else if(key->key()==Qt::Key_Up) dr=-1;
            else if(key->key()==Qt::Key_Right) dc=1;
            else if(key->key()==Qt::Key_Left) dc=-1;
            if(dr!=0 || dc!=0) {
                const auto cur=m_grid->currentIndex();
                const bool extend=!tab && key->modifiers().testFlag(Qt::ShiftModifier);
                if(cur.isValid() && m_sheetGeometry.mergeContaining(cur.row()+1,cur.column()+1).has_value()) {
                    if(!extend) {
                        const auto nextCell=m_sheetGeometry.stepCell(cur.row()+1,cur.column()+1,dr,dc,m_model->rowCount(),m_model->columnCount(),&m_presentation);
                        const auto nextIdx=m_model->index(nextCell.first-1,nextCell.second-1);
                        if(nextIdx.isValid()) {
                            m_grid->setCurrentIndex(nextIdx);
                            m_grid->scrollTo(nextIdx);
                            return true;
                        }
                    } else {
                        const auto nextCell=m_sheetGeometry.stepExtend(cur.row()+1,cur.column()+1,dr,dc,m_model->rowCount(),m_model->columnCount(),&m_presentation);
                        const auto nextIdx=m_model->index(nextCell.first-1,nextCell.second-1);
                        if(nextIdx.isValid() && nextIdx!=cur) {
                            auto *sel=m_grid->selectionModel();
                            const auto ranges=sel->selection();
                            int ar=cur.row(), ac=cur.column();
                            if(ranges.size()==1) {
                                const auto &r=ranges.first();
                                ar=(cur.row()==r.top())?r.bottom():r.top();
                                ac=(cur.column()==r.left())?r.right():r.left();
                            }
                            const MergeRange exp=m_sheetGeometry.expandSelection(
                                qMin(ar,nextIdx.row())+1, qMin(ac,nextIdx.column())+1,
                                qMax(ar,nextIdx.row())+1, qMax(ac,nextIdx.column())+1);
                            QScopedValueRollback<bool> norm(m_normalizingMergeSelection,true);
                            sel->setCurrentIndex(nextIdx, QItemSelectionModel::NoUpdate);
                            sel->select(QItemSelection(m_model->index(exp.r1-1,exp.c1-1),m_model->index(exp.r2-1,exp.c2-1)),
                                        QItemSelectionModel::ClearAndSelect);
                            m_grid->scrollTo(nextIdx);
                            return true;
                        }
                    }
                }
            }
        }
    }
    return QMainWindow::eventFilter(object, event);
}

namespace {
QString importModeLabel(const QString &mode) {
    if(mode=="mixed") return QCoreApplication::translate("MainWindow","Formulas where possible, values otherwise");
    if(mode=="formulas") return QCoreApplication::translate("MainWindow","Keep every formula");
    return QCoreApplication::translate("MainWindow","Values only");
}
QString byteText(qint64 bytes) { return QLocale().formattedDataSize(bytes); }
// Progress labels can carry service text (a job phase): never rich text.
void plainLabel(QProgressDialog *progress) { if(auto *label=progress->findChild<QLabel *>()) label->setTextFormat(Qt::PlainText); }
// A tooltip always interprets markup it detects; escape untrusted text and
// mark it as rich text so the escaped characters show literally.
QString plainTip(const QString &text) { return QStringLiteral("<qt>%1</qt>").arg(text.left(4096).toHtmlEscaped()); }
// One line of untrusted text, bounded for display.
QString oneLine(QString text, int length = 80) {
    text.replace(QLatin1Char('\n'),QLatin1Char(' ')).replace(QLatin1Char('\r'),QLatin1Char(' '));
    return text.size()>length ? text.left(length-1)+QChar(0x2026) : text;
}
}

// Both reviews display the same service report. The caller owns the
// destination, lifetime and Apply behavior (one edit or a staged import).
struct MainWindow::ImportReview {
    // cppcheck-suppress noExplicitConstructor ; cppcheck's qt.cfg defines this macro's move constructor with another parameter type
    Q_DISABLE_COPY_MOVE(ImportReview)
    QLabel *message;
    QPushButton *apply;

    ImportReview(QDialog *dialog,const QJsonObject &summary,const QString &description,
                 const QString &formulaMode,QTreeWidget *sheetList=nullptr) {
        auto *layout=new QVBoxLayout(dialog);
        auto *heading=new QLabel(description,dialog);
        heading->setObjectName("importReviewSummary"); heading->setTextFormat(Qt::PlainText); heading->setWordWrap(true);
        layout->addWidget(heading);
        if(!sheetList) {
            auto font=heading->font(); font.setBold(true); heading->setFont(font);
        }
        auto *mode=new QLabel(tr("Formula mode: %1").arg(importModeLabel(formulaMode)),dialog);
        mode->setObjectName("importReviewMode"); mode->setTextFormat(Qt::PlainText); mode->setWordWrap(true);
        layout->addWidget(mode);

        QStringList lines;
        for(const auto &line:reportScopeLines(summary)) lines.append(oneLine(line,400));
        for(const auto &entry:summary["issues"].toArray()) {
            if(entry.isString()) { lines.append(oneLine(entry.toString(),400)); continue; }
            const auto issue=entry.toObject();
            const auto sheet=issue["sheet"].toString();
            lines.append(oneLine((sheet.isEmpty()?QString():sheet+"!")+issue["cell"].toString()+": "+issue["message"].toString(),400));
        }
        auto *details=new QToolButton(dialog); details->setObjectName("importReviewDetailsToggle"); details->setText(tr("Details"));
        details->setAccessibleName(tr("Show import details")); details->setCheckable(true);
        details->setToolButtonStyle(Qt::ToolButtonTextBesideIcon); details->setArrowType(Qt::RightArrow); details->setAutoRaise(true);
        details->setVisible(!lines.isEmpty()); layout->addWidget(details);
        auto *scope=new QPlainTextEdit(dialog); scope->setObjectName("importReviewScope");
        scope->setAccessibleName(tr("Import details")); scope->setReadOnly(true); scope->setPlainText(lines.join('\n'));
        scope->setMaximumHeight(120); scope->hide(); layout->addWidget(scope);
        connect(details,&QToolButton::toggled,scope,[details,scope](bool shown){
            scope->setVisible(shown); details->setArrowType(shown?Qt::DownArrow:Qt::RightArrow);
        });

        if(sheetList) layout->addWidget(sheetList);
        auto *view=new ConversionReportView(dialog); view->setReport(summary);
        if(view->tree()->topLevelItemCount()) view->setMinimumHeight(150);
        layout->addWidget(view,1);
        message=new QLabel(dialog); message->setObjectName("importReviewMessage");
        message->setTextFormat(Qt::PlainText); message->setWordWrap(true);
        message->setAccessibleName(tr("Import problem")); layout->addWidget(message);
        auto *buttons=new QDialogButtonBox(dialog);
        apply=buttons->addButton(tr("Apply"),QDialogButtonBox::AcceptRole);
        apply->setObjectName("importApply"); apply->setAccessibleName(tr("Apply import"));
        auto *cancel=buttons->addButton(QDialogButtonBox::Cancel); cancel->setObjectName("importCancel");
        // Return cancels. Apply requires a click or Space on the button.
        apply->setAutoDefault(false); apply->setDefault(false); cancel->setDefault(true);
        const bool allowed=summary["can_import"].toBool();
        apply->setEnabled(allowed);
        if(allowed && !sheetList) {
            auto *note=new QLabel(tr("You can undo the import in one step. The source file stays unchanged."),dialog);
            note->setObjectName("importReviewUndo"); note->setTextFormat(Qt::PlainText); note->setWordWrap(true);
            layout->addWidget(note);
        }
        if(!allowed) message->setText(!sheetList && summary["issues"].toArray().isEmpty()
            ? tr("This sheet has no cells or attachments to import.")
            : tr("Import blocked. Review the report and Details. Nothing will be applied."));
        message->setVisible(!allowed);
        layout->addWidget(buttons);
        connect(buttons,&QDialogButtonBox::rejected,dialog,&QDialog::reject);
        cancel->setFocus();
    }
};

struct MainWindow::LargeImport {
    QString path, format, mode, target, timezone, dateMode = QStringLiteral("native"), workbook, upload, uploadDigest, job, operation;
    QPointer<QNetworkReply> reply;
    QPointer<QProgressDialog> progress;
    QPointer<QDialog> review;
    QPointer<QProgressDialog> applying;
    QPointer<QLabel> message;
    QPointer<QPushButton> apply;
    QJsonObject summary;
    QMetaObject::Connection receipts, session;
    quint64 generation=0;
    bool uploadRequested=false, jobRequested=false, finished=false;
};

struct MainWindow::LargeExport {
    QString path, format, job, exportId, native;
    QJsonObject target;
    QPointer<QNetworkReply> reply;
    QPointer<QProgressDialog> progress;
    QPointer<QDialog> review;
    std::unique_ptr<QSaveFile> file;
    QMetaObject::Connection session;
    quint64 generation=0;
    bool jobRequested=false, finished=false;
};

void MainWindow::checkReplaceTarget(const std::function<void(bool,QString)> &done) {
    const auto reason=tr("Replace is available only for a single blank sheet with no stored settings, workbook objects or edit history.");
    // The desktop also protects local Undo and Redo history.
    if(!m_info["tables"].toArray().isEmpty() || !m_info["queries"].toArray().isEmpty() || m_info["sheets"].toArray().size()!=1
       || m_info["undo"].isString() || m_info["redo"].isString()) { done(false,reason); return; }
    // A session change drops pending callbacks. Answer exactly once in either case.
    auto answered=std::make_shared<bool>(false);
    auto session=std::make_shared<QMetaObject::Connection>();
    auto answer=[done,answered,session](bool allowed,const QString &why){
        if(*answered) return; *answered=true; QObject::disconnect(*session); done(allowed,why);
    };
    const auto unchecked=[](const QString &error){return tr("The workbook could not be checked, so Replace is unavailable: %1").arg(error);};
    *session=connect(m_client,&RestClient::configured,this,[answer,unchecked]{answer(false,unchecked(tr("the service session changed")));});
    const auto handle=m_info["id"].toString(), state=m_info["state"].toString();
    m_client->request(base()+"/import/target",{{"expected_state",state}},[this,answer,unchecked,reason,handle,state](QJsonObject result,QString error){
        if(!error.isEmpty()) { answer(false,unchecked(error)); return; }
        const bool empty=result["replace_empty"].toBool();
        const auto detail=result["reason"].toString().trimmed();
        if(m_info["id"].toString()!=handle || m_info["state"].toString()!=state || state.isEmpty()
           || result["state"].toString()!=state || !result["replace_empty"].isBool()
           || !result["reason"].isString() || empty!=detail.isEmpty()) {
            answer(false,unchecked(tr("the service did not confirm the current workbook contents"))); return;
        }
        answer(empty,empty?QString():reason+" "+detail);
    });
}

void MainWindow::importSpreadsheetOptions(const QString &path, const QString &format, QJsonObject target) {
    setBusy(true,tr("Checking import targets…"));
    const auto handle=m_info["id"].toString();
    checkReplaceTarget([this,path,format,target,handle,generation=m_client->generation()](bool replaceAllowed,QString reason) mutable {
        if(generation!=m_client->generation()) {
            if(!m_unknown && m_pendingId.isEmpty() && !m_refreshing && !m_client->url().isEmpty()) setBusy(false);
            issue(tr("The service session changed while checking import targets. Nothing was imported.")); return;
        }
        setBusy(false);
        if(m_info["id"].toString()!=handle || !matchesTarget(target)) { issue("Import target changed; import cancelled."); return; }
        QDialog dialog(this); dialog.setWindowTitle(tr("Spreadsheet import options")); dialog.setObjectName("spreadsheetOptionsDialog");
        connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
        QFormLayout layout(&dialog);
        QComboBox mode(&dialog); mode.setObjectName("importMode"); mode.setAccessibleName(tr("Import formulas as"));
        for(const auto &value:{QString("mixed"),QString("formulas"),QString("values")}) mode.addItem(importModeLabel(value),value);
        mode.setCurrentIndex(0);
        QComboBox scope(&dialog); scope.setObjectName("importScope"); scope.setAccessibleName(tr("Sheets to import"));
        scope.addItem(tr("One sheet at the selected cell"),"selection"); scope.addItem(tr("All sheets"),"workbook");
        QSpinBox sheet(&dialog); sheet.setObjectName("importSheet"); sheet.setRange(1,64); sheet.setValue(1); sheet.setAccessibleName(tr("Sheet number"));
        QComboBox destination(&dialog); destination.setObjectName("importTarget"); destination.setAccessibleName(tr("Import all sheets as"));
        destination.addItem(tr("Replace this empty workbook"),"replace_empty"); destination.addItem(tr("Add as new sheets"),"add_sheets");
        if(auto *items=qobject_cast<QStandardItemModel *>(destination.model()); items && !replaceAllowed) items->item(0)->setEnabled(false);
        destination.setCurrentIndex(replaceAllowed?0:1);
        QLabel hint(reason,&dialog); hint.setObjectName("importTargetHint"); hint.setTextFormat(Qt::PlainText); hint.setWordWrap(true);
        hint.setAccessibleName(tr("Why replace is unavailable")); hint.setVisible(!replaceAllowed);
        QCheckBox utc(tr("Normalize explicit timestamp offsets to UTC (original offset omitted)"),&dialog); utc.setObjectName("importTimestampUtc");
        QComboBox dateMode(&dialog); dateMode.setObjectName("importDateMode"); dateMode.setAccessibleName(tr("Excel serial dates"));
        dateMode.addItem(tr("Convert date-formatted serials to native dates"), "native");
        dateMode.addItem(tr("Keep numeric serials (display with format code)"), "serial");
        dateMode.setVisible(format == "xlsx");
        layout.addRow(tr("Formulas"),&mode); layout.addRow(tr("Sheets"),&scope); layout.addRow(tr("Sheet number"),&sheet);
        layout.addRow(tr("All sheets"),&destination); layout.addRow(&hint);
        if (format == "xlsx") layout.addRow(tr("Date serials"), &dateMode);
        layout.addRow(&utc);
        auto scoped=[&]{const bool whole=scope.currentData()=="workbook";sheet.setEnabled(!whole);destination.setEnabled(whole);};
        connect(&scope,&QComboBox::currentIndexChanged,&dialog,scoped); scoped();
        QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel,&dialog); layout.addRow(&buttons);
        connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept); connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
        if(dialog.exec()!=QDialog::Accepted || generation!=m_client->generation() || m_info["id"].toString()!=handle || !matchesTarget(target)) return;
        const auto policy=utc.isChecked()?QString("utc"):QString("reject");
        const auto selectedDateMode=(format=="xlsx")?dateMode.currentData().toString():QStringLiteral("native");
        if(scope.currentData()=="workbook") { importWorkbookFile(path,format,mode.currentData().toString(),destination.currentData().toString(),policy,selectedDateMode); return; }
        constexpr int maxBytes=3*1024*1024;
        QFile file(path);
        if (!file.open(QIODevice::ReadOnly) || file.size()>maxBytes) { issue("Import file must be readable and at most 3 MiB for one sheet. Import all sheets for larger files."); return; }
        const auto bytes=file.read(maxBytes+1);
        if (file.error()!=QFileDevice::NoError || bytes.size()>maxBytes) { issue("Import file read failed or exceeds 3 MiB."); return; }
        target["timezone_policy"]=policy;
        if (format=="xlsx") target["date_mode"]=selectedDateMode;
        importSpreadsheetBytes(bytes,format,mode.currentData().toString(),sheet.value(),target);
    });
}

void MainWindow::importSpreadsheetBytes(const QByteArray &bytes, const QString &format, const QString &mode, int sheetIndex, QJsonObject target) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_model->projected()) return;
    if(sheetIndex<1) { issue(tr("Import all sheets from a file through File → Import…; it uses the large-workbook path.")); return; }
    if(target.isEmpty()) target=csvImportTarget();
    if(target.isEmpty()) return;
    captureGridDraft(false); if(!resolveDraft() || !matchesTarget(target)) return;
    setBusy(true,tr("Preparing %1 import…").arg(format.toUpper()));
    QJsonObject prepBody{{"file_base64",QString::fromLatin1(bytes.toBase64())},{"mode",mode},{"sheet_index",sheetIndex},
                         {"scope","selection"},{"timezone_policy",target["timezone_policy"].toString("reject")},
                         {"row",target["row"]},{"col",target["col"]}};
    if (format == "xlsx" && target.contains("date_mode")) prepBody["date_mode"] = target["date_mode"].toString("native");
    prepareImport(prepBody,
        [this,target,format,mode,generation=m_client->generation()](QJsonObject preview,QString error) {
        if(!error.isEmpty() || !matchesTarget(target) || m_model->projected()) { setBusy(false); issue(error.isEmpty()?"Import target changed; import cancelled.":error); return; }
        if(!preview["cells"].isArray() || (preview.contains("attachments") && !preview["attachments"].isArray())
           || (preview.contains("charts") && !preview["charts"].isArray())) {
            setBusy(false); issue(tr("The service returned an incomplete spreadsheet preview. Nothing was imported.")); return;
        }
        const bool allowed=preview["can_import"].toBool();
        const auto sheetName=oneLine(preview["sheet"].toString(),255);
        const auto attachments=preview["attachments"].toArray();
        QStringList counts;
        if(const int cells=int(preview["cells"].toArray().size()); cells>0) counts<<tr("%n stored cell(s)",nullptr,cells);
        if(const int charts=int(preview["charts"].toArray().size()); charts>0) counts<<tr("%n chart(s)",nullptr,charts);
        if(!attachments.isEmpty()) counts<<tr("%n attachment(s)",nullptr,int(attachments.size()));
        const auto description=allowed
            ? tr("Import %1 from %2 at %3?").arg(QLocale().createSeparatedList(counts),sheetName,target["name"].toString())
            : tr("Cannot import %1 at %2.").arg(sheetName,target["name"].toString());
        QDialog review(this); review.setObjectName("spreadsheetImportReview");
        review.setWindowTitle(tr("Review spreadsheet import")); review.setAccessibleName(review.windowTitle());
        ImportReview controls(&review,preview,description,mode);
        if(!preview["report_entries"].toArray().isEmpty()) review.resize(740,440);
        else review.resize(560,review.sizeHint().height());
        connect(controls.apply,&QPushButton::clicked,&review,&QDialog::accept);
        connect(m_client,&RestClient::configured,&review,&QDialog::reject);
        const auto choice=review.exec();
        if(generation!=m_client->generation()) {
            if(!m_unknown && m_pendingId.isEmpty() && !m_refreshing && !m_client->url().isEmpty()) setBusy(false);
            issue(tr("The service session changed during review. Nothing was imported.")); return;
        }
        setBusy(false);
        if(choice!=QDialog::Accepted || !allowed || !matchesTarget(target) || m_model->projected()) return;
        QJsonObject edit{{"action","edit"},{"label","Import "+format.toUpper()},{"cells",preview["cells"]},
                {"workbook",target["workbook"]},{"sheet",target["sheet"]},{"expected_state",target["expected_state"]}};
        if(!preview["charts"].toArray().isEmpty()) edit["charts"]=preview["charts"];
        if(!attachments.isEmpty()) edit["attachments"]=attachments;
        const auto previous=m_pendingId;
        submit(edit);
        if(m_pendingId.isEmpty() || m_pendingId==previous) return;
        // The committed edit's status names what it changed, charts included;
        // the refresh that follows sets its own status, so it is shown again
        // once the window is ready.
        const auto operation=m_pendingId;auto receipts=std::make_shared<QMetaObject::Connection>();
        *receipts=connect(this,&MainWindow::operationReceipt,this,[this,operation,sheetName,receipts](QJsonObject receipt){
            if(receipt["operation_id"].toString()!=operation) return;
            disconnect(*receipts);
            if(receipt["outcome"].toString()!="committed") return;
            auto changed=tr("%n cell(s)",nullptr,receipt["changed_cells"].toInt());
            if(const int charts=receipt["changed_charts"].toInt(); charts>0) changed=tr("%1 and %2").arg(changed,tr("%n chart(s)",nullptr,charts));
            if(const int count=receipt["changed_attachments"].toInt(); count>0) {
                const auto attached=tr("%n attachment(s)",nullptr,count);
                changed=receipt["changed_cells"].toInt() || receipt["changed_charts"].toInt()?tr("%1 and %2").arg(changed,attached):attached;
            }
            const auto text=tr("Imported %1 from %2 • Stored automatically").arg(changed,sheetName);
            m_status->setText(text);
            auto ready=std::make_shared<QMetaObject::Connection>();
            *ready=connect(this,&MainWindow::workbookReady,this,[this,text,ready]{disconnect(*ready);m_status->setText(text);});
        });
    },format);
}

void MainWindow::discardJob(const QString &job, const std::function<void()> &then, int poll) {
    // Cancel once, then poll before release. Each pending reply or timer
    // owns just its next step. Dropping an old reply frees the whole chain.
    const auto resource="/v1/jobs/"+job;
    m_client->request(poll==0?resource+"/cancel":resource,{},[this,job,resource,poll,then](QJsonObject view,QString error){
        if(!error.isEmpty() && view["code"]=="JOB_NOT_FOUND") { if(then)then(); return; }
        if(error.isEmpty() && view["status"]=="running" && poll<99) {
            QTimer::singleShot(100,this,[this,job,poll,then,generation=m_client->generation()]{
                if(generation==m_client->generation()) discardJob(job,then,poll+1);
            });
            return;
        }
        m_client->request(resource+"/release",{},[then](QJsonObject,QString){if(then)then();});
    },poll==0);
}

void MainWindow::releaseExport(const QString &exportId, const std::function<void()> &then, int attempts) {
    const auto resource="/v1/exports/"+QString::fromLatin1(QUrl::toPercentEncoding(exportId))+"/release";
    m_client->request(resource,{},[this,exportId,attempts,then](QJsonObject result,QString error){
        // An aborted download can still count as in progress for a moment.
        if(!error.isEmpty() && result["code"]=="JOB_CONFLICT" && attempts>1) {
            QTimer::singleShot(200,this,[this,exportId,attempts,then,generation=m_client->generation()]{
                if(generation==m_client->generation()) releaseExport(exportId,then,attempts-1);
            });
            return;
        }
        if(then) then();
    });
}

void MainWindow::releaseUpload(const QString &upload, const QString &digest, const std::function<void()> &then) {
    // A cancelled or failed PUT may have no verified receipt. Releasing
    // by ID alone could remove another client's file. Let it expire.
    if(upload.isEmpty() || digest.isEmpty()) { if(then) then(); return; }
    m_client->request("/v1/uploads/"+upload+"/release",{{"upload_sha256",digest}},
                      [then](QJsonObject,QString){if(then)then();});
}

void MainWindow::importWorkbookFile(const QString &path, const QString &format, const QString &mode, const QString &target, const QString &timezonePolicy, const QString &dateMode) {
    if(m_busy || m_unknown || m_info.isEmpty() || m_info["readonly"].toBool() || m_model->projected()) return;
    if(!QStringList{"xlsx","ods"}.contains(format) || !QStringList{"formulas","mixed","values"}.contains(mode)
       || !QStringList{"replace_empty","add_sheets"}.contains(target) || !QStringList{"reject","utc"}.contains(timezonePolicy)
       || !QStringList{"native","serial"}.contains(dateMode)) {
        issue(tr("Choose an XLSX or ODS file, a formula mode and an import target.")); return;
    }
    const QFileInfo source(path);
    if(!source.isFile() || !source.isReadable() || source.size()<=0) { issue(tr("Import file must be a readable, non-empty file.")); return; }
    captureGridDraft(false); if(!resolveDraft()) return;
    auto run=std::make_shared<LargeImport>();
    run->path=path; run->format=format; run->mode=mode; run->target=target; run->timezone=timezonePolicy; run->dateMode=dateMode;
    run->workbook=m_info["id"].toString();
    run->upload=QUuid::createUuid().toString(QUuid::WithoutBraces); run->job=QUuid::createUuid().toString(QUuid::WithoutBraces);
    run->generation=m_client->generation();
    m_largeImport=run;
    // A changed service session drops this client's callbacks: end the import
    // here instead of waiting for answers that will not come.
    run->session=connect(m_client,&RestClient::configured,this,[this,run]{
        if(run->operation.isEmpty()) {
            finishLargeImport(run,tr("The service session changed, so the import was stopped. Nothing was imported."));
            return;
        }
        // A submitted import can commit before its reply is delivered. The
        // restarted service will reopen the workbook and reconcile this ID.
        const auto operation=run->operation;
        const bool pending=m_pendingId==operation;
        const bool notify=pending && !m_unknown;
        if(pending) {
            m_unknown=true;
            stopCalculationStatusPolling(false);
            setBusy(true,tr("Import outcome unknown • Reconcile before editing"));
            preserveUnknownOperation();
        }
        finishLargeImport(run);
        if(pending) {
            const auto message=tr("The service session changed. The import outcome is unknown. Check operation %1 before retrying.").arg(operation);
            issue(message);
            if(notify) {
                emit operationReceipt({{"operation_id",operation},{"outcome","unknown"},{"message",message}});
                emit operationFinished(false);
            }
        }
    });
    setBusy(true,tr("Importing %1 workbook…").arg(format.toUpper()));
    auto *progress=new QProgressDialog(tr("Checking the upload limit…"),tr("Cancel"),0,0,this);
    plainLabel(progress);
    progress->setObjectName("largeImportProgress"); progress->setWindowTitle(tr("Import workbook"));
    progress->setAccessibleName(tr("Workbook import progress"));
    progress->setWindowModality(Qt::WindowModal); progress->setMinimumDuration(0); progress->setAutoClose(false); progress->setAutoReset(false);
    progress->setProperty("uploadId",run->upload); progress->setProperty("jobId",run->job);
    run->progress=progress;
    connect(progress,&QProgressDialog::canceled,this,[this,run]{finishLargeImport(run,tr("Import cancelled. No workbook changes were made."));});
    progress->show();
    if(run->finished) return;
    const auto size=source.size();
    m_client->request("/v1/capabilities",{},[this,run,size](QJsonObject capabilities,QString error){
        if(run->finished) return;
        if(!error.isEmpty()) { finishLargeImport(run,error); return; }
        const auto limit=capabilities["max_upload_bytes"].toDouble();
        if(capabilities["uploads"]!=true || limit<=0) { finishLargeImport(run,tr("This service cannot receive workbook uploads.")); return; }
        if(double(size)>limit) { finishLargeImport(run,tr("The file is %1, more than the service's %2 upload limit. Nothing was uploaded.").arg(byteText(size),byteText(qint64(limit)))); return; }
        run->progress->setRange(0,1000); run->progress->setValue(0);
        // A modal progress update can process Cancel or a session change.
        if(run->finished) return;
        run->progress->setLabelText(tr("Uploading %1 of %2…").arg(byteText(0),byteText(size)));
        run->uploadRequested=true;
        run->reply=m_client->upload(run->upload,run->path,[this,run](QJsonObject receipt,QString error){
            run->reply=nullptr;
            if(error.isEmpty()) run->uploadDigest=receipt["sha256"].toString();
            else if(receipt["code"]=="JOB_CONFLICT") run->uploadRequested=false;
            if(run->finished) {
                // Cancelled while the body was finishing: release whatever arrived.
                if(error.isEmpty() && m_client->generation()==run->generation) releaseUpload(run->upload,run->uploadDigest);
                return;
            }
            if(!error.isEmpty()) { finishLargeImport(run,tr("Upload failed: %1").arg(error)); return; }
            run->progress->setRange(0,0);
            run->progress->setLabelText(tr("Reading cells…"));
            run->jobRequested=true;
            QJsonObject jobReq{{"job_id",run->job},{"upload_id",run->upload},{"scope","workbook"},{"mode",run->mode},{"timezone_policy",run->timezone}};
            jobReq["upload_sha256"]=run->uploadDigest;
            if (run->format == "xlsx") jobReq["date_mode"] = run->dateMode;
            m_client->request("/v1/import/"+run->format+"/jobs", jobReq,
                [this,run](QJsonObject view,QString error){
                // Cancelled while the job was being created: the cancel may have
                // reached the service first, so the job and its upload are
                // discarded again once the job exists.
                if(run->finished) {
                    if(error.isEmpty()) discardJob(run->job,[this,run]{releaseUpload(run->upload,run->uploadDigest);});
                    return;
                }
                pollLargeImport(run,view,error);
            });
        },[run](qint64 sent,qint64 total){
            if(run->finished || !run->progress || total<=0) return;
            run->progress->setValue(int(sent*1000/total));
            if(run->finished) return;
            run->progress->setLabelText(tr("Uploading %1 of %2…").arg(byteText(sent),byteText(total)));
        });
    },false);
}

void MainWindow::pollLargeImport(const std::shared_ptr<LargeImport> &run, const QJsonObject &view, const QString &error) {
    if(run->finished) return;
    if(!error.isEmpty()) { finishLargeImport(run,tr("Import preparation failed: %1").arg(error)); return; }
    const auto status=view["status"].toString();
    if(status=="running") {
        run->progress->setLabelText(tr("Reading cells • %1 • %2 processed").arg(oneLine(view["phase"].toString(),60)).arg(qint64(view["completed"].toDouble())));
        QTimer::singleShot(250,this,[this,run]{
            if(run->finished) return;
            m_client->request("/v1/jobs/"+run->job,{},[this,run](QJsonObject view,QString error){pollLargeImport(run,view,error);},false);
        });
        return;
    }
    if(status!="completed") {
        const auto failure=view["error"].toObject()["message"].toString();
        finishLargeImport(run,status=="cancelled"?tr("Import cancelled. No workbook changes were made."):tr("Import preparation failed: %1").arg(failure.isEmpty()?status:failure));
        return;
    }
    // The stage holds everything Apply needs; the upload is no longer used.
    releaseUpload(run->upload,run->uploadDigest);
    run->uploadRequested=false;
    reviewLargeImport(run,view["result"].toObject());
}

void MainWindow::finishLargeImport(const std::shared_ptr<LargeImport> &run, const QString &error, const std::function<void()> &cleaned) {
    if(run->finished) { if(cleaned) cleaned(); return; }
    run->finished=true;
    if(m_largeImport==run) m_largeImport.reset();
    disconnect(run->session);
    if(run->receipts) disconnect(run->receipts);
    if(run->reply) RestClient::cancel(run->reply);
    if(run->progress) { run->progress->hide(); run->progress->deleteLater(); }
    if(run->applying) { run->applying->hide(); run->applying->deleteLater(); }
    if(run->review) { auto *review=run->review.data(); run->review=nullptr; review->hide(); review->deleteLater(); }
    const auto upload=run->uploadRequested?run->upload:QString();
    if(m_client->generation()!=run->generation) { if(cleaned) cleaned(); }  // Another session: nothing of this run is reachable.
    else if(run->jobRequested) discardJob(run->job,[this,upload,digest=run->uploadDigest,cleaned]{releaseUpload(upload,digest,cleaned);});
    else releaseUpload(upload,run->uploadDigest,cleaned);
    if(m_info["id"].toString()==run->workbook && !m_client->url().isEmpty() && m_pendingId.isEmpty() && !m_unknown && !m_refreshing)
        setBusy(false,run->operation.isEmpty()?tr("Import ended • No workbook changes"):QString());
    if(!error.isEmpty()) issue(error);
}

void MainWindow::reviewLargeImport(const std::shared_ptr<LargeImport> &run, const QJsonObject &summary) {
    if(run->progress) { run->progress->hide(); run->progress->deleteLater(); }
    if(m_info["id"].toString()!=run->workbook) { finishLargeImport(run,tr("The workbook changed during preparation; import cancelled.")); return; }
    run->summary=summary;
    auto *dialog=new QDialog(this); dialog->setObjectName("largeImportReview"); dialog->setWindowTitle(tr("Review workbook import"));
    dialog->setAccessibleName(tr("Review workbook import")); dialog->setWindowModality(Qt::WindowModal);
    dialog->setProperty("jobId",run->job); dialog->resize(760,620);
    run->review=dialog;
    const auto sheets=summary["sheets"].toArray();
    const qint64 cells=qint64(summary["stored_cells"].toDouble());
    const auto sheetCount=tr("%n sheet(s)",nullptr,int(sheets.size()));
    auto cellCount=tr("%n stored cell(s)",nullptr,int(qMin<qint64>(cells,std::numeric_limits<int>::max())));
    if(const int charts=int(summary["charts"].toArray().size()); charts>0) cellCount=tr("%1 and %2").arg(cellCount,tr("%n chart(s)",nullptr,charts));
    // A short summary in the desktop's own words; the service's fixed scope
    // statements are kept under Details.
    QStringList sentences;
    sentences << (run->target=="replace_empty"
        ? tr("%1 with %2 will replace this empty workbook's sheet.").arg(sheetCount,cellCount)
        : tr("%1 with %2 will be added after this workbook's sheets.").arg(sheetCount,cellCount));
    sentences << tr("The import is one operation that clears this workbook's undo history, so it cannot be undone.");
    sentences << tr("The source file is not changed.");
    auto *sheetList=new QTreeWidget(dialog); sheetList->setObjectName("importSheets"); sheetList->setAccessibleName(tr("Sheets to import"));
    sheetList->setHeaderLabels({tr("Sheet"),tr("Stored cells")}); sheetList->setRootIsDecorated(false); sheetList->setUniformRowHeights(true);
    sheetList->setTextElideMode(Qt::ElideMiddle); sheetList->setWordWrap(false); sheetList->setMaximumHeight(110);
    sheetList->header()->setSectionResizeMode(0,QHeaderView::Stretch); sheetList->header()->setSectionResizeMode(1,QHeaderView::ResizeToContents);
    sheetList->header()->setStretchLastSection(false);
    for(const auto &value:sheets) {
        const auto sheet=value.toObject();
        auto *item=new QTreeWidgetItem(sheetList,{oneLine(sheet["name"].toString(),255),QString::number(qint64(sheet["stored_cells"].toDouble()))});
        item->setToolTip(0,plainTip(oneLine(sheet["name"].toString(),255)));
    }
    ImportReview controls(dialog,summary,sentences.join(' '),run->mode,sheetList);
    run->apply=controls.apply;
    run->message=controls.message;
    connect(controls.apply,&QPushButton::clicked,this,[this,run]{applyLargeImport(run);});
    connect(dialog,&QDialog::rejected,this,[this,run]{
        if(run->finished || !run->operation.isEmpty()) return;
        finishLargeImport(run);
    });
    dialog->open();
}

void MainWindow::applyLargeImport(const std::shared_ptr<LargeImport> &run) {
    if(run->finished || !run->operation.isEmpty() || !run->review) return;
    if(m_info["id"].toString()!=run->workbook) { finishLargeImport(run,tr("The workbook changed; import cancelled.")); return; }
    run->message->hide();
    if(m_busy && m_pendingId.isEmpty() && !m_unknown && !m_refreshing) setBusy(false);
    submit({{"action","workbook_import"},{"label",tr("Import %1 workbook").arg(run->format.toUpper())},
            {"stage_id",run->summary["stage_id"]},{"stage_digest",run->summary["stage_digest"]},{"target",run->target}});
    if(m_pendingId.isEmpty()) {
        // Declined before sending (another view active, a draft kept, a stale
        // target): the review stays open and the window stays busy with it.
        if(!m_busy && !m_unknown) setBusy(true,tr("Reviewing the workbook import…"));
        run->message->setText(tr("The import could not be submitted now. Review the issues and try Apply again, or cancel."));
        run->message->show(); return;
    }
    run->operation=m_pendingId;
    run->receipts=connect(this,&MainWindow::operationReceipt,this,[this,run](QJsonObject receipt){
        if(receipt["operation_id"].toString()==run->operation) largeImportReceipt(run,receipt);
    });
    auto *applying=new QProgressDialog(tr("Applying the import… This can take a few minutes."),tr("Cancel"),0,0,run->review);
    applying->setObjectName("importApplyProgress"); applying->setWindowTitle(tr("Import workbook")); applying->setAccessibleName(tr("Import apply progress"));
    applying->setWindowModality(Qt::WindowModal); applying->setMinimumDuration(0); applying->setAutoClose(false); applying->setAutoReset(false);
    run->applying=applying; plainLabel(applying);
    connect(applying,&QProgressDialog::canceled,this,[this,run]{
        if(run->finished) return;
        cancelPendingOperation(run->operation);
        if(run->message){run->message->setText(tr("Cancellation requested. Waiting for the final receipt…"));run->message->show();}
    });
    applying->show();
}

void MainWindow::largeImportReceipt(const std::shared_ptr<LargeImport> &run, const QJsonObject &receipt) {
    if(run->finished) return;
    const auto outcome=receipt["outcome"].toString();
    if(run->applying) { run->applying->hide(); run->applying->deleteLater(); }
    if(outcome=="unknown") {
        // The submit path reconciles through the operation ID; the stage stays
        // until the final receipt, and Apply is not repeated blindly.
        if(run->review) run->review->hide();
        issue(tr("The import outcome is unknown. It is being reconciled through operation %1 before editing continues.").arg(run->operation));
        return;
    }
    const auto code=receipt["code"].toString();
    if(outcome=="committed") {
        const auto sheets=run->summary["sheets"].toArray();
        m_selectSheetName=sheets.isEmpty()?QString():sheets.first().toObject()["name"].toString();
        m_selectSheetWorkbook=run->workbook;
        const auto imported=receipt["imported"].toObject();
        finishLargeImport(run);
        auto what=tr("%1 and %2").arg(tr("%n sheet(s)",nullptr,imported["sheets"].toInt()),tr("%n cell(s)",nullptr,imported["cells"].toInt()));
        if(imported["charts"].toInt()>0) what=tr("%1 and %2").arg(what,tr("%n chart(s)",nullptr,imported["charts"].toInt()));
        m_status->setText(tr("Imported %1 • Native workbook stored").arg(what));
        reportReferenceWarnings(receipt);
        return;
    }
    run->operation.clear();
    if(run->receipts) disconnect(run->receipts);
    if(!run->review || !run->review->isVisible() || code=="CANCELLED") {
        finishLargeImport(run,code=="CANCELLED"?tr("Import cancelled. No workbook changes were made."):tr("Import rejected: %1").arg(receipt["message"].toString()));
        return;
    }
    if(code=="STALE_PLAN" || code=="JOB_NOT_FOUND") {
        const auto path=run->path, format=run->format, mode=run->mode, target=run->target, timezone=run->timezone, dateMode=run->dateMode;
        const auto generation = m_client->generation();
        const auto workbook = m_info["id"].toString();
        finishLargeImport(run);
        QMessageBox again(QMessageBox::Question,tr("Prepare the import again?"),
            tr("The prepared import expired or its file changed. Nothing was imported. Prepare it again from the file?"),QMessageBox::Yes|QMessageBox::Cancel,this);
        again.setObjectName("importExpiredReview"); again.setOption(QMessageBox::Option::DontUseNativeDialog); again.setTextFormat(Qt::PlainText);
        again.button(QMessageBox::Yes)->setText(tr("Prepare again")); again.setDefaultButton(QMessageBox::Cancel);
        connect(m_client, &RestClient::configured, &again, &QDialog::reject);
        const auto answer = again.exec();
        if (generation != m_client->generation() || workbook != m_info["id"].toString()) {
            issue(tr("The service or workbook changed. Choose the file again to import it."));
            return;
        }
        if (answer == QMessageBox::Yes) importWorkbookFile(path,format,mode,target,timezone,dateMode);
        return;
    }
    if(code=="SHEET_NAME_CONFLICT") {
        QStringList names; const auto conflicts=receipt["conflicts"].toArray();
        for(int i=0;i<qMin(20,int(conflicts.size()));++i) names.append(oneLine(conflicts[i].toString(),60));
        if(conflicts.size()>names.size()) names.append(tr("and %n more",nullptr,int(conflicts.size()-names.size())));
        run->message->setText(tr("These sheet names already exist in this workbook: %1. Nothing was imported. Cancel, rename the sheets, and import again.").arg(names.join(", ")));
        run->apply->setEnabled(false);
    } else if(code=="DESTINATION_NOT_EMPTY") {
        run->message->setText(tr("%1 Nothing was imported. Cancel and choose Add as new sheets, or import into a new workbook.").arg(receipt["message"].toString()));
        run->apply->setEnabled(false);
    } else {
        run->message->setText(tr("Import rejected: %1. Nothing was imported.").arg(receipt["message"].toString()));
    }
    run->message->show();
}

void MainWindow::exportWorkbookFile(const QString &path, const QString &format) {
    if(m_busy || m_unknown || m_info.isEmpty() || path.isEmpty() || !QStringList{"xlsx","ods"}.contains(format)) return;
    auto run=std::make_shared<LargeExport>();
    run->target=targetContext();
    run->path=path; run->format=format; run->native=m_info["path"].toString();
    run->job=QUuid::createUuid().toString(QUuid::WithoutBraces);
    if(conflictsWithNative(path,run->native)) { issue(ExportWriter::conflictMessage()); return; }
    if(QFileInfo(path).isDir()) { issue("Spreadsheet destination failed: the destination is a folder."); return; }
    run->generation=m_client->generation();
    m_largeExport=run;
    run->session=connect(m_client,&RestClient::configured,this,[this,run]{finishLargeExport(run,tr("The service session changed, so the export was stopped. No file was written."));});
    setBusy(true,tr("Exporting the workbook…"));
    auto *progress=new QProgressDialog(tr("Preparing the %1 export…").arg(format.toUpper()),tr("Cancel"),0,0,this);
    progress->setObjectName("largeExportProgress"); progress->setWindowTitle(tr("Export workbook")); progress->setAccessibleName(tr("Workbook export progress"));
    progress->setWindowModality(Qt::WindowModal); progress->setMinimumDuration(0); progress->setAutoClose(false); progress->setAutoReset(false);
    progress->setProperty("jobId",run->job); plainLabel(progress);
    run->progress=progress;
    connect(progress,&QProgressDialog::canceled,this,[this,run]{finishLargeExport(run,tr("Export cancelled. No file was written."));});
    progress->show();
    if(run->finished) return;
    run->jobRequested=true;
    m_client->request(base()+"/export/"+format+"/jobs",{{"job_id",run->job},{"mode","formulas"}},[this,run](QJsonObject view,QString error){
        // Cancelled while the job was being created: the cancel may have
        // reached the service first, so the job is discarded again.
        // Releasing the job deletes its export file; the export is released
        // as well in case it completed in between.
        if(run->finished) { if(error.isEmpty()) { const auto job=run->job; discardJob(job,[this,job]{releaseExport(job);}); } return; }
        pollLargeExport(run,view,error);
    });
}

void MainWindow::pollLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &view, const QString &error) {
    if(run->finished) return;
    if(!error.isEmpty()) { finishLargeExport(run,tr("Export failed: %1").arg(error)); return; }
    if(view["job_id"]!=run->job) {
        finishLargeExport(run,tr("Export failed. The service replied for a different job."));
        return;
    }
    const auto status=view["status"].toString();
    if(status=="running") {
        run->progress->setLabelText(tr("Preparing • %1 • %2 processed").arg(oneLine(view["phase"].toString(),60)).arg(qint64(view["completed"].toDouble())));
        QTimer::singleShot(250,this,[this,run]{
            if(run->finished) return;
            m_client->request("/v1/jobs/"+run->job,{},[this,run](QJsonObject view,QString error){pollLargeExport(run,view,error);},false);
        });
        return;
    }
    if(status!="completed") {
        const auto failure=view["error"].toObject()["message"].toString();
        finishLargeExport(run,status=="cancelled"?tr("Export cancelled. No file was written."):tr("Export failed: %1").arg(failure.isEmpty()?status:failure));
        return;
    }
    downloadLargeExport(run,view["result"].toObject());
}

void MainWindow::downloadLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &result) {
    // The export belongs to our job. Never download or release a different
    // identifier supplied by a mismatched completion response.
    run->exportId=run->job;
    run->progress->setProperty("exportId",run->exportId);
    static const QRegularExpression digest(QRegularExpression::anchoredPattern("[0-9a-f]{64}"));
    if(result["export_id"]!=run->job || result["bytes"].toInteger()<=0
       || !digest.match(result["sha256"].toString()).hasMatch() || !ConversionReportView::validExportReport(result)) {
        finishLargeExport(run,tr("Export failed. The service returned an incomplete or inconsistent export report."));
        return;
    }
    if(result["state"]!=run->target["expected_state"] || !matchesTarget(run->target)) {
        finishLargeExport(run,tr("Export inputs changed. Refresh the workbook and export again."));
        return;
    }
    if(conflictsWithNative(run->path,run->native)) { finishLargeExport(run,ExportWriter::conflictMessage()); return; }
    run->file=std::make_unique<QSaveFile>(run->path);
    if(!run->file->open(QIODevice::WriteOnly)) { finishLargeExport(run,"Spreadsheet destination failed: "+run->file->errorString()); return; }
    const qint64 total=qint64(result["bytes"].toDouble());
    run->progress->setRange(0,1000); run->progress->setValue(0);
    if(run->finished) return;  // Cancel also destroys the temporary destination.
    run->progress->setLabelText(tr("Downloading %1 of %2…").arg(byteText(0),byteText(total)));
    run->reply=m_client->download(run->exportId,run->file.get(),[this,run,result](QJsonObject received,QString error){
        run->reply=nullptr;
        if(run->finished) return;
        if(!error.isEmpty()) { finishLargeExport(run,tr("Export download failed: %1").arg(error)); return; }
        if(received["bytes"].toDouble()!=result["bytes"].toDouble() || received["sha256"].toString()!=result["sha256"].toString()) {
            finishLargeExport(run,tr("The downloaded file does not match the export's size and SHA-256. The destination was not changed.")); return;
        }
        reviewLargeExport(run,result);
    },[run](qint64 received,qint64 total){
        if(run->finished || !run->progress || total<=0) return;
        run->progress->setValue(int(received*1000/total));
        if(run->finished) return;
        run->progress->setLabelText(tr("Downloading %1 of %2…").arg(byteText(received),byteText(total)));
    });
}

void MainWindow::reviewLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &result) {
    // The verified bytes stay in QSaveFile. Release the server copy now so
    // neither its retention period nor a reconnect can affect the review.
    releaseExport(run->exportId);
    run->exportId.clear();
    run->jobRequested=false;
    run->progress->hide();
    if(run->finished) return;
    if(!matchesTarget(run->target) || result["state"]!=run->target["expected_state"]) {
        finishLargeExport(run,tr("Export inputs changed. Refresh the workbook and export again."));
        return;
    }
    auto *dialog=new QDialog(this);
    run->review=dialog;
    dialog->setObjectName("exportReportDialog");
    dialog->setWindowTitle(tr("Review %1 export").arg(run->format.toUpper()));
    dialog->resize(680,480);
    auto *layout=new QVBoxLayout(dialog);
    auto *heading=new QLabel(tr("Save this workbook as %1?").arg(oneLine(QFileInfo(run->path).fileName(),120)),dialog);
    heading->setToolTip(plainTip(QDir::toNativeSeparators(run->path)));
    heading->setWordWrap(true); heading->setTextFormat(Qt::PlainText);
    layout->addWidget(heading);
    auto *scope=new QPlainTextEdit(dialog);
    scope->setObjectName("exportReviewScope"); scope->setAccessibleName(tr("Export details"));
    scope->setReadOnly(true); scope->setPlainText(reportScopeLines(result).join('\n'));
    auto *view=new ConversionReportView(dialog); view->setReport(result);
    const bool entries=view->tree()->topLevelItemCount()>0;
    if(entries) scope->setMaximumHeight(120);
    layout->addWidget(scope,entries?0:1);
    view->setVisible(entries); layout->addWidget(view,1);
    auto *note=new QLabel(entries
        ? tr("Expand an item to see affected locations. Saving accepts these changes in the export. Your native workbook stays unchanged.")
        : tr("Your native workbook stays unchanged."),dialog);
    note->setWordWrap(true); layout->addWidget(note);
    auto *buttons=new QDialogButtonBox(dialog);
    auto *save=buttons->addButton(tr("Save export"),QDialogButtonBox::AcceptRole);
    save->setObjectName("exportSave"); save->setAutoDefault(false); save->setDefault(false);
    auto *cancel=buttons->addButton(QDialogButtonBox::Cancel);
    cancel->setObjectName("exportCancel"); cancel->setDefault(true); cancel->setFocus();
    layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::accepted,dialog,&QDialog::accept);
    connect(buttons,&QDialogButtonBox::rejected,dialog,&QDialog::reject);
    connect(dialog,&QDialog::finished,this,[this,run](int choice){
        if(run->finished) return;
        if(choice!=QDialog::Accepted) { finishLargeExport(run,tr("Export cancelled. No file was written.")); return; }
        if(!matchesTarget(run->target) || run->generation!=m_client->generation()) {
            finishLargeExport(run,tr("Export inputs changed. Refresh the workbook and export again."));
            return;
        }
        if(conflictsWithNative(run->path,run->native)) { finishLargeExport(run,ExportWriter::conflictMessage()); return; }
        if(!run->file->commit()) { finishLargeExport(run,"Spreadsheet destination failed: "+run->file->errorString()); return; }
        finishLargeExport(run);
        m_status->setText(tr("Workbook exported • Native workbook retained"));
    });
    m_status->setText(tr("Review the export before saving"));
    dialog->open();
}

void MainWindow::finishLargeExport(const std::shared_ptr<LargeExport> &run, const QString &error, const std::function<void()> &cleaned) {
    if(run->finished) { if(cleaned) cleaned(); return; }
    run->finished=true;
    if(m_largeExport==run) m_largeExport.reset();
    disconnect(run->session);
    if(run->reply) RestClient::cancel(run->reply);
    if(run->file) { run->file->cancelWriting(); run->file.reset(); }
    if(run->review) { run->review->hide(); run->review->deleteLater(); }
    if(run->progress) { run->progress->hide(); run->progress->deleteLater(); }
    // Releasing the export also forgets its job; before the export exists the
    // job itself is cancelled and released.
    if(m_client->generation()!=run->generation) { if(cleaned) cleaned(); }
    else if(!run->exportId.isEmpty()) releaseExport(run->exportId,cleaned);
    else if(run->jobRequested) { const auto job=run->job; discardJob(job,[this,job,cleaned]{releaseExport(job,cleaned,1);}); }
    else if(cleaned) cleaned();
    setBusy(m_client->url().isEmpty(),error.isEmpty()?QString():tr("Export ended • No file written"));
    if(!error.isEmpty()) issue(error);
}

void MainWindow::exportFile() {
    if(m_busy || m_unknown || m_info.isEmpty() || m_relationalActive) return;
    if(m_viewTab) { m_viewTab->chooseExport(); return; }
    const auto generation=m_client->generation();
    if(m_model->projected()){
        const auto target=targetContext();const auto criteria=m_listSpec;const auto hiddenRows=m_hiddenRows,hiddenColumns=m_hiddenColumns;
        ExportFileDialog dialog(this,{tr("CSV (*.csv)"),tr("Excel workbook (*.xlsx)"),tr("OpenDocument spreadsheet (*.ods)")});dialog.setWindowTitle(tr("Export visible list values (formulas become values)"));
        connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
        if(dialog.exec()==QDialog::Accepted && generation==m_client->generation() && matchesTarget(target) && m_model->projected() && m_listSpec==criteria && m_hiddenRows==hiddenRows && m_hiddenColumns==hiddenColumns)exportListTo(dialog.selectedFiles().value(0),dialog.format());return;
    }
    auto range=selectedRange(); if(range.isEmpty()) return;
    auto target=targetContext(range);
    ExportFileDialog dialog(this,{tr("CSV (*.csv)"),tr("Excel workbook (*.xlsx)"),tr("OpenDocument spreadsheet (*.ods)")});
    dialog.setWindowTitle(tr("Export data"));
    connect(m_client,&RestClient::configured,&dialog,&QDialog::reject);
    if(dialog.exec()!=QDialog::Accepted || generation!=m_client->generation() || !matchesTarget(target)) return;
    const auto path=dialog.selectedFiles().value(0), format=dialog.format();
    if(path.isEmpty()) return;
    if(format=="csv") {
        QMessageBox question(QMessageBox::Question,tr("CSV values export"),tr("Export selected values from one consistent input state? Formulas, styles, other sheets and native metadata are omitted. Blank, NULL and empty text all become empty fields. The native workbook is retained."),
                QMessageBox::Yes|QMessageBox::Cancel,this);
        question.setDefaultButton(QMessageBox::Cancel);
        question.setOption(QMessageBox::Option::DontUseNativeDialog);
        connect(m_client, &RestClient::configured, &question, &QDialog::reject);
        const auto answer = question.exec();
        if (generation != m_client->generation()) issue(tr("The service session changed. Export cancelled."));
        else if (answer == QMessageBox::Yes && matchesTarget(target)) exportCsvTo(path,target);
        return;
    }
    QStringList choices{tr("Inputs and supported formulas"),tr("Calculated values")};
    choices << tr("Whole workbook: inputs and supported formulas") << tr("Whole workbook: calculated values");
    QInputDialog options(this);
    options.setWindowTitle(tr("Spreadsheet export"));
    options.setLabelText(tr("Export cells as"));
    options.setComboBoxItems(choices);
    connect(m_client, &RestClient::configured, &options, &QDialog::reject);
    const auto answer = options.exec();
    if (generation != m_client->generation()) {
        issue(tr("The service session changed. Export cancelled."));
        return;
    }
    const auto choiceIndex = choices.indexOf(options.textValue());
    if (answer != QDialog::Accepted || choiceIndex < 0 || !matchesTarget(target)) return;
    if (choiceIndex == 2) { exportWorkbookFile(path,format); return; }
    if(choiceIndex>=2) target["scope"]="workbook";
    exportSpreadsheetTo(path,format,choiceIndex%2==1?"values":"formulas",target);
}

bool MainWindow::reviewInlineExport(const QJsonObject &result, const QString &scope) {
    const bool list=scope=="list";
    const auto title=list?tr("Review list values export"):tr("Review spreadsheet export");
    const auto question=list?tr("Save this visible list snapshot?"):
        scope=="workbook"?tr("Save this whole-workbook snapshot?"):tr("Save this selection snapshot?");
    QMessageBox review(QMessageBox::Question,title,question,QMessageBox::Yes|QMessageBox::Cancel,this);
    review.setObjectName(list?"listExportReview":"spreadsheetExportReview");
    review.setOption(QMessageBox::Option::DontUseNativeDialog);
    review.setTextFormat(Qt::PlainText); review.setDefaultButton(QMessageBox::Cancel);
    QStringList report;
    for(const auto &line:result["report"].toArray()) report.append(line.toString());
    review.setInformativeText(report.join('\n'));
    const auto generation=m_client->generation();
    connect(m_client,&RestClient::configured,&review,&QDialog::reject);
    const auto choice=review.exec();
    setBusy(m_client->url().isEmpty());
    if(generation!=m_client->generation()) {
        issue(tr("The service session changed during export review. No file was written."));
        return false;
    }
    return choice==QMessageBox::Yes;
}

void MainWindow::exportListTo(const QString &path,const QString &format) {
    if(m_busy || m_unknown || path.isEmpty() || !QStringList{"csv","xlsx","ods"}.contains(format))return;
    const auto target=listValuesRequest(false);if(target.isEmpty())return;
    const auto criteria=m_listSpec;const auto hiddenRows=m_hiddenRows,hiddenColumns=m_hiddenColumns;const auto generation=m_client->generation();const auto native=m_info["path"].toString();
    if(conflictsWithNative(path,native)){issue("Export destination is the native workbook or one of its SQLite recovery files. Choose another file.");return;}
    captureGridDraft(false);if(!resolveDraft())return;
    if(m_busy || generation!=m_client->generation() || !matchesTarget(target) || !m_model->projected() || m_listSpec!=criteria)return;
    auto request=target;request.remove("workbook");setBusy(true,"Preparing visible list values…");
    m_client->requestInSession(base()+"/list/export/"+format,request,[this,target,criteria,hiddenRows,hiddenColumns,native,path,format](QJsonObject result,QString error){
        const auto current=[&]{
            return matchesTarget(target) && m_model->projected() && m_listSpec==criteria
                && m_hiddenRows==hiddenRows && m_hiddenColumns==hiddenColumns;
        };
        if(!error.isEmpty() || !current() || result["state"]!=target["expected_state"]) {
            setBusy(m_client->url().isEmpty());
            issue(error.isEmpty()?tr("List export inputs changed. Review again."):error);
            return;
        }
        CsvExport::Snapshot snapshot;
        if(format=="csv" && !CsvExport::decode(result,snapshot)) {
            setBusy(m_client->url().isEmpty());
            issue(CsvExport::invalidSnapshot());
            return;
        }
        if(!reviewInlineExport(result,"list") || !current()) return;
        if(conflictsWithNative(path,native)){issue(ExportWriter::conflictMessage());return;}
        QString failure;
        if(format=="csv") {
            if(!CsvExport::save(path,snapshot,native,failure)) issue(failure);
            else m_status->setText(snapshot.companion.isEmpty()?"List CSV exported":"List CSV and date/time companion exported");
            return;
        }
        if(!ExportWriter::save(path,native,result,failure))issue(failure);
        else m_status->setText("List values exported in display order • Native workbook retained");
    });
}

void MainWindow::exportSpreadsheetTo(const QString &path, const QString &format, const QString &mode, QJsonObject target) {
    if(m_busy || path.isEmpty()) return;
    // Whole-workbook formulas use the export job and a streamed download.
    if(target.value("scope").toString()=="workbook" && mode=="formulas") { if(target.isEmpty() || matchesTarget(target)) exportWorkbookFile(path,format); return; }
    if(target.isEmpty()) { const auto range=selectedRange(); if(range.isEmpty()) return; target=targetContext(range); }
    if(!matchesTarget(target) || (target.value("scope").toString()!="workbook" && intersectsHidden(target["r1"].toInt(1),target["c1"].toInt(1),target["r2"].toInt(1),target["c2"].toInt(1)))) { issue("Review a visible export selection first."); return; }
    const auto native=m_info["path"].toString(); if(conflictsWithNative(path,native)) { issue(ExportWriter::conflictMessage()); return; }
    auto request=target; request.remove("workbook"); request.remove("expected_state"); request["mode"]=mode;
    setBusy(true,"Preparing spreadsheet snapshot…");
    m_client->requestInSession(base()+"/export/"+format,request,[this,path,native,target](QJsonObject result,QString error) {
        if(!error.isEmpty() || !matchesTarget(target) || result["state"]!=target["expected_state"]) {
            setBusy(m_client->url().isEmpty());
            issue(error.isEmpty()?tr("Export inputs changed. Review again."):error);
            return;
        }
        if(!reviewInlineExport(result,target["scope"].toString()) || !matchesTarget(target)) return;
        if(conflictsWithNative(path,native)) { issue(ExportWriter::conflictMessage()); return; }
        QString failure;
        if(!ExportWriter::save(path,native,result,failure)) issue(failure);
        else m_status->setText("Spreadsheet exported • Native workbook retained");
    });
}


void MainWindow::inspectNativeFile(const QString &path) {
    if(m_busy || path.isEmpty()) return;
    setBusy(true,"Inspecting native file read-only…");
    m_client->requestInSession("/v1/recovery/inspect",{{"path",path}},[this](QJsonObject result,QString error){
        setBusy(m_client->url().isEmpty(),error.isEmpty()?"Native inspection complete":"Native inspection failed");
        if(!error.isEmpty()) { issue(error); return; }
        QStringList report; for(const auto &line:result["report"].toArray()) report.append(line.toString());
        const auto inputs=result["inputs"].toObject();
        QMessageBox box(QMessageBox::Information,tr("Native file inspection"),
            inputs["inputs_valid"].toBool()?tr("Storage and bounded input checks passed."):tr("Storage checks passed. Input inspection found issues or reached a limit; review Details."),QMessageBox::Ok,this);
        QStringList details;
        for(const auto &entry:inputs["issues"].toArray()) {
            const auto item=entry.toObject();
            details.append(item["sheet"].toString()+"!"+QString::number(item["row"].toInt())+","+QString::number(item["col"].toInt())+": "+item["code"].toString()+" — "+item["message"].toString());
        }
        box.setDetailedText(details.join('\n'));
        box.setObjectName("nativeInspectionReview");
        box.setOption(QMessageBox::Option::DontUseNativeDialog); box.setTextFormat(Qt::PlainText);
        box.setInformativeText(result["path"].toString()+"\n"+report.join('\n'));
        connect(m_client,&RestClient::configured,&box,&QDialog::reject);
        box.exec();
    });
}

void MainWindow::updateTableActions() {
    const bool sheet = !m_info.isEmpty() && !sheetCovered() && m_model && !m_model->projected();
    const bool readOnly = !m_info.isEmpty() && m_info.value("readonly").toBool();
    const bool editable = sheet && !m_busy && !m_unknown && !readOnly;
    if (m_insertTableAction) setEditingEnabled(m_insertTableAction, editable);
    if (m_toggleAutoFilterAction) {
        setEditingEnabled(m_toggleAutoFilterAction, editable);
        QSignalBlocker block(m_toggleAutoFilterAction);
        bool checked = false;
        if (sheet) {
            QJsonObject range;
            const bool rangeOk = selectionProblem(&range).isEmpty() && !range.isEmpty();
            const auto tbl = rangeOk
                ? m_model->sheetTablesIndex().tableAt(range["r1"].toInt(), range["c1"].toInt())
                : SheetTablesIndex::TableEntry{};
            checked = tbl.isValid() ? tbl.autoFilter : m_model->sheetTablesIndex().hasAutoFilter();
        }
        m_toggleAutoFilterAction->setChecked(checked);
    }
}

void MainWindow::insertOrEditTable() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool() || sheetCovered()) return;
    if (m_model->projected()) {
        issue(tr("Clear the list view before inserting or editing a table."));
        return;
    }
    const auto range = selectedRange();
    if (range.isEmpty()) return;
    const auto target = targetContext(range);
    captureGridDraft(false);
    if (!resolveDraft() || !matchesTarget(target)) return;

    const int r1 = range["r1"].toInt();
    const int c1 = range["c1"].toInt();
    const int r2 = range["r2"].toInt();
    const int c2 = range["c2"].toInt();
    const auto existing = m_model->sheetTablesIndex().tableAt(r1, c1);
    const int dispR1 = existing.isValid() ? existing.r1 : r1;
    const int dispC1 = existing.isValid() ? existing.c1 : c1;
    const int dispR2 = existing.isValid() ? existing.r2 : r2;
    const int dispC2 = existing.isValid() ? existing.c2 : c2;
    const QString rangeText = QStringLiteral("%1%2:%3%4")
        .arg(SheetModel::columnName(dispC1)).arg(dispR1)
        .arg(SheetModel::columnName(dispC2)).arg(dispR2);

    QSet<QString> usedNames = m_workbookTableNames;
    for (const auto &value : m_names) {
        const auto obj = value.toObject();
        if (obj["scope_sheet_id"].toString().isEmpty()) {
            const QString n = obj["name"].toString();
            if (!n.isEmpty()) usedNames.insert(n.toLower());
        }
    }
    TableDialog dlg(
        rangeText,
        existing,
        m_model->sheetTablesIndex().nextDefaultTableName(usedNames),
        this,
        dispR2 - dispR1 + 1);
    if (const auto use = existing.isValid() ? viewUse("sheet_table", existing.id) : QString(); !use.isEmpty()) dlg.setUse(use);
    if (dlg.exec() != QDialog::Accepted) return;
    if (!matchesTarget(target)) {
        issue(tr("The workbook changed while editing table options. Try again."));
        return;
    }
    if (dlg.deleteRequested() && existing.isValid()) {
        submit({
            {"action", "sheet_table_delete"},
            {"sheet", m_model->sheet()},
            {"table_id", existing.id},
            {"label", "Remove table"},
        });
        return;
    }
    submit(dlg.savePayload(m_model->sheet(), r1, c1, r2, c2));
}

void MainWindow::toggleAutoFilter() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value("readonly").toBool() || sheetCovered()) {
        updateTableActions();
        return;
    }
    if (m_model->projected()) {
        issue(tr("Clear the list view before toggling AutoFilter."));
        updateTableActions();
        return;
    }
    captureGridDraft(false);
    if (!resolveDraft()) {
        updateTableActions();
        return;
    }
    const auto range = selectedRange();
    const auto tbl = !range.isEmpty()
        ? m_model->sheetTablesIndex().tableAt(range["r1"].toInt(), range["c1"].toInt())
        : SheetTablesIndex::TableEntry{};
    if (tbl.isValid()) {
        const bool nextFilter = !tbl.autoFilter;
        QJsonObject payload{
            {"action", "sheet_table_save"},
            {"sheet", m_model->sheet()},
            {"table_id", tbl.id},
            {"name", tbl.name},
            {"r1", tbl.r1},
            {"c1", tbl.c1},
            {"r2", tbl.r2},
            {"c2", tbl.c2},
            {"header_row", tbl.headerRow},
            {"totals_row", tbl.totalsRow},
            {"columns", tbl.columns},
            {"auto_filter", nextFilter},
            {"filters", nextFilter ? tbl.filters : QJsonArray{}},
            {"label", nextFilter ? QStringLiteral("Enable table AutoFilter") : QStringLiteral("Disable table AutoFilter")},
        };
        if (!tbl.styleName.isEmpty() || tbl.showFirstColumn || tbl.showLastColumn || tbl.showRowStripes || tbl.showColumnStripes) {
            QJsonObject styleObj{
                {"show_first_column", tbl.showFirstColumn},
                {"show_last_column", tbl.showLastColumn},
                {"show_row_stripes", tbl.showRowStripes},
                {"show_column_stripes", tbl.showColumnStripes},
            };
            if (!tbl.styleName.isEmpty()) styleObj["name"] = tbl.styleName;
            payload["style"] = styleObj;
        }
        if (submit(payload).isEmpty()) updateTableActions();
        return;
    }
    if (m_model->sheetTablesIndex().hasAutoFilter()) {
        if (submit({
            {"action", "auto_filter_clear"},
            {"sheet", m_model->sheet()},
            {"label", "Clear AutoFilter"},
        }).isEmpty()) {
            updateTableActions();
        }
        return;
    }
    if (range.isEmpty()) {
        updateTableActions();
        return;
    }
    const int r1 = range["r1"].toInt();
    const int c1 = range["c1"].toInt();
    const int r2 = range["r2"].toInt();
    const int c2 = range["c2"].toInt();
    if (m_model->sheetTablesIndex().overlapsAnyTable(r1, c1, r2, c2)) {
        issue(tr("Selection overlaps an Excel table; select inside the table to toggle its filter buttons or select outside tables."));
        updateTableActions();
        return;
    }
    if (submit({
        {"action", "auto_filter_set"},
        {"sheet", m_model->sheet()},
        {"r1", r1},
        {"c1", c1},
        {"r2", r2},
        {"c2", c2},
        {"filters", QJsonArray{}},
        {"label", "Set AutoFilter"},
    }).isEmpty()) {
        updateTableActions();
    }
}

void MainWindow::updateAttachmentActions() {
    const bool hasSheet = !m_info.isEmpty() && !sheetCovered() && m_model != nullptr;
    const bool readOnly = !m_info.isEmpty() && m_info.value(QStringLiteral("readonly")).toBool();
    const bool editable = hasSheet && !m_busy && !m_unknown && !readOnly;
    if (m_insertLinkAction) setEditingEnabled(m_insertLinkAction, editable);
    if (m_insertCommentAction) setEditingEnabled(m_insertCommentAction, editable);
}

void MainWindow::syncCommentsPanel(bool bindNow) {
    if (!m_commentsPanel) return;
    if (m_info.isEmpty() || !m_model || m_model->workbook().isEmpty() || m_model->sheet().isEmpty()) {
        m_commentsPanel->clear();
        return;
    }
    if (bindNow) {
        m_commentsPanel->bind(
            m_info.value(QStringLiteral("id")).toString(),
            m_model->sheet(),
            sheetNameForId(m_model->sheet()),
            m_info.value(QStringLiteral("state")).toString(),
            m_info.value(QStringLiteral("readonly")).toBool());
    }
    m_commentsPanel->setBusy(m_busy || m_unknown || sheetCovered() || m_formulaCrossSheet || m_externalPicking || chartPickActive());
    const QModelIndex cur = m_grid ? m_grid->currentIndex() : QModelIndex{};
    if (cur.isValid()) {
        int row1 = m_model->sourceRow(cur.row()) + 1;
        int col1 = cur.column() + 1;
        if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
            const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
            row1 = anchor.first;
            col1 = anchor.second;
        }
        if (row1 >= 1 && col1 >= 1) {
            m_commentsPanel->setActiveCell(row1, col1);
        }
    }
}

bool MainWindow::confirmRichTextEdit(int row1, int col1) {
    Q_UNUSED(row1);
    Q_UNUSED(col1);
    QMessageBox box(QMessageBox::Warning,
                    tr("Edit Rich-Text Cell"),
                    tr("This cell contains rich-text formatting. Editing its text will remove character-level formatting. Continue?"),
                    QMessageBox::Yes | QMessageBox::Cancel,
                    this);
    box.setObjectName(QStringLiteral("richTextEditConfirmDialog"));
    box.setOption(QMessageBox::Option::DontUseNativeDialog, true);
    box.setTextFormat(Qt::PlainText);
    box.setDefaultButton(QMessageBox::Cancel);
    return box.exec() == QMessageBox::Yes;
}

void MainWindow::insertOrEditHyperlink() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value(QStringLiteral("readonly")).toBool() || sheetCovered()) return;
    const QModelIndex cur = m_grid ? m_grid->currentIndex() : QModelIndex{};
    if (!cur.isValid()) return;
    int row1 = m_model->sourceRow(cur.row()) + 1;
    int col1 = cur.column() + 1;
    if (row1 < 1 || col1 < 1) return;
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
        row1 = anchor.first;
        col1 = anchor.second;
    }
    const auto target = targetContext({{QStringLiteral("row"), row1}, {QStringLiteral("col"), col1}});
    captureGridDraft(false);
    if (!resolveDraft() || !matchesTarget(target)) return;

    const int viewR = m_model->viewRow(row1 - 1);
    const QModelIndex anchorIdx = viewR >= 0 ? m_model->index(viewR, col1 - 1) : cur;
    const QJsonObject cell = m_model->cell(anchorIdx);
    const QJsonObject existing = cell.value(QStringLiteral("hyperlink")).toObject();
    const bool cellIsBlank = !cell.value(QStringLiteral("source_omitted")).toBool()
        && (cell.isEmpty()
            || cell.value(QStringLiteral("kind")).toString() == QLatin1String("blank")
            || cell.value(QStringLiteral("source")).toString().isEmpty());
    const QString addr = SheetModel::columnName(col1) + QString::number(row1);

    HyperlinkDialog dlg(addr, existing, cellIsBlank, this);
    if (dlg.exec() != QDialog::Accepted) return;
    if (!matchesTarget(target)) return;

    QJsonObject op = dlg.savePayload(m_model->sheet(), row1, col1);
    op.insert(QStringLiteral("workbook"), target.value(QStringLiteral("workbook")));
    op.insert(QStringLiteral("expected_state"), target.value(QStringLiteral("expected_state")));
    submit(std::move(op));
}

void MainWindow::removeHyperlink() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value(QStringLiteral("readonly")).toBool() || sheetCovered()) return;
    const QModelIndex cur = m_grid ? m_grid->currentIndex() : QModelIndex{};
    if (!cur.isValid()) return;
    int row1 = m_model->sourceRow(cur.row()) + 1;
    int col1 = cur.column() + 1;
    if (row1 < 1 || col1 < 1) return;
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
        row1 = anchor.first;
        col1 = anchor.second;
    }
    const auto target = targetContext({{QStringLiteral("row"), row1}, {QStringLiteral("col"), col1}});
    captureGridDraft(false);
    if (!resolveDraft() || !matchesTarget(target)) return;
    submit({
        {QStringLiteral("action"), QStringLiteral("hyperlink_delete")},
        {QStringLiteral("sheet"), m_model->sheet()},
        {QStringLiteral("row"), row1},
        {QStringLiteral("col"), col1},
        {QStringLiteral("workbook"), target.value(QStringLiteral("workbook"))},
        {QStringLiteral("expected_state"), target.value(QStringLiteral("expected_state"))},
    });
}

void MainWindow::openCellHyperlink(int row1, int col1, const QJsonObject &hyperlink) {
    Q_UNUSED(row1);
    Q_UNUSED(col1);
    if (hyperlink.isEmpty()) return;
    const QString kind = hyperlink.value(QStringLiteral("target_kind")).toString();
    const QString target = hyperlink.value(QStringLiteral("target")).toString();
    if (target.isEmpty()) return;

    if (kind == QLatin1String("url") || kind == QLatin1String("mailto")) {
        CellAttachments::confirmAndOpenExternalLink(this, kind, target);
        return;
    }
    if (kind == QLatin1String("file")) {
        CellAttachments::showFileLinkSafetyNotice(this, target);
        return;
    }
    if (kind == QLatin1String("location")) {
        navigateToInternalLocation(target);
        return;
    }
}

void MainWindow::navigateToInternalLocation(const QString &target) {
    auto reportMissing = [this](const QString &message) {
        if (m_status) m_status->setText(message);
        if (m_refreshBanner) {
            m_refreshBanner->showBanner(
                InlineBanner::Tone::Warning,
                QStringLiteral("issues"),
                message);
        } else {
            issue(message);
        }
    };

    const auto parsed = CellAttachments::parseInternalLocation(target);
    if (parsed.isRange) {
        if (!parsed.sheetName.isEmpty()) {
            int targetTab = -1;
            for (int i = 0; i < m_tabs->count(); ++i) {
                if (m_tabs->tabText(i).compare(parsed.sheetName, Qt::CaseInsensitive) == 0) {
                    targetTab = i;
                    break;
                }
            }
            if (targetTab < 0) {
                reportMissing(tr("Hyperlink target sheet \"%1\" does not exist or is hidden.").arg(parsed.sheetName));
                return;
            }
            if (m_tabs->tabData(targetTab).toString() != m_model->sheet()) {
                captureGridDraft(false);
                if (!resolveDraft()) return;
                m_tabs->setCurrentIndex(targetTab);
                if (m_tabs->currentIndex() != targetTab) return;
            }
        }
        if (m_model->projected()) {
            if (parsed.r1 == parsed.r2 && parsed.c1 == parsed.c2) {
                const int vr = m_model->viewRow(parsed.r1 - 1);
                if (vr < 0) {
                    reportMissing(tr("Hyperlink target %1%2 is hidden by the active filter.")
                                      .arg(SheetModel::columnName(parsed.c1)).arg(parsed.r1));
                    return;
                }
                const auto idx = m_model->index(vr, parsed.c1 - 1);
                m_grid->setCurrentIndex(idx);
                m_grid->scrollTo(idx);
                m_frozenTop->focusCurrent();
                return;
            }
            reportMissing(tr("Clear the list view before navigating to multi-cell range \"%1\".").arg(target));
            return;
        }
        goToRange(parsed.r1, parsed.c1, parsed.r2, parsed.c2, parsed.r1, parsed.c1);
        return;
    }

    if (!m_namesReady) {
        reportMissing(tr("Defined names are still loading. Try opening \"%1\" again in a moment.").arg(target));
        return;
    }
    const QJsonObject name = nameByText(parsed.definedName);
    if (name.isEmpty()) {
        reportMissing(tr("Hyperlink target \"%1\" was not found in this workbook.").arg(target));
        return;
    }
    if (name.value(QStringLiteral("broken")).toBool()) {
        reportMissing(tr("Hyperlink target name \"%1\" no longer refers to valid cells.").arg(parsed.definedName));
        return;
    }
    if (m_model->projected() && name.value(QStringLiteral("sheet_id")).toString() == m_model->sheet()) {
        const bool isRangeName = name.value(QStringLiteral("kind")).toString(QStringLiteral("range")) == QLatin1String("range");
        const int r1 = name.value(QStringLiteral("row1")).toInt();
        const int c1 = name.value(QStringLiteral("col1")).toInt();
        const int r2 = name.value(QStringLiteral("row2")).toInt();
        const int c2 = name.value(QStringLiteral("col2")).toInt();
        if (isRangeName && r1 >= 1 && r1 == r2 && c1 >= 1 && c1 == c2) {
            const int vr = m_model->viewRow(r1 - 1);
            if (vr < 0) {
                reportMissing(tr("Hyperlink target \"%1\" is hidden by the active filter.").arg(parsed.definedName));
                return;
            }
            const auto idx = m_model->index(vr, c1 - 1);
            m_grid->setCurrentIndex(idx);
            m_grid->scrollTo(idx);
            m_frozenTop->focusCurrent();
            return;
        }
        reportMissing(tr("Clear the list view before navigating to \"%1\".").arg(parsed.definedName));
        return;
    }
    goToName(name);
}

void MainWindow::openCommentsForActiveCell(bool focusComposer) {
    if (!m_commentsPanel || m_info.isEmpty() || sheetCovered()) return;
    m_commentsPanel->show();
    m_commentsPanel->raise();
    syncCommentsPanel(true);
    if (focusComposer) {
        m_commentsPanel->focusComposer();
    }
}

void MainWindow::deleteActiveComment() {
    if (m_busy || m_unknown || m_info.isEmpty() || m_info.value(QStringLiteral("readonly")).toBool() || sheetCovered()) return;
    const QModelIndex cur = m_grid ? m_grid->currentIndex() : QModelIndex{};
    if (!cur.isValid()) return;
    int row1 = m_model->sourceRow(cur.row()) + 1;
    int col1 = cur.column() + 1;
    if (row1 < 1 || col1 < 1) return;
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
        row1 = anchor.first;
        col1 = anchor.second;
    }
    const auto target = targetContext({{QStringLiteral("row"), row1}, {QStringLiteral("col"), col1}});
    captureGridDraft(false);
    if (!resolveDraft() || !matchesTarget(target)) return;
    submit({
        {QStringLiteral("action"), QStringLiteral("comment_delete")},
        {QStringLiteral("sheet"), m_model->sheet()},
        {QStringLiteral("row"), row1},
        {QStringLiteral("col"), col1},
        {QStringLiteral("workbook"), target.value(QStringLiteral("workbook"))},
        {QStringLiteral("expected_state"), target.value(QStringLiteral("expected_state"))},
    });
}

void MainWindow::showCurrentCellMenu() {
    const auto cell=m_grid->currentIndex();
    if(!cell.isValid()) return;
    // Another pane than the focused one can show the cell, and the cell can be scrolled away.
    m_frozenTop->focusCurrent();
    const bool top=cell.row()<m_frozenTop->frozenRows(),left=cell.column()<m_frozenTop->frozenColumns();
    auto *view=top && left?m_frozenTop->cornerView():top?m_frozenTop->view():left?m_frozenTop->leftView():m_grid;
    const auto shown=view->visualRect(view->model()->index(cell.row(),cell.column())).intersected(view->viewport()->rect());
    showCellContextMenu(view,shown.center(),false);
}

void MainWindow::showCellContextMenu(QTableView *view, const QPoint &pos, bool selectAtPosition) {
    if (!view || m_info.isEmpty() || sheetCovered() || !m_model
        || m_pickingReference || m_externalPicking || chartPickActive()
        || m_painterPending || !m_painterRows.isEmpty()
        || m_formulaCrossSheet || activeCellEditor()) {
        return;
    }
    const QModelIndex clicked = selectAtPosition ? view->indexAt(pos) : QModelIndex();
    if (clicked.isValid()) {
        const QModelIndex srcIdx = m_model->index(clicked.row(), clicked.column());
        if (srcIdx.isValid() && !m_grid->selectionModel()->isSelected(srcIdx)) {
            m_grid->setCurrentIndex(srcIdx);
        }
    }
    const QModelIndex cur = m_grid->currentIndex();
    if (!cur.isValid()) return;

    int row1 = m_model->sourceRow(cur.row()) + 1;
    int col1 = cur.column() + 1;
    if (row1 < 1 || col1 < 1) return;
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
        row1 = anchor.first;
        col1 = anchor.second;
    }
    const int viewR = m_model->viewRow(row1 - 1);
    const QModelIndex anchorIdx = viewR >= 0 ? m_model->index(viewR, col1 - 1) : cur;
    const QJsonObject cell = m_model->cell(anchorIdx);
    const QJsonObject hl = cell.value(QStringLiteral("hyperlink")).toObject();
    const bool hasLink = cell.contains(QStringLiteral("hyperlink")) && !hl.isEmpty();
    const bool hasComment = cell.contains(QStringLiteral("comment")) && !cell.value(QStringLiteral("comment")).toObject().isEmpty();
    const bool editable = !m_busy && !m_unknown && !m_info.value(QStringLiteral("readonly")).toBool();

    QMenu menu(this);
    menu.setObjectName(QStringLiteral("cellContextMenu"));

    if (hasLink) {
        auto *openLink = menu.addAction(tr("Open Link…"));
        openLink->setObjectName(QStringLiteral("contextOpenLinkAction"));
        connect(openLink, &QAction::triggered, this, [this, row1, col1, hl] {
            openCellHyperlink(row1, col1, hl);
        });
    }
    auto *editLink = menu.addAction(hasLink ? tr("Edit Link…") : tr("Insert Link…"));
    editLink->setObjectName(QStringLiteral("contextEditLinkAction"));
    editLink->setEnabled(editable);
    connect(editLink, &QAction::triggered, this, &MainWindow::insertOrEditHyperlink);

    if (hasLink) {
        auto *rmLink = menu.addAction(tr("Remove Link"));
        rmLink->setObjectName(QStringLiteral("contextRemoveLinkAction"));
        rmLink->setEnabled(editable);
        connect(rmLink, &QAction::triggered, this, &MainWindow::removeHyperlink);
    }

    menu.addSeparator();

    auto *commentAct = menu.addAction(hasComment ? tr("View / Reply Comment…") : tr("Add Comment"));
    commentAct->setObjectName(QStringLiteral("contextCommentAction"));
    commentAct->setEnabled(hasComment || editable);
    connect(commentAct, &QAction::triggered, this, [this, editable] {
        openCommentsForActiveCell(editable);
    });

    if (hasComment) {
        auto *delComment = menu.addAction(tr("Delete Comment"));
        delComment->setObjectName(QStringLiteral("contextDeleteCommentAction"));
        delComment->setEnabled(editable);
        connect(delComment, &QAction::triggered, this, &MainWindow::deleteActiveComment);
    }

    menu.addSeparator();
    menu.addAction(findChild<QAction *>("querySelectionAction"));

    menu.exec(view->viewport()->mapToGlobal(pos));
}

bool MainWindow::hyperlinkClickEvent(QObject *object, QEvent *event) {
    if (event->type() != QEvent::MouseButtonPress) return false;
    const auto *mouse = static_cast<QMouseEvent *>(event);
    if (mouse->button() != Qt::LeftButton || mouse->modifiers() != Qt::ControlModifier) return false;

    QTableView *targetView = nullptr;
    if (m_grid && object == m_grid->viewport()) {
        targetView = m_grid;
    } else if (m_frozenTop) {
        for (QTableView *pane : m_frozenTop->views()) {
            if (pane && object == pane->viewport()) {
                targetView = pane;
                break;
            }
        }
    }
    if (!targetView || !m_model) return false;

    const QModelIndex clicked = targetView->indexAt(mouse->position().toPoint());
    if (!clicked.isValid()) return false;
    QModelIndex idx = m_model->index(clicked.row(), clicked.column());
    if (!idx.isValid()) return false;

    int row1 = m_model->sourceRow(idx.row()) + 1;
    int col1 = idx.column() + 1;
    if (row1 < 1 || col1 < 1) return false;
    if (!m_model->projected() && !m_sheetGeometry.isEmpty()) {
        const auto anchor = m_sheetGeometry.anchorFor(row1, col1);
        row1 = anchor.first;
        col1 = anchor.second;
        const int vr = m_model->viewRow(row1 - 1);
        if (vr >= 0) idx = m_model->index(vr, col1 - 1);
    }
    if (!m_model->loaded(idx)) return false;

    const QJsonObject item = m_model->cell(idx);
    const QJsonObject hl = item.value(QStringLiteral("hyperlink")).toObject();
    if (!item.contains(QStringLiteral("hyperlink")) || hl.isEmpty()) return false;

    const auto target = targetContext({{QStringLiteral("row"), row1}, {QStringLiteral("col"), col1}});
    captureGridDraft(false);
    if (!resolveDraft() || m_busy || !matchesTarget(target)) return true;

    const int verifiedViewRow = m_model->viewRow(row1 - 1);
    if (verifiedViewRow < 0) return true;
    const QModelIndex verifiedIdx = m_model->index(verifiedViewRow, col1 - 1);
    if (!verifiedIdx.isValid() || !m_model->loaded(verifiedIdx)) return true;
    const QJsonObject verifiedHl = m_model->cell(verifiedIdx).value(QStringLiteral("hyperlink")).toObject();
    if (verifiedHl.isEmpty()) return true;

    m_grid->setCurrentIndex(verifiedIdx);
    openCellHyperlink(row1, col1, verifiedHl);
    return true;
}

