// SPDX-License-Identifier: GPL-3.0-only
#include <QtTest/QtTest>
#include <QAction>
#include <QCoreApplication>
#include <QDockWidget>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QSettings>
#include <QTabBar>
#include <QTableView>
#include <QTemporaryDir>
#include <QToolBar>
#include <QWidget>

#include "commandband.h"
#include "commandpalette.h"
#include "inlinebanner.h"
#include "mainwindow.h"
#include "workbooknavigator.h"

#include "test_modern_ui_theme.h"
#include "test_modern_ui_overlays.h"
#include "test_modern_ui_band.h"
#include "test_modern_ui_nav.h"
#include "test_modern_ui_grid.h"

class ModernUiTests : public QObject {
    Q_OBJECT
private slots:
    void phase1ThemeAndIcons() { ModernUiThemeTests::runAll(); }
    void phase1InlineBannerAndPalette() { ModernUiOverlayTests::runAll(); }
    void phase2CommandBand() { ModernUiBandTests::runAll(); }
    void phase2WorkbookNavigator() { ModernUiNavTests::runAll(); }
    void phase2GridChrome() { ModernUiGridTests::runAll(); }

    void phase3MainWindowIntegration() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());

        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath(QStringLiteral("modern-ui-views.ini"));

        {
            MainWindow window(options);
            window.show();
            QCoreApplication::processEvents();

            // Modern UI widgets and actions
            auto *band = window.findChild<CommandBand *>(QStringLiteral("commandBand"));
            auto *navDock = window.findChild<QDockWidget *>(QStringLiteral("workbookNavigatorDock"));
            auto *nav = window.findChild<WorkbookNavigator *>(QStringLiteral("workbookNavigator"));
            auto *formulaBar = window.findChild<QWidget *>(QStringLiteral("formulaBarContainer"));
            auto *paletteAction = window.findChild<QAction *>(QStringLiteral("commandPaletteAction"));
            auto *densityAction = window.findChild<QAction *>(QStringLiteral("toggleCommandBandDensityAction"));
            auto *filterBanner = window.findChild<InlineBanner *>(QStringLiteral("activeFilterBanner"));
            auto *pickingBanner = window.findChild<InlineBanner *>(QStringLiteral("pickingBanner"));
            auto *ruleBanner = window.findChild<InlineBanner *>(QStringLiteral("ruleRejectionBanner"));
            auto *refreshBanner = window.findChild<InlineBanner *>(QStringLiteral("externalRefreshBanner"));

            QVERIFY(band != nullptr);
            QVERIFY(navDock != nullptr);
            QVERIFY(nav != nullptr);
            QVERIFY(formulaBar != nullptr);
            QVERIFY(paletteAction != nullptr);
            QVERIFY(densityAction != nullptr);
            QVERIFY(filterBanner != nullptr);
            QVERIFY(pickingBanner != nullptr);
            QVERIFY(ruleBanner != nullptr);
            QVERIFY(refreshBanner != nullptr);

            // Single filter summary label backed directly by InlineBanner::messageLabel()
            auto *listSummary = window.findChild<QLabel *>(QStringLiteral("listCriteriaSummary"));
            QVERIFY(listSummary != nullptr);
            QCOMPARE(listSummary, filterBanner->messageLabel());
            QCOMPARE(window.findChildren<QLabel *>(QStringLiteral("listCriteriaSummary")).size(), 1);
            QCOMPARE(listSummary->textFormat(), Qt::PlainText);
            QVERIFY(!listSummary->isVisible());

            // Legacy critical objectNames preserved intact
            auto *toolbar = window.findChild<QToolBar *>(QStringLiteral("workbookToolbar"));
            auto *address = window.findChild<QLineEdit *>(QStringLiteral("address"));
            auto *source = window.findChild<QLineEdit *>(QStringLiteral("source"));
            auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
            auto *sheets = window.findChild<QTabBar *>(QStringLiteral("sheets"));
            auto *storageStatus = window.findChild<QLabel *>(QStringLiteral("storageStatus"));
            auto *selectionSummary = window.findChild<QLabel *>(QStringLiteral("selectionSummary"));
            auto *insertChartAction = window.findChild<QAction *>(QStringLiteral("insertChartAction"));
            auto *pythonWorkspaceAction = window.findChild<QAction *>(QStringLiteral("pythonWorkspaceAction"));
            auto *relationalWorkbenchAction = window.findChild<QAction *>(QStringLiteral("relationalWorkbenchAction"));

            QVERIFY(toolbar != nullptr);
            QVERIFY(toolbar->isHidden());
            QVERIFY(address != nullptr);
            QVERIFY(source != nullptr);
            QVERIFY(grid != nullptr);
            QVERIFY(sheets != nullptr);
            QVERIFY(storageStatus != nullptr);
            QVERIFY(selectionSummary != nullptr);
            QVERIFY(insertChartAction != nullptr);
            QVERIFY(pythonWorkspaceAction != nullptr);
            QVERIFY(relationalWorkbenchAction != nullptr);

            // Phase 0 default: navigator hidden when no rich objects exist
            QVERIFY(navDock->isHidden());

            // Window hide/show must NOT write modernUi/navigatorVisible
            const QString uiSettingsPath = options.viewStatePath + QStringLiteral(".ui.ini");
            {
                QSettings uiSettings(uiSettingsPath, QSettings::IniFormat);
                QVERIFY(!uiSettings.contains(QStringLiteral("modernUi/navigatorVisible")));
            }
            window.hide();
            QCoreApplication::processEvents();
            window.show();
            QCoreApplication::processEvents();
            {
                QSettings uiSettings(uiSettingsPath, QSettings::IniFormat);
                QVERIFY(!uiSettings.contains(QStringLiteral("modernUi/navigatorVisible")));
            }

            // Narrow 560x440 resize succeeds cleanly without overflowing width
            QVERIFY2(window.minimumSizeHint().width() <= 560,
                     qPrintable(QStringLiteral("MainWindow minimumSizeHint().width() = %1 > 560")
                                    .arg(window.minimumSizeHint().width())));
            window.resize(560, 440);
            QCoreApplication::processEvents();
            QVERIFY(window.width() <= 560);
            QVERIFY(grid->viewport()->width() > 100);
            QVERIFY(grid->viewport()->height() > 100);
            window.resize(560, 300);
            QCoreApplication::processEvents();
            QVERIFY(grid->viewport()->width() > 100);
            QVERIFY(grid->viewport()->height() > 100);
            window.resize(560, 440);

            // Command Band density cycling & persistence
            QCOMPARE(band->density(), CommandBand::Density::Expanded);
            band->cycleDensity();
            QCOMPARE(band->density(), CommandBand::Density::Compact);

            // User-toggled navigator visibility persistence
            navDock->toggleViewAction()->trigger();
            QCoreApplication::processEvents();
            QVERIFY(!navDock->isHidden());
            {
                QSettings uiSettings(uiSettingsPath, QSettings::IniFormat);
                QVERIFY(uiSettings.contains(QStringLiteral("modernUi/navigatorVisible")));
                QCOMPARE(uiSettings.value(QStringLiteral("modernUi/navigatorVisible")).toBool(), true);
            }

            // Window hide/show must NOT corrupt persisted navigatorVisible=true
            window.hide();
            QCoreApplication::processEvents();
            window.show();
            QCoreApplication::processEvents();
            {
                QSettings uiSettings(uiSettingsPath, QSettings::IniFormat);
                QCOMPARE(uiSettings.value(QStringLiteral("modernUi/navigatorVisible")).toBool(), true);
            }

            // Resize with navigator visible preserves healthy grid geometry
            window.resize(900, 640);
            QCoreApplication::processEvents();
            QVERIFY(grid->width() > 0);
            QVERIFY(grid->height() > 0);

            // Command Palette opens via action, populates entries, and closes on Escape
            paletteAction->trigger();
            QCoreApplication::processEvents();
            auto *palette = window.findChild<CommandPaletteDialog *>(QStringLiteral("commandPaletteDialog"));
            QVERIFY(palette != nullptr);
            QVERIFY(palette->isVisible());
            auto *paletteList = palette->findChild<QListWidget *>(QStringLiteral("commandPaletteList"));
            QVERIFY(paletteList != nullptr);
            QVERIFY(paletteList->count() > 0);
            auto *paletteInput = palette->findChild<QLineEdit *>(QStringLiteral("commandPaletteInput"));
            QVERIFY(paletteInput != nullptr);
            QTest::keyClick(paletteInput, Qt::Key_Escape);
            QCoreApplication::processEvents();
            QVERIFY(!palette->isVisible());
        }

        // Second MainWindow instance restores persisted density & navigator preference
        {
            MainWindow secondWindow(options);
            auto *secondBand = secondWindow.findChild<CommandBand *>(QStringLiteral("commandBand"));
            auto *secondNavDock = secondWindow.findChild<QDockWidget *>(QStringLiteral("workbookNavigatorDock"));
            QVERIFY(secondBand != nullptr);
            QVERIFY(secondNavDock != nullptr);
            QCOMPARE(secondBand->density(), CommandBand::Density::Compact);
            QVERIFY(!secondNavDock->isHidden());
        }
    }
};

QTEST_MAIN(ModernUiTests)
#include "test_modern_ui.moc"
