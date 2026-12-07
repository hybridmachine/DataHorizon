// SPDX-License-Identifier: GPL-3.0-only
#include "sheetgeometry.h"

#include <QAbstractItemModel>
#include <QJsonDocument>
#include <QTableView>

#include <algorithm>

namespace {

bool isExactInt(const QJsonValue &value, int &out)
{
    if (!value.isDouble()) {
        return false;
    }
    const double d = value.toDouble();
    const int i = value.toInt(-1);
    if (static_cast<double>(i) != d) {
        return false;
    }
    out = i;
    return true;
}

QList<SizeRange> compactSizeRanges(QList<SizeRange> ranges)
{
    if (ranges.isEmpty()) {
        return {};
    }
    std::sort(ranges.begin(), ranges.end(), [](const SizeRange &a, const SizeRange &b) {
        if (a.start != b.start) return a.start < b.start;
        return a.end < b.end;
    });
    QList<SizeRange> out;
    out.reserve(ranges.size());
    for (const SizeRange &r : ranges) {
        if (r.start > r.end) continue;
        if (!out.isEmpty() && out.last().end + 1 == r.start && out.last().size == r.size) {
            out.last().end = r.end;
        } else {
            out.append(r);
        }
    }
    return out;
}

QList<IndexRange> compactIndexRanges(QList<IndexRange> ranges)
{
    if (ranges.isEmpty()) {
        return {};
    }
    std::sort(ranges.begin(), ranges.end(), [](const IndexRange &a, const IndexRange &b) {
        if (a.start != b.start) return a.start < b.start;
        return a.end < b.end;
    });
    QList<IndexRange> out;
    out.reserve(ranges.size());
    for (const IndexRange &r : ranges) {
        if (r.start > r.end) continue;
        if (!out.isEmpty() && r.start <= out.last().end + 1) {
            out.last().end = qMax(out.last().end, r.end);
        } else {
            out.append(r);
        }
    }
    return out;
}

bool setSizeInterval(QList<SizeRange> &ranges, int start0, int end0, int px,
                     int defaultPx, int minPx, int maxPx, int maximum)
{
    start0 = qBound(0, start0, maximum - 1);
    end0 = qBound(start0, end0, maximum - 1);
    px = qBound(minPx, px, maxPx);

    QList<SizeRange> next;
    next.reserve(ranges.size() + 2);
    for (const SizeRange &r : ranges) {
        if (r.end < start0 || r.start > end0) {
            next.append(r);
            continue;
        }
        if (r.start < start0) {
            next.append({r.start, start0 - 1, r.size});
        }
        if (r.end > end0) {
            next.append({end0 + 1, r.end, r.size});
        }
    }
    if (px != defaultPx) {
        next.append({start0, end0, px});
    }
    next = compactSizeRanges(std::move(next));
    if (next.size() > SheetPresentation::kMaxRanges) {
        return false;
    }
    ranges = std::move(next);
    return true;
}

bool addHiddenInterval(QList<IndexRange> &ranges, int start0, int end0, int maximum)
{
    start0 = qBound(0, start0, maximum - 1);
    end0 = qBound(start0, end0, maximum - 1);
    QList<IndexRange> next = ranges;
    next.append({start0, end0});
    next = compactIndexRanges(std::move(next));
    if (next.size() > SheetPresentation::kMaxRanges) {
        return false;
    }
    ranges = std::move(next);
    return true;
}

void removeHiddenSection(QList<IndexRange> &ranges, int idx0)
{
    QList<IndexRange> next;
    next.reserve(ranges.size() + 1);
    for (const IndexRange &r : ranges) {
        if (idx0 < r.start || idx0 > r.end) {
            next.append(r);
            continue;
        }
        if (r.start < idx0) {
            next.append({r.start, idx0 - 1});
        }
        if (idx0 < r.end) {
            next.append({idx0 + 1, r.end});
        }
    }
    if (next.size() > SheetPresentation::kMaxRanges) {
        return;
    }
    ranges = std::move(next);
}

int findNextVisible(const QList<IndexRange> &ranges, int start0, int dir, int maximum)
{
    if (maximum <= 0 || dir == 0) return -1;
    int idx = start0;
    if (idx < 0 || idx >= maximum) return -1;
    if (ranges.isEmpty()) return idx;
    if (dir > 0) {
        auto it = std::upper_bound(ranges.begin(), ranges.end(), idx,
                                   [](int value, const IndexRange &r) { return value < r.start; });
        if (it != ranges.begin()) {
            --it;
            if (idx <= it->end) {
                idx = it->end + 1;
            }
            ++it;
        }
        while (it != ranges.end() && idx >= it->start) {
            if (idx <= it->end) {
                idx = it->end + 1;
            }
            ++it;
        }
        return (idx >= 0 && idx < maximum) ? idx : -1;
    } else {
        auto it = std::upper_bound(ranges.begin(), ranges.end(), idx,
                                   [](int value, const IndexRange &r) { return value < r.start; });
        while (it != ranges.begin()) {
            --it;
            if (idx < it->start) continue;
            if (idx <= it->end) {
                idx = it->start - 1;
            } else {
                break;
            }
        }
        return (idx >= 0 && idx < maximum) ? idx : -1;
    }
}

int lookupSize(const QList<SizeRange> &ranges, int idx0, int defaultPx, bool *found = nullptr)
{
    if (found) *found = false;
    auto it = std::upper_bound(ranges.begin(), ranges.end(), idx0,
                               [](int value, const SizeRange &r) { return value < r.start; });
    if (it == ranges.begin()) {
        return defaultPx;
    }
    --it;
    if (idx0 >= it->start && idx0 <= it->end) {
        if (found) *found = true;
        return it->size;
    }
    return defaultPx;
}

bool lookupHidden(const QList<IndexRange> &ranges, int idx0)
{
    auto it = std::upper_bound(ranges.begin(), ranges.end(), idx0,
                               [](int value, const IndexRange &r) { return value < r.start; });
    if (it == ranges.begin()) {
        return false;
    }
    --it;
    return idx0 >= it->start && idx0 <= it->end;
}

bool rangesIntersect(const QList<IndexRange> &ranges, int start0, int end0)
{
    if (ranges.isEmpty() || start0 > end0) {
        return false;
    }
    auto it = std::upper_bound(ranges.begin(), ranges.end(), start0,
                               [](int value, const IndexRange &r) { return value < r.start; });
    if (it != ranges.begin()) {
        auto prev = std::prev(it);
        if (prev->end >= start0) {
            return true;
        }
    }
    return it != ranges.end() && it->start <= end0;
}

qint64 expandedCountSizes(const QList<SizeRange> &ranges)
{
    qint64 total = 0;
    for (const SizeRange &r : ranges) {
        total += qint64(r.end) - r.start + 1;
        if (total > SheetPresentation::kLegacyMaxSections + 1) {
            return total;
        }
    }
    return total;
}

qint64 expandedCountHidden(const QList<IndexRange> &ranges)
{
    qint64 total = 0;
    for (const IndexRange &r : ranges) {
        total += qint64(r.end) - r.start + 1;
        if (total > SheetPresentation::kLegacyMaxSections + 1) {
            return total;
        }
    }
    return total;
}

} // namespace

SheetPresentation SheetPresentation::decode(const QJsonObject &obj,
                                            bool *invalidNamedViews,
                                            const NamedViewValidator &validateNamedView)
{
    SheetPresentation state;
    if (invalidNamedViews) *invalidNamedViews = false;

    int defRow = 0;
    if (isExactInt(obj.value(QStringLiteral("default_row_height")), defRow)
        && defRow >= kMinRowHeight && defRow <= kMaxRowHeight) {
        state.defaultRowHeight = defRow;
    }
    int defCol = 0;
    if (isExactInt(obj.value(QStringLiteral("default_column_width")), defCol)
        && defCol >= kMinColumnWidth && defCol <= kMaxColumnWidth) {
        state.defaultColumnWidth = defCol;
    }

    auto decodeSizes = [](const QJsonObject &legacyObj, const QJsonArray &rangesArr,
                          int maximum, int minPx, int maxPx) -> QList<SizeRange> {
        QList<SizeRange> collected;
        if (legacyObj.size() <= kLegacyMaxSections) {
            for (auto it = legacyObj.begin(); it != legacyObj.end(); ++it) {
                bool ok = false;
                const int section = it.key().toInt(&ok);
                int sz = -1;
                if (ok && section >= 0 && section < maximum
                    && isExactInt(it.value(), sz) && sz >= minPx && sz <= maxPx) {
                    collected.append({section, section, sz});
                }
            }
        }
        if (rangesArr.size() <= kMaxRanges) {
            int prevEnd = -1;
            bool valid = true;
            QList<SizeRange> fromRanges;
            fromRanges.reserve(rangesArr.size());
            for (const QJsonValue &val : rangesArr) {
                const QJsonArray item = val.toArray();
                int s = -1, e = -1, sz = -1;
                if (item.size() != 3 || !isExactInt(item[0], s) || !isExactInt(item[1], e)
                    || !isExactInt(item[2], sz) || s < 0 || e < s || e >= maximum
                    || sz < minPx || sz > maxPx || s <= prevEnd) {
                    valid = false;
                    break;
                }
                prevEnd = e;
                fromRanges.append({s, e, sz});
            }
            if (valid) {
                // Apply RLE ranges cleanly without overlapping legacy points.
                for (const SizeRange &r : fromRanges) {
                    collected.append(r);
                }
            }
        }
        // Resolve any overlap deterministically (last wins) by flattening via setSizeInterval if needed,
        // or compacting non-overlapping ranges directly.
        std::sort(collected.begin(), collected.end(), [](const SizeRange &a, const SizeRange &b) {
            if (a.start != b.start) return a.start < b.start;
            return a.end < b.end;
        });
        bool hasOverlap = false;
        for (int i = 1; i < collected.size(); ++i) {
            if (collected[i].start <= collected[i - 1].end) {
                hasOverlap = true;
                break;
            }
        }
        if (!hasOverlap) {
            return compactSizeRanges(std::move(collected));
        }
        QList<SizeRange> resolved;
        for (const SizeRange &r : collected) {
            if (!setSizeInterval(resolved, r.start, r.end, r.size, -1, minPx, maxPx, maximum)) {
                break;
            }
        }
        return resolved;
    };

    state.rowRanges = decodeSizes(obj.value(QStringLiteral("rows")).toObject(),
                                  obj.value(QStringLiteral("row_ranges")).toArray(),
                                  kMaxRows, kMinRowHeight, kMaxRowHeight);
    state.columnRanges = decodeSizes(obj.value(QStringLiteral("columns")).toObject(),
                                     obj.value(QStringLiteral("column_ranges")).toArray(),
                                     kMaxColumns, kMinColumnWidth, kMaxColumnWidth);

    auto decodeHidden = [](const QJsonArray &legacyArr, const QJsonArray &rangesArr,
                           int maximum) -> QList<IndexRange> {
        QList<IndexRange> collected;
        if (legacyArr.size() <= kLegacyMaxSections) {
            for (const QJsonValue &v : legacyArr) {
                int idx = -1;
                if (isExactInt(v, idx) && idx >= 0 && idx < maximum) {
                    collected.append({idx, idx});
                }
            }
        }
        if (rangesArr.size() <= kMaxRanges) {
            int prevEnd = -1;
            bool valid = true;
            QList<IndexRange> fromRanges;
            fromRanges.reserve(rangesArr.size());
            for (const QJsonValue &v : rangesArr) {
                const QJsonArray item = v.toArray();
                int s = -1, e = -1;
                if (item.size() != 2 || !isExactInt(item[0], s) || !isExactInt(item[1], e)
                    || s < 0 || e < s || e >= maximum || s <= prevEnd) {
                    valid = false;
                    break;
                }
                prevEnd = e;
                fromRanges.append({s, e});
            }
            if (valid) {
                collected.append(fromRanges);
            }
        }
        QList<IndexRange> compacted = compactIndexRanges(std::move(collected));
        if (compacted.size() > kMaxRanges) {
            compacted.resize(kMaxRanges);
        }
        return compacted;
    };

    state.hiddenRowRanges = decodeHidden(obj.value(QStringLiteral("hidden_rows")).toArray(),
                                         obj.value(QStringLiteral("hidden_row_ranges")).toArray(),
                                         kMaxRows);
    state.hiddenColumnRanges = decodeHidden(obj.value(QStringLiteral("hidden_columns")).toArray(),
                                            obj.value(QStringLiteral("hidden_column_ranges")).toArray(),
                                            kMaxColumns);

    int fr = -1;
    if (isExactInt(obj.value(QStringLiteral("frozen_rows")), fr) && fr >= 0 && fr <= kMaxFrozenRows) {
        state.frozenRows = fr;
    } else {
        state.frozenRows = obj.value(QStringLiteral("freeze_top_row")).toBool() ? 1 : 0;
    }
    int fc = -1;
    if (isExactInt(obj.value(QStringLiteral("frozen_columns")), fc) && fc >= 0 && fc <= kMaxFrozenColumns) {
        state.frozenColumns = fc;
    } else {
        state.frozenColumns = obj.value(QStringLiteral("freeze_first_column")).toBool() ? 1 : 0;
    }

    const QJsonValue viewsVal = obj.value(QStringLiteral("named_views"));
    if (!viewsVal.isUndefined()) {
        if (!viewsVal.isObject() || viewsVal.toObject().size() > 16
            || QJsonDocument(viewsVal.toObject()).toJson(QJsonDocument::Compact).size() > 128 * 1024) {
            if (invalidNamedViews) *invalidNamedViews = true;
        } else {
            const QJsonObject names = viewsVal.toObject();
            for (auto it = names.begin(); it != names.end(); ++it) {
                if (validateNamedView) {
                    QJsonObject normalized;
                    if (it.value().isObject() && validateNamedView(it.key(), it.value().toObject(), normalized)) {
                        state.namedViews[it.key()] = normalized;
                    } else if (invalidNamedViews) {
                        *invalidNamedViews = true;
                    }
                } else if (it.value().isObject()) {
                    state.namedViews[it.key()] = it.value().toObject();
                } else if (invalidNamedViews) {
                    *invalidNamedViews = true;
                }
            }
        }
    }

    return state;
}

QJsonObject SheetPresentation::encode(bool forceV10Ranges) const
{
    QJsonObject result;
    if (defaultRowHeight != kDefaultRowHeight) {
        result[QStringLiteral("default_row_height")] = qBound(kMinRowHeight, defaultRowHeight, kMaxRowHeight);
    }
    if (defaultColumnWidth != kDefaultColumnWidth) {
        result[QStringLiteral("default_column_width")] = qBound(kMinColumnWidth, defaultColumnWidth, kMaxColumnWidth);
    }

    auto encodeSizes = [&](const QList<SizeRange> &ranges, const QString &legacyKey, const QString &rangeKey) {
        const qint64 count = expandedCountSizes(ranges);
        if (!forceV10Ranges && count <= kLegacyMaxSections) {
            QJsonObject legacy;
            for (const SizeRange &r : ranges) {
                for (int idx = r.start; idx <= r.end; ++idx) {
                    legacy[QString::number(idx)] = r.size;
                }
            }
            result[legacyKey] = legacy;
        } else {
            QJsonArray arr;
            for (const SizeRange &r : ranges) {
                arr.append(QJsonArray{r.start, r.end, r.size});
            }
            result[rangeKey] = arr;
        }
    };
    encodeSizes(rowRanges, QStringLiteral("rows"), QStringLiteral("row_ranges"));
    encodeSizes(columnRanges, QStringLiteral("columns"), QStringLiteral("column_ranges"));

    auto encodeHidden = [&](const QList<IndexRange> &ranges, const QString &legacyKey, const QString &rangeKey) {
        const qint64 count = expandedCountHidden(ranges);
        if (!forceV10Ranges && count <= kLegacyMaxSections) {
            QJsonArray legacy;
            for (const IndexRange &r : ranges) {
                for (int idx = r.start; idx <= r.end; ++idx) {
                    legacy.append(idx);
                }
            }
            result[legacyKey] = legacy;
        } else {
            QJsonArray arr;
            for (const IndexRange &r : ranges) {
                arr.append(QJsonArray{r.start, r.end});
            }
            result[rangeKey] = arr;
        }
    };
    encodeHidden(hiddenRowRanges, QStringLiteral("hidden_rows"), QStringLiteral("hidden_row_ranges"));
    encodeHidden(hiddenColumnRanges, QStringLiteral("hidden_columns"), QStringLiteral("hidden_column_ranges"));

    const int fr = qBound(0, frozenRows, kMaxFrozenRows);
    const int fc = qBound(0, frozenColumns, kMaxFrozenColumns);
    result[QStringLiteral("freeze_top_row")] = (fr > 0);
    result[QStringLiteral("freeze_first_column")] = (fc > 0);
    result[QStringLiteral("frozen_rows")] = fr;
    result[QStringLiteral("frozen_columns")] = fc;
    result[QStringLiteral("named_views")] = namedViews;
    return result;
}

int SheetPresentation::rowHeight(int row0) const
{
    return lookupSize(rowRanges, row0, defaultRowHeight);
}

int SheetPresentation::columnWidth(int col0) const
{
    return lookupSize(columnRanges, col0, defaultColumnWidth);
}

bool SheetPresentation::hasCustomRowHeight(int row0) const
{
    bool found = false;
    lookupSize(rowRanges, row0, defaultRowHeight, &found);
    return found;
}

bool SheetPresentation::hasCustomColumnWidth(int col0) const
{
    bool found = false;
    lookupSize(columnRanges, col0, defaultColumnWidth, &found);
    return found;
}

bool SheetPresentation::isRowHidden(int row0) const
{
    return lookupHidden(hiddenRowRanges, row0);
}

bool SheetPresentation::isColumnHidden(int col0) const
{
    return lookupHidden(hiddenColumnRanges, col0);
}

int SheetPresentation::hiddenRowCount() const
{
    int total = 0;
    for (const IndexRange &r : hiddenRowRanges) {
        total += (r.end - r.start + 1);
    }
    return total;
}

int SheetPresentation::hiddenColumnCount() const
{
    int total = 0;
    for (const IndexRange &r : hiddenColumnRanges) {
        total += (r.end - r.start + 1);
    }
    return total;
}

bool SheetPresentation::intersectsHidden(int r1, int c1, int r2, int c2) const
{
    return rangesIntersect(hiddenRowRanges, r1 - 1, r2 - 1)
        || rangesIntersect(hiddenColumnRanges, c1 - 1, c2 - 1);
}

bool SheetPresentation::hasHiddenRowBefore(int count) const
{
    return count > 0 && rangesIntersect(hiddenRowRanges, 0, count - 1);
}

bool SheetPresentation::hasHiddenColumnBefore(int count) const
{
    return count > 0 && rangesIntersect(hiddenColumnRanges, 0, count - 1);
}

int SheetPresentation::nextVisibleRow(int start0, int dir, int maxRow) const
{
    return findNextVisible(hiddenRowRanges, start0, dir, qMin(maxRow, kMaxRows));
}

int SheetPresentation::nextVisibleColumn(int start0, int dir, int maxCol) const
{
    return findNextVisible(hiddenColumnRanges, start0, dir, qMin(maxCol, kMaxColumns));
}

bool SheetPresentation::setRowSize(int start0, int end0, int px)
{
    return setSizeInterval(rowRanges, start0, end0, px, defaultRowHeight,
                           kMinRowHeight, kMaxRowHeight, kMaxRows);
}

bool SheetPresentation::setColumnSize(int start0, int end0, int px)
{
    return setSizeInterval(columnRanges, start0, end0, px, defaultColumnWidth,
                           kMinColumnWidth, kMaxColumnWidth, kMaxColumns);
}

bool SheetPresentation::hideRows(int start0, int end0)
{
    return addHiddenInterval(hiddenRowRanges, start0, end0, kMaxRows);
}

bool SheetPresentation::hideColumns(int start0, int end0)
{
    return addHiddenInterval(hiddenColumnRanges, start0, end0, kMaxColumns);
}

void SheetPresentation::unhideRow(int row0)
{
    removeHiddenSection(hiddenRowRanges, row0);
}

void SheetPresentation::unhideColumn(int col0)
{
    removeHiddenSection(hiddenColumnRanges, col0);
}

void SheetPresentation::resetSizes()
{
    defaultRowHeight = kDefaultRowHeight;
    defaultColumnWidth = kDefaultColumnWidth;
    rowRanges.clear();
    columnRanges.clear();
}

QSet<int> SheetPresentation::expandedHiddenRows(int limit) const
{
    QSet<int> out;
    for (const IndexRange &r : hiddenRowRanges) {
        for (int idx = r.start; idx <= r.end; ++idx) {
            out.insert(idx);
            if (out.size() >= limit) {
                return out;
            }
        }
    }
    return out;
}

QSet<int> SheetPresentation::expandedHiddenColumns(int limit) const
{
    QSet<int> out;
    for (const IndexRange &r : hiddenColumnRanges) {
        for (int idx = r.start; idx <= r.end; ++idx) {
            out.insert(idx);
            if (out.size() >= limit) {
                return out;
            }
        }
    }
    return out;
}

bool SheetPresentation::operator==(const SheetPresentation &other) const
{
    return defaultRowHeight == other.defaultRowHeight
        && defaultColumnWidth == other.defaultColumnWidth
        && rowRanges == other.rowRanges
        && columnRanges == other.columnRanges
        && hiddenRowRanges == other.hiddenRowRanges
        && hiddenColumnRanges == other.hiddenColumnRanges
        && frozenRows == other.frozenRows
        && frozenColumns == other.frozenColumns
        && namedViews == other.namedViews;
}

void SheetGeometry::clear()
{
    m_merges.clear();
    m_prefixMaxR2.clear();
}

void SheetGeometry::setMerges(const QJsonArray &rangesJson)
{
    QList<MergeRange> parsed;
    parsed.reserve(rangesJson.size());
    for (const QJsonValue &val : rangesJson) {
        const QJsonArray arr = val.toArray();
        if (arr.size() != 4) continue;
        int r1 = 0, c1 = 0, r2 = 0, c2 = 0;
        if (!isExactInt(arr[0], r1) || !isExactInt(arr[1], c1)
            || !isExactInt(arr[2], r2) || !isExactInt(arr[3], c2)) {
            continue;
        }
        MergeRange m{r1, c1, r2, c2};
        if (m.isValid() && r2 <= kMaxRows && c2 <= kMaxColumns) {
            parsed.append(m);
        }
    }
    setMerges(std::move(parsed));
}

void SheetGeometry::setMerges(QList<MergeRange> ranges)
{
    std::sort(ranges.begin(), ranges.end(), [](const MergeRange &a, const MergeRange &b) {
        if (a.r1 != b.r1) return a.r1 < b.r1;
        if (a.c1 != b.c1) return a.c1 < b.c1;
        if (a.r2 != b.r2) return a.r2 < b.r2;
        return a.c2 < b.c2;
    });
    m_merges = std::move(ranges);
    rebuildIndex();
}

void SheetGeometry::rebuildIndex()
{
    m_prefixMaxR2.clear();
    m_prefixMaxR2.reserve(m_merges.size());
    int maxR2 = 0;
    for (const MergeRange &m : m_merges) {
        maxR2 = qMax(maxR2, m.r2);
        m_prefixMaxR2.append(maxR2);
    }
}

std::optional<MergeRange> SheetGeometry::mergeContaining(int row1, int col1) const
{
    if (m_merges.isEmpty() || row1 < 1 || col1 < 1) {
        return std::nullopt;
    }
    // Upper bound on r1 <= row1.
    auto endIt = std::upper_bound(m_merges.begin(), m_merges.end(), row1,
                                  [](int r, const MergeRange &m) { return r < m.r1; });
    const int hi = static_cast<int>(endIt - m_merges.begin()) - 1;
    for (int i = hi; i >= 0; --i) {
        if (m_prefixMaxR2[i] < row1) {
            break;
        }
        if (m_merges[i].contains(row1, col1)) {
            return m_merges[i];
        }
    }
    return std::nullopt;
}

QPair<int, int> SheetGeometry::anchorFor(int row1, int col1) const
{
    if (const auto m = mergeContaining(row1, col1)) {
        return {m->r1, m->c1};
    }
    return {row1, col1};
}

bool SheetGeometry::isCovered(int row1, int col1) const
{
    const auto m = mergeContaining(row1, col1);
    return m.has_value() && m->isCovered(row1, col1);
}

QList<MergeRange> SheetGeometry::mergesIntersecting(int r1, int c1, int r2, int c2) const
{
    QList<MergeRange> out;
    if (m_merges.isEmpty() || r1 > r2 || c1 > c2) {
        return out;
    }
    auto endIt = std::upper_bound(m_merges.begin(), m_merges.end(), r2,
                                  [](int r, const MergeRange &m) { return r < m.r1; });
    const int hi = static_cast<int>(endIt - m_merges.begin()) - 1;
    for (int i = hi; i >= 0; --i) {
        if (m_prefixMaxR2[i] < r1) {
            break;
        }
        if (m_merges[i].intersects(r1, c1, r2, c2)) {
            out.append(m_merges[i]);
        }
    }
    std::reverse(out.begin(), out.end());
    return out;
}

MergeRange SheetGeometry::expandSelection(int r1, int c1, int r2, int c2) const
{
    int nr1 = qMin(r1, r2), nr2 = qMax(r1, r2);
    int nc1 = qMin(c1, c2), nc2 = qMax(c1, c2);
    if (m_merges.isEmpty()) {
        return {nr1, nc1, nr2, nc2};
    }
    bool changed = true;
    int guard = 0;
    while (changed && guard < 1024) {
        changed = false;
        ++guard;
        const auto hits = mergesIntersecting(nr1, nc1, nr2, nc2);
        for (const MergeRange &m : hits) {
            if (m.r1 < nr1) { nr1 = m.r1; changed = true; }
            if (m.r2 > nr2) { nr2 = m.r2; changed = true; }
            if (m.c1 < nc1) { nc1 = m.c1; changed = true; }
            if (m.c2 > nc2) { nc2 = m.c2; changed = true; }
        }
    }
    return {nr1, nc1, nr2, nc2};
}

QPair<int, int> SheetGeometry::stepCell(int row1, int col1, int dRow, int dCol,
                                        int maxRow, int maxCol,
                                        const SheetPresentation *presentation) const
{
    const int boundRow = qMax(1, maxRow);
    const int boundCol = qMax(1, maxCol);
    int probeRow = row1;
    int probeCol = col1;
    if (const auto currentMerge = mergeContaining(row1, col1)) {
        if (dRow > 0) {
            probeRow = currentMerge->r2 + dRow;
            probeCol = currentMerge->c1;
        } else if (dRow < 0) {
            probeRow = currentMerge->r1 + dRow;
            probeCol = currentMerge->c1;
        } else if (dCol > 0) {
            probeRow = currentMerge->r1;
            probeCol = currentMerge->c2 + dCol;
        } else if (dCol < 0) {
            probeRow = currentMerge->r1;
            probeCol = currentMerge->c1 + dCol;
        }
    } else {
        probeRow += dRow;
        probeCol += dCol;
    }

    auto visible = [&](int r1, int c1) {
        return !presentation || (!presentation->isRowHidden(r1 - 1) && !presentation->isColumnHidden(c1 - 1));
    };

    for (int attempts = 0; attempts < 1024; ++attempts) {
        if (dRow != 0) {
            if (probeRow < 1 || probeRow > boundRow) {
                return anchorFor(row1, col1);
            }
            if (presentation) {
                const int vis = presentation->nextVisibleRow(probeRow - 1, dRow > 0 ? 1 : -1, boundRow);
                if (vis < 0) return anchorFor(row1, col1);
                probeRow = vis + 1;
            }
            const auto hit = mergeContaining(probeRow, probeCol);
            if (!hit.has_value()) {
                if (visible(probeRow, probeCol)) return {probeRow, probeCol};
                return anchorFor(row1, col1);
            }
            if (visible(hit->r1, hit->c1)) {
                return {hit->r1, hit->c1};
            }
            // Anchor of the intersected merge is hidden (e.g. its anchor column is hidden);
            // skip past this merge along the original travel column instead of drifting onto
            // the hidden anchor column.
            probeRow = (dRow > 0) ? (hit->r2 + 1) : (hit->r1 - 1);
        } else if (dCol != 0) {
            if (probeCol < 1 || probeCol > boundCol) {
                return anchorFor(row1, col1);
            }
            if (presentation) {
                const int vis = presentation->nextVisibleColumn(probeCol - 1, dCol > 0 ? 1 : -1, boundCol);
                if (vis < 0) return anchorFor(row1, col1);
                probeCol = vis + 1;
            }
            const auto hit = mergeContaining(probeRow, probeCol);
            if (!hit.has_value()) {
                if (visible(probeRow, probeCol)) return {probeRow, probeCol};
                return anchorFor(row1, col1);
            }
            if (visible(hit->r1, hit->c1)) {
                return {hit->r1, hit->c1};
            }
            probeCol = (dCol > 0) ? (hit->c2 + 1) : (hit->c1 - 1);
        } else {
            return anchorFor(qBound(1, probeRow, boundRow), qBound(1, probeCol, boundCol));
        }
    }
    return anchorFor(row1, col1);
}

QPair<int, int> SheetGeometry::stepExtend(int row1, int col1, int dRow, int dCol,
                                          int maxRow, int maxCol,
                                          const SheetPresentation *presentation) const
{
    const int boundRow = qMax(1, maxRow);
    const int boundCol = qMax(1, maxCol);
    int nextRow = row1;
    int nextCol = col1;
    if (const auto currentMerge = mergeContaining(row1, col1)) {
        if (dRow > 0) nextRow = currentMerge->r2 + dRow;
        else if (dRow < 0) nextRow = currentMerge->r1 + dRow;
        else if (dCol > 0) nextCol = currentMerge->c2 + dCol;
        else if (dCol < 0) nextCol = currentMerge->c1 + dCol;
    } else {
        nextRow += dRow;
        nextCol += dCol;
    }
    if (nextRow < 1 || nextRow > boundRow || nextCol < 1 || nextCol > boundCol) {
        return {row1, col1};
    }
    if (presentation) {
        if (dRow != 0) {
            const int vis = presentation->nextVisibleRow(nextRow - 1, dRow > 0 ? 1 : -1, boundRow);
            if (vis < 0) return {row1, col1};
            nextRow = vis + 1;
        } else if (dCol != 0) {
            const int vis = presentation->nextVisibleColumn(nextCol - 1, dCol > 0 ? 1 : -1, boundCol);
            if (vis < 0) return {row1, col1};
            nextCol = vis + 1;
        }
    }
    return {nextRow, nextCol};
}

void SheetGeometry::applySpansToView(QTableView *view, const QList<MergeRange> &merges, bool projected)
{
    if (!view) {
        return;
    }
    view->clearSpans();
    if (projected || merges.isEmpty() || !view->model()) {
        return;
    }
    const int modelRows = view->model()->rowCount();
    const int modelCols = view->model()->columnCount();
    if (modelRows <= 0 || modelCols <= 0) {
        return;
    }
    for (const MergeRange &m : merges) {
        const int r0 = m.r1 - 1;
        const int c0 = m.c1 - 1;
        if (r0 < 0 || c0 < 0 || r0 >= modelRows || c0 >= modelCols) {
            continue;
        }
        const int rowSpan = qMin(m.r2, modelRows) - r0;
        const int colSpan = qMin(m.c2, modelCols) - c0;
        if (rowSpan > 1 || colSpan > 1) {
            view->setSpan(r0, c0, rowSpan, colSpan);
        }
    }
}
