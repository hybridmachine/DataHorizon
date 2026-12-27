// SPDX-License-Identifier: GPL-3.0-only
// The pages of the view wizard. A page only edits the draft of the steps. What the steps mean, and whether they work, is
// decided by the service: see viewwizard.cpp.
#include "wizardsteps.h"
#include "uiicons.h"
#include "viewdialogs.h"
#include <QApplication>
#include <QBoxLayout>
#include <QButtonGroup>
#include <QCheckBox>
#include <QComboBox>
#include <QFrame>
#include <QHeaderView>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QRadioButton>
#include <QRegularExpression>
#include <QRegularExpressionValidator>
#include <QShortcut>
#include <QTimer>
#include <QTreeWidget>
#include <algorithm>
#include <memory>
#include <utility>

using ViewText::plainLabel;
using ViewText::setText;

// ---- Parts that are not finished ----------------------------------------------------------------

namespace WizardSteps {
namespace {
const QStringList Alone{"is_null","is_not_null"},Lists{"in","not_in"},Pairs{"between","not_between"},
    Words{"contains","not_contains","starts_with","not_starts_with","ends_with","not_ends_with"};
struct Total {const char *kind;bool distinct;const char *text;};
// The service makes its names from the same words, such as "Sum of Total".
constexpr Total Totals[]={{"sum",false,QT_TRANSLATE_NOOP("QObject","Sum of")},{"avg",false,QT_TRANSLATE_NOOP("QObject","Average of")},{"min",false,QT_TRANSLATE_NOOP("QObject","Smallest")},
    {"max",false,QT_TRANSLATE_NOOP("QObject","Largest")},{"rows",false,QT_TRANSLATE_NOOP("QObject","Number of rows")},{"count",false,QT_TRANSLATE_NOOP("QObject","Number of values in")},
    {"count",true,QT_TRANSLATE_NOOP("QObject","Number of different values in")},{"sum",true,QT_TRANSLATE_NOOP("QObject","Sum of different values in")},{"avg",true,QT_TRANSLATE_NOOP("QObject","Average of different values in")}};
bool countsRows(const QJsonObject &value){return value.value("total")=="count" && value.contains("value") && value.value("value").isNull();}
QString totalText(const QJsonObject &value) {
    const auto kind=countsRows(value)?QStringLiteral("rows"):value.value("total").toString();
    for(const auto &total:Totals)if(kind==total.kind && total.distinct==value.value("distinct").toBool())return QObject::tr(total.text);
    return value.value("total").toString();
}
QString group(const QJsonObject &condition){for(const char *kind:{"all","any","not"})if(condition.contains(QLatin1String(kind)))return kind;return {};}
}

QString missing(const QJsonObject &value) {
    if(value.contains("total"))return countsRows(value)?QString():missing(value.value("value").toObject());
    if(value.isEmpty())return QObject::tr("Choose a column.");
    if(value.contains("constant"))return QObject::tr("Type a value.");
    if(value.contains("expression") && value.value("expression").toString().trimmed().isEmpty())return QObject::tr("Write a calculation, such as Qty * Price.");
    return {};
}

QString missingCondition(const QJsonObject &condition) {
    const auto kind=group(condition);
    if(kind=="not")return missingCondition(condition.value(kind).toObject());
    if(!kind.isEmpty()){for(const auto &entry:condition.value(kind).toArray())if(const auto text=missingCondition(entry.toObject());!text.isEmpty())return text;return {};}
    if(condition.contains("expression"))return missing(condition);
    const auto test=condition.value("test").toString();
    if(test=="is_true")return QObject::tr("Choose Calculation and write a condition, such as Qty > 2 * Stock.");
    if(const auto text=missing(condition.value("value").toObject());!text.isEmpty() || Alone.contains(test))return text;
    if(Pairs.contains(test)){for(const auto &entry:condition.value("to").toArray())if(!missing(entry.toObject()).isEmpty())return QObject::tr("Type the first and the last value.");return {};}
    if(Lists.contains(test))return condition.value("to").toArray().isEmpty()?QObject::tr("Type the values, with a comma between them."):QString();
    if(Words.contains(test))return condition.value("to").toObject().value("text").toString().isEmpty()?QObject::tr("Type the text to look for."):QString();
    return missing(condition.value("to").toObject());
}

namespace {
/// Returns the condition without its unfinished parts, and notes where each part of it went.
QJsonObject strip(const QJsonObject &condition,const QString &sent,const QString &draft,Sent &found) {
    const auto kind=group(condition);found.places[sent]=draft;
    if(kind=="not"){const auto inner=strip(condition.value(kind).toObject(),sent+"/not",draft+"/not",found);return inner.isEmpty()?inner:QJsonObject{{"not",inner}};}
    if(kind.isEmpty())return missingCondition(condition).isEmpty()?condition:QJsonObject();
    QJsonArray kept;const auto entries=condition.value(kind).toArray();
    for(int i=0;i<entries.size();++i)if(const auto entry=strip(entries[i].toObject(),QString("%1/%2/%3").arg(sent,kind).arg(kept.size()),QString("%1/%2/%3").arg(draft,kind).arg(i),found);!entry.isEmpty())kept.append(entry);
    return kept.isEmpty()?QJsonObject():QJsonObject{{kind,kept}};
}
}

QString Sent::place(const QString &path) const {
    // The longest part of the path that is known. What follows it is inside that entry.
    for(auto at=path;!at.isEmpty();at=at.left(qMax(0,at.lastIndexOf('/'))))if(const auto known=places.constFind(at);known!=places.cend())return *known+path.mid(at.size());
    return path;
}

int stepOf(const QString &path) {
    static const QHash<QString,int> steps{{"data",0},{"joins",1},{"columns",2},{"distinct",2},{"filters",3},{"summarize",4},{"sort",5},{"limit",5}};
    return steps.value(path.section('/',1,1),0);
}

Sent finished(const QJsonObject &draft) {
    Sent found;auto &steps=found.steps;bool usable=true;
    const auto lost=[&](int step,const QString &part,const QString &text,const QString &where){if(!found.missing.contains(step)){found.missing[step]=text;found.where[step]=where;}if(!found.parts.contains(part))found.parts.append(part);};
    const auto data=draft.value("data").toArray();
    if(data.isEmpty()){lost(0,"data",QObject::tr("Choose the data first."),"/data");return found;}
    steps["data"]=data;steps["distinct"]=draft.value("distinct").toBool();
    QJsonArray joins;const auto given=draft.value("joins").toArray();
    for(int i=0;i+1<data.size();++i) {
        auto join=given.at(i).toObject();QJsonArray keys;const auto pairs=join.value("keys").toArray();
        for(int k=0;k<pairs.size();++k) {
            const auto pair=pairs[k].toObject();if(pair.value("left").toObject().isEmpty() || pair.value("right").toObject().isEmpty())continue;
            found.places[QString("/joins/%1/keys/%2").arg(i).arg(keys.size())]=QString("/joins/%1/keys/%2").arg(i).arg(k);keys.append(pair);
        }
        if(keys.isEmpty()){usable=false;lost(1,"joins",QObject::tr("Choose the columns that connect %1 with the data before it.").arg(data[i+1].toObject().value("alias").toString(data[i+1].toObject().value("relation").toString())),QString("/joins/%1/keys").arg(i));}
        else if(keys.size()<pairs.size())lost(1,"joins",QObject::tr("Choose both columns of the pair, or remove it."),QString("/joins/%1/keys").arg(i));
        join["keys"]=keys;joins.append(join);
    }
    steps["joins"]=joins;
    const auto list=[&](const QJsonArray &entries,const QString &path,int step,const QString &part,auto problem) {
        QJsonArray kept;
        for(int i=0;i<entries.size();++i) {
            if(const auto text=problem(entries[i].toObject());!text.isEmpty()){lost(step,part,text,path+'/'+QString::number(i));continue;}
            found.places[path+'/'+QString::number(kept.size())]=path+'/'+QString::number(i);kept.append(entries[i]);
        }
        return kept;
    };
    const auto columns=draft.value("columns").toArray();
    for(int i=0;i<columns.size();++i)if(const auto value=columns[i].toObject().value("value").toObject();value.contains("total") && !missing(value).isEmpty())lost(4,"columns",missing(value),QString("/columns/%1").arg(i));
    steps["columns"]=list(columns,"/columns",found.missing.contains(4)?4:2,"columns",[](const QJsonObject &entry){return missing(entry.value("value").toObject());});
    if(draft.value("none").toBool())lost(2,"columns",QObject::tr("Tick at least one column."),"/columns");
    if(steps.value("columns").toArray().isEmpty() && (!columns.isEmpty() || draft.value("none").toBool()))usable=false;
    if(const auto filters=draft.value("filters").toObject();!filters.isEmpty()) {
        if(const auto text=missingCondition(filters);!text.isEmpty())lost(3,"filters",text,QString());
        if(const auto kept=strip(filters,"/filters","/filters",found);!kept.isEmpty())steps["filters"]=kept;
    }
    const auto summarize=draft.value("summarize").toObject();
    QJsonObject groups{{"group",list(summarize.value("group").toArray(),"/summarize/group",4,"summarize",[](const QJsonObject &entry){return missing(entry);})}};
    if(const auto filters=summarize.value("filters").toObject();!filters.isEmpty()) {
        if(const auto text=missingCondition(filters);!text.isEmpty())lost(4,"summarize",text,QString());
        const auto kept=strip(filters,"/summarize/filters","/summarize/filters",found);
        if(!kept.isEmpty() && groups.value("group").toArray().isEmpty())lost(4,"summarize",QObject::tr("Choose a column to group by. Only then groups can be left out."),"/summarize");
        else if(!kept.isEmpty())groups["filters"]=kept;
    }
    steps["summarize"]=groups;
    steps["sort"]=list(draft.value("sort").toArray(),"/sort",5,"sort",[](const QJsonObject &entry){return entry.contains("column")?QString():missing(entry.value("value").toObject());});
    if(draft.value("limit").isString())lost(5,"limit",QObject::tr("Type how many rows to show."),"/limit");else if(!draft.value("limit").isUndefined())steps["limit"]=draft.value("limit");
    for(const char *part:{"columns","sort"}) {
        auto entries=steps.value(QLatin1String(part)).toArray();
        for(auto entry:entries){auto object=entry.toObject();for(const char *mark:{"key","made","total"})object.remove(QLatin1String(mark));entry=object;}
        steps[QLatin1String(part)]=entries;
    }
    if(!usable)steps={};
    return found;
}

QString suggestedName(const QJsonValue &given) {
    const auto value=given.toObject();
    if(value.contains("column"))return value.value("column").toString();
    static const QHash<QString,QString> words{{"sum","Sum"},{"avg","Average"},{"min","Smallest"},{"max","Largest"},{"count","Count"}};
    if(!value.contains("total"))return {};
    const auto column=value.value("value").toObject().value("column").toString();return words.value(value.value("total").toString())+(column.isEmpty()?QString():" of "+column);
}

bool isTotal(const QJsonValue &column){return column.toObject().value("value").toObject().contains("total") || column.toObject().value("total").toBool();}

QJsonArray marked(const QJsonArray &columns,const QJsonArray &mine,const QJsonArray &totals) {
    QJsonArray found;
    for(int i=0;i<columns.size();++i) {
        auto column=columns[i].toObject();const auto before=mine.at(i).toObject();
        for(const char *mark:{"key","made"})if(before.contains(QLatin1String(mark)))column[QLatin1String(mark)]=before.value(QLatin1String(mark));
        if(before.value("name").toString().isEmpty())column["made"]=true;
        if(totals.contains(i))column["total"]=true;
        found.append(column);
    }
    return found;
}

QJsonObject constant(const QString &text) {
    static const QRegularExpression number(QRegularExpression::anchoredPattern(QStringLiteral("-?(?:0[xX][0-9a-fA-F]+|(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")));
    if(text.trimmed().isEmpty())return {{"constant",true}};
    if(text.startsWith('\''))return {{"text",text.mid(1)}};
    if(number.match(text.trimmed()).hasMatch())return {{"number",text.trimmed()}};
    return {{"text",text}};
}
QString typed(const QJsonObject &value) {
    if(!value.contains("text"))return value.value("number").toString();
    const auto text=value.value("text").toString();return constant(text)==value?text:'\''+text;
}
QJsonArray constants(const QString &text) {
    QJsonArray found;QString entry;bool quoted=false,was=false;
    const auto take=[&]{
        if(was)found.append(QJsonObject{{"text",entry}});else if(!entry.trimmed().isEmpty())found.append(constant(entry.trimmed()));
        entry.clear();was=false;};
    for(int i=0;i<text.size();++i) {
        const auto c=text[i];
        if(quoted){if(c!='"')entry+=c;else if(i+1<text.size() && text[i+1]=='"'){entry+=c;++i;}else quoted=false;}
        else if(c=='"' && entry.trimmed().isEmpty() && !was){entry.clear();quoted=was=true;}
        else if(c==',')take();
        else if(!was)entry+=c;
    }
    take();return found;
}
QString typed(const QJsonArray &values) {
    QStringList found;
    for(const auto &value:values) {
        auto text=typed(value.toObject());
        if(value.toObject().contains("text") && constants(text)!=QJsonArray{value})text='"'+value.toObject().value("text").toString().replace('"',"\"\"")+'"';
        found.append(text);
    }
    return found.join(", ");
}
}

using namespace WizardSteps;

namespace {
/// The wheel scrolls the page, also over a list that the user has not chosen.
class Calm : public QObject {
public:
    using QObject::QObject;
    bool eventFilter(QObject *object,QEvent *event) override {
        if(event->type()!=QEvent::Wheel || static_cast<QWidget *>(object)->hasFocus())return false;
        event->ignore();return true;
    }
};
QComboBox *combo(const char *key,const QString &name) {
    auto *box=new QComboBox;box->setObjectName(key);box->setAccessibleName(name);box->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);box->setMinimumContentsLength(9);
    box->setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Fixed);box->setFocusPolicy(Qt::StrongFocus);box->setMaxVisibleItems(16);box->installEventFilter(new Calm(box));return box;
}
QPushButton *button(const char *key,const QString &text,const char *icon=nullptr) {
    auto *found=new QPushButton(text);found->setObjectName(key);found->setAutoDefault(false);if(icon)found->setIcon(UiIcons::icon(QLatin1String(icon)));return found;
}
/// A small button at the end of a line. Its name says what it is for, because it only shows a sign.
QPushButton *sign(const char *key,const QString &text,const QString &name) {
    auto *found=button(key,text);found->setAccessibleName(name);found->setToolTip(name);found->setFixedWidth(found->fontMetrics().horizontalAdvance("WW")+16);return found;
}
QLabel *heading(const QString &text) {
    auto *label=new QLabel(text);label->setTextFormat(Qt::PlainText);auto font=label->font();font.setBold(true);label->setFont(font);return label;
}
/// Shows a message where something is missing or wrong, or nothing.
void say(QLabel *label,const QString &text) {
    setText(label,text);label->setVisible(!text.isEmpty());
    // What is still being looked up is no problem.
    ViewText::setColor(label,text.endsWith(QChar(0x2026))?label->palette().color(QPalette::PlaceholderText):ViewText::tone(label));
}
QHBoxLayout *line() {auto *found=new QHBoxLayout;found->setContentsMargins(0,0,0,0);found->setSpacing(6);return found;}
constexpr int KeyRole=Qt::UserRole+2;  ///< The number of the column that an entry stands for
template<class T> void choose(QComboBox *box,const T &data){box->setCurrentIndex(box->findData(data));}

/// A list that takes the room that is there. The page only scrolls when that is less than some lines.
class WizardList : public QTreeWidget {
public:
    WizardList(const char *key,const QString &name,int lines) {
        setObjectName(key);setAccessibleName(name);setRootIsDecorated(false);setMinimumHeight(lines*(fontMetrics().height()+4));setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Expanding);
    }
    QSize sizeHint() const override{return {QTreeWidget::sizeHint().width(),minimumHeight()};}
};

/// The place of the column with a number, or -1.
int placeOf(const QJsonArray &columns,const QJsonValue &key) {
    for(int i=0;i<columns.size();++i)if(!key.isUndefined() && columns[i].toObject().value("key")==key)return i;
    return -1;
}
/// Gives each column its number, and the steps that sort by one the number of that column.
void number(QJsonObject &draft) {
    static int last=0;  // Undo brings back earlier columns, so no number comes twice.
    auto columns=draft.value("columns").toArray();for(auto entry:columns)if(auto column=entry.toObject();!column.contains("key")){column["key"]=++last;entry=column;}
    auto sort=draft.value("sort").toArray();
    for(auto entry:sort) {
        auto term=entry.toObject();if(placeOf(columns,term.value("key"))>=0)continue;
        // The names in the answers of the service are different, and nobody has typed since.
        term.remove("key");for(const auto &column:std::as_const(columns))if(term.contains("column") && column.toObject().value("name")==term.value("column")){term["key"]=column.toObject().value("key");break;}
        entry=term;
    }
    draft["columns"]=columns;draft["sort"]=sort;
}
/// After columns got another name or value, or @p gone was removed: the steps that sort by them follow.
void follow(QJsonObject &draft,const QJsonObject &gone={}) {
    const auto columns=draft.value("columns").toArray();QJsonArray sort;
    for(const auto &entry:draft.value("sort").toArray()) {
        auto term=entry.toObject();const auto key=term.value("key");const int place=placeOf(columns,key);const auto column=place<0?gone:columns[place].toObject();
        if(!key.isUndefined() && column.value("key")==key) {
            // The rows can still be in the order of a column that is not shown. A total is only there when it is shown.
            if(place<0 && isTotal(column))continue;
            if(place<0)term.remove("key");
            const auto name=place<0?QString():column.value("name").toString();term.remove(name.isEmpty()?"column":"value");
            if(name.isEmpty())term["value"]=column.value("value");else term["column"]=name;
        }
        sort.append(term);
    }
    draft["sort"]=sort;
}
/// Whether DataHorizon made the name of a column. SQL that was opened does not say so. There it is a name that DataHorizon would make.
bool made(const QJsonArray &columns,int index) {
    static const QRegularExpression digits(QRegularExpression::anchoredPattern(QStringLiteral("[0-9]+")));
    const auto column=columns[index].toObject();if(column.contains("made"))return column.value("made").toBool();
    const auto name=column.value("name").toString(),base=suggestedName(column.value("value"));if(name.isEmpty() || name==base)return true;
    const auto start=base.isEmpty()?QStringLiteral("Column"):base;if(!name.startsWith(start) || !digits.match(name.mid(start.size())).hasMatch())return false;
    // A name only gets a number when it is taken, or when SQL cannot use it.
    return base.isEmpty() || !base.compare("true",Qt::CaseInsensitive) || !base.compare("false",Qt::CaseInsensitive)
        || std::any_of(columns.begin(),columns.end(),[&](const QJsonValue &other){return !other.toObject().value("name").toString().compare(base,Qt::CaseInsensitive);});
}
/// Gives a column of the view another value. A name that DataHorizon made goes with the old value, unless it describes neither of them.
void changeColumn(QJsonObject &draft,int index,const QJsonObject &value) {
    number(draft);auto columns=draft.value("columns").toArray();auto column=columns[index].toObject();
    if(made(columns,index) && !(suggestedName(column.value("value")).isEmpty() && suggestedName(value).isEmpty())){column.remove("name");column.remove("made");}
    if(!value.contains("expression"))column.remove("total");
    column["value"]=value;columns[index]=column;draft["columns"]=columns;follow(draft);
}
void nameColumn(QJsonObject &draft,int index,const QString &name) {
    number(draft);auto columns=draft.value("columns").toArray();auto column=columns[index].toObject();
    if(name.trimmed().isEmpty()){column.remove("name");column.remove("made");}else{column["name"]=name;column["made"]=false;}
    columns[index]=column;draft["columns"]=columns;follow(draft);
}
void removeColumn(QJsonObject &draft,int index) {
    number(draft);auto columns=draft.value("columns").toArray();const auto column=columns.takeAt(index).toObject();draft["columns"]=columns;draft["none"]=columns.isEmpty();follow(draft,column);
}
/// The columns that a new view shows: every column of its data, with the key of a join once. The service chooses the same.
QJsonArray everyColumn(const QJsonObject &draft,const WizardData &data) {
    const auto folded=[](QString name){for(auto &c:name)if(c>='A' && c<='Z')c=c.toLower();return name;};  // As SQLite compares names
    QJsonArray repeated,found;
    for(const auto &join:draft.value("joins").toArray())for(const auto &pair:join.toObject().value("keys").toArray()) {
        const auto left=pair.toObject().value("left").toObject(),right=pair.toObject().value("right").toObject();
        if(folded(left.value("column").toString())==folded(right.value("column").toString()))repeated.append(right);
    }
    for(const auto &entry:draft.value("data").toArray())for(const auto &column:data.columns(entry.toObject().value("relation").toString()))
        if(const QJsonObject value{{"of",entry.toObject().value("alias")},{"column",column}};WizardData::columnLabel(column)==column && !repeated.contains(value))found.append(value);
    return found;
}
/// Whether the user has left the columns as DataHorizon chose them.
bool usual(const QJsonObject &draft,const WizardData &data) {
    const auto columns=draft.value("columns").toArray();QJsonArray shown;
    for(int i=0;i<columns.size();++i){if(!made(columns,i))return false;shown.append(columns[i].toObject().value("value"));}
    return !shown.isEmpty() && shown==everyColumn(draft,data);
}
/// Lets the service choose the columns again. The order of the rows stays.
void showEvery(QJsonObject &draft){for(int i=int(draft.value("columns").toArray().size())-1;i>=0;--i)removeColumn(draft,i);draft["none"]=false;}
bool summarizes(const QJsonObject &draft) {
    if(!draft.value("summarize").toObject().value("group").toArray().isEmpty())return true;
    const auto columns=draft.value("columns").toArray();return std::any_of(columns.begin(),columns.end(),isTotal);
}
}

// ---- Shared parts -------------------------------------------------------------------------------

WizardRow::WizardRow(QWidget *parent):QWidget(parent) {
    auto policy=sizePolicy();policy.setHorizontalPolicy(QSizePolicy::Expanding);policy.setHeightForWidth(true);setSizePolicy(policy);
}
void WizardRow::add(QWidget *widget,int stretch){widget->setParent(this);widget->show();m_items.append({widget,stretch});}
int WizardRow::place(int width,bool move) const {
    int y=0;
    for(int from=0,to=0;from<m_items.size();from=to) {
        int used=0,stretch=0,height=0;QList<Item> line;
        for(;to<m_items.size();++to) {
            const auto &item=m_items[to];if(item.widget->isHidden())continue;
            const int wanted=item.widget->sizeHint().width()+(line.isEmpty()?0:Space);if(!line.isEmpty() && used+wanted>width)break;
            used+=wanted;stretch+=item.stretch;line.append(item);
        }
        if(line.isEmpty())break;
        int x=0,spare=qMax(0,width-used);QList<QRect> places;
        for(const auto &item:std::as_const(line)) {
            const int more=stretch?spare*item.stretch/stretch:0,w=qMin(width,item.widget->sizeHint().width()+more),h=item.widget->hasHeightForWidth()?item.widget->heightForWidth(w):item.widget->sizeHint().height();
            places.append({x,y,w,h});x+=w+Space;height=qMax(height,h);
        }
        // Labels, lists and buttons of one line have their middle at the same height.
        if(move)for(int i=0;i<line.size();++i){auto place=places[i];if(!line[i].widget->hasHeightForWidth())place.moveTop(y+(qMin(height,line[0].widget->sizeHint().height())-place.height())/2);line[i].widget->setGeometry(place);}
        y+=height+Space;
    }
    return qMax(0,y-Space);
}
QList<QWidget *> WizardRow::stops(QWidget *widget) {
    if(!widget)return {};
    if(auto *row=dynamic_cast<WizardRow *>(widget)){QList<QWidget *> found;for(const auto &item:std::as_const(row->m_items))found+=stops(item.widget);return found;}
    if(widget->focusPolicy()&Qt::TabFocus)return {widget};
    QList<QWidget *> found;const std::function<void(QLayout *)> walk=[&](QLayout *layout){for(int i=0;layout && i<layout->count();++i){if(auto *inner=layout->itemAt(i)->widget())found+=stops(inner);else walk(layout->itemAt(i)->layout());}};
    walk(widget->layout());return found;
}
QSize WizardRow::sizeHint() const {
    int width=0,height=0;for(const auto &item:m_items)if(!item.widget->isHidden()){width+=item.widget->sizeHint().width()+(width?Space:0);height=qMax(height,item.widget->sizeHint().height());}
    return {width,height};
}
QSize WizardRow::minimumSizeHint() const {
    int width=0;for(const auto &item:m_items)if(!item.widget->isHidden())width=qMax(width,item.widget->minimumSizeHint().width());
    return {width,sizeHint().height()};
}
void WizardRow::resizeEvent(QResizeEvent *event){QWidget::resizeEvent(event);place(width(),true);}
bool WizardRow::event(QEvent *event){const bool done=QWidget::event(event);if(event->type()==QEvent::LayoutRequest){updateGeometry();place(width(),true);}return done;}

QString WizardData::columnLabel(const QString &column) {
    return column=="_row"?QObject::tr("Row number in the sheet (_row)"):column=="_errors"?QObject::tr("Number of errors in the row (_errors)"):column=="_dh_row_id"?QObject::tr("Record ID (_dh_row_id)"):column;
}
void WizardData::setCatalog(const QJsonObject &catalog,const QString &except) {
    m_entries.clear();QSet<QString> readers;
    // A view cannot read itself, also not through another view.
    if(!except.isEmpty())for(QStringList next{except};!next.isEmpty();) {
        const auto id=next.takeLast();if(readers.contains(id))continue;
        readers.insert(id);for(const auto &value:catalog.value("used_by").toObject()[id].toArray())next.append(value.toObject().value("id").toString());
    }
    for(const auto &[list,kind]:{std::pair{"sources",QObject::tr("sheet")},std::pair{"tables",QObject::tr("table")},std::pair{"views",QObject::tr("view")}})for(const auto &value:catalog.value(QLatin1String(list)).toArray()) {
        const auto object=value.toObject();if(readers.contains(object.value("id").toString()))continue;
        Entry entry{object.value("name").toString(),kind,object.value("attention").toString(),{}};
        for(const auto &column:object.value("columns").toArray())entry.columns.append(column.isObject()?column.toObject().value("name").toString():column.toString());
        if(qstrcmp(list,"sources")==0)entry.columns+=QStringList{"_row","_errors"};else if(qstrcmp(list,"tables")==0)entry.columns.append("_dh_row_id");
        m_entries.append(entry);
    }
}
QStringList WizardData::columns(const QString &relation) const {
    for(const auto &entry:m_entries)if(!entry.name.compare(relation,Qt::CaseInsensitive))return entry.columns;
    return {};
}
void WizardData::setData(const QJsonArray &data) {
    m_data=data;m_model.clear();
    const auto add=[this](const QString &text,const QJsonObject &value){auto *item=new QStandardItem(text);item->setData(value,ValueRole);m_model.appendRow(item);};
    for(const bool special:{false,true})for(const auto &value:data) {
        const auto of=value.toObject().value("alias").toString(value.toObject().value("relation").toString());
        for(const auto &column:columns(value.toObject().value("relation").toString()))if(column.startsWith('_')==special && (special || columnLabel(column)==column)) {
            const auto label=columnLabel(column);add(several()?QObject::tr("%1 (%2)").arg(label,of):label,{{"of",of},{"column",column}});
        }
    }
    add(QObject::tr("A fixed value…"),{{"constant",true}});add(QObject::tr("Calculation…"),{{"expression",QString()}});
    ++m_revision;emit changed();
}
QString WizardData::describe(const QJsonObject &value) const {
    if(value.contains("total"))return countsRows(value)?totalText(value):totalText(value)+' '+describe(value.value("value").toObject());
    if(value.contains("column"))return several()?QObject::tr("%1 (%2)").arg(value.value("column").toString(),value.value("of").toString()):value.value("column").toString();
    if(value.contains("expression"))return value.value("expression").toString();
    return value.contains("text") || value.contains("number")?typed(value):QObject::tr("(not chosen yet)");
}

WizardValue::WizardValue(WizardData *data,Kind kind,const QString &name,QWidget *parent):WizardRow(parent),m_data(data),m_kind(kind) {
    if(kind!=Plain) {
        m_total=combo("valueTotal",tr("%1, how to summarize").arg(name));if(kind==WithTotals)m_total->addItem(tr("The value of"),QString());
        for(const auto &total:Totals)if(!total.distinct || !qstrcmp(total.kind,"count"))m_total->addItem(QObject::tr(total.text),total.kind+QString(total.distinct?" distinct":""));
        add(m_total,2);connect(m_total,&QComboBox::activated,this,[this]{read(false);});
    }
    m_source=combo("valueSource",name);m_source->setModel(data->model());m_source->setPlaceholderText(tr("Choose a column"));add(m_source,3);connect(m_source,&QComboBox::activated,this,[this]{
        read(false);if(!m_text->isHidden()){m_text->setFocus(Qt::OtherFocusReason);m_text->selectAll();}});
    m_text=new QLineEdit;m_text->setObjectName("valueText");add(m_text,3);connect(m_text,&QLineEdit::textEdited,this,[this]{read(true);});
    connect(data,&WizardData::changed,this,&WizardValue::present);present();
}
void WizardValue::set(const QJsonObject &value,bool force) {
    if(!force && m_text->hasFocus())return;
    m_value=value;present();
}
void WizardValue::present() {
    auto inner=m_value;
    if(m_total) {
        auto key=m_value.value("total").toString();
        if(!key.isEmpty()){if(countsRows(m_value))key="rows";else if(m_value.value("distinct").toBool())key+=" distinct";inner=m_value.value("value").toObject();}
        if(key.isEmpty() && m_kind==OnlyTotals)key=m_total->itemData(0).toString();
        if(m_total->findData(key)<0)m_total->addItem(totalText(m_value),key);
        choose(m_total,key);m_source->setVisible(key!="rows");
    }
    const bool constant=inner.contains("text") || inner.contains("number") || inner.contains("constant"),expression=inner.contains("expression");
    int found=-1;for(int i=0;i<m_source->count() && found<0;++i) {
        const auto value=m_source->itemData(i,WizardData::ValueRole).toJsonObject();
        if(inner.contains("column")?value.value("column")==inner.value("column") && value.value("of")==inner.value("of"):(constant && value.contains("constant")) || (expression && value.contains("expression")))found=i;
    }
    m_source->setCurrentIndex(found);m_source->setPlaceholderText(inner.contains("column")?m_data->describe(inner):tr("Choose a column"));
    m_text->setVisible(!m_source->isHidden() && (constant || expression));
    const auto text=expression?inner.value("expression").toString():inner.contains("constant")?QString():typed(inner);if(m_text->text()!=text)m_text->setText(text);
    m_text->setPlaceholderText(expression?tr("Such as Qty * Price"):tr("Text, number or date"));m_text->setAccessibleName(expression?tr("Calculation"):tr("Fixed value"));
    m_text->setToolTip(expression?tr("Names of columns, numbers, and + - * /. Functions of SQLite such as round() work too."):tr("Write dates as 2026-12-31. Write '5 for the text 5 instead of the number."));
}
void WizardValue::read(bool typing) {
    auto inner=m_source->currentData(WizardData::ValueRole).toJsonObject();
    if(inner.contains("constant"))inner=constant(m_text->text());
    else if(inner.contains("expression")) {
        // What was a column or a value is where the calculation starts.
        const auto before=m_total?m_value.value("value").isObject()?m_value.value("value").toObject():m_value:m_value;
        inner["expression"]=typing || before.contains("expression")?m_text->text():QString();
    }
    const auto key=m_total?m_total->currentData().toString():QString();
    if(key.isEmpty())m_value=inner;
    else if(key=="rows")m_value={{"total","count"},{"value",QJsonValue()}};
    else {m_value={{"total",key.section(' ',0,0)},{"value",inner}};if(key.contains(' '))m_value["distinct"]=true;}
    if(!typing)present();
    emit edited(typing);
}

// ---- Conditions ---------------------------------------------------------------------------------

namespace {
struct Test {const char *key;const char *text;};
constexpr Test Tests[]={{"equal",QT_TRANSLATE_NOOP("QObject","is")},{"not_equal",QT_TRANSLATE_NOOP("QObject","is not")},{"greater",QT_TRANSLATE_NOOP("QObject","is greater than")},
    {"greater_or_equal",QT_TRANSLATE_NOOP("QObject","is at least")},{"less",QT_TRANSLATE_NOOP("QObject","is less than")},{"less_or_equal",QT_TRANSLATE_NOOP("QObject","is at most")},
    {"between",QT_TRANSLATE_NOOP("QObject","is between")},{"not_between",QT_TRANSLATE_NOOP("QObject","is not between")},{"in",QT_TRANSLATE_NOOP("QObject","is one of")},
    {"not_in",QT_TRANSLATE_NOOP("QObject","is none of")},{"contains",QT_TRANSLATE_NOOP("QObject","contains")},{"not_contains",QT_TRANSLATE_NOOP("QObject","does not contain")},
    {"starts_with",QT_TRANSLATE_NOOP("QObject","starts with")},{"not_starts_with",QT_TRANSLATE_NOOP("QObject","does not start with")},{"ends_with",QT_TRANSLATE_NOOP("QObject","ends with")},
    {"not_ends_with",QT_TRANSLATE_NOOP("QObject","does not end with")},{"is_null",QT_TRANSLATE_NOOP("QObject","is empty")},{"is_not_null",QT_TRANSLATE_NOOP("QObject","is not empty")},
    {"like",QT_TRANSLATE_NOOP("QObject","matches the pattern")},{"not_like",QT_TRANSLATE_NOOP("QObject","does not match the pattern")},{"is_true",QT_TRANSLATE_NOOP("QObject","is true")}};

/// One condition: a value, a test, and what the test compares with.
class ConditionRow : public QWidget {
public:
    ConditionRow(WizardData *data,bool totals,std::function<void(bool)> changed,const std::function<void()> &removed):m_changed(std::move(changed)) {
        setObjectName("condition");auto *layout=new QVBoxLayout(this);layout->setContentsMargins(0,0,0,0);layout->setSpacing(3);auto *top=line();layout->addLayout(top);
        auto *fields=new WizardRow;top->addWidget(fields,1);
        m_left=new WizardValue(data,totals?WizardValue::WithTotals:WizardValue::Plain,tr("Column to test"));m_left->setObjectName("conditionValue");fields->add(m_left,4);
        m_test=combo("conditionTest",tr("Test"));for(const auto &test:Tests)m_test->addItem(QObject::tr(test.text),test.key);fields->add(m_test,3);
        auto *right=new QWidget;m_right=right;auto *box=new QVBoxLayout(right);box->setContentsMargins(0,0,0,0);box->setSpacing(3);fields->add(right,4);
        for(auto *&value:m_to){value=new WizardValue(data,totals?WizardValue::WithTotals:WizardValue::Plain,&value==&m_to[0]?tr("Compare with"):tr("Last value"));value->setObjectName(&value==&m_to[0]?"conditionTo":"conditionLast");box->addWidget(value);connect(value,&WizardValue::edited,this,[this](bool typing){read(typing);});}
        m_text=new QLineEdit;m_text->setObjectName("conditionText");box->addWidget(m_text);
        auto *remove=sign("removeCondition",QStringLiteral("✕"),tr("Remove this condition"));top->addWidget(remove,0,Qt::AlignTop);connect(remove,&QPushButton::clicked,this,removed);
        m_hint=plainLabel("conditionProblem");m_hint->hide();layout->addWidget(m_hint);
        connect(m_left,&WizardValue::edited,this,[this](bool typing){read(typing);});connect(m_text,&QLineEdit::textEdited,this,[this]{read(true);});
        connect(m_test,&QComboBox::activated,this,[this]{read(false);present();});
    }
    void set(const QJsonObject &condition){m_value=condition;present();}
    QJsonObject value() const{return m_value;}
    void explain(const QString &text){m_error=text;hint();}
    void start(){setFocusProxy(m_left->findChild<QComboBox *>("valueSource"));setFocus(Qt::OtherFocusReason);setFocusProxy(nullptr);}
private:
    void present() {
        const bool holds=m_value.contains("expression") || m_value.value("test")=="is_true";const auto test=holds?QStringLiteral("is_true"):m_value.value("test").toString("equal");
        m_left->set(m_value.contains("expression")?m_value:m_value.value("value").toObject());choose(m_test,test);
        const bool words=Words.contains(test),list=Lists.contains(test),pair=Pairs.contains(test);const auto to=m_value.value("to");
        m_right->setVisible(!holds && !Alone.contains(test));m_text->setVisible(words || list);m_to[0]->setVisible(!words && !list);m_to[1]->setVisible(pair);
        // Values from columns have no place in a line of text. They stay as they are.
        const auto values=to.toArray();const bool plain=!list || std::all_of(values.begin(),values.end(),[](const QJsonValue &value){return value.toObject().contains("text") || value.toObject().contains("number");});
        m_text->setReadOnly(!plain);m_text->setText(words?to.toObject().value("text").toString():!list?QString():plain?typed(values):tr("Values from columns or calculations"));
        m_text->setToolTip(!plain?tr("Use SQL to change these values."):list?tr("Put a value that has a comma in quotation marks."):QString());
        m_text->setPlaceholderText(list?tr("Such as West, East"):tr("Text to look for"));m_text->setAccessibleName(list?tr("Values, with a comma between them"):tr("Text to look for"));
        m_to[0]->set(pair?to.toArray().at(0).toObject():to.toObject().isEmpty()?QJsonObject{{"constant",true}}:to.toObject());m_to[1]->set(pair?to.toArray().at(1).toObject():QJsonObject{{"constant",true}});hint();
    }
    void read(bool typing) {
        const auto test=m_test->currentData().toString();const auto left=m_left->value();const auto before=m_value;
        if(test=="is_true")m_value=left.contains("expression")?left:QJsonObject{{"value",left},{"test",test}};
        else {
            // What was typed goes with the user to another test, as far as it fits there.
            const auto last=before.value("test").toString();const bool words=Words.contains(last),list=Lists.contains(last);
            const auto one=words?constant(m_text->text()):list?constants(m_text->text()).at(0).toObject():m_to[0]->value();
            m_value={{"value",left},{"test",test}};
            if(Words.contains(test))m_value["to"]=QJsonObject{{"text",words?m_text->text():one.value("text").toString(one.value("number").toString())}};
            else if(Lists.contains(test))m_value["to"]=list && m_text->isReadOnly()?before.value("to").toArray():list?constants(m_text->text()):one.contains("text") || one.contains("number")?QJsonArray{one}:QJsonArray();
            else if(Pairs.contains(test))m_value["to"]=QJsonArray{one,m_to[1]->value()};
            else if(!Alone.contains(test)) {
                m_value["to"]=one.isEmpty()?QJsonObject{{"constant",true}}:one;if(test.endsWith("like") && before.contains("escape"))m_value["escape"]=before.value("escape");
            }
        }
        m_error.clear();hint();m_changed(typing);
    }
    void hint(){const auto text=m_error.isEmpty()?missingCondition(m_value):m_error;setText(m_hint,text);m_hint->setVisible(!text.isEmpty());ViewText::setColor(m_hint,m_error.isEmpty()?palette().color(QPalette::PlaceholderText):ViewText::tone(this));}
    std::function<void(bool)> m_changed;
    WizardValue *m_left,*m_to[2];QComboBox *m_test;QWidget *m_right;QLineEdit *m_text;QLabel *m_hint;
    QJsonObject m_value;QString m_error;
};
}

WizardConditions::WizardConditions(WizardData *data,bool totals,bool nested,QWidget *parent):QWidget(parent),m_data(data),m_totals(totals) {
    setObjectName(nested?"conditionGroup":"conditions");auto *layout=new QVBoxLayout(this);layout->setContentsMargins(nested?12:0,nested?6:0,nested?6:0,nested?6:0);layout->setSpacing(6);
    m_head=new QWidget;auto *head=line();m_head->setLayout(head);layout->addWidget(m_head);m_head->setProperty("nested",nested);
    m_mode=combo("conditionMode",tr("How the conditions work together"));
    for(const auto &[key,text]:{std::pair{"all",tr("All of these are true")},std::pair{"any",tr("At least one of these is true")},std::pair{"not all",tr("Not all of these are true")},std::pair{"not any",tr("None of these is true")}})m_mode->addItem(text,QString(key));
    head->addWidget(m_mode,1);connect(m_mode,&QComboBox::activated,this,[this]{changed(false);});
    if(nested){auto *remove=sign("removeGroup",QStringLiteral("✕"),tr("Remove this group of conditions"));head->addWidget(remove);connect(remove,&QPushButton::clicked,this,&WizardConditions::removed);}
    m_list=new QVBoxLayout;m_list->setSpacing(6);layout->addLayout(m_list);
    auto *commands=new WizardRow;m_addOne=button("addCondition",tr("Add condition"));auto *more=button("addConditionGroup",tr("Add group"));more->setToolTip(tr("Add conditions that belong together, such as: West or East"));commands->add(m_addOne);commands->add(more);commands->add(new QWidget,1);layout->addWidget(commands);
    connect(m_addOne,&QPushButton::clicked,this,[this]{add({{"value",QJsonObject()},{"test","equal"},{"to",QJsonObject{{"constant",true}}}});changed(false);focusLast();});
    connect(more,&QPushButton::clicked,this,[this]{add({{m_mode->currentData()=="any"?"all":"any",QJsonArray{QJsonObject{{"value",QJsonObject()},{"test","equal"},{"to",QJsonObject{{"constant",true}}}}}}});changed(false);focusLast();});
    set({});
}
void WizardConditions::set(const QJsonValue &given) {
    for(auto *row:std::exchange(m_rows,{})){row->hide();row->disconnect(this);row->deleteLater();}
    auto condition=given.toObject();const bool negated=condition.contains("not");if(negated)condition=condition.value("not").toObject();
    auto kind=group(condition);auto entries=condition.value(kind).toArray();
    // A single condition stands for a group of one.
    if(kind.isEmpty() || kind=="not"){kind=negated?"any":"all";entries=condition.isEmpty()?QJsonArray():QJsonArray{condition};}
    choose(m_mode,(negated?QStringLiteral("not "):QString())+kind);
    for(const auto &entry:std::as_const(entries))add(entry.toObject());
    m_head->setVisible(m_head->property("nested").toBool() || m_rows.size()>1 || m_mode->currentIndex()>0);
}
void WizardConditions::add(const QJsonObject &condition) {
    QWidget *row;
    if(group(condition).isEmpty()) {
        auto self=std::make_shared<QWidget *>();auto *found=new ConditionRow(m_data,m_totals,[this](bool typing){changed(typing);},[this,self]{remove(*self);});
        *self=found;found->set(condition);row=found;
    }else {
        auto *found=new WizardConditions(m_data,m_totals,true);found->set(condition);row=found;
        connect(found,&WizardConditions::edited,this,&WizardConditions::changed);connect(found,&WizardConditions::removed,this,[this,found]{remove(found);});
        found->setAutoFillBackground(true);found->setBackgroundRole(QPalette::AlternateBase);
    }
    // A layout shows a new widget later, but the keyboard goes to it now.
    m_rows.append(row);m_list->addWidget(row);row->show();
}
void WizardConditions::remove(QWidget *row) {
    m_rows.removeOne(row);m_list->removeWidget(row);m_addOne->setFocus(Qt::OtherFocusReason);row->hide();row->deleteLater();changed(false);
}
void WizardConditions::changed(bool typing) {
    m_head->setVisible(m_head->property("nested").toBool() || m_rows.size()>1 || m_mode->currentIndex()>0);emit edited(typing);
}
QJsonObject WizardConditions::value() const {
    if(m_rows.isEmpty())return {};
    // NOLINTNEXTLINE(clang-analyzer-core.CallAndMessage): m_rows holds no null rows
    QJsonArray entries;for(auto *row:m_rows)if(auto *found=dynamic_cast<WizardConditions *>(row)){if(const auto inner=found->value();!inner.isEmpty())entries.append(inner);}else entries.append(static_cast<ConditionRow *>(row)->value());
    const auto mode=m_mode->currentData().toString();const QJsonObject group{{mode.section(' ',-1),entries}};
    return mode.startsWith("not ")?QJsonObject{{"not",group}}:group;
}
void WizardConditions::explain(const QString &path,const QString &message) {
    // Such as /all/1/to, /not/any/0/value or, in the next group, /all/1/any/0.
    const auto rest=path.startsWith("/not/")?path.mid(4):path;const int wanted=rest.isEmpty()?-1:rest.section('/',2,2).toInt();int index=0;
    for(auto *row:std::as_const(m_rows)) {
        const bool here=index++==wanted;
        if(auto *found=dynamic_cast<WizardConditions *>(row)){if(!found->m_rows.isEmpty())found->explain(here?'/'+rest.section('/',3):QString(),here?message:QString());}
        // NOLINTNEXTLINE(clang-analyzer-core.CallAndMessage): m_rows holds no null rows
        else static_cast<ConditionRow *>(row)->explain(here?message:QString());
    }
}
void WizardConditions::focusLast() {
    if(m_rows.isEmpty()){m_addOne->setFocus(Qt::OtherFocusReason);return;}
    if(auto *found=dynamic_cast<WizardConditions *>(m_rows.last()))found->focusLast();else static_cast<ConditionRow *>(m_rows.last())->start();
}

// ---- The pages ----------------------------------------------------------------------------------

WizardPage::WizardPage(WizardData *data,const QString &intro,QWidget *parent):QWidget(parent),m_data(data) {
    m_layout=new QVBoxLayout(this);m_layout->setContentsMargins(12,8,12,8);m_layout->setSpacing(8);m_layout->addWidget(plainLabel("wizardIntro",intro));
}

WizardDataPage::WizardDataPage(WizardData *data):WizardPage(data,tr("Choose the data for the view. Add a second table to look up or combine its columns.")) {
    m_empty=plainLabel("wizardNoData",tr("Nothing in this workbook has a name for views yet. Close the wizard, select your data on a sheet with its column names, and choose Data > Query this range."));m_layout->addWidget(m_empty);
    m_range=button("wizardNameRange",tr("Use the selected cells…"));m_layout->addWidget(m_range,0,Qt::AlignLeft);connect(m_range,&QPushButton::clicked,this,&WizardDataPage::rangeRequested);
    auto *both=line();both->setSpacing(12);m_layout->addLayout(both,1);
    const auto side=[&](const QString &title,const char *key,QPushButton *command,QTreeWidget *&list){
        auto *box=new QVBoxLayout;box->setSpacing(6);both->addLayout(box,1);auto *label=heading(title);box->addWidget(label);
        list=new WizardList(key,title,4);list->setHeaderHidden(true);list->setColumnCount(1);list->setTextElideMode(Qt::ElideMiddle);
        label->setBuddy(list);box->addWidget(list,1);box->addWidget(command,0,Qt::AlignLeft);};
    side(tr("Available"),"wizardAvailable",m_add=button("wizardAddData",tr("Add")),m_available);side(tr("In this view"),"wizardChosen",m_remove=button("wizardRemoveData",tr("Remove")),m_chosen);
    m_problem=plainLabel("wizardDataProblem");m_problem->hide();m_layout->addWidget(m_problem);
    connect(m_add,&QPushButton::clicked,this,&WizardDataPage::addSelected);activateOnReturn(m_available);connect(m_available,&QTreeWidget::itemActivated,this,&WizardDataPage::addSelected);connect(m_remove,&QPushButton::clicked,this,&WizardDataPage::removeSelected);
    auto *key=new QShortcut(QKeySequence::Delete,m_chosen);key->setContext(Qt::WidgetShortcut);connect(key,&QShortcut::activated,this,&WizardDataPage::removeSelected);
    const auto update=[this]{const auto *item=m_available->currentItem();m_add->setEnabled(item && !item->isDisabled());m_remove->setEnabled(m_chosen->currentItem());};
    connect(m_available,&QTreeWidget::currentItemChanged,this,update);connect(m_chosen,&QTreeWidget::currentItemChanged,this,update);
}
void WizardDataPage::fill(bool) {
    const auto name=m_available->currentItem()?m_available->currentItem()->data(0,Qt::UserRole).toString():QString();const int place=m_chosen->indexOfTopLevelItem(m_chosen->currentItem());
    m_available->clear();m_chosen->clear();
    for(const auto &entry:m_data->entries()) {
        auto *item=new QTreeWidgetItem(m_available,{entry.attention.isEmpty()?tr("%1 (%2)").arg(entry.name,entry.kind):tr("%1 (%2, needs attention)").arg(entry.name,entry.kind)});
        item->setIcon(0,UiIcons::icon(entry.kind==tr("sheet")?"sheet":entry.kind==tr("view")?"eye":"table"));item->setData(0,Qt::UserRole,entry.name);item->setDisabled(!entry.attention.isEmpty());
        QStringList columns;for(const auto &column:entry.columns)if(!column.startsWith('_'))columns.append(column);
        item->setToolTip(0,entry.attention.isEmpty()?tr("Columns: %1").arg(ViewText::list(columns,12)):entry.attention);
        if(entry.name==name)m_available->setCurrentItem(item);
    }
    if(!m_available->currentItem())m_available->setCurrentItem(m_available->topLevelItem(0));
    for(const auto &value:m_draft.value("data").toArray()) {
        const auto relation=value.toObject().value("relation").toString(),alias=value.toObject().value("alias").toString(relation);
        auto *item=new QTreeWidgetItem(m_chosen,{alias.compare(relation,Qt::CaseInsensitive)?tr("%1, called %2").arg(relation,alias):relation});item->setToolTip(0,item->text(0));
    }
    m_chosen->setCurrentItem(m_chosen->topLevelItem(qBound(0,place,qMax(0,m_chosen->topLevelItemCount()-1))));
    const bool nothing=m_data->entries().isEmpty();m_empty->setVisible(nothing);m_range->setVisible(nothing);
    m_add->setText(m_chosen->topLevelItemCount()?tr("Add"):tr("Use this data"));m_add->setEnabled(m_available->currentItem() && !m_available->currentItem()->isDisabled());m_remove->setEnabled(m_chosen->currentItem());
}
void WizardDataPage::addSelected() {
    const auto *item=m_available->currentItem();if(!item || item->isDisabled())return;
    const auto relation=item->data(0,Qt::UserRole).toString();auto draft=m_draft;auto data=draft.value("data").toArray();
    // The same data twice needs two names.
    QStringList taken;for(const auto &entry:std::as_const(data))taken.append(entry.toObject().value("alias").toString().toLower());
    auto alias=relation;for(int i=2;taken.contains(alias.toLower());++i)alias=relation+QString::number(i);
    data.append(QJsonObject{{"relation",relation},{"alias",alias}});draft["data"]=data;
    // A new column list has the columns of the added data too, unless the user has chosen the columns.
    if(usual(m_draft,*m_data))showEvery(draft);
    if(data.size()>1){auto joins=draft.value("joins").toArray();joins.append(QJsonObject{{"keep","matching"},{"keys",QJsonArray()}});draft["joins"]=joins;}
    commit(draft);emit added(int(m_draft.value("data").toArray().size()));
}
void WizardDataPage::removeSelected() {
    const int index=m_chosen->indexOfTopLevelItem(m_chosen->currentItem());if(index<0)return;
    auto draft=m_draft;auto data=draft.value("data").toArray();const auto gone=data[index].toObject().value("alias").toString(data[index].toObject().value("relation").toString());data.removeAt(index);
    if(data.isEmpty()){commit({});return;}
    draft["data"]=data;auto joins=draft.value("joins").toArray();joins.removeAt(qMax(0,index-1));
    // Everything that names a column of this data goes with it. Calculations stay, and the service says what they miss.
    std::function<bool(const QJsonValue &)> names=[&](const QJsonValue &value)->bool{
        if(value.isArray()){const auto list=value.toArray();return std::any_of(list.begin(),list.end(),names);}
        const auto object=value.toObject();if(object.isEmpty())return false;
        if(object.value("of").toString()==gone && object.contains("column"))return true;
        for(const char *part:{"value","to","left","right"})if(names(object.value(QLatin1String(part))))return true;
        return false;};
    const auto keep=[&](const QJsonArray &list){QJsonArray kept;for(const auto &entry:list)if(!names(entry))kept.append(entry);return kept;};
    std::function<QJsonObject(const QJsonObject &)> conditions=[&](const QJsonObject &condition){
        const auto kind=group(condition);if(kind.isEmpty())return names(condition)?QJsonObject():condition;
        if(kind=="not"){const auto inner=conditions(condition.value(kind).toObject());return inner.isEmpty()?inner:QJsonObject{{kind,inner}};}
        QJsonArray kept;for(const auto &entry:condition.value(kind).toArray())if(const auto inner=conditions(entry.toObject());!inner.isEmpty())kept.append(inner);
        return kept.isEmpty()?QJsonObject():QJsonObject{{kind,kept}};};
    for(int i=0;i<joins.size();++i){auto join=joins[i].toObject();join["keys"]=keep(join.value("keys").toArray());joins[i]=join;}
    draft["joins"]=joins;
    if(usual(m_draft,*m_data))showEvery(draft);
    const auto columns=draft.value("columns").toArray();for(int i=int(columns.size())-1;i>=0;--i)if(names(columns[i]))removeColumn(draft,i);
    draft["none"]=false;draft["sort"]=keep(draft.value("sort").toArray());draft["filters"]=conditions(draft.value("filters").toObject());
    auto summarize=draft.value("summarize").toObject();summarize["group"]=keep(summarize.value("group").toArray());summarize["filters"]=conditions(summarize.value("filters").toObject());draft["summarize"]=summarize;
    commit(draft);
}
bool WizardDataPage::explain(const QString &path,const QString &message){const bool mine=path.isEmpty() || path.startsWith("/data");say(m_problem,mine?message:QString());return mine;}
void WizardDataPage::start(){(m_data->entries().isEmpty()?static_cast<QWidget *>(m_range):m_available)->setFocus(Qt::OtherFocusReason);}

WizardJoinPage::WizardJoinPage(WizardData *data):WizardPage(data,tr("Say which columns belong together, so that DataHorizon finds the rows that match.")) {
    m_empty=plainLabel("wizardNoJoin",tr("This view reads one table, so there is nothing to join. To look up columns of another table, add it in the step Data."));m_layout->addWidget(m_empty);
    m_list=new QVBoxLayout;m_list->setSpacing(14);m_layout->addLayout(m_list);m_layout->addStretch(1);
}
void WizardJoinPage::fill(bool force) {
    const auto data=m_draft.value("data").toArray(),joins=m_draft.value("joins").toArray();
    // The lists show the present columns already. Making them again would take the focus and close an open list.
    const QJsonArray shown{data,joins,m_data->revision()};if(!force && property("shown").toJsonArray()==shown)return;
    setProperty("shown",QVariant::fromValue(shown));
    while(auto *item=m_list->takeAt(0)){if(auto *widget=item->widget()){widget->hide();widget->deleteLater();}delete item;}
    m_joins.clear();m_empty->setVisible(data.size()<2);QStringList before;
    for(int i=0;i+1<data.size();++i) {
        const auto name=[&](int at){return data[at].toObject().value("alias").toString(data[at].toObject().value("relation").toString());};
        before.append(name(i));const auto added=name(i+1);const auto join=joins.at(i).toObject();auto keys=join.value("keys").toArray();if(keys.isEmpty())keys.append(QJsonObject());
        auto *box=new QWidget;box->setObjectName("wizardJoin");auto *layout=new QVBoxLayout(box);layout->setContentsMargins(0,0,0,0);layout->setSpacing(6);m_list->addWidget(box);
        layout->addWidget(heading(tr("%1 joined to %2").arg(ViewText::list(before,3),added)));
        Join entry{};auto *ideas=new QWidget;entry.ideas=new QVBoxLayout(ideas);entry.ideas->setContentsMargins(0,0,0,0);entry.ideas->setSpacing(6);
        for(int k=0;k<keys.size();++k) {
            const auto pair=keys[k].toObject();
            // One side is the added data. The sides stay as they are written.
            const bool turned=pair.value("left").toObject().value("of").toString()==added;const QString old=turned?"right":"left",fresh=turned?"left":"right";
            auto *top=line();layout->addLayout(top);auto *row=new WizardRow;top->addWidget(row,1);
            const auto side=[&](const QString &which,const QStringList &of,const QString &label){
                auto *list=combo(which==old?"joinLeft":"joinRight",label);list->setPlaceholderText(tr("Choose a column"));
                for(const auto &entry:data) {
                    const auto alias=entry.toObject().value("alias").toString(entry.toObject().value("relation").toString());if(!of.contains(alias))continue;
                    for(const auto &column:m_data->columns(entry.toObject().value("relation").toString())) {
                        list->addItem(tr("%1 (%2)").arg(WizardData::columnLabel(column),alias));list->setItemData(list->count()-1,QJsonObject{{"of",alias},{"column",column}},WizardData::ValueRole);
                        if(const auto chosen=pair.value(which).toObject();chosen.value("of").toString()==alias && chosen.value("column").toString()==column)list->setCurrentIndex(list->count()-1);
                        else if(list->count()==1)list->setCurrentIndex(-1);
                    }
                }
                if(const auto chosen=pair.value(which).toObject();list->currentIndex()<0 && !chosen.isEmpty())list->setPlaceholderText(tr("%1 (%2)").arg(chosen.value("column").toString(),chosen.value("of").toString()));
                connect(list,&QComboBox::activated,this,[this,list,i,k,which]{change(i,[=](QJsonObject &join){
                    auto keys=join.value("keys").toArray();while(keys.size()<=k)keys.append(QJsonObject());auto pair=keys[k].toObject();pair[which]=list->currentData(WizardData::ValueRole).toJsonObject();keys[k]=pair;join["keys"]=keys;});});
                return list;};
            auto *left=side(old,before,tr("Column of the data before"));row->add(left,1);row->add(new QLabel("="));row->add(side(fresh,{added},tr("Column of %1").arg(added)),1);if(!k)entry.first=left;
            if(keys.size()>1) {
                auto *remove=sign("removeJoinPair",QStringLiteral("✕"),tr("Remove this pair of columns"));top->addWidget(remove);
                connect(remove,&QPushButton::clicked,this,[this,i,k]{change(i,[k](QJsonObject &join){auto keys=join.value("keys").toArray();keys.removeAt(k);join["keys"]=keys;});present(m_draft);if(m_joins.value(i).first)m_joins[i].first->setFocus(Qt::OtherFocusReason);});
            }
        }
        layout->addWidget(ideas);
        // Directly below the columns, where a small window shows them too.
        entry.problem=plainLabel("wizardJoinProblem");entry.problem->hide();layout->addWidget(entry.problem);entry.warnings=plainLabel("wizardJoinWarning");entry.warnings->hide();layout->addWidget(entry.warnings);
        auto *more=button("addJoinPair",tr("Add another pair of columns"));more->setToolTip(tr("Rows match only when every pair is equal, such as year and month"));layout->addWidget(more,0,Qt::AlignLeft);
        connect(more,&QPushButton::clicked,this,[this,i]{change(i,[](QJsonObject &join){auto keys=join.value("keys").toArray();keys.append(QJsonObject());join["keys"]=keys;});present(m_draft);
            if(auto *box=m_list->itemAt(i)->widget();box && !box->findChildren<QComboBox *>("joinLeft").isEmpty())box->findChildren<QComboBox *>("joinLeft").last()->setFocus(Qt::OtherFocusReason);});
        layout->addWidget(new QLabel(tr("Keep:")));auto *keep=new QButtonGroup(box);
        for(const auto &[key,text]:{std::pair{"matching",tr("Only rows that match")},std::pair{"all_left",tr("All rows of %1, also without a match").arg(ViewText::list(before,3))}}) {
            auto *choice=new QRadioButton(QString(text).replace('&',"&&"));choice->setObjectName(QString("joinKeep_")+key);choice->setChecked(join.value("keep").toString("matching")==key);keep->addButton(choice);layout->addWidget(choice);
            connect(choice,&QRadioButton::clicked,this,[this,i,key=QString(key)]{change(i,[key](QJsonObject &join){join["keep"]=key;});});
        }
        // NOLINTNEXTLINE(clang-analyzer-cplusplus.NewDeleteLeaks): the Qt parent owns it
        box->show();m_joins.append(entry);
    }
    warn(m_warnings);showIdeas();
}
void WizardJoinPage::change(int join,const std::function<void(QJsonObject &)> &edit) {
    auto draft=m_draft;auto joins=draft.value("joins").toArray();while(joins.size()<=join)joins.append(QJsonObject{{"keep","matching"},{"keys",QJsonArray()}});
    auto entry=joins[join].toObject();edit(entry);joins[join]=entry;draft["joins"]=joins;
    // Which column comes once depends on the join.
    if(usual(m_draft,*m_data) && everyColumn(draft,*m_data)!=everyColumn(m_draft,*m_data))showEvery(draft);
    // The lists show what was chosen.
    setProperty("shown",QVariant::fromValue(QJsonArray{draft.value("data"),joins,m_data->revision()}));
    commit(draft);
}
void WizardJoinPage::suggest(int join,const QJsonArray &suggestions,const QString &note) {
    if(join==m_ideasFor && suggestions==m_ideas && note==m_note)return;
    m_ideasFor=join;m_ideas=suggestions;m_note=note;
    // The numbers in a suggestion change with the data. The keyboard stays where it is.
    const auto buttons=[this]{QList<QPushButton *> found;for(auto *button:findChildren<QPushButton *>("useSuggestion"))if(button->isVisibleTo(this))found.append(button);return found;};
    const auto before=buttons();const int place=int(before.indexOf(qobject_cast<QPushButton *>(QApplication::focusWidget())));showIdeas();
    if(const auto now=buttons();place>=0 && !now.isEmpty())now[qMin(place,int(now.size())-1)]->setFocus(Qt::OtherFocusReason);
}
void WizardJoinPage::showIdeas() {
    for(int i=0;i<m_joins.size();++i) {
        auto *box=m_joins[i].ideas;while(auto *item=box->takeAt(0)){if(auto *widget=item->widget()){widget->hide();widget->deleteLater();}delete item;}
        if(i!=m_ideasFor)continue;
        if(!m_note.isEmpty())box->addWidget(plainLabel("wizardSuggestionNote",m_note));
        for(const auto &value:std::as_const(m_ideas)) {
            const auto idea=value.toObject();QStringList pairs;
            for(const auto &key:idea.value("keys").toArray()){const auto left=key.toObject().value("left").toObject(),right=key.toObject().value("right").toObject();pairs.append(tr("%1.%2 = %3.%4").arg(left.value("of").toString(),left.value("column").toString(),right.value("of").toString(),right.value("column").toString()));}
            const auto text=pairs.join(tr(" and ")),reason=idea.value("reason").toString();const bool guess=idea.value("basis")=="guess";auto *row=new QWidget;auto *inner=line();inner->setSpacing(10);row->setLayout(inner);
            auto *use=button("useSuggestion",tr("Use"));use->setAccessibleName((guess?tr("Use the guess %1"):tr("Use the suggestion %1")).arg(text));use->setAccessibleDescription(reason);inner->addWidget(use,0,Qt::AlignTop);
            auto *label=plainLabel("wizardSuggestion");setText(label,(guess?tr("Guess: %1. %2."):tr("Suggestion: %1. %2.")).arg(text,reason));inner->addWidget(label,1);box->addWidget(row);
            connect(use,&QPushButton::clicked,this,[this,i,keys=idea.value("keys")]{change(i,[&](QJsonObject &join){join["keys"]=keys;});present(m_draft);if(m_joins.value(i).first)m_joins[i].first->setFocus(Qt::OtherFocusReason);});
        }
    }
}
void WizardJoinPage::warn(const QList<QStringList> &warnings) {
    m_warnings=warnings;
    for(int i=0;i<m_joins.size();++i)say(m_joins[i].warnings,warnings.value(i).join('\n'));
}
bool WizardJoinPage::explain(const QString &path,const QString &message) {
    const int join=path.section('/',2,2).toInt();const bool mine=path.startsWith("/joins") && join<m_joins.size();
    for(int i=0;i<m_joins.size();++i)say(m_joins[i].problem,mine && i==join?message:QString());
    return mine;
}
void WizardJoinPage::start() {
    if(m_joins.isEmpty())return;
    auto place=m_joins.last();for(int i=m_joins.size()-1;i>=0;--i)if(m_draft.value("joins").toArray().at(i).toObject().value("keys").toArray().isEmpty())place=m_joins[i];
    if(place.first)place.first->setFocus(Qt::OtherFocusReason);
}

WizardColumnsPage::WizardColumnsPage(WizardData *data):WizardPage(data,tr("Tick the columns that the view shows. Choose one to give it another name or value.")) {
    m_list=new WizardList("wizardColumns",tr("Columns"),6);m_list->setHeaderLabels({tr("Column of the view"),tr("Shows")});m_list->setUniformRowHeights(true);
    m_list->header()->setSectionResizeMode(QHeaderView::Stretch);m_layout->addWidget(m_list,1);
    auto *commands=new WizardRow;m_layout->addWidget(commands);
    m_up=button("wizardColumnUp",tr("Move up"));m_down=button("wizardColumnDown",tr("Move down"));auto *add=button("wizardAddColumn",tr("Add calculation"),"fx");m_all=button("wizardAllColumns",tr("Tick all"));m_none=button("wizardNoColumns",tr("Untick all"));
    for(auto *command:{m_up,m_down,add,m_all,m_none})commands->add(command);
    commands->add(new QWidget,1);
    m_problem=plainLabel("wizardColumnProblem");m_problem->hide();m_layout->addWidget(m_problem);
    m_details=new QWidget;auto *form=new QVBoxLayout(m_details);form->setContentsMargins(0,0,0,0);form->setSpacing(6);
    auto *row=new WizardRow;m_name=new QLineEdit;m_name->setObjectName("wizardColumnName");m_name->setMaxLength(255);m_name->setAccessibleName(tr("Name of the column"));m_value=new WizardValue(data,WizardValue::WithTotals,tr("What the column shows"));m_value->setObjectName("wizardColumnValue");
    auto *name=new QLabel(tr("Name")),*shows=new QLabel(tr("Shows"));name->setBuddy(m_name);shows->setBuddy(m_value->findChild<QComboBox *>("valueSource"));row->add(name);row->add(m_name,2);row->add(shows);row->add(m_value,3);form->addWidget(row);m_layout->addWidget(m_details);
    m_repeats=plainLabel("wizardRepeats");m_repeats->hide();m_layout->addWidget(m_repeats);
    m_distinct=new QCheckBox(tr("Show equal rows only once"));m_distinct->setObjectName("wizardDistinct");m_layout->addWidget(m_distinct);
    connect(m_list,&QTreeWidget::itemChanged,this,&WizardColumnsPage::toggled);connect(m_list,&QTreeWidget::currentItemChanged,this,[this]{detail(true);});
    connect(m_up,&QPushButton::clicked,this,[this]{move(-1);});connect(m_down,&QPushButton::clicked,this,[this]{move(1);});
    for(const auto &[key,step]:{std::pair{Qt::ALT|Qt::Key_Up,-1},std::pair{Qt::ALT|Qt::Key_Down,1}}){auto *shortcut=new QShortcut(QKeySequence(key),m_list);shortcut->setContext(Qt::WidgetShortcut);connect(shortcut,&QShortcut::activated,this,[this,step=step]{move(step);});}
    m_up->setToolTip(tr("%1 in the list").arg(QKeySequence(Qt::ALT|Qt::Key_Up).toString(QKeySequence::NativeText)));m_down->setToolTip(tr("%1 in the list").arg(QKeySequence(Qt::ALT|Qt::Key_Down).toString(QKeySequence::NativeText)));
    connect(add,&QPushButton::clicked,this,[this]{auto draft=m_draft;auto columns=draft.value("columns").toArray();columns.append(QJsonObject{{"value",QJsonObject{{"expression",QString()}}}});draft["columns"]=columns;m_wanted=int(columns.size())-1;commit(draft);fill(true);m_value->findChild<QLineEdit *>("valueText")->setFocus(Qt::OtherFocusReason);});
    connect(m_all,&QPushButton::clicked,this,[this]{
        auto draft=m_draft;auto columns=draft.value("columns").toArray();
        for(int i=0;i<m_list->topLevelItemCount();++i)if(const auto value=m_list->topLevelItem(i)->data(0,WizardData::ValueRole).toJsonObject();m_list->topLevelItem(i)->checkState(0)==Qt::Unchecked && !value.value("column").toString().startsWith('_'))columns.append(QJsonObject{{"value",value}});
        draft["columns"]=columns;draft["none"]=false;commit(draft);fill(true);});
    connect(m_none,&QPushButton::clicked,this,[this]{auto draft=m_draft;showEvery(draft);draft["none"]=true;commit(draft);fill(true);});
    connect(m_name,&QLineEdit::textEdited,this,[this](const QString &text){if(const int index=current();index>=0){auto draft=m_draft;nameColumn(draft,index,text);commit(draft,true);fill(false);}});
    connect(m_value,&WizardValue::edited,this,[this](bool typing){if(const int index=current();index>=0){auto draft=m_draft;changeColumn(draft,index,m_value->value());commit(draft,typing);fill(false);}});
    connect(m_distinct,&QCheckBox::clicked,this,[this](bool on){auto draft=m_draft;draft["distinct"]=on;commit(draft);});
}
int WizardColumnsPage::current() const {const int row=m_list->indexOfTopLevelItem(m_list->currentItem());return row<m_draft.value("columns").toArray().size()?row:-1;}
void WizardColumnsPage::fill(bool force) {
    const auto columns=m_draft.value("columns").toArray();const int row=m_wanted>=0?std::exchange(m_wanted,-1):qMax(0,m_list->indexOfTopLevelItem(m_list->currentItem())),top=m_list->indexOfTopLevelItem(m_list->topLevelItem(0)?m_list->itemAt(0,0):nullptr);
    {
        const QSignalBlocker block(m_list);m_list->clear();QList<QJsonValue> shown;
        const auto add=[&](const QString &name,const QJsonObject &value,bool on){
            auto *item=new QTreeWidgetItem(m_list,{name,on?m_data->describe(value):WizardData::columnLabel(value.value("column").toString())});item->setCheckState(0,on?Qt::Checked:Qt::Unchecked);item->setData(0,WizardData::ValueRole,value);
            for(int c:{0,1})item->setToolTip(c,item->text(c));
        };
        for(const auto &column:columns){const auto value=column.toObject().value("value").toObject();shown.append(value);const auto name=column.toObject().value("name").toString(suggestedName(value));add(name.isEmpty()?tr("(name follows)"):name,value,true);}
        for(int i=0;i<m_data->model()->rowCount();++i)if(const auto value=m_data->model()->item(i)->data(WizardData::ValueRole).toJsonObject();value.contains("column") && !shown.contains(value))add(m_data->describe(value),value,false);
        m_list->setCurrentItem(m_list->topLevelItem(qMin(row,m_list->topLevelItemCount()-1)));
        if(top>0)m_list->scrollToItem(m_list->topLevelItem(qMin(top,m_list->topLevelItemCount()-1)),QAbstractItemView::PositionAtTop);
        if(m_list->currentItem())m_list->scrollToItem(m_list->currentItem());
    }
    m_distinct->setChecked(m_draft.value("distinct").toBool());detail(force);
}
void WizardColumnsPage::detail(bool force) {
    const int index=current();const auto columns=m_draft.value("columns").toArray();m_details->setEnabled(index>=0);m_up->setEnabled(index>0);m_down->setEnabled(index>=0 && index+1<columns.size());m_none->setEnabled(!columns.isEmpty());
    m_all->setEnabled(false);for(int i=int(columns.size());i<m_list->topLevelItemCount();++i)if(!m_list->topLevelItem(i)->data(0,WizardData::ValueRole).toJsonObject().value("column").toString().startsWith('_'))m_all->setEnabled(true);
    const auto column=columns.at(index).toObject();const auto item=m_list->currentItem();
    if(force || !m_name->hasFocus()){const auto name=index<0?QString():column.value("name").toString();if(m_name->text()!=name)m_name->setText(name);}
    m_name->setPlaceholderText(index<0?QString():suggestedName(column.value("value")));m_value->set(index<0?item?item->data(0,WizardData::ValueRole).toJsonObject():QJsonObject():column.value("value").toObject(),force);
}
void WizardColumnsPage::toggled(QTreeWidgetItem *item) {
    const int row=m_list->indexOfTopLevelItem(item);auto draft=m_draft;auto columns=draft.value("columns").toArray();const bool shown=row<columns.size();if(shown==(item->checkState(0)==Qt::Checked))return;
    if(shown)removeColumn(draft,row);else{columns.append(QJsonObject{{"value",item->data(0,WizardData::ValueRole).toJsonObject()}});draft["columns"]=columns;draft["none"]=false;}
    m_wanted=shown?qMax(0,qMin(row,int(columns.size())-2)):int(columns.size())-1;
    // The list is made again, which must not happen while it tells about the item.
    QTimer::singleShot(0,this,[this,draft]{commit(draft);fill(true);});
}
void WizardColumnsPage::move(int step) {
    const int from=current(),to=from+step;auto draft=m_draft;auto columns=draft.value("columns").toArray();if(from<0 || to<0 || to>=columns.size())return;
    const QJsonValue column=columns[from];columns.removeAt(from);columns.insert(to,column);draft["columns"]=columns;m_wanted=to;commit(draft);fill(true);
}
void WizardColumnsPage::warn(const QString &repeats){say(m_repeats,repeats);}
bool WizardColumnsPage::explain(const QString &path,const QString &message) {
    const bool mine=path.startsWith("/columns") || path=="/distinct";
    if(mine && path.count('/')>1 && !m_list->hasFocus() && !m_details->isAncestorOf(QApplication::focusWidget()))m_list->setCurrentItem(m_list->topLevelItem(path.section('/',2,2).toInt()));
    const auto name=m_draft.value("columns").toArray().at(path.section('/',2,2).toInt()).toObject().value("name").toString();
    say(m_problem,!mine?QString():path.count('/')<2 || name.isEmpty() || path.section('/',2,2).toInt()==current()?message:tr("%1: %2").arg(name,message));return mine;
}
void WizardColumnsPage::start(){m_list->setFocus(Qt::OtherFocusReason);}

WizardFilterPage::WizardFilterPage(WizardData *data):WizardPage(data,tr("Keep only some rows, such as those of one region. Without a condition, the view uses every row.")) {
    m_conditions=new WizardConditions(data,false,false);m_layout->addWidget(m_conditions);m_layout->addStretch(1);
    connect(m_conditions,&WizardConditions::edited,this,[this](bool typing){auto draft=m_draft;draft["filters"]=m_conditions->value();commit(draft,typing);});
}
void WizardFilterPage::fill(bool force){if(force)m_conditions->set(m_draft.value("filters"));}
bool WizardFilterPage::explain(const QString &path,const QString &message){const bool mine=path.startsWith("/filters");m_conditions->explain(mine?path.mid(8):QString(),mine?message:QString());return mine;}
void WizardFilterPage::start(){m_conditions->focusLast();}

WizardSummarizePage::WizardSummarizePage(WizardData *data):WizardPage(data,tr("Make one row of many, such as one row with a total for each region. This works like a pivot table.")) {
    const auto section=[this](const QString &title,QVBoxLayout *&list,QPushButton *command){m_layout->addWidget(heading(title));list=new QVBoxLayout;list->setSpacing(6);m_layout->addLayout(list);m_layout->addWidget(command,0,Qt::AlignLeft);};
    section(tr("One row for each"),m_groupList,m_addGroup=button("wizardAddGroup",tr("Add column to group by")));
    section(tr("Totals"),m_totalList,m_addTotal=button("wizardAddTotal",tr("Add total")));
    m_repeats=plainLabel("wizardRepeats");m_repeats->hide();m_layout->addWidget(m_repeats);
    m_layout->addWidget(heading(tr("Keep only some groups")));m_noGroup=plainLabel("wizardNoGroup",tr("Choose a column to group by first."));m_layout->addWidget(m_noGroup);
    m_conditions=new WizardConditions(data,true,false);m_layout->addWidget(m_conditions);m_problem=plainLabel("wizardSummarizeProblem");m_problem->hide();m_layout->addWidget(m_problem);m_layout->addStretch(1);
    connect(m_addGroup,&QPushButton::clicked,this,&WizardSummarizePage::addGroup);connect(m_addTotal,&QPushButton::clicked,this,&WizardSummarizePage::addTotal);
    connect(m_conditions,&WizardConditions::edited,this,[this](bool typing){auto draft=m_draft;auto summarize=draft.value("summarize").toObject();summarize["filters"]=m_conditions->value();draft["summarize"]=summarize;commit(draft,typing);});
}
QList<int> WizardSummarizePage::totals() const {
    QList<int> found;const auto columns=m_draft.value("columns").toArray();for(int i=0;i<columns.size();++i)if(columns[i].toObject().value("value").toObject().contains("total"))found.append(i);return found;
}
WizardSummarizePage::Line WizardSummarizePage::line(QVBoxLayout *list,bool total,int index) {
    Line found{new QWidget,new WizardValue(m_data,total?WizardValue::OnlyTotals:WizardValue::Plain,total?tr("Column to summarize"):tr("Column to group by")),nullptr,plainLabel("wizardLineProblem")};
    auto *outer=new QVBoxLayout(found.row);outer->setContentsMargins(0,0,0,0);outer->setSpacing(3);auto *top=::line();outer->addLayout(top);auto *fields=new WizardRow;top->addWidget(fields,1);found.value->setObjectName(total?"wizardTotal":"wizardGroup");fields->add(found.value,3);
    if(total) {
        found.name=new QLineEdit;found.name->setObjectName("wizardTotalName");found.name->setMaxLength(255);found.name->setAccessibleName(tr("Name of the total"));fields->add(new QLabel(tr("called")));fields->add(found.name,2);
        connect(found.name,&QLineEdit::textEdited,this,[this,index](const QString &text){auto draft=m_draft;nameColumn(draft,totals().value(index),text);commit(draft,true);});
        connect(found.value,&WizardValue::edited,this,[this,index,value=found.value](bool typing){auto draft=m_draft;changeColumn(draft,totals().value(index),value->value());commit(draft,typing);fill(false);});
    }else connect(found.value,&WizardValue::edited,this,[this,index,value=found.value](bool typing){
        auto draft=m_draft;number(draft);auto summarize=draft.value("summarize").toObject();auto group=summarize.value("group").toArray();const auto before=group[index].toObject();const auto after=value->value();
        group[index]=after;summarize["group"]=group;draft["summarize"]=summarize;auto columns=draft.value("columns").toArray();int place=-1;
        // While the user types a calculation, another column can show the same for a moment.
        for(int i=0;i<columns.size();++i)if(const auto column=columns[i].toObject();!before.isEmpty() && column.value("value")==before && (place<0 || column.value("key")==m_groups[index].column))place=i;
        if(place>=0)changeColumn(draft,place,after);
        else {
            // The first group makes a summary of the view: one row for each group, with its columns and the totals.
            if(before.isEmpty() && group.size()==1 && std::none_of(columns.begin(),columns.end(),isTotal))columns=QJsonArray{QJsonObject{{"value",QJsonObject{{"total","count"},{"value",QJsonValue()}}}}};
            for(int i=0;i<columns.size() && place<0;++i)if(columns[i].toObject().value("value")==after)place=i;
            if(place<0)columns.insert(place=qMin(index,int(columns.size())),QJsonObject{{"value",after}});
            QJsonArray sort;for(const auto &term:draft.value("sort").toArray())if(!term.toObject().contains("column") || placeOf(columns,term.toObject().value("key"))>=0)sort.append(term);
            draft["columns"]=columns;draft["none"]=false;draft["sort"]=sort;number(draft);
        }
        m_groups[index].column=draft.value("columns").toArray().at(place).toObject().value("key").toInt();
        commit(draft,typing);fill(false);});
    auto *remove=sign(total?"wizardRemoveTotal":"wizardRemoveGroup",QStringLiteral("✕"),total?tr("Remove this total"):tr("Remove this column"));top->addWidget(remove,0,Qt::AlignTop);
    connect(remove,&QPushButton::clicked,this,[this,total,index]{
        if(!total){removeGroup(index);m_addGroup->setFocus(Qt::OtherFocusReason);return;}
        auto draft=m_draft;removeColumn(draft,totals().value(index));if(!summarizes(draft))showEvery(draft);
        m_addTotal->setFocus(Qt::OtherFocusReason);commit(draft);fill(true);});
    found.problem->hide();outer->addWidget(found.problem);list->addWidget(found.row);found.row->show();return found;
}
void WizardSummarizePage::sync(QList<Line> &lines,QVBoxLayout *list,const QJsonArray &values,bool total,bool force) {
    while(lines.size()>values.size()){auto last=lines.takeLast();list->removeWidget(last.row);last.row->hide();last.row->deleteLater();}
    while(lines.size()<values.size())lines.append(line(list,total,int(lines.size())));
    for(int i=0;i<lines.size();++i) {
        const auto column=values[i].toObject();lines[i].value->set(total?column.value("value").toObject():column,force);
        if(total && (force || !lines[i].name->hasFocus())){const auto name=column.value("name").toString();if(lines[i].name->text()!=name)lines[i].name->setText(name);lines[i].name->setPlaceholderText(suggestedName(column.value("value")));}
    }
}
void WizardSummarizePage::fill(bool force) {
    const auto summarize=m_draft.value("summarize").toObject();const auto columns=m_draft.value("columns").toArray();QJsonArray shown;for(const int index:totals())shown.append(columns[index]);
    sync(m_groups,m_groupList,summarize.value("group").toArray(),false,force);sync(m_totals,m_totalList,shown,true,force);
    const bool grouped=!summarize.value("group").toArray().isEmpty();m_noGroup->setVisible(!grouped);m_conditions->setVisible(grouped);if(force)m_conditions->set(summarize.value("filters"));
}
void WizardSummarizePage::addGroup() {
    auto draft=m_draft;auto summarize=draft.value("summarize").toObject();auto group=summarize.value("group").toArray();group.append(QJsonObject());summarize["group"]=group;draft["summarize"]=summarize;commit(draft);fill(false);
    if(!m_groups.isEmpty())m_groups.last().value->findChild<QComboBox *>("valueSource")->setFocus(Qt::OtherFocusReason);
}
void WizardSummarizePage::addTotal() {
    auto draft=m_draft;const QJsonObject total{{"value",QJsonObject{{"total","sum"},{"value",QJsonObject()}}}};
    if(!summarizes(draft)){draft["columns"]=QJsonArray();draft["sort"]=QJsonArray();}
    auto columns=draft.value("columns").toArray();columns.append(total);draft["columns"]=columns;draft["none"]=false;
    commit(draft);fill(false);if(!m_totals.isEmpty())m_totals.last().value->findChild<QComboBox *>("valueSource")->setFocus(Qt::OtherFocusReason);
}
void WizardSummarizePage::removeGroup(int index) {
    auto draft=m_draft;auto summarize=draft.value("summarize").toObject();auto group=summarize.value("group").toArray();const auto gone=group[index].toObject();group.removeAt(index);summarize["group"]=group;
    if(group.isEmpty())summarize["filters"]=QJsonValue();
    draft["summarize"]=summarize;const auto columns=draft.value("columns").toArray();
    for(int i=int(columns.size())-1;i>=0;--i)if(!gone.isEmpty() && columns[i].toObject().value("value")==gone)removeColumn(draft,i);
    if(!gone.isEmpty() && !summarizes(draft))showEvery(draft);
    commit(draft);fill(true);
}
void WizardSummarizePage::warn(const QString &repeats){say(m_repeats,repeats);}
bool WizardSummarizePage::explain(const QString &path,const QString &message) {
    const auto places=totals();const int index=path.section('/',path.startsWith("/columns")?2:3,path.startsWith("/columns")?2:3).toInt();
    const bool group=path.startsWith("/summarize/group/"),filter=path.startsWith("/summarize/filters"),total=path.startsWith("/columns/") && places.contains(index),mine=path.startsWith("/summarize") || total;
    for(int i=0;i<m_groups.size();++i)say(m_groups[i].problem,group && i==index?message:QString());
    for(int i=0;i<m_totals.size();++i)say(m_totals[i].problem,total && places.value(i)==index?message:QString());
    m_conditions->explain(filter?path.mid(18):QString(),filter?message:QString());say(m_problem,mine && !group && !filter && !total?message:QString());return mine;
}
void WizardSummarizePage::start(){if(m_groups.isEmpty())m_addGroup->setFocus(Qt::OtherFocusReason);else m_groups.first().value->findChild<QComboBox *>("valueSource")->setFocus(Qt::OtherFocusReason);}

WizardSortPage::WizardSortPage(WizardData *data):WizardPage(data,tr("Choose the order of the rows. The first column decides, and the next one orders rows that are equal in it.")) {
    m_list=new QVBoxLayout;m_list->setSpacing(6);m_layout->addLayout(m_list);m_add=button("wizardAddSort",tr("Add column to sort by"));m_layout->addWidget(m_add,0,Qt::AlignLeft);
    auto *some=line();m_some=new QCheckBox(tr("Show only the first"));m_some->setObjectName("wizardLimited");m_limit=new QLineEdit;m_limit->setObjectName("wizardLimit");m_limit->setAccessibleName(tr("Number of rows"));m_limit->setMaximumWidth(120);
    m_limit->setValidator(new QRegularExpressionValidator(QRegularExpression("[0-9]{1,15}"),m_limit));some->addWidget(m_some);some->addWidget(m_limit);some->addWidget(new QLabel(tr("rows")));some->addStretch(1);m_layout->addLayout(some);
    m_problem=plainLabel("wizardSortProblem");m_problem->hide();m_layout->addWidget(m_problem);m_layout->addStretch(1);
    connect(m_add,&QPushButton::clicked,this,[this]{
        auto draft=m_draft;number(draft);auto sort=draft.value("sort").toArray();QJsonArray used;for(const auto &term:std::as_const(sort))used.append(term.toObject().value("key"));
        QJsonObject term{{"value",QJsonObject()}};for(const auto &entry:draft.value("columns").toArray())if(const auto column=entry.toObject();!column.value("name").toString().isEmpty() && !used.contains(column.value("key"))){term={{"column",column.value("name")},{"key",column.value("key")}};break;}
        term["direction"]="asc";sort.append(term);draft["sort"]=sort;commit(draft);fill(true);if(!m_lines.isEmpty())m_lines.last().by->setFocus(Qt::OtherFocusReason);});
    connect(m_some,&QCheckBox::clicked,this,[this](bool on){auto draft=m_draft;draft["limit"]=!on?QJsonValue():m_limit->text().isEmpty()?QJsonValue(10):QJsonValue(m_limit->text().toLongLong());commit(draft);fill(true);if(on){m_limit->setFocus(Qt::OtherFocusReason);m_limit->selectAll();}});
    connect(m_limit,&QLineEdit::textEdited,this,[this](const QString &text){auto draft=m_draft;draft["limit"]=text.isEmpty()?QJsonValue(QString()):QJsonValue(text.toLongLong());commit(draft,true);});
}
void WizardSortPage::addLine() {
    const int index=int(m_lines.size());Line found{};found.row=new QWidget;auto *outer=new QVBoxLayout(found.row);outer->setContentsMargins(0,0,0,0);outer->setSpacing(3);auto *top=line();outer->addLayout(top);auto *fields=new WizardRow;top->addWidget(fields,1);
    found.by=combo("wizardSortBy",tr("Sort by"));fields->add(found.by,3);found.value=new WizardValue(m_data,WizardValue::WithTotals,tr("Column that is not shown"));found.value->setObjectName("wizardSortValue");fields->add(found.value,4);
    found.direction=combo("wizardSortDirection",tr("Order"));found.direction->addItem(tr("A to Z, 1 to 9"),"asc");found.direction->addItem(tr("Z to A, 9 to 1"),"desc");fields->add(found.direction,2);
    found.empty=combo("wizardSortEmpty",tr("Empty cells"));found.empty->addItem(tr("empty cells first"),"first");found.empty->addItem(tr("empty cells last"),"last");fields->add(found.empty,2);
    found.up=sign("wizardSortUp",QStringLiteral("↑"),tr("Sort by this column earlier"));found.down=sign("wizardSortDown",QStringLiteral("↓"),tr("Sort by this column later"));auto *remove=sign("wizardRemoveSort",QStringLiteral("✕"),tr("Do not sort by this column"));
    for(auto *command:{found.up,found.down,remove})top->addWidget(command,0,Qt::AlignTop);
    found.problem=plainLabel("wizardLineProblem");found.problem->hide();outer->addWidget(found.problem);m_list->addWidget(found.row);found.row->show();m_lines.append(found);
    connect(found.by,&QComboBox::activated,this,[this]{read();fill(true);});connect(found.value,&WizardValue::edited,this,[this](bool typing){read(typing);});connect(found.empty,&QComboBox::activated,this,[this]{read();});
    connect(found.direction,&QComboBox::activated,this,[this,index]{
        // Empty cells stand at the usual end again, as SQLite puts them.
        const auto &line=m_lines[index];choose(line.empty,line.direction->currentData()=="asc"?QString("first"):QString("last"));read();});
    const auto move=[this,index](int step){auto draft=m_draft;auto sort=draft.value("sort").toArray();const QJsonValue term=sort[index];sort.removeAt(index);if(step)sort.insert(index+step,term);draft["sort"]=sort;commit(draft);fill(true);};
    connect(found.up,&QPushButton::clicked,this,[this,move,index]{move(-1);m_lines[index-1].by->setFocus(Qt::OtherFocusReason);});connect(found.down,&QPushButton::clicked,this,[this,move,index]{move(1);m_lines[index+1].by->setFocus(Qt::OtherFocusReason);});
    connect(remove,&QPushButton::clicked,this,[this,move]{m_add->setFocus(Qt::OtherFocusReason);move(0);});
}
void WizardSortPage::fill(bool force) {
    const auto sort=m_draft.value("sort").toArray();
    while(m_lines.size()>sort.size()){const auto last=m_lines.takeLast();m_list->removeWidget(last.row);last.row->hide();last.row->deleteLater();}
    while(m_lines.size()<sort.size())addLine();
    for(int i=0;i<m_lines.size();++i) {
        const auto term=sort[i].toObject();const auto &line=m_lines[i];const bool shown=term.contains("column");
        if(!line.by->view()->isVisible()) {
            line.by->clear();const auto name=term.value("column").toString();int place=-1;
            for(const auto &entry:m_draft.value("columns").toArray())if(const auto column=entry.toObject();!column.value("name").toString().isEmpty()) {
                line.by->addItem(column.value("name").toString(),column.value("name").toString());line.by->setItemData(line.by->count()-1,column.value("key").toInt(),KeyRole);
                if(shown && term.contains("key") && column.value("key")==term.value("key"))place=line.by->count()-1;
            }
            line.by->addItem(tr("Something else…"),QString());line.by->setCurrentIndex(place<0?line.by->findData(shown?name:QString()):place);line.by->setPlaceholderText(name);
        }
        line.value->setVisible(!shown);line.value->set(term.value("value").toObject(),force);
        const auto direction=term.value("direction").toString("asc");choose(line.direction,direction);choose(line.empty,term.value("empty").toString(direction=="asc"?"first":"last"));
        line.up->setEnabled(i>0);line.down->setEnabled(i+1<m_lines.size());
    }
    const auto limit=m_draft.value("limit");const bool some=!limit.isNull() && !limit.isUndefined();m_some->setChecked(some);m_limit->setEnabled(some);
    if(force || !m_limit->hasFocus())m_limit->setText(some && !limit.isString()?QString::number(limit.toInteger()):QString());
}
void WizardSortPage::read(bool typing) {
    QJsonArray sort;
    for(const auto &line:std::as_const(m_lines)) {
        QJsonObject term{{"direction",line.direction->currentData().toString()},{"empty",line.empty->currentData().toString()}};
        if(const auto name=line.by->currentIndex()<0?line.by->placeholderText():line.by->currentData().toString();!name.isEmpty()){term["column"]=name;if(const int key=line.by->currentData(KeyRole).toInt())term["key"]=key;}
        else term["value"]=line.value->value();
        sort.append(term);
    }
    auto draft=m_draft;draft["sort"]=sort;commit(draft,typing);
}
bool WizardSortPage::explain(const QString &path,const QString &message) {
    const bool sort=path.startsWith("/sort/"),mine=sort || path.startsWith("/sort") || path=="/limit";const int index=path.section('/',2,2).toInt();
    for(int i=0;i<m_lines.size();++i)say(m_lines[i].problem,sort && i==index?message:QString());
    say(m_problem,mine && !sort?message:QString());return mine;
}
void WizardSortPage::start(){if(m_lines.isEmpty())m_add->setFocus(Qt::OtherFocusReason);else m_lines.first().by->setFocus(Qt::OtherFocusReason);}
