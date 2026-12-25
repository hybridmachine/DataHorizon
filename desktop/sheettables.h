// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QCheckBox>
#include <QDialog>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QList>
#include <QPushButton>
#include <QSet>
#include <QString>

/**
 * @brief Per-sheet index of Excel-style tables and AutoFilter ranges (native format v13).
 * @ingroup desktop_grid
 *
 * Supplies table hit-testing, overlap checks, default naming, and per-cell @ref CellCue
 * visual metadata (header/totals bands, row/column stripes, borders, and filter chevrons)
 * for @ref CellPaint and @ref MainWindow.
 */
class SheetTablesIndex {
public:
    /// Parsed metadata for a single `sheet_table` object on the active sheet.
    struct TableEntry {
        QString id;
        QString name;
        int r1 = 0;
        int c1 = 0;
        int r2 = 0;
        int c2 = 0;
        bool headerRow = true;
        bool totalsRow = false;
        bool autoFilter = true;
        bool showRowStripes = true;
        bool showColumnStripes = false;
        bool showFirstColumn = false;
        bool showLastColumn = false;
        QString styleName;
        QJsonArray columns;
        QJsonArray filters;
        QSet<int> filteredCols;

        bool isValid() const { return !id.isEmpty() && r1 >= 1 && r2 >= r1 && c1 >= 1 && c2 >= c1; }
        bool contains(int row1, int col1) const { return row1 >= r1 && row1 <= r2 && col1 >= c1 && col1 <= c2; }
    };

    /// Parsed metadata for a sheet-level AutoFilter range.
    struct AutoFilterEntry {
        bool active = false;
        int r1 = 0;
        int c1 = 0;
        int r2 = 0;
        int c2 = 0;
        QJsonArray filters;
        QSet<int> filteredCols;

        bool contains(int row1, int col1) const { return active && row1 >= r1 && row1 <= r2 && col1 >= c1 && col1 <= c2; }
    };

    /// Per-cell rendering cues derived from enclosing table bands and AutoFilter headers.
    struct CellCue {
        bool inTable = false;
        bool isHeader = false;
        bool isTotals = false;
        bool isStripedRow = false;
        bool isStripedCol = false;
        bool hasFilterChevron = false;
        bool hasActiveFilter = false;
        bool topEdge = false;
        bool bottomEdge = false;
        bool leftEdge = false;
        bool rightEdge = false;

        bool hasVisualCue() const {
            return inTable || hasFilterChevron;
        }
    };

    void clear();
    void setData(const QJsonArray &tables, const QJsonObject &autoFilter);
    bool isEmpty() const { return m_tables.isEmpty() && !m_autoFilter.active; }

    const QList<TableEntry> &tables() const { return m_tables; }
    const AutoFilterEntry &autoFilter() const { return m_autoFilter; }
    bool hasAutoFilter() const { return m_autoFilter.active; }

    /// Returns the table covering `(row1, col1)` (1-based), or an invalid entry if none.
    TableEntry tableAt(int row1, int col1) const;
    /// Returns `true` if `[r1..r2] x [c1..c2]` overlaps any existing table on this sheet.
    bool overlapsAnyTable(int r1, int c1, int r2, int c2) const;
    /// Computes visual table/AutoFilter cues for `(row1, col1)` (1-based).
    CellCue cellCue(int row1, int col1) const;
    /// Generates the next unused default table name (`Table1`, `Table2`, ...).
    QString nextDefaultTableName(const QSet<QString> &extraUsed = {}) const;

private:
    QList<TableEntry> m_tables;
    AutoFilterEntry m_autoFilter;
};

/**
 * @brief Modal dialog for creating, editing, or deleting a sheet table (`Insert -> Table...`).
 * @ingroup desktop_grid
 */
class TableDialog : public QDialog {
    Q_OBJECT
public:
    explicit TableDialog(const QString &rangeText,
                         const SheetTablesIndex::TableEntry &existing = {},
                         const QString &suggestedName = QStringLiteral("Table1"),
                         QWidget *parent = nullptr,
                         int rowCount = 0);

    /// Shows which saved views read the table.
    void setUse(const QString &text);
    QString tableName() const;
    bool hasHeaders() const;
    bool hasTotals() const;
    bool hasAutoFilter() const;
    bool showRowStripes() const;
    bool deleteRequested() const { return m_deleteRequested; }

    QJsonObject savePayload(const QString &sheet, int r1, int c1, int r2, int c2) const;

private:
    void updateAcceptEnabled();

    SheetTablesIndex::TableEntry m_existing;
    int m_rowCount = 0;
    bool m_deleteRequested = false;
    QLineEdit *m_name = nullptr;
    QLabel *m_range = nullptr;
    QCheckBox *m_headers = nullptr;
    QCheckBox *m_totals = nullptr;
    QCheckBox *m_autoFilter = nullptr;
    QCheckBox *m_rowStripes = nullptr;
    QPushButton *m_ok = nullptr;
    QPushButton *m_delete = nullptr;
};
