// SPDX-License-Identifier: GPL-3.0-only
// The keys that DataHorizon shares with Excel (desktop/excelkeys.h), pressed in a window with a real service.
// docs/design/excel-shortcut-audit.md has the comparison with Excel.
#include "excelkeys.h"
#include "formulaeditor.h"
#include "view_bench.h"

using Command=ExcelKeys::Command;

class ExcelShortcutTests : public QObject {
    Q_OBJECT
    static QList<Command> commands(){QList<Command> all;for(int i=0;i<int(Command::Count);++i)all.append(Command(i));return all;}
    static QTableView *grid(const Bench &bench){return bench.window->findChild<QTableView *>("grid");}
    static QAction *action(const Bench &bench,const char *name){return bench.window->findChild<QAction *>(name);}
    /// Presses a key with the focus in @p widget. A closed dialog can leave the window inactive, and then no shortcut works.
    static void press(QWidget *widget,const QKeySequence &key) {
        widget->window()->activateWindow();widget->setFocus();
        if(!QTest::qWaitFor([&]{return QApplication::focusWidget()==widget;},Wait))qWarning("%s has no focus",qPrintable(widget->objectName()));
        QTest::keySequence(widget,key);
    }
    static QRect selected(const Bench &bench) {
        const auto ranges=grid(bench)->selectionModel()->selection();if(ranges.size()!=1)return {};
        return QRect(QPoint(ranges[0].left()+1,ranges[0].top()+1),QPoint(ranges[0].right()+1,ranges[0].bottom()+1));
    }
    static QJsonObject style(Bench &bench,int row,int col) {
        const auto cells=bench.request("/range",{{"sheet",bench.window->model()->sheet()},{"r1",row},{"r2",row},{"c1",col},{"c2",col}})["cells"].toArray();
        return cells.isEmpty()?QJsonObject():cells[0].toObject()["style"].toObject();
    }
private slots:
    // ---- The lists, for both platforms on any computer ----
    void everyCommandHasDistinctKeys_data() {QTest::addColumn<bool>("mac");QTest::newRow("macOS")<<true;QTest::newRow("Windows and Linux")<<false;}
    void everyCommandHasDistinctKeys() {
        QFETCH(bool,mac);QHash<QKeySequence,int> owner;
        for(const auto command:commands())for(const auto &key:ExcelKeys::keys(command,mac)) {
            QVERIFY2(!key.isEmpty() && key.count()==1 && key[0].key()!=Qt::Key_unknown,qPrintable(QString::number(int(command))));
            QVERIFY2(!owner.contains(key),qPrintable(key.toString()+" has two commands"));owner[key]=int(command);
            // Windows reports AltGr as Ctrl+Alt (#237).
            if(!mac)QVERIFY2((key[0].keyboardModifiers()&(Qt::ControlModifier|Qt::AltModifier))!=(Qt::ControlModifier|Qt::AltModifier),qPrintable(key.toString()));
        }
        // Only the alignment keys are special to Excel for Mac.
        for(const auto command:commands())if(command!=Command::AlignLeft && command!=Command::AlignCenter)QVERIFY2(!ExcelKeys::keys(command,mac).isEmpty(),qPrintable(QString::number(int(command))));
    }
    void excelNamesTheseKeys() {
        const auto has=[](Command command,bool mac,const char *key){return ExcelKeys::keys(command,mac).contains(QKeySequence(QLatin1String(key)));};
        for(const bool mac:{true,false}){QVERIFY(has(Command::InsertTable,mac,"Ctrl+T"));QVERIFY(has(Command::FillRight,mac,"Ctrl+R"));QVERIFY(has(Command::InsertFunction,mac,"Shift+F3"));QVERIFY(has(Command::AddSheet,mac,"Shift+F11"));}
        QVERIFY(has(Command::GoTo,false,"Ctrl+G"));QVERIFY(has(Command::GoTo,true,"Meta+G"));QVERIFY(has(Command::AutoFilter,false,"Ctrl+Shift+L"));QVERIFY(has(Command::AutoFilter,true,"Ctrl+Shift+F"));
        QVERIFY(has(Command::Strikethrough,false,"Ctrl+5"));QVERIFY(has(Command::Strikethrough,true,"Ctrl+Shift+X"));QVERIFY(has(Command::NextSheet,false,"Ctrl+PgDown"));QVERIFY(has(Command::NextSheet,true,"Meta+PgDown"));
    }
    void noTwoCommandsOfTheWindowShareAKey() {
        Bench bench;OK(bench.start(false));QHash<QKeySequence,QAction *> owner;
        for(auto *found:bench.window->findChildren<QAction *>()) {
            // The Escape and Enter actions are on only during a pick, and never together. The tab of a view has its own keys.
            // The Python workspace is a window of its own. A menu is one too, but belongs to the window that shows it.
            const auto *parent=qobject_cast<QWidget *>(found->parent());while(parent && parent->window()==parent && qobject_cast<const QMenu *>(parent))parent=parent->parentWidget();
            if((parent && parent->window()!=bench.window.get()) || !found->isEnabled() || found->shortcutContext()==Qt::WidgetWithChildrenShortcut)continue;
            for(const auto &key:found->shortcuts()) {
                QVERIFY2(!owner.contains(key) || owner[key]==found,qPrintable(QString("%1: %2 and %3").arg(key.toString(),found->text(),owner.value(key)?owner[key]->text():QString())));
                owner[key]=found;
            }
        }
        QVERIFY2(owner.size()>60,qPrintable(QString::number(owner.size())));
        for(const auto &[key,name]:{std::pair{"Ctrl+R","fillRightAction"},std::pair{"F5","refreshStoredDataAction"},std::pair{"Ctrl+T","insertTableAction"}}) {
            const auto *found=owner.value(QKeySequence(QLatin1String(key)));QVERIFY2(found && found==action(bench,name),qPrintable(QString("%1 belongs to %2").arg(QLatin1String(key),found?found->objectName():QString("nothing"))));
        }
    }

    // ---- On a sheet ----
    void theTableKeyMakesATable() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit(Sales)));
        for(const auto &key:ExcelKeys::keys(Command::InsertTable)) {
            bench.select(1,1,4,5);const auto before=bench.ready->count();
            {Steps steps({[](QWidget *modal){auto *dialog=qobject_cast<TableDialog *>(modal);if(!dialog)return false;dialog->accept();return true;}});press(grid(bench),key);QVERIFY2(QTest::qWaitFor([&]{return steps.finished();},Wait),qPrintable(key.toString()));}
            OK(bench.committed(before));QVERIFY(bench.window->model()->sheetTablesIndex().tableAt(1,1).isValid());OK(bench.undo());QVERIFY(!bench.window->model()->sheetTablesIndex().tableAt(1,1).isValid());
        }
    }
    void fillRightAndRefreshHaveTheirOwnKeys() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"7"}})));
        bench.select(1,1,1,3);auto before=bench.ready->count();press(grid(bench),QKeySequence("Ctrl+R"));OK(bench.committed(before));QCOMPARE(bench.source(1,3),QString("7"));
        const auto sent=bench.receipts->count();before=bench.ready->count();press(grid(bench),QKeySequence("F5"));OK(bench.committed(before));QCOMPARE(bench.receipts->count(),sent);
    }
    void formatKeysChangeTheSelection_data() {
        QTest::addColumn<int>("command");QTest::addColumn<QString>("property");QTest::addColumn<QJsonValue>("value");
        const auto row=[](const char *name,Command command,const char *property,const QJsonValue &value){QTest::newRow(name)<<int(command)<<QString(property)<<value;};
        row("strikethrough",Command::Strikethrough,"strike",true);row("bold",Command::Bold,"bold",true);row("italic",Command::Italic,"italic",true);row("underline",Command::Underline,"underline","single");
        row("number",Command::Number,"format","number");row("currency",Command::Currency,"format","currency");row("percentage",Command::Percentage,"format","percent");row("scientific",Command::Scientific,"number_format","0.00E+00");
        row("date",Command::Date,"format","date_iso");row("time",Command::Time,"format","time24");
        if(ExcelKeys::Mac){row("left",Command::AlignLeft,"align","left");row("center",Command::AlignCenter,"align","center");}
    }
    void formatKeysChangeTheSelection() {
        QFETCH(int,command);QFETCH(QString,property);QFETCH(QJsonValue,value);
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"1234.5"}})));
        for(const auto &key:ExcelKeys::keys(Command(command))) {
            bench.select(1,1,1,1);const auto before=bench.ready->count();press(grid(bench),key);OK(bench.committed(before));
            QVERIFY2(style(bench,1,1)[property]==value,qPrintable(key.toString()));OK(bench.undo());
        }
    }
    void sheetKeysMoveBetweenSheetsWithoutWrapping() {
        Bench bench;OK(bench.start(false));auto *tabs=bench.window->findChild<QTabBar *>("sheets");
        {const auto before=bench.ready->count();Steps steps({[](QWidget *modal){auto *box=qobject_cast<QInputDialog *>(modal);if(!box)return false;box->accept();return true;}});press(grid(bench),QKeySequence("Shift+F11"));OK(bench.committed(before));}
        QCOMPARE(tabs->count(),2);tabs->setCurrentIndex(0);OK(bench.settle());
        const auto next=ExcelKeys::keys(Command::NextSheet),previous=ExcelKeys::keys(Command::PreviousSheet);
        for(int i=0;i<next.size();++i) {
            press(grid(bench),previous[i]);QCOMPARE(tabs->currentIndex(),0);press(grid(bench),next[i]);QVERIFY2(tabs->currentIndex()==1,qPrintable(QString("%1 busy=%2 %3 focus=%4").arg(next[i].toString()).arg(bench.busy()).arg(bench.status(),QApplication::focusWidget()?QApplication::focusWidget()->objectName():QString())));QCOMPARE(bench.window->model()->sheet(),tabs->tabData(1).toString());
            press(grid(bench),next[i]);QCOMPARE(tabs->currentIndex(),1);press(grid(bench),previous[i]);QCOMPARE(tabs->currentIndex(),0);
        }
    }
    void selectionKeysWorkInTheGrid() {
        Bench bench;OK(bench.start(false));const int rows=bench.window->model()->rowCount(),columns=bench.window->model()->columnCount();
        bench.select(3,2,4,3);press(grid(bench),ExcelKeys::keys(Command::SelectRow)[0]);QCOMPARE(selected(bench),QRect(1,3,columns,2));
        bench.select(3,2,4,3);press(grid(bench),ExcelKeys::keys(Command::SelectColumn)[0]);QCOMPARE(selected(bench),QRect(2,1,2,rows));
        bench.select(5,4,5,4);press(grid(bench),ExcelKeys::keys(Command::ExtendToStart)[0]);QCOMPARE(selected(bench),QRect(1,1,4,5));
        bench.select(5,4,5,4);press(grid(bench),ExcelKeys::keys(Command::GoToStart)[0]);QCOMPARE(selected(bench),QRect(1,1,1,1));
        // With frozen panes the start is the first cell that scrolls.
        bench.select(3,2,3,2);bench.trigger("freezePanesAction");bench.select(9,6,9,6);auto *current=bench.window->focusWidget();Q_UNUSED(current);
        press(grid(bench),ExcelKeys::keys(Command::GoToStart)[0]);QCOMPARE(selected(bench),QRect(2,3,1,1));
        // Go to: the address is ready to be replaced.
        press(grid(bench),ExcelKeys::keys(Command::GoTo)[0]);auto *address=bench.window->findChild<QLineEdit *>("address");QVERIFY(address->hasFocus());QCOMPARE(address->selectedText(),address->text());
        QTest::keyClicks(address,"D7");QTest::keyClick(address,Qt::Key_Return);QCOMPARE(selected(bench),QRect(4,7,1,1));
    }
    void hidingAndShowingKeys() {
        Bench bench;OK(bench.start(false));
        bench.select(3,2,3,2);press(grid(bench),ExcelKeys::keys(Command::HideRows)[0]);QVERIFY(grid(bench)->isRowHidden(2));OK(bench.settle());
        for(const auto &key:ExcelKeys::keys(Command::ShowRows)){press(grid(bench),key);QVERIFY(!grid(bench)->isRowHidden(2));}OK(bench.settle());
        bench.select(3,2,3,2);press(grid(bench),ExcelKeys::keys(Command::HideColumns)[0]);QVERIFY(grid(bench)->isColumnHidden(1));OK(bench.settle());
        press(grid(bench),ExcelKeys::keys(Command::ShowColumns)[0]);QVERIFY(!grid(bench)->isColumnHidden(1));
    }
    void insertAndDeleteAskOnlyWithoutWholeRowsOrColumns() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"1","2"},{"3","4"}})));
        const auto pick=[](const char *name){return [name](QWidget *modal){auto *button=modal->findChild<QPushButton *>(name);if(!button || modal->objectName()!="rowsOrColumnsDialog")return false;button->click();return true;};};
        const auto run=[&](Command command,QList<std::function<bool(QWidget *)>> dialogs) {
            const auto before=bench.ready->count();Steps steps(dialogs);press(grid(bench),ExcelKeys::keys(command)[0]);
            if(!QTest::qWaitFor([&]{return steps.finished();},Wait)){bench.failure=QString("no dialog for %1: %2 %3").arg(ExcelKeys::keys(command)[0].toString(),bench.status(),QDebug::toString(selected(bench)));return false;}return bench.committed(before);};
        bench.rows(1,1);OK(run(Command::InsertCells,{yes()}));QCOMPARE(bench.source(2,1),QString("1"));
        bench.rows(1,1);OK(run(Command::DeleteCells,{yes()}));QCOMPARE(bench.source(1,1),QString("1"));
        bench.columns(1,1);OK(run(Command::InsertCells,{yes()}));QCOMPARE(bench.source(1,2),QString("1"));
        bench.select(1,1,1,1);OK(run(Command::DeleteCells,{pick("entireColumnsButton"),yes()}));QCOMPARE(bench.source(1,1),QString("1"));
        bench.select(1,1,1,1);OK(run(Command::InsertCells,{pick("entireRowsButton"),yes()}));QCOMPARE(bench.source(2,1),QString("1"));
        bench.select(1,1,1,1);OK(run(Command::DeleteCells,{pick("entireRowsButton"),yes()}));QCOMPARE(bench.source(1,1),QString("1"));
        // Cancel changes nothing.
        const auto sent=bench.receipts->count();bench.select(1,1,1,1);
        {Steps steps({[](QWidget *modal){if(modal->objectName()!="rowsOrColumnsDialog")return false;QTest::keyClick(modal,Qt::Key_Escape);return true;}});press(grid(bench),ExcelKeys::keys(Command::InsertCells)[0]);QVERIFY(steps.finished());}
        QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.source(1,1),QString("1"));
    }
    void clearContentsKeys() {
        Bench bench;OK(bench.start(false));
        for(const auto &key:ExcelKeys::keys(Command::ClearContents)){OK(bench.edit(cellsEdit({{"5"}})));bench.select(1,1,1,1);const auto before=bench.ready->count();press(grid(bench),key);OK(bench.committed(before));QCOMPARE(bench.source(1,1),QString());}
    }
    void theContextMenuOpensFromTheKeyboard() {
        Bench bench;OK(bench.start(false));bench.select(2,2,2,2);grid(bench)->setFocus();
        const auto opens=[&](const std::function<void()> &press){
            bool opened=false;
            Steps steps({[&](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);if(!menu || menu->objectName()!="cellContextMenu")return false;opened=true;menu->close();return true;}});
            press();return QTest::qWaitFor([&]{return opened;},Wait);
        };
        // The platform makes this event of the keys, except on macOS, where the window has to see the keys themselves.
        QVERIFY(opens([&]{QContextMenuEvent event(QContextMenuEvent::Keyboard,QPoint(5,5),grid(bench)->mapToGlobal(QPoint(5,5)));QApplication::sendEvent(grid(bench),&event);}));
        if(ExcelKeys::Mac){
            QVERIFY(opens([&]{QTest::keyClick(grid(bench),Qt::Key_F10,Qt::ShiftModifier);}));
            QVERIFY(opens([&]{QTest::keyClick(grid(bench),Qt::Key_Menu);}));
        }
    }

    // ---- Where text is typed, the keys belong to the text ----
    void keysInAFormulaStayInTheFormula() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"5"}})));const auto sent=bench.receipts->count();
        bench.select(2,2,2,2);auto *line=bench.window->findChild<QLineEdit *>("source");line->setFocus();QTest::keyClicks(line,"=A1");
        QTest::keyClick(line,Qt::Key_F4);QCOMPARE(line->text(),QString("=$A$1"));
        if(ExcelKeys::Mac){QTest::keyClick(line,Qt::Key_T,Qt::ControlModifier);QCOMPARE(line->text(),QString("=A$1"));}
        line->setText("=A1");line->setModified(true);line->end(false);QTest::keyClicks(line,"+2");QTest::keySequence(line,QKeySequence(QKeySequence::Undo));const auto undone=line->text();QVERIFY(undone!="=A1+2");
        for(const auto &key:ExcelKeys::keys(Command::Redo)){QTest::keySequence(line,key);QCOMPARE(line->text(),QString("=A1+2"));QTest::keySequence(line,QKeySequence(QKeySequence::Undo));QCOMPARE(line->text(),undone);}
        QTest::keyClick(line,Qt::Key_Space,Qt::ShiftModifier);QVERIFY(line->text().endsWith(' '));QCOMPARE(selected(bench),QRect(2,2,1,1));
        QTest::keyClick(line,Qt::Key_Backspace);QCOMPARE(line->text(),undone);QTest::keyClick(line,Qt::Key_Escape);
        QCOMPARE(bench.receipts->count(),sent);QVERIFY(!QApplication::activeModalWidget());
    }

    // ---- On the tab of a view nothing may change ----
    void noKeyChangesAWorkbookBehindAView() {
        Bench bench;OK(bench.start());auto *tab=bench.openTab("Lines");OK(tab);const auto before=bench.everything();const auto sent=bench.receipts->count();
        // These open something that belongs to the whole workbook or the application, also beside a view.
        const QSet<Command> open{Command::SaveCopy,Command::InsertFunction,Command::CommandPalette,Command::CommandBand,Command::PythonWorkspace};
        bench.grid(tab)->setFocus();QTRY_VERIFY(bench.grid(tab)->hasFocus());
        for(const auto command:commands())if(!open.contains(command))for(const auto &key:ExcelKeys::keys(command)) {
            QTest::keySequence(bench.grid(tab),key);QCoreApplication::processEvents();
            QVERIFY2(!QApplication::activeModalWidget() && !QApplication::activePopupWidget(),qPrintable(key.toString()+" opened something"));
            QVERIFY2(bench.receipts->count()==sent && bench.shown()==tab,qPrintable(key.toString()));
        }
        OK(bench.settle());QCOMPARE(bench.everything(),before);
        QTest::keySequence(bench.grid(tab),ExcelKeys::keys(Command::InsertTable)[0]);QVERIFY2(bench.says(tab).contains("A view is read-only."),qPrintable(bench.says(tab)));
        // Back on the sheet the same key works.
        bench.toSheet();bench.select(1,8,3,9);Steps steps({[](QWidget *modal){auto *dialog=qobject_cast<TableDialog *>(modal);if(!dialog)return false;dialog->reject();return true;}});
        press(grid(bench),ExcelKeys::keys(Command::InsertTable)[0]);QTRY_VERIFY_WITH_TIMEOUT(steps.finished(),Wait);QCOMPARE(bench.receipts->count(),sent);
    }
};

QTEST_MAIN(ExcelShortcutTests)
#include "test_excel_shortcuts.moc"
