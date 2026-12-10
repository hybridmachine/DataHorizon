// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "sheettables.h"

#include <QFont>
#include <QJsonObject>
#include <QModelIndex>
#include <QPainter>
#include <QRect>
#include <QStyleOptionViewItem>

class SheetModel;
class QTableView;

/**
 * @brief Custom cell font, fill, alignment, rotation, table-cue, and attachment rendering helpers.
 * @ingroup desktop_grid
 *
 * Implements native format v11–v14 cell painting (half-point fonts, double underline,
 * strikethrough, super/subscript, 18 pattern fills, linear/path gradients, rotated/stacked
 * text, shrink-to-fit, center-across-selection, subtle Excel table / AutoFilter cues,
 * QTextLayout rich-text runs, hyperlink default styling, and comment corner triangles).
 */
namespace CellPaint {

/// Builds a `QFont` from @p baseFont and v11 style keys (family, half-point size, weight, italic, underline, strike, script scale).
QFont buildCellFont(const QFont &baseFont, const QJsonObject &style, bool applyScriptScale = true);

/// Paints solid, pattern, or gradient cell fills into @p rect; returns `true` when a fill was painted.
bool paintCellFill(QPainter *painter, const QRect &rect, const QJsonObject &style);

/// Returns `true` when @p style requires custom rendering beyond Qt's default item delegate paint.
bool needsCustomCellPaint(const QJsonObject &style);

/// Returns `true` when @p style or v14 cell attachments (`hyperlink`, `comment`, `rich_text`) require custom rendering.
bool needsCustomCellPaint(const QJsonObject &style, const QJsonObject &cell);

/// Renders complete cell background, table bands, AutoFilter chevron, styled/rich text, hyperlink cue, and comment indicator for @p index.
void paintCellContent(QPainter *painter,
                      const QStyleOptionViewItem &option,
                      const QModelIndex &index,
                      const SheetModel *model,
                      const QJsonObject &style,
                      const QTableView *view = nullptr,
                      const SheetTablesIndex::CellCue &tableCue = {});

} // namespace CellPaint
