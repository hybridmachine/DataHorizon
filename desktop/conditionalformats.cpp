// SPDX-License-Identifier: GPL-3.0-only
#include "mainwindow.h"
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QHeaderView>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QRegularExpression>
#include <QTableWidget>
#include <QTableView>
#include <QVBoxLayout>

namespace {
QString address(int row, int column) {
    return SheetModel::columnName(column)+QString::number(row);
}

QString areasText(const QJsonArray &ranges) {
    QStringList result;
    for (const auto &value:ranges) {
        const auto box=value.toArray();
        result << address(box[0].toInt(),box[1].toInt())+":"+address(box[2].toInt(),box[3].toInt());
    }
    return result.join(", ");
}

QJsonArray parseAreas(QString text) {
    const QRegularExpression cell("^([A-Z]{1,3})([1-9][0-9]{0,6})$");
    QJsonArray ranges;
    for (const auto &part:text.remove('$').toUpper().split(',')) {
        auto ends=part.trimmed().split(':');
        if (ends.size()>2) return {};
        if (ends.size()==1) ends.append(ends.value(0));
        QJsonArray box;
        for (const auto &endpoint:ends) {
            const auto match=cell.match(endpoint.trimmed());
            if (!match.hasMatch()) return {};
            int column=0;
            for (const auto ch:match.captured(1)) column=column*26+ch.unicode()-'A'+1;
            box.append(match.captured(2).toInt());
            box.append(column);
        }
        ranges.append(box);
    }
    return ranges;
}

bool overlaps(const QJsonObject &item, const QJsonArray &area) {
    for (const auto &value:item["ranges"].toArray()) {
        const auto r=value.toArray();
        if (r[0].toInt()<=area[2].toInt() && r[1].toInt()<=area[3].toInt()
            && r[2].toInt()>=area[0].toInt() && r[3].toInt()>=area[1].toInt()) return true;
    }
    return false;
}

class RulesDialog : public QDialog {
public:
    QJsonObject operation;
    RulesDialog(QWidget *owner, const QJsonArray &items, const QJsonArray &area, bool inspect)
        : QDialog(owner), rules(items), selection(area) {
        setWindowTitle(tr("Conditional Formatting"));
        setObjectName("conditionalFormats");
        setWindowModality(Qt::WindowModal);
        connect(this,&QDialog::rejected,this,&QObject::deleteLater);
        resize(730,560);
        auto *layout=new QVBoxLayout(this);
        auto *filter=new QComboBox;
        filter->addItems({tr("This sheet"),tr("Current selection")});
        filter->setAccessibleName(tr("Show rules for"));
        layout->addWidget(filter);
        list=new QTableWidget(rules.size(),4);
        list->setObjectName("conditionalRules");
        list->setHorizontalHeaderLabels({tr("Rule"),tr("Applies to"),tr("Preview"),tr("Stop if true")});
        list->setSelectionBehavior(QAbstractItemView::SelectRows);
        list->setSelectionMode(QAbstractItemView::SingleSelection);
        list->setEditTriggers(QAbstractItemView::NoEditTriggers);
        list->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
        list->horizontalHeader()->setSectionResizeMode(3,QHeaderView::ResizeToContents);
        list->setMinimumHeight(124);
        layout->addWidget(list);
        for (int i=0;i<rules.size();++i) {
            const auto item=rules[i].toObject();
            auto style=item["style"].toObject();
            auto *preview=new QTableWidgetItem("Aa 123");
            if (style.contains("background")) preview->setBackground(QColor(style["background"].toString()));
            if (style.contains("text_color")) preview->setForeground(QColor(style["text_color"].toString()));
            QFont font=preview->font();
            font.setBold(style["bold"].toBool());
            font.setItalic(style["italic"].toBool());
            preview->setFont(font);
            if (!item.contains("style")) preview->setText(item["type"].toString());
            const auto label=[](QString s) {
                s.replace(QRegularExpression("([a-z])([A-Z])"),"\\1 \\2");
                s=s.toLower();
                if (!s.isEmpty()) s[0]=s[0].toUpper();
                return s;
            };
            const auto kind=item["type"].toString();
            QStringList description{kind=="cellIs"?tr("Value"):label(kind)};
            for (auto field:{"operator","formula1","formula2","text","period","icon_set"})
                if (item.contains(field)) {
                    auto value=item[field].toString();
                    if (QString(field)=="operator") value=label(value).toLower();
                    if (kind=="cellIs" && value.startsWith('=')) value.remove(0,1);
                    description << value;
                }
            if (item.contains("rank")) description << (item["bottom"].toBool()?tr("Bottom"):tr("Top"))
                << QString::number(item["rank"].toInt())+(item["percent"].toBool()?"%":"");
            if (item.contains("above")) description << (item["above"].toBool()?tr("Above"):tr("Below"));
            list->setItem(i,0,new QTableWidgetItem(description.join(' ')));
            list->setItem(i,1,new QTableWidgetItem(areasText(item["ranges"].toArray())));
            list->setItem(i,2,preview);
            auto *sample=new QLabel("Aa 123");
            sample->setAlignment(Qt::AlignCenter);
            sample->setFont(font);
            const auto bg=style["background"].toString(sample->palette().base().color().name());
            const auto fg=style["text_color"].toString(style.contains("background")?
                (QColor(bg).lightness()>128?"#161616":"#ffffff"):sample->palette().text().color().name());
            sample->setStyleSheet(QString("background-color:%1; color:%2;").arg(QColor(bg).name(),QColor(fg).name()));
            if (kind=="iconSet") sample->setText(tr("↑ 123"));
            if (kind=="dataBar" || kind=="colorScale") {
                QStringList stops;
                if (kind=="dataBar")
                    stops << "stop:0 "+item["color"].toString() << "stop:0.65 "+item["color"].toString()
                          << "stop:0.651 transparent" << "stop:1 transparent";
                else {
                    const auto colors=item["colors"].toArray();
                    for (int j=0;j<colors.size();++j)
                        stops << QString("stop:%1 %2").arg(double(j)/(colors.size()-1)).arg(colors[j].toString());
                }
                sample->setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"+stops.join(',')+");color:black;");
            }
            sample->setAttribute(Qt::WA_TransparentForMouseEvents);
            list->setCellWidget(i,2,sample);
            list->setItem(i,3,new QTableWidgetItem(item["stop_if_true"].toBool()?tr("Yes"):tr("No")));
        }
        auto *actions=new QHBoxLayout;
        layout->addLayout(actions);
        auto button=[&](QString text,QString name,auto handler) {
            auto *b=new QPushButton(text);
            b->setObjectName(name);
            b->setEnabled(!inspect);
            b->setAutoDefault(false);
            actions->addWidget(b);
            connect(b,&QPushButton::clicked,this,handler);
        };
        button(tr("New Rule"),"newConditionalRule",[this]{ list->setCurrentCell(-1,-1); load({}); });
        button(tr("Move Up"),"conditionalUp",[this]{moveRule(-1);});
        button(tr("Move Down"),"conditionalDown",[this]{moveRule(1);});
        button(tr("Delete"),"conditionalDelete",[this]{
            if (list->currentRow()<0) return;
            operation={{"action","conditional_format_delete"},{"id",rules[list->currentRow()].toObject()["id"]}};
            accept();
        });
        button(tr("Clear Selection"),"conditionalClear",[this]{
            operation={{"action","conditional_format_delete"},{"r1",selection[0]},{"c1",selection[1]},
                       {"r2",selection[2]},{"c2",selection[3]}};
            accept();
        });
        auto *editor=new QWidget;
        form=new QFormLayout(editor);
        form->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
        editor->setEnabled(!inspect);
        layout->addWidget(editor);
        areas=new QLineEdit;
        areas->setObjectName("conditionalAreas");
        form->addRow(tr("Applies to"),areas);
        type=new QComboBox;
        type->setObjectName("conditionalType");
        type->addItem(tr("Cell value"),"cellIs");
        type->addItem(tr("Formula is true"),"expression");
        type->addItem(tr("Duplicate values"),"duplicateValues");
        type->addItem(tr("Unique values"),"uniqueValues");
        type->addItem(tr("Blank cells"),"containsBlanks");
        type->addItem(tr("Errors"),"containsErrors");
        type->addItem(tr("Text containing"),"containsText");
        type->addItem(tr("Text excluding"),"notContainsText");
        type->addItem(tr("Text beginning with"),"beginsWith");
        type->addItem(tr("Text ending with"),"endsWith");
        type->addItem(tr("Nonblank cells"),"notContainsBlanks");
        type->addItem(tr("Cells without errors"),"notContainsErrors");
        type->addItem(tr("Top or bottom"),"top10");
        type->addItem(tr("Above or below average"),"aboveAverage");
        type->addItem(tr("Date period"),"timePeriod");
        type->addItem(tr("Color scale"),"colorScale");
        type->addItem(tr("Data bars"),"dataBar");
        type->addItem(tr("Icon set"),"iconSet");
        form->addRow(tr("Rule type"),type);
        op=new QComboBox;
        const QStringList operators={"greaterThan","lessThan","equal","notEqual","greaterThanOrEqual","lessThanOrEqual","between","notBetween"};
        const QStringList labels={tr("Greater than"),tr("Less than"),tr("Equal to"),tr("Not equal to"),
                                  tr("At least"),tr("At most"),tr("Between"),tr("Outside")};
        for(int i=0;i<operators.size();++i) op->addItem(labels[i],operators[i]);
        form->addRow(tr("Comparison"),op);
        first=new QLineEdit;
        first->setObjectName("conditionalFirst");
        second=new QLineEdit;
        form->addRow(tr("Value or formula"),first);
        form->addRow(tr("Second value"),second);
        color=new QLineEdit;
        color->setPlaceholderText(tr("#FFC7CE"));
        color->setObjectName("conditionalColor");
        form->addRow(tr("Highlight color"),color);
        fontControls=new QWidget;
        auto *fontLayout=new QHBoxLayout(fontControls);
        fontLayout->setContentsMargins(0,0,0,0);
        textColor=new QLineEdit;
        textColor->setObjectName("conditionalTextColor");
        textColor->setPlaceholderText(tr("Inherit text color"));
        textColor->setAccessibleName(tr("Text color"));
        bold=new QCheckBox(tr("Bold"));
        bold->setObjectName("conditionalBold");
        italic=new QCheckBox(tr("Italic"));
        fontLayout->addWidget(textColor);
        fontLayout->addWidget(bold);
        fontLayout->addWidget(italic);
        form->addRow(tr("Text"),fontControls);
        options=new QComboBox;
        form->addRow(tr("Preset"),options);
        showValue=new QCheckBox(tr("Show cell value"));
        form->addRow(showValue);
        stop=new QCheckBox(tr("Stop if true"));
        form->addRow(stop);
        message=new QLabel;
        message->setTextFormat(Qt::PlainText);
        layout->addWidget(message);
        auto *buttons=new QDialogButtonBox(QDialogButtonBox::Save|QDialogButtonBox::Cancel);
        buttons->button(QDialogButtonBox::Save)->setEnabled(!inspect);
        layout->addWidget(buttons);
        connect(buttons,&QDialogButtonBox::accepted,this,[this]{save();});
        connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
        connect(type,&QComboBox::currentIndexChanged,this,[this]{presets(); updateFields();});
        connect(op,&QComboBox::currentIndexChanged,this,[this]{updateFields();});
        connect(list,&QTableWidget::currentCellChanged,this,[this](int row){
            if (row>=0) load(rules[row].toObject());
        });
        connect(filter,&QComboBox::currentIndexChanged,this,[this](int index){
            list->setCurrentCell(-1,-1);
            for(int i=0;i<rules.size();++i)
                list->setRowHidden(i,index && !overlaps(rules[i].toObject(),selection));
            load({});
        });
        load({});
        if (!items.isEmpty()) list->setCurrentCell(0,0);
    }
    void restore(const QString &reason) {
        message->setWordWrap(true);
        message->setText(reason);
        open();
    }
private:
    QJsonArray rules,selection;
    QJsonObject original;
    QTableWidget *list;
    QFormLayout *form;
    QLineEdit *areas,*first,*second,*color,*textColor;
    QWidget *fontControls;
    QCheckBox *bold,*italic;
    QComboBox *type,*op,*options;
    QCheckBox *stop,*showValue;
    QLabel *message;

    static bool textRule(const QString &kind) {
        return kind=="containsText" || kind=="notContainsText" || kind=="beginsWith" || kind=="endsWith";
    }
    void presets() {
        const auto kind=type->currentData().toString();
        options->clear();
        if (kind=="top10") {
            options->addItems({tr("Top"),tr("Bottom"),tr("Top %"),tr("Bottom %")});
            first->setText("10");
        } else if (kind=="aboveAverage") {
            options->addItems({tr("Above"),tr("Below"),tr("At or above"),tr("At or below")});
        } else if (kind=="timePeriod") {
            options->addItems({"today","yesterday","tomorrow","last7Days","thisWeek","lastWeek",
                               "nextWeek","thisMonth","lastMonth","nextMonth"});
        } else if (kind=="iconSet") {
            options->addItems({"3Arrows","3TrafficLights1","3Flags","3Symbols","4Arrows","5Arrows"});
        } else if (kind=="colorScale") {
            options->addItems({tr("White to green"),tr("Red to yellow to green")});
        }
        options->setEnabled(options->count()>0);
    }
    void updateFields() {
        const auto kind=type->currentData().toString();
        op->setEnabled(kind=="cellIs");
        first->setEnabled(kind=="cellIs" || kind=="expression" || textRule(kind) || kind=="top10");
        showValue->setEnabled(kind=="dataBar" || kind=="iconSet");
        second->setEnabled(kind=="cellIs" && op->currentIndex()>=6);
        color->setEnabled(kind!="iconSet" && kind!="colorScale");
        form->setRowVisible(fontControls,kind!="iconSet" && kind!="colorScale" && kind!="dataBar");
        form->setRowVisible(op,kind=="cellIs");
        form->setRowVisible(first,kind=="cellIs" || kind=="expression" || textRule(kind) || kind=="top10");
        form->setRowVisible(second,kind=="cellIs" && op->currentIndex()>=6);
        form->setRowVisible(color,kind!="iconSet" && kind!="colorScale");
        form->setRowVisible(options,options->count()>0);
        form->setRowVisible(showValue,kind=="dataBar" || kind=="iconSet");
    }
    void load(const QJsonObject &item) {
        original=item;
        const auto kind=item["type"].toString("cellIs");
        if(type->findData(kind)<0) type->addItem(kind,kind);
        type->setCurrentIndex(type->findData(kind));
        op->setCurrentIndex(qMax(0,op->findData(item["operator"].toString())));
        areas->setText(areasText(item["ranges"].isArray()?item["ranges"].toArray():QJsonArray{QJsonValue(selection)}));
        presets();
        first->setText(item[textRule(kind)?"text":"formula1"].toString());
        if (kind=="top10") {
            options->setCurrentIndex(int(item["bottom"].toBool())+2*item["percent"].toBool());
            first->setText(QString::number(item["rank"].toInt()));
        } else if (kind=="aboveAverage") {
            options->setCurrentIndex(int(!item["above"].toBool())+2*item["equal_average"].toBool());
        } else if (kind=="colorScale") {
            options->addItem(tr("Keep current colors and thresholds"));
            options->setCurrentIndex(2);
        } else if (kind=="timePeriod" || kind=="iconSet") {
            options->setCurrentText(item[kind=="timePeriod"?"period":"icon_set"].toString());
        }
        showValue->setChecked(item["show_value"].toBool(true));
        second->setText(item["formula2"].toString());
        color->setText(original.isEmpty()?"#ffc7ce":item["color"].toString(item["style"].toObject()["background"].toString()));
        const auto style=item["style"].toObject();
        textColor->setText(style["text_color"].toString());
        bold->setChecked(style["bold"].toBool());
        italic->setChecked(style["italic"].toBool());
        stop->setChecked(item["stop_if_true"].toBool());
        message->clear();
        updateFields();
    }
    void save() {
        const auto ranges=parseAreas(areas->text());
        if (ranges.isEmpty()) { message->setText(tr("Enter a range such as A2:A50.")); return; }
        const auto kind=type->currentData().toString();
        auto cmd=original["type"]==kind ? original : QJsonObject{};
        for (auto field:{"sheet","sheet_id","priority"}) cmd.remove(field);
        // A retargeted formula is entered relative to the new first cell.
        // Keep the old anchor for style-only edits of a clipped rule.
        if (original.value("ranges")!=ranges) cmd.remove("anchor");
        if (original.contains("id")) cmd["id"]=original["id"];
        cmd["action"]="conditional_format_set";
        cmd["type"]=kind;
        cmd["ranges"]=ranges;
        cmd["stop_if_true"]=stop->isChecked();
        if (kind=="cellIs") cmd["operator"]=op->currentData().toString();
        int preset=options->currentIndex();
        if (kind=="top10") {
            cmd["rank"]=first->text().toInt();
            cmd["bottom"]=bool(preset%2);
            cmd["percent"]=preset>=2;
        } else if (kind=="aboveAverage") {
            cmd["above"]=!(preset%2);
            cmd["equal_average"]=preset>=2;
        } else if (kind=="timePeriod") cmd["period"]=options->currentText();
        else if (kind=="colorScale" && preset!=2) {
            cmd.remove("thresholds");
            cmd.remove("colors");
            if (preset==1) cmd["colors"]=QJsonArray{"#F8696B","#FFEB84","#63BE7B"};
        } else if (kind=="iconSet") {
            if (cmd.value("icon_set")!=options->currentText()) cmd.remove("thresholds");
            cmd["icon_set"]=options->currentText();
        }
        if (showValue->isEnabled()) cmd["show_value"]=showValue->isChecked();
        if (first->isEnabled() && kind!="top10") {
            if (first->text().isEmpty()) { message->setText(tr("Enter a value or formula.")); return; }
            cmd[textRule(kind)?"text":"formula1"]=first->text();
        }
        if (second->isEnabled()) cmd["formula2"]=second->text();
        else cmd.remove("formula2");
        const QRegularExpression rgb("^#[0-9a-fA-F]{6}$");
        if (color->isEnabled() && !color->text().isEmpty() && !rgb.match(color->text()).hasMatch()) {
            message->setText(tr("Use a highlight color such as #FFC7CE.")); return;
        }
        if (kind=="dataBar") {
            if (!color->text().isEmpty()) cmd["color"]=color->text();
            else cmd.remove("color");
        } else if (kind!="colorScale" && kind!="iconSet") {
            if (!textColor->text().isEmpty() && !rgb.match(textColor->text()).hasMatch()) {
                message->setText(tr("Use a text color such as #9C0006.")); return;
            }
            auto style=original.value("style").toObject();
            if (color->text().isEmpty()) style.remove("background");
            else {
                style.remove("fill");
                style["background"]=color->text();
            }
            if (textColor->text().isEmpty()) style.remove("text_color");
            else style["text_color"]=textColor->text();
            if (bold->isChecked() || style.contains("bold")) style["bold"]=bold->isChecked();
            if (italic->isChecked() || style.contains("italic")) style["italic"]=italic->isChecked();
            if (style.isEmpty() && !stop->isChecked()) {
                message->setText(tr("Choose a highlight or text style, or enable Stop if true.")); return;
            }
            cmd["style"]=style;
        }
        operation=cmd;
        accept();
    }
    void moveRule(int direction) {
        int row=list->currentRow();
        if (row<0 || row+direction<0 || row+direction>=rules.size()) return;
        auto sorted=rules;
        sorted.insert(row+direction,sorted.takeAt(row));
        QJsonArray ids;
        for (const auto &item:sorted) ids.append(item.toObject()["id"]);
        operation={{"action","conditional_format_reorder"},{"ids",ids}};
        accept();
    }
};
}

void MainWindow::editConditionalFormats() {
    if (m_busy || m_unknown || m_model->projected()) return;
    const auto range=selectedRange();
    if (range.isEmpty()) return;
    const auto target=targetContext();
    const QJsonArray area{range["r1"],range["c1"],range["r2"],range["c2"]};
    m_client->request(base()+"/conditional-formats",{{"sheet",target["sheet"]},{"expected_state",target["expected_state"]}},
        [this,target,area](QJsonObject result,QString error){
            if (!matchesTarget(target)) return;
            if (!error.isEmpty()) { issue(error); return; }
            if (result["state"]!=target["expected_state"]) return;
            auto *dialog=new RulesDialog(this,result["rules"].toArray(),area,m_info["readonly"].toBool());
            connect(dialog,&QDialog::accepted,this,[this,target,dialog]{
                if (!matchesTarget(target)) {
                    dialog->restore(tr("The workbook changed. Copy your draft and reopen the rules to review the new state."));
                    return;
                }
                const auto id=submit(dialog->operation);
                if (id.isEmpty()) { dialog->restore(tr("Resolve the current edit before saving.")); return; }
                connect(this,&MainWindow::operationReceipt,dialog,[dialog,id](const QJsonObject &receipt){
                    if (receipt["operation_id"]!=id) return;
                    if (receipt["outcome"]=="committed" || receipt["outcome"]=="unknown")
                        dialog->deleteLater();
                    else
                        dialog->restore(receipt["message"].toString(tr("Review the rule and try again.")));
                });
            });
            dialog->open();
        });
}
