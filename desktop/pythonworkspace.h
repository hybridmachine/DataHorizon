// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "restclient.h"
#include <QDeadlineTimer>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QMainWindow>
#include <QMap>
#include <functional>

class CodeEditor;
class MacroDeclarationPanel;
class NamesPanel;
class QCheckBox;
class QComboBox;
class QFormLayout;
class QLabel;
class QLineEdit;
class QListWidget;
class QPlainTextEdit;
class QPushButton;
class QShortcut;
class QStackedWidget;
class QTabWidget;

/**
 * @brief Separate top-level window for authoring, approving, and running workbook Python code.
 * @ingroup desktop_features
 *
 * Reads the workbook code catalog over REST and routes every write through `submitRequested`
 * to the owning @ref MainWindow's managed operation path; never calls `/operations` directly.
 * Editor contents stay local drafts until Save. Nothing in this window imports or executes
 * workbook Python locally — Run invokes approved, stored code on the service and displays
 * its terminal receipt and traceback links in the Output tab.
 */
class PythonWorkspace : public QMainWindow {
    Q_OBJECT
public:
    explicit PythonWorkspace(RestClient *client,QWidget *owner);
    /// Binds the workspace to the owning window's current workbook metadata.
    void bind(const QJsonObject &info);
    /// Locks editing/running while the owning window is busy or an earlier outcome is @p unknown.
    void setLocked(bool locked,bool unknown=false);
    /**
     * @brief Prompts Save/Discard/Cancel for unsaved module drafts.
     *
     * Returns `false` when the caller must stay open (Cancel, or Save started and awaits a
     * receipt). Returning `true` after Discard records the user's decision; the caller then
     * invokes commitDiscard() at its point of no return, or keepDrafts() if it aborts.
     */
    bool resolveDrafts();
    void commitDiscard();
    void keepDrafts(){m_discardConfirmed=false;}
    bool hasDrafts() const{return !m_drafts.isEmpty();}
    void setViewStatePath(const QString &path){m_viewStatePath=path;}
    void showWorkspace();
    /// Fingerprint of the code catalog currently displayed; empty until read for the current handle.
    QString fingerprint() const;
    void operationAdmitted(const QString &operation);
    void operationReceipt(const QJsonObject &receipt);
    /// Resets "Don't ask again this session" choices (used between test cases).
    static void resetSessionChoices(){s_skipHistoryPrompt=false;}
    /**
     * @brief Prompts before an action that clears workbook Undo history, honouring the session choice.
     *
     * The dialog is named `<name>Prompt` and its check box `<name>DontAsk`.
     */
    static bool confirmHistoryClear(QWidget *parent,const QJsonObject &info,const QString &text,const QString &name);
    /// Returns the embedded Names panel used to manage defined names.
    NamesPanel *namesPanel() const{return m_names;}
    /// Returns the event bindings from the current catalog (empty and `*ready = false` until loaded).
    QJsonArray catalogBindings(bool *ready=nullptr) const{if(ready)*ready=m_catalogReady;return m_catalogReady?m_catalog["bindings"].toArray():QJsonArray{};}
    void setNames(const QJsonArray &names);
    /// Records whether defined names have been read for the current workbook state.
    void setNamesReady(bool ready){if(ready!=m_namesReady){m_namesReady=ready;updateState();}}
    /// Inserts a cell/range @p reference picked from the grid into the active code editor.
    void insertPickedReference(const QString &reference);
    bool pickStillValid() const;
    /// Terminates either an editor reference pick or an Events tab single-shot scope pick.
    void pickFinished(const QString &problem = {});
    void insertPickedScope(const QString &reference);
    bool scopePickStillValid() const;
    /// Wires callbacks to check service ownership and send exact session approval keys.
    void setApprovalOwner(std::function<bool()> ownsService,std::function<bool(const QString &key)> grant){m_ownsService=std::move(ownsService);m_grant=std::move(grant);}
    /// Clears session approval state after the owned service process stops.
    void serviceStopped();
    /// Validates one macro argument @p text against its declared scalar @p parameter schema; returns error text or empty with `*value` populated.
    static QString argumentValue(const QJsonObject &parameter,const QString &text,QJsonValue *value);
    /// Parsed workbook-module frame from a Python traceback.
    struct Frame{
        int index = 0;  ///< 0-based line index within the traceback output.
        QString module; ///< Workbook module name.
        int line = 0;   ///< 1-based source line number in @ref module.
    };
    /// Extracts clickable workbook-module frames from @p traceback.
    static QList<Frame> tracebackFrames(const QString &traceback);
    /// Formats a macro run @p receipt for the Output tab, setting `*tracebackLine` (`-1` if none).
    static QString runOutputText(const QJsonObject &receipt,int *tracebackLine=nullptr);
    /// Returns a human-readable explanation for a skipped event-rule @p code.
    static QString skippedReason(const QString &code);
signals:
    void submitRequested(QJsonObject operation);
    // A read found the workbook state stale; the owning window refreshes.
    void refreshRequested();
    void pickFromSheetRequested(bool on);
    void scopePickRequested(bool on);
    // Every catalog read for a workbook handle, shown or not.
    void codeCatalogRead(QString handle,QJsonObject catalog);
    void issue(QString message);
    // Asks the owning window to cancel the run this workspace has in flight.
    void cancelRunRequested(QString operation);
protected:
    void closeEvent(QCloseEvent *event) override;
    bool eventFilter(QObject *object,QEvent *event) override;
private:
    struct Draft {
        QString moduleId;  // empty for a module not yet stored
        QString name,source;
        QJsonArray macros;
        QString baseFingerprint;  // the reviewed catalog this draft is saved against
        QString workbookId;       // drafts never save into another workbook
        bool conflict=false;      // its own stored module changed since the base
    };
    enum class Pending {None,Save,Rename,Delete,Run,Binding};
    struct Argument {
        QJsonObject parameter;
        QLineEdit *field=nullptr;
        QCheckBox *null=nullptr;  // only for a nullable parameter
    };
    void readCatalog();
    void applyCatalog(const QJsonObject &catalog);
    void refreshList();
    void loadCurrent();
    void loadMacros();
    void updateState();
    void updateDraft(const QString &source,const QJsonArray &macros);
    void newModule();
    void renameModule();
    void deleteModule();
    void discardDraft();
    void addMacro();
    void removeMacro();
    void save();
    bool resolveConflict();
    bool confirmHistory();
    void startOperation(QJsonObject request,Pending kind,const QString &key,const QString &name,const QString &base);
    void resetPending();
    void findNext();
    void showMessage(const QString &text);
    bool editable() const;
    QString blockedReason() const;
    bool foreign(const QString &key) const;
    bool validName(const QString &name,QString *problem) const;
    bool nameTaken(const QString &name,const QString &except) const;
    QJsonObject storedModule(const QString &key) const;
    QJsonObject baseModule(const Draft &draft) const;
    Draft effective(const QString &key) const;
    QString describeChanges(const QJsonArray &before,const QJsonArray &after) const;
    bool hasWorkbookDrafts() const;
    QString approvalBlockedReason() const;
    void reviewApprove();
    void confirmAndGrant(const QJsonObject &shown);
    void pollApproval(const QJsonObject &shown,quint64 generation,QDeadlineTimer deadline,QString refreshedFor);
    void approvalFailed(const QString &text);
    QJsonArray catalogModules() const{return m_catalog["modules"].toArray();}
    void refreshMacroSelect();
    void loadArguments();
    void updateRunState();
    QString runBlockedReason() const;
    QJsonObject selectedMacro() const;
    void runMacro();
    void showRunReceipt(const QJsonObject &receipt);
    bool activateFrame(int outputLine);
    void refreshBindings();
    QString bindingBlockedReason() const;
    QJsonObject bindingScopeRequest(QString *problem) const;
    QString bindingText(const QJsonObject &binding) const;
    void addBinding();
    void removeBinding();

    RestClient *m_client;
    QJsonObject m_info,m_catalog;
    bool m_catalogReady=false;
    QHash<QString,QJsonArray> m_catalogs;  // modules by fingerprint, for "what changed"
    QMap<QString,Draft> m_drafts;          // keyed by module id, or "new:<uuid>"
    QString m_workbookId,m_current;
    int m_currentMacro=-1;
    bool m_locked=true,m_loading=false,m_awaitingAdmission=false,m_reviewChanges=false,m_geometryRestored=false,m_discardConfirmed=false;
    Pending m_pending=Pending::None;
    QString m_pendingOperation,m_pendingKey,m_pendingName,m_pendingBase;
    QString m_rebaseFrom,m_rebaseTo;
    quint64 m_readGeneration=0;
    QString m_viewStatePath;
    std::function<bool()> m_ownsService;
    std::function<bool(const QString &)> m_grant;
    // The last catalog this workspace approved per workbook in this
    // application session, only to show what changed since; never re-sent.
    QHash<QString,QJsonObject> m_approvedCatalogs;
    quint64 m_approvalGeneration=0;
    bool m_approvalInFlight=false;
    bool m_unknown=false;           // the owning window has an unresolved outcome
    bool m_runUnknown=false,m_cancelRequested=false;
    QJsonObject m_argumentsFor;     // the macro whose fields are shown
    QList<Argument> m_arguments;
    QHash<int,Frame> m_frames;      // runOutput line -> workbook frame of the shown traceback
    QString m_staleReviewFingerprint;  // a pre-approval read was stale; compared after the refresh
    inline static bool s_skipHistoryPrompt=false;

    QAction *m_save,*m_showMacro,*m_showNames,*m_find,*m_pick,*m_reviewApprove;
    QShortcut *m_pickEscape;
    QString m_pickModule;  // the module or draft that picking was armed for
    QListWidget *m_modules,*m_macros;
    QLabel *m_emptyHint,*m_status,*m_approval,*m_message,*m_conflict;
    QPushButton *m_newModule,*m_renameModule,*m_deleteModule,*m_discard,*m_addMacro,*m_removeMacro;
    CodeEditor *m_editor;
    QWidget *m_findBar;
    QLineEdit *m_findField;
    QStackedWidget *m_side;
    QWidget *m_macroPage,*m_namesPage;
    MacroDeclarationPanel *m_panel;
    NamesPanel *m_names;
    QTabWidget *m_tabs;
    QWidget *m_outputTab,*m_argumentsBox;
    QComboBox *m_macroSelect;
    QFormLayout *m_argumentsLayout;
    QPushButton *m_run,*m_cancelRun;
    QPlainTextEdit *m_output;
    QJsonArray m_nameList;  // the owning window's names, empty until they are read
    bool m_scopePicking=false,m_namesReady=false;
    QString m_bindingNotice;  // said after the pending rule change commits
    QListWidget *m_bindings;
    QComboBox *m_bindingEvent,*m_bindingFunction;
    QLineEdit *m_bindingScope;
    QCheckBox *m_bindingRequired;
    QPushButton *m_scopePick,*m_addBinding,*m_removeBinding;
};
