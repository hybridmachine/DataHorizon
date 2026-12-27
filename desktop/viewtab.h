// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"
#include <QAbstractTableModel>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QSet>
#include <QWidget>
#include <functional>

class InlineBanner;
class QAction;
class QLabel;
class QMenu;
class QStackedWidget;
class QTableView;
class QTimer;
class QToolBar;
class QToolButton;

/**
 * @brief The rows of one completed read of a view, loaded in blocks as they come into sight.
 * @ingroup desktop_features
 *
 * The service keeps the complete result on disk. This model holds a bounded number of blocks of it.
 */
class ViewRows : public QAbstractTableModel {
    Q_OBJECT
public:
    explicit ViewRows(RestClient *client,QObject *parent=nullptr);
    /// Shows the result of the read @p path (`.../queries/jobs/{job}`), or nothing with an empty path. @p sort is the order it was
    /// read in. The result of a query belongs to one @p state of the workbook, that of a view does not.
    void setResult(const QString &path,const QJsonArray &columns,int rows,const QJsonArray &sort={},const QString &state={});
    /// Shows another result, and the present rows until the first new ones are there. With the same columns, the selection and the place
    /// stay. @p done gets the code and the message of an error, or two empty texts.
    void replace(const QString &path,const QJsonArray &columns,int rows,const QString &state,const std::function<void(const QString &code,const QString &message)> &done);
    bool replacing() const{return !m_next.isEmpty();}
    /// Shows the rows in grey, because they belong to something else than what the user looks at.
    void setFaded(bool faded);
    /// Loads the rows from @p first to @p last, and forgets blocks far from them when there are too many.
    void show(int first,int last);
    bool loaded(int row) const{return m_blocks.contains(row/m_block);}
    QString path() const{return m_path;}
    QString column(int index) const{return m_columns.at(index).toObject()["name"].toString();}
    int rowCount(const QModelIndex &parent={}) const override{return parent.isValid()?0:m_rows;}
    int columnCount(const QModelIndex &parent={}) const override{return parent.isValid()?0:int(m_columns.size());}
    QVariant data(const QModelIndex &index,int role=Qt::DisplayRole) const override;
    QVariant headerData(int section,Qt::Orientation orientation,int role=Qt::DisplayRole) const override;
signals:
    /// Every answer says whether the rows are still current: `freshness`, and `out_of_date` with the reason.
    void noted(const QJsonObject &answer);
    void failed(const QString &code,const QString &message);
private:
    void load(int block);
    void fetch(const QString &path,const QJsonArray &columns,int first,int limit,const QString &state,const std::function<bool()> &wanted,const std::function<void(const QJsonObject &,const QString &)> &done);
    static int blockSize(const QJsonArray &columns){return qBound(1,4096/qMax(1,int(columns.size())),128);}
    static constexpr int MaxBlocks=48;
    RestClient *m_client;
    QString m_path,m_state,m_next;
    QJsonArray m_columns,m_sort;
    int m_rows=0,m_block=1;
    bool m_faded=false;
    QHash<int,QJsonArray> m_blocks;
    QList<int> m_recent;   ///< Blocks by last use, the latest at the end.
    QSet<int> m_loading;
};

/**
 * @brief Read-only grid of a saved view, shown beside the sheets.
 * @ingroup desktop_features
 *
 * It reads the view when it is opened, and says when the rows are no longer current. The service decides that. The tab
 * never changes data: it has no editor, and MainWindow sends no command for cells while it is shown.
 */
class ViewTab : public QWidget {
    Q_OBJECT
public:
    ViewTab(RestClient *client,const QString &id,QWidget *parent=nullptr);
    /// Gives the service back the rows it keeps for this tab.
    ~ViewTab() override;
    QString id() const{return m_id;}
    QString name() const{return m_name;}
    /// The text of the tab: the name, and what is wrong with the rows.
    QString title() const;
    /// Takes the workbook as it is now. The view can have another name, need attention or be gone.
    void bind(const QJsonObject &info);
    /// Called when the tab comes to the front. With @p refresh, rows that are not current are read again.
    void activate(bool refresh);
    void suspend();
    /// Reads the view again. @p then runs once the rows are there and current.
    void refresh(std::function<void()> then={});
    /// Runs @p then with current rows, which it reads first if needed.
    void withCurrentRows(std::function<void()> then);
    void sortBy(int column,const QString &direction);
    void copy();
    void exportTo(const QString &path,const QString &format);
    void chooseExport();
    /// The completed read whose rows are shown, or empty.
    QString job() const{return m_job;}
    /// Whether the service said that the view would return the same rows now. Rows that are being checked are not current.
    bool current() const{return m_freshness=="current";}
    void say(const QString &text);
signals:
    void titleChanged();
    void editRequested();
    void repairRequested();
    void chartRequested();
    void closeRequested();
    void issue(const QString &message);
protected:
    bool eventFilter(QObject *object,QEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;
private:
    void buildActions();
    void fitCommands();
    void start(int attempt);
    void poll();
    void present(const QJsonObject &status);
    void failed(const QString &code,const QString &message);
    /// Shows @p text instead of rows. @p repair offers the way to repair the view, and @p again to read it again.
    void explain(const QString &heading,const QString &text,bool repair,bool again);
    void check();
    /// Says whether the rows are `current`, `checking` or `out_of_date`, as the service does, or that nobody knows (`unknown`).
    void note(const QString &freshness,const QString &why={});
    void note(const QJsonObject &answer){note(answer["freshness"].toString("unknown"),answer["out_of_date"].toString());}
    void updateActions();
    void updateStatus();
    void loadVisible();
    void showMenu(const QPoint &position);
    void dropJob(const QString &path);
    QString jobs() const{return m_base+"/queries/jobs";}
    QPointer<RestClient> m_client;  ///< The window can delete it before its tabs.
    ViewRows *m_rows;
    QTableView *m_grid;
    QStackedWidget *m_pages;
    QWidget *m_message;
    QToolBar *m_bar;
    QLabel *m_heading,*m_reason,*m_status;
    InlineBanner *m_banner;
    QAction *m_refresh,*m_ascending,*m_descending,*m_unsorted,*m_copy,*m_chart,*m_export,*m_edit,*m_repair,*m_close;
    QToolButton *m_sortButton;
    QTimer *m_visible,*m_watch,*m_patience;  ///< The last one runs before the tab says that the rows are being checked.
    QString m_id,m_name,m_base,m_job,m_reading,m_attention,m_freshness="current",m_why,m_said;
    QJsonObject m_info;
    QJsonArray m_sort,m_errors;
    QList<std::function<void()>> m_then;
    quint64 m_serial=0;     ///< The latest read. An answer about an earlier one is dropped.
    bool m_shown=false,m_gone=false,m_checking=false,m_again=false,m_stale=true;
};
