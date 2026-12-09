// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QList>
#include <QPair>
#include <QSet>
#include <QString>

#include <functional>
#include <optional>

class QTableView;

/// Geometry value types shared between @ref SheetPresentation and @ref SheetGeometry.
namespace SheetGeometryTypes {

/**
 * @brief Rectangular merged-cell span in 1-based inclusive sheet coordinates.
 * @ingroup desktop_grid
 */
struct MergeRange {
    int r1 = 0; ///< First row (1-based inclusive).
    int c1 = 0; ///< First column (1-based inclusive).
    int r2 = 0; ///< Last row (1-based inclusive).
    int c2 = 0; ///< Last column (1-based inclusive).

    bool isValid() const {
        return r1 >= 1 && c1 >= 1 && r2 >= r1 && c2 >= c1 && (r2 > r1 || c2 > c1);
    }
    bool contains(int row1, int col1) const {
        return row1 >= r1 && row1 <= r2 && col1 >= c1 && col1 <= c2;
    }
    bool isCovered(int row1, int col1) const {
        return contains(row1, col1) && (row1 != r1 || col1 != c1);
    }
    bool intersects(int or1, int oc1, int or2, int oc2) const {
        return !(r2 < or1 || r1 > or2 || c2 < oc1 || c1 > oc2);
    }
    bool operator==(const MergeRange &other) const {
        return r1 == other.r1 && c1 == other.c1 && r2 == other.r2 && c2 == other.c2;
    }
    bool operator!=(const MergeRange &other) const { return !(*this == other); }
};

/**
 * @brief Run-length encoded row height or column width interval (0-based inclusive).
 * @ingroup desktop_grid
 */
struct SizeRange {
    int start = 0; ///< First section index (0-based inclusive).
    int end = 0;   ///< Last section index (0-based inclusive).
    int size = 0;  ///< Logical size in pixels.

    bool operator==(const SizeRange &other) const {
        return start == other.start && end == other.end && size == other.size;
    }
    bool operator!=(const SizeRange &other) const { return !(*this == other); }
};

/**
 * @brief Run-length encoded hidden row or column interval (0-based inclusive).
 * @ingroup desktop_grid
 */
struct IndexRange {
    int start = 0; ///< First hidden section index (0-based inclusive).
    int end = 0;   ///< Last hidden section index (0-based inclusive).

    bool operator==(const IndexRange &other) const {
        return start == other.start && end == other.end;
    }
    bool operator!=(const IndexRange &other) const { return !(*this == other); }
};

} // namespace SheetGeometryTypes

using MergeRange = SheetGeometryTypes::MergeRange;
using SizeRange = SheetGeometryTypes::SizeRange;
using IndexRange = SheetGeometryTypes::IndexRange;

/**
 * @brief Native-format v10 RLE presentation model for row/column sizes, hidden sections, and frozen panes.
 * @ingroup desktop_grid
 *
 * Mirrors `dh_objects(namespace='presentation', id='view')` with `O(log K)` binary-search
 * lookups for section sizes, hidden status, and next visible section navigation.
 */
struct SheetPresentation {
    static constexpr int kDefaultRowHeight = 26;
    static constexpr int kDefaultColumnWidth = 110;
    static constexpr int kMinRowHeight = 18;
    static constexpr int kMaxRowHeight = 1000;
    static constexpr int kMinColumnWidth = 30;
    static constexpr int kMaxColumnWidth = 2000;
    static constexpr int kMaxRows = 1048576;
    static constexpr int kMaxColumns = 16384;
    static constexpr int kMaxFrozenRows = 64;
    static constexpr int kMaxFrozenColumns = 26;
    static constexpr int kMaxRanges = 16384;
    static constexpr int kLegacyMaxSections = 1024;

    int defaultRowHeight = kDefaultRowHeight;
    int defaultColumnWidth = kDefaultColumnWidth;
    QList<SizeRange> rowRanges;
    QList<SizeRange> columnRanges;
    QList<IndexRange> hiddenRowRanges;
    QList<IndexRange> hiddenColumnRanges;
    int frozenRows = 0;
    int frozenColumns = 0;
    QJsonObject namedViews;

    using NamedViewValidator = std::function<bool(const QString &, const QJsonObject &, QJsonObject &)>;

    static SheetPresentation decode(const QJsonObject &obj,
                                    bool *invalidNamedViews = nullptr,
                                    const NamedViewValidator &validateNamedView = {});
    QJsonObject encode(bool forceV10Ranges = false) const;

    int rowHeight(int row0) const;
    int columnWidth(int col0) const;
    bool hasCustomRowHeight(int row0) const;
    bool hasCustomColumnWidth(int col0) const;

    bool isRowHidden(int row0) const;
    bool isColumnHidden(int col0) const;
    bool hasHiddenRows() const { return !hiddenRowRanges.isEmpty(); }
    bool hasHiddenColumns() const { return !hiddenColumnRanges.isEmpty(); }
    int hiddenRowCount() const;
    int hiddenColumnCount() const;
    bool intersectsHidden(int r1, int c1, int r2, int c2) const; // 1-based inclusive
    bool hasHiddenRowBefore(int count) const;
    bool hasHiddenColumnBefore(int count) const;
    /// `O(log K)` next visible 0-based row at or beyond @p start0 in direction @p dir (`-1` or `+1`), or `-1` if none.
    int nextVisibleRow(int start0, int dir, int maxRow = kMaxRows) const;
    /// `O(log K)` next visible 0-based column at or beyond @p start0 in direction @p dir (`-1` or `+1`), or `-1` if none.
    int nextVisibleColumn(int start0, int dir, int maxCol = kMaxColumns) const;

    bool setRowSize(int start0, int end0, int px);
    bool setColumnSize(int start0, int end0, int px);
    bool hideRows(int start0, int end0);
    bool hideColumns(int start0, int end0);
    void unhideRow(int row0);
    void unhideColumn(int col0);
    void clearHiddenRows() { hiddenRowRanges.clear(); }
    void clearHiddenColumns() { hiddenColumnRanges.clear(); }
    void resetSizes();

    QSet<int> expandedHiddenRows(int limit = 65536) const;
    QSet<int> expandedHiddenColumns(int limit = kMaxColumns) const;

    bool operator==(const SheetPresentation &other) const;
    bool operator!=(const SheetPresentation &other) const { return !(*this == other); }
};

/**
 * @brief Prefix-max indexed merged-cell store (`O(log M)` lookup) and span-aware navigation helper.
 * @ingroup desktop_grid
 */
class SheetGeometry {
public:
    static constexpr int kMaxRows = 1048576;
    static constexpr int kMaxColumns = 16384;

    void clear();
    void setMerges(const QJsonArray &rangesJson);
    void setMerges(QList<MergeRange> ranges);

    const QList<MergeRange> &merges() const { return m_merges; }
    bool isEmpty() const { return m_merges.isEmpty(); }
    int count() const { return m_merges.size(); }

    /// Returns the merged span containing `(row1, col1)` (1-based), or `std::nullopt`.
    std::optional<MergeRange> mergeContaining(int row1, int col1) const;
    /// Redirects any covered coordinate to its merge's top-left anchor `(r1, c1)`.
    QPair<int, int> anchorFor(int row1, int col1) const;
    /// Returns `true` if `(row1, col1)` is covered by a merge (not its top-left anchor).
    bool isCovered(int row1, int col1) const;
    /// Returns all merged spans intersecting `[r1..r2] x [c1..c2]` (1-based inclusive).
    QList<MergeRange> mergesIntersecting(int r1, int c1, int r2, int c2) const;
    /// Expands `[r1..r2] x [c1..c2]` to a fixed point so no merge is partially intersected.
    MergeRange expandSelection(int r1, int c1, int r2, int c2) const;

    /**
     * @brief Steps one logical cursor move from `(row1, col1)` by `(dRow, dCol)`.
     *
     * Skips across merged spans and optional hidden rows/columns in `O(log K)`, landing on
     * the next visible cell's 1-based anchor.
     */
    QPair<int, int> stepCell(int row1, int col1, int dRow, int dCol,
                             int maxRow = kMaxRows, int maxCol = kMaxColumns,
                             const SheetPresentation *presentation = nullptr) const;
    /**
     * @brief Steps one extending (`Shift+Arrow`) move from `(row1, col1)` by `(dRow, dCol)`.
     *
     * Advances past the current merge boundary when moving out of a merge so Shift-selection
     * never gets trapped inside a span.
     */
    QPair<int, int> stepExtend(int row1, int col1, int dRow, int dCol,
                               int maxRow = kMaxRows, int maxCol = kMaxColumns,
                               const SheetPresentation *presentation = nullptr) const;

    /// Synchronizes `QTableView::setSpan` on @p view (clears spans when @p projected is `true`).
    static void applySpansToView(QTableView *view, const QList<MergeRange> &merges, bool projected);

private:
    void rebuildIndex();

    QList<MergeRange> m_merges;
    QList<int> m_prefixMaxR2;
};
