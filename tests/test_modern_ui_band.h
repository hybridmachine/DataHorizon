// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "commandband.h"

#include <QAction>
#include <QCoreApplication>
#include <QIcon>
#include <QLabel>
#include <QPixmap>
#include <QSignalSpy>
#include <QStackedWidget>
#include <QTabBar>
#include <QToolButton>
#include <QtTest>

#include <cstddef>
#include <memory>
#include <vector>

namespace ModernUiBandTests {

inline void testObjectNamesAndWorkbookInfo()
{
    CommandBand band;

    QCOMPARE(band.objectName(), QStringLiteral("commandBand"));

    auto *header = band.findChild<QWidget *>(QStringLiteral("commandBandHeader"));
    auto *tabs = band.findChild<QTabBar *>(QStringLiteral("commandBandTabs"));
    auto *stack = band.findChild<QStackedWidget *>(QStringLiteral("commandBandStack"));
    auto *densityBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandDensityButton"));
    auto *paletteBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandPaletteButton"));
    auto *sheetsBtn = band.findChild<QToolButton *>(QStringLiteral("workspaceModeSheetsButton"));
    auto *sqlBtn = band.findChild<QToolButton *>(QStringLiteral("workspaceModeSqlButton"));
    auto *titleLabel = band.findChild<QLabel *>(QStringLiteral("workbookTitleLabel"));
    auto *storagePill = band.findChild<QLabel *>(QStringLiteral("workbookStoragePill"));

    QVERIFY(header != nullptr);
    QVERIFY(tabs != nullptr);
    QVERIFY(stack != nullptr);
    QVERIFY(densityBtn != nullptr);
    QVERIFY(paletteBtn != nullptr);
    QVERIFY(sheetsBtn != nullptr);
    QVERIFY(sqlBtn != nullptr);
    QVERIFY(titleLabel != nullptr);
    QVERIFY(storagePill != nullptr);

    QCOMPARE(tabs->count(), 6);
    QCOMPARE(stack->count(), 8);
    QCOMPARE(band.currentTabIndex(), 0);
    QCOMPARE(band.density(), CommandBand::Density::Expanded);
    QCOMPARE(band.workspaceMode(), CommandBand::WorkspaceMode::Sheets);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::None);
    QVERIFY(sheetsBtn->isChecked());
    QVERIFY(!sqlBtn->isChecked());

    QVERIFY(!band.accessibleName().isEmpty());
    QVERIFY(!tabs->accessibleName().isEmpty());
    QVERIFY(!densityBtn->accessibleName().isEmpty());
    QVERIFY(!paletteBtn->accessibleName().isEmpty());
    QVERIFY(!sheetsBtn->accessibleName().isEmpty());
    QVERIFY(!sqlBtn->accessibleName().isEmpty());

    // Workbook title + storage pill updates
    band.setWorkbookInfo(QStringLiteral("Supplies.dhwb"), QStringLiteral("SQLite Managed"), false);
    QCOMPARE(titleLabel->text(), QStringLiteral("Supplies.dhwb"));
    QCOMPARE(storagePill->text(), QStringLiteral("SQLite Managed"));
    QVERIFY(!storagePill->isHidden());
    QCOMPARE(storagePill->property("dhPillTone").toString(), QStringLiteral("ok"));
    QCOMPARE(storagePill->property("dhReadOnly").toString(), QStringLiteral("false"));

    band.setWorkbookInfo(QStringLiteral("Archive.dhwb"), QStringLiteral("Read-only"), true);
    QCOMPARE(titleLabel->text(), QStringLiteral("Archive.dhwb"));
    QCOMPARE(storagePill->text(), QStringLiteral("Read-only"));
    QCOMPARE(storagePill->property("dhPillTone").toString(), QStringLiteral("warning"));
    QCOMPARE(storagePill->property("dhReadOnly").toString(), QStringLiteral("true"));

    // Python approval & calculation badges
    auto *pyBadge = band.findChild<QLabel *>(QStringLiteral("commandBandPythonApprovalBadge"));
    auto *calcBadge = band.findChild<QLabel *>(QStringLiteral("commandBandCalculationBadge"));
    QVERIFY(pyBadge != nullptr);
    QVERIFY(calcBadge != nullptr);
    QVERIFY(pyBadge->isHidden());
    QVERIFY(calcBadge->isHidden());

    band.setPythonApprovalBadge(QStringLiteral("Approved"), true);
    QVERIFY(!pyBadge->isHidden());
    QCOMPARE(pyBadge->text(), QStringLiteral("Approved"));
    QCOMPARE(pyBadge->property("dhPillTone").toString(), QStringLiteral("ok"));

    band.setPythonApprovalBadge(QStringLiteral("Review Required"), false);
    QCOMPARE(pyBadge->property("dhPillTone").toString(), QStringLiteral("warning"));

    band.setCalculationBadge(QStringLiteral("Up to date"), true);
    QVERIFY(!calcBadge->isHidden());
    QCOMPARE(calcBadge->property("dhPillTone").toString(), QStringLiteral("ok"));

    band.setCalculationBadge(QStringLiteral("Stale"), false);
    QCOMPARE(calcBadge->property("dhPillTone").toString(), QStringLiteral("warning"));
}

inline void testActionBindingPartialAndFull()
{
    CommandBand band;

    QAction saveAction(QStringLiteral("&Save"));
    QAction boldAction(QStringLiteral("Bold"));
    boldAction.setCheckable(true);

    // Custom icon should NOT be overwritten by fallback UiIcons.
    QPixmap customPm(16, 16);
    customPm.fill(Qt::red);
    const QIcon customIcon(customPm);
    QAction pasteAction(customIcon, QStringLiteral("Paste"));

    CommandBand::ActionSet partial;
    partial.byKey.insert(QStringLiteral("save"), &saveAction);
    partial.byKey.insert(QStringLiteral("undo"), nullptr); // explicit null must be safe
    partial.byKey.insert(QStringLiteral("bold"), &boldAction);
    partial.byKey.insert(QStringLiteral("paste"), &pasteAction);
    band.bindActions(partial);

    // Fallback icon was assigned to saveAction because its icon was null.
    QVERIFY(!saveAction.icon().isNull());
    // Existing custom icon on pasteAction was preserved.
    QCOMPARE(pasteAction.icon().cacheKey(), customIcon.cacheKey());

    auto *saveBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandQuick_save"));
    auto *undoBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandQuick_undo"));
    auto *boldBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandAction_home_bold"));
    auto *pasteBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandAction_home_paste"));
    QVERIFY(saveBtn != nullptr);
    QVERIFY(undoBtn != nullptr);
    QVERIFY(boldBtn != nullptr);
    QVERIFY(pasteBtn != nullptr);

    QCOMPARE(saveBtn->defaultAction(), &saveAction);
    QVERIFY(!saveBtn->isHidden());
    QVERIFY(saveBtn->isEnabled());

    // Missing / null action stays hidden & disabled without crashing.
    QVERIFY(undoBtn->defaultAction() == nullptr);
    QVERIFY(undoBtn->isHidden());
    QVERIFY(!undoBtn->isEnabled());

    // Enabled mirroring
    saveAction.setEnabled(false);
    QVERIFY(!saveBtn->isEnabled());
    saveAction.setEnabled(true);
    QVERIFY(saveBtn->isEnabled());

    // Checked mirroring
    QVERIFY(boldBtn->isCheckable());
    QVERIFY(!boldBtn->isChecked());
    boldAction.setChecked(true);
    QVERIFY(boldBtn->isChecked());
    boldAction.setChecked(false);
    QVERIFY(!boldBtn->isChecked());

    // Triggering button triggers bound QAction
    QSignalSpy saveSpy(&saveAction, &QAction::triggered);
    saveBtn->click();
    QCOMPARE(saveSpy.count(), qsizetype(1));

    // Full ActionSet rebinding across all primary & contextual tabs
    const QStringList allKeys = {
        QStringLiteral("save"), QStringLiteral("undo"), QStringLiteral("redo"),
        QStringLiteral("paste"), QStringLiteral("copy"), QStringLiteral("cut"),
        QStringLiteral("painter"), QStringLiteral("bold"), QStringLiteral("italic"),
        QStringLiteral("borders"), QStringLiteral("fillColor"),
        QStringLiteral("alignLeft"), QStringLiteral("alignCenter"),
        QStringLiteral("alignRight"), QStringLiteral("wrap"),
        QStringLiteral("generalFmt"), QStringLiteral("fixed2"),
        QStringLiteral("percent2"), QStringLiteral("moreDecimals"),
        QStringLiteral("fewerDecimals"), QStringLiteral("fillDown"),
        QStringLiteral("clearContents"), QStringLiteral("sortFilter"),
        QStringLiteral("find"), QStringLiteral("insertChart"),
        QStringLiteral("pythonWorkspace"), QStringLiteral("tableFromSelection"),
        QStringLiteral("insertRows"), QStringLiteral("insertCols"),
        QStringLiteral("addSheet"), QStringLiteral("nameManager"),
        QStringLiteral("enterTemporal"), QStringLiteral("functionHelp"),
        QStringLiteral("pickReference"), QStringLiteral("tracePrecedents"),
        QStringLiteral("traceDependents"), QStringLiteral("calculateSelection"),
        QStringLiteral("operationJobs"), QStringLiteral("saveNamedView"),
        QStringLiteral("applyNamedView"), QStringLiteral("clearList"),
        QStringLiteral("relationalWorkbench"), QStringLiteral("importFile"),
        QStringLiteral("exportFile"), QStringLiteral("refreshStored"),
        QStringLiteral("issuesToggle"), QStringLiteral("freezeTopRow"),
        QStringLiteral("freezeFirstColumn"), QStringLiteral("freezePanes"),
        QStringLiteral("unfreezePanes"), QStringLiteral("fitColumns"),
        QStringLiteral("showHidden"), QStringLiteral("savePortableView"),
        QStringLiteral("loadPortableView"), QStringLiteral("navigatorToggle"),
        QStringLiteral("chartDockToggle"), QStringLiteral("issuesDockToggle"),
        QStringLiteral("editChart"), QStringLiteral("chartToFront"),
        QStringLiteral("chartToBack"), QStringLiteral("deleteChart"),
        QStringLiteral("selectNextChart"), QStringLiteral("selectPrevChart"),
    };

    std::vector<std::unique_ptr<QAction>> ownedActions;
    ownedActions.reserve(static_cast<std::size_t>(allKeys.size()));
    CommandBand::ActionSet full;
    for (const QString &key : allKeys) {
        ownedActions.push_back(std::make_unique<QAction>(key));
        full.byKey.insert(key, ownedActions.back().get());
    }
    band.bindActions(full);

    QCOMPARE(undoBtn->defaultAction(), full.byKey.value(QStringLiteral("undo")));
    QVERIFY(!undoBtn->isHidden());
    QVERIFY(undoBtn->isEnabled());

    QSignalSpy undoSpy(full.byKey.value(QStringLiteral("undo")), &QAction::triggered);
    undoBtn->click();
    QCOMPARE(undoSpy.count(), qsizetype(1));
}

inline void testContextualTabsLifecycle()
{
    CommandBand band;
    auto *tabs = band.findChild<QTabBar *>(QStringLiteral("commandBandTabs"));
    auto *stack = band.findChild<QStackedWidget *>(QStringLiteral("commandBandStack"));
    QVERIFY(tabs != nullptr);
    QVERIFY(stack != nullptr);

    band.setActiveTab(CommandBand::PrimaryTab::Formulas);
    QCOMPARE(band.currentTabIndex(), 2);
    QCOMPARE(stack->currentIndex(), 2);
    QCOMPARE(tabs->count(), 6);

    // ChartDesign contextual tab with autoSwitch=true
    band.setContextTab(CommandBand::ContextTab::ChartDesign, true);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::ChartDesign);
    QCOMPARE(tabs->count(), 7);
    QCOMPARE(band.currentTabIndex(), 6);
    QCOMPARE(tabs->tabText(6), QStringLiteral("Chart Design"));
    QCOMPARE(stack->currentIndex(), 6);
    QCOMPARE(band.property("dhContextTone").toString(), QStringLiteral("violet"));

    // Clearing contextual tab removes tab 6 and restores Formulas (index 2)
    band.setContextTab(CommandBand::ContextTab::None);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::None);
    QCOMPARE(tabs->count(), 6);
    QCOMPARE(band.currentTabIndex(), 2);
    QCOMPARE(stack->currentIndex(), 2);
    QVERIFY(band.property("dhContextTone").toString().isEmpty());

    // TableAndSql contextual tab from Data tab (index 3)
    band.setActiveTab(CommandBand::PrimaryTab::Data);
    QCOMPARE(band.currentTabIndex(), 3);
    band.setContextTab(CommandBand::ContextTab::TableAndSql, true);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::TableAndSql);
    QCOMPARE(tabs->count(), 7);
    QCOMPARE(band.currentTabIndex(), 6);
    QCOMPARE(tabs->tabText(6), QStringLiteral("Table & SQL"));
    QCOMPARE(stack->currentIndex(), 7);
    QCOMPARE(band.property("dhContextTone").toString(), QStringLiteral("sapphire"));

    // Clearing restores Data tab (index 3)
    band.setContextTab(CommandBand::ContextTab::None);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::None);
    QCOMPARE(tabs->count(), 6);
    QCOMPARE(band.currentTabIndex(), 3);
    QCOMPARE(stack->currentIndex(), 3);

    // Adding contextual tab with autoSwitch=false leaves current primary tab active
    band.setContextTab(CommandBand::ContextTab::ChartDesign, false);
    QCOMPARE(band.contextTab(), CommandBand::ContextTab::ChartDesign);
    QCOMPARE(tabs->count(), 7);
    QCOMPARE(band.currentTabIndex(), 3);
    QCOMPARE(stack->currentIndex(), 3);
    band.setContextTab(CommandBand::ContextTab::None);
    QCOMPARE(tabs->count(), 6);
    QCOMPARE(band.currentTabIndex(), 3);
}

inline void testDensityCyclingAndTransientReveal()
{
    CommandBand band;
    band.resize(1024, 96);
    band.show();
    QCoreApplication::processEvents();

    auto *tabs = band.findChild<QTabBar *>(QStringLiteral("commandBandTabs"));
    auto *stack = band.findChild<QStackedWidget *>(QStringLiteral("commandBandStack"));
    auto *densityBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandDensityButton"));
    auto *colChartBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandChartType_column"));
    QVERIFY(tabs != nullptr);
    QVERIFY(stack != nullptr);
    QVERIFY(densityBtn != nullptr);
    QVERIFY(colChartBtn != nullptr);

    QSignalSpy densitySpy(&band, &CommandBand::densityChanged);

    // Starts Expanded
    QCOMPARE(band.density(), CommandBand::Density::Expanded);
    QVERIFY(!stack->isHidden());
    QCOMPARE(stack->maximumHeight(), 58);
    QCOMPARE(colChartBtn->toolButtonStyle(), Qt::ToolButtonTextUnderIcon);

    // Expanded -> Compact
    band.cycleDensity();
    QCOMPARE(band.density(), CommandBand::Density::Compact);
    QVERIFY(!stack->isHidden());
    QCOMPARE(stack->maximumHeight(), 36);
    QCOMPARE(colChartBtn->toolButtonStyle(), Qt::ToolButtonTextBesideIcon);
    QCOMPARE(densitySpy.count(), qsizetype(1));
    QCOMPARE(densitySpy.at(0).at(0).value<CommandBand::Density>(), CommandBand::Density::Compact);

    // Compact -> Hidden
    band.cycleDensity();
    QCOMPARE(band.density(), CommandBand::Density::Hidden);
    QVERIFY(stack->isHidden());
    QCOMPARE(densitySpy.count(), qsizetype(2));
    QCOMPARE(densitySpy.at(1).at(0).value<CommandBand::Density>(), CommandBand::Density::Hidden);

    // Clicking a tab in Hidden mode transiently reveals the command stack
    QTest::mouseClick(tabs, Qt::LeftButton, Qt::NoModifier, tabs->tabRect(1).center());
    QCOMPARE(band.density(), CommandBand::Density::Hidden);
    QVERIFY(!stack->isHidden());
    QCOMPARE(band.currentTabIndex(), 1);

    // Escape collapses the transiently revealed stack
    QTest::keyClick(tabs, Qt::Key_Escape);
    QVERIFY(stack->isHidden());

    // Hidden -> Expanded via density button click
    densityBtn->click();
    QCOMPARE(band.density(), CommandBand::Density::Expanded);
    QVERIFY(!stack->isHidden());
    QCOMPARE(stack->maximumHeight(), 58);
    QCOMPARE(colChartBtn->toolButtonStyle(), Qt::ToolButtonTextUnderIcon);
    QCOMPARE(densitySpy.count(), qsizetype(3));
    QCOMPARE(densitySpy.at(2).at(0).value<CommandBand::Density>(), CommandBand::Density::Expanded);
}

inline void testWorkspaceModePaletteAndChartQuickTypes()
{
    CommandBand band;

    auto *sheetsBtn = band.findChild<QToolButton *>(QStringLiteral("workspaceModeSheetsButton"));
    auto *sqlBtn = band.findChild<QToolButton *>(QStringLiteral("workspaceModeSqlButton"));
    auto *paletteBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandPaletteButton"));
    auto *colBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandChartType_column"));
    auto *lineBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandChartType_line"));
    auto *scatterBtn = band.findChild<QToolButton *>(QStringLiteral("commandBandChartType_scatter"));
    QVERIFY(sheetsBtn != nullptr);
    QVERIFY(sqlBtn != nullptr);
    QVERIFY(paletteBtn != nullptr);
    QVERIFY(colBtn != nullptr);
    QVERIFY(lineBtn != nullptr);
    QVERIFY(scatterBtn != nullptr);

    QSignalSpy modeSpy(&band, &CommandBand::workspaceModeRequested);
    QSignalSpy paletteSpy(&band, &CommandBand::commandPaletteRequested);
    QSignalSpy chartSpy(&band, &CommandBand::chartTypeQuickRequested);

    sqlBtn->click();
    QCOMPARE(modeSpy.count(), qsizetype(1));
    QCOMPARE(modeSpy.at(0).at(0).value<CommandBand::WorkspaceMode>(),
             CommandBand::WorkspaceMode::TablesAndSql);
    QCOMPARE(band.workspaceMode(), CommandBand::WorkspaceMode::TablesAndSql);
    QVERIFY(sqlBtn->isChecked());
    QVERIFY(!sheetsBtn->isChecked());

    sheetsBtn->click();
    QCOMPARE(modeSpy.count(), qsizetype(2));
    QCOMPARE(modeSpy.at(1).at(0).value<CommandBand::WorkspaceMode>(),
             CommandBand::WorkspaceMode::Sheets);

    // Programmatic setWorkspaceMode updates state without emitting workspaceModeRequested
    band.setWorkspaceMode(CommandBand::WorkspaceMode::TablesAndSql);
    QCOMPARE(band.workspaceMode(), CommandBand::WorkspaceMode::TablesAndSql);
    QVERIFY(sqlBtn->isChecked());
    QCOMPARE(modeSpy.count(), qsizetype(2));

    paletteBtn->click();
    QCOMPARE(paletteSpy.count(), qsizetype(1));

    band.setContextTab(CommandBand::ContextTab::ChartDesign, true);
    colBtn->click();
    lineBtn->click();
    scatterBtn->click();
    QCOMPARE(chartSpy.count(), qsizetype(3));
    QCOMPARE(chartSpy.at(0).at(0).toString(), QStringLiteral("column"));
    QCOMPARE(chartSpy.at(1).at(0).toString(), QStringLiteral("line"));
    QCOMPARE(chartSpy.at(2).at(0).toString(), QStringLiteral("scatter"));
}

inline void runAll()
{
    testObjectNamesAndWorkbookInfo();
    if (QTest::currentTestFailed()) {
        return;
    }
    testActionBindingPartialAndFull();
    if (QTest::currentTestFailed()) {
        return;
    }
    testContextualTabsLifecycle();
    if (QTest::currentTestFailed()) {
        return;
    }
    testDensityCyclingAndTransientReveal();
    if (QTest::currentTestFailed()) {
        return;
    }
    testWorkspaceModePaletteAndChartQuickTypes();
}

} // namespace ModernUiBandTests
