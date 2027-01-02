// SPDX-License-Identifier: GPL-3.0-only
// The view wizard against a real service: its steps, the SQL beside them, joins, the preview, saving, and what happens to a
// view that is being made when the workbook or the service changes.
//
// With DATAHORIZON_VIEW_SCREENSHOTS set to a directory, picturesOfTheWizard saves pictures of every step there.
#include "view_bench.h"
#include "viewwizard.h"
#include <QListWidget>
#include <QRadioButton>
#include <QVBoxLayout>

namespace {
/// Codes that appear twice in the second table.
const Rows Staff{{"Code","Name"},{"c1","Ann"},{"c1","Cid"},{"c2","Bo"}};

struct Wizard {
    Bench &bench;
    ViewWizard *window=nullptr;
    QString failure{};

    template<class T> T *find(const QString &name) const{return window->findChild<T *>(name);}
    /// Waits for the wizard that a command opened, until it shows the rows of its query or @p what.
    bool opened(bool rows=true) {
        window=nullptr;(void)QTest::qWaitFor([&]{for(auto *found:bench.window->findChildren<ViewWizard *>())if(found->isVisible())window=found;return window!=nullptr;},Wait);
        if(!window){failure="the wizard did not open. "+bench.issues();return false;}
        return !rows || settled();
    }
    /// Whether the service still looks at the joins. The labels of the other steps, and those behind the SQL, say so too.
    bool checking() const {
        for(const auto *name:{"wizardJoinWarning","wizardRepeats"})for(const auto *label:window->findChildren<QLabel *>(name))if((label->accessibleName()+label->text()).contains("Checking"))return true;
        return false;
    }
    bool settled() {
        if(QTest::qWaitFor([&]{return window->current() && !checking();},Wait) && QTest::qWaitFor([&]{return loaded();},Wait))return true;
        failure="not settled: "+text("wizardPreviewStatus")+" | "+text("wizardStatus")+" | "+text("wizardNotice")+" | "+window->sql();
        for(auto *label:window->findChildren<QLabel *>())if(label->objectName().endsWith("Problem") && label->isVisibleTo(window))failure+=" | "+label->accessibleName();
        return false;
    }
    bool loaded() const{auto *model=static_cast<ViewRows *>(grid()->model());return !model->rowCount() || model->loaded(model->rowCount()-1);}
    QTableView *grid() const{return find<QTableView>("wizardPreview");}
    Rows rows() const {
        Rows result;const auto *model=grid()->model();QStringList head;for(int c=0;c<model->columnCount();++c)head.append(model->headerData(c,Qt::Horizontal).toString());result.append(head);
        for(int r=0;r<model->rowCount();++r){QStringList line;for(int c=0;c<model->columnCount();++c)line.append(model->index(r,c).data().toString());result.append(line);}
        return result;
    }
    bool grey() const{return grid()->model()->index(0,0).data(Qt::ForegroundRole).isValid();}
    /// The visible text of the labels with this name.
    QString text(const QString &name) const{QStringList found;for(auto *label:window->findChildren<QLabel *>(name))if(label->isVisibleTo(window))found.append(label->accessibleName().isEmpty()?label->text():label->accessibleName());return found.join('\n');}
    void step(int index){find<QListWidget>("wizardSteps")->setCurrentRow(index);}
    int step() const{return find<QListWidget>("wizardSteps")->currentRow();}
    QString rail(int index) const{return find<QListWidget>("wizardSteps")->item(index)->data(Qt::AccessibleTextRole).toString();}
    QWidget *page() const{for(auto *page:window->findChildren<WizardPage *>())if(page->isVisibleTo(window))return page;return window;}
    /// The visible widget number @p index with this name on the shown page.
    template<class T> T *at(const QString &name,int index=0) const{QList<T *> found;for(auto *widget:page()->findChildren<T *>(name))if(widget->isVisibleTo(page()))found.append(widget);return found.value(index);}
    bool press(const QString &name,int index=0) {
        auto *button=at<QPushButton>(name,index);if(!button)button=find<QPushButton>(name);
        if(!button || !button->isVisibleTo(window) || !button->isEnabled()){failure="no button "+name;return false;}
        button->click();return true;
    }
    static bool pick(QComboBox *box,const QString &text) {
        const int index=box?box->findText(text):-1;if(index<0)return false;
        box->setFocus();box->setCurrentIndex(index);emit box->activated(index);return true;
    }
    /// Chooses in the list of a value field: a column, "A fixed value…" or "Calculation…".
    bool value(const QString &field,const QString &text,int index=0) {
        auto *found=at<WizardValue>(field,index);if(found && pick(found->findChild<QComboBox *>("valueSource"),text))return true;
        failure="no "+text+" in "+field;return false;
    }
    static void type(QLineEdit *line,const QString &text){line->setFocus();line->selectAll();if(text.isEmpty())QTest::keyClick(line,Qt::Key_Delete);else QTest::keyClicks(line,text);}
    bool data(const QString &name) {
        auto *list=find<QTreeWidget>("wizardAvailable");const auto found=list->findItems(name+" (",Qt::MatchStartsWith);
        if(found.isEmpty()){failure="no data "+name;return false;}
        list->setCurrentItem(found[0]);return press("wizardAddData");
    }
    void sqlMode(bool on){find<QPushButton>(on?"sqlMode":"wizardMode")->click();}
    QPlainTextEdit *editor() const{return find<QPlainTextEdit>("wizardSql");}
    /// Presses Save view, and Save view in the dialog that checks it. Then the window has the result.
    bool save(const QString &name={}) {
        const auto before=bench.ready->count();
        Steps steps({[name](QWidget *modal){auto *line=modal->findChild<QLineEdit *>("viewName");if(!line)return false;if(!name.isEmpty() && line->text()!=name)line->setText(name);auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!confirm->isEnabled())return false;confirm->click();return true;}});
        if(!press("wizardSave"))return false;
        if(!QTest::qWaitFor([&]{return steps.finished();},Wait)){failure="not saved: "+text("wizardStatus");return false;}
        return bench.committed(before);
    }
    /// Closes the wizard. @p ask tells whether it should ask first.
    bool close(bool ask) {
        const QPointer<ViewWizard> gone(window);bool asked=false;QTimer timer;QObject::connect(&timer,&QTimer::timeout,window,[&]{if(auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget());box && box->objectName()=="discardWizard" && !asked){asked=true;box->findChild<QPushButton *>("confirmDiscardWizard")->click();}});timer.start(5);
        window->reject();const bool closed=QTest::qWaitFor([&]{return !gone;},Wait);if(closed && asked==ask)return true;
        failure=closed?"asked was "+QString::number(asked):"the wizard did not close";return false;
    }
};
}

/// The pages alone, without a service. `draft` is what they made of the steps.
struct Pages {
    WizardData data;
    QJsonObject draft;
    QList<QJsonObject> history;
    explicit Pages(const QJsonObject &steps):draft(steps) {
        const auto named=[](const QString &name,const QStringList &columns){return QJsonObject{{"id",name},{"name",name},{"columns",QJsonArray::fromStringList(columns)}};};
        data.setCatalog({{"tables",QJsonArray{named("Sales",{"Code","Region","Qty","Total"}),named("Places",{"Code","Region","Manager"}),named("Third",{"Code","Extra"}),named("Flags",{"Code","True"})}}},{});data.setData(draft["data"].toArray());
    }
    static QJsonObject of(const QString &column,const QString &table="Sales"){return {{"of",table},{"column",column}};}
    static QJsonObject shown(const QString &name,const QJsonObject &value){return {{"name",name},{"value",value}};}
    static QJsonObject calculation(const QString &text){return {{"expression",text}};}
    static QJsonObject joined(const QString &table){return {{"keep","matching"},{"keys",QJsonArray{QJsonObject{{"left",of("Code")},{"right",of("Code",table)}}}}};}
    static QJsonObject table(const QString &name){return {{"relation",name},{"alias",name}};}
    /// Shows a page, runs what a user does on it, and keeps the draft after each change.
    template<class Page> void on(const std::function<void(Page &)> &use) {
        Page page(&data);QObject::connect(&page,&WizardPage::edited,&page,[&](const QJsonObject &now){history.append(draft);draft=now;});page.show();page.present(draft);use(page);QTest::qWait(1);
    }
    /// Names column number @p index, one key after another.
    void name(int index,const QString &text){on<WizardColumnsPage>([&](WizardColumnsPage &page){auto *list=page.findChild<QTreeWidget *>("wizardColumns");list->setCurrentItem(list->topLevelItem(index));Wizard::type(page.findChild<QLineEdit *>("wizardColumnName"),text);});}
    static void tick(WizardColumnsPage &page,int index){auto *list=page.findChild<QTreeWidget *>("wizardColumns");auto *item=list->topLevelItem(index);item->setCheckState(0,item->checkState(0)==Qt::Checked?Qt::Unchecked:Qt::Checked);QTest::qWait(1);}
    void add(const QString &table){on<WizardDataPage>([&](WizardDataPage &page){auto *list=page.findChild<QTreeWidget *>("wizardAvailable");list->setCurrentItem(list->findItems(table+" (",Qt::MatchStartsWith)[0]);page.findChild<QPushButton *>("wizardAddData")->click();});data.setData(draft["data"].toArray());}
    /// What is sent to the service.
    QJsonObject sent() const{return WizardSteps::finished(draft).steps;}
    QJsonArray sorts() const{QJsonArray found;for(const auto &term:sent()["sort"].toArray())found.append(term.toObject().contains("column")?term.toObject()["column"]:term.toObject()["value"]);return found;}
    QStringList names() const{QStringList found;for(const auto &column:sent()["columns"].toArray())found.append(column.toObject()["name"].toString("-"));return found;}
    /// The names that the service gives. The pages then know that DataHorizon made them.
    void answered(const QStringList &names) {
        QJsonArray columns;const auto mine=draft["columns"].toArray();for(int i=0;i<names.size();++i)columns.append(shown(names[i],mine[i].toObject()["value"].toObject()));
        draft["columns"]=WizardSteps::marked(columns,mine,{});
    }
};

#define WOK(condition) QVERIFY2((condition),qPrintable(wizard.failure+"\n"+(bench.failure.isEmpty()?bench.status():bench.failure)+"\nIssues: "+bench.issues()))

class ViewWizardTests : public QObject {
    Q_OBJECT
    static void open(Bench &bench,Wizard &wizard,const QString &view) {
        OK(bench.failure.isEmpty());auto *tab=bench.openTab(view);OK(tab);tab->findChild<QAction *>("editViewAction")->trigger();WOK(wizard.opened(false));
    }
private slots:
    // ---- The pages alone ----
    void theOrderFollowsAColumnAndNotAName_data() {
        QTest::addColumn<int>("index");QTest::addColumn<QStringList>("typed");QTest::addColumn<QJsonArray>("sorts");
        QTest::newRow("another column")<<2<<QStringList{"Qty left"}<<QJsonArray{"Qty"};
        QTest::newRow("another column, in small letters")<<2<<QStringList{"qty left"}<<QJsonArray{"Qty"};
        QTest::newRow("another column, that is there already")<<0<<QStringList{"Qty","Quantity","Qty 1"}<<QJsonArray{"Qty"};
        QTest::newRow("the sorted column")<<1<<QStringList{"Coded"}<<QJsonArray{"Coded"};
        QTest::newRow("the sorted column, without a name for a moment")<<1<<QStringList{"","Codes"}<<QJsonArray{"Codes"};
        QTest::newRow("only the case")<<1<<QStringList{"QTY"}<<QJsonArray{"QTY"};
        QTest::newRow("no name")<<1<<QStringList{"Code",""}<<QJsonArray{Pages::of("Qty")};
    }
    void theOrderFollowsAColumnAndNotAName() {
        QFETCH(int,index);QFETCH(QStringList,typed);QFETCH(QJsonArray,sorts);
        const QJsonObject start{{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Code",Pages::of("Code")),Pages::shown("Qty",Pages::of("Qty")),Pages::shown("Left",Pages::calculation("10 - Sales.Qty"))}},{"sort",QJsonArray{QJsonObject{{"column","Qty"},{"direction","desc"}}}},{"limit",1}};
        Pages pages(start);for(const auto &text:typed)pages.name(index,text);
        QCOMPARE(pages.sorts(),sorts);QCOMPARE(pages.names().value(index),typed.last().isEmpty()?QString("-"):typed.last());
        // Every step of Undo sorts by the same column too, whatever the columns are called there.
        for(const auto &moment:std::as_const(pages.history)) {
            const auto steps=WizardSteps::finished(moment).steps;const auto term=steps["sort"].toArray()[0].toObject();QCOMPARE(term["direction"],QJsonValue("desc"));QVERIFY(!term.contains("key"));
            QCOMPARE(term.contains("column")?term["column"]:steps["columns"].toArray()[1].toObject()["name"],steps["columns"].toArray()[1].toObject()["name"]);
        }
        for(const auto &column:pages.sent()["columns"].toArray())for(const char *mark:{"key","made","total"})QVERIFY(!column.toObject().contains(mark));
    }
    void theOrderFollowsAColumnThatMovesOrGoesWhileTwoHaveOneName() {
        const QJsonObject start{{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Qty",Pages::of("Qty")),Pages::shown("Left",Pages::calculation("10 - Sales.Qty"))}},{"sort",QJsonArray{QJsonObject{{"column","Qty"}}}}};
        const auto twice=[&]{Pages pages(start);pages.name(1,"Qty");return pages.draft;};
        {Pages pages(twice());pages.on<WizardColumnsPage>([&](WizardColumnsPage &page){page.findChild<QPushButton *>("wizardColumnDown")->click();});QCOMPARE(pages.names(),(QStringList{"Qty","Qty"}));pages.name(0,"Qty left");QCOMPARE(pages.sorts(),QJsonArray{"Qty"});pages.name(1,"Items");QCOMPARE(pages.sorts(),QJsonArray{"Items"});}
        {Pages pages(twice());pages.on<WizardColumnsPage>([&](WizardColumnsPage &page){Pages::tick(page,1);});QCOMPARE(pages.sorts(),QJsonArray{"Qty"});QCOMPARE(pages.sent()["columns"].toArray()[0].toObject()["value"].toObject(),Pages::of("Qty"));}
        {Pages pages(twice());pages.on<WizardColumnsPage>([&](WizardColumnsPage &page){Pages::tick(page,0);});QCOMPARE(pages.sorts(),QJsonArray{Pages::of("Qty")});}
        // The page of the order keeps them apart too, and lets the user choose the other one.
        {Pages pages(twice());pages.on<WizardSortPage>([](WizardSortPage &page){Wizard::pick(page.findChild<QComboBox *>("wizardSortDirection"),"Z to A, 9 to 1");});pages.name(1,"Left");QCOMPARE(pages.sorts(),QJsonArray{"Qty"});}
        {Pages pages(twice());pages.on<WizardSortPage>([](WizardSortPage &page){auto *by=page.findChild<QComboBox *>("wizardSortBy");QCOMPARE(by->currentIndex(),0);by->setCurrentIndex(1);emit by->activated(1);});pages.name(1,"Left");QCOMPARE(pages.sorts(),QJsonArray{"Left"});}
    }
    void theOrderFollowsATotal() {
        const auto total=[](const QString &column){return QJsonObject{{"total","sum"},{"value",Pages::of(column)}};};
        Pages pages({{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Region",Pages::of("Region")),Pages::shown("Total",total("Total")),Pages::shown("Sum of Qty",total("Qty"))}},{"summarize",QJsonObject{{"group",QJsonArray{Pages::of("Region")}}}},{"sort",QJsonArray{QJsonObject{{"column","Total"}}}}});
        pages.on<WizardSummarizePage>([](WizardSummarizePage &page){Wizard::type(page.findChildren<QLineEdit *>("wizardTotalName")[1],"Total quantity");});QCOMPARE(pages.names(),(QStringList{"Region","Total","Total quantity"}));QCOMPARE(pages.sorts(),QJsonArray{"Total"});
        // A total that nobody shows cannot order the rows.
        pages.on<WizardSummarizePage>([](WizardSummarizePage &page){page.findChildren<QPushButton *>("wizardRemoveTotal")[0]->click();});QCOMPARE(pages.names(),(QStringList{"Region","Total quantity"}));QCOMPARE(pages.sorts(),QJsonArray());
    }
    void aCalculationToGroupByChangesOnlyItsOwnColumn() {
        // While it is typed, it is the same as another column for a moment.
        Pages pages({{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Double",Pages::calculation("Sales.Qty * 2")),Pages::shown("Count",{{"total","count"},{"value",QJsonValue()}})}}});
        pages.on<WizardSummarizePage>([](WizardSummarizePage &page){page.findChild<QPushButton *>("wizardAddGroup")->click();auto *value=page.findChild<WizardValue *>("wizardGroup");Wizard::pick(value->findChild<QComboBox *>("valueSource"),"Calculation…");Wizard::type(value->findChild<QLineEdit *>("valueText"),"Sales.Qty * 20");});
        QCOMPARE(pages.sent()["columns"].toArray(),(QJsonArray{QJsonObject{{"value",Pages::calculation("Sales.Qty * 20")}},Pages::shown("Double",Pages::calculation("Sales.Qty * 2")),Pages::shown("Count",{{"total","count"},{"value",QJsonValue()}})}));
    }
    void columnsOfAddedDataOnlyAppearWhenTheUserHasNotChosen() {
        const auto all=[](const QStringList &names){QJsonArray columns;const QList<QJsonObject> values{Pages::of("Code"),Pages::of("Region"),Pages::of("Qty"),Pages::of("Total"),Pages::of("Region","Places"),Pages::of("Manager","Places")};for(int i=0;i<names.size();++i)columns.append(Pages::shown(names[i],values[i]));return columns;};
        const QStringList usual{"Code","Region","Qty","Total","Region2","Manager"};const QJsonObject two{{"data",QJsonArray{Pages::table("Sales"),Pages::table("Places")}},{"joins",QJsonArray{Pages::joined("Places")}}};
        const auto after=[&](const QJsonArray &columns,const std::function<void(Pages &)> &use={}){auto steps=two;steps["columns"]=columns;Pages pages(steps);if(use)use(pages);pages.add("Third");return pages.draft["columns"].toArray().size();};
        QCOMPARE(after(all(usual)),0);  // The service then lists every column, also those of the third table.
        auto columns=all(usual);columns.removeAt(4);QCOMPARE(after(columns),5);  // The user has hidden a column that another one is called like.
        QCOMPARE(after(all({"Code","Region","Qty","Total","Area","Manager"})),6);
        QCOMPARE(after(all(usual),[](Pages &pages){pages.name(1,"Region");}),6);  // A name that was typed was chosen.
        // Another join needs other columns: the key is no longer there twice.
        const auto keyed=[&](const QString &column){auto steps=two;steps["columns"]=all(usual);Pages pages(steps);pages.on<WizardJoinPage>([&](WizardJoinPage &page){Wizard::pick(page.findChild<QComboBox *>("joinRight"),column+" (Places)");});return pages.draft["columns"].toArray().size();};
        QCOMPARE(keyed("Manager"),0);QCOMPARE(keyed("Code"),6);
        // Data that goes takes its columns with it, and the order stays.
        auto steps=two;steps["columns"]=all(usual);steps["sort"]=QJsonArray{QJsonObject{{"column","Qty"}},QJsonObject{{"column","Region2"}}};Pages pages(steps);
        pages.on<WizardDataPage>([](WizardDataPage &page){auto *list=page.findChild<QTreeWidget *>("wizardChosen");list->setCurrentItem(list->topLevelItem(1));page.findChild<QPushButton *>("wizardRemoveData")->click();});QCOMPARE(pages.sorts(),QJsonArray{Pages::of("Qty")});
    }
    void aNameThatDataHorizonMadeFollowsTheValue() {
        const auto change=[](Pages &pages,const QString &source,const QString &text={}){pages.on<WizardColumnsPage>([&](WizardColumnsPage &page){auto *list=page.findChild<QTreeWidget *>("wizardColumns");list->setCurrentItem(list->topLevelItem(1));auto *value=page.findChild<WizardValue *>("wizardColumnValue");if(!source.isEmpty())Wizard::pick(value->findChild<QComboBox *>("valueSource"),source);if(!text.isEmpty())Wizard::type(value->findChild<QLineEdit *>("valueText"),text);});return pages.names()[1];};
        const auto with=[](const QString &name,const QJsonObject &value){return QJsonObject{{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Region",Pages::of("Region")),name.isNull()?QJsonObject{{"value",value}}:Pages::shown(name,value)}}};};
        const auto twice=Pages::calculation("Sales.Qty * 2");
        for(const auto &[name,value,follows]:{std::tuple{QString("Column2"),twice,true},{QString("Column2x"),twice,false},{QString("Twice"),twice,false},{QString("Qty"),Pages::of("Qty"),true},{QString("Region2"),Pages::of("Region"),true},{QString("Qty2"),Pages::of("Qty"),false},{QString("Items"),Pages::of("Qty"),false}}) {
            Pages pages(with(name,value));QVERIFY2(change(pages,"Total")==(follows?QString("-"):name),qPrintable(name));}
        // While it is made, DataHorizon knows. A name that was typed stays, also when it looks like a made one.
        {Pages pages(with({},Pages::of("Code")));pages.answered({"Region","Region7"});QCOMPARE(change(pages,"Total"),QString("-"));}
        {Pages pages(with({},twice));pages.answered({"Region","Column2"});pages.name(1,"Column2");QCOMPARE(change(pages,"Total"),QString("Column2"));}
        // Another calculation needs no other name.
        {Pages pages(with({},twice));pages.answered({"Region","Column2"});QCOMPARE(change(pages,{},"Qty * 3"),QString("Column2"));}
    }
    void aTotalInsideACalculationIsATotal() {
        QJsonObject calculated=Pages::shown("T",Pages::calculation("round(sum(Sales.Total), 2)"));calculated["total"]=true;const QJsonObject steps{{"data",QJsonArray{Pages::table("Sales")}},{"columns",QJsonArray{Pages::shown("Region",Pages::of("Region")),calculated}},{"summarize",QJsonObject{{"group",QJsonArray{Pages::of("Region")}}}}};
        Pages pages(steps);pages.on<WizardSummarizePage>([](WizardSummarizePage &page){page.findChild<QPushButton *>("wizardRemoveGroup")->click();});QCOMPARE(pages.names(),QStringList{"T"});
        pages.on<WizardSummarizePage>([](WizardSummarizePage &page){page.findChild<QPushButton *>("wizardAddGroup")->click();Wizard::pick(page.findChild<WizardValue *>("wizardGroup")->findChild<QComboBox *>("valueSource"),"Code");});QCOMPARE(pages.names(),(QStringList{"-","T"}));
        pages.on<WizardSummarizePage>([](WizardSummarizePage &page){page.findChild<QPushButton *>("wizardAddTotal")->click();});QCOMPARE(pages.draft["columns"].toArray().size(),3);
    }

    // ---- With a service ----
    void aNewViewIsMadeInStepsAndOpensUnchanged() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));
        QCOMPARE(wizard.text("wizardPreviewStatus"),QString("Choose data to see its rows here."));
        // The first choice shows rows at once, and every column that people expect.
        WOK(wizard.data("Sales"));WOK(wizard.settled());QCOMPARE(wizard.rows()[0],(QStringList{"Code","Region","Qty","Total","Note"}));QCOMPARE(wizard.rows().size(),4);QCOMPARE(wizard.text("wizardPreviewStatus"),QString("Preview: 3 rows."));
        QCOMPARE(wizard.editor()->toPlainText(),QString("SELECT Code, Region, Qty, Total, Note\nFROM Sales"));
        // A second table leads to the join. Nothing is joined until the user chooses.
        WOK(wizard.data("People"));QCOMPARE(wizard.step(),1);QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardSuggestion").contains("Sales.Code = People.Code. Sales and People both have Code."),Wait);
        QVERIFY(!wizard.window->sql().contains("JOIN"));QVERIFY(!wizard.window->current());QVERIFY(wizard.grey());QVERIFY(wizard.text("wizardJoinProblem").contains("Choose the columns that connect People"));
        WOK(wizard.press("useSuggestion"));WOK(wizard.settled());QVERIFY(!wizard.grey());QVERIFY(wizard.window->sql().contains("JOIN People ON Sales.Code = People.Code"));QCOMPARE(wizard.rows()[0].last(),QString("Name"));QVERIFY(wizard.text("wizardSuggestion").isEmpty());
        // Rows of West, one row for each name with a total, the largest first
        wizard.step(3);WOK(wizard.press("addCondition"));WOK(wizard.value("conditionValue","Region (Sales)"));QTRY_VERIFY(wizard.text("conditionProblem").contains("Type a value"));
        Wizard::type(wizard.at<QLineEdit>("valueText"),"West");WOK(wizard.settled());QCOMPARE(wizard.rows().size(),3);
        wizard.step(4);WOK(wizard.press("wizardAddGroup"));WOK(wizard.value("wizardGroup","Name (People)"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Name","Count"},{"Ann","2"}}));
        WOK(wizard.press("wizardAddTotal"));WOK(wizard.value("wizardTotal","Total (Sales)",1));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Name","Count","Sum of Total"},{"Ann","2","30"}}));
        wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(Wizard::pick(wizard.at<QComboBox>("wizardSortBy"),"Sum of Total"));WOK(Wizard::pick(wizard.at<QComboBox>("wizardSortDirection"),"Z to A, 9 to 1"));WOK(wizard.settled());
        QCOMPARE(wizard.rail(0),QString("Step 1: Data, Sales, People"));QCOMPARE(wizard.rail(3),QString("Step 4: Filter, 1 condition"));QCOMPARE(wizard.rail(5),QString("Step 6: Sort, Sum of Total ↓"));
        const auto sql=wizard.window->sql();const auto steps=wizard.window->steps();
        QVERIFY(sql.contains("WHERE Sales.Region = 'West'\nGROUP BY People.Name\nORDER BY \"Sum of Total\" DESC"));
        // The proposed name says what the view shows. After saving, its tab opens.
        const auto before=bench.ready->count();{Steps save({[&](QWidget *modal){auto *name=modal->findChild<QLineEdit *>("viewName");auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!name || !confirm->isEnabled())return false;[&]{QCOMPARE(name->text(),QString("SalesByName"));}();confirm->click();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(save.finished(),Wait);}
        OK(bench.committed(before));QTRY_VERIFY_WITH_TIMEOUT(bench.shown(),Wait);auto *tab=bench.shown();QCOMPARE(tab->name(),QString("SalesByName"));OK(bench.rows(tab));QCOMPARE(bench.cells(tab),(Rows{{"Ann","2","30"}}));QCOMPARE(bench.sql("SalesByName"),sql);
        // It opens in the wizard as it was, and looking at every step changes nothing.
        tab->findChild<QAction *>("editViewAction")->trigger();WOK(wizard.opened());QVERIFY(wizard.find<QListWidget>("wizardSteps")->isVisible());QCOMPARE(wizard.window->steps(),steps);
        for(int i=0;i<6;++i){wizard.step(i);QTest::qWait(30);}QCOMPARE(wizard.window->sql(),sql);QCOMPARE(wizard.window->steps(),steps);QVERIFY(!wizard.find<QPushButton>("wizardUndo")->isEnabled());WOK(wizard.close(false));
    }

    void aGuessIsCalledAGuessAndUsedOnlyWhenChosen() {
        Bench bench;OK(bench.start(false));OK(bench.prepare({cellsEdit({{"CustomerId","Total"},{"1","5"},{"2","7"},{"1","9"}}),cellsEdit({{"Id","Region"},{"1","West"},{"2","East"}},1,8),{{"action","source_save"},{"name","Orders"},{"reference","Sheet1!A1:B4"}},{{"action","source_save"},{"name","Customers"},{"reference","Sheet1!H1:I3"}}}));
        Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Orders"));WOK(wizard.settled());WOK(wizard.data("Customers"));
        QTRY_VERIFY_WITH_TIMEOUT(wizard.at<QPushButton>("useSuggestion"),Wait);
        QCOMPARE(wizard.text("wizardSuggestion"),QString("Guess: Orders.CustomerId = Customers.Id. CustomerId in Orders seems to name a row of Customers, where all values of Id are different. 3 of the first 3 values of CustomerId are in Id."));
        QCOMPARE(wizard.at<QPushButton>("useSuggestion")->accessibleName(),QString("Use the guess Orders.CustomerId = Customers.Id"));
        auto *label=wizard.at<QLabel>("wizardSuggestion");QVERIFY2(label && label->accessibleName().startsWith("Guess: "),"The label has no name for a screen reader");
        QVERIFY(!wizard.window->sql().contains("JOIN"));
        WOK(wizard.press("useSuggestion"));WOK(wizard.settled());QVERIFY2(wizard.window->sql().contains("JOIN Customers ON Orders.CustomerId = Customers.Id"),qPrintable(wizard.window->sql()));QCOMPARE(wizard.rows().size(),4);QVERIFY(wizard.text("wizardSuggestion").isEmpty());WOK(wizard.close(true));
    }

    void withoutTimeToCompareTheWizardSaysSo() {
        // Time for the columns with the same name, or for nothing. Neither looks as if nothing belonged together.
        for(const bool some:{true,false}) {
            Bench bench;OK(bench.changed(QString("import datahorizon.view_joins as joins\nrun=joins.run\ndef hurried(plan,ask):\n    left=[%1]\n    def asked(sql):\n        left[0]-=1\n        if left[0]<0: raise engine.EngineError('TIMEOUT','',409)\n        return ask(sql)\n    return run(plan,asked) if plan['kind']=='join_suggestions' else run(plan,ask)\njoins.run=hurried\n").arg(int(some))));
            OK(bench.start(false));OK(bench.prepare({cellsEdit({{"CustomerId",some?"Region":"Total"},{"1","West"},{"2","East"}}),cellsEdit({{"Id","Region"},{"1","West"},{"2","East"}},1,8),{{"action","source_save"},{"name","Orders"},{"reference","Sheet1!A1:B3"}},{{"action","source_save"},{"name","Customers"},{"reference","Sheet1!H1:I3"}}}));
            Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Orders"));WOK(wizard.settled());WOK(wizard.data("Customers"));
            QTRY_VERIFY2_WITH_TIMEOUT(wizard.text("wizardSuggestionNote").startsWith("DataHorizon had no time to compare all columns."),qPrintable(wizard.text("wizardSuggestionNote")),Wait);QVERIFY(wizard.text("wizardSuggestionNote").endsWith("choose them yourself.",Qt::CaseInsensitive));
            QCOMPARE(wizard.at<QPushButton>("useSuggestion")!=nullptr,some);if(some)QVERIFY(wizard.text("wizardSuggestion").startsWith("Suggestion: Orders.Region = Customers.Region"));WOK(wizard.close(true));
        }
    }

    void aCopyThatTakesTooLongIsTheReasonThatIsShown() {
        Bench bench;OK(bench.changed("import datahorizon.query_jobs as jobs\njobs.copy_limit=lambda size: -1\n"));OK(bench.start(false));
        OK(bench.prepare({cellsEdit({{"CustomerId","Total"},{"1","5"}}),cellsEdit({{"Id","Region"},{"1","West"}},1,8),{{"action","source_save"},{"name","Orders"},{"reference","Sheet1!A1:B2"}},{{"action","source_save"},{"name","Customers"},{"reference","Sheet1!H1:I2"}}}));
        Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Orders"));
        QTRY_VERIFY2_WITH_TIMEOUT(wizard.text("wizardPreviewStatus").startsWith("The rows could not be read: Copying the workbook ("),qPrintable(wizard.text("wizardPreviewStatus")),Wait);
        WOK(wizard.data("Customers"));const QString start="DataHorizon could not look for columns that belong together. Copying the workbook (";
        QTRY_VERIFY2_WITH_TIMEOUT(wizard.text("wizardSuggestionNote").startsWith(start),qPrintable(wizard.text("wizardSuggestionNote")),Wait);QVERIFY(wizard.text("wizardSuggestionNote").endsWith("less busy. Choose them yourself."));WOK(wizard.close(true));
    }

    void everythingThatFitsIsShownAndKept_data() {
        QTest::addColumn<QString>("sql");
        QTest::newRow("filters")<<"SELECT Code\nFROM Sales\nWHERE (Region = 'West' OR Region IS NULL) AND NOT (Qty IN (1, 2) OR Note LIKE 'a%b') AND Qty BETWEEN 1 AND 9 AND Total > Qty * 2 AND Region NOT IN ('A, B', '5', 5) AND Note NOT LIKE '%x%'";
        QTest::newRow("groups")<<"SELECT Region, count(DISTINCT Code) AS n, sum(Total) AS \"Sum of Total\", sum(DISTINCT Qty) AS d, max(Qty) - min(Qty) AS spread\nFROM Sales\nGROUP BY Region, Qty > 2\nHAVING sum(Total) > 3 AND count(*) >= 1\nORDER BY n DESC, max(Total) NULLS LAST\nLIMIT 7";
        QTest::newRow("same data twice")<<"SELECT DISTINCT a.Code, b.Region AS other\nFROM Sales a\nLEFT JOIN Sales b ON b.Code = a.Code AND a.Qty = b.Qty\nJOIN People p ON b.Code = p.Code\nORDER BY a._row DESC";
        QTest::newRow("expression filter")<<"SELECT Code, 'x' AS mark, 5 AS five\nFROM Sales\nWHERE Region GLOB 'W*' AND Note = ''";
    }
    void everythingThatFitsIsShownAndKept() {
        QFETCH(QString,sql);Bench bench;OK(bench.start());const auto canonical=bench.request("/views/steps",{{"expected_state",bench.info()["state"]},{"sql",sql}});QVERIFY2(canonical["fits"].toBool(),qPrintable(QJsonDocument(canonical).toJson()));
        const auto written=canonical["sql"].toString();OK(bench.view("Mine",written));Wizard wizard{bench};open(bench,wizard,"Mine");WOK(wizard.settled());
        for(int i=0;i<6;++i){wizard.step(i);QTest::qWait(20);}QCOMPARE(wizard.window->sql(),written);
        // A change on one page writes every other part again just as it was. Undo and doing it twice lead back to the same text.
        wizard.step(5);auto *some=wizard.at<QCheckBox>("wizardLimited");const bool limited=some->isChecked();some->click();WOK(wizard.settled());QVERIFY(wizard.window->sql()!=written);
        WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),written);QCOMPARE(wizard.at<QCheckBox>("wizardLimited")->isChecked(),limited);
        // Every page reads its own widgets again and finds the same steps.
        wizard.step(3);if(auto *test=wizard.at<QComboBox>("conditionTest")){emit test->activated(test->currentIndex());WOK(wizard.settled());QCOMPARE(wizard.window->sql(),written);}
        wizard.step(4);if(auto *test=wizard.at<QComboBox>("conditionTest")){emit test->activated(test->currentIndex());WOK(wizard.settled());QCOMPARE(wizard.window->sql(),written);}
        wizard.step(5);if(auto *empty=wizard.at<QComboBox>("wizardSortEmpty")){emit empty->activated(empty->currentIndex());WOK(wizard.settled());QCOMPARE(wizard.window->sql(),written);}
        wizard.step(2);auto *distinct=wizard.at<QCheckBox>("wizardDistinct");distinct->click();distinct->click();WOK(wizard.settled());QCOMPARE(wizard.window->sql(),written);
        WOK(wizard.close(true));QCOMPARE(bench.sql("Mine"),written);
    }

    void sqlThatDoesNotFitIsNeverChanged() {
        Bench bench;OK(bench.start());const QString text="SELECT Region,\n  rank() OVER (ORDER BY Total) AS r  -- place\r\n\tFROM Sales UNION SELECT 'a\u00a0b', 1";
        OK(bench.view("Odd",text));const auto stored=bench.sql("Odd");QVERIFY(stored.contains(QChar(0xa0)) && stored.contains("\r\n"));
        // It opens as SQL, and says in words what the steps cannot show, with the places in the text.
        Wizard wizard{bench};open(bench,wizard,"Odd");WOK(wizard.settled());QVERIFY(!wizard.editor()->isReadOnly());QCOMPARE(wizard.window->sql(),stored);
        QVERIFY2(wizard.text("wizardNotice").contains("window functions such as rank() OVER") && wizard.text("wizardNotice").contains("UNION combines two"),qPrintable(wizard.text("wizardNotice")));
        const auto marks=wizard.editor()->extraSelections();QCOMPARE(marks.size(),2);QVERIFY(marks[0].cursor.selectedText().startsWith("rank() OVER"));QCOMPARE(marks[1].cursor.selectedText(),QString("UNION"));
        QCOMPARE(wizard.rows()[0],(QStringList{"Region","r"}));  // The rows are there all the same.
        // Going to the wizard and back changes no byte. The steps are not offered.
        wizard.sqlMode(false);QTest::qWait(200);QVERIFY(!wizard.find<QListWidget>("wizardSteps")->isVisible());QVERIFY(wizard.editor()->isReadOnly());wizard.sqlMode(true);QCOMPARE(wizard.window->sql(),stored);
        WOK(wizard.close(false));QCOMPARE(bench.sql("Odd"),stored);
        // Build on this result: the saved view stays, and the wizard starts with it.
        open(bench,wizard,"Odd");WOK(wizard.settled());WOK(wizard.press("wizardBuild"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),QString("SELECT Region, r\nFROM Odd"));QVERIFY(wizard.text("wizardStatus").contains("a new view that reads Odd"));QCOMPARE(wizard.window->windowTitle(),QString("New view"));
        WOK(wizard.save("OnOdd"));QCOMPARE(bench.sql("Odd"),stored);QCOMPARE(bench.sql("OnOdd"),QString("SELECT Region, r\nFROM Odd"));
    }
    void aResultThatIsNotSavedYetIsSavedBeforeAViewBuildsOnIt() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));wizard.sqlMode(true);
        const QString text="SELECT Region, rank() OVER (ORDER BY Total) AS r FROM Sales";QTest::keyClicks(wizard.editor(),text);WOK(wizard.settled());QCOMPARE(wizard.window->sql(),text);
        const auto before=bench.ready->count();{Steps steps({[&](QWidget *modal){auto *name=modal->findChild<QLineEdit *>("viewName");if(!name)return false;if(name->text()!="Ranked"){name->setText("Ranked");return false;}auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");
            if(!confirm->isEnabled())return false;[&]{QVERIFY(modal->findChild<QLabel *>("saveViewNote")->text().contains("This view stays in the workbook"));}();confirm->click();return true;}});
            WOK(wizard.press("wizardBuild"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        OK(bench.committed(before));WOK(wizard.settled());QCOMPARE(bench.sql("Ranked"),text);QCOMPARE(wizard.window->sql(),QString("SELECT Region, r\nFROM Ranked"));QVERIFY(wizard.find<QListWidget>("wizardSteps")->isVisible());
        wizard.step(2);QCOMPARE(wizard.at<QTreeWidget>("wizardColumns")->topLevelItemCount(),2);WOK(wizard.close(false));
    }

    void commentsAreOnlyLostWhenTheUserAgrees() {
        // The view has a comment. Nobody is asked for looking at it.
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"ByRegion");WOK(wizard.settled());QCOMPARE(wizard.window->sql(),ByRegion);QVERIFY(wizard.find<QListWidget>("wizardSteps")->isVisible());
        QVERIFY(wizard.text("wizardSqlHint").contains("stays like this until you change a step"));wizard.step(5);
        {Steps steps({[](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box || box->objectName()!="wizardRewrite" || !box->text().contains("comments"))return false;box->button(QMessageBox::Cancel)->click();return true;}});WOK(wizard.press("wizardAddSort"));QVERIFY(steps.finished());}
        QTest::qWait(100);QCOMPARE(wizard.window->sql(),ByRegion);QVERIFY(!wizard.at<QComboBox>("wizardSortBy"));QVERIFY(wizard.window->current());
        {Steps steps({press("wizardRewrite","confirmRewrite")});WOK(wizard.press("wizardAddSort"));QVERIFY(steps.finished());}WOK(wizard.settled());QVERIFY(!wizard.window->sql().contains("--"));QVERIFY(wizard.window->sql().contains("ORDER BY Region"));
        // Undo brings back the text as it was written, and the next change asks again.
        WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),ByRegion);QCOMPARE(wizard.editor()->toPlainText(),ByRegion);WOK(wizard.close(false));
    }

    void theSqlAndTheStepsFollowEachOther() {
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());wizard.sqlMode(true);const auto opened=wizard.window->sql();
        wizard.editor()->setPlainText("SELECT 1");QTest::qWait(100);WOK(wizard.press("wizardUndo"));QCOMPARE(wizard.editor()->toPlainText(),opened);QCOMPARE(wizard.window->sql(),opened);
        wizard.editor()->setPlainText("SELECT Code FROM Sales WHERE Qty > 2");WOK(wizard.settled());wizard.sqlMode(false);wizard.step(3);QCOMPARE(wizard.at<QComboBox>("conditionTest")->currentText(),QString("is greater than"));QCOMPARE(wizard.at<QLineEdit>("valueText")->text(),QString("2"));
        Wizard::type(wizard.at<QLineEdit>("valueText"),"3");WOK(wizard.settled());QCOMPARE(wizard.window->sql(),QString("SELECT Code\nFROM Sales\nWHERE Qty > 3"));
        // SQL that is not finished says so. The rows are marked as old, and the way back to the steps is open when it works again.
        wizard.sqlMode(true);wizard.editor()->setPlainText("SELECT Codex FROM Sales");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardNotice").contains("does not work yet: There is no column Codex"),Wait);QVERIFY(wizard.grey());QVERIFY(!wizard.window->current());QCOMPARE(wizard.editor()->extraSelections().size(),1);
        WOK(wizard.press("wizardSave"));QVERIFY(wizard.text("wizardStatus").contains("cannot be saved yet"));
        wizard.editor()->setPlainText("SELECT Code FROM Sales");WOK(wizard.settled());QVERIFY(!wizard.grey());
        // Undo brings typed text back too.
        QTest::qWait(1600);wizard.editor()->setPlainText("SELECT Region FROM Sales");WOK(wizard.settled());WOK(wizard.press("wizardUndo"));QCOMPARE(wizard.editor()->toPlainText(),QString("SELECT Code FROM Sales"));WOK(wizard.settled());WOK(wizard.save("Lines"));QCOMPARE(bench.sql("Lines"),QString("SELECT Code FROM Sales"));
    }

    void typedSqlIsNotLostWhenTheWizardCloses() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));wizard.sqlMode(true);QTest::keyClicks(wizard.editor(),"SELECT 1");
        {Steps steps({[](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box || box->objectName()!="discardWizard")return false;box->reject();return true;}});WOK(wizard.press("wizardCancel"));QVERIFY(steps.finished());}
        QVERIFY(wizard.window->isVisible());QCOMPARE(wizard.window->sql(),QString("SELECT 1"));WOK(wizard.close(true));
    }
    void withoutAnySqlTheStepsStartAgain() {
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());wizard.sqlMode(true);wizard.editor()->clear();QTRY_COMPARE(wizard.text("wizardPreviewStatus"),QString("Write a SELECT to see its rows here. The grey rows below are from before the last change."));
        WOK(wizard.press("wizardSave"));QVERIFY(!qobject_cast<SaveViewDialog *>(QApplication::activeModalWidget()));QVERIFY(!wizard.text("wizardStatus").isEmpty());
        wizard.sqlMode(false);wizard.step(0);WOK(wizard.data("People"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),QString("SELECT Code, Name\nFROM People"));WOK(wizard.close(true));
    }
    void aNameNeverChangesWhichRowsAreShown() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","table_create"},{"name","Flags"},{"columns",QJsonArray{QJsonObject{{"name","Id"},{"type","integer"}},QJsonObject{{"name","True"}}}}}));OK(bench.edit({{"action","table_insert"},{"table","Flags"},{"rows",QJsonArray{QJsonObject{{"Id",1},{"True","yes"}}}}}));OK(bench.view("Top","SELECT Code, Qty\nFROM Sales\nORDER BY Qty DESC\nLIMIT 1"));
        Wizard wizard{bench};open(bench,wizard,"Top");WOK(wizard.settled());wizard.step(2);WOK(wizard.press("wizardAddColumn"));Wizard::type(wizard.at<QLineEdit>("valueText"),"10 - Qty");WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Code","Qty","Column3"},{"c1","4","6"}}));
        // The service answers in the middle of the word, where two columns have the same name.
        QTest::qWait(1600);auto *name=wizard.at<QLineEdit>("wizardColumnName");Wizard::type(name,"Qty");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardColumnProblem").contains("Two columns are named Qty"),Wait);QTest::keyClicks(name," left");WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Code","Qty","Qty left"},{"c1","4","6"}}));QVERIFY(wizard.window->sql().endsWith("ORDER BY Qty DESC\nLIMIT 1"));
        WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Code","Qty","Column3"},{"c1","4","6"}}));
        // A name that DataHorizon made does not stay with another value.
        WOK(wizard.value("wizardColumnValue","Region"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Code","Qty","Region"},{"c1","4","West"}}));WOK(wizard.close(true));
        // A table with a column that no view can have, as the first data
        bench.toSheet();bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Flags"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Id","True2"},{"1","yes"}}));WOK(wizard.close(false));
    }
    void aProblemOfATotalStandsBesideIt() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());wizard.step(4);
        WOK(wizard.press("wizardAddTotal"));WOK(wizard.value("wizardTotal","Calculation…"));auto *formula=wizard.at<QLineEdit>("valueText");QVERIFY(formula && formula->hasFocus());
        // The list of columns can be read again while someone types.
        OK(bench.elsewhere({{"action","source_save"},{"name","More"},{"reference","Sheet1!A1:B4"}}));QTest::keyClicks(formula,"Qty * Pric");QTRY_VERIFY_WITH_TIMEOUT(!wizard.find<QTreeWidget>("wizardNames")->findItems("More",Qt::MatchExactly).isEmpty(),Wait);QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardLineProblem"),QString("There is no column Pric."),Wait);QVERIFY(formula->hasFocus());QCOMPARE(formula->text(),QString("Qty * Pric"));QCOMPARE(wizard.at<QComboBox>("valueSource")->currentText(),QString("Calculation…"));
        for(int i=0;i<4;++i)QTest::keyClick(formula,Qt::Key_Backspace);QTest::keyClicks(formula,"2");WOK(wizard.settled());QCOMPARE(wizard.text("wizardLineProblem"),QString());QCOMPARE(wizard.rows(),(Rows{{"Sum"},{"18"}}));
        // Another way to summarize gives the column another name, unless the user chose one.
        WOK(Wizard::pick(wizard.at<QComboBox>("valueTotal"),"Largest"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Largest"},{"8"}}));Wizard::type(wizard.at<QLineEdit>("wizardTotalName"),"Top");WOK(wizard.settled());WOK(Wizard::pick(wizard.at<QComboBox>("valueTotal"),"Smallest"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"Top"},{"4"}}));
        // A calculation that is a column for a moment does not take the field away from the user.
        WOK(wizard.value("wizardTotal","Calculation…"));formula=wizard.at<QLineEdit>("valueText");QTest::keyClicks(formula,"Total");WOK(wizard.settled());QVERIFY(formula->isVisible() && formula->hasFocus());QTest::keyClicks(formula," * 2");WOK(wizard.settled());QVERIFY2(wizard.window->sql().contains("min(Total * 2)"),qPrintable(wizard.window->sql()));
        // Without the last total, the view shows every column again.
        WOK(wizard.press("wizardRemoveTotal"));WOK(wizard.settled());QCOMPARE(wizard.rows()[0].size(),5);
        wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(Wizard::pick(wizard.at<QComboBox>("wizardSortBy"),"Something else…"));WOK(wizard.value("wizardSortValue","Calculation…"));formula=wizard.at<QLineEdit>("valueText");QVERIFY(formula && formula->hasFocus());
        QTest::keyClicks(formula,"Qty");WOK(wizard.settled());QVERIFY(formula->isVisible() && formula->hasFocus());QTest::keyClicks(formula," * -1");WOK(wizard.settled());QVERIFY2(wizard.window->sql().endsWith("ORDER BY Qty * -1"),qPrintable(wizard.window->sql()));WOK(wizard.close(true));
    }
    void aJoinThatRepeatsRowsSaysSoWhereItMatters() {
        Bench bench;OK(bench.start(false));OK(bench.prepare({cellsEdit(Sales),cellsEdit(Staff,1,8),{{"action","source_save"},{"name","Sales"},{"reference","Sheet1!A1:E4"}},{{"action","source_save"},{"name","Staff"},{"reference","Sheet1!H1:I4"}}}));
        Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());WOK(wizard.data("Staff"));
        WOK(Wizard::pick(wizard.at<QComboBox>("joinLeft"),"Code (Sales)"));WOK(Wizard::pick(wizard.at<QComboBox>("joinRight"),"Code (Staff)"));WOK(wizard.settled());
        const QString warning="1 value of Code appears more than once in Staff. 2 rows of Sales match more than one row there, so totals can count them more than once.";
        QCOMPARE(wizard.text("wizardJoinWarning"),warning);QVERIFY(wizard.rail(1).endsWith("needs attention"));
        wizard.step(4);QVERIFY(wizard.text("wizardRepeats").isEmpty());WOK(wizard.press("wizardAddTotal"));WOK(wizard.value("wizardTotal","Total (Sales)"));WOK(wizard.settled());QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardRepeats"),warning,Wait);
        wizard.step(2);QCOMPARE(wizard.text("wizardRepeats"),warning);
        // The warning belongs to these columns. For others it is looked up again.
        wizard.step(1);WOK(Wizard::pick(wizard.at<QComboBox>("joinRight"),"Name (Staff)"));QCOMPARE(wizard.text("wizardJoinWarning"),QString());WOK(wizard.settled());QVERIFY(!wizard.text("wizardJoinWarning").contains("more than once"));WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QCOMPARE(wizard.text("wizardJoinWarning"),warning);
        // The largest value stays the same when a row comes twice.
        wizard.step(4);WOK(Wizard::pick(wizard.at<QComboBox>("valueTotal"),"Largest"));WOK(wizard.settled());QCOMPARE(wizard.text("wizardRepeats"),QString());wizard.step(1);QCOMPARE(wizard.text("wizardJoinWarning"),warning.section(", so totals",0,0)+'.');WOK(wizard.press("wizardUndo"));WOK(wizard.settled());
        // All rows of the left side stay with the other choice.
        wizard.step(1);wizard.at<QRadioButton>("joinKeep_all_left")->click();WOK(wizard.settled());QVERIFY(wizard.window->sql().contains("LEFT JOIN Staff"));
        // A total inside a calculation counts too, and stays when the last group goes.
        wizard.sqlMode(true);wizard.editor()->setPlainText("SELECT Region, round(sum(Total), 2) AS T FROM Sales JOIN Staff USING (Code) GROUP BY Region");WOK(wizard.settled());wizard.sqlMode(false);
        wizard.step(2);QCOMPARE(wizard.text("wizardRepeats"),warning);wizard.step(4);QCOMPARE(wizard.text("wizardRepeats"),warning);WOK(wizard.press("wizardRemoveGroup"));WOK(wizard.settled());QCOMPARE(wizard.rows(),(Rows{{"T"},{"75"}}));QCOMPARE(wizard.text("wizardRepeats"),warning);
        // The rows have the names that the view will have.
        wizard.sqlMode(true);wizard.editor()->setPlainText("SELECT * FROM Sales JOIN Staff ON Sales.Code = Staff.Code");WOK(wizard.settled());QCOMPARE(wizard.rows()[0],(QStringList{"_row","Code","Region","Qty","Total","Note","_errors","_row2","Code2","Name","_errors2"}));WOK(wizard.close(true));
    }
    void whatIsNotKnownAboutAJoinIsNotCalledFine() {
        Bench bench;OK(bench.changed("import datahorizon.view_joins as joins\njoins.CHECK_SECONDS=0\n"));OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Joined");WOK(wizard.settled());
        wizard.step(1);QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardJoinWarning").contains("know"),Wait);QVERIFY2(wizard.rail(1).endsWith("needs attention"),qPrintable(wizard.rail(1)));wizard.step(4);QVERIFY(!wizard.text("wizardRepeats").isEmpty());
    }

    void unfinishedPartsSayWhatIsMissing() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());const auto start=wizard.window->sql();
        // A condition without a value is left out. The rows stay right, and saving leads to it.
        wizard.step(3);WOK(wizard.press("addCondition"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),start);QVERIFY(wizard.text("wizardPreviewStatus").contains("Parts that are not finished are left out"));QVERIFY(wizard.rail(3).endsWith("needs attention"));
        wizard.step(0);WOK(wizard.press("wizardSave"));QCOMPARE(wizard.step(),3);QCOMPARE(wizard.text("wizardStatus"),QString("The step Filter is not finished: Choose a column."));QVERIFY(!qobject_cast<SaveViewDialog *>(QApplication::activeModalWidget()));
        WOK(wizard.press("removeCondition"));WOK(wizard.settled());
        // A calculation that is typed: each stop says what is wrong at the field, and the focus stays in it.
        wizard.step(2);WOK(wizard.press("wizardAddColumn"));auto *formula=wizard.at<QLineEdit>("valueText");QVERIFY(formula && formula->hasFocus());QVERIFY(wizard.text("wizardColumnProblem").contains("Write a calculation"));
        QTest::keyClicks(formula,"Qty * ");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardColumnProblem").contains("A value expected"),Wait);QVERIFY(formula->hasFocus());QVERIFY(wizard.grey());QVERIFY(wizard.text("wizardPreviewStatus").contains("grey rows below are from before the last change"));
        QTest::keyClicks(formula,"Totl");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardColumnProblem").contains("There is no column Totl"),Wait);
        for(int i=0;i<4;++i)QTest::keyClick(formula,Qt::Key_Backspace);QTest::keyClicks(formula,"Total");WOK(wizard.settled());QVERIFY(formula->hasFocus());QCOMPARE(formula->text(),QString("Qty * Total"));QVERIFY(wizard.text("wizardColumnProblem").isEmpty());
        auto *name=wizard.at<QLineEdit>("wizardColumnName");Wizard::type(name,"Product");WOK(wizard.settled());QCOMPARE(wizard.rows()[0].last(),QString("Product"));QCOMPARE(wizard.rows()[1].last(),QString("20"));
        // A column that people sort by keeps its place in the order when it gets another name, and when it is not shown any more.
        wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(Wizard::pick(wizard.at<QComboBox>("wizardSortBy"),"Product"));WOK(wizard.settled());wizard.step(2);wizard.at<QTreeWidget>("wizardColumns")->setCurrentItem(wizard.at<QTreeWidget>("wizardColumns")->topLevelItem(5));
        Wizard::type(wizard.at<QLineEdit>("wizardColumnName"),"P2");WOK(wizard.settled());QVERIFY(wizard.window->sql().endsWith("ORDER BY P2"));
        wizard.at<QTreeWidget>("wizardColumns")->topLevelItem(5)->setCheckState(0,Qt::Unchecked);QTRY_VERIFY(!wizard.window->current());WOK(wizard.settled());QVERIFY2(wizard.window->sql().endsWith("ORDER BY Qty * Total"),qPrintable(wizard.window->sql()));
        WOK(wizard.press("wizardNoColumns"));QVERIFY(wizard.text("wizardColumnProblem").contains("Tick at least one column"));WOK(wizard.press("wizardAllColumns"));WOK(wizard.settled());QCOMPARE(wizard.rows()[0].size(),5);
        WOK(wizard.close(true));
    }
    void fixedValuesMeanWhatWasTyped() {
        for(const auto &[typed,json]:{std::pair{QString("5"),QJsonObject{{"number","5"}}},std::pair{QString("'5"),QJsonObject{{"text","5"}}},std::pair{QString("-1.5e3"),QJsonObject{{"number","-1.5e3"}}},std::pair{QString("West"),QJsonObject{{"text","West"}}},
            std::pair{QString("2026-12-31"),QJsonObject{{"text","2026-12-31"}}},std::pair{QString("''x"),QJsonObject{{"text","'x"}}},std::pair{QString("'"),QJsonObject{{"text",""}}}}){QCOMPARE(WizardSteps::constant(typed),json);QCOMPARE(WizardSteps::typed(json),typed);}
        const QJsonArray values{QJsonObject{{"text","A, B"}},QJsonObject{{"number","5"}},QJsonObject{{"text","5"}},QJsonObject{{"text"," x "}},QJsonObject{{"text","say \"hi\""}},QJsonObject{{"text",""}}};
        QCOMPARE(WizardSteps::constants(WizardSteps::typed(values)),values);QCOMPARE(WizardSteps::constants("West, 3,, \"a,b\" "),(QJsonArray{QJsonObject{{"text","West"}},QJsonObject{{"number","3"}},QJsonObject{{"text","a,b"}}}));
        QVERIFY(WizardSteps::constant("  ").contains("constant"));
    }

    void rowsOfAnOlderQueryNeverPassForThePresentOnes() {
        Bench bench;OK(bench.slow());OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());QCOMPARE(wizard.rows().size(),4);
        // The answer with the rows of the first change comes after the second change.
        wizard.step(5);bench.hold("'status': 'completed'");wizard.at<QCheckBox>("wizardLimited")->click();Wizard::type(wizard.at<QLineEdit>("wizardLimit"),"1");QTest::qWait(900);
        QVERIFY(!wizard.window->current());QVERIFY(wizard.grey());QVERIFY(wizard.text("wizardPreviewStatus").contains("Reading the first rows"));
        Wizard::type(wizard.at<QLineEdit>("wizardLimit"),"2");QTest::qWait(150);bench.letGo();
        bool wrong=false;QTimer look;connect(&look,&QTimer::timeout,this,[&]{if(wizard.window->current() && wizard.grid()->model()->rowCount()!=2)wrong=true;});look.start(1);
        WOK(wizard.settled());QCOMPARE(wizard.rows().size(),3);QTest::qWait(400);QVERIFY(!wrong);look.stop();QCOMPARE(wizard.rows().size(),3);
        // An answer about the steps of an earlier change does not replace the newer text either.
        bench.hold("LIMIT 1'");Wizard::type(wizard.at<QLineEdit>("wizardLimit"),"1");QTest::qWait(500);Wizard::type(wizard.at<QLineEdit>("wizardLimit"),"3");WOK(wizard.settled());QVERIFY(wizard.window->sql().endsWith("LIMIT 3"));OK(bench.release());QTest::qWait(300);QVERIFY(wizard.window->sql().endsWith("LIMIT 3"));
        WOK(wizard.close(true));
    }
    void aPreviewThatFailsSaysWhyAndCanBeRepeated() {
        Bench bench;const auto flag=bench.temp.filePath("broken");
        OK(bench.changed(QString("import os\nimport datahorizon.query_jobs as jobs\nresults=jobs.QueryJobs._results\ndef failing(self,entry,*a,**k):\n    if entry['kind']=='preview' and os.path.exists(r'%1'): raise engine.EngineError('QUERY_LIMIT','The rows need too much room')\n    return results(self,entry,*a,**k)\njobs.QueryJobs._results=failing\n").arg(flag)));
        OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());{QFile file(flag);QVERIFY(file.open(QIODevice::WriteOnly));}
        wizard.step(5);wizard.at<QCheckBox>("wizardLimited")->click();QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardPreviewStatus").contains("The rows could not be read: The rows need too much room."),Wait);QVERIFY(wizard.grey());QVERIFY(!wizard.window->current());
        QVERIFY(QFile::remove(flag));WOK(wizard.press("wizardAgain"));WOK(wizard.settled());QVERIFY(!wizard.grey());QVERIFY(!wizard.find<QPushButton>("wizardAgain")->isVisible());WOK(wizard.close(true));
    }
    void errorsInCellsAreCounted() {
        Bench bench;OK(bench.start());OK(bench.edit(cellsEdit({{"#N/A"}},4,3)));Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());QCOMPARE(wizard.text("wizardPreviewStatus"),QString("Preview: 3 rows. Cells with errors read as empty: Sales: 1."));
    }
    void theWizardCanCloseWhileTheServiceAnswers() {
        Bench bench;OK(bench.slow());OK(bench.start());
        for(const auto &held:{QString("'fits'"),QString("'status': 'running'"),QString("'status': 'completed'"),QString("'suggestions'")}) {
            Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));bench.hold(held);WOK(wizard.data("Sales"));WOK(wizard.data("People"));QTest::qWait(500);WOK(wizard.close(true));bench.letGo();QTest::qWait(400);
            QCOMPARE(bench.window->findChildren<ViewWizard *>().size(),0);OK(bench.settle());
        }
    }

    void anEditElsewhereKeepsWhatWasMade() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());wizard.step(3);WOK(wizard.press("addCondition"));WOK(wizard.value("conditionValue","Region"));
        // The rows change under the query. The next change finds that out by itself.
        OK(bench.elsewhere(cellsEdit({{"North"}},2,2)));Wizard::type(wizard.at<QLineEdit>("valueText"),"North");WOK(wizard.settled());QCOMPARE(wizard.rows().size(),2);QCOMPARE(wizard.rows()[1][1],QString("North"));
        // The source goes away. The steps stay, and say what they miss, until it is back.
        OK(bench.elsewhere({{"action","source_save"},{"source",bench.id("sources","Sales")},{"name","Orders"}}));wizard.step(2);wizard.at<QCheckBox>("wizardDistinct")->click();
        QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardStatus").contains("There is no table, source or view named Sales"),Wait);QVERIFY(!wizard.window->current());QVERIFY(wizard.rail(0).endsWith("needs attention"));wizard.step(0);QVERIFY(wizard.text("wizardDataProblem").contains("named Sales"));
        OK(bench.elsewhere({{"action","source_save"},{"source",bench.id("sources","Orders")},{"name","Sales"}}));wizard.step(2);wizard.at<QCheckBox>("wizardDistinct")->click();WOK(wizard.settled());wizard.step(3);QCOMPARE(wizard.at<QLineEdit>("valueText")->text(),QString("North"));
        // Saving after yet another edit works in one go.
        OK(bench.elsewhere(cellsEdit({{"9"}},20,20)));QTRY_VERIFY_WITH_TIMEOUT(wizard.window->current(),Wait);WOK(wizard.save("Northern"));QVERIFY(bench.sql("Northern").contains("Region = 'North'"));
    }
    void theEditsOfOthersAppearByThemselves() {
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());wizard.step(3);WOK(wizard.press("addCondition"));WOK(wizard.value("conditionValue","Qty"));WOK(Wizard::pick(wizard.at<QComboBox>("conditionTest"),"is at least"));
        auto *typed=wizard.at<QLineEdit>("valueText");Wizard::type(typed,"1");WOK(wizard.settled());auto *grid=wizard.grid();grid->setCurrentIndex(grid->model()->index(1,2));const QPersistentModelIndex current=grid->currentIndex();
        int jobs=0,looks=0;connect(bench.client()->findChild<QNetworkAccessManager *>(),&QNetworkAccessManager::finished,this,[&](QNetworkReply *reply){jobs+=reply->url().path().endsWith("/queries/jobs");looks+=reply->url().path().endsWith("/calculation/status");});
        // As long as nothing changes, the wizard only asks, and reads nothing.
        QTRY_VERIFY_WITH_TIMEOUT(looks>1,Wait);QCOMPARE(jobs,0);
        // The rows turn grey, and then they are there. Nothing disappears meanwhile, and nothing moves.
        bool grey=false;QStringList lost;const auto places=[&]{return QList<QRect>{grid->geometry(),typed->rect().translated(typed->mapTo(wizard.window,QPoint()))};};const auto before=places();
        QTimer look;connect(&look,&QTimer::timeout,this,[&]{grey=grey || wizard.grey();if(grid->model()->rowCount()!=3 || grid->model()->index(0,0).data().toString()==QChar(0x2026))lost.append("rows");if(QApplication::focusWidget()!=typed)lost.append("focus");if(const auto now=places();now!=before)lost.append(QDebug::toString(now)+wizard.text("wizardStatus")+wizard.text("wizardPreviewStatus"));});look.start(1);
        OK(bench.elsewhere(cellsEdit({{"9"}},2,3)));QTRY_COMPARE_WITH_TIMEOUT(wizard.rows()[1][2],QString("9"),Wait);WOK(wizard.settled());look.stop();QVERIFY(grey);QCOMPARE(lost.value(0),QString());QVERIFY(!wizard.grey());QCOMPARE(typed->text(),QString("1"));QCOMPARE(typed,QApplication::focusWidget());
        QVERIFY(current.isValid());QCOMPARE(grid->currentIndex(),QModelIndex(current));QVERIFY(grid->selectionModel()->isSelected(current));QCOMPARE(jobs,1);
        // Another number of rows leaves the others where they are.
        OK(bench.elsewhere(cellsEdit({{"0"}},4,3)));QTRY_COMPARE_WITH_TIMEOUT(wizard.rows().size(),3,Wait);WOK(wizard.settled());QVERIFY(current.isValid());QCOMPARE(grid->currentIndex(),QModelIndex(current));
        // Results that are never the same are no reason to read again.
        OK(bench.elsewhere(cellsEdit({{"=NOW()"}},3,5)));QTRY_VERIFY_WITH_TIMEOUT(!wizard.window->current(),Wait);WOK(wizard.settled());jobs=looks=0;QTRY_VERIFY_WITH_TIMEOUT(looks>1,Wait);QCOMPARE(jobs,0);
        // Someone who edits all the time does not make the wizard read all the time, and at the end it has the last value.
        QElapsedTimer time;time.start();int value=10;while(time.elapsed()<5000){OK(bench.elsewhere(cellsEdit({{QString::number(++value)}},2,3)));if(value==13)QTest::keyClicks(typed,"0");}QVERIFY(value>15);QVERIFY2(jobs<=5,qPrintable(QString::number(jobs)));
        QTRY_COMPARE_WITH_TIMEOUT(wizard.rows()[1][2],QString::number(value),Wait);WOK(wizard.settled());QCOMPARE(typed,QApplication::focusWidget());QCOMPARE(typed->text(),QString("10"));QVERIFY(wizard.window->sql().endsWith("Qty >= 10"));QCOMPARE(wizard.rows().size(),2);WOK(wizard.close(true));
    }
    void aDraftFromTheSqlEditorIsKept() {
        Bench bench;OK(bench.start());OK(bench.sqlPage());bench.command("Lines","editViewSqlAction");OK(bench.failure.isEmpty());auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");QTRY_VERIFY_WITH_TIMEOUT(sql->toPlainText().contains("Sales"),Wait);
        const auto stored=bench.sql("Lines");const QString mine="SELECT Code, Qty FROM Sales WHERE Qty > 2 -- mine",other="SELECT Code FROM Sales";const auto view=bench.id("views","Lines");
        sql->setPlainText(mine);Wizard wizard{bench};bench.window->findChild<QPushButton *>("openInWizard")->click();WOK(wizard.opened());QCOMPARE(wizard.window->sql(),mine);QCOMPARE(wizard.text("wizardStatus"),QString());
        const QString warning="The saved SQL of Lines changed after an edit elsewhere. What you made is kept. Saving it replaces the stored SQL.";const auto change=[&](const QString &text){return bench.elsewhere({{"action","view_save"},{"view",view},{"sql",text}});};
        OK(change(other));QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardStatus"),warning,Wait);QCOMPARE(wizard.window->sql(),mine);
        // It is no longer true when someone puts the old text back, and stays while it is true.
        OK(change(stored));QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardStatus"),QString(),Wait);QCOMPARE(wizard.window->sql(),mine);OK(change(other));QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardStatus"),warning,Wait);WOK(wizard.settled());
        wizard.sqlMode(true);wizard.editor()->appendPlainText("LIMIT 1");WOK(wizard.settled());QCOMPARE(wizard.text("wizardStatus"),warning);
        // The dialog says it too, also when the change comes while it is open.
        const auto note=[](QWidget *modal){auto *label=modal->findChild<QLabel *>("saveViewNote");return label && label->isVisible()?label->accessibleName():QString();};
        {Steps steps({[&](QWidget *modal){if(!note(modal).startsWith(warning))return false;[&]{OK(change(stored));}();return true;},[&](QWidget *modal){if(note(modal).startsWith(warning))return false;[&]{OK(change(other));}();return true;},[&](QWidget *modal){if(!note(modal).startsWith(warning))return false;static_cast<QDialog *>(modal)->reject();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),2*Wait);}
        WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),mine);QVERIFY(!wizard.find<QPushButton>("wizardUndo")->isEnabled());WOK(wizard.close(true));
    }
    void aSavedQueryThatChangedMeanwhileIsNotReplacedSilently() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","table_create"},{"name","Goals"},{"columns",QJsonArray{QJsonObject{{"name","Goal"},{"type","integer"}},QJsonObject{{"name","Year"}}}}}));QString query;
        const auto change=[&](const QString &text){
            QJsonObject request{{"name","All goals"},{"sql",text},{"parameters",QJsonArray()},{"defaults",QJsonObject()},{"expected_state",bench.info()["state"]}};if(!query.isEmpty())request["query"]=query;const auto reviewed=bench.request("/queries/preview",request);
            auto definition=reviewed["source_request"].toObject();definition["action"]="query_save";definition["review_digest"]=reviewed["review_digest"];return bench.elsewhere(definition);};
        OK(change("SELECT Goal FROM Goals"));bench.trigger("refreshStoredDataAction");OK(bench.sqlPage());query=bench.catalog()["queries"].toArray()[0].toObject()["id"].toString();bench.queries()->loadSavedQuery(query);auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");QTRY_COMPARE_WITH_TIMEOUT(sql->toPlainText(),QString("SELECT Goal FROM Goals"),Wait);
        Wizard wizard{bench};bench.window->findChild<QPushButton *>("openInWizard")->click();WOK(wizard.opened());
        // Without changes of the user, the wizard shows the new query.
        OK(change("SELECT Year, Goal FROM Goals"));QTRY_COMPARE_WITH_TIMEOUT(wizard.window->sql(),QString("SELECT Year, Goal FROM Goals"),Wait);WOK(wizard.settled());QCOMPARE(wizard.text("wizardStatus"),QString());
        wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(wizard.settled());const auto mine=wizard.window->sql();
        OK(change("SELECT Goal FROM Goals WHERE Goal > 5"));const QString warning="The saved query All goals changed after an edit elsewhere. What you made is kept. A view that replaces the query replaces that change too.";QTRY_COMPARE_WITH_TIMEOUT(wizard.text("wizardStatus"),warning,Wait);QCOMPARE(wizard.window->sql(),mine);
        // A dialog that knows an older query cannot replace it. It says so, or asks its owner to read the query again.
        ViewDraft old;old.name="Old";old.sql=mine;old.query=query;old.queryName="All goals";old.queryDigest=QString(64,'0');SaveViewDialog dialog(bench.client(),bench.base(),bench.info()["state"].toString(),old);dialog.findChild<QCheckBox *>("convertSavedQuery")->setChecked(true);
        auto *said=dialog.findChild<QLabel *>("saveViewResult");QTRY_VERIFY_WITH_TIMEOUT(said->accessibleName().contains("The saved query All goals has changed"),Wait);QVERIFY(!dialog.findChild<QPushButton *>("confirmSaveView")->isEnabled());
        QSignalSpy stale(&dialog,&SaveViewDialog::stale);dialog.rebind(bench.base(),bench.info()["state"].toString(),old);QTRY_COMPARE_WITH_TIMEOUT(stale.count(),1,Wait);QCOMPARE(dialog.operation()["definition_digest"].toString(),old.queryDigest);
        // The user has seen the change, so the view can replace the query. It gets the text of the user.
        WOK(wizard.settled());{Steps steps({[&](QWidget *modal){auto *note=modal->findChild<QLabel *>("saveViewNote");auto *convert=modal->findChild<QCheckBox *>("convertSavedQuery");if(!convert || !note->accessibleName().startsWith(warning))return false;modal->findChild<QLineEdit *>("viewName")->setText("Kept");convert->setChecked(true);[&]{OK(change("SELECT Goal FROM Goals WHERE Goal > 7"));}();return true;},
            [&](QWidget *modal){auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!confirm->isEnabled() || bench.window->model()->state()!=bench.info()["state"].toString())return false;confirm->click();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),2*Wait);}
        QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChildren<ViewWizard *>().isEmpty(),Wait);OK(bench.settle());QVERIFY(bench.catalog()["queries"].toArray().isEmpty());QCOMPARE(bench.sql("Kept"),mine);
    }
    void aViewThatChangedOrWentAwayMeanwhileIsNotOverwrittenSilently() {
        Bench bench;OK(bench.start());const auto view=bench.id("views","Lines");Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());
        // Without changes of the user, the wizard shows the new text.
        OK(bench.elsewhere({{"action","view_save"},{"view",view},{"sql","SELECT Code, Qty\nFROM Sales"}}));bench.trigger("refreshStoredDataAction");QTRY_COMPARE_WITH_TIMEOUT(wizard.window->sql(),QString("SELECT Code, Qty\nFROM Sales"),Wait);WOK(wizard.settled());QVERIFY(wizard.text("wizardStatus").isEmpty());
        wizard.step(5);wizard.at<QCheckBox>("wizardLimited")->click();WOK(wizard.settled());const auto mine=wizard.window->sql();
        OK(bench.elsewhere({{"action","view_save"},{"view",view},{"sql","SELECT Code\nFROM Sales"}}));bench.trigger("refreshStoredDataAction");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardStatus").contains("The saved SQL of Lines changed after an edit elsewhere"),Wait);QCOMPARE(wizard.window->sql(),mine);
        OK(bench.elsewhere({{"action","view_delete"},{"view",view}}));bench.trigger("refreshStoredDataAction");QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardStatus").contains("The view Lines was deleted"),Wait);QCOMPARE(wizard.window->windowTitle(),QString("New view"));QCOMPARE(wizard.window->sql(),mine);
        WOK(wizard.settled());WOK(wizard.save("Again"));QCOMPARE(bench.sql("Again"),mine);
    }
    void aStoppedServiceLosesNothing() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(wizard.settled());
        auto *service=bench.window->findChild<QProcess *>();QVERIFY(service);service->kill();QTRY_VERIFY_WITH_TIMEOUT(wizard.text("wizardStatus").contains("The service stopped. What you made is still here"),Wait);QVERIFY(!wizard.find<QPushButton>("wizardSave")->isEnabled());QVERIFY(wizard.grey());
        // The user can go on, and the change is used after the restart.
        WOK(Wizard::pick(wizard.at<QComboBox>("wizardSortBy"),"Qty"));const auto before=bench.ready->count();WOK(wizard.press("wizardRestart"));QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>before,2*Wait);WOK(wizard.settled());QVERIFY(wizard.window->sql().endsWith("ORDER BY Qty"));QVERIFY(wizard.text("wizardStatus").isEmpty());OK(bench.settle());
        WOK(wizard.save("Sorted"));QVERIFY(bench.sql("Sorted").endsWith("ORDER BY Qty"));
    }
    void aServiceThatStopsDuringTheCheckBeforeSavingLosesNothing() {
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());wizard.step(5);wizard.at<QCheckBox>("wizardLimited")->click();WOK(wizard.settled());auto *service=bench.window->findChild<QProcess *>();const auto before=bench.ready->count();bool restarted=false;
        // The dialog that checks the view is open while the service stops. It goes on with the workbook that is open again.
        Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;service->kill();return true;},[&](QWidget *modal){if(!restarted && service->state()==QProcess::NotRunning){restarted=true;bench.window->findChild<QAction *>("restartServiceAction")->trigger();}
            auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!confirm || !confirm->isEnabled() || bench.ready->count()==before)return false;confirm->click();return true;}});
        WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),2*Wait);QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChildren<ViewWizard *>().isEmpty(),2*Wait);OK(bench.settle());QVERIFY(bench.sql("Lines").endsWith("LIMIT 10"));
    }
    void anotherWorkbookNeverGetsTheView() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));WOK(wizard.data("Sales"));WOK(wizard.settled());const auto sql=wizard.window->sql();const auto first=bench.temp.filePath("views.dhwb");
        auto before=bench.ready->count();bench.window->openBook(bench.temp.filePath("other.dhwb"),true);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>before,Wait);QVERIFY(wizard.text("wizardStatus").contains("Another workbook is open"));QVERIFY(!wizard.find<QPushButton>("wizardSave")->isEnabled());QCOMPARE(wizard.window->sql(),sql);
        before=bench.ready->count();bench.window->openBook(first,false);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>before,Wait);WOK(wizard.settled());WOK(wizard.save("Back"));QCOMPARE(bench.sql("Back"),sql);
    }

    void savingUsesTheSameQuestionsAsEveryEdit() {
        // Best reads Total of ByRegion. Leaving it out asks for a fix, and Cancel keeps the steps.
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"ByRegion");WOK(wizard.settled());wizard.step(2);
        {Steps steps({press("wizardRewrite","confirmRewrite")});wizard.at<QTreeWidget>("wizardColumns")->topLevelItem(1)->setCheckState(0,Qt::Unchecked);QTRY_VERIFY(steps.finished());}WOK(wizard.settled());const auto sql=wizard.window->sql();
        const auto confirm=[&]{Steps steps({[](QWidget *modal){auto *save=modal->findChild<QPushButton *>("confirmSaveView");auto *result=modal->findChild<QLabel *>("saveViewResult");if(!save || !save->isEnabled() || !result->accessibleName().contains("Best"))return false;save->click();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);};
        confirm();auto *dialog=bench.prompt();OK(dialog);OK(bench.cancelled(dialog));QTRY_COMPARE(wizard.text("wizardStatus"),QString("Cancelled. Nothing was saved, and your view is still here."));QCOMPARE(wizard.window->sql(),sql);QCOMPARE(bench.sql("ByRegion"),ByRegion);
        confirm();dialog=bench.prompt();OK(dialog);OK(bench.rewrite(dialog,"Best","SELECT Region FROM ByRegion"));OK(bench.saved(dialog));QTRY_VERIFY(bench.window->findChildren<ViewWizard *>().isEmpty());QCOMPARE(bench.sql("ByRegion"),sql);QCOMPARE(bench.sql("Best"),QString("SELECT Region FROM ByRegion"));
    }
    void theSqlEditorHandsItsQueryToTheWizard() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","table_create"},{"name","Goals"},{"columns",QJsonArray{QJsonObject{{"name","Goal"},{"type","integer"}}}}}));
        const auto reviewed=bench.request("/queries/preview",{{"name","All goals"},{"sql","SELECT Goal FROM Goals"},{"parameters",QJsonArray()},{"defaults",QJsonObject()},{"expected_state",bench.info()["state"]}});
        auto definition=reviewed["source_request"].toObject();definition["action"]="query_save";definition["review_digest"]=reviewed["review_digest"];definition.remove("expected_state");OK(bench.edit(definition));OK(bench.sqlPage());auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");auto *button=bench.window->findChild<QPushButton *>("openInWizard");QVERIFY(!button->isEnabled());
        // A saved query becomes a view. The editor shows the view afterwards.
        QString query;for(const auto &value:bench.catalog()["queries"].toArray())query=value.toObject()["id"].toString();bench.queries()->loadSavedQuery(query);QTRY_COMPARE_WITH_TIMEOUT(sql->toPlainText(),QString("SELECT Goal FROM Goals"),Wait);
        Wizard wizard{bench};button->click();WOK(wizard.opened());QCOMPARE(wizard.window->sql(),QString("SELECT Goal FROM Goals"));wizard.step(5);WOK(wizard.press("wizardAddSort"));WOK(wizard.settled());
        const auto before=bench.ready->count();{Steps steps({[&](QWidget *modal){auto *convert=modal->findChild<QCheckBox *>("convertSavedQuery");if(!convert || !convert->isVisible())return false;static_cast<QDialog *>(modal)->reject();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        // The changed SQL becomes the view, and not the one of the query.
        {Steps steps({[&](QWidget *modal){auto *convert=modal->findChild<QCheckBox *>("convertSavedQuery");auto *name=modal->findChild<QLineEdit *>("viewName");auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!convert)return false;
            if(!convert->isChecked()){convert->setChecked(true);name->setText("Targets");return false;}if(!confirm->isEnabled())return false;confirm->click();return true;}});WOK(wizard.press("wizardSave"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        OK(bench.committed(before));QVERIFY(bench.catalog()["queries"].toArray().isEmpty());QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChild<QLabel *>("savedQueryName")->text(),QString("View: Targets"),Wait);QTRY_COMPARE(sql->toPlainText(),QString("SELECT Goal\nFROM Goals\nORDER BY Goal"));
        // SQL that is not saved goes too, and stays in the editor when the wizard is closed.
        bench.queries()->discardDefinition();sql->setPlainText("SELECT Code\r\nFROM Sales");button->click();WOK(wizard.opened());WOK(wizard.close(false));QCOMPARE(sql->toPlainText(),QString("SELECT Code\nFROM Sales"));
        bench.window->findChild<QPushButton *>("addQueryParameter")->click();button->click();QVERIFY(bench.window->findChild<QLabel *>("queryStatus")->text().contains("A view cannot have parameters"));bench.queries()->discardDefinition();
    }
    void aReadOnlyWorkbookShowsTheStepsAndSaysWhyItSavesNothing() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");bench.open("views.dhwb");auto before=bench.ready->count();bench.window->openBook(path,false,true);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>before,Wait);OK(bench.settle());
        QVERIFY(!bench.window->findChild<QAction *>("newViewAction")->isEnabled());
        Wizard wizard{bench};open(bench,wizard,"Lines");WOK(wizard.settled());QCOMPARE(wizard.window->windowTitle(),QString("View Lines"));QVERIFY(wizard.text("wizardStatus").contains("open read-only"));QVERIFY(!wizard.find<QPushButton>("wizardSave")->isEnabled());QCOMPARE(wizard.rows().size(),4);
        // Steps can be tried out.
        wizard.step(5);wizard.at<QCheckBox>("wizardLimited")->click();Wizard::type(wizard.at<QLineEdit>("wizardLimit"),"1");WOK(wizard.settled());QCOMPARE(wizard.rows().size(),2);WOK(wizard.close(true));
        // Query this range works with a range that has a name already.
        bench.toSheet();bench.select(1,1,4,5);bench.trigger("querySelectionAction");WOK(wizard.opened());QVERIFY(wizard.window->sql().endsWith("FROM Sales"));WOK(wizard.close(false));
    }
    void aWorkbookWithoutNamedDataLeadsToIt() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit(People)));bench.select(1,1,3,2);Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));QVERIFY(wizard.text("wizardNoData").contains("Query this range"));
        const auto before=bench.ready->count();{Steps steps({[](QWidget *modal){if(modal->objectName()!="querySelectionOptions")return false;modal->findChild<QLineEdit *>("sourceName")->setText("People");static_cast<QDialog *>(modal)->accept();return true;}});WOK(wizard.press("wizardNameRange"));QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>before,Wait);WOK(wizard.opened());QCOMPARE(wizard.window->sql(),QString("SELECT Code, Name\nFROM People"));QCOMPARE(wizard.rows().size(),3);
    }
    void removingDataTakesItsColumnsWithIt() {
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"Joined");WOK(wizard.settled());wizard.step(0);auto *chosen=wizard.at<QTreeWidget>("wizardChosen");QCOMPARE(chosen->topLevelItemCount(),2);chosen->setCurrentItem(chosen->topLevelItem(1));
        WOK(wizard.press("wizardRemoveData"));WOK(wizard.settled());QCOMPARE(wizard.window->sql(),QString("SELECT sum(Qty) AS Qty\nFROM Sales"));WOK(wizard.press("wizardUndo"));WOK(wizard.settled());QVERIFY(wizard.window->sql().contains("JOIN People"));
        // The same data twice gets a second name.
        WOK(wizard.data("Sales"));QCOMPARE(wizard.step(),1);QTRY_VERIFY(wizard.at<QComboBox>("joinRight",1));WOK(Wizard::pick(wizard.at<QComboBox>("joinRight",1),"Code (Sales2)"));WOK(Wizard::pick(wizard.at<QComboBox>("joinLeft",1),"Code (People)"));WOK(wizard.settled());QVERIFY(wizard.window->sql().contains("JOIN Sales Sales2 ON People.Code = Sales2.Code"));WOK(wizard.close(true));
    }

    void theWizardWorksWithTheKeyboardAlone() {
        Bench bench;OK(bench.start());Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));auto *window=wizard.window;window->activateWindow();
        QString last;const auto key=[&](int code,Qt::KeyboardModifiers modifiers=Qt::NoModifier){
            auto *focus=QApplication::focusWidget();if(!focus)qFatal("The keyboard focus is lost after %s, on step %d",qPrintable(last),wizard.step()+1);
            last=focus->objectName()+' '+QKeySequence(code|int(modifiers)).toString();QTest::keyClick(focus,Qt::Key(code),modifiers);};
        // Every place where Tab stops has a name, on every step, and Tab comes back to where it began.
        QStringList names;
        const auto stops=[&]{
            names.clear();auto *start=QApplication::focusWidget();QVERIFY(start);
            for(int i=0;i<80;++i) {
                key(Qt::Key_Tab);auto *focus=QApplication::focusWidget();QVERIFY(focus && window->isAncestorOf(focus));auto *accessible=QAccessible::queryAccessibleInterface(focus);
                QVERIFY2(accessible && !accessible->text(QAccessible::Name).isEmpty(),qPrintable(focus->objectName()+' '+focus->metaObject()->className()));names.append(focus->objectName());if(focus==start)return;
            }
            QFAIL(qPrintable("Tab does not come back: "+names.join(' ')));};
        QTRY_COMPARE(QApplication::focusWidget()->objectName(),QString("wizardAvailable"));
        const auto use=[&](const QString &name){key(Qt::Key_Home);for(int i=0;i<9 && !wizard.find<QTreeWidget>("wizardAvailable")->currentItem()->text(0).startsWith(name);++i)key(Qt::Key_Down);key(Qt::Key_Return);};
        use("Sales");WOK(wizard.settled());stops();
        const auto until=[&](const QString &name){for(int i=0;i<80 && QApplication::focusWidget()->objectName()!=name;++i)key(Qt::Key_Tab);return QApplication::focusWidget()->objectName()==name;};
        QVERIFY(until("wizardAvailable"));use("People");QCOMPARE(wizard.step(),1);QTRY_VERIFY_WITH_TIMEOUT(wizard.at<QPushButton>("useSuggestion"),Wait);stops();
        QVERIFY(until("useSuggestion"));key(Qt::Key_Space);WOK(wizard.settled());
        for(int step=2;step<6;++step){key(Qt::Key_PageDown,Qt::ControlModifier);QCOMPARE(wizard.step(),step);stops();}
        key(Qt::Key_PageUp,Qt::ControlModifier);key(Qt::Key_PageUp,Qt::ControlModifier);QCOMPARE(wizard.step(),3);QCOMPARE(QApplication::focusWidget()->objectName(),QString("addCondition"));key(Qt::Key_Return);QCOMPARE(QApplication::focusWidget()->objectName(),QString("valueSource"));
        QTest::keyClicks(QApplication::focusWidget(),"Region");QVERIFY(until("valueText"));QTest::keyClicks(QApplication::focusWidget(),"West");key(Qt::Key_Return);WOK(wizard.settled());QVERIFY(wizard.window->isVisible());QVERIFY2(wizard.window->sql().contains("Region = 'West'"),qPrintable(wizard.window->sql()));stops();
        // The lines of a page were made later than the buttons below it, and still come before them.
        QVERIFY2(names.contains("conditionTest"),qPrintable(names.join(' ')));while(names[0]!="wizardSteps")names.append(names.takeFirst());QVERIFY2(names.indexOf("conditionTest")<names.indexOf("addCondition") && names.indexOf("addCondition")<names.indexOf("wizardSave"),qPrintable(names.join(' ')));
        // To the SQL and back
        QVERIFY(until("wizardMode"));key(Qt::Key_Right);if(wizard.editor()->isReadOnly())key(Qt::Key_Space);QTRY_VERIFY(!wizard.editor()->isReadOnly());stops();
        // Ctrl+Return saves, and Escape asks before it closes a view that is not saved.
        {Steps steps({[](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;QTest::keyClick(modal,Qt::Key_Escape);return true;}});QTest::keyClick(QApplication::focusWidget(),Qt::Key_Return,Qt::ControlModifier);QVERIFY(steps.finished());}
        const auto back=[&]{window->activateWindow();return QTest::qWaitFor([&]{return QApplication::focusWidget()!=nullptr;},Wait);};QVERIFY(back());  // This platform does not do it when a dialog closes.
        {Steps steps({[](QWidget *modal){if(modal->objectName()!="discardWizard")return false;QTest::keyClick(modal,Qt::Key_Escape);return true;}});key(Qt::Key_Escape);QVERIFY(steps.finished());}QVERIFY(window->isVisible());QVERIFY(back());
        const QPointer<ViewWizard> gone(window);{Steps steps({[](QWidget *modal){auto *go=modal->findChild<QPushButton *>("confirmDiscardWizard");if(!go)return false;go->setFocus();QTest::keyClick(go,Qt::Key_Space);return true;}});key(Qt::Key_Escape);QVERIFY(steps.finished());}QTRY_VERIFY(!gone);
    }

    void returnUsesTheCurrentEntryOfEveryList() {
        // Qt itself does this on every platform but macOS.
        Bench bench;OK(bench.start());Wizard wizard{bench};open(bench,wizard,"ByRegion");WOK(wizard.settled());wizard.window->activateWindow();
        auto *steps=wizard.find<QListWidget>("wizardSteps");steps->setFocus();QTRY_COMPARE(QApplication::focusWidget(),steps);QTest::keyClick(steps,Qt::Key_Return);
        auto *focus=QApplication::focusWidget();QVERIFY(focus && focus!=steps && wizard.find<QScrollArea>("wizardPage")->isAncestorOf(focus));
        for(const auto key:{Qt::Key_Return,Qt::Key_Enter}) {
            wizard.sqlMode(true);wizard.editor()->clear();auto *names=wizard.find<QTreeWidget>("wizardNames");names->setCurrentItem(names->findItems("Sales",Qt::MatchExactly).value(0));QVERIFY(names->currentItem());
            names->setFocus();QTest::keyClick(names,key,key==Qt::Key_Enter?Qt::KeypadModifier:Qt::NoModifier);QCOMPARE(wizard.editor()->toPlainText(),QString("\"Sales\""));
        }
        WOK(wizard.close(true));
    }

    void returnInAListNeverPressesAButton() {
        QDialog dialog;auto *layout=new QVBoxLayout(&dialog);auto *list=new QListWidget;list->addItems({"First","Second"});auto *button=new QPushButton("Default");button->setDefault(true);layout->addWidget(list);layout->addWidget(button);
        activateOnReturn(list);QSignalSpy used(list,&QListWidget::itemActivated),pressed(button,&QPushButton::clicked);dialog.show();QVERIFY(button->isDefault() && button->isVisible());
        list->setCurrentRow(1);QTest::keyClick(list,Qt::Key_Return);QCOMPARE(used.count(),1);
        // Neither a disabled entry nor a list without a current one has anything to activate.
        list->item(1)->setFlags(Qt::NoItemFlags);QCOMPARE(list->currentRow(),1);QTest::keyClick(list,Qt::Key_Return);QCOMPARE(used.count(),1);
        list->setCurrentRow(-1);QTest::keyClick(list,Qt::Key_Return);QCOMPARE(used.count(),1);QCOMPARE(pressed.count(),0);
    }

    // ---- Pictures for a person to look at ----
    void picturesOfTheWizard() {
        const auto directory=qEnvironmentVariable("DATAHORIZON_VIEW_SCREENSHOTS");if(directory.isEmpty())QSKIP("Set DATAHORIZON_VIEW_SCREENSHOTS to a directory to save pictures.");
        QVERIFY(QDir().mkpath(directory));
#ifdef Q_OS_WIN
        QApplication::setFont(QFont("Segoe UI",9));
#endif
        const auto light=QApplication::palette();const auto font=QApplication::font();const auto restore=qScopeGuard([&]{QApplication::setPalette(light);QApplication::setFont(font);});
        for(const QString look:{"light","dark","large"}) {
            if(look=="dark")QApplication::setPalette(darkColors());else QApplication::setPalette(light);
            if(look=="large"){auto big=font;big.setPointSizeF(font.pointSizeF()*1.6);QApplication::setFont(big);}
            const auto shoot=[&](QWidget *widget,const QString &name){QTest::qWait(150);QVERIFY(widget->grab().save(QDir(directory).filePath("wizard-"+name+'-'+look+".png")));};
            Bench bench;OK(bench.start(false));OK(bench.prepare({cellsEdit(Sales),cellsEdit(Staff,1,8),{{"action","source_save"},{"name","Sales"},{"reference","Sheet1!A1:E4"}},{{"action","source_save"},{"name","Staff"},{"reference","Sheet1!H1:I4"}},bench.saveView("ByRegion",ByRegion)}));
            Wizard wizard{bench};bench.trigger("newViewAction");WOK(wizard.opened(false));shoot(wizard.window,"0-start");WOK(wizard.data("Sales"));WOK(wizard.settled());shoot(wizard.window,"1-data");
            WOK(wizard.data("Staff"));QTRY_VERIFY_WITH_TIMEOUT(wizard.at<QPushButton>("useSuggestion"),Wait);shoot(wizard.window,"2-join-open");WOK(wizard.press("useSuggestion"));WOK(wizard.settled());shoot(wizard.window,"2-join");
            wizard.step(2);wizard.at<QTreeWidget>("wizardColumns")->setCurrentItem(wizard.at<QTreeWidget>("wizardColumns")->topLevelItem(3));shoot(wizard.window,"3-columns");
            wizard.step(3);WOK(wizard.press("addCondition"));WOK(wizard.value("conditionValue","Qty (Sales)"));WOK(Wizard::pick(wizard.at<QComboBox>("conditionTest"),"is at least"));Wizard::type(wizard.at<QLineEdit>("valueText"),"1");WOK(wizard.press("addConditionGroup"));WOK(wizard.value("conditionValue","Region (Sales)",1));Wizard::type(wizard.at<QLineEdit>("valueText",1),"West");
            WOK(wizard.at<WizardConditions>("conditionGroup"));wizard.at<WizardConditions>("conditionGroup")->findChild<QPushButton *>("addCondition")->click();WOK(wizard.settled());shoot(wizard.window,"4-filter");
            wizard.step(4);shoot(wizard.window,"5-summarize-empty");WOK(wizard.press("wizardAddGroup"));WOK(wizard.value("wizardGroup","Region (Sales)"));WOK(wizard.press("wizardAddTotal"));WOK(wizard.value("wizardTotal","Total (Sales)",1));WOK(wizard.settled());shoot(wizard.window,"5-summarize");
            wizard.step(5);WOK(wizard.press("wizardAddSort"));wizard.at<QCheckBox>("wizardLimited")->click();WOK(wizard.settled());shoot(wizard.window,"6-sort");
            wizard.window->resize(640,480);for(int i=0;i<6;++i){wizard.step(i);shoot(wizard.window,QString("narrow-%1").arg(i+1));}wizard.window->resize(940,720);
            wizard.sqlMode(true);shoot(wizard.window,"7-sql");wizard.editor()->setPlainText("SELECT Region, rank() OVER (ORDER BY Total) AS r\nFROM Sales -- by total\nUNION SELECT 'x', 1");WOK(wizard.settled());shoot(wizard.window,"8-not-fitting");wizard.sqlMode(false);shoot(wizard.window,"9-not-fitting-wizard");
            wizard.sqlMode(true);wizard.editor()->setPlainText("SELECT Regio FROM Sales");QTRY_VERIFY_WITH_TIMEOUT(!wizard.text("wizardNotice").isEmpty() && wizard.text("wizardNotice").contains("Regio"),Wait);shoot(wizard.window,"10-error");wizard.window->resize(640,480);shoot(wizard.window,"narrow-7-sql");WOK(wizard.close(true));
            auto *tab=bench.openTab("ByRegion");OK(tab);tab->findChild<QAction *>("editViewAction")->trigger();WOK(wizard.opened());wizard.step(5);{Steps steps({[&](QWidget *modal){if(modal->objectName()!="wizardRewrite")return false;shoot(modal,"rewrite");static_cast<QDialog *>(modal)->reject();return true;}});WOK(wizard.press("wizardAddSort"));QVERIFY(steps.finished());}shoot(wizard.window,"11-hand");
        }
    }
};

int main(int argc,char **argv) {
    QApplication app(argc,argv);app.setOrganizationName("DataHorizonTests");app.setApplicationName("view-wizard");
    ViewWizardTests tests;return QTest::qExec(&tests,argc,argv);
}
#include "test_view_wizard.moc"
