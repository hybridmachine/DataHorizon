// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "restclient.h"
#include <QWidget>
#include <QJsonArray>
#include <QPointer>
#include <functional>
class QPlainTextEdit;class QTableWidget;class QTreeWidget;class QPushButton;class QLabel;class QDialog;class RecordInputDialog;
class QueryWorkbench : public QWidget {
    Q_OBJECT
public:
    explicit QueryWorkbench(RestClient *client,QWidget *parent=nullptr);
    void bind(const QJsonObject &info);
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
    void operationAdmitted(const QString &id);
    void operationReceipt(const QJsonObject &receipt);
    void admissionRejected();
    QJsonObject recoveryDraft()const;
    bool hasUnsavedDefinition()const;
    void discardDefinition();
    /// Opens a starter query for a source, unless the editor holds unsaved SQL.
    bool startWithSource(const QString &name);
    void exportTo(const QString &path,const QString &format);
    /// Managed SQL change (sql_execute) currently awaiting admission or a receipt.
    bool hasPendingChange()const{return m_previewPending || m_awaitingChange || !m_changeOperation.isEmpty();}
    QString pendingChangeOperation()const{return m_changeOperation;}
    /// Replaces the modal exec() of the "sqlChangeReview" dialog, e.g. for automated tests.
    /// The handler inspects the fully built dialog and returns QDialog::Accepted to apply.
    void setChangeReviewHandler(std::function<int(QDialog &)> handler){m_changeReviewHandler=std::move(handler);}
signals:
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
    void sourceMenu(const QPoint &position);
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
    QString m_savedDigest,m_definitionOperation;
    QString m_starter;  ///< The SQL that startWithSource() wrote. Until it is edited, it is not a draft worth keeping.
    bool m_awaitingDefinition=false;
    QLabel *m_savedName;
    QPushButton *m_save,*m_saveAs,*m_delete,*m_export;
    // Managed SQL change: preview -> review -> sql_execute -> receipt.
    QPushButton *m_runChange=nullptr;
    QString m_changeOperation,m_changeState;
    bool m_previewPending=false,m_awaitingChange=false;
    std::function<int(QDialog &)> m_changeReviewHandler;
};
