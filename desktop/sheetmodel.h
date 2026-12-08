// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"
#include "sheetstyles.h"
#include "sheettables.h"
#include <QAbstractTableModel>
#include <QCache>
#include <QSet>
#include <QRect>

class SheetModel : public QAbstractTableModel {
    Q_OBJECT
public:
    enum { CellRole=Qt::UserRole+1, EffectiveStyleRole=Qt::UserRole+2 };
    explicit SheetModel(RestClient *client, QObject *parent = nullptr, int rows = 1048576, int cols = 16384);
    int rowCount(const QModelIndex &parent = {}) const override;
    int columnCount(const QModelIndex &parent = {}) const override;
    QVariant data(const QModelIndex &index, int role = Qt::DisplayRole) const override;
    QVariant headerData(int section, Qt::Orientation orientation, int role) const override;
    Qt::ItemFlags flags(const QModelIndex &index) const override;
    bool setData(const QModelIndex &index, const QVariant &value, int role) override;
    void bind(const QString &workbook, const QString &sheet, const QString &state, bool readonly);
    void setBusy(bool value);
    void setProjection(const QList<int> &rows);
    bool projected() const { return m_projected; }
    int sourceRow(int row) const { return m_projected ? m_projection.value(row, -1) : row; }
    int viewRow(int row) const { return m_projected ? int(m_projection.indexOf(row)) : row; }
    QJsonObject cell(const QModelIndex &index) const;
    QJsonObject effectiveStyle(const QModelIndex &index) const;
    bool loaded(const QModelIndex &index) const;
    bool sourceReady(const QModelIndex &index) const;
    void ensureSource(const QModelIndex &index) const;
    QString workbook() const { return m_workbook; }
    QString sheet() const { return m_sheet; }
    QString state() const { return m_state; }
    QJsonObject cacheMetrics() const {
        return {{"tiles",int(m_cache.size())},{"tile_charge_bytes",int(m_cache.totalCost())},
                {"tile_budget_bytes",int(m_cache.maxCost())},{"source_charge_bytes",int(m_sources.totalCost())},
                {"source_budget_bytes",int(m_sources.maxCost())},{"pending_tiles",int(m_loading.size())},
                {"queued_calculation_tiles",0},{"active_viewport_calculation",false}};
    }
    static QString columnName(int oneBased);
    void setHiddenSections(const QSet<int> &rows,const QSet<int> &columns);
    void setSheetTables(const QJsonArray &tables, const QJsonObject &autoFilter);
    const SheetTablesIndex &sheetTablesIndex() const { return m_tablesIndex; }
    void setVisibleRanges(const QList<QRect> &ranges);
    void setBackgroundEnabled(bool enabled);
    void setSuspended(bool suspended);
    bool hasPendingVisibleTiles() const;
    void refreshPendingVisibleTiles(quint64 serverGeneration, bool force = false);
signals:
    void editRequested(int row, int col, QString source, QString kind);
    void issue(QString message);
    void externalChange();
    void tileLoaded();
    void pendingTilesObserved();
private:
    struct Tile {
        QHash<int, QJsonObject> cells;
        SheetStyles tileStyles;
        quint64 calcGeneration = 0;
        bool hasPending = false;
    };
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
    mutable QCache<quint64, QString> m_sources{2*1024*1024};
    mutable QSet<quint64> m_sourceLoading;
    mutable QSet<quint64> m_loading;
    mutable QSet<quint64> m_staleRefresh;
};
