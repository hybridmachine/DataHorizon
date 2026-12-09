// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QJsonObject>
#include <QVector>

/**
 * @brief `O(log K)` run-length encoded sheet default style store and v11/v12 style cascade.
 * @ingroup desktop_grid
 *
 * Holds palette entries and RLE row/column default style ranges returned by `/range` or
 * `/sheet-styles`, resolving effective styles in `column -> row -> cell` precedence order
 * while preserving mutual-exclusion rules (fill types, rotation vs. vertical text, and
 * custom vs. named number formats).
 */
class SheetStyles {
public:
    /// Run-length encoded style interval mapping `[start..end]` (1-based) to a palette entry.
    struct StyleRange {
        int start = 0;      ///< First row or column (1-based inclusive).
        int end = 0;        ///< Last row or column (1-based inclusive).
        int styleIndex = -1;///< Zero-based index into the style palette.
    };

    /// Parses viewport-scoped or full `sheet_styles` JSON into the palette and RLE vectors.
    void loadFromJson(const QJsonObject &json);
    void clear();
    bool isEmpty() const;
    int styleCount() const { return int(m_palette.size()); }
    int rowRangeCount() const { return int(m_rowRanges.size()); }
    int columnRangeCount() const { return int(m_columnRanges.size()); }

    /// Looks up the default style for 1-based @p row1 in `O(log K)`.
    QJsonObject rowStyle(int row1) const;
    /// Looks up the default style for 1-based @p col1 in `O(log K)`.
    QJsonObject columnStyle(int col1) const;
    /// Resolves the cascaded effective style (`column -> row -> cell`) at `(row1, col1)`.
    QJsonObject effectiveStyle(int row1, int col1, const QJsonObject &cellStyle = {}) const;

    /// Merges @p overlay onto @p base applying DataHorizon v11/v12 style precedence and mutual exclusions.
    static QJsonObject mergeStyle(const QJsonObject &base, const QJsonObject &overlay);

private:
    QJsonObject lookupRange(const QVector<StyleRange> &ranges, int index1) const;

    QVector<QJsonObject> m_palette;
    QVector<StyleRange> m_rowRanges;
    QVector<StyleRange> m_columnRanges;
};
