// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "commandpalette.h"
#include "inlinebanner.h"

#include <QAction>
#include <QDialog>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QPushButton>
#include <QSignalSpy>
#include <QtTest>

namespace ModernUiOverlayTests {

inline void testInlineBanner() {
    InlineBanner banner;
    banner.setObjectName(QStringLiteral("activeFilterBanner"));

    QVERIFY(banner.isHidden());
    QVERIFY(banner.message().isEmpty());

    auto *messageLabel = banner.findChild<QLabel *>(QStringLiteral("bannerMessage"));
    QVERIFY(messageLabel != nullptr);
    QVERIFY(messageLabel->text().isEmpty());

    struct ToneCase {
        InlineBanner::Tone tone;
        const char *prop;
        const char *icon;
        const char *message;
    };
    const ToneCase cases[] = {
        {InlineBanner::Tone::Info, "info", "recalc", "External SQLite edits refreshed"},
        {InlineBanner::Tone::Filter, "filter", "sort_filter", "Filtered: Status = Open (12 of 48 rows)"},
        {InlineBanner::Tone::Picking, "picking", "pick", "Select a cell or range on Supplies for Python"},
        {InlineBanner::Tone::Warning, "warning", "rules", "Workbook has unapproved Python code"},
        {InlineBanner::Tone::Error, "error", "issues", "Required rule rejected edit to B4"},
    };

    for (const ToneCase &tc : cases) {
        const QString expectedMessage = QString::fromLatin1(tc.message);
        banner.showBanner(tc.tone, QString::fromLatin1(tc.icon), expectedMessage);
        QVERIFY(!banner.isHidden());
        QCOMPARE(banner.tone(), tc.tone);
        QCOMPARE(banner.message(), expectedMessage);
        QCOMPARE(messageLabel->text(), expectedMessage);
        QCOMPARE(banner.property("dhBannerTone").toString(), QString::fromLatin1(tc.prop));
        QVERIFY(!banner.accessibleName().isEmpty());
        QCOMPARE(banner.accessibleDescription(), expectedMessage);
    }

    const QList<InlineBanner::ButtonSpec> buttons = {
        {QStringLiteral("edit"), QStringLiteral("Edit Filter"), QStringLiteral("bannerEditButton")},
        {QStringLiteral("clear"), QStringLiteral("Clear"), QStringLiteral("bannerClearButton")},
    };
    banner.showBanner(InlineBanner::Tone::Filter,
                      QStringLiteral("sort_filter"),
                      QStringLiteral("List view active"),
                      buttons);

    auto *editButton = banner.findChild<QPushButton *>(QStringLiteral("bannerEditButton"));
    auto *clearButton = banner.findChild<QPushButton *>(QStringLiteral("bannerClearButton"));
    QVERIFY(editButton != nullptr);
    QVERIFY(clearButton != nullptr);
    QCOMPARE(editButton->text(), QStringLiteral("Edit Filter"));
    QCOMPARE(clearButton->text(), QStringLiteral("Clear"));
    QCOMPARE(editButton->focusPolicy(), Qt::StrongFocus);
    QCOMPARE(clearButton->focusPolicy(), Qt::StrongFocus);

    QSignalSpy buttonSpy(&banner, &InlineBanner::buttonClicked);
    editButton->click();
    clearButton->click();
    QCOMPARE(buttonSpy.count(), qsizetype(2));
    QCOMPARE(buttonSpy.at(0).at(0).toString(), QStringLiteral("edit"));
    QCOMPARE(buttonSpy.at(1).at(0).toString(), QStringLiteral("clear"));

    // Replacing banner content swaps out old dynamic buttons cleanly.
    banner.showBanner(InlineBanner::Tone::Error,
                      QStringLiteral("issues"),
                      QStringLiteral("Rule blocked write"),
                      {{QStringLiteral("inspect"), QStringLiteral("Inspect Rule"), QStringLiteral("bannerInspectButton")}});
    QVERIFY(banner.findChild<QPushButton *>(QStringLiteral("bannerEditButton")) == nullptr);
    QVERIFY(banner.findChild<QPushButton *>(QStringLiteral("bannerInspectButton")) != nullptr);

    QSignalSpy dismissedSpy(&banner, &InlineBanner::dismissed);
    banner.clearBanner();
    QVERIFY(banner.isHidden());
    QVERIFY(banner.message().isEmpty());
    QVERIFY(messageLabel->text().isEmpty());
    QVERIFY(banner.findChild<QPushButton *>(QStringLiteral("bannerInspectButton")) == nullptr);
    QCOMPARE(dismissedSpy.count(), qsizetype(1));

    // Clearing an already-hidden banner is a no-op.
    banner.clearBanner();
    QCOMPARE(dismissedSpy.count(), qsizetype(1));
}

inline void testCommandPaletteFilterEntries() {
    QAction saveAction(QStringLiteral("Save"));
    QAction saveAsAction(QStringLiteral("Save As"));
    QAction autoSaveAction(QStringLiteral("Auto Save Settings"));
    QAction disabledSaveCopy(QStringLiteral("Save Copy"));
    disabledSaveCopy.setEnabled(false);
    QAction exportAction(QStringLiteral("Export CSV"));
    QAction freezeAction(QStringLiteral("Freeze Panes"));
    QAction macroAction(QStringLiteral("Run Macro"));

    const QList<CommandPaletteDialog::Entry> all = {
        {QStringLiteral("auto_save"), QStringLiteral("Auto Save Settings"), QStringLiteral("File"), QString(), QIcon(), &autoSaveAction, {}},
        {QStringLiteral("disabled_copy"), QStringLiteral("Save Copy"), QStringLiteral("File"), QString(), QIcon(), &disabledSaveCopy, {}},
        {QStringLiteral("export_csv"), QStringLiteral("Export CSV"), QStringLiteral("Save"), QString(), QIcon(), &exportAction, {}},
        {QStringLiteral("save_as"), QStringLiteral("Save As"), QStringLiteral("File"), QStringLiteral("Shift+Ctrl+S"), QIcon(), &saveAsAction, {}},
        {QStringLiteral("save"), QStringLiteral("Save"), QStringLiteral("File"), QStringLiteral("Ctrl+S"), QIcon(), &saveAction, {}},
        {QStringLiteral("freeze_panes"), QStringLiteral("Freeze Panes"), QStringLiteral("View"), QString(), QIcon(), &freezeAction, {}},
        {QStringLiteral("run_macro"), QStringLiteral("Run Macro"), QStringLiteral("Python"), QString(), QIcon(), &macroAction, {}},
    };

    // Empty and whitespace queries return all enabled entries in original order.
    const auto emptyResults = CommandPaletteDialog::filterEntries(all, QString());
    QCOMPARE(emptyResults.size(), qsizetype(6));
    QCOMPARE(emptyResults.at(0).id, QStringLiteral("auto_save"));
    for (const auto &entry : emptyResults) {
        QVERIFY(entry.id != QStringLiteral("disabled_copy"));
    }
    const auto wsResults = CommandPaletteDialog::filterEntries(all, QStringLiteral("   "));
    QCOMPARE(wsResults.size(), qsizetype(6));

    // Prefix / exact label matches rank ahead of mid-label and category-only matches.
    const auto saveResults = CommandPaletteDialog::filterEntries(all, QStringLiteral("SAVE"));
    QCOMPARE(saveResults.size(), qsizetype(4));
    QCOMPARE(saveResults.at(0).id, QStringLiteral("save"));
    QCOMPARE(saveResults.at(1).id, QStringLiteral("save_as"));
    QCOMPARE(saveResults.at(2).id, QStringLiteral("auto_save"));
    QCOMPARE(saveResults.at(3).id, QStringLiteral("export_csv"));

    // Category-only match works case-insensitively.
    const auto pyResults = CommandPaletteDialog::filterEntries(all, QStringLiteral("python"));
    QCOMPARE(pyResults.size(), qsizetype(1));
    QCOMPARE(pyResults.at(0).id, QStringLiteral("run_macro"));

    // Word-initial acronym matching finds "Freeze Panes" via "fp".
    const auto acronymResults = CommandPaletteDialog::filterEntries(all, QStringLiteral("fp"));
    QVERIFY(!acronymResults.isEmpty());
    QCOMPARE(acronymResults.at(0).id, QStringLiteral("freeze_panes"));

    // Non-matching query yields empty list.
    const auto noneResults = CommandPaletteDialog::filterEntries(all, QStringLiteral("zzzz_no_match"));
    QVERIFY(noneResults.isEmpty());
}

inline void testCommandPaletteKeyboardNavigation() {
    CommandPaletteDialog dialog;
    QCOMPARE(dialog.objectName(), QStringLiteral("commandPaletteDialog"));

    auto *input = dialog.findChild<QLineEdit *>(QStringLiteral("commandPaletteInput"));
    auto *list = dialog.findChild<QListWidget *>(QStringLiteral("commandPaletteList"));
    QVERIFY(input != nullptr);
    QVERIFY(list != nullptr);

    QAction firstAction(QStringLiteral("Add Sheet"));
    QAction disabledAction(QStringLiteral("Delete Locked Sheet"));
    disabledAction.setEnabled(false);
    QAction secondAction(QStringLiteral("Freeze Top Row"));
    QAction thirdAction(QStringLiteral("Insert Chart"));

    QSignalSpy firstSpy(&firstAction, &QAction::triggered);
    QSignalSpy disabledSpy(&disabledAction, &QAction::triggered);
    QSignalSpy secondSpy(&secondAction, &QAction::triggered);
    QSignalSpy thirdSpy(&thirdAction, &QAction::triggered);
    QSignalSpy paletteSpy(&dialog, &CommandPaletteDialog::entryTriggered);

    int callbackCalls = 0;
    const QList<CommandPaletteDialog::Entry> entries = {
        {QStringLiteral("add_sheet"), QStringLiteral("Add Sheet"), QStringLiteral("Insert"), QString(), QIcon(), &firstAction, {}},
        {QStringLiteral("del_locked"), QStringLiteral("Delete Locked Sheet"), QStringLiteral("Home"), QString(), QIcon(), &disabledAction, {}},
        {QStringLiteral("freeze_top"), QStringLiteral("Freeze Top Row"), QStringLiteral("View"), QString(), QIcon(), &secondAction, {}},
        {QStringLiteral("insert_chart"), QStringLiteral("Insert Chart"), QStringLiteral("Insert"), QString(), QIcon(), &thirdAction, {}},
        {QStringLiteral("go_budget"), QStringLiteral("Budget"), QStringLiteral("Sheet"), QString(), QIcon(), nullptr, [&callbackCalls]() { ++callbackCalls; }},
    };

    dialog.setEntries(entries);
    dialog.openPalette();

    // Disabled entry is omitted; first enabled entry is selected initially.
    QCOMPARE(list->count(), 4);
    QCOMPARE(list->currentRow(), 0);

    // Key_Down selects the second enabled item ("Freeze Top Row"), Key_Return triggers it once.
    QTest::keyClick(input, Qt::Key_Down);
    QCOMPARE(list->currentRow(), 1);
    QTest::keyClick(input, Qt::Key_Return);

    QCOMPARE(firstSpy.count(), qsizetype(0));
    QCOMPARE(disabledSpy.count(), qsizetype(0));
    QCOMPARE(secondSpy.count(), qsizetype(1));
    QCOMPARE(thirdSpy.count(), qsizetype(0));
    QCOMPARE(callbackCalls, 0);
    QCOMPARE(paletteSpy.count(), qsizetype(1));
    QCOMPARE(paletteSpy.at(0).at(0).toString(), QStringLiteral("freeze_top"));
    QCOMPARE(dialog.result(), static_cast<int>(QDialog::Accepted));

    // Key_Escape closes the palette without triggering anything.
    dialog.openPalette();
    QCOMPARE(list->currentRow(), 0);
    QTest::keyClick(input, Qt::Key_Down);
    QTest::keyClick(input, Qt::Key_Escape);

    QCOMPARE(dialog.result(), static_cast<int>(QDialog::Rejected));
    QCOMPARE(firstSpy.count(), qsizetype(0));
    QCOMPARE(disabledSpy.count(), qsizetype(0));
    QCOMPARE(secondSpy.count(), qsizetype(1));
    QCOMPARE(thirdSpy.count(), qsizetype(0));
    QCOMPARE(callbackCalls, 0);
    QCOMPARE(paletteSpy.count(), qsizetype(1));

    // Filtering via input triggers a callback entry cleanly on Return.
    dialog.openPalette();
    input->setText(QStringLiteral("budget"));
    QCOMPARE(list->count(), 1);
    QCOMPARE(list->currentRow(), 0);
    QTest::keyClick(input, Qt::Key_Return);

    QCOMPARE(callbackCalls, 1);
    QCOMPARE(paletteSpy.count(), qsizetype(2));
    QCOMPARE(paletteSpy.at(1).at(0).toString(), QStringLiteral("go_budget"));
}

inline void runAll() {
    testInlineBanner();
    if (QTest::currentTestFailed()) {
        return;
    }
    testCommandPaletteFilterEntries();
    if (QTest::currentTestFailed()) {
        return;
    }
    testCommandPaletteKeyboardNavigation();
}

} // namespace ModernUiOverlayTests
