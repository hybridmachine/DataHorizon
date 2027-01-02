// SPDX-License-Identifier: GPL-3.0-only
// The keys that DataHorizon shares with Microsoft Excel, for the commands that both have. Everything that differs
// between Excel for Windows and Excel for Mac is here, so that one test can check both lists on any computer.
// docs/design/excel-shortcut-audit.md compares the lists with Excel and gives the reasons for what differs.
//
// Qt writes Command as "Ctrl" and Control as "Meta" on macOS. The first key of a list is the one that menus show.
// Ctrl+Alt must not be used outside macOS: Windows reports AltGr as Ctrl+Alt, so such a key can swallow a letter.
#pragma once
#include <QKeyEvent>
#include <QKeySequence>
#include <QList>

namespace ExcelKeys {

enum class Command {
    InsertTable, FillRight, RefreshStoredData, GoTo, Replace, FindNext, FindPrevious, Redo, SaveCopy, ClearContents,
    Bold, Italic, Underline, Strikethrough, AlignLeft, AlignCenter, ClearBorders,
    General, Number, Time, Date, Currency, Percentage, Scientific,
    AutoFilter, Comment, NameManager, InsertFunction, TracePrecedents, TraceDependents,
    AddSheet, NextSheet, PreviousSheet, InsertCells, DeleteCells, HideRows, HideColumns, ShowRows, ShowColumns,
    SelectRow, SelectColumn, GoToStart, ExtendToStart, CommandPalette, CommandBand, PythonWorkspace, NextChart, PreviousChart,
    Count
};

#ifdef Q_OS_MACOS
inline constexpr bool Mac = true;
#else
inline constexpr bool Mac = false;
#endif

/// The keys of @p command. @p mac chooses the list of the other platform in tests.
inline QList<QKeySequence> keys(Command command, bool mac = Mac) {
    const auto either = [mac](const QStringList &onMac, const QStringList &elsewhere) {
        QList<QKeySequence> result;
        for (const auto &text : mac ? onMac : elsewhere) result.append(QKeySequence(text, QKeySequence::PortableText));
        return result;
    };
    const auto both = [&either](const QStringList &everywhere) { return either(everywhere, everywhere); };
    // Excel uses Control for these on both platforms. A shifted key can arrive as its base key or as its symbol.
    const auto control = [&either](const QStringList &names) {
        QStringList onMac, elsewhere;
        for (const auto &name : names) { onMac.append("Meta+" + name); elsewhere.append("Ctrl+" + name); }
        return either(onMac, elsewhere);
    };
    switch (command) {
    case Command::InsertTable: return either({"Ctrl+T"}, {"Ctrl+T", "Ctrl+L"});
    case Command::FillRight: return both({"Ctrl+R"});
    case Command::RefreshStoredData: return both({"F5"});
    case Command::GoTo: return control({"G"});
    case Command::Replace: return either({"Ctrl+Shift+H"}, {"Ctrl+H"});
    case Command::FindNext: return either({"Ctrl+G"}, {"F3", "Shift+F4"});
    case Command::FindPrevious: return either({"Ctrl+Shift+G"}, {"Ctrl+Shift+F4", "Ctrl+Shift+G"});
    case Command::Redo: return either({"Ctrl+Shift+Z", "Ctrl+Y"}, {"Ctrl+Y", "Ctrl+Shift+Z"});
    case Command::SaveCopy: return either({"Ctrl+Shift+S"}, {"Ctrl+Shift+S", "F12"});
    // The key labelled "delete" on a Mac sends Backspace.
    case Command::ClearContents: return either({"Del", "Backspace"}, {"Del"});
    case Command::Bold: return either({"Ctrl+B"}, {"Ctrl+B", "Ctrl+2"});
    case Command::Italic: return either({"Ctrl+I"}, {"Ctrl+I", "Ctrl+3"});
    case Command::Underline: return either({"Ctrl+U"}, {"Ctrl+U", "Ctrl+4"});
    case Command::Strikethrough: return either({"Ctrl+Shift+X"}, {"Ctrl+5"});
    case Command::AlignLeft: return either({"Ctrl+L"}, {});
    case Command::AlignCenter: return either({"Ctrl+E"}, {});
    case Command::ClearBorders: return either({"Ctrl+Alt+-"}, {"Ctrl+Shift+-", "Ctrl+_"});
    case Command::General: return control({"Shift+`", "~"});
    case Command::Number: return control({"Shift+1", "!"});
    case Command::Time: return control({"Shift+2", "@"});
    case Command::Date: return control({"Shift+3", "#"});
    case Command::Currency: return control({"Shift+4", "$"});
    case Command::Percentage: return control({"Shift+5", "%"});
    case Command::Scientific: return control({"Shift+6", "^"});
    case Command::AutoFilter: return either({"Ctrl+Shift+F"}, {"Ctrl+Shift+L"});
    case Command::Comment: return both({"Shift+F2", "Ctrl+Shift+F2"});
    case Command::NameManager: return both({"Ctrl+F3"});
    case Command::InsertFunction: return both({"Shift+F3"});
    case Command::TracePrecedents: return control({"["});
    case Command::TraceDependents: return control({"]"});
    case Command::AddSheet: return both({"Shift+F11"});
    case Command::NextSheet: return either({"Meta+PgDown", "Alt+Right"}, {"Ctrl+PgDown"});
    case Command::PreviousSheet: return either({"Meta+PgUp", "Alt+Left"}, {"Ctrl+PgUp"});
    case Command::InsertCells: return control({"Shift+=", "+"});
    case Command::DeleteCells: return either({"Ctrl+-", "Meta+-"}, {"Ctrl+-"});
    case Command::HideRows: return control({"9"});
    case Command::HideColumns: return control({"0"});
    case Command::ShowRows: return control({"Shift+9", "("});
    case Command::ShowColumns: return control({"Shift+0", ")"});
    case Command::SelectRow: return both({"Shift+Space"});
    case Command::SelectColumn: return control({"Space"});
    case Command::GoToStart: return control({"Home"});
    case Command::ExtendToStart: return control({"Shift+Home"});
    case Command::CommandPalette: return either({"Ctrl+Shift+P"}, {"Ctrl+Shift+P", "Alt+Q"});
    case Command::CommandBand: return either({"Ctrl+Shift+R", "Ctrl+Alt+R"}, {"Ctrl+Shift+R", "Ctrl+F1"});
    case Command::PythonWorkspace: return both({"Alt+F11", "Alt+F8"});
    // Excel has no keys for these, and uses Ctrl+J for nothing.
    case Command::NextChart: return either({"Ctrl+Alt+C"}, {"Ctrl+J"});
    case Command::PreviousChart: return either({"Ctrl+Alt+Shift+C"}, {"Ctrl+Shift+J"});
    case Command::Count: break;
    }
    return {};
}

/// Whether @p event is one of the keys of @p command. For widgets that have to act before the shortcuts of the window.
inline bool matches(const QKeyEvent *event, Command command) {
    return keys(command).contains(QKeySequence(event->keyCombination()));
}

/// F4, and also Command+T in Excel for Mac, changes the $ signs of a reference while a formula is edited.
inline bool cyclesReference(const QKeyEvent *event) {
    return (event->key() == Qt::Key_F4 && event->modifiers() == Qt::NoModifier)
        || (Mac && event->key() == Qt::Key_T && event->modifiers() == Qt::ControlModifier);
}

} // namespace ExcelKeys
