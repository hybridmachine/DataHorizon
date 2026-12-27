// SPDX-License-Identifier: GPL-3.0-only
// File > Open Recent: the stored list, and the menu in a window with a real service.
#include "appsettings.h"
#include "commandpalette.h"
#include "excelkeys.h"
#include "view_bench.h"
#include <QFileDialog>
#include <QSettings>

class RecentWorkbookTests : public QObject {
    Q_OBJECT
    static QString touch(const QTemporaryDir &temp,const QString &name) {
        const QFileInfo file(temp.filePath(name));QDir().mkpath(file.absolutePath());QFile out(file.absoluteFilePath());if(!out.open(QIODevice::WriteOnly))return {};
        out.close();return file.canonicalFilePath();
    }
    static QString canonical(const Bench &bench,const QString &name){return QFileInfo(bench.temp.filePath(name)).canonicalFilePath();}
    static AppSettings settings(const Bench &bench){return AppSettings(bench.temp.filePath("views.ini.ui.ini"));}
    static QMenu *menu(const Bench &bench){return bench.window->findChild<QMenu *>("openRecentMenu");}
    static QStringList labels(const Bench &bench){QStringList result;for(auto *action:menu(bench)->actions())if(!action->isSeparator())result.append(action->text());return result;}
    static bool openAgain(Bench &bench,const QString &name,bool create=false) {
        const auto before=bench.ready->count();bench.window->openBook(bench.temp.filePath(name),create);return bench.committed(before);
    }
private slots:
    // ---- The stored list ----
    void keepsTheNewestFive() {
        QTemporaryDir temp;const auto ini=temp.filePath("ui.ini");AppSettings settings(ini);QVERIFY(settings.recentWorkbooks().isEmpty());QStringList files;
        for(int i=0;i<6;++i){files.prepend(touch(temp,QString("book%1.dhwb").arg(i)));settings.addRecentWorkbook(files.first());}
        QCOMPARE(settings.recentWorkbooks(),files.mid(0,5));
        // A new object reads the same file, as after a restart. Other settings stay.
        settings.setShowFunctionHelperOnEdit(false);AppSettings again(ini);QCOMPARE(again.recentWorkbooks(),files.mid(0,5));
        again.addRecentWorkbook(files[3]);QCOMPARE(again.recentWorkbooks(),QStringList({files[3],files[0],files[1],files[2],files[4]}));
        again.removeRecentWorkbook(files[1]);QCOMPARE(again.recentWorkbooks(),QStringList({files[3],files[0],files[2],files[4]}));
        again.clearRecentWorkbooks();QVERIFY(AppSettings(ini).recentWorkbooks().isEmpty());QVERIFY(!AppSettings(ini).showFunctionHelperOnEdit());
    }
    void oneFileIsListedOnce() {
        QTemporaryDir temp;AppSettings settings(temp.filePath("ui.ini"));const auto file=touch(temp,"folder/book.dhwb"),other=touch(temp,"other.dhwb");
        settings.addRecentWorkbook(file);settings.addRecentWorkbook(other);settings.addRecentWorkbook(temp.filePath("folder/../folder/./book.dhwb"));QCOMPARE(settings.recentWorkbooks(),QStringList({file,other}));
#ifndef Q_OS_WIN
        QVERIFY(QFile::link(file,temp.filePath("link.dhwb")));settings.addRecentWorkbook(temp.filePath("link.dhwb"));QCOMPARE(settings.recentWorkbooks(),QStringList({file,other}));
#endif
#if defined(Q_OS_WIN) || defined(Q_OS_MACOS)
        // Another spelling is the same file only where the volume ignores case.
        const auto shouted=temp.filePath("folder/BOOK.dhwb");
        if(QFileInfo::exists(shouted)){settings.addRecentWorkbook(shouted);QCOMPARE(settings.recentWorkbooks().size(),2);QVERIFY(QFileInfo(settings.recentWorkbooks()[0])==QFileInfo(file));}
        else {const auto second=touch(temp,"folder/BOOK.dhwb");settings.addRecentWorkbook(second);QCOMPARE(settings.recentWorkbooks(),QStringList({second,file,other}));settings.removeRecentWorkbook(second);}
#endif
        // A file that is gone can still be removed.
        QVERIFY(QFile::remove(other));settings.removeRecentWorkbook(other);QCOMPARE(settings.recentWorkbooks().size(),1);
    }
    void ignoresAnUnusableList() {
        QTemporaryDir temp;const auto ini=temp.filePath("ui.ini");{QSettings raw(ini,QSettings::IniFormat);raw.setValue("recentWorkbooks/paths",QStringList({"","relative.dhwb",temp.filePath("a.dhwb")}));}
        AppSettings settings(ini);QCOMPARE(settings.recentWorkbooks(),QStringList(temp.filePath("a.dhwb")));settings.addRecentWorkbook({});QCOMPARE(settings.recentWorkbooks().size(),1);
        AppSettings none{QString()};none.addRecentWorkbook(temp.filePath("a.dhwb"));QVERIFY(none.recentWorkbooks().isEmpty());
    }

    // ---- The menu ----
    void listsWhatWasOpenedAndOpensIt() {
        Bench bench;OK(bench.start(false));auto *file=qobject_cast<QMenu *>(menu(bench)->parentWidget());QVERIFY(file);
        const auto entries=file->actions();const auto place=entries.indexOf(menu(bench)->menuAction());QVERIFY(place>0);QCOMPARE(entries[place-1]->text(),QString("&Open…"));
        QCOMPARE(labels(bench),QStringList({"&1 views.dhwb","Clear Recent"}));OK(openAgain(bench,"R&D.dhwb",true));
        QCOMPARE(labels(bench),QStringList({"&1 R&&D.dhwb","&2 views.dhwb","Clear Recent"}));QCOMPARE(menu(bench)->actions()[0]->toolTip(),QDir::toNativeSeparators(canonical(bench,"R&D.dhwb")));
        const auto before=bench.ready->count();bench.trigger("openRecentAction2");OK(bench.committed(before));
        QCOMPARE(QFileInfo(bench.info()["path"].toString()).fileName(),QString("views.dhwb"));QCOMPARE(labels(bench),QStringList({"&1 views.dhwb","&2 R&&D.dhwb","Clear Recent"}));
        // The next window has the same list.
        bench.open("R&D.dhwb");QVERIFY2(bench.failure.isEmpty(),qPrintable(bench.failure));QCOMPARE(labels(bench),QStringList({"&1 R&&D.dhwb","&2 views.dhwb","Clear Recent"}));
    }
    void theCommandPaletteNamesThem() {
        Bench bench;OK(bench.start(false));OK(openAgain(bench,"R&D.dhwb",true));
        // Another window has added a file since the menu was last shown.
        QVERIFY(QFile::copy(bench.temp.filePath("views.dhwb"),bench.temp.filePath("late.dhwb")));settings(bench).addRecentWorkbook(bench.temp.filePath("late.dhwb"));QStringList shown;
        QTimer::singleShot(200,bench.window.get(),[&]{auto *palette=QApplication::activeModalWidget();if(!palette)palette=bench.window->findChild<CommandPaletteDialog *>();if(!palette)return;
            for(auto *list:palette->findChildren<QAbstractItemView *>())for(int row=0;row<list->model()->rowCount();++row)shown.append(list->model()->index(row,0).data().toString());palette->close();});
        for(auto *found:bench.window->findChildren<QAction *>())if(found->shortcuts().contains(ExcelKeys::keys(ExcelKeys::Command::CommandPalette)[0])){found->trigger();break;}
        QTRY_VERIFY_WITH_TIMEOUT(!shown.isEmpty(),Wait);const auto all=shown.join('\n');
        for(const char *name:{"Open recent: late.dhwb","Open recent: R&D.dhwb","Open recent: views.dhwb"})QVERIFY2(all.contains(name),qPrintable(all));
        QVERIFY2(!all.contains("1 late.dhwb"),qPrintable(all));
    }
    void sameNamesShowTheirFolders() {
        Bench bench;OK(bench.start(false));QVERIFY(QDir(bench.temp.path()).mkpath("north"));QVERIFY(QDir(bench.temp.path()).mkpath("south"));
        OK(openAgain(bench,"north/sales.dhwb",true));OK(openAgain(bench,"south/sales.dhwb",true));const auto shown=labels(bench);
        QVERIFY2(shown[0].startsWith("&1 sales.dhwb — ") && shown[0].endsWith("south"),qPrintable(shown[0]));QVERIFY2(shown[1].endsWith("north"),qPrintable(shown[1]));QCOMPARE(shown[2],QString("&3 views.dhwb"));
    }
    void untitledWorkbooksAreNotListed() {
        Bench bench;OK(bench.start(false));const auto before=bench.ready->count();
        for(auto *action:bench.window->findChildren<QAction *>())if(action->text()=="&New workbook")action->trigger();
        OK(bench.committed(before));const auto path=bench.info()["path"].toString();QVERIFY2(QFileInfo(path).fileName().startsWith("untitled-"),qPrintable(path));QCOMPARE(labels(bench),QStringList({"&1 views.dhwb","Clear Recent"}));
        // Also when it is opened again from the recovery folder. A name that a person chose is listed.
        OK(openAgain(bench,"views.dhwb"));auto count=bench.ready->count();bench.window->openBook(path);OK(bench.committed(count));QCOMPARE(labels(bench),QStringList({"&1 views.dhwb","Clear Recent"}));
        OK(openAgain(bench,"untitled-ideas.dhwb",true));QCOMPARE(labels(bench)[0],QString("&1 untitled-ideas.dhwb"));
    }
    void aSavedCopyIsListed() {
        Bench bench;OK(bench.start(false));const auto copy=bench.temp.filePath("copy.dhwb");
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);const auto restore=qScopeGuard([]{QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs,false);});
        bench.trigger("saveCopyAction",{[&](QWidget *modal){auto *dialog=qobject_cast<QFileDialog *>(modal);if(!dialog)return false;dialog->selectFile(copy);QMetaObject::invokeMethod(dialog,"accept");return true;}});
        QTRY_COMPARE_WITH_TIMEOUT(labels(bench).size(),3,Wait);QCOMPARE(labels(bench)[0],QString("&1 copy.dhwb"));QCOMPARE(QFileInfo(bench.info()["path"].toString()).fileName(),QString("views.dhwb"));
    }
    void aMissingWorkbookIsReportedAndRemoved() {
        Bench bench;OK(bench.start(false));OK(openAgain(bench,"second.dhwb",true));const auto gone=canonical(bench,"views.dhwb");
        QVERIFY(QTest::qWaitFor([&]{return QFile::remove(gone);},Wait));
        const auto opened=bench.ready->count();bench.trigger("openRecentAction2");QTRY_COMPARE_WITH_TIMEOUT(labels(bench),QStringList({"&1 second.dhwb","Clear Recent"}),Wait);
        QVERIFY2(bench.issues().contains("Cannot find "+QDir::toNativeSeparators(gone)),qPrintable(bench.issues()));QVERIFY(bench.window->findChild<QDockWidget *>("issuesDock")->isVisible());
        QCOMPARE(bench.ready->count(),opened);QCOMPARE(QFileInfo(bench.info()["path"].toString()).fileName(),QString("second.dhwb"));QCOMPARE(settings(bench).recentWorkbooks(),QStringList(canonical(bench,"second.dhwb")));
    }
    void clearEmptiesTheMenu() {
        Bench bench;OK(bench.start(false));bench.trigger("clearRecentAction");QTRY_COMPARE_WITH_TIMEOUT(labels(bench),QStringList({"No recent workbooks","Clear Recent"}),Wait);
        for(auto *action:menu(bench)->actions())QVERIFY(action->isSeparator() || !action->isEnabled());QVERIFY(settings(bench).recentWorkbooks().isEmpty());
        // Another window can fill the list. This one sees it when the menu opens.
        settings(bench).addRecentWorkbook(bench.temp.filePath("views.dhwb"));emit menu(bench)->aboutToShow();QCOMPARE(labels(bench)[0],QString("&1 views.dhwb"));
    }
    void anUnsavedDraftIsAskedAboutFirst() {
        Bench bench;OK(bench.start(false));OK(openAgain(bench,"second.dhwb",true));auto *line=bench.window->findChild<QLineEdit *>("source");
        bench.select(1,1,1,1);line->setFocus();QTest::keyClicks(line,"draft");const auto opened=bench.ready->count();QString title;
        bench.trigger("openRecentAction2",{[&](QWidget *modal){auto *box=qobject_cast<QMessageBox *>(modal);if(!box)return false;title=box->windowTitle();box->button(QMessageBox::No)->click();return true;}});
        OK(bench.failure.isEmpty());QTest::qWait(200);QCOMPARE(bench.ready->count(),opened);QCOMPARE(line->text(),QString("draft"));QCOMPARE(labels(bench)[0],QString("&1 second.dhwb"));QTest::keyClick(line,Qt::Key_Escape);
    }
    void nothingOpensWhileTheWindowIsBusy() {
        Bench bench;OK(bench.start(false));OK(openAgain(bench,"second.dhwb",true));const auto opened=bench.ready->count();bench.trigger("refreshStoredDataAction");QVERIFY(bench.busy());
        QMetaObject::invokeMethod(bench.window->findChild<QAction *>("openRecentAction2"),"triggered",Qt::DirectConnection,Q_ARG(bool,false));
        OK(bench.committed(opened));QTest::qWait(200);QCOMPARE(QFileInfo(bench.info()["path"].toString()).fileName(),QString("second.dhwb"));
    }
};

QTEST_MAIN(RecentWorkbookTests)
#include "test_recent_workbooks.moc"
