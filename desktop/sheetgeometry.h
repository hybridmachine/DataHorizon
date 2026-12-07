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

namespace SheetGeometryTypes {

struct MergeRange {
    int r1 = 0; // 1-based inclusive
    int c1 = 0; // 1-based inclusive
    int r2 = 0; // 1-based inclusive
    int c2 = 0; // 1-based inclusive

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

struct SizeRange {
    int start = 0; // 0-based inclusive
    int end = 0;   // 0-based inclusive
    int size = 0;  // logical px

    bool operator==(const SizeRange &other) const {
        return start == other.start && end == other.end && size == other.size;
    }
    bool operator!=(const SizeRange &other) const { return !(*this == other); }
};

struct IndexRange {
    int start = 0; // 0-based inclusive
    int end = 0;   // 0-based inclusive

    bool operator==(const IndexRange &other) const {
        return start == other.start && end == other.end;
    }
    bool operator!=(const IndexRange &other) const { return !(*this == other); }
};

} // namespace SheetGeometryTypes

using MergeRange = SheetGeometryTypes::MergeRange;
using SizeRange = SheetGeometryTypes::SizeRange;
using IndexRange = SheetGeometryTypes::IndexRange;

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
    // O(log K) next visible 0-based index at or beyond start0 in direction dir (-1 or +1).
    // Returns -1 when no visible section exists in that direction.
    int nextVisibleRow(int start0, int dir, int maxRow = kMaxRows) const;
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

    std::optional<MergeRange> mergeContaining(int row1, int col1) const;
    QPair<int, int> anchorFor(int row1, int col1) const;
    bool isCovered(int row1, int col1) const;
    QList<MergeRange> mergesIntersecting(int r1, int c1, int r2, int c2) const;
    MergeRange expandSelection(int r1, int c1, int r2, int c2) const;

    // Steps one logical move from (row1, col1) by (dRow, dCol), skipping across
    // any merged range and optional hidden rows/columns in O(log K), landing on
    // the next visible cell's anchor (1-based).
    QPair<int, int> stepCell(int row1, int col1, int dRow, int dCol,
                             int maxRow = kMaxRows, int maxCol = kMaxColumns,
                             const SheetPresentation *presentation = nullptr) const;
    // Steps one extending (Shift+Arrow) move from (row1, col1) by (dRow, dCol),
    // advancing past the current merge boundary when moving out of a merge so
    // Shift-selection never gets trapped inside a span.
    QPair<int, int> stepExtend(int row1, int col1, int dRow, int dCol,
                               int maxRow = kMaxRows, int maxCol = kMaxColumns,
                               const SheetPresentation *presentation = nullptr) const;

    static void applySpansToView(QTableView *view, const QList<MergeRange> &merges, bool projected);

private:
    void rebuildIndex();

    QList<MergeRange> m_merges;
    QList<int> m_prefixMaxR2;
};
