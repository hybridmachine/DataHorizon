// SPDX-License-Identifier: GPL-3.0-only
// The keys that DataHorizon shares with Excel (desktop/excelkeys.h), pressed in a window with a real service.
// docs/design/excel-shortcut-audit.md has the comparison with Excel.
#include "altgrletters.h"
#include "excelkeys.h"
#include "formulaeditor.h"
#include "functionhelper.h"
#include "view_bench.h"
#include <QSplitter>

using Command=ExcelKeys::Command;

/// A field on a platform where the Redo keys of the window are not standard keys, as Command+Y on macOS.
class OtherPlatformLine : public QLineEdit {
public:
    using QLineEdit::QLineEdit;
protected:
    bool event(QEvent *event) override {if(event->type()==QEvent::ShortcutOverride && ExcelKeys::matches(static_cast<QKeyEvent *>(event),Command::Redo)){event->ignore();return true;}return QLineEdit::event(event);}
    void keyPressEvent(QKeyEvent *event) override {if(ExcelKeys::matches(event,Command::Redo))event->ignore();else QLineEdit::keyPressEvent(event);}
};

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
        // No key with Ctrl+Alt outside macOS, in the window and in the Python workspace: it can be a letter (#237).
        const auto letter=[](const QKeySequence &key){for(int i=0;i<key.count();++i)if((key[uint(i)].keyboardModifiers()&(Qt::ControlModifier|Qt::AltModifier))==(Qt::ControlModifier|Qt::AltModifier))return !ExcelKeys::Mac;return false;};
        bench.trigger("pythonWorkspaceAction");QVERIFY(QTest::qWaitFor([&]{return bench.window->findChild<QMainWindow *>("pythonWorkspace")!=nullptr;},Wait));
        for(const auto *found:bench.window->findChildren<QAction *>())for(const auto &key:found->shortcuts())QVERIFY2(!letter(key),qPrintable(found->text()+": "+key.toString()));
        for(const auto *found:bench.window->findChildren<QShortcut *>())for(const auto &key:found->keys())QVERIFY2(!letter(key),qPrintable(found->objectName()+": "+key.toString()));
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

    // ---- Letters that need AltGr ----
    // Windows reports AltGr as Ctrl+Alt, and the key as the letter that it makes.
    void altGrTypesLetters_data() {
        QTest::addColumn<int>("key");QTest::addColumn<Qt::KeyboardModifiers>("modifiers");QTest::addColumn<QString>("text");
        const Qt::KeyboardModifiers altGr=Qt::ControlModifier|Qt::AltModifier;
        for(const auto &[name,text,shift]:{std::tuple{"Polish a",u"ą",false},{"Polish c",u"ć",false},{"Polish C",u"Ć",true},{"Polish e",u"ę",false},{"German at",u"@",false},{"German euro",u"€",false},
                                           {"German backslash",u"\\",false},{"German bracket",u"[",false},{"Spanish tilde",u"~",false}}) {
            const auto letter=QString(text);QTest::newRow(name)<<int(letter.toUpper()[0].unicode())<<(shift?altGr|Qt::ShiftModifier:altGr)<<letter;
        }
    }
    void altGrTypesLetters() {
        QFETCH(int,key);QFETCH(Qt::KeyboardModifiers,modifiers);QFETCH(QString,text);
        // On other systems the app leaves these keys alone. This filter does there what the app does on Windows.
        AltGrLetters windows(nullptr,true);if(!AltGrLetters::Windows)qApp->installEventFilter(&windows);
        const auto type=[&](QWidget *widget){QTest::sendKeyEvent(QTest::Click,widget,Qt::Key(key),text,modifiers);};
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"old"}})));
        // In the grid, the letter starts an edit that replaces the cell, like any other letter.
        bench.select(1,1,1,1);grid(bench)->setFocus();
        // Ctrl+Alt with a key that makes no letter is no letter.
        QTest::sendKeyEvent(QTest::Click,grid(bench),Qt::Key(key),QString(),modifiers);QCOMPARE(QApplication::focusWidget(),grid(bench));
        type(grid(bench));
        auto *editor=qobject_cast<QLineEdit *>(QApplication::focusWidget());QVERIFY2(editor && editor!=bench.window->findChild<QLineEdit *>("source"),"no edit was started");QCOMPARE(editor->text(),text);
        type(editor);QCOMPARE(editor->text(),text+text);
        auto before=bench.ready->count();QTest::keyClick(editor,Qt::Key_Return);OK(bench.committed(before));QCOMPARE(bench.source(1,1),text+text);
        // A frozen row is a table of its own.
        bench.trigger("freezeTopRowAction");auto *top=bench.window->findChild<QTableView *>("frozenTopRow");QVERIFY(top && top->isVisible());
        bench.select(1,1,1,1);top->setFocus();type(top);editor=qobject_cast<QLineEdit *>(QApplication::focusWidget());QVERIFY2(editor && editor->text()==text,"no edit was started in the frozen row");
        before=bench.ready->count();QTest::keyClick(editor,Qt::Key_Return);OK(bench.committed(before));QCOMPARE(bench.source(1,1),text);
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

    void theContextMenuIsForTheActiveCell() {
        Bench bench;OK(bench.start(false));
        const auto opensAt=[&](QWidget *pane) {
            QPoint corner;
            Steps steps({[&](QWidget *popup){auto *menu=qobject_cast<QMenu *>(popup);if(!menu || menu->objectName()!="cellContextMenu")return false;corner=menu->pos();menu->close();return true;}});
            QContextMenuEvent event(QContextMenuEvent::Keyboard,QPoint(5,5),pane->mapToGlobal(QPoint(5,5)));QApplication::sendEvent(pane,&event);
            if(!QTest::qWaitFor([&]{return steps.finished();},Wait))return QPoint(-1,-1);
            return corner;
        };
        const auto inside=[&](const QPoint &corner,QTableView *view){return QRect(view->viewport()->mapToGlobal(QPoint(0,0)),view->viewport()->size()).contains(corner);};
        // Scrolled away: the cell comes back into view, and stays the active one.
        bench.select(2,2,2,2);grid(bench)->verticalScrollBar()->setValue(grid(bench)->verticalScrollBar()->maximum());
        QVERIFY(!grid(bench)->viewport()->rect().intersects(grid(bench)->visualRect(grid(bench)->currentIndex())));
        QVERIFY(inside(opensAt(grid(bench)),grid(bench)));QCOMPARE(selected(bench),QRect(2,2,1,1));
        // The focus is in a frozen pane that does not have the cell.
        bench.select(3,2,3,2);bench.trigger("freezePanesAction");bench.select(9,6,9,6);
        for(const char *name:{"frozenTopRow","frozenFirstColumn","frozenCorner"}) {
            auto *pane=bench.window->findChild<QTableView *>(name);QVERIFY(pane);
            QVERIFY2(inside(opensAt(pane),grid(bench)),name);QCOMPARE(selected(bench),QRect(6,9,1,1));QCOMPARE(grid(bench)->currentIndex(),bench.window->model()->index(8,5));
        }
        // And the other way round.
        bench.select(1,1,1,1);QVERIFY(inside(opensAt(grid(bench)),bench.window->findChild<QTableView *>("frozenCorner")));QCOMPARE(selected(bench),QRect(1,1,1,1));
    }
    void clearKeysNeedTheFocusInTheGrid() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"5"}})));bench.select(1,1,1,1);const auto sent=bench.receipts->count();
        auto *issues=bench.window->findChild<QDockWidget *>("issuesDock");issues->show();
        QList<QWidget *> others{issues->findChild<QPlainTextEdit *>(),bench.window->findChild<QTreeWidget *>(),bench.window->findChild<QTabBar *>("sheets")};
        for(auto *other:others) {
            QVERIFY(other);other->setFocusPolicy(Qt::StrongFocus);
            for(const auto &key:ExcelKeys::keys(Command::ClearContents)){press(other,key);QVERIFY2(!bench.busy(),qPrintable(other->objectName()+' '+key.toString()));}
        }
        QTest::qWait(100);QVERIFY(!bench.busy());QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.source(1,1),QString("5"));
        // A frozen pane is part of the grid.
        bench.select(2,2,2,2);bench.trigger("freezePanesAction");bench.select(1,1,1,1);const auto before=bench.ready->count();
        press(bench.window->findChild<QTableView *>("frozenCorner"),ExcelKeys::keys(Command::ClearContents)[0]);OK(bench.committed(before));QCOMPARE(bench.source(1,1),QString());
    }
    void insertAndDeleteDoNotAskWhenTheyCannotWork() {
        Bench bench;OK(bench.start(false));bench.select(3,2,3,2);bench.trigger("hideRowsAction");OK(bench.settle());bench.select(1,1,1,1);
        for(const auto command:{Command::InsertCells,Command::DeleteCells}) {
            bool asked=false;Steps steps({[&](QWidget *modal){asked=true;modal->close();return true;}});
            press(grid(bench),ExcelKeys::keys(command)[0]);QVERIFY(!asked);
        }
        QVERIFY2(bench.issues().contains("Show hidden rows and columns"),qPrintable(bench.issues()));
    }
    void goToClosesTheFunctionHelper() {
        Bench bench;OK(bench.start(false));bench.select(2,2,2,2);auto *line=bench.window->findChild<QLineEdit *>("source");
        auto *helper=bench.window->findChild<FunctionHelperDialog *>();QVERIFY(helper);
        line->setFocus();QTest::keyClicks(line,"=SUM(");QTRY_VERIFY_WITH_TIMEOUT(helper->isVisible(),Wait);
        // From a field of the helper, not from the formula line.
        QLineEdit *field=nullptr;for(auto *found:helper->findChildren<QLineEdit *>())if(found->isVisible() && found->property("dhParamIndex").isValid()){field=found;break;}
        QVERIFY(field);press(field,ExcelKeys::keys(Command::GoTo)[0]);
        QVERIFY(bench.window->findChild<QLineEdit *>("address")->hasFocus());QVERIFY(!helper->isVisible());
    }

    // ---- Where text is typed, the keys belong to the text ----
    void redoKeysInPanelsStayInTheText() {
        Bench bench;OK(bench.start(false));OK(bench.edit(cellsEdit({{"5"}})));OK(bench.undo());const auto sent=bench.receipts->count();
        QVERIFY(action(bench,"redoAction")->isEnabled());
        // The address box, and each kind of field that a panel can have. A floating panel is a window of its own.
        auto *address=bench.window->findChild<QLineEdit *>("address");
        auto *dock=new QDockWidget(bench.window.get());auto *body=new QSplitter(dock);dock->setWidget(body);bench.window->addDockWidget(Qt::RightDockWidgetArea,dock);
        auto *line=new OtherPlatformLine(body);auto *text=new QTextEdit(body);auto *plain=new QPlainTextEdit(body);auto *combo=new QComboBox(body);combo->setEditable(true);
        for(QWidget *field:QList<QWidget *>{line,text,plain,combo})body->addWidget(field);
        const auto content=[&](QWidget *field)->QString {
            if(auto *found=qobject_cast<QLineEdit *>(field))return found->text();
            if(auto *found=qobject_cast<QComboBox *>(field))return found->currentText();
            return field==text?text->toPlainText():plain->toPlainText();
        };
        for(const bool floating:{false,true}) {
            dock->setFloating(floating);dock->show();
            for(QWidget *field:QList<QWidget *>{address,line,text,plain,combo})for(const auto &key:ExcelKeys::keys(Command::Redo)) {
                if(auto *found=qobject_cast<QLineEdit *>(field))found->clear();else if(field==combo)combo->clearEditText();else if(field==text)text->clear();else plain->clear();
                field->window()->activateWindow();field->setFocus();QTRY_VERIFY(field->hasFocus());
                QTest::keyClicks(field,"ab");QTest::keySequence(field,QKeySequence(QKeySequence::Undo));const auto undone=content(field);QVERIFY(undone!="ab");
                QTest::keySequence(field,key);QVERIFY2(content(field)=="ab",qPrintable(QString("%1 %2: %3").arg(field->metaObject()->className(),key.toString(),content(field))));
            }
        }
        QTest::qWait(100);QCOMPARE(bench.receipts->count(),sent);QCOMPARE(bench.source(1,1),QString());
        // In the grid the same keys redo the edit.
        const auto before=bench.ready->count();press(grid(bench),ExcelKeys::keys(Command::Redo)[0]);OK(bench.committed(before));QCOMPARE(bench.source(1,1),QString("5"));
    }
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
