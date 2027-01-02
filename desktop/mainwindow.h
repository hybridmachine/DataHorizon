// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"
#include "sheetmodel.h"
#include "sheetgeometry.h"
#include <QMainWindow>
#include "formulasyntax.h"
#include "formulapoint.h"
#include <QProcess>
#include <QHash>
#include <QSet>
#include <QMap>
#include <QJsonArray>
#include <QPersistentModelIndex>
#include <QItemSelection>
#include <functional>
#include <memory>

class QTableView;
class QLineEdit;
class FormulaLineEdit;
class QFocusEvent;
class QTabBar;
class QLabel;
class QPlainTextEdit;
class QToolBar;
class QPushButton;
class QToolButton;
class FrozenPanes;
class ChartLayer;
class ChartPanel;
class QDockWidget;
class QTimer;
class QMenu;
class QMessageBox;
class QStackedWidget;
class RelationalWorkbench;
class PythonWorkspace;
class NamesPanel;
class NameManagerDialog;
class CommandBand;
class CommandPaletteDialog;
class InlineBanner;
class WorkbookNavigator;
class FunctionHelperDialog;
class AppSettingsDialog;
class CommentsPanel;
class ViewReviewDialog;
class QVBoxLayout;
class QHBoxLayout;
class QKeyEvent;
class ViewTab;
class ViewWizard;
struct ViewDraft;

/**
 * @brief Destination outside the formula bar for cell/range references picked in the grid.
 * @ingroup desktop_core
 *
 * @ref insert receives the exact-match defined name or always-quoted qualified address
 * (e.g. `'Supplies'!B3`, `'Supplies'!B2:B4`). @ref stillValid is queried before each
 * insertion; returning `false` terminates picking without inserting.
 */
struct ReferencePickTarget {
    std::function<void(const QString &)> insert; ///< Callback receiving the picked reference string.
    std::function<bool()> stillValid;            ///< Predicate checked before applying each pick.
};

/**
 * @brief Command-line and test startup configuration for @ref MainWindow.
 * @ingroup desktop_core
 */
struct StartupOptions {
    QString url;               ///< Optional external service URL (`--connect`); empty launches an owned service.
    QString token;             ///< Bearer token for an attached service (`DATAHORIZON_TOKEN`).
    QString handler;           ///< Optional trusted `--handler` Python file path for an owned service.
    QString recoveryDirectory; ///< Override directory for recovery workbooks and unresolved-outcome records.
    QString initialWorkbook;   ///< Workbook path to open immediately on startup.
    QString viewStatePath;     ///< Override path for fallback `QSettings` view-state persistence.
    bool automaticWorkbook = true; ///< When `true` and @ref initialWorkbook is empty, creates a recoverable untitled workbook.
};

/**
 * @brief Primary Qt desktop window coordinating workbook sessions, grid views, and REST mutations.
 * @ingroup desktop_core
 *
 * `MainWindow` owns or attaches to a DataHorizon loopback REST service, binds a virtualized
 * @ref SheetModel, synchronizes @ref SheetGeometry, @ref SheetPresentation, @ref SheetStyles,
 * and @ref SheetTablesIndex, hosts @ref ChartLayer, @ref RelationalWorkbench, and
 * @ref PythonWorkspace, and enforces managed operation receipts and draft-safety guards.
 */
class MainWindow : public QMainWindow {
    Q_OBJECT
public:
    explicit MainWindow(const StartupOptions &options = {}, QWidget *parent = nullptr);
    ~MainWindow() override;
    /// Opens an existing native `.dhwb` workbook (or creates a new one when @p create is `true`).
    void openBook(const QString &path, bool create = false, bool readonly = false,bool repair=false);
    /// Sends one managed operation; returns its `operation_id`, or an empty string when nothing was sent.
    QString submit(QJsonObject operation);
    /**
     * @brief Insert -> Chart: suggests a chart for the current selection, creates it via
     * `chart_create`, and selects it once the chart layer refreshes.
     */
    void insertChart();
    void importCsvText(const QString &text, QJsonObject target = {});
    void importCsvBytes(const QByteArray &bytes, const QString &encoding = "utf-8-sig", const QString &delimiter = ",", QJsonObject target = {}, QJsonObject temporalSchema = {});
    void importSpreadsheetBytes(const QByteArray &bytes, const QString &format = "xlsx", const QString &mode = "formulas", int sheetIndex = 1, QJsonObject target = {});
    void inspectNativeFile(const QString &path);
    void exportSpreadsheetTo(const QString &path, const QString &format = "xlsx", const QString &mode = "formulas", QJsonObject target = {});
    /**
     * @brief Whole-workbook import through the streaming staged-apply path.
     *
     * Streams @p path to an upload, prepares a stage in a background job, presents the
     * conversion report for review, and applies one `workbook_import` operation. Cancelling
     * at any stage changes nothing and releases server-side upload/job resources.
     *
     * @param path Source `.xlsx` or `.ods` file path.
     * @param format Format identifier (`"xlsx"` or `"ods"`).
     * @param mode Formula admission mode (`"mixed"`, `"formulas"`, or `"values"`).
     * @param target Import destination mode (`"replace_empty"` or `"add_sheets"`).
     * @param timezonePolicy Policy for timezone-bearing temporal values.
     * @param dateMode XLSX serial date import mode (`"native"` or `"serial"`).
     */
    void importWorkbookFile(const QString &path, const QString &format, const QString &mode = "mixed",
                            const QString &target = "replace_empty", const QString &timezonePolicy = "reject",
                            const QString &dateMode = "native");
    /// Whole-workbook formulas export through an export job and streamed download into a `QSaveFile`.
    void exportWorkbookFile(const QString &path, const QString &format);
    void exportCsvTo(const QString &path, QJsonObject target = {});
    void saveNamedListView(const QString &name,bool replace = false);
    void applyNamedListView(const QString &name);
    void removeNamedListView(const QString &name);
    void exportListTo(const QString &path,const QString &format = "csv");
    void copyListValues(bool selectionOnly = false);
    void showList(QJsonObject scope);
    /// Returns `true` if @p path points inside the application's recovery workbook directory.
    static bool isRecoveryPath(QString path);
    /// Returns the active virtualized grid @ref SheetModel.
    SheetModel *model() const { return m_model; }
    /// Returns the active sheet's merge index.
    const SheetGeometry &sheetGeometry() const { return m_sheetGeometry; }
    /// Returns the active sheet's RLE row/column sizes, hidden ranges, and frozen panes.
    const SheetPresentation &sheetPresentation() const { return m_presentation; }
    /// The workbook's defined names as last read for the current handle, sorted case-insensitively.
    QJsonArray names() const { return m_names; }
    /// Tables, sources and views with `used_by`, as last read. Compare its `state` before relying on it.
    QJsonObject sqlCatalog() const { return m_sqlCatalog; }
    /**
     * @brief Arms grid reference picking for an external @p target (such as @ref PythonWorkspace).
     *
     * Stays armed across picks until cancelled (`Escape`, caller invalidation, busy guard,
     * model reset, or reconfigured client); switching sheets preserves picking. Starting an
     * external pick cancels an active formula-bar pick, and vice versa.
     */
    bool startExternalReferencePick(ReferencePickTarget target,QString *problem = nullptr);
    /// Cancels any active external reference pick session.
    void cancelExternalReferencePick();
    /// `true` when this window launched its own local service; an attached window never approves code.
    bool ownsService() const { return m_options.url.isEmpty(); }
    /**
     * @brief Sends one `{"approve": key}` command over the owned service's private stdin channel.
     *
     * Returns `false` without writing when attached, when the process is not running, or when
     * @p key is malformed or targets another workbook.
     */
    bool grantCodeApproval(const QString &key);
    /**
     * @brief Requests cooperative cancellation of the currently in-flight operation.
     *
     * Sent directly rather than through submit() while the window is busy, retrying every
     * 100 ms until accepted, completed, or the workbook handle changes.
     */
    void cancelPendingOperation(const QString &operation);
    // A range pick for a Range or Cell source field of the chart panel, so a
    // source is chosen by selecting cells as for a formula. While it is active the grid's selection on any sheet fills
    // the field, the chart stays selected and editing commands are disabled.
    // endChartPick(true) applies the picked range as a typed one would (Enter;
    // nothing when the selection cannot be applied), endChartPick(false) puts
    // the field back (Escape); both return to the chart's sheet, select the
    // chart and focus the field.
    void beginChartPick(const QString &field);
    void endChartPick(bool apply);
    bool chartPickActive() const;
signals:
    // Emitted once when external picking ends; inserted is true when at least
    // one reference was inserted while it was armed.
    void externalPickFinished(bool inserted);
    void serviceReady();
    // Safe to print in unattended checks. Excludes process output and credentials.
    void serviceStartupFailed(const QString &message);
    void workbookReady();
    void operationFinished(bool committed);
    void operationAdmitted(QString operationId);
    void operationReceipt(QJsonObject receipt);
    void namesChanged();
    void sheetGeometryLoaded();
    void sheetPresentationLoaded();
    void sheetTablesLoaded();
protected:
    void closeEvent(QCloseEvent *event) override;
    bool eventFilter(QObject *object, QEvent *event) override;
private:
    void showRelational(bool visible);
    // Enables Insert → Chart, the Select Next/Previous Chart commands and the
    // chart context menu's commands for the workbook, read-only state,
    // projection, workbench and charts shown, and lets the charts
    // be moved and changed only while the sheet takes edits.
    void updateChartActions();
    // Shows the chart panel's dock; it shows the selected chart.
    void showChartPanel();
    void showPythonWorkspace();
    void showNameManager();
    void readNames(const QJsonObject &info);
    void clearNames();
    void publishNames();
    void updateNameControls();
    bool nameWritable(QString *reason) const;
    void nameMessage(const QString &text);
    void connectNamesPanel(NamesPanel *panel);
    QJsonObject nameById(const QString &id) const;
    QJsonObject nameByText(const QString &text) const;
    QString selectionName() const;
    QString nameForRange(int r1,int c1,int r2,int c2) const;
    QString qualifiedReference(int r1,int c1,int r2,int c2) const;
    QString addressText(const QModelIndex &index) const;
    void updateAddress();
    bool selectionReference(QString *reference,QString *problem) const;
    void createName(QWidget *parent);
    void createOrEditNameDefinition(QWidget *parent,const QString &id={});
    void renameName(QWidget *parent,const QString &id);
    void retargetName(QWidget *parent,const QString &id);
    void deleteName(QWidget *parent,const QString &id);
    void insertOrEditTable();
    void toggleAutoFilter();
    void updateTableActions();
    void insertOrEditHyperlink();
    void removeHyperlink();
    void openCellHyperlink(int row1, int col1, const QJsonObject &hyperlink);
    void navigateToInternalLocation(const QString &target);
    void openCommentsForActiveCell(bool focusComposer = true);
    void deleteActiveComment();
    void showCellContextMenu(QTableView *view, const QPoint &pos, bool selectAtPosition = true);
    void showCurrentCellMenu();
    void leaveFormulaForAddress();
    bool confirmRichTextEdit(int row1, int col1);
    void updateAttachmentActions();
    void syncCommentsPanel(bool bindNow = false);
    bool hyperlinkClickEvent(QObject *object, QEvent *event);
    QAction *m_insertTableAction=nullptr;
    QAction *m_insertLinkAction=nullptr;
    QAction *m_insertCommentAction=nullptr;
    QAction *m_toggleAutoFilterAction=nullptr;
    CommentsPanel *m_commentsPanel=nullptr;
    QString m_pendingCommentAddOp;
    QSet<QString> m_workbookTableNames;
    void submitName(QWidget *parent,const QJsonObject &target,QJsonObject operation,const QString &success,const QString &failure);
    void goToName(const QJsonObject &name);
    void goToRange(int r1,int c1,int r2,int c2,int row,int col,int limit = 10000);
    QRect fixedArraySelection() const;
    void selectFixedArray();
    NameManagerDialog *m_nameManager=nullptr;
    quint64 m_namesGeneration=0;
    bool m_namesReady=false,m_namesReadFailed=false;
    QString m_namesHandle,m_nameOperation,m_nameSuccess,m_nameFailure;
    RelationalWorkbench *m_relational=nullptr;
    PythonWorkspace *m_workspace=nullptr;
    QStackedWidget *m_objectStack=nullptr;
    QList<QMenu *> m_sheetMenus;
    // Edit, Format, Sheet and Data: their commands other than view-only ones
    // are disabled while picking a reference for Python.
    QList<QMenu *> m_editingMenus;
    QList<QAction *> m_sheetFileActions;
    bool m_relationalActive=false;
    ViewTab *m_viewTab=nullptr;  // The view that is shown, or none
    QTabBar *m_viewTabs=nullptr;
    QStackedWidget *m_sheetStack=nullptr;
    QString m_viewTabsWorkbook;
    struct {
        QString sheet;
        QPoint current{-1,-1};
        QRect selection;
        QPoint scroll;
    } m_coverPlace;  // Where the grid was when a view or the table workbench covered it.
    bool m_refreshFailed=false;
    bool m_queryClosing=false;
    bool m_skipQueryCleanup=false;
    bool discardQueryDraft();
    QString m_relationalAfterWrite;
    QJsonObject m_tablePromotionDraft;
    void createTableFromSelection();
    void querySelection();
    quint64 m_calculationGeneration=0;
    QString m_activeOperationJob;
    bool m_jobClosing=false,m_allowJobClose=false;
    QString m_jobRecoveryRecord;
    QJsonObject m_activeJobStatus;
    bool preserveJobRecovery(const QJsonObject &workbook,const QString &job,const QJsonObject &status);
    void operationJobs();
    void updateFormulaReferences();
    QList<QColor> formulaReferenceColors(int row,int column) const;
    QRect livePointSourceRect() const;
    qreal livePointDashOffset() const { return m_pointDashOffset; }
    FormulaLineEdit *activeCellEditor(QModelIndex *index = nullptr) const;
    FormulaLineEdit *activeFormulaEditor(bool *inCell = nullptr) const;
    bool canPointFormula() const;
    bool formulaPointingEligible(bool shiftHeld = false, bool ctrlHeld = false) const;
    bool shouldKeepCellEditorOnFocusOut(FormulaLineEdit *editor, QFocusEvent *event);
    bool isFormulaCompanionWidget(QWidget *w) const;
    bool handoffCellEditorToSource(bool preservePointSpan = true);
    void resetPointDragState();
    void clearFormulaPointSession(bool clearCrossSheet = false);
    void onFormulaEditorTextChanged(FormulaLineEdit *editor, bool inCell);
    void onFormulaEditorCursorChanged(FormulaLineEdit *editor);
    void onFormulaReferenceCycled(FormulaLineEdit *editor, int start, int oldLength, int newLength);
    bool formulaPointMouseEvent(QObject *object, QEvent *event);
    bool applyFormulaPointCell(const QModelIndex &cell, bool isPress, bool shiftHeld, bool ctrlHeld);
    void formulaPointAutoScrollTick();
    bool canSwitchSheetForFormula() const;
    void cancelCrossSheetFormula();
    QString sheetNameForId(const QString &sheetId) const;
    void updateLivePointVisuals();
    void startReferencePick();
    void pickOtherSheetReference();
    void finishReferencePick(bool insert);
    bool referenceMouseEvent(QObject *object,QEvent *event);
    void insertExternalReference(int r1,int c1,int r2,int c2);
    void loadFunctionCatalog();
    void showFunctionHelp();
    void traceFormula(const QString &direction);
    void navigateTrace(const QJsonObject &target,const QJsonObject &scope);
    struct DeferredStyleAction {
        QString workbook, sheet, state;
        QPersistentModelIndex current;
        std::function<void()> run;
    };
    DeferredStyleAction m_deferredStyleAction;
    void runWithLoadedCurrentStyle(std::function<void()> fn);
    void flushDeferredStyleAction();
    void startService();
    void buildUi();
    void newBook();
    bool reviewInlineExport(const QJsonObject &result, const QString &scope);
    void refresh(const QString &selectSheet = {});
    void acceptInfo(const QJsonObject &info, const QString &selectSheet = {});
    void issue(const QString &message);
    void setBusy(bool busy, const QString &message = {});
    void sendOperation(const QJsonObject &operation);
    void finishOperation(const QString &action, const QJsonObject &result, QString error);
    void reviewLargeStructure(QJsonObject operation);
    void reviewMergeDiscard(QJsonObject operation, const QJsonObject &receipt);
    void showLargeStructureProgress(const QString &phase);
    // Saved views and sources; implemented in viewchanges.cpp.
    // Every edit passes through sendOperation() or pollLargeStructure(). Both ask reviewViews() first.
    /// Opens the prompt for an edit that views cannot follow. Returns false for any other failure.
    bool reviewViews(const QJsonObject &operation, const QJsonObject &failure);
    void closeViewReview();
    /// Ends the pending operation after its prompt was cancelled. The cell editor shows the stored input again.
    void finishDeclined(const QString &message, bool quiet = false);
    /// Says that the fixes of an answer that was not saved will be filled in, if there are any.
    void showKeptFixes();
    /// Keeps the chosen fixes when the workbook changed before they were saved. Returns true if it said so.
    bool keepViewFixes(const QJsonObject &failure);
    static bool runsInBackground(const QString &action);
    void setupViewBanners(QWidget *host, QVBoxLayout *layout);
    void showViewNotice(const QJsonObject &receipt);
    void updateViewAttention();
    void editView(const QString &id);
    /// Shows in the SQL editor what has to be repaired first for these sources and views.
    void showAttention(const QStringList &wanted);
    // Tabs of open views; implemented in viewtabs.cpp.
    void setupViewTabs(QWidget *strip, QHBoxLayout *layout);
    ViewTab *viewTabAt(int index) const;
    /// Shows an open view in place of the sheet, or the sheet with a null pointer.
    void showViewTab(ViewTab *tab, bool refresh = false);
    void closeViewTab(ViewTab *tab);
    void closeViewTabs();
    void markViewTabs();
    void bindViewTabs();
    bool viewTabKey(QObject *object, const QKeyEvent *event);
    /// Opens the tab of a view, or reads it again when it is open and out of date.
    void openView(const QString &id);
    /// Opens the wizard for a new view, or for the view or the SQL in @p draft. With @p fromEditor, the SQL editor shows what is saved.
    void openWizard(const ViewDraft &draft, bool fromEditor = false);
    /// Every command that makes a new view.
    void newView();
    void chartFromView(ViewTab *tab);
    bool showSqlEditor();
    /// Returns from the table workbench or a view to the sheets, and to the sheet @p id if one is given.
    bool showSheet(const QString &id = {});
    /// Whether the table workbench or a view hides the sheet. Then no command may act on its cells.
    bool sheetCovered() const { return m_relationalActive || m_viewTab; }
    /// Turns the commands and bars of the sheet off or on after sheetCovered() changed from @p before.
    void coverChanged(bool before);
    /// Gives a source another range. @p draft holds the text and the problem of an attempt that was refused.
    void chooseSourceRange(const QString &id = {}, const QJsonObject &draft = {});
    /// The source that reads this name or sheet table, or an empty object.
    QJsonObject sourceOn(const QString &kind, const QString &id) const;
    /// "Used by" for a name or sheet table, or an empty text.
    QString viewUse(const QString &kind, const QString &id) const;
    void publishViewUse();
    /// Structural edits of a sheet that a source reads can be undone. Others clear the history.
    bool undoCoversSheet() const;
    QString undoNote() const;
    void pollLargeStructure(const QString &operationId, int attempts = 3);
    void reconcile();
    void saveCopy(bool firstSave = false);
    void cancelCopy();
    void save(bool copy);
    void copy(bool cut = false);
    void paste(bool valuesOnly = false, bool formatsOnly = false);
    void clearCells(const QString &mode);
    void startFormatPainter();
    void cancelFormatPainter();
    // Charts let the mouse through while a pick or the format painter is on.
    void updateChartPassThrough();
    bool formatPainterMouseEvent(QObject *object,QEvent *event);
    void showFormatCells();
    void enterTemporal();
    void enterLocalized();
    void calculateSelection();
    void updateVisibleCalculations();
    void portableView(bool save);
    void declareRecords();
    void recordCommand();
    void adjustDecimals(int change);
    void format(const QJsonObject &style, QJsonObject target = {}, bool replaceStyle = false);
    void importFile();
    void exportFile();
    void importCsvOptions(const QByteArray &bytes, QJsonObject target, const QString &delimiter, QJsonObject temporalSchema = {});
    void previewCsv(QJsonObject request, QJsonObject target);
    void prepareImport(QJsonObject request, const RestClient::Callback &callback, const QString &format = "csv");
    void importSpreadsheetOptions(const QString &path, const QString &format, QJsonObject target);
    void checkReplaceTarget(const std::function<void(bool,QString)> &done);
    struct ImportReview;
    struct LargeImport;
    struct LargeExport;
    void finishLargeImport(const std::shared_ptr<LargeImport> &run, const QString &error = {}, const std::function<void()> &cleaned = {});
    void pollLargeImport(const std::shared_ptr<LargeImport> &run, const QJsonObject &view, const QString &error);
    void reviewLargeImport(const std::shared_ptr<LargeImport> &run, const QJsonObject &summary);
    void applyLargeImport(const std::shared_ptr<LargeImport> &run);
    void largeImportReceipt(const std::shared_ptr<LargeImport> &run, const QJsonObject &receipt);
    void finishLargeExport(const std::shared_ptr<LargeExport> &run, const QString &error = {}, const std::function<void()> &cleaned = {});
    void pollLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &view, const QString &error);
    void downloadLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &result);
    void reviewLargeExport(const std::shared_ptr<LargeExport> &run, const QJsonObject &result);
    void discardJob(const QString &job, const std::function<void()> &then = {}, int poll = 0);
    void releaseExport(const QString &exportId, const std::function<void()> &then = {}, int attempts = 25);
    void releaseUpload(const QString &upload, const QString &digest, const std::function<void()> &then = {});
    // The large import or export in progress, if any; reset when it ends.
    std::shared_ptr<LargeImport> m_largeImport;
    std::shared_ptr<LargeExport> m_largeExport;
    bool m_largeClosing = false;
    bool csvTypesDialog(QJsonObject &request, const QJsonObject &preview);
    QJsonObject csvImportTarget() const;
    QJsonObject listValuesRequest(bool selectionOnly);
    void namedListDialog(int action);
    void listDialog();
    void applyList();
    void updateListSummary();
    void findDialog(bool replace);
    void queueSummary();
    void requestSummary();
    void clearFindResults();
    void navigateFind(int direction);
    void showFindMatch(int index);
    bool validFindPage(const QJsonObject &result,const QJsonObject &scope,int offset) const;
    void changeSheet(int index);
    bool canChangeStructure();
    void changeStructure(bool columns, bool remove);
    /// Inserts or deletes the selected whole rows or columns. For any other selection it asks which of the two is meant.
    void changeSelectedStructure(bool remove);
    void reportReferenceWarnings(const QJsonObject &receipt);
    QString bindingRejection(const QJsonObject &result);
    void syncSource();
    void fitVisibleWrappedRows();
    void resizeSections(bool columns);
    void setDefaultSectionSizeDialog(bool columns);
    void fitColumns();
    void resetDimensions();
    void mergeSelection(bool center);
    void unmergeSelection();
    void fetchSheetGeometry();
    void applySheetSpans();
    void applyPresentationState(const SheetPresentation &presentation, bool syncSettings);
    void syncPresentationMirrors();
    void scheduleNativePresentationCommit();
    void commitNativePresentation();
    void updateSheetTabActions();
    void chooseSheetTabColor(const QString &sheetId = {});
    void clearSheetTabColor(const QString &sheetId = {});
    void hideSheetById(const QString &sheetId = {});
    void unhideSheetDialog();
    void showSheetTabContextMenu(const QPoint &pos);
    int visibleSheetCount() const;
    int hiddenSheetCount() const;
    void normalizeMergeSelection();
    QPair<int,int> selectedSections(bool columns);
    QString viewSettingsPath() const;
    void saveViewState();
    void restoreViewState();
    void saveModernUiState();
    void restoreModernUiState();
    void updateCommandBandInfo();
    void updateCommandBandPythonBadge();
    void updateStatusPillTone();
    QString readyStorageStatusText() const;
    bool canShowCalculationStatus() const;
    void startCalculationStatusPolling(const QJsonObject &initialStatus = {}, bool forcePoll = false);
    void stopCalculationStatusPolling(bool restoreStatus = false, bool resetSession = false);
    void pollCalculationStatus();
    void applyCalculationStatus(const QJsonObject &status, const QString &state, bool initial = false);
    void updateNavigatorSnapshot();
    void showCommandPalette();
    void showAppSettings(int initialPage = 1);
    void summonFunctionHelper();
    void syncFunctionHelperFromEditor(FormulaLineEdit *editor, bool inCell);
    void repositionFunctionHelper();
    void hideFunctionHelper(bool resetDismissed);
    void onFunctionHelperEdited(int stackIndex, const QStringList &values, int activeArgIndex);
    void onFunctionHelperApply();
    void onFunctionHelperDismiss();
    void onFunctionHelperShowOnEditToggled(bool enabled);
    void applyFunctionHelperTooltipPolicy();
    QRect computeFunctionHelperAnchorRect(FormulaLineEdit *editor, bool inCell) const;
    bool applyHelperParameterPointCell(const QModelIndex &cell, bool isPress, bool shiftHeld);
    void resizeEvent(QResizeEvent *event) override;
    void hideSections(bool columns);
    void showHidden(bool rows,bool columns);
    void applyVisibility();
    void ensureVisibleCurrent();
    bool intersectsHidden(int r1,int c1,int r2,int c2) const;
    void updateFrozenRow();
    void freezeAtCurrent();
    void navigateData(const QString &direction,bool extend);
    /// Goes to the first cell that scrolls: A1, or the cell below and right of the frozen panes.
    void navigateToStart(bool extend);
    void selectWholeSections(bool columns);
    void showNeighborSheet(int step);
    bool resolveDraft();
    void submitDraft(bool advance = false, int direction = 1, bool asArray = false);
    QJsonObject enterDestination(const QModelIndex &index, int direction, bool horizontal = false) const;
    void applyEnterNavigation();
    void restartService();
    QString recoveryDirectory() const;
    /// Lists @p path in File > Open Recent, unless it is an untitled workbook that DataHorizon named itself.
    void rememberWorkbook(const QString &path);
    void openRecentWorkbook(const QString &path);
    void updateRecentMenu();
    QMenu *m_recentMenu = nullptr;
    bool preserveUnknownOperation();
    void clearRecoveryRecord();
    void restoreRecoveredDraft();
    void clearRecoveredDraft();
    void captureGridDraft(bool needsReview = true, bool force = false);
    QJsonObject selectedRange() const;
    bool selectedWholeAxis(QString *axis, QJsonArray *ranges, QString *label = nullptr) const;
    QJsonObject targetContext(QJsonObject arguments = {}) const;
    bool matchesTarget(const QJsonObject &target) const;
    QString base() const;
    StartupOptions m_options;
    RestClient *m_client;
    SheetModel *m_model;
    QProcess m_service;
    QByteArray m_startup;
    QTableView *m_grid = nullptr;
    QLineEdit *m_address = nullptr, *m_source = nullptr;
    QTabBar *m_tabs = nullptr;
    QLabel *m_status = nullptr, *m_summary = nullptr, *m_listSummary = nullptr;
    QTimer *m_summaryTimer = nullptr;
    QJsonObject m_summaryKey;
    quint64 m_summaryGeneration = 0, m_summaryFlight = 0;
    bool m_summaryInFlight = false;
    QPlainTextEdit *m_issues = nullptr;
    QToolBar *m_toolbar = nullptr;
    QAction *m_painterAction=nullptr,*m_painterCancel=nullptr;
    QJsonArray m_painterRows;QJsonObject m_painterOrigin,m_painterDestination;
    quint64 m_painterGeneration=0,m_painterDragGeneration=0;
    bool m_painterPending=false,m_painterDragging=false;QPoint m_painterAnchor;
    QAction *m_undo = nullptr, *m_redo = nullptr;
    QJsonObject m_info,m_functionCatalog;
    QJsonArray m_names;
    QLabel *m_formulaCues=nullptr;
    QList<FormulaReferenceCue> m_formulaReferences;
    QAction *m_pickReferenceAction = nullptr;
    quint64 m_referenceGeneration=0;
    bool m_pickingReference=false,m_referenceDragging=false;
    QJsonObject m_referenceTarget;
    QPersistentModelIndex m_referenceCurrent;
    QString m_referenceText,m_referencePreview,m_referenceIssue;
    int m_referenceStart=0,m_referenceLength=0;
    QPoint m_referenceAnchor;
    // Automatic Excel-style formula reference pointing session state.
    FormulaPointSpan m_pointSpan;
    bool m_sourceFormulaEditing = false;
    bool m_formulaCrossSheet = false;
    bool m_switchingFormulaSheet = false;
    bool m_handingOffEditor = false;
    bool m_pointDragging = false;
    bool m_pointDragMoved = false;
    bool m_pointDragHadUndo = false;
    int m_pointDragReplaceStart = -1;
    int m_pointDragReplaceLength = 0;
    bool m_pointDragPrependComma = false;
    bool m_pointDragAfterColon = false;
    QString m_pointDragSheetId;
    QString m_pointDragBaseText;
    QPoint m_pointDragPressGlobal;
    QPoint m_pointDragLastGlobal;
    QString m_formulaOriginSheet;
    int m_formulaOriginRow = 0, m_formulaOriginCol = 0;
    QTimer *m_pointAutoScrollTimer = nullptr;
    QTimer *m_pointDashTimer = nullptr;
    qreal m_pointDashOffset = 0.0;
    // External (Python) picking state; it shares the drag state above.
    QAction *m_externalPickCancel = nullptr;
    // Each editing action disabled for the pick, with the enabled state it
    // returns to when picking ends.
    QHash<QAction *,bool> m_pickSuspended;
    QList<QAction *> pickBlockedActions() const;
    void setEditingEnabled(QAction *action,bool enabled);
    ReferencePickTarget m_externalTarget;
    bool m_externalPicking=false,m_externalInserted=false,m_changingSheet=false;
    QString m_externalWorkbook,m_externalSheet,m_externalStatus;
    QPersistentModelIndex m_externalCurrent;
    QItemSelection m_externalSelection;
    QJsonObject m_listSpec,m_namedViews;
    QJsonObject m_findScope;
    QList<QAction *> m_navigationActions;
    quint64 m_navigationGeneration = 0, m_navigationFlight = 0;
    bool m_navigationPending = false, m_navigationExtending = false, m_applyingNavigation = false;
    QPersistentModelIndex m_navigationAnchor;
    QJsonArray m_findMatches;
    int m_findIndex = -1, m_findTotal = 0, m_findPageOffset = 0;
    quint64 m_findGeneration = 0;
    bool m_findLoading = false;
    QAction *m_findNext = nullptr, *m_findPrevious = nullptr;
    QJsonObject m_draftTarget;
    QJsonObject m_recoveredDraft;
    QJsonObject m_enterRequest, m_enterNavigation;
    QString m_draftSubmissionId;
    bool m_restoreDraft = false, m_draftNeedsReview = false;
    // A rule's rejection of the edit whose draft is being restored: shown
    // instead of the generic "draft restored" status.
    QString m_bindingRejection;
    // The workbook handle whose unapproved-rules notice was decided.
    QString m_ruleNoticeHandle;
    QString m_pendingId;
    QMessageBox *m_largeStructureReview = nullptr;
    QPointer<QMessageBox> m_mergeDiscardReview;
    QPushButton *m_cancelStructure = nullptr;
    QPushButton *m_cancelCopy = nullptr;
    QString m_copyId; // The copy that Save a copy waits for
    bool m_largeStructurePending = false;
    // The operation as it was last sent. The answer to a question is the same operation with one more field.
    QJsonObject m_operation;
    QPointer<ViewReviewDialog> m_viewReview;
    bool m_viewReviewOpen = false;
    QJsonObject m_chosenFixes, m_keptFixes;  // ViewReviewDialog::work() of an answer that was not saved.
    QJsonArray m_changedViews;
    QJsonObject m_sqlCatalog;  // The last reply of POST /tables.
    QStringList m_attentionSeen;
    QString m_viewToOpen, m_rangeOperation;
    QPointer<ViewWizard> m_wizard;
    std::function<void()> m_wizardToOpen;  // When the window has read the workbook again.
    InlineBanner *m_viewBanner = nullptr, *m_attentionBanner = nullptr;
    // A sheet name to select when the next workbook info arrives (an import's
    // first sheet); cleared once used.
    QString m_selectSheetName, m_selectSheetWorkbook;
    QString m_restartPath, m_recoveryRecord;
    quint64 m_clipboardGeneration = 0;
    bool m_busy = true, m_unknown = false, m_refreshing = false;
    int m_saveMode = 0;
    bool m_releasing = false, m_released = false;
    quint64 m_handleGeneration = 0;
    bool m_shuttingDown = false;
    QSet<int> m_wrappedRows;
    SheetGeometry m_sheetGeometry;
    SheetPresentation m_presentation;
    QString m_geometryWorkbook, m_geometrySheet;
    quint64 m_geometryGeneration = 0;
    QTimer *m_presentationCommitTimer = nullptr;
    QJsonObject m_lastNativePresentation;
    QJsonObject m_pendingPresentationPayload;
    QString m_pendingPresentationOp;
    QSet<QString> m_nativePresentationKeys;
    bool m_hadNativePresentation = false;
    bool m_presentationFetchPending = false;
    bool m_presentationDirty = false;
    bool m_traceReviewPending = false;
    bool m_headerResizeDirty = false;
    bool m_normalizingMergeSelection = false;
    QMap<int,int> m_rowSizes, m_columnSizes;
    QSet<int> m_sizedRows, m_sizedColumns;
    QString m_viewKey;
    bool m_applyingView = false;
    QSet<int> m_hiddenRows, m_hiddenColumns, m_hiddenViewRows, m_hiddenViewColumns;
    QAction *m_mergeCenterAction = nullptr, *m_mergeCellsAction = nullptr, *m_unmergeCellsAction = nullptr;
    QAction *m_sheetTabColorAction = nullptr, *m_clearSheetTabColorAction = nullptr;
    QAction *m_hideSheetAction = nullptr, *m_unhideSheetAction = nullptr;
    QAction *m_defaultRowHeightAction = nullptr, *m_defaultColumnWidthAction = nullptr;
    QPushButton *m_hiddenButton = nullptr;
    FrozenPanes *m_frozenTop = nullptr;
    ChartLayer *m_charts = nullptr;
    QAction *m_insertChartAction = nullptr, *m_selectNextChartAction = nullptr, *m_selectPreviousChartAction = nullptr;
    // The context menu on a chart: Edit Chart, Bring to Front, Send to Back, Delete.
    QMenu *m_chartMenu = nullptr;
    QAction *m_editChartAction = nullptr, *m_chartToFrontAction = nullptr, *m_chartToBackAction = nullptr, *m_deleteChartAction = nullptr;
    // The operation id of the chart move or resize awaiting its receipt.
    QString m_chartPlacement;
    // The chart panel in its dock, and the operation id of the panel's
    // change awaiting its receipt with the field that asked for it.
    ChartPanel *m_chartPanel = nullptr;
    QDockWidget *m_chartDock = nullptr;
    QString m_chartPanelOperation, m_chartPanelField, m_chartPanelChart;
    // The model was bound to a key the chart layer had not listed, a chart
    // read failed or was stale, or the service session changed, and the
    // panel has not taken a listing since.
    bool m_chartCatalogStale = true;
    // The chart layer shows the catalog listed for the workbook, sheet and
    // state the window is bound to now, whatever caused the bind (this
    // window's commit, another client's change, Refresh, an operation job).
    // Otherwise the panel takes no chart from the layer and stays locked, so
    // it never builds a specification from a catalog older than the workbook.
    bool chartCatalogCurrent() const;
    // The catalog's chart for the panel: none while the catalog is not current.
    QJsonObject panelChart(const QString &chartId) const;
    // Reads the tables and saved queries for the Navigator, Command Palette,
    // and (while shown) the chart panel's source fields; deduplicated per
    // workbook+state and answers for another workbook or state are dropped.
    void readChartSources();
    // Reads one saved query's result columns for the chart panel.
    void readQueryColumns(const QString &queryId);
    int m_chartSourcesGeneration = 0;
    QJsonArray m_chartTables, m_chartQueries;
    // What the panel's lists were last given.
    QJsonArray m_chartGivenSheets, m_chartGivenTables, m_chartGivenQueries, m_chartGivenViews;
    QString m_chartSourcesWorkbook, m_chartSourcesLoadedState, m_chartSourcesPendingState;
    // A suggest request is outstanding; a second Insert waits for it.
    bool m_chartSuggesting = false;
    // The chart range pick for a Range or Cell field of the panel: the panel's field, its chart, the
    // chart's sheet and workbook; the field is empty when no pick is on.
    // The status shown before it, and whether the selection can be applied.
    QString m_chartPickField, m_chartPickChart, m_chartPickSheet, m_chartPickWorkbook, m_chartPickStatus;
    // Ended on another sheet: returning to the chart's sheet, to apply or not once it is listed.
    bool m_chartPickReady = false, m_chartPickReturning = false, m_chartPickApplyOnReturn = false;
    QAction *m_chartPickApply = nullptr, *m_chartPickCancel = nullptr;
    // Ends the pick and puts the field back, staying where the person is.
    void cancelChartPick();
    // settle: on the chart's sheet, listed: select the chart, focus the field and apply when asked.
    void finishChartPick(bool apply,bool settle);
    // The status, and the field when fill is set, from the grid's selection.
    void updateChartPick(bool fill);
    // The grid's selection as 1-based {r1, c1, r2, c2}, or why it cannot be
    // used for a range operation; both empty when nothing is selected.
    QString selectionProblem(QJsonObject *range) const;
    // Reads of saved query columns in flight, by workbook, state and query.
    QSet<QString> m_queryReads;
    QString m_chartColumnsState;
    // The operation id of the chart_create whose committed receipt's chart is
    // selected after the refresh; then that chart's id. The create's
    // workbook, sheet and expected_state are kept while either is set.
    QString m_pendingChartSelect, m_chartToSelect;
    QJsonObject m_chartInsertTarget;
    QAction *m_freezeAction = nullptr, *m_freezeColumnAction = nullptr, *m_freezePanesAction = nullptr, *m_unfreezePanesAction = nullptr;
    int m_frozenRows = 0, m_frozenColumns = 0;
    bool m_frozenSizeIssue = false;
    CommandBand *m_commandBand = nullptr;
    QDockWidget *m_navigatorDock = nullptr;
    WorkbookNavigator *m_navigator = nullptr;
    QWidget *m_formulaBar = nullptr;
    InlineBanner *m_filterBanner = nullptr;
    InlineBanner *m_pickingBanner = nullptr;
    void setupValidationGrid();
    void fetchValidations();
    void updateValidationCue();
    void editValidation();
    void editConditionalFormats();
    void validationChoices();
    void validationReceipt(const QJsonObject &result);
    void cancelAudit();
    void auditPage(QJsonObject after = {});
    void repaintValidationViews();
    bool m_validationAvailable = true, m_rulesReady = false, m_auditActive = false, m_auditRetried = false;
    quint64 m_rulesGeneration = 0, m_auditGeneration = 0, m_choicesGeneration = 0;
    QPointer<QNetworkReply> m_auditReply;
    QString m_auditWorkbook, m_auditSheet, m_warningState, m_warningWorkbook;
    QTimer *m_auditTimer = nullptr;
    ValidationPromptCard *m_promptCard = nullptr;
    QToolButton *m_listTrigger = nullptr;
    InlineBanner *m_validationBanner = nullptr;
    QPointer<DataValidationDialog> m_validationDialog;
    InlineBanner *m_ruleBanner = nullptr;
    InlineBanner *m_refreshBanner = nullptr;
    CommandPaletteDialog *m_commandPalette = nullptr;
    QAction *m_commandPaletteAction = nullptr;
    QAction *m_settingsAction = nullptr;
    QAction *m_summonFunctionHelperAction = nullptr;
    QAction *m_toggleCommandBandDensityAction = nullptr;
    QPointer<FunctionHelperDialog> m_functionHelper;
    bool m_showFunctionHelperOnEdit = true;
    bool m_showTooltipWhenHelperOff = true;
    bool m_helperDismissedForEdit = false;
    bool m_helperManuallySummoned = false;
    bool m_syncingFunctionHelper = false;
    bool m_applyingHelperPoint = false;
    int m_helperSelectedStackIndex = -1;
    bool m_helperHasBounds = false;
    QString m_helperPrefix;
    QString m_helperSuffix;
    int m_helperBoundStackIndex = -1;
    int m_helperPointParamIndex = -1;
    QString m_helperPointBaseText;
    int m_helperPointReplaceStart = -1;
    int m_helperPointReplaceLength = 0;
    int m_helperLiveSpanStart = -1;
    int m_helperLiveSpanLength = 0;
    QJsonObject m_codeCatalog;
    bool m_toolbarWasVisible = false;
    bool m_navigatorUserOverridden = false;
    bool m_navigatorUserVisible = false;
    bool m_applyingNavigatorVisibility = false;
    bool m_applyingModernUiState = false;
    QTimer *m_calcStatusTimer = nullptr;
    bool m_calcStatusInFlight = false;
    bool m_calcStatusActive = false;
    QString m_calcStatusText;
    quint64 m_calcPollSerial = 0;
    quint64 m_calcLastGeneration = 0;
    int m_calcPollCount = 0;
    int m_calcErrorCount = 0;
    bool m_calcPending = false;
    bool m_calcVerifying = false;
    QString m_calcSettledState;
    quint64 m_calcSettledGen = 0;
    bool m_calcSettledAttempted = false;
};
