// SPDX-License-Identifier: GPL-3.0-only
#include "sheetstyles.h"

#include <QJsonArray>
#include <QStringList>
#include <algorithm>

namespace {

void parseRanges(const QJsonArray &array, int paletteSize, QVector<SheetStyles::StyleRange> &out) {
    out.clear();
    out.reserve(array.size());
    for (const auto &entry : array) {
        const auto tuple = entry.toArray();
        if (tuple.size() != 3) continue;
        const int start = tuple.at(0).toInt();
        const int end = tuple.at(1).toInt();
        const int idx = tuple.at(2).toInt(-1);
        if (start < 1 || end < start || idx < 0 || idx >= paletteSize) continue;
        out.append(SheetStyles::StyleRange{start, end, idx});
    }
    std::sort(out.begin(), out.end(), [](const SheetStyles::StyleRange &a, const SheetStyles::StyleRange &b) {
        return a.start < b.start;
    });
}

} // namespace

void SheetStyles::loadFromJson(const QJsonObject &json) {
    clear();
    if (json.isEmpty()) return;
    const auto styles = json.value(QStringLiteral("styles")).toArray();
    m_palette.reserve(styles.size());
    for (const auto &val : styles) {
        m_palette.append(val.toObject());
    }
    parseRanges(json.value(QStringLiteral("row_ranges")).toArray(), int(m_palette.size()), m_rowRanges);
    parseRanges(json.value(QStringLiteral("column_ranges")).toArray(), int(m_palette.size()), m_columnRanges);
}

void SheetStyles::clear() {
    m_palette.clear();
    m_rowRanges.clear();
    m_columnRanges.clear();
}

bool SheetStyles::isEmpty() const {
    return m_rowRanges.isEmpty() && m_columnRanges.isEmpty();
}

QJsonObject SheetStyles::lookupRange(const QVector<StyleRange> &ranges, int index1) const {
    if (ranges.isEmpty() || index1 < 1) return {};
    auto it = std::upper_bound(ranges.begin(), ranges.end(), index1,
        [](int target, const StyleRange &r) { return target < r.start; });
    if (it == ranges.begin()) return {};
    --it;
    if (index1 >= it->start && index1 <= it->end && it->styleIndex >= 0 && it->styleIndex < m_palette.size()) {
        return m_palette.at(it->styleIndex);
    }
    return {};
}

QJsonObject SheetStyles::rowStyle(int row1) const {
    return lookupRange(m_rowRanges, row1);
}

QJsonObject SheetStyles::columnStyle(int col1) const {
    return lookupRange(m_columnRanges, col1);
}

QJsonObject SheetStyles::mergeStyle(const QJsonObject &base, const QJsonObject &overlay) {
    if (base.isEmpty()) return overlay;
    if (overlay.isEmpty()) return base;

    QJsonObject merged = base;
    static const QStringList kCardinalSides{
        QStringLiteral("left"), QStringLiteral("right"),
        QStringLiteral("top"), QStringLiteral("bottom")
    };
    static const QStringList kAllSides{
        QStringLiteral("left"), QStringLiteral("right"),
        QStringLiteral("top"), QStringLiteral("bottom"),
        QStringLiteral("diagonal_down"), QStringLiteral("diagonal_up")
    };

    if (overlay.contains(QStringLiteral("border"))) {
        const auto border = overlay.value(QStringLiteral("border")).toString();
        for (const auto &side : kCardinalSides) {
            merged.remove(QStringLiteral("border_") + side);
        }
        if (border == QLatin1String("none")) {
            merged.remove(QStringLiteral("border_color"));
            for (const auto &side : kCardinalSides) {
                merged.remove(QStringLiteral("border_") + side + QStringLiteral("_color"));
            }
        }
    } else if (merged.value(QStringLiteral("border")).toString() == QLatin1String("none")) {
        for (const auto &side : kCardinalSides) {
            const auto edge = overlay.value(QStringLiteral("border_") + side).toString();
            if (!edge.isEmpty() && edge != QLatin1String("none")) {
                merged.remove(QStringLiteral("border"));
                break;
            }
        }
    }
    for (const auto &side : kAllSides) {
        if (overlay.value(QStringLiteral("border_") + side).toString() == QLatin1String("none")) {
            merged.remove(QStringLiteral("border_") + side + QStringLiteral("_color"));
        }
    }

    if (overlay.contains(QStringLiteral("background"))) {
        merged.remove(QStringLiteral("fill"));
    }
    if (overlay.contains(QStringLiteral("fill"))) {
        merged.remove(QStringLiteral("background"));
        if (overlay.value(QStringLiteral("fill")).toObject().value(QStringLiteral("type")).toString() == QLatin1String("none")) {
            merged.remove(QStringLiteral("fill"));
        }
    }

    if (overlay.value(QStringLiteral("vertical_text")).toBool()) {
        merged.remove(QStringLiteral("rotation"));
    }
    if (overlay.contains(QStringLiteral("rotation")) && overlay.value(QStringLiteral("rotation")).toInt() != 0) {
        merged.remove(QStringLiteral("vertical_text"));
    }

    // Custom number format vs named numeric format mutual exclusion (mirrors service/datahorizon/styles.py).
    if (overlay.value(QStringLiteral("format")).toString() == QLatin1String("custom")) {
        merged.remove(QStringLiteral("decimals"));
        merged.remove(QStringLiteral("grouping"));
        merged.remove(QStringLiteral("currency"));
    } else if (overlay.contains(QStringLiteral("format"))) {
        merged.remove(QStringLiteral("number_format"));
    } else if (merged.value(QStringLiteral("format")).toString() == QLatin1String("custom")
               && (overlay.contains(QStringLiteral("decimals"))
                   || overlay.contains(QStringLiteral("grouping"))
                   || overlay.contains(QStringLiteral("currency")))) {
        merged.remove(QStringLiteral("format"));
        merged.remove(QStringLiteral("number_format"));
    }

    for (auto it = overlay.constBegin(); it != overlay.constEnd(); ++it) {
        merged.insert(it.key(), it.value());
    }

    if (merged.value(QStringLiteral("fill")).toObject().value(QStringLiteral("type")).toString() == QLatin1String("none")) {
        merged.remove(QStringLiteral("fill"));
    }
    if (merged.contains(QStringLiteral("vertical_text")) && !merged.value(QStringLiteral("vertical_text")).toBool()) {
        merged.remove(QStringLiteral("vertical_text"));
    }
    if (merged.contains(QStringLiteral("rotation")) && merged.value(QStringLiteral("rotation")).toInt() == 0) {
        merged.remove(QStringLiteral("rotation"));
    }
    if (merged.contains(QStringLiteral("indent")) && merged.value(QStringLiteral("indent")).toInt() == 0) {
        merged.remove(QStringLiteral("indent"));
    }
    if (merged.value(QStringLiteral("underline")).toString() == QLatin1String("none")) {
        merged.remove(QStringLiteral("underline"));
    }
    if (merged.value(QStringLiteral("vert_align")).toString() == QLatin1String("baseline")) {
        merged.remove(QStringLiteral("vert_align"));
    }
    if (merged.contains(QStringLiteral("strike")) && !merged.value(QStringLiteral("strike")).toBool()) {
        merged.remove(QStringLiteral("strike"));
    }
    if (merged.contains(QStringLiteral("shrink_to_fit")) && !merged.value(QStringLiteral("shrink_to_fit")).toBool()) {
        merged.remove(QStringLiteral("shrink_to_fit"));
    }
    return merged;
}

QJsonObject SheetStyles::effectiveStyle(int row1, int col1, const QJsonObject &cellStyle) const {
    if (isEmpty()) return cellStyle;
    const QJsonObject col = columnStyle(col1);
    const QJsonObject row = rowStyle(row1);
    if (col.isEmpty() && row.isEmpty()) return cellStyle;
    QJsonObject result = col;
    if (!row.isEmpty()) result = mergeStyle(result, row);
    if (!cellStyle.isEmpty()) result = mergeStyle(result, cellStyle);
    return result;
}
