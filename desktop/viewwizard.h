// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "viewdialogs.h"
#include "wizardsteps.h"
#include <QElapsedTimer>
#include <QPointer>

class QButtonGroup;
class QListWidget;
class QSplitter;
class QTableView;
class ViewRows;

/**
 * @brief One kind of background query of the wizard: the first rows, the check of the joins, or ideas for a join.
 * @ingroup desktop_features
 *
 * A new query replaces the one before it, also in the service. The answer to an earlier one is dropped.
 */
class WizardJob : public QObject {
    Q_OBJECT
public:
    explicit WizardJob(RestClient *client,QObject *parent);
    /// The service ends a query that nobody waits for any more.
    ~WizardJob() override{stop();}
    /// @p done gets the final status of the job. An error of the request itself comes as a failed job.
    void start(const QString &jobs,QJsonObject request,std::function<void(const QJsonObject &status)> done);
    void stop();
    bool running() const{return m_running;}
    QString path() const{return m_path;}
    /// How many milliseconds to wait before the same question is asked again only because the workbook changed. In a large workbook that
    /// someone edits all the time, the service would do nothing else.
    int rest() const{return m_took<0?0:int(qMax<qint64>(0,2*m_took-m_since.elapsed()));}
private:
    void begin(int attempt);
    void poll();
    void finish(const QJsonObject &status);
    QPointer<RestClient> m_client;
    QString m_jobs,m_path;
    QJsonObject m_request;
    std::function<void(const QJsonObject &)> m_done;
    quint64 m_serial=0;
    bool m_running=false;
    QElapsedTimer m_since;            ///< Since the start of the present query, or the end of the last one.
    qint64 m_took=-1;
};

/**
 * @brief Makes and edits a view in steps, or as SQL. Both work on the same query, whose text is always shown.
 * @ingroup desktop_features
 *
 * The service turns steps into SQL and SQL into steps (`POST /views/steps`), and decides whether SQL fits the steps. The
 * wizard never writes or changes SQL itself. SQL that a person wrote stays as it is until the user changes a step, and SQL
 * that does not fit is never changed.
 *
 * The owner passes on the workbook with bind() and setCatalog(), and submits what submitRequested() asks for. Nothing that
 * happens to the workbook or the service closes the wizard, so nothing that the user made is lost.
 */
class ViewWizard : public QDialog {
    Q_OBJECT
public:
    /// Starts with the view, the SQL or the data that @p draft names, or with nothing.
    ViewWizard(RestClient *client,const ViewDraft &draft,QWidget *parent=nullptr);
    /// Takes the workbook as it is now: after a refresh, an edit or a restart of the service.
    void bind(const QJsonObject &info);
    void setCatalog(const QJsonObject &catalog);
    /// The workbook could not be read again.
    void refreshFailed(const QString &error);
    /// The operation that submitRequested() led to. Without an ID it was not submitted.
    void submitted(const QString &operation);
    void operationReceipt(const QJsonObject &receipt);
    QString sql() const{return m_sql;}
    QJsonObject steps() const{return m_steps;}
    /// Whether the rows below the steps are those of the present query.
    bool current() const;
    void reject() override;
signals:
    void submitRequested(QJsonObject operation);
    void saved(QString view);
    void refreshRequested();
    void restartRequested();
    /// The user wants to name the selected cells first.
    void rangeRequested();
protected:
    void keyPressEvent(QKeyEvent *event) override;
    bool focusNextPrevChild(bool next) override;
private:
    /// What Undo brings back.
    struct Moment {QJsonObject draft;QString sql;bool hand=false;QStringList loses;};
    void build();
    void startWith(const QJsonObject &draft);
    void load();
    void stored(const QString &sql);
    void change(const QJsonObject &draft,bool typing);
    void remember(bool typing);
    void undo();
    void typed();
    /// @p again: the query is the same, and only the workbook changed.
    void ask(int delay=0,bool again=false);
    void send();
    void answered(const QJsonObject &result,const QString &error);
    void adopt();
    void stale();
    void watch();
    void look();
    void check();
    void suggest();
    void goTo(int step,bool focus=true);
    void setMode(bool sql);
    void mark();
    void setSql(const QString &text);
    void updateState();
    void updateRail();
    void updatePreview();
    bool rewrite();
    ViewDraft draft(bool build) const;
    /// Says that saving replaces a change that someone else made since, or nothing.
    QString replaces() const;
    /// Whether closing loses something that the user made.
    bool edited() const{return !m_history.isEmpty() || (!m_based.isNull() && m_sql!=m_based);}
    void save(bool build=false);
    void submit(const QJsonObject &operation,bool build);
    bool writable() const;
    bool fits() const{return m_problems.isEmpty();}
    WizardPage *page() const;
    /// Whether the user is typing on the page that is shown.
    bool typing() const;
    /// The parts of the steps that decide which rows a join repeats, and whether a total counts them.
    QString joinKey() const;
    QString title() const;
    QString base() const{return "/v1/workbooks/"+m_info["id"].toString();}
    QJsonArray data() const{return m_draft["data"].toArray();}

    RestClient *m_client;
    ViewDraft m_view;                 ///< What Save saves: the view or the saved query that the SQL came from.
    QJsonObject m_info,m_catalog;
    QJsonObject m_draft;              ///< The steps as the pages show them. Parts can be unfinished.
    QJsonObject m_steps;              ///< The steps of the last answer.
    QJsonArray m_marked;              ///< Their columns, with what the pages know about them.
    WizardSteps::Sent m_sent;
    QString m_sql;                    ///< The query.
    QString m_stored,m_based;         ///< The SQL of the view or saved query as the workbook has it now, and as it was when the user began.
    bool m_hand=false;                ///< A person wrote the SQL, not the steps.
    QStringList m_loses;
    QJsonArray m_problems;            ///< What the steps cannot show of the SQL.
    QStringList m_warnings;
    QStringList m_columns;            ///< The names that the columns of the present query get in a view.
    bool m_countsRows=false;          ///< Whether a total of the view changes when a join repeats rows.
    QJsonObject m_error;              ///< Why the service refused the present query, with its place.
    QList<Moment> m_history;
    QElapsedTimer m_typed;
    quint64 m_serial=0,m_answered=0;  ///< The present query, and the last one that was answered.
    bool m_loading=false,m_lost=false,m_foreign=false,m_stale=false,m_sqlMode=false,m_saveNext=false,m_saveBuild=false;
    bool m_repeated=false;            ///< The present query was asked again only because the workbook changed.
    bool m_reading=false;             ///< The view or saved query is being read again.
    bool m_watching=false;            ///< The service is being asked whether the workbook changed.
    bool m_unread=false;              ///< The window could not read the workbook. It would say so again every time.
    QElapsedTimer m_refreshed;        ///< Since the wizard asked to read the workbook again.
    QString m_operation,m_message;
    bool m_saving=false,m_unsure=false,m_building=false;
    QString m_shownSql,m_shownState,m_previewError,m_checked,m_joined,m_ideas,m_checkedAbout,m_ideasAbout;
    QJsonObject m_rowsResult;
    QList<QStringList> m_joinWarnings;
    QString m_repeats;
    WizardData m_data;
    WizardJob *m_preview,*m_check,*m_suggest;
    QTimer *m_ask,*m_look,*m_slow,*m_idea,*m_watch;
    QPointer<SaveViewDialog> m_saveDialog;

    QLabel *m_title,*m_notice,*m_warning,*m_previewStatus,*m_sqlHint,*m_status;
    QButtonGroup *m_modes;
    QPushButton *m_edit,*m_build,*m_again,*m_undo,*m_save,*m_cancel,*m_restart;
    QSplitter *m_split;
    QWidget *m_stepsPane,*m_previewPane,*m_sqlPane,*m_noticePane;
    QListWidget *m_rail;
    QList<WizardPage *> m_pages;
    int m_step=0;
    QTableView *m_grid;
    ViewRows *m_rows;
    QTreeWidget *m_names;
    QPlainTextEdit *m_text;
    WizardDataPage *m_dataPage;
    WizardJoinPage *m_joinPage;
    WizardColumnsPage *m_columnsPage;
    WizardSummarizePage *m_summarizePage;
};
