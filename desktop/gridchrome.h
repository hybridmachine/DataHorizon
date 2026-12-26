// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QColor>
#include <QHash>
#include <QString>

class QLabel;
class QLineEdit;
class QObject;
class QTabBar;
class QTableView;
class QToolButton;
class QWidget;

namespace GridChrome {

// Semantic visual tones for in-place status bar pills (mapped to UiTheme's
// `QLabel[dhPillTone="..."]` rules).
enum class PillTone {
    Neutral,
    Ok,
    Info,
    Warning,
    Error
};

// Configures crisp hairlines, 26px default row heights, neutral headers, and
// soft emerald selection accents on a QTableView without adding any blanket
// `QTableView::item` background rule that would override SheetModel's
// Qt::BackgroundRole fills or CellDelegate borders.
void styleGridView(QTableView *view);

// Installs (or returns an existing) lightweight child QObject parented to
// `view` that tracks current cell changes across model replacements and paints
// a soft emerald highlight + 2px accent edge on the active column and row
// header sections. When `sourceView` is provided (e.g. the main grid for a
// FrozenPanes header view), selection/model tracking follows `sourceView` while
// highlighting paints onto `view`'s visible headers. Exposes `dhActiveRow` and
// `dhActiveColumn` properties.
QObject *installActiveHeaderHighlight(QTableView *view, QTableView *sourceView = nullptr);

// Styles the formula bar container and existing child controls in-place
// without modifying `address`, `source`, `pickBtn`, or `otherSheetBtn`
// objectNames. Assigns `formulaBarContainer` to `container` only if empty.
void styleFormulaBar(QWidget *container,
                     QLineEdit *address,
                     QLineEdit *source,
                     QToolButton *fxButton,
                     QToolButton *pickBtn,
                     QToolButton *otherSheetBtn);

// Styles the sheet tab bar (`sheets`) and optional "+" add button in-place
// with an emerald active indicator while preserving existing objectNames.
void styleSheetTabBar(QTabBar *tabs, QToolButton *addButton = nullptr);

// With `active` false, the current tab looks like the others: another tab bar beside this one decides what is shown.
void setTabBarActive(QTabBar *tabs, bool active);

// Installs per-tab color strip painting on the worksheet tab bar and updates
// the sheetId -> QColor mapping (invalid colors clear the accent).
void setSheetTabColors(QTabBar *tabs, const QHash<QString, QColor> &colorsBySheetId);

// Sets the dynamic `dhPillTone` property on an existing status bar QLabel
// (`status`, `storageStatus`, `selectionSummary`) and repolishes its style
// in-place without changing its objectName.
void setPillTone(QLabel *label, PillTone tone);

} // namespace GridChrome
