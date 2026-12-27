// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QList>
#include <QMap>
#include <QStandardItemModel>
#include <QWidget>
#include <functional>

class QCheckBox;
class QComboBox;
class QLabel;
class QLineEdit;
class QPushButton;
class QTreeWidget;
class QTreeWidgetItem;
class QVBoxLayout;

/**
 * @brief What the pages of the view wizard say about steps that are not finished yet.
 *
 * The pages keep the steps in the form of the service (`POST /views/steps`), with parts that can still be empty: a value
 * without a column is `{}`, one without its text `{"constant": true}`. finished() leaves those parts out.
 *
 * It also leaves out what only the pages need to know about a column: its number `key`, whether DataHorizon `made` its name, and
 * whether it has a `total` inside a calculation. A sort step has the `key` of the column that it sorts by. The name cannot tell
 * which one that is while the user types: two columns have the same name for a moment, or one has none.
 */
namespace WizardSteps {
/// What the user still has to do for a value, or an empty text.
QString missing(const QJsonObject &value);
/// The same for a condition. A group with an unfinished condition in it is unfinished.
QString missingCondition(const QJsonObject &condition);
/**
 * @brief The steps that can be sent, and what had to be left out.
 *
 * `missing` has the first thing to do by step (its number in the list) and `where` its place in the draft. `parts` are the parts
 * of the steps that lost something.
 * `places` finds the place of an error in the draft: the service counts entries as they were sent.
 */
struct Sent {
    QJsonObject steps;
    QMap<int,QString> missing,where;
    QStringList parts;
    QHash<QString,QString> places;
    QString place(const QString &path) const;
};
Sent finished(const QJsonObject &draft);
/// The number of the step that a path such as `/joins/0/keys` belongs to.
int stepOf(const QString &path);
/// The name that the service gives a column that has none, without a number.
QString suggestedName(const QJsonValue &value);
/// Whether a column of the draft holds a total, also inside a calculation.
bool isTotal(const QJsonValue &column);
/**
 * @brief The columns in the form of the service, with what the pages know about them.
 *
 * @p mine are the same columns as they were sent, or nothing if the service chose them. @p totals has the places of those with a total.
 */
QJsonArray marked(const QJsonArray &columns,const QJsonArray &mine,const QJsonArray &totals);
/// Text that a user types for a fixed value: a number, a text, or a text that looks like a number after an apostrophe.
QJsonObject constant(const QString &typed);
QString typed(const QJsonObject &constant);
/// The values of "is one of", separated by commas. Quotation marks hold a value that has a comma.
QJsonArray constants(const QString &typed);
QString typed(const QJsonArray &constants);
}

/// Lays its widgets out side by side, and goes on in the next line when there is no more room.
class WizardRow : public QWidget {
public:
    explicit WizardRow(QWidget *parent=nullptr);
    void add(QWidget *widget,int stretch=0);
    QSize sizeHint() const override;
    QSize minimumSizeHint() const override;
    int heightForWidth(int width) const override{return place(width,false);}
    /// The widgets below @p widget that take the keyboard, in the order in which a reader meets them.
    static QList<QWidget *> stops(QWidget *widget);
protected:
    void resizeEvent(QResizeEvent *event) override;
    bool event(QEvent *event) override;
private:
    /// Returns the height for a width, and with @p move gives every widget its place.
    int place(int width,bool move) const;
    static constexpr int Space=6;
    struct Item {QWidget *widget;int stretch;};
    QList<Item> m_items;
};

/// The tables, sources and views that the pages offer, and the columns of the chosen ones for every list of columns.
class WizardData : public QObject {
    Q_OBJECT
public:
    using QObject::QObject;
    /// Takes the tables, sources and views of the workbook. @p except is the view being edited: it cannot read itself.
    void setCatalog(const QJsonObject &catalog,const QString &except);
    /// Makes the list of columns for the chosen data.
    void setData(const QJsonArray &data);
    struct Entry {
        QString name,kind,attention;QStringList columns;
        bool operator==(const Entry &other) const{return name==other.name && kind==other.kind && attention==other.attention && columns==other.columns;}
    };
    const QList<Entry> &entries() const{return m_entries;}
    QStringList columns(const QString &relation) const;
    QStandardItemModel *model(){return &m_model;}
    bool several() const{return m_data.size()>1;}
    QJsonArray data() const{return m_data;}
    /// A value in words, such as "Sum of Total".
    QString describe(const QJsonObject &value) const;
    static QString columnLabel(const QString &column);
    static constexpr int ValueRole=Qt::UserRole+1;
    /// Another number after every change of the list of columns.
    int revision() const{return m_revision;}
signals:
    /// The list of columns was made again. Whoever shows an entry of it has to find that entry again.
    void changed();
private:
    int m_revision=0;
    QList<Entry> m_entries;
    QJsonArray m_data;
    QStandardItemModel m_model;
};

/// Chooses a column, a fixed value or a calculation, and with Totals also how to summarize it.
class WizardValue : public WizardRow {
    Q_OBJECT
public:
    enum Kind {Plain,WithTotals,OnlyTotals};
    WizardValue(WizardData *data,Kind kind,const QString &name,QWidget *parent=nullptr);
    /// Shows a value. A text that the user is typing stays, unless @p force is set.
    void set(const QJsonObject &value,bool force=true);
    QJsonObject value() const{return m_value;}
signals:
    void edited(bool typing);
private:
    void read(bool typing);
    void present();
    WizardData *m_data;
    Kind m_kind;
    QComboBox *m_total=nullptr,*m_source;
    QLineEdit *m_text;
    QJsonObject m_value;
};

/// One group of conditions: all of them, any of them, or the opposite. A group can hold other groups.
class WizardConditions : public QWidget {
    Q_OBJECT
public:
    WizardConditions(WizardData *data,bool totals,bool nested,QWidget *parent=nullptr);
    void set(const QJsonValue &condition);
    QJsonObject value() const;
    /// Shows @p message at the condition that @p path leads to, below this group. Without a path it shows nothing.
    void explain(const QString &path,const QString &message);
    void focusLast();
signals:
    void edited(bool typing);
    void removed();
private:
    void add(const QJsonObject &condition);
    void remove(QWidget *row);
    void changed(bool typing);
    WizardData *m_data;
    bool m_totals;
    QWidget *m_head;
    QComboBox *m_mode;
    QVBoxLayout *m_list;
    QPushButton *m_addOne;
    QList<QWidget *> m_rows;
};

/// One step of the wizard. It shows a draft of the steps, and tells when the user changes it.
class WizardPage : public QWidget {
    Q_OBJECT
public:
    WizardPage(WizardData *data,const QString &intro,QWidget *parent=nullptr);
    /// Shows the steps. Without @p force, what the user is typing stays as it is.
    void present(const QJsonObject &draft,bool force=true){m_draft=draft;fill(force);}
    /// Shows a message where @p path leads to. Returns false if this page does not show that part.
    virtual bool explain(const QString &path,const QString &message)=0;
    /// Where the keyboard starts on this page.
    virtual void start()=0;
signals:
    void edited(const QJsonObject &draft,bool typing);
protected:
    virtual void fill(bool force)=0;
    void commit(const QJsonObject &draft,bool typing=false){m_draft=draft;emit edited(draft,typing);}
    WizardData *m_data;
    QVBoxLayout *m_layout;
    QJsonObject m_draft;
};

class WizardDataPage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardDataPage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
signals:
    /// There is nothing to choose from, and the user wants to name the selected cells first.
    void rangeRequested();
    void added(int count);
protected:
    void fill(bool force) override;
private:
    void addSelected();
    void removeSelected();
    QTreeWidget *m_available,*m_chosen;
    QPushButton *m_add,*m_remove,*m_range;
    QLabel *m_empty,*m_problem;
};

class WizardJoinPage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardJoinPage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
    /// Shows ideas for join @p join. @p note says why there are none.
    void suggest(int join,const QJsonArray &suggestions,const QString &note);
    /// Shows what is known about the rows that each join repeats, or one line for all while nothing is known.
    void warn(const QList<QStringList> &warnings);
protected:
    void fill(bool force) override;
private:
    void change(int join,const std::function<void(QJsonObject &)> &edit);
    void showIdeas();
    struct Join {QVBoxLayout *ideas;QLabel *warnings,*problem;QWidget *first;};
    QVBoxLayout *m_list;
    QLabel *m_empty;
    QList<Join> m_joins;
    QList<QStringList> m_warnings;
    int m_ideasFor=-1;QJsonArray m_ideas;QString m_note;
};

class WizardColumnsPage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardColumnsPage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
    void warn(const QString &repeats);
protected:
    void fill(bool force) override;
private:
    void select(int index);
    void move(int step);
    void toggled(QTreeWidgetItem *item);
    void detail(bool force);
    int current() const;
    QTreeWidget *m_list;
    QWidget *m_details;
    QLineEdit *m_name;
    WizardValue *m_value;
    QCheckBox *m_distinct;
    QPushButton *m_up,*m_down,*m_all,*m_none;
    QLabel *m_problem,*m_repeats;
    int m_wanted=-1;
};

class WizardFilterPage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardFilterPage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
protected:
    void fill(bool force) override;
private:
    WizardConditions *m_conditions;
};

class WizardSummarizePage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardSummarizePage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
    void warn(const QString &repeats);
protected:
    void fill(bool force) override;
private:
    /// `column` is the number of the column that shows a group. Another one can show the same value.
    struct Line {QWidget *row=nullptr;WizardValue *value=nullptr;QLineEdit *name=nullptr;QLabel *problem=nullptr;int column=0;};
    Line line(QVBoxLayout *list,bool total,int index);
    void sync(QList<Line> &lines,QVBoxLayout *list,const QJsonArray &values,bool total,bool force);
    /// The places of the totals in the columns of the draft.
    QList<int> totals() const;
    void addGroup();
    void addTotal();
    void removeGroup(int index);
    QVBoxLayout *m_groupList,*m_totalList;
    QList<Line> m_groups,m_totals;
    QPushButton *m_addGroup,*m_addTotal;
    QLabel *m_repeats,*m_noGroup,*m_problem;
    WizardConditions *m_conditions;
};

class WizardSortPage : public WizardPage {
    Q_OBJECT
public:
    explicit WizardSortPage(WizardData *data);
    bool explain(const QString &path,const QString &message) override;
    void start() override;
protected:
    void fill(bool force) override;
private:
    struct Line {QWidget *row;QComboBox *by,*direction,*empty;WizardValue *value;QPushButton *up,*down;QLabel *problem;};
    void addLine();
    void read(bool typing=false);
    QVBoxLayout *m_list;
    QList<Line> m_lines;
    QPushButton *m_add;
    QCheckBox *m_some;
    QLineEdit *m_limit;
    QLabel *m_problem;
};
