// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"
#include <QDialog>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QMap>
#include <QPointer>
#include <functional>

class QAbstractItemView;
class QCheckBox;
class QGridLayout;
class QLabel;
class QLineEdit;
class QPlainTextEdit;
class QPushButton;
class QScrollArea;
class QTimer;
class QTreeWidget;
class QColor;

/// Wording that the dialogs, notices and lists for saved views share.
namespace ViewText {
/// Lets a long name without spaces wrap. For display only: the text gets invisible break points.
QString breakable(const QString &text);
/// "1 view" or "3 views".
QString viewCount(int count);
/// The names in one line, and how many more there are after the first @p limit.
QString list(const QStringList &names,int limit=8);
/// Charts as the service lists them, such as "Totals on Sheet1", or an empty text.
QString charts(const QJsonArray &charts);
/// What a managed operation does, as the start of a sentence: "Deleting the column".
QString editPhrase(const QJsonObject &operation);
/// What saving a view does to the workbook besides, such as clearing Undo.
QString saveNote(const QJsonObject &info);
/// A name for a new view that nothing in the SQL catalog has, made of the letters and digits of @p base.
QString freeName(QString base,const QJsonObject &catalog);
/// A label that shows text as it is, wraps it, and lets the user select it.
QLabel *plainLabel(const QString &name,const QString &text={});
/// Shows long names so that they wrap. Screen readers get the text as it is, and hear it when it changes.
void setText(QLabel *label,const QString &text);
/// The colour of a word that asks for attention, or that says that something is done.
QColor tone(const QWidget *widget,bool done=false);
void setColor(QLabel *label,const QColor &color);
}

/// Lets Return and Enter activate the current entry of a list that is not edited in place. Qt does that everywhere but on
/// macOS, where Return edits. The key ends here, so that it does not press a button of the dialog as well.
void activateOnReturn(QAbstractItemView *view);

/**
 * @brief SQL editor for one view, next to the columns that a change will leave.
 * @ingroup desktop_features
 *
 * It opens from @ref ViewReviewDialog. submitRequested() asks the owner to check the SQL. The owner then
 * accepts the dialog or calls failed(), which keeps the text and shows the reason.
 */
class ViewSqlDialog : public QDialog {
    Q_OBJECT
public:
    /// @p shapes lists what the SQL can read: `{name, columns, note}`.
    ViewSqlDialog(const QString &view,const QString &problem,const QString &sql,const QJsonArray &shapes,QWidget *parent=nullptr);
    QString sql() const;
    void failed(const QJsonObject &error,const QString &message);
signals:
    void submitRequested(const QString &sql);
private:
    void submit();
    QPlainTextEdit *m_sql;
    QTreeWidget *m_shapes;
    QLabel *m_status;
    QPushButton *m_use,*m_replace;
    QString m_replacement;
};

/**
 * @brief The prompt for an edit that saved views cannot follow (`VIEW_REVIEW_REQUIRED`).
 * @ingroup desktop_features
 *
 * Lists every affected view with its problem and the fixes it can have, in the order in which they must be fixed.
 * Each choice is checked with `POST /views/review`, which changes nothing. Save changes is enabled when the
 * review is complete. The owner then submits the same edit with answer().
 */
class ViewReviewDialog : public QDialog {
    Q_OBJECT
public:
    /// @p catalog is the last reply of `POST /tables`, or empty. It names the columns that the edit leaves alone.
    ViewReviewDialog(RestClient *client,const QString &base,const QJsonObject &operation,const QJsonObject &catalog,QWidget *parent=nullptr);
    /// Shows a review. Fixes that were already chosen stay, and are checked against it.
    void setReview(const QJsonObject &review);
    /// Fills in the work() of an earlier attempt, for the views and sources that are still in the review.
    void suggest(const QJsonObject &work);
    /// Shows why the service refused the fixes when they were submitted. Nothing was saved, and the user can go on.
    void refused(const QString &reason);
    QJsonArray fixes() const;
    /// What the user has done so far: the `fixes`, and in `drafts` the SQL by view that was typed and not used. Empty if nothing.
    QJsonObject work() const;
    /// The `view_review` field for the edit: the digest and the fixes.
    QJsonObject answer() const{return {{"digest",m_digest},{"fixes",fixes()}};}
signals:
    /// The service no longer knows the review. The owner submits the edit again to get the present one.
    void reviewExpired();
private:
    struct Row {
        QLabel *name,*status,*problem;
        QWidget *buttons;
        QPushButton *edit,*follow,*remove,*undo;
        QWidget *line;
    };
    /// A fix that several views can have at once, with the line above the list that explains it.
    struct Bulk {
        const char *action;
        QWidget *line;
        QLabel *hint;
        QPushButton *all;
    };
    void check(const std::function<void(const QJsonObject &item,const QString &error)> &done={},const QString &id={},const QJsonObject &fix={});
    void present(const QJsonObject &review);
    void showRow(const QString &id,const QJsonObject &item,bool source);
    Row &row(const QString &id);
    void choose(const QString &id,const QJsonObject &fix);
    QStringList fixable(const QString &action) const;
    bool fixAll();
    QString renames() const;
    void edit(const QString &id);
    void openEditor(const QString &id,const QString &sql);
    QJsonArray shapes(const QString &except) const;
    void focusNext();
    void updateState();
    RestClient *m_client;
    QString m_base,m_digest,m_error;
    QJsonObject m_operation,m_catalog,m_review;
    QMap<QString,QJsonObject> m_items,m_fixes;
    QMap<QString,QJsonObject> m_answered;   ///< The fixes that the shown review is about.
    QHash<QString,QJsonObject> m_asked;     ///< The item as it was when it needed a fix: its problem and what it offered.
    QHash<QString,QString> m_drafts;        ///< SQL that was typed and not used.
    QHash<QString,Row> m_rows;
    QStringList m_order;
    QPointer<ViewSqlDialog> m_editor;
    quint64 m_serial=0;
    bool m_checking=false,m_expired=false;
    QString m_fixing;                       ///< The fix for all views. It also takes those whose turn comes only after a check.
    QLabel *m_headline,*m_summary,*m_notice,*m_followed,*m_status;
    QList<Bulk> m_bulk;
    QScrollArea *m_scroll;
    QGridLayout *m_grid;
    QPushButton *m_save,*m_cancel,*m_retry;
};

/// What @ref SaveViewDialog saves. An empty `view` creates one. `rename` leaves the SQL alone.
struct ViewDraft {
    QString view,name,sql;
    QString query,queryName;   ///< The saved query that this SQL came from. The view can replace it.
    QString queryDigest;       ///< The definition of that query as the user saw it. The service refuses to replace a newer one.
    bool rename=false;
    QString note;              ///< What else the save does, such as clearing Undo.
    QString source;            ///< For a new view in the wizard: the table, source or view that it starts with.
};

/**
 * @brief Names a view and shows what will be saved before it is: columns, sources, warnings and affected views.
 * @ingroup desktop_features
 */
class SaveViewDialog : public QDialog {
    Q_OBJECT
public:
    SaveViewDialog(RestClient *client,const QString &base,const QString &state,const ViewDraft &draft,QWidget *parent=nullptr);
    /// The workbook has changed. The view cannot be saved until rebind() follows.
    void wait();
    /// Goes on with the workbook as it is now, after an edit elsewhere or a restart of the service. The name that was typed stays.
    void rebind(const QString &base,const QString &state,const ViewDraft &draft);
    QJsonObject operation() const;
    /// Where the SQL has a problem, in characters, if the user asked to see it there. Otherwise -1.
    int problemPosition() const{return m_goTo;}
    /// SQL with the same result that SQLite 3.31 runs, if the user chose it.
    QString replacement() const{return m_useReplacement?m_replacement:QString();}
signals:
    /// The workbook has changed. An owner that listens reads it again and calls rebind().
    void stale();
private:
    void check();
    void describe();
    QJsonObject definition() const;
    RestClient *m_client;
    QString m_base,m_state,m_replacement;
    ViewDraft m_draft;
    quint64 m_serial=0;
    int m_position=-1,m_goTo=-1;
    bool m_useReplacement=false,m_pressing=false;  ///< The second one: the keyboard was on Save when the dialog had to wait.
    QLineEdit *m_name;
    QCheckBox *m_convert;
    QLabel *m_result,*m_note;
    QPlainTextEdit *m_sql;
    QLabel *m_sqlLabel;
    QPushButton *m_save,*m_show,*m_use;
    QTimer *m_timer;
};
