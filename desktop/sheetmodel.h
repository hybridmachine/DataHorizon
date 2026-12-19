// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"
#include "sheetstyles.h"
#include "sheettables.h"
#include "datavalidation.h"
#include <QAbstractTableModel>
#include <QCache>
#include <QSet>
#include <QRect>

/**
 * @brief Virtualized, bounded-tile `QAbstractTableModel` backing the spreadsheet grid.
 * @ingroup desktop_grid
 *
 * Fetches sparse cell tiles (`14 MiB` tile budget + `2 MiB` full-source budget) over
 * @ref RestClient using cached reads and generation-based in-place tile refresh.
 * Never opens SQLite directly, supports list projections (mapping view rows to source
 * rows without permuting stored cells), and exposes @ref SheetStyles and
 * @ref SheetTablesIndex cues to delegates.
 */
class SheetModel : public QAbstractTableModel {
    Q_OBJECT
public:
    /// Custom item data roles exposed to delegates and tests.
    enum {
        CellRole = Qt::UserRole + 1,          ///< Raw cell JSON payload from `/range`.
        EffectiveStyleRole = Qt::UserRole + 2 ///< Merged `column -> row -> cell` effective style JSON.
    };
    explicit SheetModel(RestClient *client, QObject *parent = nullptr, int rows = 1048576, int cols = 16384);
    int rowCount(const QModelIndex &parent = {}) const override;
    int columnCount(const QModelIndex &parent = {}) const override;
    QVariant data(const QModelIndex &index, int role = Qt::DisplayRole) const override;
    QVariant headerData(int section, Qt::Orientation orientation, int role) const override;
    Qt::ItemFlags flags(const QModelIndex &index) const override;
    bool setData(const QModelIndex &index, const QVariant &value, int role) override;
    /// Binds the model to a workbook handle, sheet ID, state token, and read-only flag, resetting caches.
    void bind(const QString &workbook, const QString &sheet, const QString &state, bool readonly);
    /// Toggles busy state while a managed mutation is in flight.
    void setBusy(bool value);
    /// Applies a sorted/filtered list projection of 0-based source row indices (an empty list projects zero rows; bind() clears projection).
    void setProjection(const QList<int> &rows);
    /// Returns `true` while a list projection is active.
    bool projected() const { return m_projected; }
    /// Translates a 0-based view row index to its 0-based source row index (or `-1` if projected and out of range).
    int sourceRow(int row) const { return m_projected ? m_projection.value(row, -1) : row; }
    /// Translates a 0-based source row index into its 0-based view row index (or `-1` if hidden by projection).
    int viewRow(int row) const { return m_projected ? int(m_projection.indexOf(row)) : row; }
    /// Returns the cached cell JSON object for @p index (empty if unloaded or blank).
    QJsonObject cell(const QModelIndex &index) const;
    /// One-based source rectangle of the fixed array owning this cell, including offscreen anchors.
    QRect fixedArray(const QModelIndex &index) const;
    static QString fixedArrayAddress(const QRect &bounds);
    /// Returns the authoritative cascaded effective style JSON for @p index (`column -> row -> cell`).
    QJsonObject effectiveStyle(const QModelIndex &index) const;
    /// Returns the display effective style JSON for painting (falls back to retained tiles while revalidating).
    QJsonObject displayEffectiveStyle(const QModelIndex &index) const;
    /// Returns `true` if the tile containing @p index has been loaded from the service.
    bool loaded(const QModelIndex &index) const;
    /// Returns `true` if either an authoritative or retained display tile is available for @p index.
    bool hasDisplayTile(const QModelIndex &index) const;
    /// Sets a display-only optimistic preview for an in-flight plain-value cell edit.
    void setPendingDisplay(int sourceRowOneBased, int colOneBased, const QString &display, bool forceText = false);
    /// Discards previews from the failed operation, retaining earlier commits until refresh.
    void clearPendingDisplay();
    /// Returns `true` if the full untruncated cell source for @p index is available for editing.
    bool sourceReady(const QModelIndex &index) const;
    /// Requests the complete cell source for @p index if only a bounded display preview was loaded.
    void ensureSource(const QModelIndex &index) const;
    SheetValidationsIndex validations;
    QString workbook() const { return m_workbook; }
    QString sheet() const { return m_sheet; }
    QString state() const { return m_state; }
    /// Returns current tile/source cache counts and byte charges for telemetry and contract tests.
    QJsonObject cacheMetrics() const {
        return {{"tiles",int(m_cache.size())},{"tile_charge_bytes",int(m_cache.totalCost())},
                {"tile_budget_bytes",int(m_cache.maxCost())},{"source_charge_bytes",int(m_sources.totalCost())},
                {"source_budget_bytes",int(m_sources.maxCost())},{"pending_tiles",int(m_loading.size())},
                {"queued_calculation_tiles",0},{"active_viewport_calculation",false}};
    }
    /// Converts a 1-based column number into Excel column letters (e.g. `1 -> "A"`, `27 -> "AA"`).
    static QString columnName(int oneBased);
    /// Records hidden row/column indicators used by headers and paste guards.
    void setHiddenSections(const QSet<int> &rows,const QSet<int> &columns);
    /// Updates the sheet's Excel tables and AutoFilter metadata for rendering cues.
    void setSheetTables(const QJsonArray &tables, const QJsonObject &autoFilter);
    /// Returns the active @ref SheetTablesIndex for the bound sheet.
    const SheetTablesIndex &sheetTablesIndex() const { return m_tablesIndex; }
    /// Records currently visible viewport cell rectangles for priority refresh and eviction.
    void setVisibleRanges(const QList<QRect> &ranges);
    /// Enables or pauses background tile refreshes.
    void setBackgroundEnabled(bool enabled);
    /// Suspends tile fetching (e.g. while switching away to the relational workbench).
    void setSuspended(bool suspended);
    /// Returns `true` if any visible tile still contains pending calculation cells.
    bool hasPendingVisibleTiles() const;
    /// Refreshes visible tiles whose cached calculation generation lags @p serverGeneration.
    void refreshPendingVisibleTiles(quint64 serverGeneration, bool force = false);
signals:
    /// Emitted when an in-cell edit commits a new input to be routed through `MainWindow::submit()`.
    void editRequested(int row, int col, QString source, QString kind);
    /// Emitted when a tile fetch or source fetch encounters a recoverable service issue.
    void issue(QString message);
    /// Emitted when the service reports a newer workbook state than the model's bound state.
    void externalChange();
    /// Emitted whenever the model binds to a workbook/sheet/state, toggles projection, or suspends/resumes.
    void bindingChanged();
    /// Emitted whenever a tile fetch or in-place refresh completes.
    void tileLoaded();
    /// Emitted when a loaded visible tile contains cells with pending background calculations.
    void pendingTilesObserved();
private:
    struct Tile {
        QHash<int, QJsonObject> cells;
        QList<QRect> fixedArrays;
        SheetStyles tileStyles;
        quint64 calcGeneration = 0;
        bool hasPending = false;
    };
    struct PendingDisplay {
        QString display;
        QString submittedState;
        bool numeric = false;
    };
    const Tile *displayTile(int tileRow, int tileCol) const;
    QJsonObject displayCell(const QModelIndex &index) const;
    void fetch(int tileRow, int tileCol, bool isRefresh = false) const;
    void drainStaleRefresh() const;
    void evictOffscreenStaleTiles(quint64 serverGeneration);
    static quint64 tileKey(int tileRow, int tileCol);
    RestClient *m_client;
    QString m_workbook, m_sheet, m_state;
    bool m_readonly = true, m_busy = false;
    bool m_suspended = false;
    bool m_backgroundEnabled = true;
    int m_generation = 0;
    quint64 m_serverGeneration = 0;
    quint64 m_completedGeneration = 0;
    bool m_refreshWhileDisabled = false;
    int m_rows, m_cols;
    bool m_projected = false;
    QList<int> m_projection;
    QSet<int> m_hiddenRows, m_hiddenColumns;
    SheetTablesIndex m_tablesIndex;
    QSet<quint64> m_visibleTiles;
    mutable QCache<quint64, Tile> m_cache{14*1024*1024};
    mutable QHash<quint64, Tile> m_retained;
    QHash<quint64, PendingDisplay> m_pendingDisplay;
    mutable QCache<quint64, QString> m_sources{2*1024*1024};
    mutable QSet<quint64> m_sourceLoading;
    mutable QSet<quint64> m_loading;
    mutable QSet<quint64> m_staleRefresh;
};
