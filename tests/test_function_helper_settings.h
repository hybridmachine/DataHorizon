// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "appsettings.h"

#include <QCheckBox>
#include <QDialog>
#include <QFrame>
#include <QLabel>
#include <QListWidget>
#include <QPushButton>
#include <QSettings>
#include <QSignalSpy>
#include <QSize>
#include <QStackedWidget>
#include <QTemporaryDir>
#include <QWidget>
#include <QtTest>

namespace FunctionHelperSettingsTests {

inline void testAppSettingsDefaultsAndPersistence()
{
    QTemporaryDir temp;
    QVERIFY(temp.isValid());
    const QString path = temp.filePath(QStringLiteral("views.ini.ui.ini"));

    // Fresh settings path defaults both preferences to true.
    {
        AppSettings settings(path);
        QCOMPARE(settings.settingsFilePath(), path);
        QCOMPARE(settings.showFunctionHelperOnEdit(), true);
        QCOMPARE(settings.showCompactTooltipWhenHelperOff(), true);

        settings.setShowFunctionHelperOnEdit(false);
        settings.setShowCompactTooltipWhenHelperOff(false);
    }

    // Separate AppSettings instance reads back persisted false values.
    {
        AppSettings reloaded(path);
        QCOMPARE(reloaded.showFunctionHelperOnEdit(), false);
        QCOMPARE(reloaded.showCompactTooltipWhenHelperOff(), false);
    }

    // Underlying INI keys match the documented persistence contract.
    {
        QSettings raw(path, QSettings::IniFormat);
        QCOMPARE(raw.value(QStringLiteral("formulaHelper/showOnFunctionEdit")).toBool(), false);
        QCOMPARE(raw.value(QStringLiteral("formulaHelper/showTooltipWhenOff")).toBool(), false);
    }

    // Reset restores both preferences to true and persists immediately.
    {
        AppSettings settings(path);
        settings.resetFormulaHelperDefaults();
    }
    {
        AppSettings reloaded(path);
        QCOMPARE(reloaded.showFunctionHelperOnEdit(), true);
        QCOMPARE(reloaded.showCompactTooltipWhenHelperOff(), true);
    }
}

inline void testAppSettingsDialogBehavior()
{
    QTemporaryDir temp;
    QVERIFY(temp.isValid());
    const QString path = temp.filePath(QStringLiteral("dialog-views.ini.ui.ini"));

    // Pre-populate showFunctionHelperOnEdit = false so initial UI sync is verified.
    {
        AppSettings seed(path);
        seed.setShowFunctionHelperOnEdit(false);
    }

    AppSettingsDialog dialog(path);
    QCOMPARE(dialog.objectName(), QStringLiteral("appSettingsDialog"));
    QCOMPARE(dialog.windowTitle(), QStringLiteral("DataHorizon Settings"));
    QCOMPARE(dialog.minimumSize(), QSize(640, 420));
    QCOMPARE(dialog.currentPage(), AppSettingsDialog::Page::Formulas);

    auto *categoryList = dialog.findChild<QListWidget *>(QStringLiteral("settingsCategoryList"));
    auto *pages = dialog.findChild<QStackedWidget *>(QStringLiteral("settingsPages"));
    auto *generalPage = dialog.findChild<QWidget *>(QStringLiteral("settingsGeneralPage"));
    auto *formulasPage = dialog.findChild<QWidget *>(QStringLiteral("settingsFormulasPage"));
    auto *appearancePage = dialog.findChild<QWidget *>(QStringLiteral("settingsAppearancePage"));
    auto *primaryCard = dialog.findChild<QFrame *>(QStringLiteral("settingsPrimaryCard"));
    auto *secondaryCard = dialog.findChild<QFrame *>(QStringLiteral("settingsSecondaryCard"));
    auto *helperCheckbox = dialog.findChild<QCheckBox *>(QStringLiteral("settingsShowFunctionHelperCheckbox"));
    auto *defaultPill = dialog.findChild<QLabel *>(QStringLiteral("settingsDefaultPill"));
    auto *tooltipCheckbox = dialog.findChild<QCheckBox *>(QStringLiteral("settingsShowTooltipWhenOffCheckbox"));
    auto *footer = dialog.findChild<QWidget *>(QStringLiteral("settingsFooter"));
    auto *resetButton = dialog.findChild<QPushButton *>(QStringLiteral("settingsResetDefaultsButton"));
    auto *savedNote = dialog.findChild<QLabel *>(QStringLiteral("settingsSavedNote"));
    auto *closeButton = dialog.findChild<QPushButton *>(QStringLiteral("settingsCloseButton"));

    QVERIFY(categoryList != nullptr);
    QVERIFY(pages != nullptr);
    QVERIFY(generalPage != nullptr);
    QVERIFY(formulasPage != nullptr);
    QVERIFY(appearancePage != nullptr);
    QVERIFY(primaryCard != nullptr);
    QVERIFY(secondaryCard != nullptr);
    QVERIFY(helperCheckbox != nullptr);
    QVERIFY(defaultPill != nullptr);
    QVERIFY(tooltipCheckbox != nullptr);
    QVERIFY(footer != nullptr);
    QVERIFY(resetButton != nullptr);
    QVERIFY(savedNote != nullptr);
    QVERIFY(closeButton != nullptr);

    QCOMPARE(categoryList->minimumWidth(), 164);
    QCOMPARE(categoryList->maximumWidth(), 164);
    QCOMPARE(categoryList->count(), 3);
    QCOMPARE(categoryList->item(0)->text(), QStringLiteral("General"));
    QCOMPARE(categoryList->item(1)->text(), QStringLiteral("Formulas"));
    QCOMPARE(categoryList->item(2)->text(), QStringLiteral("Appearance"));
    QCOMPARE(categoryList->currentRow(), 1);
    QCOMPARE(pages->currentWidget(), formulasPage);
    QCOMPARE(defaultPill->text(), QStringLiteral("Default: On"));
    QCOMPARE(savedNote->text(), QStringLiteral("Changes apply immediately"));
    QVERIFY(closeButton->isDefault());

    // Initial checkbox states reflect persisted QSettings values.
    QCOMPARE(helperCheckbox->isChecked(), false);
    QCOMPARE(tooltipCheckbox->isChecked(), true);

    // Page navigation via openPage and sidebar selection.
    dialog.openPage(AppSettingsDialog::Page::General);
    QCOMPARE(dialog.currentPage(), AppSettingsDialog::Page::General);
    QCOMPARE(categoryList->currentRow(), 0);
    QCOMPARE(pages->currentWidget(), generalPage);
    auto *storagePathLabel = dialog.findChild<QLabel *>(QStringLiteral("settingsStoragePathLabel"));
    QVERIFY(storagePathLabel != nullptr);
    QCOMPARE(storagePathLabel->text(), path);

    dialog.openPage(AppSettingsDialog::Page::Appearance);
    QCOMPARE(dialog.currentPage(), AppSettingsDialog::Page::Appearance);
    QCOMPARE(categoryList->currentRow(), 2);
    QCOMPARE(pages->currentWidget(), appearancePage);

    categoryList->setCurrentRow(1);
    QCOMPARE(dialog.currentPage(), AppSettingsDialog::Page::Formulas);
    QCOMPARE(pages->currentWidget(), formulasPage);

    // Toggling checkboxes persists immediately and emits corresponding signals.
    QSignalSpy helperSpy(&dialog, &AppSettingsDialog::showFunctionHelperChanged);
    QSignalSpy tooltipSpy(&dialog, &AppSettingsDialog::showTooltipWhenOffChanged);

    tooltipCheckbox->setChecked(false);
    QCOMPARE(tooltipSpy.count(), qsizetype(1));
    QCOMPARE(tooltipSpy.at(0).at(0).toBool(), false);
    QCOMPARE(AppSettings(path).showCompactTooltipWhenHelperOff(), false);

    helperCheckbox->setChecked(true);
    QCOMPARE(helperSpy.count(), qsizetype(1));
    QCOMPARE(helperSpy.at(0).at(0).toBool(), true);
    QCOMPARE(AppSettings(path).showFunctionHelperOnEdit(), true);

    helperCheckbox->setChecked(false);
    QCOMPARE(helperSpy.count(), qsizetype(2));
    QCOMPARE(helperSpy.at(1).at(0).toBool(), false);
    QCOMPARE(AppSettings(path).showFunctionHelperOnEdit(), false);

    // Clicking Reset Defaults restores both to true and emits change signals.
    resetButton->click();
    QCOMPARE(helperCheckbox->isChecked(), true);
    QCOMPARE(tooltipCheckbox->isChecked(), true);
    QCOMPARE(AppSettings(path).showFunctionHelperOnEdit(), true);
    QCOMPARE(AppSettings(path).showCompactTooltipWhenHelperOff(), true);
    QCOMPARE(helperSpy.count(), qsizetype(3));
    QCOMPARE(helperSpy.at(2).at(0).toBool(), true);
    QCOMPARE(tooltipSpy.count(), qsizetype(2));
    QCOMPARE(tooltipSpy.at(1).at(0).toBool(), true);

    // Clicking Reset Defaults when already at defaults does not emit spurious signals.
    resetButton->click();
    QCOMPARE(helperSpy.count(), qsizetype(3));
    QCOMPARE(tooltipSpy.count(), qsizetype(2));

    // Close button accepts the dialog.
    QSignalSpy acceptedSpy(&dialog, &QDialog::accepted);
    closeButton->click();
    QCOMPARE(acceptedSpy.count(), qsizetype(1));
}

inline void runAll()
{
    testAppSettingsDefaultsAndPersistence();
    testAppSettingsDialogBehavior();
}

} // namespace FunctionHelperSettingsTests
