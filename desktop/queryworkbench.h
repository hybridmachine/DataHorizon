// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "restclient.h"
#include <QWidget>
#include <QJsonArray>
#include <QPointer>
#include <functional>
class QPlainTextEdit;class QTableWidget;class QTreeWidget;class QTreeWidgetItem;class QMenu;class QPushButton;class QLabel;class QDialog;class RecordInputDialog;
class QueryWorkbench : public QWidget {
    Q_OBJECT
public:
    explicit QueryWorkbench(RestClient *client,QWidget *parent=nullptr);
    void bind(const QJsonObject &info);
    // Item data in the schema list, next to Qt::UserRole (SQL to insert) and Qt::UserRole+1 (object ID).
    static constexpr int SourceRole=Qt::UserRole+2,ReaderRole=Qt::UserRole+3;
    void setCatalog(const QJsonObject &catalog);
    void setLocked(bool locked);
    void suspendView();
    void resumeView();
    bool hasActiveJob()const{return !m_job.isEmpty() || m_startPending || m_closing;}
    void closeJob(std::function<void(QString)> completion);
    QJsonObject cacheMetrics()const;
    QJsonObject definition()const;
    void setDefinition(const QJsonObject &definition);
    QString completedJob()const{return m_result.isEmpty()?QString{}:m_job;}
    void loadSavedQuery(const QString &id);
    /// Opens a view in the editor, and with @p save the dialog that saves it.
    void loadView(const QString &id,bool save=false);
    /// Selects a table, source or view in the schema list, when the list has been read.
    void showObject(const QString &id);
    void operationAdmitted(const QString &id);
    void operationReceipt(const QJsonObject &receipt);
    void admissionRejected();
    QJsonObject recoveryDraft()const;
    bool hasUnsavedDefinition()const;
    void discardDefinition();
    /// Shows a view that the wizard saved from the SQL in the editor, as soon as the list has it.
    void showSaved(const QString &view);
    void exportTo(const QString &path,const QString &format);
    /// Managed SQL change (sql_execute) currently awaiting admission or a receipt.
    bool hasPendingChange()const{return m_previewPending || m_awaitingChange || !m_changeOperation.isEmpty();}
    QString pendingChangeOperation()const{return m_changeOperation;}
    /// Replaces the modal exec() of the "sqlChangeReview" dialog, e.g. for automated tests.
    /// The handler inspects the fully built dialog and returns QDialog::Accepted to apply.
    void setChangeReviewHandler(std::function<int(QDialog &)> handler){m_changeReviewHandler=std::move(handler);}
signals:
    /// The user wants to give a source another range. The main window has the sheet and its selection.
    void sourceRangeRequested(QString source);
    /// The user wants to go on with the SQL in the wizard. @p draft has `sql`, and the `view` or saved `query` that it came from with its `name`.
    void wizardRequested(QJsonObject draft);
    /// The user wants to see the rows of a view in its tab.
    void viewOpenRequested(QString view);
    void issue(QString message);
    void submitRequested(QJsonObject operation);
    void busyRequested(bool busy);
    void refreshRequested();
private:
    QString base()const;
    void addParameter(const QJsonObject &parameter={});
    void run();
    void start(QJsonObject request,QPointer<RecordInputDialog> editor={});
    void poll();
    void terminal(const QJsonObject &status);
    void page(int offset=0);
    void chooseColumns();
    // Sources and views in the schema list, and saving views; implemented in queryviews.cpp.
    void objectMenu(const QPoint &position);
    void objectActions(QMenu &menu,const QString &id);
    QJsonObject object(const QString &id,QString *kind=nullptr)const;
    QTreeWidgetItem *objectItem()const;
    void addObjects(const QString &kind);
    void addNotes(QTreeWidgetItem *node,const QString &id);
    void updateDetails();
    void refreshView();
    void saveView(bool copy);
    void openInWizard();
    /// Whether saving the view again can repair it: it has a problem of its own, not one of something it reads.
    bool canRepair(const QJsonObject &view)const;
    void repairView(const QString &id);
    void saveViewDraft(const struct ViewDraft &draft);
    void renameView(const QString &id);
    void deleteView(const QString &id);
    void submitView(QJsonObject operation);
    bool viewReceipt(const QJsonObject &receipt);
    QStringList readers(const QString &id)const;
    bool writable()const;
    QString historyNote(const QString &text)const;
    void copyValues();
    void cancel();
    void releaseForClose();
    void buttons();
    void draftChanged();
    void saveDefinition(bool copy=false);
    void deleteDefinition();
    bool canRunChange()const;
    void runChange();
    void previewChange(QJsonObject request);
    bool reviewChange(const QJsonObject &preview);
    bool changeReceipt(const QJsonObject &receipt);
    void showReturning(const QJsonObject &returning);
    QString columnName(const QString &table,const QString &column)const;
    RestClient *m_client;QJsonObject m_info,m_catalog,m_result,m_page,m_values;
    QJsonArray m_projection;QString m_job;quint64 m_generation=0,m_pageGeneration=0;
    quint64 m_editorRevision=0,m_runRevision=0;
    QPointer<RecordInputDialog> m_parameterEditor;
    bool m_locked=true,m_running=false,m_startPending=false,m_closing=false;
    std::function<void(QString)> m_closeCompletion;
    QPlainTextEdit *m_sql;QTableWidget *m_parameters,*m_grid;QTreeWidget *m_schema;
    QPushButton *m_run,*m_cancel,*m_previous,*m_next,*m_columns,*m_copy;
    QLabel *m_status,*m_source;QList<int> m_previousPages;
    QJsonObject m_saved,m_saveDraft;
    QJsonObject m_view;  ///< The view in the editor: id, name and stored SQL. A saved query and a view are never open together.
    QJsonObject m_viewRequest;QString m_viewOperation,m_showId,m_loadId;bool m_awaitingView=false;
    QLabel *m_details;QPushButton *m_repair,*m_objectActions,*m_openView,*m_saveView,*m_saveAsView,*m_renameView,*m_deleteView,*m_wizard;
    QString m_savedDigest,m_definitionOperation;
    bool m_awaitingDefinition=false;
    QLabel *m_savedName;
    QPushButton *m_save,*m_saveAs,*m_delete,*m_export;
    // Managed SQL change: preview -> review -> sql_execute -> receipt.
    QPushButton *m_runChange=nullptr;
    QString m_changeOperation,m_changeState;
    bool m_previewPending=false,m_awaitingChange=false;
    std::function<int(QDialog &)> m_changeReviewHandler;
};
