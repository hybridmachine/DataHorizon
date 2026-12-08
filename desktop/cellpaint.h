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

namespace CellPaint {

QFont buildCellFont(const QFont &baseFont, const QJsonObject &style, bool applyScriptScale = true);

void paintCellFill(QPainter *painter, const QRect &rect, const QJsonObject &style);

bool needsCustomCellPaint(const QJsonObject &style);

void paintCellContent(QPainter *painter,
                      const QStyleOptionViewItem &option,
                      const QModelIndex &index,
                      const SheetModel *model,
                      const QJsonObject &style,
                      const QTableView *view = nullptr,
                      const SheetTablesIndex::CellCue &tableCue = {});

} // namespace CellPaint
