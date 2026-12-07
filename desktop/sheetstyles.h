// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QJsonObject>
#include <QVector>

class SheetStyles {
public:
    struct StyleRange {
        int start = 0;      // 1-based inclusive
        int end = 0;        // 1-based inclusive
        int styleIndex = -1;
    };

    void loadFromJson(const QJsonObject &json);
    void clear();
    bool isEmpty() const;
    int styleCount() const { return int(m_palette.size()); }
    int rowRangeCount() const { return int(m_rowRanges.size()); }
    int columnRangeCount() const { return int(m_columnRanges.size()); }

    QJsonObject rowStyle(int row1) const;
    QJsonObject columnStyle(int col1) const;
    QJsonObject effectiveStyle(int row1, int col1, const QJsonObject &cellStyle = {}) const;

    static QJsonObject mergeStyle(const QJsonObject &base, const QJsonObject &overlay);

private:
    QJsonObject lookupRange(const QVector<StyleRange> &ranges, int index1) const;

    QVector<QJsonObject> m_palette;
    QVector<StyleRange> m_rowRanges;
    QVector<StyleRange> m_columnRanges;
};
