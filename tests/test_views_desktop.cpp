// SPDX-License-Identifier: GPL-3.0-only
// Saved views and sources in the desktop, against a real service: every edit of section 5.2 of
// docs/design/live-views-design.md through the prompt or the notice, and managing views in the SQL editor.
//
// With DATAHORIZON_VIEW_SCREENSHOTS set to a directory, showsEveryDialog saves pictures of the new dialogs there.
#include "view_bench.h"
#include "viewwizard.h"

class ViewsDesktopTests : public QObject {
    Q_OBJECT
    // After Save changes: one Undo restores the data and the views, and Redo does it all again.
    void undoesInOneStep(Bench &bench,const QJsonObject &before) {
        const auto after=bench.everything();QVERIFY(after!=before);
        OK(bench.undo());QCOMPARE(bench.everything(),before);
        OK(bench.redo());QCOMPARE(bench.everything(),after);
    }
private slots:
    // ---- Section 5.2: edits that never ask ----
    void rowsColumnsMovesAndValuesDoNotAsk() {
        Bench bench;OK(bench.start());const auto before=bench.everything();
        auto check=[&]{
            QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChildren<ViewReviewDialog *>().size(),0,Wait);QCOMPARE(bench.notice(),QString());
            QCOMPARE(bench.sql("ByRegion"),ByRegion);
            OK(bench.undo());QCOMPARE(bench.everything(),before);};
        auto count=bench.ready->count();bench.rows(1,2);bench.trigger("insertRowsAction",{yes()});OK(bench.committed(count));check();
        count=bench.ready->count();bench.rows(4,1);bench.trigger("deleteRowsAction",{yes()});OK(bench.committed(count));check();
        count=bench.ready->count();bench.columns(3,1);bench.trigger("insertColumnsAction",{yes()});OK(bench.committed(count));check();
        count=bench.ready->count();bench.columns(5,1);bench.trigger("deleteColumnsAction",{yes()});OK(bench.committed(count));check();
        count=bench.ready->count();bench.type(2,3,"9");OK(bench.committed(count));check();
        // The whole range moves with Cut and Paste.
        bench.select(1,1,4,5);bench.trigger("cutAction");
        QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->mimeData() && !QApplication::clipboard()->mimeData()->formats().isEmpty(),Wait);
        bench.select(7,1,7,1);count=bench.ready->count();bench.trigger("pasteAction");OK(bench.committed(count));check();
        // Renaming the sheet says that Undo still works.
        count=bench.ready->count();QString label;
        bench.trigger("renameSheetAction",{[&](QWidget *modal){auto *box=qobject_cast<QInputDialog *>(modal);if(!box)return false;label=box->labelText();box->setTextValue("Deals");box->accept();return true;}});
        OK(bench.committed(count));QVERIFY2(!label.contains("clears Undo"),qPrintable(label));check();
    }

    // ---- Renames: a notice that links to the views ----
    void aRenamedColumnIsReportedAndLinksToTheViews() {
        Bench bench;OK(bench.start());const auto before=bench.everything();
        auto count=bench.ready->count();bench.type(1,2,"Area");OK(bench.committed(count));
        QCOMPARE(bench.notice(),QString("Renamed Region to Area. 2 views updated."));
        QVERIFY(bench.sql("ByRegion").startsWith("SELECT \"Area\" AS \"Region\""));
        auto *show=bench.banner()->findChild<QPushButton *>("showChangedViewsButton");QVERIFY(show && show->isVisible());QCOMPARE(show->text(),QString("Show views…"));
        QVERIFY(show->focusPolicy()&Qt::TabFocus);
        show->click();QMenu *menu=nullptr;QTRY_VERIFY_WITH_TIMEOUT((menu=bench.window->findChild<QMenu *>("changedViewsMenu")) && menu->isVisible(),Wait);
        QStringList names;for(auto *action:menu->actions())names.append(action->text());names.sort();QCOMPARE(names,QStringList({"ByRegion","Lines"}));
        for(auto *action:menu->actions())if(action->text()=="Lines")action->trigger();
        menu->close();
        QTRY_VERIFY(bench.shown());QCOMPARE(bench.shown()->name(),QString("Lines"));OK(bench.rows(bench.shown()));
        // The notice stays readable here, and Undo takes it and the change back.
        QVERIFY(bench.banner()->isVisible());bench.toSheet();OK(bench.undo());
        QCOMPARE(bench.everything(),before);QCOMPARE(bench.notice(),QString());
    }
    void oneChangedViewOpensDirectly() {
        Bench bench;OK(bench.start());const auto count=bench.ready->count();bench.type(1,8,"Id");
        // The button works at once, also while the workbook is read again.
        QTRY_VERIFY_WITH_TIMEOUT(!bench.notice().isEmpty(),Wait);QCOMPARE(bench.notice(),QString("Renamed Code to Id. 1 view updated."));
        auto *open=bench.banner()->findChild<QPushButton *>("showChangedViewsButton");QCOMPARE(open->text(),QString("Open view"));open->click();OK(bench.committed(count));
        QTRY_VERIFY_WITH_TIMEOUT(bench.shown() && bench.shown()->name()=="Joined",Wait);OK(bench.rows(bench.shown()));QVERIFY(bench.sql("Joined").contains("People.\"Id\""));
        bench.banner()->findChild<QPushButton *>("dismissViewBannerButton")->click();QCOMPARE(bench.notice(),QString());
    }

    // ---- Prompts: what each edit shows, Cancel, Save and one Undo ----
    void deletingAUsedColumnFixesDependentViewsInOrder() {
        Bench bench;OK(bench.start());const auto before=bench.everything();const auto state=bench.window->model()->state();
        QString question;bench.columns(2,1);
        bench.trigger("deleteColumnsAction",{[&](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box)return false;question=box->text();box->button(QMessageBox::Yes)->click();return true;}});
        QVERIFY2(question.contains("You can undo it."),qPrintable(question));
        auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Deleting the column affects 3 views"));
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewSummary")->text(),QString("Sales loses Region."));
        QCOMPARE(bench.listed(dialog),(QMap<QString,QString>{{"ByRegion","Needs a fix | Groups by Region and shows Region."},{"Lines","Needs a fix | Shows Region."},
            {"Best","Waiting | It reads a view that must be fixed first."}}));
        // Edit is always there, Remove column only where the view just shows it, and nothing for a view that waits.
        QVERIFY(bench.button(dialog,"ByRegion","editAffectedView") && !bench.button(dialog,"ByRegion","quickFixView"));
        QVERIFY(bench.button(dialog,"Lines","editAffectedView") && bench.button(dialog,"Lines","quickFixView"));
        QCOMPARE(bench.button(dialog,"Lines","quickFixView")->text(),QString("Remove column"));
        QVERIFY(!bench.button(dialog,"Best","editAffectedView") && !bench.button(dialog,"Best","quickFixView"));
        QVERIFY(!bench.save(dialog)->isEnabled());

        OK(bench.fix(dialog,"Lines"));QCOMPARE(bench.listed(dialog)["Lines"],QString("Fixed | The view no longer shows Region."));QVERIFY(!bench.save(dialog)->isEnabled());
        // A fix that changes the columns of ByRegion ends the wait of Best, which now needs one itself.
        OK(bench.rewrite(dialog,"ByRegion","SELECT Code, sum(Total) AS T FROM Sales GROUP BY 1"));
        QCOMPARE(bench.listed(dialog)["Best"],QString("Needs a fix | Sorts by Total and shows Region."));QVERIFY(!bench.save(dialog)->isEnabled());
        OK(bench.rewrite(dialog,"Best","SELECT Code FROM ByRegion ORDER BY T DESC LIMIT 1"));QVERIFY(bench.save(dialog)->isEnabled());
        // Taking a fix back closes the way to Save again.
        OK(bench.fix(dialog,"Lines","undoViewFix"));QVERIFY(!bench.save(dialog)->isEnabled());QVERIFY(bench.listed(dialog)["Lines"].startsWith("Needs a fix"));
        OK(bench.fix(dialog,"Lines"));
        // So far only questions were asked.
        QCOMPARE(bench.info()["state"].toString(),state);QCOMPARE(bench.everything(),before);
        OK(bench.saved(dialog));QCOMPARE(bench.sql("Best"),QString("SELECT Code FROM ByRegion ORDER BY T DESC LIMIT 1"));QCOMPARE(bench.notice(),QString("3 views fixed."));
        undoesInOneStep(bench,before);
    }
    void typingKeepsTheTrueStateAfterCancel_data() {
        QTest::addColumn<bool>("inCell");QTest::newRow("formula bar")<<false;QTest::newRow("in the cell")<<true;
    }
    void typingKeepsTheTrueStateAfterCancel() {
        QFETCH(bool,inCell);Bench bench;OK(bench.start());const auto before=bench.everything();
        auto *grid=bench.window->findChild<QTableView *>("grid");auto *line=bench.window->findChild<QLineEdit *>("source");
        const auto typed=[&]{
            if(!inCell){bench.type(1,5,"Name");return;}
            bench.select(1,5,1,5);grid->edit(grid->currentIndex());auto *editor=grid->viewport()->findChild<QLineEdit *>();QVERIFY(editor);
            editor->setText("Name");editor->setModified(true);QTest::keyClick(editor,Qt::Key_Return);};
        typed();auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(bench.listed(dialog),(QMap<QString,QString>{{"Joined","Needs a fix | Uses Name, and more than one table would have that column. Name the table in the SQL."}}));
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        // Neither the grid nor the cell editor keeps the refused text, and nothing asks to restore it.
        const auto header=bench.window->model()->index(0,4);
        QTRY_COMPARE_WITH_TIMEOUT(bench.window->model()->data(header).toString(),QString("Note"),Wait);
        QCOMPARE(grid->currentIndex(),header);QTRY_COMPARE_WITH_TIMEOUT(line->text(),QString("Note"),Wait);QVERIFY(!line->isModified());
        QCOMPARE(bench.status(),QString("Cancelled. Nothing changed."));QVERIFY(!bench.issues().contains("Cancelled"));
        QCOMPARE(bench.window->focusWidget(),grid);
        // The same edit with a fix is saved, and Enter moves on as after every other edit.
        typed();dialog=bench.prompt();OK(dialog);
        OK(bench.rewrite(dialog,"Joined","SELECT People.Name, sum(Qty) AS Qty FROM Sales JOIN People USING (Code) GROUP BY People.Name"));OK(bench.saved(dialog));
        QTRY_COMPARE_WITH_TIMEOUT(bench.window->model()->data(header).toString(),QString("Name"),Wait);QTRY_COMPARE_WITH_TIMEOUT(grid->currentIndex().row(),1,Wait);
        undoesInOneStep(bench,before);
    }
    void clearingPastingAndFillingAsk() {
        Bench bench;OK(bench.start());OK(bench.edit(cellsEdit({{"Name"}},9,1)));const auto before=bench.everything();
        // Clear contents
        bench.select(1,2,1,2);bench.trigger("clearContentsAction");auto *dialog=bench.prompt();OK(dialog);QCOMPARE(bench.listed(dialog).size(),3);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text().right(15),QString("affects 3 views"));
        OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"ByRegion","SELECT Column2 AS Region, sum(Total) AS Total FROM Sales GROUP BY 1"));
        QVERIFY(bench.save(dialog)->isEnabled());OK(bench.saved(dialog));undoesInOneStep(bench,before);OK(bench.undo());
        // Paste
        bench.select(9,1,9,1);QApplication::clipboard()->clear();bench.trigger("copyAction");
        QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->text().trimmed()=="Name",Wait);
        bench.select(1,5,1,5);bench.trigger("pasteAction");dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Pasting the cells affects 1 view"));OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        // Fill right writes the empty cell G1 over the name of the join column.
        bench.select(1,7,1,8);bench.trigger("fillRightAction");dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Filling the cells affects 1 view"));
        QCOMPARE(bench.listed(dialog)["Joined"],QString("Needs a fix | Joins on Code."));
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        // Cut and paste of another cell over a header
        QApplication::clipboard()->clear();bench.select(9,1,9,1);bench.trigger("cutAction");QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->text().trimmed()=="Name",Wait);
        bench.select(1,5,1,5);bench.trigger("pasteAction");dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Moving the cells affects 1 view"));
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
    }
    void aPastedExportWithItsColumnsInAnotherOrderIsMatchedByName() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");
        // Mixed waits for ByRegion, and then needs the same answer itself.
        const QString mixed="SELECT s.Code, b.Total FROM Sales s JOIN ByRegion b ON b.Region = s.Region WHERE s.Qty > 2";OK(bench.view("Mixed",mixed));
        const auto before=bench.everything();const auto lines=readBy(path,"Lines");QCOMPARE(lines,QString("[('c1', 'West', 2), ('c1', 'West', 4), ('c2', 'East', 3)]"));
        bench.paste(Reordered);auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Pasting the cells affects 5 views"));
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewSummary")->accessibleName(),QString("Qty, Region are now the names of other columns in Sales."));
        QCOMPARE(bench.listed(dialog),(QMap<QString,QString>{{"ByRegion","Needs a fix | Groups by Region and shows Region. Region is now the name of another column."},
            {"Lines","Needs a fix | Shows Region, Qty. Qty, Region are now the names of other columns."},{"Joined","Needs a fix | Calculates with Qty. Qty is now the name of another column."},
            {"Best","Waiting | It reads a view that must be fixed first."},{"Mixed","Waiting | It reads a view that must be fixed first."}}));
        auto *all=dialog->findChild<QPushButton *>("matchAllByName");QVERIFY(all->isVisible());QCOMPARE(all->text(),QString("Match all 3 by name"));
        QVERIFY(dialog->findChild<QLabel *>("viewReviewMatchHint")->accessibleName().startsWith("Match by name keeps the SQL of a view."));
        // The usual answer has the keyboard. The SQL editor marks the columns that a name means now.
        auto *match=bench.button(dialog,"ByRegion","quickFixView");QVERIFY(match);QCOMPARE(match->text(),QString("Match by name"));QCOMPARE(match->accessibleName(),QString("Match by name in view ByRegion"));
        QCOMPARE(qobject_cast<QPushButton *>(dialog->focusWidget())->text(),QString("Match by name"));
        bench.button(dialog,"Lines","editAffectedView")->click();auto *editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor);QStringList names;
        auto *sales=editor->findChild<QTreeWidget *>("viewSqlColumns")->topLevelItem(0);for(int i=0;i<sales->childCount();++i)names.append(sales->child(i)->text(0));
        QCOMPARE(names,QStringList({"_row","Code","Qty (another column now)","Region (another column now)","Total","Note","_errors"}));editor->reject();
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);

        // One view
        bench.paste(Reordered);dialog=bench.prompt();OK(dialog);OK(bench.fix(dialog,"Lines"));
        QCOMPARE(bench.listed(dialog)["Lines"],QString("Fixed | Matched by name. Its SQL stays the same."));
        QVERIFY(!bench.save(dialog)->isEnabled());QCOMPARE(dialog->findChild<QPushButton *>("matchAllByName")->text(),QString("Match all 2 by name"));
        OK(bench.fix(dialog,"Lines","undoViewFix"));QVERIFY(bench.listed(dialog)["Lines"].startsWith("Needs a fix"));
        // A different fix that was chosen first stays.
        const QString other="SELECT Code, Region, 1 AS Qty FROM Sales";OK(bench.rewrite(dialog,"Lines",other));OK(bench.matchAll(dialog));
        for(const auto &state:bench.listed(dialog))QVERIFY2(state.startsWith("Fixed"),qPrintable(state));
        QVERIFY(bench.save(dialog)->isEnabled());QCOMPARE(dialog->focusWidget(),bench.save(dialog));QVERIFY(!dialog->findChild<QPushButton *>("matchAllByName")->isVisible());
        // The service can still refuse the answer. The prompt stays, and nothing has to be chosen again.
        dialog->refused("Not this time");QVERIFY(!bench.save(dialog)->isEnabled());QCOMPARE(dialog->findChild<QLabel *>("viewReviewStatus")->accessibleName(),QString("The fixes could not be used: Not this time. Nothing has changed."));
        dialog->findChild<QPushButton *>("checkViewsAgain")->click();QTRY_VERIFY_WITH_TIMEOUT(bench.save(dialog)->isEnabled(),Wait);
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);

        // All of them. The views keep their SQL and show the same rows, and one Undo takes everything back.
        bench.paste(Reordered);dialog=bench.prompt();OK(dialog);OK(bench.matchAll(dialog));OK(bench.saved(dialog));QCOMPARE(bench.notice(),QString("4 views fixed."));
        QCOMPARE(bench.source(1,2),QString("Qty"));QCOMPARE(bench.sql("ByRegion"),ByRegion);QCOMPARE(bench.sql("Mixed"),mixed);QCOMPARE(readBy(path,"Lines"),lines);QCOMPARE(readBy(path,"Mixed"),QString("[('c1', 30), ('c2', 15)]"));
        QCOMPARE(readBy(path,"ByRegion"),QString("[('East', 15), ('West', 30)]"));undoesInOneStep(bench,before);
    }
    void anotherTableInTheSamePlaceIsNotFollowed() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");
        const QString mixed="SELECT s.Code, b.Total FROM Sales s JOIN ByRegion b ON b.Region = s.Region WHERE s.Qty > 2";OK(bench.view("Mixed",mixed));const auto before=bench.everything();
        const Rows other{{"Id","Place","Age","Floor","Hint"},{"7","Ann","41","2",""},{"8","Bo","35","3",""},{"9","Cy","50","1",""}};
        bench.paste(other);auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewSummary")->accessibleName(),QString("Sales loses Code, Note, Qty, Region, Total; Sales gets Id, Place, Age, Floor, Hint."));
        QCOMPARE(bench.listed(dialog)["ByRegion"],QString("Needs a fix | Groups by Region and calculates with Total and shows Region."));
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewRenamedHint")->accessibleName(),QString("Did you only rename the columns? Then choose Follow new names, and the views go on with the same columns: "
            "Code becomes Id, Region becomes Place, Qty becomes Age, Total becomes Floor. Do not choose it when this is another table."));
        auto *all=dialog->findChild<QPushButton *>("followAllRenames");QVERIFY(all->isVisible());QCOMPARE(all->text(),QString("Follow new names in all 3"));
        QVERIFY(!dialog->findChild<QWidget *>("viewReviewMatch")->isVisible());QVERIFY(!bench.button(dialog,"ByRegion","quickFixView"));
        // Only the user knows the answer, so the keyboard is not on the quick one.
        QCOMPARE(qobject_cast<QPushButton *>(dialog->focusWidget())->accessibleName().left(10),QString("Edit view "));
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);

        // The same columns with new names: one view, then all of them, also the one that waits for another.
        const Rows renamed{{"Id","Place","Pieces","Sum","Hint"}};bench.paste(renamed);dialog=bench.prompt();OK(dialog);
        OK(bench.fix(dialog,"Lines","followRenames"));QCOMPARE(bench.listed(dialog)["Lines"],QString("Fixed | The view uses the new names of its columns."));
        QVERIFY(!bench.button(dialog,"Lines","followRenames"));all=dialog->findChild<QPushButton *>("followAllRenames");QCOMPARE(all->text(),QString("Follow new names in all 2"));
        all->click();QVERIFY(QTest::qWaitFor([=]{return !Bench::checking(dialog);},Wait));
        for(const auto &state:bench.listed(dialog))QVERIFY2(state.startsWith("Fixed"),qPrintable(state));
        OK(bench.saved(dialog));QCOMPARE(bench.notice(),QString("4 views fixed."));QCOMPARE(bench.sql("Lines"),QString("SELECT \"Id\" AS \"Code\", \"Place\" AS \"Region\", \"Pieces\" AS \"Qty\" FROM Sales"));
        QCOMPARE(readBy(path,"Lines"),QString("[('c1', 'West', 2), ('c1', 'West', 4), ('c2', 'East', 3)]"));QCOMPARE(readBy(path,"ByRegion"),QString("[('East', 15.0), ('West', 30.0)]"));
        QCOMPARE(readBy(path,"Mixed"),QString("[('c1', 30.0), ('c2', 15.0)]"));undoesInOneStep(bench,before);
    }
    void aColumnThatTheNewExportLostIsNotFollowed() {
        Bench bench;OK(bench.start());const auto before=bench.everything();
        // Discount has the place of Code. No view may show discounts as codes.
        auto rows=Reordered;for(int i=0;i<rows.size();++i)rows[i][0]=i?QString::number(i*5):QString("Discount");
        bench.paste(rows);auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewSummary")->accessibleName(),QString("Sales loses Code; Sales gets Discount; Qty, Region are now the names of other columns in Sales."));
        QCOMPARE(bench.button(dialog,"ByRegion","quickFixView")->text(),QString("Match by name"));QCOMPARE(bench.button(dialog,"Lines","quickFixView")->text(),QString("Remove column"));
        QVERIFY(!bench.button(dialog,"Joined","quickFixView"));QVERIFY(!dialog->findChild<QPushButton *>("matchAllByName")->isVisible());
        OK(bench.fix(dialog,"ByRegion"));OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"Joined","SELECT Name, 0 AS Qty FROM People"));OK(bench.saved(dialog));
        QCOMPARE(readBy(bench.temp.filePath("views.dhwb"),"Lines"),QString("[('East', 3), ('West', 2), ('West', 4)]"));undoesInOneStep(bench,before);OK(bench.undo());
        // While every column stays in its place, new names are followed, also several at once.
        const auto count=bench.ready->count();bench.paste({{"Id","Area"}});OK(bench.committed(count));QCOMPARE(bench.notice(),QString("Renamed Code to Id, Region to Area. 3 views updated."));
    }
    void deletingTheRangeTheSheetOrTheNameOffersToDeleteViews() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","sheet_add"},{"name","Rest"}}));const auto before=bench.everything();
        const auto everyoneAsks=[&](const QString &headline)->ViewReviewDialog * {
            auto *dialog=bench.prompt();if(!dialog)return nullptr;const auto listed=bench.listed(dialog);
            if(dialog->findChild<QLabel *>("viewReviewHeadline")->text()!=headline || listed.size()!=4 || !listed["Lines"].startsWith("Needs a fix | Reads Sales, which ") || !listed["Best"].startsWith("Waiting")){
                bench.failure="unexpected prompt: "+dialog->findChild<QLabel *>("viewReviewHeadline")->text()+' '+listed.values().join(';');return nullptr;}
            return dialog;};
        const auto fixAll=[&](ViewReviewDialog *dialog){
            return bench.fix(dialog,"ByRegion") && bench.listed(dialog)["ByRegion"].startsWith("Will be deleted") && bench.fix(dialog,"Lines") && bench.fix(dialog,"Best")
                && bench.fix(dialog,"Joined") && bench.saved(dialog);};
        // The columns of the range
        bench.columns(1,5);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=everyoneAsks("Deleting the columns affects 4 views");OK(dialog);
        QCOMPARE(bench.button(dialog,"Lines","quickFixView")->text(),QString("Delete view"));OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        // Its rows
        bench.rows(1,4);bench.trigger("deleteRowsAction",{yes()});dialog=bench.prompt();OK(dialog);QCOMPARE(bench.listed(dialog).size(),4);OK(fixAll(dialog));
        QCOMPARE(bench.info()["views"].toArray().size(),0);undoesInOneStep(bench,before);OK(bench.undo());
        // The sheet
        bench.trigger("deleteSheetAction",{yes()});dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Deleting the sheet affects 4 views"));
        OK(fixAll(dialog));QCOMPARE(bench.info()["sheets"].toArray().size(),1);undoesInOneStep(bench,before);OK(bench.undo());
        // The defined name, from the Name manager. A change of a used name can be undone, so nothing asks about Undo first.
        bench.trigger("nameManagerAction");auto *manager=bench.window->findChild<QDialog *>("nameManagerDialog");QVERIFY(manager);auto *names=manager->findChild<QListWidget *>("namesList");
        QTRY_VERIFY_WITH_TIMEOUT(names->count()==2,Wait);for(int i=0;i<names->count();++i)if(names->item(i)->text().startsWith("Sales"))names->setCurrentRow(i);
        QTRY_VERIFY_WITH_TIMEOUT(manager->findChild<QLineEdit *>("nameManagerUsedBy")->text().startsWith("3 views: "),Wait);
        auto *remove=manager->findChild<QPushButton *>("deleteNameButton");QTRY_VERIFY_WITH_TIMEOUT(remove->isEnabled(),Wait);
        {Steps steps({yes()});remove->click();QVERIFY(steps.finished());}
        dialog=everyoneAsks("Deleting the name affects 4 views");OK(dialog);OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        QTRY_VERIFY_WITH_TIMEOUT(manager->findChild<QLabel *>("namesMessage")->text().startsWith("Sales was not deleted"),Wait);manager->close();
    }
    void anExcelTableAsksBeforeItIsRemoved() {
        Bench bench;OK(bench.start());
        OK(bench.edit({{"action","sheet_table_save"},{"sheet",bench.window->model()->sheet()},{"name","Grid"},{"r1",1},{"c1",1},{"r2",4},{"c2",5},{"header_row",true}}));
        OK(bench.edit({{"action","source_save"},{"source",bench.id("sources","Sales")},{"sheet_table","Grid"}}));const auto before=bench.everything();
        QTRY_VERIFY_WITH_TIMEOUT(bench.window->model()->sheetTablesIndex().tableAt(1,1).isValid(),Wait);
        // Wait for the list that says which views use the table.
        QString use;bench.select(1,1,1,1);
        QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChild<QAction *>("insertTableAction")->isEnabled(),Wait);
        bench.trigger("insertTableAction",{[&](QWidget *modal){auto *dialog=qobject_cast<TableDialog *>(modal);if(!dialog)return false;auto *label=dialog->findChild<QLabel *>("tableUsedBy");use=label?label->text():QString();
            dialog->findChild<QPushButton *>("tableDeleteButton")->click();return true;}});
        auto *dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Removing the table affects 4 views"));
        QVERIFY2(use.startsWith("Used by 3 views: "),qPrintable(use));
        for(const auto *name:{"ByRegion","Lines","Best","Joined"})OK(bench.fix(dialog,name));
        OK(bench.saved(dialog));undoesInOneStep(bench,before);
    }
    void aNameThatDoesNotFitCanBeLeftOut() {
        Bench bench;OK(bench.start(false));QStringList names;const QString wide(84,QChar(0x3042));
        for(int col=0;col<250;++col)names.append(QString("%1").arg(col,3,10,QChar('0'))+wide);
        OK(bench.prepare({cellsEdit({names},50,1),{{"action","source_save"},{"name","Wide"},{"reference","Sheet1!A50:IP51"}}}));
        OK(bench.edit(cellsEdit({{"1"+QString(254,QChar(0x3042))}},50,1)));const auto before=bench.catalog().value("sources");
        QStringList longer;for(int col=1;col<9;++col)longer.append(QString::number(col)+QString(254,QChar(0x3042)));
        const auto count=bench.ready->count();QVERIFY(!bench.window->submit(cellsEdit({longer},50,2)).isEmpty());
        auto *dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("This edit needs your decision"));
        const auto listed=bench.listed(dialog);QCOMPARE(listed.keys(),QStringList({"Wide (sheet)"}));QVERIFY(listed.first().contains("Shorten it, or leave the column out"));
        QVERIFY(bench.button(dialog,"Wide","quickFixView")->text().startsWith("Leave out"));OK(bench.fix(dialog,"Wide"));QVERIFY(bench.listed(dialog).first().startsWith("Fixed | Left out of Wide"));
        bench.save(dialog)->click();OK(bench.committed(count));QVERIFY(!bench.catalog()["sources"].toArray().first().toObject()["excluded"].toArray().isEmpty());
        OK(bench.undo());QCOMPARE(bench.catalog()["sources"].toArray().first().toObject()["columns"],before.toArray().first().toObject()["columns"]);
    }
    void structuredTablesUseTheSamePrompt() {
        Bench bench;OK(bench.start(false));
        OK(bench.edit({{"action","table_create"},{"name","Orders"},{"columns",QJsonArray{QJsonObject{{"name","Code"}},QJsonObject{{"name","Region"}},QJsonObject{{"name","Note"}}}}}));
        OK(bench.view("Codes","SELECT Code, Region FROM Orders"));
        auto *pages=bench.window->findChild<QTabWidget *>("relationalPages");if(!pages->isVisible())bench.window->findChild<QAction *>("relationalWorkbenchAction")->trigger();
        pages->setCurrentIndex(0);auto *objects=bench.window->findChild<QTreeWidget *>("relationalObjects");
        QTRY_VERIFY_WITH_TIMEOUT(objects->topLevelItemCount()==3 && objects->topLevelItem(0)->childCount()==1 && objects->topLevelItem(2)->childCount()==1,Wait);
        QCOMPARE(objects->topLevelItem(2)->child(0)->text(0),QString("Codes (view)"));
        objects->setCurrentItem(objects->topLevelItem(0)->child(0));auto *columns=bench.window->findChild<QPushButton *>("editTableSchema");QTRY_VERIFY_WITH_TIMEOUT(columns->isEnabled(),Wait);
        const auto change=[&](std::function<void(QTableWidget *)> edit){
            Steps steps({[&](QWidget *modal){if(modal->objectName()!="tableDefinitionDialog")return false;edit(modal->findChild<QTableWidget *>("columnDefinitions"));static_cast<QDialog *>(modal)->accept();return true;},
                [](QWidget *modal){auto *box=qobject_cast<QInputDialog *>(modal);if(!box)return false;box->accept();return true;},
                [](QWidget *modal){if(modal->objectName()!="tableSchemaReview")return false;modal->findChild<QDialogButtonBox *>()->button(QDialogButtonBox::Apply)->click();return true;}});
            columns->click();QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);};
        // A rename is followed.
        auto count=bench.ready->count();change([](QTableWidget *table){table->item(1,0)->setText("Area");});OK(bench.committed(count));QCOMPARE(bench.notice(),QString("Renamed Region to Area. 1 view updated."));
        // Deleting the column asks, and so does dropping the table.
        QTRY_VERIFY_WITH_TIMEOUT(objects->topLevelItemCount()==3 && objects->topLevelItem(0)->childCount()==1 && columns->isEnabled(),Wait);
        change([](QTableWidget *table){table->removeRow(1);});auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Changing the columns of the table affects 1 view"));
        OK(bench.fix(dialog,"Codes"));OK(bench.saved(dialog));QCOMPARE(bench.sql("Codes"),QString("SELECT Code FROM Orders"));
        auto *drop=bench.window->findChild<QPushButton *>("dropTable");QTRY_VERIFY_WITH_TIMEOUT(drop->isEnabled() && objects->topLevelItemCount()==3,Wait);
        {Steps steps({yes()});drop->click();}
        dialog=bench.prompt();OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Dropping the table affects 1 view"));OK(bench.cancelled(dialog));QCOMPARE(bench.catalog()["tables"].toArray().size(),1);
    }

    void undoAndRedoAskToo() {
        // Undo restores data and views together, so only a handler can make it break a view. This one writes a name that is in both sources.
        Bench bench;OK(bench.start());bench.window.reset();bench.handler=bench.temp.filePath("handler.py");
        QFile code(bench.handler);QVERIFY(code.open(QIODevice::WriteOnly));code.write("def on_change(context, changes):\n    for change in changes:\n"
            "        if change.get('action') in ('undo', 'redo') and (change.get('row'), change.get('col')) == (10, 1):\n            context.set(change['sheet'], 1, 5, 'Name')\n\n\n"
            "def on_table_structure(context, event):\n    pass\n\n\ndef on_structure(context, event):\n    pass\n");code.close();
        bench.open("views.dhwb");OK(bench.failure.isEmpty());bool made=false;
        for(int attempt=0;attempt<6 && !made;++attempt){const auto finished=bench.finished->count(),count=bench.ready->count();QVERIFY(!bench.window->submit(cellsEdit({{"7"}},10,1)).isEmpty());
            QTRY_VERIFY_WITH_TIMEOUT(bench.finished->count()>finished,Wait);made=bench.finished->last().at(0).toBool();if(made)OK(bench.committed(count));else OK(bench.settle());}
        OK(made);const auto before=bench.everything();const QString fix="SELECT People.Name, sum(Qty) AS Qty FROM Sales JOIN People USING (Code) GROUP BY People.Name";
        // A handler starts a process and has a few seconds. On a busy computer that can fail, and then the edit is simply made again.
        const auto ask=[&](const char *action)->ViewReviewDialog * {
            for(int attempt=0;attempt<6;++attempt) {
                const auto finished=bench.finished->count();bench.trigger(action);
                QTest::qWaitFor([&]{return bench.window->findChild<ViewReviewDialog *>() || bench.finished->count()>finished;},Wait);
                if(bench.finished->count()==finished)return bench.prompt();
                bench.settle();if(!bench.issues().contains("timed out"))return nullptr;
            }
            return nullptr;};
        const auto fixed=[&](const char *action) {
            for(int attempt=0;attempt<6;++attempt) {
                auto *dialog=ask(action);if(!dialog || !bench.rewrite(dialog,"Joined",fix))return false;
                const auto finished=bench.finished->count(),count=bench.ready->count();bench.save(dialog)->click();
                QTest::qWaitFor([&]{return bench.finished->count()>finished;},Wait);if(bench.finished->last().at(0).toBool())return bench.committed(count);
                bench.settle();if(!bench.issues().contains("timed out"))return false;
            }
            return false;};
        auto *dialog=ask("undoAction");OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Undo affects 1 view"));
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);QVERIFY(bench.window->findChild<QAction *>("undoAction")->isEnabled());
        OK(fixed("undoAction"));QCOMPARE(bench.source(10,1),QString());QCOMPARE(bench.source(1,5),QString("Name"));QCOMPARE(bench.sql("Joined"),fix);
        // Redo puts the old SQL of the view back, and the handler writes the name again.
        dialog=ask("redoAction");OK(dialog);QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Redo affects 1 view"));OK(bench.cancelled(dialog));
        OK(fixed("redoAction"));QCOMPARE(bench.source(10,1),QString("7"));QCOMPARE(bench.sql("Joined"),fix);
    }

    // ---- Large edits, stale answers, other programs ----
    void aLargeEditAsksInTheBackground() {
        Bench bench;OK(bench.start());
        Rows block;for(int row=0;row<5000;++row)block.append(QStringList{"1","2"});
        for(int part=0;part<3;++part)OK(bench.prepare({cellsEdit(block,10+part*5000,11)}));
        const auto before=bench.everything();bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});
        QMessageBox *large=nullptr;QTRY_VERIFY_WITH_TIMEOUT((large=bench.window->findChild<QMessageBox *>("largeStructureReview")) && large->isVisible(),Wait);
        large->findChild<QPushButton *>("confirmLargeStructure")->click();
        // The review arrives with the status of the background edit.
        auto *dialog=bench.prompt();OK(dialog);QVERIFY(bench.window->findChild<QPushButton *>("cancelLargeStructure")->isHidden());
        OK(bench.cancelled(dialog));QCOMPARE(bench.everything(),before);
        bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});QTRY_VERIFY_WITH_TIMEOUT((large=bench.window->findChild<QMessageBox *>("largeStructureReview")) && large->isVisible(),Wait);
        large->findChild<QPushButton *>("confirmLargeStructure")->click();dialog=bench.prompt();OK(dialog);
        OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"ByRegion","SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1"));OK(bench.saved(dialog));
        QCOMPARE(bench.sql("Lines"),QString("SELECT Code, Qty FROM Sales"));QCOMPARE(bench.source(1,2),QString("Qty"));QVERIFY(!bench.window->findChild<QAction *>("undoAction")->isEnabled());
    }
    void anEditTooLargeForUndoAsksForEveryAction() {
        Bench bench;OK(bench.smallHistory());OK(bench.start());const auto before=bench.everything();QMessageBox *large=nullptr;
        const auto asked=[&]{return (large=bench.window->findChild<QMessageBox *>("largeStructureReview")) && large->isVisible();};
        const auto rename=[&]{bench.trigger("renameSheetAction",{input("Deals")});};
        rename();QTRY_VERIFY_WITH_TIMEOUT(asked(),Wait);QVERIFY2(large->text().startsWith("Renaming the sheet is too large for the Undo history."),qPrintable(large->text()));
        QCOMPARE(large->defaultButton(),large->button(QMessageBox::Cancel));auto finished=bench.finished->count();large->button(QMessageBox::Cancel)->click();
        QTRY_VERIFY_WITH_TIMEOUT(bench.finished->count()>finished,Wait);OK(bench.settle());QCOMPARE(bench.everything(),before);
        rename();QTRY_VERIFY_WITH_TIMEOUT(asked(),Wait);auto count=bench.ready->count();large->findChild<QPushButton *>("confirmLargeStructure")->click();OK(bench.committed(count));
        QCOMPARE(bench.info()["sheets"].toArray().first().toObject()["name"].toString(),QString("Deals"));QVERIFY(!bench.window->findChild<QAction *>("undoAction")->isEnabled());
        // A typed name that views follow asks too, and Cancel shows the stored name again.
        const auto renamed=bench.everything();bench.type(1,2,"Area");QTRY_VERIFY_WITH_TIMEOUT(asked(),Wait);QVERIFY2(large->text().startsWith("This edit is too large"),qPrintable(large->text()));
        finished=bench.finished->count();large->button(QMessageBox::Cancel)->click();QTRY_VERIFY_WITH_TIMEOUT(bench.finished->count()>finished,Wait);OK(bench.settle());
        QCOMPARE(bench.everything(),renamed);QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChild<QLineEdit *>("source")->text(),QString("Region"),Wait);
        // An edit can need both answers. The fixes are not asked for twice.
        bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"ByRegion","SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1"));
        bench.save(dialog)->click();QTRY_VERIFY_WITH_TIMEOUT(asked(),Wait);QCOMPARE(bench.everything(),renamed);count=bench.ready->count();large->findChild<QPushButton *>("confirmLargeStructure")->click();OK(bench.committed(count));
        QCOMPARE(bench.sql("Lines"),QString("SELECT Code, Qty FROM Sales"));
    }
    void aWorkbookThatChangedMeanwhileKeepsTheFixes() {
        Bench bench;OK(bench.start());bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);
        const QString mine="SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1";
        OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"ByRegion",mine));
        // Another client saves something in between.
        const auto other=bench.request("/operations",{{"action","edit"},{"sheet",bench.window->model()->sheet()},{"operation_id","other"},{"expected_state",bench.info()["state"]},{"cells",cellsEdit({{"7"}},30,1)["cells"]}});
        QCOMPARE(other["outcome"].toString(),QString("committed"));const auto before=bench.everything();
        const auto count=bench.ready->count();bench.save(dialog)->click();OK(bench.committed(count));QVERIFY(!bench.finished->last().at(0).toBool());
        QVERIFY2(bench.notice().startsWith("The workbook changed while you were fixing the views. Nothing was saved."),qPrintable(bench.notice()));
        QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChildren<ViewReviewDialog *>().size(),0,Wait);QCOMPARE(bench.everything(),before);
        // The same edit again starts with the fixes that were made.
        bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});dialog=bench.prompt();OK(dialog);
        QVERIFY(dialog->findChild<QLabel *>("viewReviewNotice")->isVisible());QTRY_VERIFY_WITH_TIMEOUT(bench.save(dialog)->isEnabled(),Wait);
        OK(bench.saved(dialog));QCOMPARE(bench.sql("ByRegion"),mine);undoesInOneStep(bench,before);
    }
    void aReviewTheServiceForgotIsReadAgain() {
        Bench bench;OK(bench.start());const auto before=bench.everything();bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);
        OK(bench.fix(dialog,"Lines"));
        // The service remembers a limited number of reviews. Many others push this one out.
        const auto sheet=bench.window->model()->sheet(),state=bench.info()["state"].toString();
        for(int i=0;i<70;++i) {
            const auto reply=bench.request("/operations",{{"action","edit"},{"sheet",sheet},{"operation_id",QString("ask-%1").arg(i)},{"expected_state",state},
                {"cells",QJsonArray{QJsonObject{{"row",1},{"col",2},{"clear_input",true}},QJsonObject{{"row",1},{"col",5},{"source",QString("N%1").arg(i)},{"kind","auto"}}}}});
            QCOMPARE(reply["code"].toString(),QString("VIEW_REVIEW_REQUIRED"));
        }
        const auto digest=dialog->answer()["digest"].toString();
        QCOMPARE(bench.request("/views/review",{{"digest",digest},{"fixes",QJsonArray()}})["code"].toString(),QString("STALE_REVIEW"));
        OK(bench.rewrite(dialog,"ByRegion","SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1") || bench.failure.contains("The views changed"));bench.failure.clear();
        // The text that was typed is still there. Using it again works.
        if(auto *editor=dialog->findChild<ViewSqlDialog *>();editor && editor->isVisible()) {
            QVERIFY(editor->sql().startsWith("SELECT Code AS Region"));QTRY_VERIFY_WITH_TIMEOUT(editor->findChild<QPushButton *>("useViewSql")->isEnabled() && !bench.checking(dialog),Wait);
            editor->findChild<QPushButton *>("useViewSql")->click();
        }
        QTRY_VERIFY_WITH_TIMEOUT(bench.save(dialog)->isEnabled(),Wait);QVERIFY(dialog->findChild<QLabel *>("viewReviewNotice")->isVisible());
        QCOMPARE(bench.everything(),before);OK(bench.saved(dialog));QCOMPARE(bench.sql("Lines"),QString("SELECT Code, Qty FROM Sales"));undoesInOneStep(bench,before);
    }
    void theServiceCanStopWhileThePromptIsOpen() {
        Bench bench;OK(bench.start());bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);
        auto *service=bench.window->findChild<QProcess *>();if(!service)QSKIP("The service process cannot be reached from here");
        service->kill();QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChildren<ViewReviewDialog *>().size(),0,Wait);QVERIFY(bench.status().startsWith("Service stopped"));
    }
    void whatTheUserTypedSurvivesAStoppedService() {
        Bench bench;OK(bench.start());const auto before=bench.everything();
        // Every view needs a fix. One is chosen, one is written, and one is only half written.
        bench.type(1,1,"Region");auto *dialog=bench.prompt();OK(dialog);const QString mine="SELECT Region2, Qty FROM Sales",half="SELECT Name, 0 AS Qty FROM Peop";
        OK(bench.fix(dialog,"ByRegion"));OK(bench.rewrite(dialog,"Lines",mine));
        bench.button(dialog,"Joined","editAffectedView")->click();auto *editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor);editor->findChild<QPlainTextEdit *>("viewSqlText")->setPlainText(half);
        bench.window->findChild<QProcess *>()->kill();QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChildren<ViewReviewDialog *>().size(),0,Wait);QTRY_VERIFY_WITH_TIMEOUT(bench.status().startsWith("Service stopped"),Wait);
        QVERIFY(bench.issues().contains("The service stopped before you answered. Nothing was saved."));
        const auto count=bench.ready->count();bench.trigger("restartServiceAction");OK(bench.committed(count));QCOMPARE(bench.everything(),before);
        auto *line=bench.window->findChild<QLineEdit *>("source");QCOMPARE(line->text(),QString("Region"));QVERIFY(line->isModified());QVERIFY(bench.status().startsWith("Recovered draft"));
        QCOMPARE(bench.notice(),QString("Your fixes for the views were not saved, and nothing has changed. Make the edit again: the fixes will be filled in."));
        // The same edit again
        {Steps steps({yes()});line->setFocus();QTest::keyClick(line,Qt::Key_Return);if(!steps.finished())QTest::qWait(200);}
        dialog=bench.prompt();OK(dialog);QTRY_VERIFY_WITH_TIMEOUT(bench.listed(dialog)["Lines"].startsWith("Fixed"),Wait);QVERIFY(bench.listed(dialog)["ByRegion"].startsWith("Fixed"));
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewNotice")->accessibleName(),QString("The fixes from your last attempt are filled in. Look at them before you save. The SQL that you typed is still there. Choose Edit view to go on with it."));
        bench.button(dialog,"Joined","editAffectedView")->click();editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor);QCOMPARE(editor->sql(),half);editor->reject();
        OK(bench.rewrite(dialog,"Joined",half+"le"));OK(bench.saved(dialog));QCOMPARE(bench.sql("Lines"),mine);QCOMPARE(bench.source(1,1),QString("Region"));QCOMPARE(bench.notice(),QString("3 views fixed."));
    }

    // ---- Answers that come late, or not at all ----
    void aLateAnswerOnlyReachesAnOwnerThatStillExists() {
        // The dialogs ask this way. The tests below close them, but reading freed memory does not always show.
        Bench bench;OK(bench.slow());OK(bench.start(false));QStringList reached;auto *gone=new QObject;QObject stays;
        bench.hold();for(auto *owner:{gone,&stays})bench.client()->requestFor(owner,bench.base()+"/views/read",{{"view","None"},{"expected_state","x"}},[&,owner](QJsonObject result,QString){reached.append((owner==&stays?"stays ":"gone ")+result["code"].toString());});
        QTest::qWait(100);QVERIFY(reached.isEmpty());delete gone;OK(bench.release(2));QTRY_COMPARE_WITH_TIMEOUT(reached,QStringList("stays STALE_STATE"),Wait);
    }
    void aCheckCanBeAnsweredAfterThePromptIsGone() {
        Bench bench;OK(bench.slow());OK(bench.start());const auto before=bench.everything();
        const auto ask=[&]{bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});return bench.prompt();};
        // A quick fix
        auto *dialog=ask();OK(dialog);bench.hold();bench.button(dialog,"Lines","quickFixView")->click();QVERIFY(bench.checking(dialog));QPointer<ViewReviewDialog> open(dialog);
        OK(bench.cancelled(dialog));QTRY_VERIFY_WITH_TIMEOUT(!open,Wait);OK(bench.release());QTest::qWait(50);QCOMPARE(bench.everything(),before);
        // SQL that was just written. Cancel while its editor is open, and right after it was closed.
        for(const bool close:{false,true}) {
            dialog=ask();OK(dialog);open=dialog;bench.button(dialog,"Lines","editAffectedView")->click();auto *editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor);
            editor->findChild<QPlainTextEdit *>("viewSqlText")->setPlainText("SELECT Code FROM Sales");bench.hold();editor->findChild<QPushButton *>("useViewSql")->click();QVERIFY(bench.checking(dialog));
            if(close)editor->reject();
            const auto finished=bench.finished->count();dialog->reject();QTRY_VERIFY_WITH_TIMEOUT(bench.finished->count()>finished && !open,Wait);
            OK(bench.release());QTest::qWait(50);OK(bench.settle());QCOMPARE(bench.everything(),before);
        }
        // The SQL of a view that was too long for the review
        dialog=new ViewReviewDialog(bench.client(),bench.base(),{{"action","edit"},{"expected_state",bench.info()["state"]}},{},bench.window.get());open=dialog;
        dialog->setReview({{"digest",QString(64,'0')},{"views",QJsonArray{QJsonObject{{"view",bench.id("views","Lines")},{"name","Lines"},{"status","needs_fix"},{"problem","Too long"},{"sql",QJsonValue::Null},{"fixes",QJsonArray{"edit"}}}}}});
        dialog->open();bench.hold();bench.button(dialog,"Lines","editAffectedView")->click();dialog->close();delete dialog;OK(bench.release());QTest::qWait(50);
        // One that is only hidden must not open an editor either, for example while its fixes are being saved.
        dialog=new ViewReviewDialog(bench.client(),bench.base(),{{"action","edit"},{"expected_state",bench.info()["state"]}},{},bench.window.get());
        dialog->setReview({{"digest",QString(64,'0')},{"views",QJsonArray{QJsonObject{{"view",bench.id("views","Lines")},{"name","Lines"},{"status","needs_fix"},{"problem","Too long"},{"sql",QJsonValue::Null},{"fixes",QJsonArray{"edit"}}}}}});
        dialog->open();bench.hold();bench.button(dialog,"Lines","editAffectedView")->click();dialog->accept();OK(bench.release());QTest::qWait(50);QVERIFY(!dialog->findChild<ViewSqlDialog *>());delete dialog;
        QCOMPARE(bench.everything(),before);
    }
    void closingTheEditorDuringItsCheckDoesNotUseTheSql() {
        Bench bench;OK(bench.slow());OK(bench.start());bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);
        const QString mine="SELECT Code FROM Sales";
        const auto writeAndClose=[&]{
            bench.button(dialog,"Lines","editAffectedView")->click();auto *editor=dialog->findChild<ViewSqlDialog *>();if(!editor)return false;
            editor->findChild<QPlainTextEdit *>("viewSqlText")->setPlainText(mine);editor->findChild<QPushButton *>("useViewSql")->click();
            if(!bench.checking(dialog))return false;
            QTest::keyClick(editor,Qt::Key_Escape);return QTest::qWaitFor([&]{return !dialog->findChild<ViewSqlDialog *>();},Wait);};
        bench.hold();QVERIFY(writeAndClose());QVERIFY(!bench.checking(dialog));QCOMPARE(qobject_cast<QPushButton *>(dialog->focusWidget())->accessibleName(),QString("Edit view Lines"));
        OK(bench.release());QTest::qWait(50);QVERIFY(bench.listed(dialog)["Lines"].startsWith("Needs a fix"));QVERIFY(dialog->answer()["fixes"].toArray().isEmpty());
        // The text is still there. A fix that was chosen before, and whose check the SQL replaced, still counts.
        bench.button(dialog,"Lines","editAffectedView")->click();QCOMPARE(dialog->findChild<ViewSqlDialog *>()->sql(),mine);dialog->findChild<ViewSqlDialog *>()->reject();QTRY_VERIFY_WITH_TIMEOUT(!dialog->findChild<ViewSqlDialog *>(),Wait);
        bench.hold();bench.button(dialog,"Lines","quickFixView")->click();QVERIFY(writeAndClose());QVERIFY(bench.checking(dialog));
        OK(bench.release(3));QTRY_COMPARE_WITH_TIMEOUT(bench.listed(dialog)["Lines"],QString("Fixed | The view no longer shows Region."),Wait);
        QCOMPARE(dialog->answer()["fixes"].toArray().size(),1);OK(bench.cancelled(dialog));
    }
    void aCheckCanBeAnsweredAfterSaveViewIsGone() {
        Bench bench;OK(bench.slow());OK(bench.start());OK(bench.sqlPage());auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");auto *save=bench.window->findChild<QPushButton *>("saveAsView");
        const auto count=bench.catalog()["views"].toArray().size();
        sql->setPlainText("SELECT Code, 'first' AS Which FROM Sales");bench.hold("first");
        {Steps steps({[](QWidget *modal){auto *text=modal->findChild<QLabel *>("saveViewResult");if(!text || !text->accessibleName().startsWith("Checking"))return false;static_cast<QDialog *>(modal)->reject();return true;}});
            save->click();QVERIFY(steps.finished());}
        // The next dialog has the same place in memory. The old answer must not become its own.
        sql->setPlainText("SELECT Name FROM People");QString shown;bool released=false;
        {Steps steps({[&](QWidget *modal){auto *text=modal->findChild<QPlainTextEdit *>("savedViewSql");
            if(auto *result=modal->findChild<QLabel *>("saveViewResult"))shown=result->accessibleName();
            if(!text || text->toPlainText().isEmpty())return false;
            if(!released){released=true;const auto before=bench.answers->count();bench.letGo();QTest::qWaitFor([&]{return bench.answers->count()>before;},Wait);QTest::qWait(50);}
            shown=text->toPlainText();static_cast<QDialog *>(modal)->reject();return true;}});
            save->click();QVERIFY2(steps.finished(),qPrintable(shown));}
        QCOMPARE(shown,QString("SELECT Name FROM People"));QCOMPARE(bench.catalog()["views"].toArray().size(),count);
    }
    void aCheckCanBeAnsweredAfterTheJobPromptIsGone() {
        Bench bench;OK(bench.slow());OK(bench.start());const auto before=bench.everything();
        QFile csv(bench.temp.filePath("export.csv"));QVERIFY(csv.open(QIODevice::WriteOnly));for(const auto &line:Reordered)csv.write(line.join(',').toUtf8()+'\n');csv.close();
        int phase=0;QString question;QElapsedTimer since;since.start();
        QTimer steps;steps.setInterval(20);connect(&steps,&QTimer::timeout,this,[&]{
            auto *dialog=bench.window->findChild<QDialog *>("operationJobsDialog");if(!dialog || !dialog->isVisible())return;
            if(since.elapsed()>3*Wait){for(auto *open:bench.window->findChildren<QDialog *>())if(open->isVisible())open->reject();return;}
            auto *start=dialog->findChild<QPushButton *>("startOperationJob");auto *prompt=dialog->findChild<ViewReviewDialog *>();auto *box=QApplication::activeModalWidget();
            if(phase==0){phase=1;dialog->findChild<QLineEdit *>("operationJobSource")->setText(csv.fileName());dialog->findChild<QPushButton *>("prepareOperationJob")->click();}
            else if(phase==1 && dialog->findChild<QPlainTextEdit *>("operationJobReport")->toPlainText().contains("\"prepared\"")){phase=2;QTimer::singleShot(0,start,&QPushButton::click);}
            else if(phase==2 && box && box->objectName()=="operationJobExecutionReview"){phase=3;qobject_cast<QMessageBox *>(box)->button(QMessageBox::Yes)->click();}
            else if(phase==3 && prompt && prompt->isVisible() && !Bench::checking(prompt)) {
                bench.hold();prompt->findChild<QPushButton *>("matchAllByName")->click();if(Bench::checking(prompt)){phase=4;prompt->findChild<QPushButton *>("cancelViewReview")->click();}}
            else if(phase==4 && !prompt){phase=5;bench.letGo();}
            else if(phase==5 && bench.answers->count()>0){phase=6;QTimer::singleShot(50,dialog,[&,dialog]{question=dialog->findChild<QLabel *>("operationJobQuestion")->text();phase=7;dialog->reject();});}
        });
        steps.start();bench.trigger("operationJobsAction");steps.stop();
        QCOMPARE(phase,7);QVERIFY2(question.startsWith("The job stopped at a batch that saved views cannot follow."),qPrintable(question));OK(bench.settle());QCOMPARE(bench.everything(),before);
    }
    void aFailedReadOfTheViewsIsRepeated() {
        Bench bench;OK(bench.slow());OK(bench.start());OK(bench.sqlPage());
        // Both lists fail twice: that of the window and that of the SQL page.
        bench.failReads(4);OK(bench.view("Late","SELECT Code FROM Sales"));QCOMPARE(bench.failuresLeft(),0);
        QCOMPARE(bench.window->sqlCatalog()["views"].toArray().size(),5);OK(bench.listed());QVERIFY(bench.item("Late"));QCOMPARE(bench.issues(),QString());
        OK(bench.sheets());QString text;bench.rows(3,1);
        bench.trigger("deleteRowsAction",{[&](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box)return false;text=box->text();box->button(QMessageBox::Cancel)->click();return true;}});
        QVERIFY2(text.contains("You can undo it."),qPrintable(text));
        // One that keeps failing is given up, and the user hears of it.
        bench.failReads(1000);const auto count=bench.ready->count();QVERIFY(!bench.window->submit(Bench::saveView("Later","SELECT Code FROM Sales")).isEmpty());
        QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>count,Wait);QTRY_VERIFY_WITH_TIMEOUT(bench.issues().contains("The catalog was busy"),Wait);bench.failReads(0);
        OK(bench.view("Last","SELECT Code FROM Sales"));QCOMPARE(bench.window->sqlCatalog()["views"].toArray().size(),7);
    }

    // ---- Keyboard and accessibility ----
    void thePromptWorksWithTheKeyboardAlone() {
        Bench bench;OK(bench.start());bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);
        dialog->activateWindow();const auto focus=[&]{return qobject_cast<QPushButton *>(dialog->focusWidget());};
        const auto tabTo=[&](QWidget *from,QPushButton *wanted){for(int i=0;i<20 && from->window()->focusWidget()!=wanted;++i)QTest::keyClick(from->window()->focusWidget(),Qt::Key_Tab);return from->window()->focusWidget()==wanted;};
        // The first decision has the focus. Every button says which view it is for, and what is wrong with it.
        QVERIFY(focus());const auto first=focus()->accessibleName();QVERIFY2(first.startsWith("Edit view "),qPrintable(first));QVERIFY(focus()->accessibleDescription().startsWith("Needs a fix. "));
        auto *remove=bench.button(dialog,"Lines","quickFixView");QCOMPARE(remove->accessibleName(),QString("Remove Region from view Lines"));QVERIFY(tabTo(dialog,remove));
        QTest::keyClick(remove,Qt::Key_Space);QTRY_VERIFY_WITH_TIMEOUT(!bench.checking(dialog) && focus() && focus()->accessibleName()=="Edit view ByRegion",Wait);
        QTest::keyClick(focus(),Qt::Key_Return);auto *editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor && editor->isVisible());editor->activateWindow();QTRY_COMPARE_WITH_TIMEOUT(QApplication::activeWindow(),editor,Wait);
        auto *sql=editor->findChild<QPlainTextEdit *>("viewSqlText");QCOMPARE(editor->focusWidget(),sql);
        // SQL that does not work stays, with the reason and the cursor at the place.
        QTest::keyClick(sql,Qt::Key_A,Qt::ControlModifier);QTest::keyClicks(sql,"SELECT Region FROM Sales");QTest::keyClick(sql,Qt::Key_Return,Qt::ControlModifier);
        auto *status=editor->findChild<QLabel *>("viewSqlStatus");QTRY_COMPARE_WITH_TIMEOUT(status->accessibleName(),QString("This SQL does not work: There is no column Region."),Wait);QCOMPARE(sql->textCursor().position(),7);
        // Escape closes the editor only, and the text comes back.
        QTest::keyClick(sql,Qt::Key_Escape);QTRY_VERIFY_WITH_TIMEOUT(!dialog->findChild<ViewSqlDialog *>(),Wait);QVERIFY(dialog->isVisible());
        QTest::keyClick(focus(),Qt::Key_Return);editor=dialog->findChild<ViewSqlDialog *>();QVERIFY(editor);sql=editor->findChild<QPlainTextEdit *>("viewSqlText");QCOMPARE(sql->toPlainText(),QString("SELECT Region FROM Sales"));
        QTest::keyClick(sql,Qt::Key_A,Qt::ControlModifier);QTest::keyClicks(sql,"SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1");
        // Return on a name inserts it, and does nothing else.
        auto *columns=editor->findChild<QTreeWidget *>("viewSqlColumns");columns->setCurrentItem(columns->findItems("Sales",Qt::MatchStartsWith).value(0));QVERIFY(columns->currentItem());const auto written=sql->toPlainText();
        QTest::keyClick(columns,Qt::Key_Return);QCOMPARE(sql->toPlainText(),written+"\"Sales\"");QVERIFY(!sql->isReadOnly());sql->setPlainText(written);
        // Tab leaves the editor for the buttons.
        auto *use=editor->findChild<QPushButton *>("useViewSql");QVERIFY(tabTo(editor,use));QTest::keyClick(use,Qt::Key_Space);
        QTRY_VERIFY_WITH_TIMEOUT(bench.save(dialog)->isEnabled() && dialog->focusWidget()==bench.save(dialog),Wait);
        const auto count=bench.ready->count();QTest::keyClick(bench.save(dialog),Qt::Key_Return);OK(bench.committed(count));QCOMPARE(bench.sql("Lines"),QString("SELECT Code, Qty FROM Sales"));
        // Escape in the prompt is Cancel.
        bench.columns(1,1);bench.trigger("deleteColumnsAction",{yes()});dialog=bench.prompt();OK(dialog);const auto state=bench.info().value("state");
        QTest::keyClick(dialog->focusWidget(),Qt::Key_Escape);QTRY_VERIFY_WITH_TIMEOUT(bench.status().startsWith("Cancelled"),Wait);QCOMPARE(bench.info()["state"],state);
    }

    // ---- Views in the SQL editor ----
    void viewsAreSavedOpenedEditedRenamedAndDeleted() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit(Sales)));OK(bench.edit({{"action","source_save"},{"name","Sales"},{"reference","Sheet1!A1:E4"}}));OK(bench.sqlPage());
        auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");auto *name=bench.window->findChild<QLabel *>("savedQueryName");auto *status=bench.window->findChild<QLabel *>("queryStatus");
        const auto button=[&](const char *key){return bench.window->findChild<QPushButton *>(key);};
        // Create, with the columns, the warning and the SQL that is saved.
        sql->setPlainText("SELECT * FROM Sales LIMIT 2");QTRY_VERIFY_WITH_TIMEOUT(button("saveAsView")->isEnabled(),Wait);QString details,stored;auto count=bench.ready->count();
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;auto *save=modal->findChild<QPushButton *>("confirmSaveView");auto *line=modal->findChild<QLineEdit *>("viewName");
            if(line->text()!="All")line->setText("All");
            if(!save->isEnabled())return false;
            details=modal->findChild<QLabel *>("saveViewResult")->accessibleName();stored=modal->findChild<QPlainTextEdit *>("savedViewSql")->toPlainText();save->click();return true;}});
        button("saveAsView")->click();OK(bench.committed(count));}
        QVERIFY2(details.startsWith("7 columns: _row, Code, Region, Qty, Total, Note, _errors.\nReads: Sales.\nWarning: "),qPrintable(details));QVERIFY(stored.startsWith("SELECT ") && !stored.contains('*'));
        QCOMPARE(name->text(),QString("View: All"));QTRY_COMPARE_WITH_TIMEOUT(sql->toPlainText(),stored,Wait);QVERIFY(status->text().startsWith("Saved view All."));QVERIFY(!bench.queries()->hasUnsavedDefinition());OK(bench.listed());
        // Its rows, and another view that reads it.
        QTRY_VERIFY_WITH_TIMEOUT(button("runQuery")->isEnabled(),Wait);button("runQuery")->click();QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChild<QTableWidget *>("queryResults")->rowCount(),2,Wait);
        OK(bench.view("Top","SELECT Region FROM \"All\""));OK(bench.listed());bench.schema()->setCurrentItem(bench.item("All"));
        QCOMPARE(bench.window->findChild<QLabel *>("schemaDetails")->accessibleName(),QString("Used by 1 view: Top"));
        bench.item("All")->setExpanded(true);QCOMPARE(bench.item("All")->child(bench.item("All")->childCount()-1)->text(0),QString("Used by Top"));
        // Change the open view. The view that reads it needs a fix, which commits with it.
        sql->setPlainText("SELECT Code FROM Sales");count=bench.ready->count();
        {Steps steps({press("saveViewDialog","confirmSaveView")});button("saveView")->click();QVERIFY(steps.finished());}
        auto *dialog=bench.prompt();OK(dialog);QCOMPARE(bench.listed(dialog),(QMap<QString,QString>{{"Top","Needs a fix | Shows Region."}}));
        QVERIFY(bench.cancelled(dialog));QCOMPARE(sql->toPlainText(),QString("SELECT Code FROM Sales"));QVERIFY(status->text().startsWith("Cancelled."));QCOMPARE(bench.sql("All"),stored);
        {Steps steps({press("saveViewDialog","confirmSaveView")});button("saveView")->click();}
        dialog=bench.prompt();OK(dialog);OK(bench.rewrite(dialog,"Top","SELECT Code FROM \"All\""));OK(bench.saved(dialog));QCOMPARE(bench.sql("All"),QString("SELECT Code FROM Sales"));
        // Rename. Top follows.
        OK(bench.listed());count=bench.ready->count();
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;auto *line=modal->findChild<QLineEdit *>("viewName");if(line->text()!="Codes")line->setText("Codes");
            auto *save=modal->findChild<QPushButton *>("confirmSaveView");if(!save->isEnabled())return false;details=modal->findChild<QLabel *>("saveViewResult")->accessibleName();save->click();return true;}});
        button("renameView")->click();OK(bench.committed(count));}
        QCOMPARE(details,QString("Views that read this one are updated too: Top."));QVERIFY(bench.sql("Top").contains("Codes"));QTRY_COMPARE_WITH_TIMEOUT(name->text(),QString("View: Codes"),Wait);
        // Delete, together with the view that reads it.
        OK(bench.listed());QString question;
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="deleteViewReview")return false;question=static_cast<QMessageBox *>(modal)->text();modal->findChild<QPushButton *>("confirmDeleteView")->click();return true;}});button("deleteView")->click();}
        QVERIFY(question.contains("Views that read it: Top."));dialog=bench.prompt();OK(dialog);OK(bench.fix(dialog,"Top"));OK(bench.saved(dialog));QCOMPARE(bench.info()["views"].toArray().size(),0);
        QCOMPARE(name->text(),QString("Unsaved SQL"));QCOMPARE(sql->toPlainText(),QString("SELECT Code FROM Sales"));bench.queries()->discardDefinition();
    }
    void aSavedQueryBecomesAView() {
        Bench bench;OK(bench.start(false));OK(bench.edit({{"action","table_create"},{"name","Orders"},{"columns",QJsonArray{QJsonObject{{"name","Code"}}}}}));
        const auto reviewed=bench.request("/queries/preview",{{"name","All codes"},{"sql","SELECT Code FROM Orders"},{"parameters",QJsonArray()},{"defaults",QJsonObject()},{"expected_state",bench.info()["state"]}});
        auto save=reviewed["source_request"].toObject();save["action"]="query_save";save["review_digest"]=reviewed["review_digest"];save.remove("expected_state");OK(bench.edit(save));
        OK(bench.sqlPage());bench.queries()->loadSavedQuery(bench.catalog()["queries"].toArray().first().toObject()["id"].toString());
        auto *button=bench.window->findChild<QPushButton *>("saveAsView");QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChild<QLabel *>("savedQueryName")->text()=="All codes" && button->isEnabled(),Wait);
        const auto count=bench.ready->count();QString name;
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;auto *convert=modal->findChild<QCheckBox *>("convertSavedQuery");if(!convert->isVisible())return false;
            if(!convert->isChecked()){name=modal->findChild<QLineEdit *>("viewName")->text();convert->setChecked(true);}
            auto *confirm=modal->findChild<QPushButton *>("confirmSaveView");if(!confirm->isEnabled())return false;confirm->click();return true;}});
        button->click();OK(bench.committed(count));}
        QCOMPARE(name,QString("Allcodes"));QCOMPARE(bench.sql("Allcodes"),QString("SELECT Code FROM Orders"));QCOMPARE(bench.catalog()["queries"].toArray().size(),0);
        QVERIFY(bench.window->findChild<QLabel *>("queryStatus")->text().contains("It replaces the saved query."));
    }
    void sqlThatAViewCannotHoldIsExplained() {
        Bench bench;OK(bench.start());OK(bench.sqlPage());auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");auto *button=bench.window->findChild<QPushButton *>("saveAsView");QString text;
        const auto attempt=[&](const QString &query,const char *next){
            sql->setPlainText(query);QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),Wait);
            Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog")return false;text=modal->findChild<QLabel *>("saveViewResult")->accessibleName();if(!text.startsWith("This view cannot"))return false;
                auto *found=modal->findChild<QPushButton *>(next);if(!found->isVisible()){text="no "+QString(next);static_cast<QDialog *>(modal)->reject();return true;}found->click();return true;}});
            button->click();QVERIFY(steps.finished());};
        attempt("SELECT Code,\n Missing FROM Sales","showViewProblem");QCOMPARE(text,QString("This view cannot be saved: There is no column Missing."));QCOMPARE(sql->textCursor().position(),14);
        attempt("SELECT s.Qty, p.Name FROM Sales s FULL JOIN People p ON s.Code = p.Code","useSuggestedSql");QVERIFY2(text.contains("FULL JOIN"),qPrintable(text));
        QVERIFY(sql->toPlainText().contains("UNION ALL") && !sql->toPlainText().contains("FULL JOIN"));bench.queries()->discardDefinition();
    }

    // ---- Needs attention, restore, and a new range ----
    void aViewThatAnotherProgramChangedCanBeRestored() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();
        QCOMPARE(outside(path,"DROP VIEW Lines"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());
        auto *banner=bench.banner("viewAttentionBanner");QTRY_VERIFY_WITH_TIMEOUT(banner->isVisible(),Wait);QVERIFY2(banner->message().startsWith("View Lines needs attention: another program changed or deleted"),qPrintable(banner->message()));
        banner->findChild<QPushButton *>("showAttentionButton")->click();OK(bench.listed());QTRY_VERIFY_WITH_TIMEOUT(bench.schema()->currentItem() && bench.schema()->currentItem()->text(0)=="Lines (view, needs attention)",Wait);
        QVERIFY(bench.window->findChild<QLabel *>("schemaDetails")->accessibleName().contains("Restore the stored definition"));
        const auto count=bench.ready->count();bench.command("Lines","restoreViewAction",{yes()});OK(bench.failure.isEmpty());OK(bench.committed(count));OK(bench.listed());
        QTRY_VERIFY_WITH_TIMEOUT(bench.item("Lines") && bench.item("Lines")->text(0)=="Lines (view)",Wait);QVERIFY(banner->isHidden());QVERIFY(!bench.find("views","Lines")["altered"].toBool());
    }
    void aViewThatLostAColumnSaysWhyAndIsFixedInTheEditor() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();
        QCOMPARE(outside(path,"UPDATE cells SET source='',kind='auto' WHERE row=1 AND col=9"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());
        auto *banner=bench.banner("viewAttentionBanner");QTRY_VERIFY_WITH_TIMEOUT(banner->isVisible(),Wait);OK(bench.sqlPage());
        QCOMPARE(bench.item("Joined")->text(0),QString("Joined (view, needs attention)"));QCOMPARE(bench.item("Lines")->text(0),QString("Lines (view)"));
        bench.command("Joined","editViewSqlAction");auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");QTRY_VERIFY_WITH_TIMEOUT(sql->toPlainText().startsWith("SELECT Name"),Wait);
        QVERIFY(bench.window->findChild<QLabel *>("queryStatus")->text().startsWith("View Joined needs attention:"));
        sql->setPlainText("SELECT Column2 AS Name, sum(Qty) AS Qty FROM Sales JOIN People USING (Code) GROUP BY 1");const auto count=bench.ready->count();
        {Steps steps({press("saveViewDialog","confirmSaveView")});bench.window->findChild<QPushButton *>("saveView")->click();}
        OK(bench.committed(count));OK(bench.listed());QTRY_VERIFY_WITH_TIMEOUT(bench.item("Joined") && bench.item("Joined")->text(0)=="Joined (view)",Wait);QVERIFY(banner->isHidden());
    }
    void aViewWhoseColumnsAnotherProgramMovedIsSavedAgain() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();
        QCOMPARE(outside(path,"UPDATE cells SET source=CASE col WHEN 3 THEN 'Region' ELSE 'Qty' END WHERE row=1 AND col IN (2,3)"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());
        auto *banner=bench.banner("viewAttentionBanner");QTRY_VERIFY_WITH_TIMEOUT(banner->isVisible(),Wait);
        QVERIFY2(banner->message().startsWith("4 sources and views need attention: ") && banner->message().contains("Check the view and save it again."),qPrintable(banner->message()));
        auto *repair=bench.window->findChild<QPushButton *>("repairView");OK(bench.sqlPage());const auto sql=bench.sql("Lines");
        // Best only reads a view that needs attention, so there is nothing to save in it.
        bench.schema()->setCurrentItem(bench.item("Best"));QVERIFY(!repair->isVisible());bench.schema()->setCurrentItem(bench.item("Sales"));QVERIFY(!repair->isVisible());
        // From the notice: Show selects a view, and the button below the list does the rest.
        for(int left=3;left;--left) {
            QTRY_VERIFY_WITH_TIMEOUT(banner->isVisible(),Wait);banner->findChild<QPushButton *>("showAttentionButton")->click();
            QTRY_VERIFY_WITH_TIMEOUT(repair->isVisible() && repair->isEnabled(),Wait);QCOMPARE(repair->accessibleName(),QString("Check and save view ")+bench.schema()->currentItem()->data(0,Qt::UserRole).toString().remove('"'));
            QString note;const auto count=bench.ready->count();
            {Steps steps({[&](QWidget *modal){auto *save=modal->findChild<QPushButton *>("confirmSaveView");if(modal->objectName()!="saveViewDialog" || !save->isEnabled())return false;
                note=modal->findChild<QLabel *>("saveViewNote")->text();save->click();return true;}});
            repair->click();OK(bench.committed(count));}
            QVERIFY2(note.startsWith("This view needs attention. Check that the names in its SQL"),qPrintable(note));OK(bench.listed());
        }
        QTRY_VERIFY_WITH_TIMEOUT(banner->isHidden(),Wait);QVERIFY(!repair->isVisible());QCOMPARE(bench.sql("Lines"),sql);
        QCOMPARE(readBy(path,"Lines"),QString("[('c1', 2, 'West'), ('c1', 4, 'West'), ('c2', 3, 'East')]"));
    }
    void aJobThatViewsCannotFollowAsksAndGoesOn() {
        Bench bench;OK(bench.smallHistory());OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");
        QFile csv(bench.temp.filePath("export.csv"));QVERIFY(csv.open(QIODevice::WriteOnly));
        for(int i=0;i<Reordered.size();++i)csv.write(Reordered[i].join(',').toUtf8()+'\n');
        for(int i=0;i<300;++i)csv.write("c9,1,North,1,\n");
        csv.close();const auto before=bench.everything();
        // What each step sees, so that a failure outside of it can say so.
        QString summary,question,report,problem;int phase=0;bool cancelled=false;QElapsedTimer since;since.start();
        QTimer steps;steps.setInterval(20);connect(&steps,&QTimer::timeout,this,[&]{
            auto *dialog=bench.window->findChild<QDialog *>("operationJobsDialog");if(!dialog || !dialog->isVisible())return;
            auto *start=dialog->findChild<QPushButton *>("startOperationJob");report=dialog->findChild<QPlainTextEdit *>("operationJobReport")->toPlainText();const auto job=QJsonDocument::fromJson(report.toUtf8()).object();
            if(since.elapsed()>4*Wait){problem=QString("stopped in phase %1: ").arg(phase)+report;for(auto *open:bench.window->findChildren<QDialog *>())if(open->isVisible())open->reject();return;}
            auto *prompt=dialog->findChild<ViewReviewDialog *>();auto *box=QApplication::activeModalWidget();
            if(phase==0){phase=1;dialog->findChild<QLineEdit *>("operationJobSource")->setText(csv.fileName());dialog->findChild<QPushButton *>("prepareOperationJob")->click();}
            else if(phase==1 && job["status"]=="prepared"){phase=2;QTimer::singleShot(0,start,&QPushButton::click);}
            else if(phase==2 && box && box->objectName()=="operationJobExecutionReview"){phase=3;qobject_cast<QMessageBox *>(box)->button(QMessageBox::Yes)->click();}
            else if(phase==3 && prompt && prompt->isVisible() && !Bench::checking(prompt)) {
                // Cancel leaves the job where it stopped, and the button brings the question back.
                summary=prompt->findChild<QLabel *>("viewReviewHeadline")->text();phase=4;prompt->findChild<QPushButton *>("cancelViewReview")->click();}
            else if(phase==4 && !prompt){auto *label=dialog->findChild<QLabel *>("operationJobQuestion");question=label->isVisible()?start->text()+": "+label->text():QString();
                cancelled=job["status"]=="failed" && job["next"].toInt()==0;phase=5;start->click();}
            else if(phase==5 && prompt && prompt->isVisible() && !Bench::checking(prompt)){phase=6;prompt->findChild<QPushButton *>("matchAllByName")->click();}
            else if(phase==6 && prompt && Bench::save(prompt)->isEnabled()){phase=7;Bench::save(prompt)->click();}
            // This service has no room for the Undo entry either. The fixes are not asked for twice.
            else if(phase==7 && box && box->objectName()=="operationJobWithoutUndo"){phase=8;box->findChild<QPushButton *>("confirmJobWithoutUndo")->click();}
            else if(phase==8 && job["status"]=="completed" && !bench.busy()){phase=9;dialog->findChild<QPushButton *>("closeOperationJob")->click();}
        });
        steps.start();bench.trigger("operationJobsAction");steps.stop();
        QVERIFY2(problem.isEmpty() && phase==9,qPrintable(QString::number(phase)+' '+problem));QCOMPARE(summary,QString("The next batch of the job affects 4 views"));QVERIFY(cancelled);
        QCOMPARE(question,QString("Answer and resume…: The job stopped at a batch that saved views cannot follow. Nothing is saved yet. Choose “Answer and resume…” to go on."));
        QVERIFY(bench.settle());QVERIFY(bench.everything()!=before);QCOMPARE(bench.source(304,3),QString("North"));QCOMPARE(bench.sql("ByRegion"),ByRegion);
        QCOMPARE(readBy(path,"Lines"),QString("[('c1', 'West', '2'), ('c1', 'West', '4'), ('c2', 'East', '3')]"));
    }
    void aSourceGetsANewRange() {
        Bench bench;OK(bench.start());OK(bench.edit(cellsEdit({{"Code","Region","Qty","Total","Note"},{"c9","North","1","100",""}},20,1)));
        // From the Data menu with the selection.
        QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChild<QAction *>("sourceRangeAction")->isEnabled(),Wait);bench.select(20,1,21,5);QString prefilled;auto count=bench.ready->count();
        bench.trigger("sourceRangeAction",{[&](QWidget *modal){if(modal->objectName()!="sourceRangeDialog")return false;auto *source=modal->findChild<QComboBox *>("sourceRangeSource");source->setCurrentIndex(source->findText("Sales"));
            prefilled=modal->findChild<QLineEdit *>("sourceRangeReference")->text();modal->findChild<QPushButton *>("saveSourceRange")->click();return true;}});
        OK(bench.failure.isEmpty());OK(bench.committed(count));QCOMPARE(prefilled,QString("'Sheet1'!A20:E21"));QCOMPARE(bench.notice(),QString("Sales now reads 'Sheet1'!A20:E21."));QCOMPARE(bench.sql("ByRegion"),ByRegion);
        QVERIFY(bench.window->findChild<QTableView *>("grid")->isVisible());
        // From the list. A range that the service refuses comes back with its text and the reason.
        OK(bench.sqlPage());QString problem;
        const auto enter=[&](const QString &text){return [&,text](QWidget *modal){if(modal->objectName()!="sourceRangeDialog")return false;auto *label=modal->findChild<QLabel *>("sourceRangeProblem");problem=label->isVisible()?label->text():QString();
            modal->findChild<QLineEdit *>("sourceRangeReference")->setText(text);modal->findChild<QPushButton *>("saveSourceRange")->click();return true;};};
        QTRY_VERIFY_WITH_TIMEOUT(bench.item("Sales") && bench.window->findChild<QPushButton *>("schemaActions"),Wait);count=bench.ready->count();
        bench.command("Sales","sourceRangeMenuAction",{enter("Nowhere!A1:E4"),enter("Sheet1!A1:D4")});OK(bench.failure.isEmpty());QVERIFY(!problem.isEmpty());
        // Without the column Note no view loses anything.
        OK(bench.committed(count));QVERIFY(bench.notice().startsWith("Sales now reads Sheet1!A1:D4."));
        // A range without Region asks about the views like every other change.
        OK(bench.listed());bench.command("Sales","sourceRangeMenuAction",{enter("Sheet1!C1:D4")});auto *dialog=bench.prompt();OK(dialog);
        QCOMPARE(dialog->findChild<QLabel *>("viewReviewHeadline")->text(),QString("Changing the source affects 4 views"));OK(bench.cancelled(dialog));QVERIFY(QApplication::activeModalWidget()==nullptr);
    }
    void aSourceThatLostItsRangeOffersANewOne() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit(Sales)));OK(bench.edit({{"action","source_save"},{"name","Sales"},{"reference","Sheet1!A1:E4"}}));bench.sheets();
        // No view reads it, so deleting the range asks nothing.
        auto count=bench.ready->count();bench.rows(1,4);bench.trigger("deleteRowsAction",{yes()});OK(bench.committed(count));
        auto *banner=bench.banner("viewAttentionBanner");QTRY_VERIFY_WITH_TIMEOUT(banner->isVisible(),Wait);OK(bench.edit(cellsEdit(Sales,10,1)));
        banner->findChild<QPushButton *>("showAttentionButton")->click();OK(bench.listed());QTRY_VERIFY_WITH_TIMEOUT(bench.item("Sales") && bench.item("Sales")->text(0)=="Sales (sheet, needs attention)",Wait);
        count=bench.ready->count();
        bench.command("Sales","sourceRangeMenuAction",{[&](QWidget *modal){if(modal->objectName()!="sourceRangeDialog")return false;
            modal->findChild<QLineEdit *>("sourceRangeReference")->setText("Sheet1!A10:E13");modal->findChild<QPushButton *>("saveSourceRange")->click();return true;}});
        OK(bench.failure.isEmpty());OK(bench.committed(count));OK(bench.listed());QTRY_VERIFY_WITH_TIMEOUT(bench.item("Sales") && bench.item("Sales")->text(0)=="Sales (sheet)",Wait);QVERIFY(bench.banner("viewAttentionBanner")->isHidden());
    }

    // ---- The tab of a view ----
    void aViewOpensAsAReadOnlyTabBesideTheSheets() {
        Bench bench;OK(bench.start());auto *window=bench.window.get();auto *tabs=window->findChild<QTabBar *>("viewTabs");QVERIFY(!tabs->isVisible());
        OK(bench.edit(cellsEdit({{"#N/A"}},4,3)));bench.select(30,4,31,5);window->findChild<QTableView *>("grid")->scrollTo(bench.window->model()->index(29,3));auto *tab=bench.openTab("Lines");OK(tab);
        QVERIFY(tabs->isVisible());QCOMPARE(tabs->tabText(0),QString("Lines"));QVERIFY(window->findChild<QTabBar *>("sheets")->isVisible());QVERIFY(!window->findChild<QTableView *>("grid")->isVisible());
        QCOMPARE(bench.cells(tab),(Rows{{"c1","West","2"},{"c2","East","3"},{"c1","West",""}}));QCOMPARE(bench.grid(tab)->model()->headerData(1,Qt::Horizontal).toString(),QString("Region"));
        QCOMPARE(bench.says(tab),QString("3 rows. Cells with errors read as empty: Sales: 1. Read-only."));QVERIFY(bench.old(tab)->isHidden());
        QCOMPARE(bench.grid(tab)->accessibleName(),QString("Rows of the view Lines, read-only"));QTRY_VERIFY(bench.grid(tab)->hasFocus());
        // Sort with a click on the column name, with the menu, and back to the order of the view.
        const auto click=[&](int column){auto *header=bench.grid(tab)->horizontalHeader();QTest::mouseClick(header->viewport(),Qt::LeftButton,{},QPoint(header->sectionViewportPosition(column)+20,header->height()/2));return bench.rows(tab);};
        OK(click(2));QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West",""}));OK(click(2));QCOMPARE(bench.cells(tab)[0],(QStringList{"c2","East","3"}));QCOMPARE(bench.grid(tab)->model()->headerData(2,Qt::Horizontal).toString(),QString("Qty ↓"));
        OK(click(2));QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West","2"}));QCOMPARE(bench.grid(tab)->model()->headerData(2,Qt::Horizontal).toString(),QString("Qty"));
        bench.grid(tab)->setCurrentIndex(bench.grid(tab)->model()->index(0,1));tab->findChild<QAction *>("sortViewAscendingAction")->trigger();OK(bench.rows(tab));QCOMPARE(bench.cells(tab)[0],(QStringList{"c2","East","3"}));
        // Copy gives text, and pastes into a sheet as the same values.
        auto *model=bench.grid(tab)->model();bench.grid(tab)->selectionModel()->select(QItemSelection(model->index(0,1),model->index(1,2)),QItemSelectionModel::ClearAndSelect);
        QApplication::clipboard()->clear();QTest::keyClick(bench.grid(tab),Qt::Key_C,Qt::ControlModifier);QTRY_COMPARE_WITH_TIMEOUT(QApplication::clipboard()->text(),QString("East\t3\nWest\t2"),Wait);QVERIFY(bench.says(tab).endsWith("Copied 2 rows."));
        // Another view gets its own tab. The sheet is one click away, also when it is the only one.
        auto *second=bench.openTab("ByRegion");OK(second);QCOMPARE(tabs->count(),2);QCOMPARE(tabs->currentIndex(),1);QCOMPARE(bench.cells(second),(Rows{{"East","15"},{"West","10"}}));
        // The sheet still has its selection.
        bench.toSheet();auto *sheet=window->findChild<QTableView *>("grid");QTRY_VERIFY(sheet->isVisible());QVERIFY(!bench.shown());QCOMPARE(sheet->currentIndex(),bench.window->model()->index(29,3));QCOMPARE(sheet->selectionModel()->selection().indexes().size(),4);QVERIFY(sheet->rowAt(sheet->viewport()->height()-1)>28);
        QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(1).center());QTRY_COMPARE(bench.shown(),second);QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());QTRY_COMPARE(bench.shown(),tab);
        const QPointer<ViewTab> gone(tab);tab->findChild<QAction *>("closeViewTabAction")->trigger();QTRY_VERIFY(!gone);QCOMPARE(tabs->count(),1);QVERIFY(window->findChild<QTableView *>("grid")->isVisible());
        QCOMPARE(bench.info()["views"].toArray().size(),4);
    }
    void aLargeViewLoadsOnlyWhatIsShown() {
        Bench bench;OK(bench.start(false));Rows numbers{{"n","Text"}};for(int i=1;i<=3000;++i)numbers.append({QString::number(i),i==2999?QString("=1+1 \"quoted\"").prepend('\''):QString("Row %1").arg(i)});
        OK(bench.prepare({cellsEdit(numbers),{{"action","source_save"},{"name","Numbers"},{"reference","Sheet1!A1:B3001"}},bench.saveView("All","SELECT n, Text FROM Numbers")}));
        auto *tab=bench.openTab("All");OK(tab);auto *grid=bench.grid(tab);auto *model=static_cast<ViewRows *>(grid->model());QCOMPARE(model->rowCount(),3000);QVERIFY(!model->loaded(2900));QCOMPARE(model->index(2998,0).data().toString(),QString(QChar(0x2026)));
        grid->setFocus();QTest::keyClick(grid,Qt::Key_End,Qt::ControlModifier);QTRY_COMPARE_WITH_TIMEOUT(model->index(2999,0).data().toString(),QString("3000"),Wait);QVERIFY(!model->loaded(1500));
        // Copy reads what was never shown, and text that looks like a formula stays text on a sheet.
        grid->selectionModel()->select(QItemSelection(model->index(0,0),model->index(2999,1)),QItemSelectionModel::ClearAndSelect);QApplication::clipboard()->clear();tab->copy();
        QTRY_VERIFY_WITH_TIMEOUT(QApplication::clipboard()->text().count('\n')==2999,Wait);QVERIFY(QApplication::clipboard()->text().startsWith("1\tRow 1\n2\tRow 2\n"));
        grid->selectionModel()->select(QItemSelection(model->index(2998,1),model->index(2998,1)),QItemSelectionModel::ClearAndSelect);QApplication::clipboard()->clear();tab->copy();QTRY_VERIFY_WITH_TIMEOUT(!QApplication::clipboard()->text().isEmpty(),Wait);
        QCOMPARE(QApplication::clipboard()->text(),QString("\"=1+1 \"\"quoted\"\"\""));
        tab->findChild<QAction *>("closeViewTabAction")->trigger();bench.select(1,5,1,5);const auto count=bench.ready->count();bench.trigger("pasteAction");OK(bench.committed(count));
        const auto cell=bench.request("/range",{{"sheet",bench.window->model()->sheet()},{"r1",1},{"r2",1},{"c1",5},{"c2",5}})["cells"].toArray().first().toObject();QCOMPARE(cell["display"].toString(),QString("=1+1 \"quoted\""));QCOMPARE(cell["kind"].toString(),QString("text"));
    }
    void noCommandReachesTheSheetBehindAView() {
        Bench bench;OK(bench.start());OK(bench.edit(cellsEdit({{"undo me"}},9,9)));bench.select(2,1,3,3);bench.trigger("copyAction");
        auto *window=bench.window.get();const auto before=bench.everything();const auto state=bench.info()["state"].toString();auto *tab=bench.openTab("Lines");OK(tab);const auto sent=bench.receipts->count();
        // Every shortcut of the window and every key that edits a sheet. None of them may reach the hidden cells.
        QList<QKeySequence> keys{QKeySequence::Paste,QKeySequence::Cut,QKeySequence::Undo,QKeySequence::Redo,QKeySequence::Delete,QKeySequence("Backspace"),QKeySequence("F2"),QKeySequence("Return"),QKeySequence("Ctrl+Return"),QKeySequence("Ctrl+Shift+Return"),QKeySequence("x"),QKeySequence("="),QKeySequence("Space"),QKeySequence("Shift+Space"),QKeySequence("Ctrl+;")};
        const QStringList harmless{"refreshStoredDataAction","commandPaletteAction","appSettingsAction","functionHelperAction","toggleCommandBandDensityAction","saveAction"};
        for(auto *action:window->findChildren<QAction *>()) {
            const auto text=action->text();if(action->shortcut().isEmpty() || harmless.contains(action->objectName()) || action->parent()==tab || text=="&New workbook" || text=="&Open…" || text=="Save a &copy…" || text=="&Close")continue;
            keys.append(action->shortcut());
        }
        QVERIFY2(keys.size()>25,qPrintable(QString::number(keys.size())));bench.grid(tab)->setFocus();QTRY_VERIFY(bench.grid(tab)->hasFocus());
        for(const auto &key:keys) {
            QTest::keySequence(bench.grid(tab),key);QCoreApplication::processEvents();
            QVERIFY2(!QApplication::activeModalWidget() && !QApplication::activePopupWidget(),qPrintable(key.toString()+" opened something"));
            QVERIFY2(bench.receipts->count()==sent && !bench.busy(),qPrintable(key.toString()+" changed the workbook"));QVERIFY2(bench.shown()==tab,qPrintable(key.toString()+" left the view"));
        }
        QTest::keyClicks(bench.grid(tab),"typed");QVERIFY2(bench.says(tab).contains("A view is read-only."),qPrintable(bench.says(tab)));
        // The menus, bars and fields of the sheet are off.
        for(const auto &title:{"&Edit","&Insert","F&ormat","&Sheet","&Data"}){QMenu *found=nullptr;for(auto *menu:window->findChildren<QMenu *>())if(menu->title()==title)found=menu;QVERIFY2(found && !found->isEnabled() && !found->menuAction()->isEnabled(),title);}
        QVERIFY(!window->findChild<QLineEdit *>("source")->isVisible());QVERIFY(!window->findChild<QToolBar *>("workbookToolbar")->isEnabled());QVERIFY(!window->findChild<QAction *>("importAction")->isEnabled());QVERIFY(!window->findChild<QToolButton *>("addSheetTabButton")->isEnabled());
        for(auto *button:window->findChildren<QToolButton *>())if(button->isVisible() && button->isEnabled())for(const auto *key:{"undoAction","redoAction","pasteAction","cutAction","clearContentsAction","insertChartAction","boldAction","fillDownAction","mergeCenterAction"})
            QVERIFY2(!button->actions().contains(window->findChild<QAction *>(key)),qPrintable(QString(key)+" is offered by "+button->objectName()));
        // Commands that something else could still send are refused before they reach the service.
        for(const auto *action:{"edit","paste","fill","undo","redo","rows_insert","rows_delete","sheet_delete","sheet_rename","merge_cells","chart_create","comment_add","validation_set","metadata_set","list_edit","replace_all","sheet_properties_set"})
            QVERIFY2(window->submit({{"action",action},{"cells",QJsonArray{QJsonObject{{"row",1},{"col",1},{"source","x"}}}}}).isEmpty(),action);
        QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.info()["state"].toString(),state);QCOMPARE(bench.everything(),before);
        // Back on the sheet everything works again.
        tab->findChild<QAction *>("closeViewTabAction")->trigger();QVERIFY(window->findChild<QMenu *>("insertMenu")->isEnabled());QVERIFY(window->findChild<QLineEdit *>("source")->isVisible());OK(bench.undo());
    }
    void rowsThatAreOutOfDateSaySo() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","table_create"},{"name","Goals"},{"columns",QJsonArray{QJsonObject{{"name","Goal"},{"type","integer"}}}}}));bench.sheets();
        auto *tab=bench.openTab("Lines");OK(tab);auto *tabs=bench.window->findChild<QTabBar *>("viewTabs");
        // Another client changes something that the view does not read, and then something that it reads.
        OK(bench.elsewhere(cellsEdit({{"9"}},20,20)));QTest::qWait(2600);QVERIFY(bench.old(tab)->isHidden());QCOMPARE(tabs->tabText(0),QString("Lines"));
        OK(bench.elsewhere(cellsEdit({{"7"}},2,3)));QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);QCOMPARE(bench.old(tab)->message(),QString("Out of date. Sales changed."));QCOMPARE(tabs->tabText(0),QString("Lines (out of date)"));
        QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West","2"}));bench.old(tab)->findChild<QPushButton *>("refreshViewButton")->click();QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isHidden(),Wait);OK(bench.rows(tab));
        QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West","7"}));QCOMPARE(tabs->tabText(0),QString("Lines"));
        // An edit of this window, made on the sheet. Coming back shows the note, and opening the view reads it again.
        bench.toSheet();const auto before=bench.ready->count();
        bench.trigger("refreshStoredDataAction");OK(bench.committed(before));OK(bench.edit(cellsEdit({{"8"}},2,3)));
        QTRY_COMPARE_WITH_TIMEOUT(tabs->tabText(0),QString("Lines (out of date)"),Wait);  // Also while the sheet is shown
        QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West","7"}));
        QVERIFY(bench.openTab("Lines")==tab);QTRY_COMPARE_WITH_TIMEOUT(bench.cells(tab)[0],(QStringList{"c1","West","8"}),Wait);QVERIFY(bench.old(tab)->isHidden());
        // A scroll that brings in rows also brings the news.
        QTest::keyClick(bench.grid(tab),Qt::Key_F5);OK(bench.rows(tab));
    }
    void rowsThatAreBeingCheckedAreNotCalledOutOfDate() {
        Bench bench;const auto flag=bench.temp.filePath("arrays");
        // While the file exists, the service has arrays whose size it does not know yet.
        OK(bench.changed(QString("import os\nknown=engine.Workbook.arrays_calculated\nengine.Workbook.arrays_calculated=lambda self,*a,**k: not os.path.exists(r'%1') and known(self,*a,**k)\n").arg(flag)));
        OK(bench.start());auto *tab=bench.openTab("ByRegion");OK(tab);auto *tabs=bench.window->findChild<QTabBar *>("viewTabs");
        const auto pending=[&](bool on){if(on){QFile file(flag);QVERIFY(file.open(QIODevice::WriteOnly));}else QVERIFY(QFile::remove(flag));};
        // A short check changes nothing but the line below the rows.
        bool shown=false;QTimer look;connect(&look,&QTimer::timeout,this,[&]{shown=shown || bench.old(tab)->isVisible();});look.start(5);
        pending(true);QTRY_VERIFY_WITH_TIMEOUT(bench.says(tab).contains("Checking whether they are current"),Wait);QVERIFY(!tab->current());pending(false);
        QTRY_VERIFY_WITH_TIMEOUT(tab->current(),Wait);QVERIFY(!shown);QVERIFY(!bench.says(tab).contains("Checking"));
        // A longer one is said calmly: no warning, no "out of date", and nothing to press.
        pending(true);QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);QCOMPARE(bench.old(tab)->message(),QString("Checking whether these rows are current…"));QCOMPARE(bench.old(tab)->tone(),InlineBanner::Tone::Info);
        QVERIFY(!bench.old(tab)->findChild<QPushButton *>("refreshViewButton"));QCOMPARE(tabs->tabText(0),QString("ByRegion"));QVERIFY(!tab->current());
        // It ends by itself, also with the news that the rows are old.
        pending(false);QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isHidden() && tab->current(),Wait);
        pending(true);QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);OK(bench.elsewhere(cellsEdit({{"7"}},2,3)));
        QTRY_COMPARE_WITH_TIMEOUT(bench.old(tab)->message(),QString("Out of date. Sales changed."),Wait);QCOMPARE(bench.old(tab)->tone(),InlineBanner::Tone::Warning);QCOMPARE(tabs->tabText(0),QString("ByRegion (out of date)"));
        pending(false);bench.old(tab)->findChild<QPushButton *>("refreshViewButton")->click();QTRY_VERIFY_WITH_TIMEOUT(tab->current(),Wait);OK(bench.rows(tab));
    }
    void aCopyThatTakesTooLongIsTheReasonThatIsShown() {
        Bench bench;const auto flag=bench.temp.filePath("slow");const QString reason="Copying the workbook (";
        OK(bench.changed(QString("import os\nimport datahorizon.query_jobs as jobs\nlimit=jobs.copy_limit\njobs.copy_limit=lambda size: -1 if os.path.exists(r'%1') else limit(size)\n").arg(flag)));
        OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);{QFile file(flag);QVERIFY(file.open(QIODevice::WriteOnly));}
        // The rows that are there stay. A view without rows says why.
        QTest::keyClick(bench.grid(tab),Qt::Key_F5);QTRY_VERIFY2_WITH_TIMEOUT(bench.old(tab)->message().contains("Reading the view again failed: "+reason),qPrintable(bench.old(tab)->message()),Wait);QCOMPARE(bench.cells(tab).size(),3);
        auto *tree=bench.window->findChild<QTreeWidget *>("workbookNavigatorTree");tree->setCurrentItem(tree->findItems("Best",Qt::MatchStartsWith|Qt::MatchRecursive).value(0));QTest::keyClick(tree,Qt::Key_Return);tab=bench.shown();QVERIFY(tab);QCOMPARE(tab->name(),QString("Best"));auto *heading=tab->findChild<QLabel *>("viewMessageHeading");
        QTRY_COMPARE_WITH_TIMEOUT(heading->text(),QString("The view Best cannot be shown"),Wait);QVERIFY(tab->findChild<QLabel *>("viewMessageReason")->accessibleName().startsWith(reason));
        bench.toSheet();
        const QJsonObject values{{"source",QJsonObject{{"kind","view"},{"view","Lines"},{"column","Qty"}}}};
        OK(bench.edit({{"action","chart_create"},{"anchor",QJsonObject{{"row",10},{"col",2}}},{"spec",QJsonObject{{"spec_version",1},{"type","column"},{"series",QJsonArray{QJsonObject{{"name",QJsonObject{{"text","s"}}},{"values",values}}}}}}}));
        auto *layer=bench.window->findChild<ChartLayer *>();QTRY_VERIFY_WITH_TIMEOUT(!layer->overlays().isEmpty() && layer->overlays().first()->placeholder().contains("View Lines: "+reason),Wait);
        OK(bench.sqlPage());bench.window->findChild<QPlainTextEdit *>("querySql")->setPlainText("SELECT 1");auto *run=bench.window->findChild<QPushButton *>("runQuery");QTRY_VERIFY_WITH_TIMEOUT(run->isEnabled(),Wait);run->click();
        auto *status=bench.window->findChild<QLabel *>("queryStatus");QTRY_VERIFY2_WITH_TIMEOUT(status->text().startsWith("failed: "+reason),qPrintable(status->text()),Wait);
    }
    void aTabFollowsItsView() {
        Bench bench;OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);auto *tabs=bench.window->findChild<QTabBar *>("viewTabs");auto *heading=tab->findChild<QLabel *>("viewMessageHeading");
        const auto id=tab->id();
        OK(bench.edit({{"action","view_save"},{"view",id},{"name","Details"}}));QTRY_COMPARE(tabs->tabText(0),QString("Details"));OK(bench.rows(tab));QVERIFY(bench.old(tab)->isHidden());
        // Sorted by a column that a new definition does not have
        bench.grid(tab)->setCurrentIndex(bench.grid(tab)->model()->index(0,1));tab->findChild<QAction *>("sortViewDescendingAction")->trigger();OK(bench.rows(tab));
        OK(bench.edit({{"action","view_save"},{"view",id},{"sql","SELECT Code, Qty FROM Sales"}}));QTRY_COMPARE_WITH_TIMEOUT(bench.old(tab)->message(),QString("Out of date. The view was changed."),Wait);
        QTest::keyClick(bench.grid(tab),Qt::Key_F5);QTRY_COMPARE_WITH_TIMEOUT(bench.grid(tab)->model()->columnCount(),2,Wait);OK(bench.rows(tab));QCOMPARE(bench.cells(tab)[1],(QStringList{"c2","3"}));
        // Deleting the range deletes the view with it. Undo brings both back.
        tab->findChild<QAction *>("closeViewTabAction")->trigger();OK(bench.edit({{"action","view_delete"},{"view","Best"}}));tab=bench.openTab("Details");OK(tab);heading=tab->findChild<QLabel *>("viewMessageHeading");
        bench.toSheet();
        bench.columns(1,5);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);for(const auto &view:{"Details","ByRegion","Joined"})OK(bench.fix(dialog,view));OK(bench.saved(dialog));
        QTRY_COMPARE(tabs->tabText(0),QString("Details (deleted)"));QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());QTRY_VERIFY(heading->isVisible());QCOMPARE(heading->text(),QString("The view Details was deleted"));QVERIFY(!tab->findChild<QPushButton *>("editViewSqlButton")->isVisible());
        bench.toSheet();OK(bench.undo());
        QTRY_COMPARE(tabs->tabText(0),QString("Details"));QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());OK(bench.rows(tab));QCOMPARE(bench.cells(tab).size(),3);
    }
    void aViewThatNeedsAttentionExplainsTheWayToRepairIt() {
        Bench bench;OK(bench.start());const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();
        QCOMPARE(outside(path,"UPDATE cells SET source=CASE col WHEN 3 THEN 'Region' ELSE 'Qty' END WHERE row=1 AND col IN (2,3)"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());
        // Best reads ByRegion. That is what has to be repaired.
        auto *tree=bench.window->findChild<QTreeWidget *>("workbookNavigatorTree");tree->setCurrentItem(tree->findItems("Best",Qt::MatchStartsWith|Qt::MatchRecursive).value(0));QTest::keyClick(tree,Qt::Key_Return);auto *tab=bench.shown();QVERIFY(tab);
        QVERIFY(!bench.grid(tab)->isVisible());QCOMPARE(tab->findChild<QLabel *>("viewMessageHeading")->text(),QString("The view Best needs attention"));QVERIFY(tab->findChild<QLabel *>("viewMessageReason")->accessibleName().contains("View ByRegion needs attention"));
        QCOMPARE(bench.window->findChild<QTabBar *>("viewTabs")->tabText(0),QString("Best (needs attention)"));
        auto *repair=tab->findChild<QPushButton *>("repairViewButton");QVERIFY(repair->isVisible());repair->click();OK(bench.listed());QTRY_VERIFY_WITH_TIMEOUT(bench.schema()->currentItem() && bench.schema()->currentItem()->text(0).startsWith("ByRegion"),Wait);
        const auto count=bench.ready->count();{Steps steps({press("saveViewDialog","confirmSaveView")});bench.window->findChild<QPushButton *>("repairView")->click();QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}OK(bench.committed(count));
        // Back beside the sheets, the tab shows the rows by itself.
        bench.window->findChild<QPushButton *>("returnToSheets")->click();QCOMPARE(bench.shown(),tab);OK(bench.rows(tab));QCOMPARE(bench.cells(tab).size(),1);QCOMPARE(bench.window->findChild<QTabBar *>("viewTabs")->tabText(0),QString("Best"));
    }
    void anotherWorkbookClosesTheTabsAndARestartKeepsThem() {
        Bench bench;OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);auto *tabs=bench.window->findChild<QTabBar *>("viewTabs");const auto job=tab->job();
        // The service of this window ends and starts again.
        QSignalSpy ready(bench.window.get(),&MainWindow::serviceReady);auto *service=bench.window->findChild<QProcess *>();QVERIFY(service);service->kill();QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible() || ready.count()>0,Wait);
        if(!ready.count()){QTRY_VERIFY_WITH_TIMEOUT(service->state()==QProcess::NotRunning,Wait);bench.window->findChild<QAction *>("restartServiceAction")->trigger();}
        QTRY_VERIFY_WITH_TIMEOUT(ready.count()>0,2*Wait);QTRY_VERIFY_WITH_TIMEOUT(bench.shown()==tab && !tab->job().isEmpty() && tab->job()!=job,2*Wait);OK(bench.rows(tab));QVERIFY(bench.old(tab)->isHidden());QCOMPARE(bench.cells(tab).size(),3);
        // Read-only: the rows and the export, but no chart.
        const auto file=bench.temp.filePath("views.dhwb");bench.ready->clear();bench.window->openBook(file,false,true);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>0,Wait);OK(bench.settle());QCOMPARE(tabs->count(),1);OK(bench.rows(tab));
        QVERIFY(!tab->findChild<QAction *>("chartViewAction")->isEnabled());QVERIFY(tab->findChild<QAction *>("exportViewAction")->isEnabled());QVERIFY(!bench.window->findChild<QToolButton *>("workbookNavigatorNewViewButton")->isEnabled());
        const QPointer<ViewTab> gone(tab);bench.ready->clear();bench.window->openBook(bench.temp.filePath("other.dhwb"),true);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>0,Wait);
        QCOMPARE(tabs->count(),0);QVERIFY(!gone);QVERIFY(bench.window->findChild<QTableView *>("grid")->isVisible());QVERIFY(bench.window->findChild<QMenu *>("insertMenu")->isEnabled());
        // Open tabs are not remembered.
        bench.ready->clear();bench.window->openBook(file);QTRY_VERIFY_WITH_TIMEOUT(bench.ready->count()>0,Wait);QCOMPARE(tabs->count(),0);
    }
    void aRestartNeverStopsTheNoteAboutChanges() {
        for(const bool asking:{false,true}) {
            Bench bench;OK(bench.start());const auto flag=bench.temp.filePath("slow"),csv=bench.temp.filePath("rows.csv");
            // While this handler runs, the service answers nothing else about the workbook.
            bench.window.reset();bench.handler=bench.temp.filePath("handler.py");
            {QFile code(bench.handler);QVERIFY(code.open(QIODevice::WriteOnly));code.write("import os,time\ndef on_change(context, changes):\n    if os.path.exists(r'"+flag.toUtf8()+"'): time.sleep(4)\n");}
            bench.open("views.dhwb");OK(bench.failure.isEmpty());auto *tab=bench.openTab("Lines");OK(tab);const auto job=tab->job();
            auto *service=bench.window->findChild<QProcess *>();QVERIFY(service);QSignalSpy ready(bench.window.get(),&MainWindow::serviceReady);
            if(asking) {
                {QFile file(flag);QVERIFY(file.open(QIODevice::WriteOnly));}
                auto operation=cellsEdit({{"6"}},2,3);operation["operation_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);operation["expected_state"]=bench.info()["state"];operation["sheet"]=bench.window->model()->sheet();
                bench.client()->request(bench.base()+"/operations",operation,[](QJsonObject,QString){});
                const auto waits=[&]{for(auto *reply:bench.client()->findChildren<QNetworkReply *>())if(!reply->isFinished() && reply->url().path().endsWith("/queries/jobs/"+job))return true;return false;};
                QTRY_VERIFY_WITH_TIMEOUT(waits(),Wait);tab->copy();tab->exportTo(csv,"csv");QTest::qWait(100);
            }
            service->kill();QTRY_VERIFY_WITH_TIMEOUT(service->state()==QProcess::NotRunning || ready.count()>0,Wait);QFile::remove(flag);
            if(!ready.count())bench.window->findChild<QAction *>("restartServiceAction")->trigger();
            QTRY_VERIFY_WITH_TIMEOUT(ready.count()>0,2*Wait);QTRY_VERIFY_WITH_TIMEOUT(bench.shown()==tab && !tab->job().isEmpty() && tab->job()!=job,2*Wait);OK(bench.rows(tab));QVERIFY(bench.old(tab)->isHidden());
            // What waited for the old service ended with a word about it.
            if(asking){QVERIFY2(bench.issues().contains("Nothing was copied: ") && bench.issues().contains("Nothing was exported: "),qPrintable(bench.issues()));QVERIFY(!QFile::exists(csv));}
            // The tab stayed in front, and nothing happens in this window.
            OK(bench.elsewhere(cellsEdit({{"77"}},2,3)));QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);QCOMPARE(bench.old(tab)->message(),QString("Out of date. Sales changed."));
            QTest::keyClick(bench.grid(tab),Qt::Key_F5);QTRY_COMPARE_WITH_TIMEOUT(bench.cells(tab)[0],(QStringList{"c1","West","77"}),Wait);OK(bench.rows(tab));
            OK(bench.elsewhere(cellsEdit({{"78"}},2,3)));QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);
        }
    }
    void aTabCanCloseDuringASlowRead() {
        Bench bench;OK(bench.slow());OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);
        for(const auto &held:{QString("'status': 'running'"),QString("'status': 'completed'"),QString("'next_offset'")}) {
            bench.hold(held);QTest::keyClick(bench.grid(tab),Qt::Key_F5);QTest::qWait(300);
            const QPointer<ViewTab> gone(tab);tab->findChild<QAction *>("closeViewTabAction")->trigger();QTRY_VERIFY(!gone);OK(bench.release());QTest::qWait(300);
            QVERIFY(bench.window->findChild<QTableView *>("grid")->isVisible());tab=bench.openTab("Lines");OK(tab);QCOMPARE(bench.cells(tab).size(),3);
        }
    }
    void aLateAnswerNeverReplacesNewerRows() {
        Bench bench;OK(bench.slow());OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);
        // The first read is held back while the view is sorted, which reads it again.
        bench.hold("'sort': []");QTest::keyClick(bench.grid(tab),Qt::Key_F5);QTest::qWait(200);bench.grid(tab)->setCurrentIndex(bench.grid(tab)->model()->index(0,2));tab->findChild<QAction *>("sortViewDescendingAction")->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(bench.cells(tab)[0],(QStringList{"c1","West","4"}),Wait);OK(bench.release());QTest::qWait(500);QCOMPARE(bench.cells(tab)[0],(QStringList{"c1","West","4"}));QVERIFY(bench.old(tab)->isHidden());
    }
    void aFailedRefreshKeepsTheNoteThatTheRowsAreOld() {
        Bench bench;OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);
        // Without its columns in the sheet, the view cannot be read any more. Another program does that while the tab is open.
        QCOMPARE(outside(bench.temp.filePath("views.dhwb"),"UPDATE cells SET source='77' WHERE row=2 AND col=3"),QString());QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);QCOMPARE(bench.old(tab)->message(),QString("Out of date. Another program changed the workbook."));
        QCOMPARE(outside(bench.temp.filePath("views.dhwb"),"DROP VIEW Lines"),QString());QTest::keyClick(bench.grid(tab),Qt::Key_F5);auto *heading=tab->findChild<QLabel *>("viewMessageHeading");QTRY_COMPARE_WITH_TIMEOUT(heading->text(),QString("The view Lines cannot be shown"),Wait);
        QVERIFY(!bench.grid(tab)->isVisible());QVERIFY(tab->findChild<QLabel *>("viewMessageReason")->accessibleName().contains("changed or deleted its SQLite view"));
        auto *again=qobject_cast<QToolButton *>(tab->findChild<QToolBar *>("viewCommands")->widgetForAction(tab->findChild<QAction *>("refreshViewAction")));QVERIFY(again);QCOMPARE(again->text(),QString("Try again"));
        QVERIFY(tab->findChild<QPushButton *>("repairViewButton")->isVisible() && tab->findChild<QPushButton *>("readViewAgainButton")->isVisible());
    }
    void aViewIsChartedAndExportedFromItsTab() {
        Bench bench;OK(bench.start());OK(bench.edit({{"action","sheet_add"},{"name","Charts"}}));auto *tab=bench.openTab("ByRegion");OK(tab);
        // The dialog says when the view has no numbers, and creates the chart on the chosen sheet.
        const auto before=bench.ready->count();{Steps steps({[&](QWidget *modal){if(modal->objectName()!="viewChartDialog")return false;auto *sheet=modal->findChild<QComboBox *>("viewChartSheet");sheet->setCurrentIndex(sheet->findText("Charts"));
            modal->findChild<QComboBox *>("viewChartType")->setCurrentIndex(1);modal->findChild<QPushButton *>("createViewChart")->click();return true;}});tab->findChild<QAction *>("chartViewAction")->trigger();QVERIFY(steps.finished());}
        OK(bench.committed(before));QVERIFY(!bench.shown());auto *sheets=bench.window->findChild<QTabBar *>("sheets");QCOMPARE(sheets->tabText(sheets->currentIndex()),QString("Charts"));
        const auto chart=bench.request("/charts",{{"expected_state",bench.info()["state"]}})["charts"].toArray().first().toObject();QCOMPARE(chart["sheet_id"].toString(),bench.window->model()->sheet());const auto spec=chart["spec"].toObject();QCOMPARE(spec["type"].toString(),QString("bar"));
        const auto values=spec["series"].toArray().first().toObject()["values"].toObject()["source"].toObject();QCOMPARE(values["view"].toString(),QString("ByRegion"));QCOMPARE(values["column"].toString(),QString("Total"));
        // The chart panel shows the view and offers its columns.
        auto *kind=bench.window->findChild<QComboBox *>("series1ValuesKind");QTRY_VERIFY_WITH_TIMEOUT(kind && kind->isVisible() && kind->currentData().toString()=="view",Wait);QCOMPARE(bench.window->findChild<QComboBox *>("series1ValuesView")->currentText(),QString("ByRegion"));
        auto *column=bench.window->findChild<QComboBox *>("series1ValuesViewColumn");QTRY_COMPARE_WITH_TIMEOUT(column->count(),2,Wait);QCOMPARE(column->currentText(),QString("Total"));
        // The question before a view is deleted names the chart.
        OK(bench.sqlPage());QString question;{Steps steps({choose("deleteViewAction"),[&](QWidget *modal){if(modal->objectName()!="deleteViewReview")return false;question=static_cast<QMessageBox *>(modal)->text();static_cast<QDialog *>(modal)->reject();return true;}});
            bench.schema()->setCurrentItem(bench.item("ByRegion"));bench.window->findChild<QPushButton *>("schemaActions")->click();QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        QVERIFY2(question.contains("Charts that show it stay, but have no data: Chart 1 on Charts."),qPrintable(question));bench.window->findChild<QPushButton *>("returnToSheets")->click();
        // All rows, in every format. Rows that are out of date are read again first.
        tab=bench.openTab("ByRegion");OK(tab);auto more=cellsEdit({{"100"}},3,3);more["sheet"]=sheets->tabData(0).toString();OK(bench.elsewhere(more));QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);
        for(const auto &format:{"csv","xlsx","ods"}) {
            const auto path=bench.temp.filePath(QString("rows.")+format);QString report;{Steps steps({[&](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box || box->objectName()!="relationalExportReview")return false;report=box->informativeText();box->button(QMessageBox::Yes)->click();return true;}});
                tab->exportTo(path,format);QTRY_VERIFY_WITH_TIMEOUT(steps.finished() && QFile::exists(path),Wait);}
            QVERIFY(report.contains("The definition of the view ByRegion is not in this file"));QTRY_VERIFY_WITH_TIMEOUT(bench.says(tab).contains("exported"),Wait);
        }
        QFile csv(bench.temp.filePath("rows.csv"));QVERIFY(csv.open(QIODevice::ReadOnly));QCOMPARE(QString::fromUtf8(csv.readAll()).remove('\r').trimmed(),QString("Region,Total\nEast,500\nWest,30"));
        // File > Export saves the view that is shown, not the sheet behind it.
        QVERIFY(bench.window->findChild<QAction *>("exportAction")->isEnabled());
    }
    void aChartWithoutNumbersIsExplained() {
        Bench bench;OK(bench.start());OK(bench.view("Words","SELECT Region, Code FROM Sales"));auto *tab=bench.openTab("Words");OK(tab);QString text;const auto sent=bench.receipts->count();
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="viewChartDialog")return false;auto *create=modal->findChild<QPushButton *>("createViewChart");auto *problem=modal->findChild<QLabel *>("viewChartProblem");
            if(problem->isHidden()){if(create->isEnabled())create->click();return false;}text=problem->text();static_cast<QDialog *>(modal)->reject();return true;}});tab->findChild<QAction *>("chartViewAction")->trigger();}
        QCOMPARE(text,QString("The view holds no numeric data column"));QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.shown(),tab);
    }
    void aSheetThatShowsAListTakesNoChartAndHidesItsFilter() {
        Bench bench;OK(bench.start());bench.select(1,1,4,5);auto count=bench.ready->count();
        bench.trigger("listCriteriaAction",{[](QWidget *modal){auto *box=modal->findChild<QDialogButtonBox *>();if(!box || !box->button(QDialogButtonBox::Ok))return false;box->button(QDialogButtonBox::Ok)->click();return true;}});
        OK(bench.failure.isEmpty());QTRY_VERIFY_WITH_TIMEOUT(bench.window->model()->projected() && bench.ready->count()>count,Wait);OK(bench.settle());
        auto *filter=bench.banner("activeFilterBanner");QTRY_VERIFY(filter->isVisible());
        // The filter belongs to the sheet, and its buttons too.
        auto *tab=bench.openTab("ByRegion");OK(tab);QVERIFY(filter->isHidden());const auto sent=bench.receipts->count();QString text;
        {Steps steps({[&](QWidget *modal){if(modal->objectName()!="viewChartDialog")return false;modal->findChild<QPushButton *>("createViewChart")->click();auto *problem=modal->findChild<QLabel *>("viewChartProblem");
            text=problem->isHidden()?QString():problem->text();static_cast<QDialog *>(modal)->reject();return true;}});tab->findChild<QAction *>("chartViewAction")->trigger();QVERIFY(steps.finished());}
        QVERIFY2(text.startsWith("This sheet shows a sorted or filtered list"),qPrintable(text));QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.shown(),tab);
        bench.toSheet();QTRY_VERIFY(filter->isVisible());
        // After Clear Filter the chart is made.
        filter->findChild<QPushButton *>("clearFilterBannerButton")->click();QTRY_VERIFY_WITH_TIMEOUT(!bench.window->model()->projected(),Wait);OK(bench.settle());tab=bench.openTab("ByRegion");OK(tab);count=bench.ready->count();
        {Steps steps({press("viewChartDialog","createViewChart")});tab->findChild<QAction *>("chartViewAction")->trigger();QVERIFY(steps.finished());}
        OK(bench.committed(count));QCOMPARE(bench.request("/charts",{{"expected_state",bench.info()["state"]}})["charts"].toArray().size(),1);
    }
    void textTypedForAChartIsSavedBeforeAViewCoversTheSheet() {
        Bench bench;OK(bench.start());OK(bench.openTab("Lines"));bench.toSheet();OK(bench.settle());
        const QJsonObject values{{"source",QJsonObject{{"kind","range"},{"sheet","Sheet1"},{"ref","C2:C4"}}}};
        OK(bench.edit({{"action","chart_create"},{"anchor",QJsonObject{{"row",10},{"col",2}}},{"spec",QJsonObject{{"spec_version",1},{"type","column"},{"title",QJsonObject{{"text","Old"}}},
            {"series",QJsonArray{QJsonObject{{"name",QJsonObject{{"text","s"}}},{"values",values}}}}}}}));
        auto *layer=bench.window->findChild<ChartLayer *>();QTRY_VERIFY_WITH_TIMEOUT(!layer->overlays().isEmpty(),Wait);layer->selectNext(1);bench.window->findChild<QDockWidget *>("chartDock")->show();
        auto *title=bench.window->findChild<QLineEdit *>("chartTitle");QTRY_VERIFY_WITH_TIMEOUT(title->isVisible() && title->isEnabled() && title->text()=="Old",Wait);
        title->setFocus();QTRY_VERIFY(title->hasFocus());title->selectAll();QTest::keyClicks(title,"New title");
        auto *tabs=bench.window->findChild<QTabBar *>("viewTabs");QTest::mouseClick(tabs,Qt::LeftButton,{},tabs->tabRect(0).center());
        QTRY_VERIFY_WITH_TIMEOUT(bench.shown(),Wait);OK(bench.rows(bench.shown()));QVERIFY(bench.issues().isEmpty());
        QCOMPARE(bench.request("/charts",{{"expected_state",bench.info()["state"]}})["charts"].toArray().first().toObject()["spec"].toObject()["title"].toObject()["text"].toString(),QString("New title"));
    }
    void everyCommandStaysVisibleInANarrowTab() {
        Bench bench;OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);auto *bar=tab->findChild<QToolBar *>("viewCommands");auto *more=bar->findChild<QToolButton *>("qt_toolbar_ext_button");QVERIFY(more);
        const QStringList commands{"Refresh","Sort","Copy","Create chart…","Export…","Edit view…","Close view"};
        const auto texts=[&]{QTest::qWait(50);QStringList found;for(auto *button:bar->findChildren<QToolButton *>())if(button!=more && button->isVisible() && bar->rect().contains(button->geometry()))found.append(QAccessible::queryAccessibleInterface(button)->text(QAccessible::Name));return found;};
        QCOMPARE(texts().size(),commands.size());QCOMPARE(bar->toolButtonStyle(),Qt::ToolButtonTextBesideIcon);QVERIFY(!more->isVisible());
        bench.window->resize(bench.window->minimumSizeHint().expandedTo(QSize(560,480)));QTRY_COMPARE(bar->toolButtonStyle(),Qt::ToolButtonIconOnly);
        for(const auto &command:commands)QVERIFY2(texts().contains(command),qPrintable(command+" is hidden. Visible: "+texts().join(", ")));QVERIFY(!more->isVisible());
        for(auto *button:bar->findChildren<QToolButton *>())if(button!=more){QCOMPARE(button->toolButtonStyle(),Qt::ToolButtonIconOnly);QVERIFY(!button->icon().isNull() && !button->toolTip().isEmpty());}
        // With the keyboard as well
        bench.grid(tab)->setFocus();QSet<QString> reached;QTRY_VERIFY(bench.grid(tab)->hasFocus());
        for(int i=0;i<60;++i){QTest::keyClick(QApplication::focusWidget(),Qt::Key_Tab);auto *focus=QApplication::focusWidget();if(!focus)break;if(bar->isAncestorOf(focus))reached.insert(QAccessible::queryAccessibleInterface(focus)->text(QAccessible::Name));}
        for(const auto &command:commands)QVERIFY2(reached.contains(command),qPrintable(command+" is not reached"));
        bench.window->resize(1280,860);QTRY_COMPARE(bar->toolButtonStyle(),Qt::ToolButtonTextBesideIcon);QCOMPARE(texts().size(),commands.size());
    }
    void newViewsStartFromEveryPlaceWherePeopleLook() {
        Bench bench;OK(bench.start());
        // Each way opens the wizard, with rows when it starts with data or a view.
        const auto wizard=[&]{ViewWizard *found=nullptr;QTest::qWaitFor([&]{for(auto *dialog:bench.window->findChildren<ViewWizard *>())if(dialog->isVisible())found=dialog;return found!=nullptr;},Wait);return found;};
        const auto closed=[&](ViewWizard *dialog){const QPointer<ViewWizard> gone(dialog);if(dialog)dialog->reject();return dialog && QTest::qWaitFor([&]{return !gone;},Wait);};
        const auto started=[&]{auto *dialog=wizard();return dialog && dialog->windowTitle()=="New view" && dialog->sql().isEmpty() && closed(dialog);};
        const auto shows=[&](const QString &from){auto *dialog=wizard();return dialog && QTest::qWaitFor([&]{return dialog->current() && dialog->sql().endsWith("FROM "+from);},Wait) && closed(dialog);};
        bench.trigger("newViewAction");QVERIFY(started());
        bench.window->findChild<QToolButton *>("workbookNavigatorNewViewButton")->click();QVERIFY(started());
        // The command palette lists both, with every view.
        {Steps steps({[&](QWidget *modal){auto *input=modal->findChild<QLineEdit *>();if(!input)return false;input->setText("New view");auto *list=modal->findChild<QAbstractItemView *>();if(!list || !list->model()->rowCount())return false;QTest::keyClick(input,Qt::Key_Return);return true;}});bench.window->findChild<QAction *>("commandPaletteAction")->trigger();QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}QVERIFY(started());
        // From an open view as well, whose tab stays open.
        auto *tab=bench.openTab("Lines");OK(tab);bench.window->findChild<QToolButton *>("workbookNavigatorNewViewButton")->click();QVERIFY(started());QCOMPARE(bench.shown(),tab);
        tab->findChild<QAction *>("editViewAction")->trigger();QVERIFY(shows("Sales"));QCOMPARE(bench.shown(),tab);tab->findChild<QAction *>("closeViewTabAction")->trigger();
        // The context menus of a cell and of a sheet tab
        {Steps steps({[&](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);if(!menu || menu->objectName()!="cellContextMenu" || !menu->actions().contains(bench.window->findChild<QAction *>("querySelectionAction")))return false;menu->close();return true;}});
            auto *viewport=bench.window->findChild<QTableView *>("grid")->viewport();emit viewport->customContextMenuRequested(QPoint(150,80));QVERIFY(steps.finished());}
        {Steps steps({[&](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);auto *action=bench.window->findChild<QAction *>("newViewAction");if(!menu || menu->objectName()!="sheetTabContextMenu" || !menu->actions().contains(action))return false;menu->close();action->trigger();return true;}});
            emit bench.window->findChild<QTabBar *>("sheets")->customContextMenuRequested(QPoint(10,10));QVERIFY(steps.finished());}
        QVERIFY(started());
        // Query this range uses the name that the range already has, and makes one for another range.
        bench.select(1,1,4,5);const auto sources=bench.info()["sources"].toArray().size();bench.trigger("querySelectionAction");QVERIFY(shows("Sales"));QCOMPARE(bench.info()["sources"].toArray().size(),sources);
        bench.select(1,1,3,2);const auto count=bench.ready->count();
        bench.trigger("querySelectionAction",{[](QWidget *modal){if(modal->objectName()!="querySelectionOptions")return false;modal->findChild<QLineEdit *>("sourceName")->setText("Part");static_cast<QDialog *>(modal)->accept();return true;}});OK(bench.committed(count));
        QVERIFY(shows("Part"));QCOMPARE(bench.info()["sources"].toArray().size(),sources+1);
    }
    void theTabWorksWithTheKeyboardAlone() {
        Bench bench;OK(bench.start());auto *window=bench.window.get();auto *tab=bench.openTab("Lines");OK(tab);window->activateWindow();
        // From the grid with Tab through the commands to the tab bars and back. Every stop has a name.
        QSet<QString> reached;QTRY_VERIFY(QApplication::focusWidget());
        for(int i=0;i<60;++i) {
            QTest::keyClick(QApplication::focusWidget(),Qt::Key_Tab);auto *focus=QApplication::focusWidget();if(!focus)break;
            if(!tab->isAncestorOf(focus) && focus->objectName()!="sheets" && focus->objectName()!="viewTabs")continue;
            auto *accessible=QAccessible::queryAccessibleInterface(focus);QVERIFY2(accessible && !accessible->text(QAccessible::Name).isEmpty(),qPrintable(focus->objectName()+focus->metaObject()->className()));
            reached.insert(focus->objectName().isEmpty()?accessible->text(QAccessible::Name):focus->objectName());
        }
        for(const auto &wanted:{"sheets","viewTabs","viewGrid","sortViewButton","Refresh","Export…","Create chart…","Close view"})QVERIFY2(reached.contains(wanted),qPrintable(QString(wanted)+" is not reached. Reached: "+QStringList(reached.values()).join(", ")));
        auto *sheets=window->findChild<QTabBar *>("sheets"),*views=window->findChild<QTabBar *>("viewTabs");
        sheets->setFocus();QTest::keyClick(sheets,Qt::Key_Return);QTRY_VERIFY(window->findChild<QTableView *>("grid")->hasFocus());views->setFocus();QTest::keyClick(views,Qt::Key_Return);QTRY_VERIFY(bench.grid(tab)->hasFocus());
        // The menu of the grid has every command.
        {Steps steps({[&](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);if(!menu || menu->objectName()!="viewContextMenu")return false;QStringList names;for(auto *action:menu->actions())names.append(action->objectName());menu->close();
            for(const auto *name:{"copyViewAction","sortViewAscendingAction","refreshViewAction","chartViewAction","exportViewAction","editViewAction","closeViewTabAction"})if(!names.contains(name))return false;return true;}});
            QContextMenuEvent event(QContextMenuEvent::Keyboard,QPoint(),QPoint());QApplication::sendEvent(bench.grid(tab),&event);QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);}
        // The menu gives the focus back. On macOS the offscreen platform leaves no window active after a menu, unlike the real one.
        QCOMPARE(window->focusWidget(),bench.grid(tab));window->activateWindow();QTRY_VERIFY(bench.grid(tab)->hasFocus());
        // The keys that close the window still do that, so the tab has a button instead.
        for(auto *button:tab->findChildren<QToolButton *>())if(button->text()=="Close view"){button->setFocus();QTest::keyClick(button,Qt::Key_Space);break;}
        QTRY_VERIFY(!bench.shown());QTRY_VERIFY(window->findChild<QTableView *>("grid")->hasFocus());
    }

    // ---- Pictures for a person to look at ----
    void picturesOfTheViewTab() {
        const auto directory=qEnvironmentVariable("DATAHORIZON_VIEW_SCREENSHOTS");
        if(directory.isEmpty())QSKIP("Set DATAHORIZON_VIEW_SCREENSHOTS to a directory to save pictures.");
        QVERIFY(QDir().mkpath(directory));
#ifdef Q_OS_WIN
        QApplication::setFont(QFont("Segoe UI",9));
#endif
        const auto light=QApplication::palette();const auto restore=qScopeGuard([&]{QApplication::setPalette(light);});
        for(const bool dark:{false,true}) {
            if(dark)QApplication::setPalette(darkColors());
            const auto shoot=[&](QWidget *widget,const QString &name){QTest::qWait(200);QVERIFY(widget->grab().save(QDir(directory).filePath("tab-"+name+(dark?"-dark.png":"-light.png"))));};
            Bench bench;OK(bench.start());auto *window=bench.window.get();
            // A chart needs a second sheet, and a value with an error shows the note about it.
            OK(bench.edit(cellsEdit({{"#N/A"}},4,3)));OK(bench.view("With_a_long_name_that_somebody_gave_it_for_the_monthly_report","SELECT Code, Region, Qty, Total, Note, 'A rather long text in a column of its own' AS Remark FROM Sales"));
            shoot(window,"sheet");auto *tab=bench.openTab("Lines");OK(tab);shoot(window,"open");
            bench.grid(tab)->setCurrentIndex(bench.grid(tab)->model()->index(1,2));tab->findChild<QAction *>("sortViewDescendingAction")->trigger();OK(bench.rows(tab));
            OK(bench.openTab("With_a_long_name_that_somebody_gave_it_for_the_monthly_report"));bench.window->findChild<QTabBar *>("viewTabs")->setCurrentIndex(0);
            OK(bench.elsewhere(cellsEdit({{"12"}},2,3)));QTRY_VERIFY_WITH_TIMEOUT(bench.old(tab)->isVisible(),Wait);shoot(window,"old");
            window->resize(640,480);shoot(window,"narrow");window->resize(1280,860);
            {Steps steps({[&](QWidget *popup){if(popup->objectName()!="viewContextMenu")return false;shoot(popup,"menu");popup->close();return true;}});QContextMenuEvent event(QContextMenuEvent::Keyboard,QPoint(),QPoint());QApplication::sendEvent(bench.grid(tab),&event);QVERIFY(steps.finished());}
            // The window has not heard of the change yet, so the first attempt reads the workbook again.
            {Steps steps({[&](QWidget *modal){if(modal->objectName()!="viewChartDialog")return false;modal->findChild<QPushButton *>("createViewChart")->click();return true;},[&](QWidget *modal){
                auto *create=modal->findChild<QPushButton *>("createViewChart");if(!create->isEnabled() || bench.busy())return false;shoot(modal,"chart");create->click();return true;}});
                tab->findChild<QAction *>("chartViewAction")->trigger();QVERIFY(steps.finished());QTRY_VERIFY_WITH_TIMEOUT(!bench.shown() && !bench.busy(),Wait);}
            QTest::qWait(1500);shoot(window,"charted");
            // The dialogs that name the chart
            OK(bench.sqlPage());bench.queries()->loadView(bench.id("views","Lines"));QTRY_COMPARE_WITH_TIMEOUT(window->findChild<QLabel *>("savedQueryName")->text(),QString("View: Lines"),Wait);window->findChild<QPlainTextEdit *>("querySql")->setPlainText("SELECT Code, Region FROM Sales");
            {Steps steps({[&](QWidget *modal){if(modal->objectName()!="saveViewDialog" || !modal->findChild<QPushButton *>("confirmSaveView")->isEnabled())return false;shoot(modal,"save");static_cast<QDialog *>(modal)->reject();return true;}});window->findChild<QPushButton *>("saveView")->click();}
            {Steps steps({[&](QWidget *modal){if(modal->objectName()!="deleteViewReview")return false;shoot(modal,"delete");static_cast<QDialog *>(modal)->reject();return true;}});window->findChild<QPushButton *>("deleteView")->click();}
            shoot(window,"editor");bench.queries()->discardDefinition();
            // Needs attention, and a view that is gone
            const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();QCOMPARE(outside(path,"UPDATE cells SET source=CASE col WHEN 3 THEN 'Region' ELSE 'Qty' END WHERE row=1 AND col IN (2,3)"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());
            auto *tree=bench.window->findChild<QTreeWidget *>("workbookNavigatorTree");tree->setCurrentItem(tree->findItems("Best",Qt::MatchStartsWith|Qt::MatchRecursive).value(0));QTest::keyClick(tree,Qt::Key_Return);shoot(bench.window.get(),"attention");
            bench.window->resize(640,480);shoot(bench.window.get(),"attention-narrow");
        }
    }
    void picturesOfTheDialogs() {
        const auto directory=qEnvironmentVariable("DATAHORIZON_VIEW_SCREENSHOTS");
        if(directory.isEmpty())QSKIP("Set DATAHORIZON_VIEW_SCREENSHOTS to a directory to save pictures.");
        QVERIFY(QDir().mkpath(directory));
#ifdef Q_OS_WIN
        QApplication::setFont(QFont("Segoe UI",9));  // The offscreen platform would pick any font.
#endif
        const auto light=QApplication::palette();const auto restore=qScopeGuard([&]{QApplication::setPalette(light);});
        for(const bool dark:{false,true}) {
            if(dark)QApplication::setPalette(darkColors());
            const auto shoot=[&](QWidget *widget,const QString &name){
                QTest::qWait(150);QVERIFY(widget->grab().save(QDir(directory).filePath(name+(dark?"-dark.png":"-light.png"))));};
            Bench bench;OK(bench.start());
            bench.type(1,2,"Area");QTRY_VERIFY_WITH_TIMEOUT(!bench.notice().isEmpty(),Wait);OK(bench.settle());shoot(bench.window.get(),"notice");OK(bench.undo());
            // The prompt at first, with fixes, and complete
            bench.columns(2,1);bench.trigger("deleteColumnsAction",{yes()});auto *dialog=bench.prompt();OK(dialog);shoot(dialog,"prompt-open");
            bench.button(dialog,"ByRegion","editAffectedView")->click();auto *editor=dialog->findChild<ViewSqlDialog *>();editor->findChild<QPushButton *>("useViewSql")->click();
            QTRY_VERIFY_WITH_TIMEOUT(editor->findChild<QLabel *>("viewSqlStatus")->accessibleName().startsWith("This SQL"),Wait);shoot(editor,"prompt-sql-error");editor->reject();
            OK(bench.fix(dialog,"Lines"));OK(bench.rewrite(dialog,"ByRegion","SELECT Code, sum(Total) AS Region FROM Sales GROUP BY 1 HAVING sum(Total)>3"));shoot(dialog,"prompt-partly");
            OK(bench.rewrite(dialog,"Best","SELECT Region FROM ByRegion"));shoot(dialog,"prompt-complete");OK(bench.cancelled(dialog));
            bench.columns(1,5);bench.trigger("deleteColumnsAction",{yes()});dialog=bench.prompt();OK(dialog);OK(bench.fix(dialog,"Lines"));shoot(dialog,"prompt-delete");OK(bench.cancelled(dialog));
            // A new export with another column order, and one that lost a column
            bench.paste(Reordered);dialog=bench.prompt();OK(dialog);shoot(dialog,"match-open");dialog->resize(dialog->minimumSize());shoot(dialog,"match-narrow");dialog->resize(880,480);
            bench.button(dialog,"Lines","editAffectedView")->click();editor=dialog->findChild<ViewSqlDialog *>();shoot(editor,"match-sql");editor->reject();
            OK(bench.fix(dialog,"Lines"));shoot(dialog,"match-one");OK(bench.matchAll(dialog));shoot(dialog,"match-complete");dialog->refused("The review has no such view");shoot(dialog,"match-refused");OK(bench.cancelled(dialog));
            auto lost=Reordered;for(int i=0;i<lost.size();++i)lost[i][0]=i?QString::number(i*5):QString("Discount");
            bench.paste(lost);dialog=bench.prompt();OK(dialog);shoot(dialog,"match-lost");OK(bench.cancelled(dialog));
            // Every column has a new name
            bench.paste({{"Id","Place","Pieces","Sum","Hint"}});dialog=bench.prompt();OK(dialog);shoot(dialog,"follow-open");dialog->resize(dialog->minimumSize());shoot(dialog,"follow-narrow");dialog->resize(880,480);
            OK(bench.fix(dialog,"Lines","followRenames"));shoot(dialog,"follow-one");OK(bench.cancelled(dialog));
            // The same question from a job
            QFile csv(bench.temp.filePath("export.csv"));QVERIFY(csv.open(QIODevice::WriteOnly));for(const auto &line:std::as_const(Reordered))csv.write(line.join(',').toUtf8()+'\n');csv.close();
            bool asked=false,stopped=false;QTimer job;job.setInterval(100);connect(&job,&QTimer::timeout,this,[&]{
                auto *jobs=bench.window->findChild<QDialog *>("operationJobsDialog");if(!jobs || !jobs->isVisible())return;auto *start=jobs->findChild<QPushButton *>("startOperationJob");
                auto *review=jobs->findChild<ViewReviewDialog *>();auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget());auto *source=jobs->findChild<QLineEdit *>("operationJobSource");
                if(source->text().isEmpty()){source->setText(csv.fileName());jobs->findChild<QPushButton *>("prepareOperationJob")->click();}
                else if(box && box->objectName()=="operationJobExecutionReview")box->button(QMessageBox::Yes)->click();
                else if(review && review->isVisible()){if(!Bench::checking(review) && !asked){asked=true;shoot(review,"job-prompt");review->reject();}}
                else if(asked && !stopped){stopped=true;shoot(jobs,"job-stopped");jobs->reject();}
                else if(!asked && start->isEnabled() && !box)QTimer::singleShot(0,start,&QPushButton::click);
            });
            job.start();bench.trigger("operationJobsAction");job.stop();QVERIFY(stopped);OK(bench.settle());
            // The SQL editor
            OK(bench.sqlPage());bench.queries()->loadView(bench.id("views","ByRegion"));QTRY_COMPARE_WITH_TIMEOUT(bench.window->findChild<QLabel *>("savedQueryName")->text(),QString("View: ByRegion"),Wait);
            bench.item("ByRegion")->setExpanded(true);shoot(bench.window.get(),"editor-view");
            const auto picture=[&](const QString &dialogName,const QString &file,const QString &readyLabel,const QString &wait){return [=](QWidget *modal){if(modal->objectName()!=dialogName)return false;
                if(!readyLabel.isEmpty()){const auto text=modal->findChild<QLabel *>(readyLabel)->accessibleName();if(text.isEmpty() || text.startsWith(wait))return false;}
                shoot(modal,file);static_cast<QDialog *>(modal)->reject();return true;};};
            auto *sql=bench.window->findChild<QPlainTextEdit *>("querySql");auto *save=bench.window->findChild<QPushButton *>("saveAsView");
            const auto attempt=[&](const QString &text,const QString &file){sql->setPlainText(text);Steps steps({picture("saveViewDialog",file,"saveViewResult","Checking")});save->click();QVERIFY(steps.finished());};
            attempt("SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region HAVING sum(Total) > 3 LIMIT 5","save-view");
            attempt("SELECT s.Qty, p.Name FROM Sales s FULL JOIN People p ON s.Code = p.Code","save-view-error");
            {Steps steps({picture("saveViewDialog","rename-view","saveViewResult","Checking")});sql->setPlainText(bench.sql("ByRegion"));bench.window->findChild<QPushButton *>("renameView")->click();}
            {Steps steps({picture("deleteViewReview","delete-view","","")});bench.window->findChild<QPushButton *>("deleteView")->click();}
            bench.command("Sales","sourceRangeMenuAction",{picture("sourceRangeDialog","source-range","","")});
            // Long names and many views
            bench.queries()->discardDefinition();bench.sheets();OK(bench.edit(cellsEdit({{"a_column_name_that_someone_exported_from_another_system_and_never_shortened_because_it_worked"+QString(120,'x')}},1,5)));
            const auto column=bench.source(1,5);
            for(int i=0;i<14;++i)OK(bench.prepare({bench.saveView(QString("a_view_with_the_longest_name_that_the_format_allows_number_%1").arg(i,5,10,QChar('0')).left(64),
                (i%3?QString("SELECT Code, \"%1\" FROM Sales"):QString("SELECT max(\"%1\") AS m, count(*) AS n FROM Sales WHERE \"%1\" > 'a' GROUP BY Code")).arg(column))}));
            bench.columns(5,1);bench.trigger("deleteColumnsAction",{yes()});dialog=bench.prompt();OK(dialog);shoot(dialog,"prompt-many");
            bench.button(dialog,QString("a_view_with_the_longest_name_that_the_format_allows_number_%1").arg(0,5,10,QChar('0')),"editAffectedView")->click();
            shoot(dialog->findChild<ViewSqlDialog *>(),"prompt-sql-long");dialog->findChild<ViewSqlDialog *>()->reject();OK(bench.cancelled(dialog));
            // Needs attention
            const auto path=bench.temp.filePath("views.dhwb");bench.window.reset();QCOMPARE(outside(path,"DROP VIEW Lines"),QString());QCOMPARE(outside(path,"UPDATE cells SET source='',kind='auto' WHERE row=1 AND col=9"),QString());
            bench.open("views.dhwb");OK(bench.failure.isEmpty());OK(bench.sqlPage());bench.schema()->setCurrentItem(bench.item("Joined"));shoot(bench.window.get(),"needs-attention");
            // Columns that another program moved
            Bench moved;{Bench &bench=moved;OK(bench.start());const auto file=bench.temp.filePath("views.dhwb");bench.window.reset();
                QCOMPARE(outside(file,"UPDATE cells SET source=CASE col WHEN 3 THEN 'Region' ELSE 'Qty' END WHERE row=1 AND col IN (2,3)"),QString());bench.open("views.dhwb");OK(bench.failure.isEmpty());OK(bench.sqlPage());
                bench.banner("viewAttentionBanner")->findChild<QPushButton *>("showAttentionButton")->click();bench.schema()->setCurrentItem(bench.item("ByRegion"));shoot(bench.window.get(),"moved-list");
                Steps steps({picture("saveViewDialog","moved-save","saveViewResult","Checking")});bench.window->findChild<QPushButton *>("repairView")->click();QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);
                QTRY_VERIFY_WITH_TIMEOUT(bench.window->findChild<QLabel *>("savedQueryName")->text()=="View: ByRegion",Wait);shoot(bench.window.get(),"moved-open");}
        }
    }
};

int main(int argc,char **argv) {
    QApplication app(argc,argv);app.setOrganizationName("DataHorizonTests");app.setApplicationName("views");
    ViewsDesktopTests tests;return QTest::qExec(&tests,argc,argv);
}
#include "test_views_desktop.moc"
