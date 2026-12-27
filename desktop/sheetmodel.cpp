// SPDX-License-Identifier: GPL-3.0-only
#include "sheetmodel.h"
#include "cellpaint.h"
#include <QBrush>
#include <QFont>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTimer>
#include <QPointer>
#include <cmath>

static QString conditionalDescription(const QJsonObject &cell) {
    QStringList parts;
    const auto visuals=cell.value("conditional_visuals").toObject();
    const auto bar=visuals["data_bar"].toObject(), icon=visuals["icon"].toObject();
    if (!bar.isEmpty()) parts << QObject::tr("Data bar %1%").arg(qRound(100*(bar["end"].toDouble()-bar["zero"].toDouble())));
    if (!icon.isEmpty()) parts << QObject::tr("%1 icon %2").arg(icon["set"].toString()).arg(icon["index"].toInt()+1);
    const auto status=cell.value("conditional_format").toObject();
    if (!status.isEmpty()) parts << (status["status"]=="pending" ? QObject::tr("Calculating conditional formatting")
        : QObject::tr("Conditional formatting unavailable (%1)").arg(status["reason"].toString()));
    return parts.join(". ");
}

SheetModel::SheetModel(RestClient *client, QObject *parent, int rows, int cols)
    : QAbstractTableModel(parent), m_client(client), m_rows(rows), m_cols(cols) {
    setObjectName("sheetModel");
    if (m_client) {
        connect(m_client, &RestClient::configured, this, [this] {
            ++m_generation;
            m_serverGeneration = 0;
            m_completedGeneration = 0;
            m_refreshWhileDisabled = false;
            m_loading.clear();
            m_staleRefresh.clear();
            m_sourceLoading.clear();
            m_retained.clear();
            m_pendingDisplay.clear();
        });
    }
}

int SheetModel::rowCount(const QModelIndex &parent) const { return parent.isValid() ? 0 : m_projected ? int(m_projection.size()) : m_rows; }
int SheetModel::columnCount(const QModelIndex &parent) const { return parent.isValid() ? 0 : m_cols; }
quint64 SheetModel::tileKey(int row, int col) { return (quint64(row) << 32) | quint32(col); }

QString SheetModel::columnName(int col) {
    QString name;
    while (col) { name.prepend(QChar('A' + (col - 1) % 26)); col = (col - 1) / 26; }
    return name;
}

QVariant SheetModel::headerData(int section, Qt::Orientation orientation, int role) const {
    if (role != Qt::DisplayRole) return {};
    const auto &hidden=orientation==Qt::Horizontal?m_hiddenColumns:m_hiddenRows;
    auto source=[&](int value){return orientation==Qt::Horizontal?value:sourceRow(value);};
    QString label=orientation==Qt::Horizontal?columnName(section+1):QString::number(sourceRow(section)+1);
    if(section>0 && hidden.contains(source(section-1))) label.prepend("⋯ ");
    if(section+1<(orientation==Qt::Horizontal?columnCount():rowCount()) && hidden.contains(source(section+1))) label.append(" ⋯");
    return label;
}

void SheetModel::setHiddenSections(const QSet<int> &rows,const QSet<int> &columns) {
    m_hiddenRows=rows; m_hiddenColumns=columns;
    if(rowCount()) emit headerDataChanged(Qt::Vertical,0,rowCount()-1);
    if(columnCount()) emit headerDataChanged(Qt::Horizontal,0,columnCount()-1);
}

void SheetModel::setSheetTables(const QJsonArray &tables, const QJsonObject &autoFilter) {
    int minR = INT_MAX, minC = INT_MAX, maxR = -1, maxC = -1;
    auto expand = [&](int r1, int c1, int r2, int c2) {
        if (r1 < 1 || c1 < 1 || r2 < r1 || c2 < c1) return;
        minR = qMin(minR, r1 - 1);
        minC = qMin(minC, c1 - 1);
        maxR = qMax(maxR, r2 - 1);
        maxC = qMax(maxC, c2 - 1);
    };
    auto collectBounds = [&]() {
        for (const auto &t : m_tablesIndex.tables()) expand(t.r1, t.c1, t.r2, t.c2);
        if (m_tablesIndex.hasAutoFilter()) {
            const auto &af = m_tablesIndex.autoFilter();
            expand(af.r1, af.c1, af.r2, af.c2);
        }
    };
    collectBounds();
    m_tablesIndex.setData(tables, autoFilter);
    collectBounds();
    if (rowCount() > 0 && columnCount() > 0 && maxR >= minR && maxC >= minC) {
        const int rLo = qBound(0, minR, rowCount() - 1);
        const int cLo = qBound(0, minC, columnCount() - 1);
        const int rHi = qBound(rLo, maxR, rowCount() - 1);
        const int cHi = qBound(cLo, maxC, columnCount() - 1);
        emit dataChanged(index(rLo, cLo), index(rHi, cHi));
    }
}

bool SheetModel::loaded(const QModelIndex &index) const {
    return index.isValid() && m_cache.contains(tileKey(index.row()/32, index.column()/16));
}

bool SheetModel::hasDisplayTile(const QModelIndex &index) const {
    if (!index.isValid()) return false;
    const quint64 key = tileKey(index.row()/32, index.column()/16);
    return m_cache.contains(key) || m_retained.contains(key);
}

const SheetModel::Tile *SheetModel::displayTile(int tileRow, int tileCol) const {
    const quint64 key = tileKey(tileRow, tileCol);
    if (const auto *tile = m_cache.object(key)) return tile;
    fetch(tileRow, tileCol);
    const auto it = m_retained.constFind(key);
    return it != m_retained.constEnd() ? &(*it) : nullptr;
}

QJsonObject SheetModel::displayCell(const QModelIndex &index) const {
    if (!index.isValid()) return {};
    const int row = index.row();
    const auto *tile = displayTile(row/32, index.column()/16);
    if (!tile) return {};
    auto item = tile->cells.value((row%32)*16 + index.column()%16);
    if (item["source_omitted"].toBool() && m_cache.contains(tileKey(row/32, index.column()/16))) {
        if (auto *source = m_sources.object(tileKey(sourceRow(row)+1, index.column()+1))) item["source"] = *source;
    }
    return item;
}

void SheetModel::setPendingDisplay(int sourceRowOneBased, int colOneBased, const QString &display, bool forceText) {
    if (sourceRowOneBased < 1 || colOneBased < 1) return;
    bool numeric = false;
    if (!forceText) {
        const QString trimmed = display.trimmed();
        if (!trimmed.isEmpty()) {
            bool ok = false;
            const double val = trimmed.toDouble(&ok);
            numeric = ok && std::isfinite(val);
        }
    }
    const quint64 key = tileKey(sourceRowOneBased, colOneBased);
    m_pendingDisplay.insert(key, PendingDisplay{display, m_state, numeric});
    const int vRow = viewRow(sourceRowOneBased - 1);
    const int col = colOneBased - 1;
    if (vRow >= 0 && vRow < rowCount() && col >= 0 && col < columnCount()) {
        const QModelIndex idx = index(vRow, col);
        emit dataChanged(idx, idx, {Qt::DisplayRole, Qt::TextAlignmentRole});
    }
}

void SheetModel::clearPendingDisplay() {
    // A rejection only rolls back previews submitted against the current state.
    // Earlier commits still need their display until the new range arrives.
    QList<quint64> cleared;
    for (auto it = m_pendingDisplay.begin(); it != m_pendingDisplay.end(); ) {
        if (it->submittedState == m_state) {
            cleared.append(it.key());
            it = m_pendingDisplay.erase(it);
        } else {
            ++it;
        }
    }
    for (quint64 key : cleared) {
        const int vRow = viewRow(int(key >> 32) - 1);
        const int col = int(quint32(key)) - 1;
        if (vRow >= 0 && vRow < rowCount() && col >= 0 && col < columnCount()) {
            const QModelIndex idx = index(vRow, col);
            emit dataChanged(idx, idx, {Qt::DisplayRole, Qt::TextAlignmentRole});
        }
    }
}

QJsonObject SheetModel::cell(const QModelIndex &index) const {
    if (!index.isValid()) return {};
    const int row = index.row();
    auto *tile = m_cache.object(tileKey(row/32, index.column()/16));
    if (!tile) { fetch(row/32, index.column()/16); return {}; }
    auto item=tile->cells.value((row%32)*16 + index.column()%16);
    if (item["source_omitted"].toBool()) {
        if (auto *source=m_sources.object(tileKey(sourceRow(row)+1,index.column()+1))) item["source"]=*source;
    }
    return item;
}

QRect SheetModel::fixedArray(const QModelIndex &index) const {
    if (!index.isValid()) return {};
    const auto *tile = m_cache.object(tileKey(index.row()/32, index.column()/16));
    if (!tile || tile->fixedArrays.isEmpty()) return {};
    const QPoint point(index.column()+1, sourceRow(index.row())+1);
    for (const QRect &bounds : tile->fixedArrays)
        if (bounds.contains(point)) return bounds;
    return {};
}

QString SheetModel::fixedArrayAddress(const QRect &bounds) {
    if (!bounds.isValid()) return {};
    const auto first = columnName(bounds.left()) + QString::number(bounds.top());
    if (bounds.size() == QSize(1,1)) return first;
    return first + ":" + columnName(bounds.right()) + QString::number(bounds.bottom());
}

static QString arrayDescription(const SheetModel *model, const QModelIndex &index) {
    const auto bounds = model->fixedArray(index);
    if (!bounds.isValid()) return {};
    const auto range = SheetModel::fixedArrayAddress(bounds);
    if (bounds.topLeft() == QPoint(index.column()+1, model->sourceRow(index.row())+1))
        return QObject::tr("Fixed array %1. Formula anchor. Use Edit → Select fixed array to change the formula.").arg(range);
    return QObject::tr("Fixed array %1. Result from %2. Edit the whole array.")
        .arg(range, SheetModel::columnName(bounds.left()) + QString::number(bounds.top()));
}

static QJsonObject styleFromTile(const SheetModel *model, const QJsonObject &item, const SheetStyles &tileStyles, int row, int col) {
    if (item.contains(QStringLiteral("effective_style"))) {
        return item.value(QStringLiteral("effective_style")).toObject();
    }
    const auto cellStyle = item.value(QStringLiteral("style")).toObject();
    if (tileStyles.isEmpty()) return cellStyle;
    const int srcRow = model->sourceRow(row);
    if (srcRow < 0) return cellStyle;
    return tileStyles.effectiveStyle(srcRow + 1, col + 1, cellStyle);
}

QJsonObject SheetModel::effectiveStyle(const QModelIndex &index) const {
    if (!index.isValid()) return {};
    const int row = index.row();
    const auto *tile = m_cache.object(tileKey(row/32, index.column()/16));
    if (!tile) { fetch(row/32, index.column()/16); return {}; }
    return styleFromTile(this, tile->cells.value((row%32)*16 + index.column()%16), tile->tileStyles, row, index.column());
}

QJsonObject SheetModel::displayEffectiveStyle(const QModelIndex &index) const {
    if (!index.isValid()) return {};
    const int row = index.row();
    const auto *tile = displayTile(row/32, index.column()/16);
    if (!tile) return {};
    return styleFromTile(this, tile->cells.value((row%32)*16 + index.column()%16), tile->tileStyles, row, index.column());
}

bool SheetModel::sourceReady(const QModelIndex &index) const {
    if (!loaded(index)) return false;
    return !cell(index)["source_omitted"].toBool() || m_sources.contains(tileKey(sourceRow(index.row())+1,index.column()+1));
}

void SheetModel::ensureSource(const QModelIndex &index) const {
    if(m_suspended)return;
    if (!loaded(index) || sourceReady(index)) return;
    const int row=sourceRow(index.row())+1, col=index.column()+1, generation=m_generation;
    const auto key=tileKey(row,col);
    if (m_sourceLoading.contains(key) || m_sourceLoading.size()>=4) return;
    m_sourceLoading.insert(key);
    QPointer<SheetModel> self=const_cast<SheetModel *>(this);
    m_client->request("/v1/workbooks/"+m_workbook+"/range",{{"sheet",m_sheet},{"r1",row},{"r2",row},{"c1",col},{"c2",col}},
        [self,generation,key,index](QJsonObject result,QString error){
            if (!self || generation!=self->m_generation) return;
            self->m_sourceLoading.remove(key);
            if (!error.isEmpty()) { emit self->issue(error); return; }
            if (result["state"].toString()!=self->m_state) { emit self->externalChange(); return; }
            const auto cells=result["cells"].toArray();
            const auto item=cells.isEmpty()?QJsonObject{}:cells.first().toObject();
            if (cells.size()!=1 || !item["source"].isString() || item["row"].toInt()!=int(key>>32)
                || item["col"].toInt()!=int(quint32(key)) || result["sheet"].toString()!=self->m_sheet) {
                emit self->issue("Incomplete cell source reply; editing remains disabled."); return;
            }
            const auto source=cells.first().toObject()["source"].toString();
            self->m_sources.insert(key,new QString(source),int(source.size()*sizeof(QChar)+128));
            emit self->dataChanged(index,index,{Qt::EditRole});
            emit self->tileLoaded();
        });
}

QVariant SheetModel::data(const QModelIndex &index, int role) const {
    if (!index.isValid()) return {};
    if (role == EffectiveStyleRole) return QVariant::fromValue(displayEffectiveStyle(index));
    if (role == Qt::EditRole) {
        auto item = cell(index);
        if (!sourceReady(index)) { ensureSource(index); return {}; }
        return item.value("source").toString();
    }
    if (role == Qt::AccessibleTextRole || role == Qt::AccessibleDescriptionRole) {
        auto item = cell(index);
        const auto address=columnName(index.column()+1)+QString::number(sourceRow(index.row())+1);
        if(!loaded(index)) return tr("%1: Loading cell").arg(address);
        QString base;
        if(item["calculation"]=="pending") base = tr("%1: Calculating stored formula; input retained").arg(address);
        else if(item["kind"]=="error") base = tr("%1: Error value %2").arg(address,item["source"].toString());
        else if(item.contains("error")) base = tr("%1: %2. %3. Input retained").arg(address,item["display"].toString().left(256),item["error"].toString().left(512));
        else {
            const auto display=item["display"].toString();
            base = tr("%1: %2%3").arg(address,display.isEmpty()?tr("Blank"):display.left(256),display.size()>256?tr(" (value shortened)"):QString());
        }
        const auto owner = arrayDescription(this, index);
        if (!owner.isEmpty()) base += ". " + owner;
        const QJsonObject hl = item.value(QStringLiteral("hyperlink")).toObject();
        if (item.contains(QStringLiteral("hyperlink")) && !hl.isEmpty()) {
            const QString hlTip = hl.value(QStringLiteral("tooltip")).toString();
            const QString hlTarget = hl.value(QStringLiteral("target")).toString();
            if (!hlTip.isEmpty() && hlTip != hlTarget) {
                base += tr(". Link: %1 (%2)").arg(hlTip, hlTarget);
            } else if (!hlTarget.isEmpty()) {
                base += tr(". Link: %1").arg(hlTarget);
            }
        }
        const QJsonObject cm = item.value(QStringLiteral("comment")).toObject();
        if (item.contains(QStringLiteral("comment")) && !cm.isEmpty()) {
            QString author = cm.value(QStringLiteral("author")).toString();
            QString preview = cm.value(QStringLiteral("preview")).toString();
            int entryCount = cm.value(QStringLiteral("entry_count")).toInt(0);
            if (entryCount <= 0 && cm.contains(QStringLiteral("entries"))) {
                const QJsonArray entries = cm.value(QStringLiteral("entries")).toArray();
                entryCount = int(entries.size());
                if (!entries.isEmpty()) {
                    const QJsonObject first = entries.first().toObject();
                    author = first.value(QStringLiteral("author")).toString();
                    preview = first.value(QStringLiteral("text")).toString().left(128);
                }
            }
            QString cDesc = cm.value(QStringLiteral("resolved")).toBool(false) ? tr("Resolved comment") : tr("Comment");
            if (!author.isEmpty()) cDesc += tr(" by %1").arg(author);
            if (!preview.isEmpty()) cDesc += tr(": %1").arg(preview);
            if (entryCount > 1) {
                const int replies = entryCount - 1;
                cDesc += replies == 1 ? tr(" (+1 reply)") : tr(" (+%1 replies)").arg(replies);
            }
            base += QStringLiteral(". ") + cDesc;
        }
        const auto validation = validations.description(sourceRow(index.row())+1,index.column()+1);
        if (!validation.isEmpty()) base += ". " + validation;
        const auto description=conditionalDescription(item);
        if(!description.isEmpty()) base += ". " + description;
        return base;
    }
    const int srcRow = sourceRow(index.row());
    const auto pendingIt = (!m_pendingDisplay.isEmpty() && srcRow >= 0)
        ? m_pendingDisplay.constFind(tileKey(srcRow + 1, index.column() + 1))
        : m_pendingDisplay.constEnd();
    auto item = displayCell(index);
    auto style = displayEffectiveStyle(index);
    switch (role) {
    case CellRole: item["row"]=srcRow+1; item["col"]=index.column()+1; return QVariant::fromValue(item);
    case Qt::DisplayRole:
        if (pendingIt != m_pendingDisplay.constEnd()) return pendingIt->display;
        return hasDisplayTile(index) ? item.value("display").toString() : QString();
    case Qt::ToolTipRole: {
        QStringList parts;
        const auto owner = arrayDescription(this, index);
        if (!owner.isEmpty()) parts.append(owner);
        const auto description=conditionalDescription(item);
        if(!description.isEmpty()) parts.append(description);
        const bool specialNotice = (item["kind"]=="unmaintained" || item["kind"]=="error"
                                    || item["calculation"]=="pending" || item.contains("error"));
        if (item["kind"]=="unmaintained") {
            parts.append(tr("References in this formula were not maintained through a structural edit. Re-enter the formula."));
        } else if (item["kind"]=="error") {
            parts.append(tr("Error value %1").arg(item.value("source").toString()));
        } else if (item["calculation"]=="pending") {
            parts.append(tr("Calculating stored formula in background…"));
        } else if (item.contains("error")) {
            parts.append(item.value("error").toString());
        }

        const QJsonObject hl = item.value(QStringLiteral("hyperlink")).toObject();
        if (item.contains(QStringLiteral("hyperlink")) && !hl.isEmpty()) {
            const QString hlTip = hl.value(QStringLiteral("tooltip")).toString();
            const QString hlTarget = hl.value(QStringLiteral("target")).toString();
            if (!hlTip.isEmpty() && hlTip != hlTarget) {
                parts.append(tr("%1 (%2)").arg(hlTip, hlTarget));
            } else if (!hlTarget.isEmpty()) {
                parts.append(tr("Link: %1").arg(hlTarget));
            }
        }

        const QJsonObject cm = item.value(QStringLiteral("comment")).toObject();
        if (item.contains(QStringLiteral("comment")) && !cm.isEmpty()) {
            QString author = cm.value(QStringLiteral("author")).toString();
            QString preview = cm.value(QStringLiteral("preview")).toString();
            int entryCount = cm.value(QStringLiteral("entry_count")).toInt(0);
            if (entryCount <= 0 && cm.contains(QStringLiteral("entries"))) {
                const QJsonArray entries = cm.value(QStringLiteral("entries")).toArray();
                entryCount = int(entries.size());
                if (!entries.isEmpty()) {
                    const QJsonObject first = entries.first().toObject();
                    author = first.value(QStringLiteral("author")).toString();
                    preview = first.value(QStringLiteral("text")).toString().left(128);
                }
            }
            QString commentLine = author.isEmpty() ? preview : tr("%1: %2").arg(author, preview);
            if (entryCount > 1) {
                const int replies = entryCount - 1;
                commentLine += replies == 1 ? tr(" (+1 reply)") : tr(" (+%1 replies)").arg(replies);
            }
            if (cm.value(QStringLiteral("resolved")).toBool(false)) {
                commentLine += tr(" (resolved)");
            }
            if (!commentLine.isEmpty()) parts.append(commentLine);
        }

        const auto validation = validations.description(sourceRow(index.row())+1,index.column()+1);
        if (!validation.isEmpty()) parts.append(validation);
        QString tip;
        if (parts.isEmpty() && !specialNotice) {
            tip = item.value("source").toString();
        } else {
            tip = parts.join(QLatin1Char('\n'));
        }
        if (tip.contains(QLatin1Char('<'))) {
            return QStringLiteral("<qt><span style=\"white-space:pre-wrap;\">%1</span></qt>")
                .arg(tip.left(4096).toHtmlEscaped());
        }
        return tip;
    }
    case Qt::FontRole:
        return CellPaint::buildCellFont(QFont(), style, false);
    case Qt::BackgroundRole:
        if (style.contains("background") && !style.contains("fill")) return QBrush(QColor(style.value("background").toString()));
        break;
    case Qt::ForegroundRole:
        if (item.contains("error")) return QBrush(QColor("#b3261e"));
        if (style.contains("text_color")) return QBrush(QColor(style["text_color"].toString()));
        break;
    case Qt::TextAlignmentRole: {
        const auto align = style.value("align").toString();
        const auto valign = style.value("valign").toString();
        Qt::Alignment horizontal = Qt::AlignLeft;
        if (align == "center" || align == "center_across") horizontal = Qt::AlignHCenter;
        else if (align == "right" || (align.isEmpty() && (pendingIt != m_pendingDisplay.constEnd() ? pendingIt->numeric : item.value("value").isDouble()))) horizontal = Qt::AlignRight;
        else if (align == "justify" && style.value("wrap").toBool()) horizontal = Qt::AlignJustify;
        Qt::Alignment vertical = Qt::AlignVCenter;
        if (valign == "top") vertical = Qt::AlignTop;
        else if (valign == "bottom") vertical = Qt::AlignBottom;
        return int(horizontal | vertical);
    }
    default: break;
    }
    return {};
}

Qt::ItemFlags SheetModel::flags(const QModelIndex &index) const {
    if (!index.isValid()) return Qt::NoItemFlags;
    auto result = Qt::ItemIsEnabled | Qt::ItemIsSelectable;
    if (!m_readonly && !m_busy && sourceReady(index) && !fixedArray(index).isValid()) result |= Qt::ItemIsEditable;
    return result;
}

bool SheetModel::setData(const QModelIndex &index, const QVariant &value, int role) {
    if (role != Qt::EditRole || !(flags(index) & Qt::ItemIsEditable)) return false;
    const auto original=cell(index); const auto source=value.toString();
    const auto inputKind=original["input_kind"].toString("auto");
    // Re-entering an unmaintained formula, even unchanged, stores it as an ordinary input again.
    const auto kind=inputKind!="unmaintained" && (source==original["source"].toString() || QStringList{"text","date","time","datetime"}.contains(inputKind))?inputKind:QString("auto");
    emit editRequested(sourceRow(index.row())+1, index.column()+1, source,kind);
    return true;
}

void SheetModel::bind(const QString &workbook, const QString &sheet, const QString &state, bool readonly) {
    m_backgroundEnabled = !m_suspended;
    m_serverGeneration = 0;
    m_completedGeneration = 0;
    m_refreshWhileDisabled = false;
    const bool sameSheet = !m_projected && !workbook.isEmpty() && !sheet.isEmpty()
                           && workbook == m_workbook && sheet == m_sheet;
    if (sameSheet) {
        QHash<quint64, Tile> nextRetained;
        auto retainKey = [&](quint64 key) {
            if (nextRetained.size() >= 64) return;
            if (const auto *cached = m_cache.object(key)) {
                nextRetained.insert(key, *cached);
            } else {
                const auto it = m_retained.constFind(key);
                if (it != m_retained.constEnd()) nextRetained.insert(key, *it);
            }
        };
        if (!m_visibleTiles.isEmpty()) {
            for (quint64 key : m_visibleTiles) retainKey(key);
        } else {
            for (quint64 key : m_cache.keys()) retainKey(key);
            for (auto it = m_retained.cbegin(); it != m_retained.cend(); ++it) retainKey(it.key());
        }
        m_retained = std::move(nextRetained);
        ++m_generation;
        m_cache.clear(); m_loading.clear(); m_staleRefresh.clear();
        m_sources.clear(); m_sourceLoading.clear();
        m_state = state; m_readonly = readonly;
        for (quint64 key : m_visibleTiles) {
            fetch(int(key >> 32), int(quint32(key)), true);
        }
        emit bindingChanged();
        return;
    }
    beginResetModel();
    ++m_generation; m_cache.clear(); m_retained.clear(); m_pendingDisplay.clear();
    m_loading.clear(); m_staleRefresh.clear();
    m_sources.clear(); m_sourceLoading.clear();
    m_visibleTiles.clear();
    m_tablesIndex.clear();
    validations = {};
    m_projected = false; m_projection.clear();
    m_workbook = workbook; m_sheet = sheet; m_state = state; m_readonly = readonly;
    endResetModel();
    emit bindingChanged();
}

void SheetModel::setBusy(bool value) { m_busy = value; }

void SheetModel::setSuspended(bool suspended){
    if(m_suspended==suspended)return;
    m_suspended=suspended;
    m_backgroundEnabled = !suspended;
    m_serverGeneration = 0;
    m_completedGeneration = 0;
    m_refreshWhileDisabled = false;
    beginResetModel();
    ++m_generation; m_cache.clear(); m_retained.clear(); m_pendingDisplay.clear();
    m_loading.clear(); m_staleRefresh.clear();
    m_sources.clear(); m_sourceLoading.clear();
    m_visibleTiles.clear();
    endResetModel();
    emit bindingChanged();
}

void SheetModel::setProjection(const QList<int> &rows) {
    m_serverGeneration = 0;
    m_completedGeneration = 0;
    m_refreshWhileDisabled = false;
    beginResetModel();
    ++m_generation; m_cache.clear(); m_retained.clear(); m_pendingDisplay.clear();
    m_loading.clear(); m_staleRefresh.clear();
    m_sources.clear(); m_sourceLoading.clear();
    m_visibleTiles.clear();
    m_projected = true; m_projection = rows;
    endResetModel();
    emit bindingChanged();
}

void SheetModel::drainStaleRefresh() const {
    if (!m_backgroundEnabled || m_suspended || m_workbook.isEmpty()) return;
    while (m_loading.size() < 4 && !m_staleRefresh.isEmpty()) {
        quint64 nextKey = 0;
        bool found = false;
        for (auto it = m_staleRefresh.begin(); it != m_staleRefresh.end(); ) {
            const quint64 candidate = *it;
            if (!m_visibleTiles.isEmpty() && !m_visibleTiles.contains(candidate)) {
                it = m_staleRefresh.erase(it);
                continue;
            }
            if (m_loading.contains(candidate)) {
                ++it;
                continue;
            }
            nextKey = candidate;
            m_staleRefresh.erase(it);
            found = true;
            break;
        }
        if (!found) break;
        fetch(int(nextKey >> 32), int(quint32(nextKey)), true);
    }
}

void SheetModel::evictOffscreenStaleTiles(quint64 serverGeneration) {
    if (m_visibleTiles.isEmpty()) return;
    const auto keys = m_cache.keys();
    for (quint64 key : keys) {
        if (m_visibleTiles.contains(key)) continue;
        if (const auto *tile = m_cache.object(key)) {
            if (tile->hasPending || (serverGeneration > 0 && tile->calcGeneration < serverGeneration)) {
                m_cache.remove(key);
            }
        }
    }
}

void SheetModel::fetch(int tileRow, int tileCol, bool isRefresh) const {
    auto key = tileKey(tileRow, tileCol);
    if (m_suspended || m_workbook.isEmpty() || !m_client) return;
    if (m_loading.contains(key)) {
        if (isRefresh) m_staleRefresh.insert(key);
        return;
    }
    if (m_loading.size() >= 4) {
        if (isRefresh) m_staleRefresh.insert(key);
        return;
    }
    m_staleRefresh.remove(key);
    m_loading.insert(key);
    QPointer<SheetModel> self = const_cast<SheetModel *>(this);
    const int generation = m_generation;
    const QString workbook = m_workbook;
    const QString sheet = m_sheet;
    const QString state = m_state;
    const quint64 clientGeneration = m_client->generation();
    QTimer::singleShot(0, self, [self, key, tileRow, tileCol, generation, workbook, sheet, state, clientGeneration, isRefresh] {
        if (!self || generation != self->m_generation || workbook != self->m_workbook || sheet != self->m_sheet
            || !self->m_client || clientGeneration != self->m_client->generation()) {
            if (self && generation == self->m_generation) {
                self->m_loading.remove(key);
                self->m_staleRefresh.remove(key);
                self->drainStaleRefresh();
            }
            return;
        }
        QJsonObject body{{"sheet", self->m_sheet}, {"r1", tileRow*32+1}, {"c1", tileCol*16+1},
                         {"r2", qMin(tileRow*32+32, 1048576)}, {"c2", qMin(tileCol*16+16, 16384)}, {"preview",true},{"calculation","cached"}};
        if (self->m_projected) {
            QJsonArray rows;
            for (int row=tileRow*32; row<qMin(tileRow*32+32, int(self->m_projection.size())); ++row) rows.append(self->m_projection[row]+1);
            if (rows.isEmpty()) {
                self->m_loading.remove(key);
                self->m_staleRefresh.remove(key);
                self->drainStaleRefresh();
                return;
            }
            body["rows"] = rows;
        }
        self->m_client->request("/v1/workbooks/" + self->m_workbook + "/range", body,
            [self, generation, key, tileRow, tileCol, workbook, sheet, state, clientGeneration, isRefresh](QJsonObject result, QString error) {
            if (!self) return;
            if (generation != self->m_generation || workbook != self->m_workbook || sheet != self->m_sheet
                || !self->m_client || clientGeneration != self->m_client->generation()) {
                if (generation == self->m_generation) {
                    self->m_loading.remove(key);
                    self->m_staleRefresh.remove(key);
                    self->drainStaleRefresh();
                }
                return;
            }
            self->m_loading.remove(key);
            if (!error.isEmpty()) {
                self->m_staleRefresh.remove(key);
                emit self->issue(error);
                self->drainStaleRefresh();
                return;
            }
            if (result.value("state").toString() != state || result.value("state").toString() != self->m_state) {
                self->m_staleRefresh.remove(key);
                emit self->externalChange();
                return;
            }
            const quint64 previousCalcGeneration = self->m_cache.contains(key) ? self->m_cache.object(key)->calcGeneration : 0;
            auto *tile = new Tile;
            tile->calcGeneration = result.value("calculation_generation").toVariant().toULongLong();
            for (const auto &value : result.value("fixed_arrays").toArray()) {
                const auto box = value.toArray();
                if (box.size() != 4) continue;
                const QRect bounds(QPoint(box[1].toInt(), box[0].toInt()), QPoint(box[3].toInt(), box[2].toInt()));
                if (bounds.isValid() && bounds.left() >= 1 && bounds.top() >= 1
                    && bounds.right() <= 16384 && bounds.bottom() <= 1048576)
                    tile->fixedArrays.append(bounds);
            }
            if (result.contains(QStringLiteral("sheet_styles"))) {
                tile->tileStyles.loadFromJson(result.value(QStringLiteral("sheet_styles")).toObject());
            }
            for (const auto &value : result.value("cells").toArray()) {
                auto cell = value.toObject();
                const int sourceRow = cell.value("row").toInt()-1;
                const int row = self->m_projected ? int(self->m_projection.indexOf(sourceRow)) : sourceRow;
                if (row < 0) continue;
                if (cell.value("calculation").toString() == QLatin1String("pending") ||
                    cell.value("conditional_format").toObject()["status"]=="pending") tile->hasPending = true;
                tile->cells.insert((row%32)*16 + (cell.value("col").toInt()-1)%16, cell);
            }
            const bool hasPending = tile->hasPending;
            const quint64 tileCalcGeneration = tile->calcGeneration;
            // Bound both tile count and estimated memory, including JSON overhead.
            // Charge at least 1/16 of the tile budget so QCache enforces both
            // bounds using its LRU order. Arbitrary key removal can repeatedly
            // evict another visible tile and prevent a viewport from settling.
            const auto cost = qMax(14*1024*1024/16, int(QJsonDocument(result).toJson(QJsonDocument::Compact).size()*3));
            self->m_retained.remove(key);
            if (!self->m_pendingDisplay.isEmpty()) {
                const int rMin = tileRow*32 + 1, rMax = tileRow*32 + 32;
                const int cMin = tileCol*16 + 1, cMax = tileCol*16 + 16;
                for (auto it = self->m_pendingDisplay.begin(); it != self->m_pendingDisplay.end(); ) {
                    const int pr = int(it.key() >> 32), pc = int(quint32(it.key()));
                    if (it->submittedState != self->m_state && pr >= rMin && pr <= rMax && pc >= cMin && pc <= cMax) {
                        it = self->m_pendingDisplay.erase(it);
                    } else {
                        ++it;
                    }
                }
            }
            self->m_cache.insert(key, tile, cost);
            if (self->m_projected) {
                if (self->rowCount()) emit self->dataChanged(self->index(0, tileCol*16), self->index(self->rowCount()-1, qMin(tileCol*16+15, self->m_cols-1)));
            } else {
                emit self->dataChanged(self->index(tileRow*32, tileCol*16), self->index(qMin(tileRow*32+31, self->m_rows-1), qMin(tileCol*16+15, self->m_cols-1)));
            }
            emit self->tileLoaded();
            if (hasPending) emit self->pendingTilesObserved();
            // If this tile landed with an older calculation generation than the
            // server has already reported, queue one catch-up refresh (bounded
            // so a server returning a non-advancing generation cannot loop).
            const bool visible = self->m_visibleTiles.isEmpty() || self->m_visibleTiles.contains(key);
            if (visible && self->m_backgroundEnabled && tileCalcGeneration < self->m_serverGeneration
                && (!isRefresh || tileCalcGeneration > previousCalcGeneration)
                && (hasPending || self->m_completedGeneration >= self->m_serverGeneration)) {
                self->m_staleRefresh.insert(key);
            }
            self->drainStaleRefresh();
        });
    });
}

void SheetModel::setVisibleRanges(const QList<QRect> &ranges) {
    if (rowCount() <= 0 || columnCount() <= 0) {
        m_visibleTiles.clear();
        return;
    }
    QSet<quint64> keys;
    for(const auto &range:ranges) {
        for(int row=qMax(0,range.top())/32;row<=qMin(rowCount()-1,range.bottom())/32 && keys.size()<64;++row)
            for(int col=qMax(0,range.left())/16;col<=qMin(columnCount()-1,range.right())/16 && keys.size()<64;++col)keys.insert(tileKey(row,col));
    }
    m_visibleTiles = keys;
    if (hasPendingVisibleTiles()) emit pendingTilesObserved();
}

void SheetModel::setBackgroundEnabled(bool enabled) {
    const bool wasEnabled = m_backgroundEnabled;
    m_backgroundEnabled = enabled && !m_suspended;
    if (!wasEnabled && m_backgroundEnabled) {
        const bool catchUp = m_refreshWhileDisabled;
        m_refreshWhileDisabled = false;
        if (catchUp && m_serverGeneration > 0) {
            refreshPendingVisibleTiles(m_serverGeneration, m_completedGeneration >= m_serverGeneration);
        }
        drainStaleRefresh();
        if (hasPendingVisibleTiles()) emit pendingTilesObserved();
    }
}

bool SheetModel::hasPendingVisibleTiles() const {
    if (!m_visibleTiles.isEmpty()) {
        for (quint64 key : m_visibleTiles) {
            if (const auto *tile = m_cache.object(key)) {
                if (tile->hasPending) return true;
            }
        }
        return false;
    }
    const auto keys = m_cache.keys();
    for (quint64 key : keys) {
        if (const auto *tile = m_cache.object(key)) {
            if (tile->hasPending) return true;
        }
    }
    return false;
}

void SheetModel::refreshPendingVisibleTiles(quint64 serverGeneration, bool force) {
    if (serverGeneration > m_serverGeneration) m_serverGeneration = serverGeneration;
    if (force && serverGeneration > m_completedGeneration) m_completedGeneration = serverGeneration;
    if (m_suspended || m_workbook.isEmpty()) return;
    if (!m_backgroundEnabled) {
        m_refreshWhileDisabled = true;
        return;
    }
    evictOffscreenStaleTiles(serverGeneration);
    auto maybeRefresh = [this, serverGeneration, force](quint64 key) {
        const auto *tile = m_cache.object(key);
        if (!tile) {
            if (force && m_loading.contains(key)) m_staleRefresh.insert(key);
            return;
        }
        const bool generationAdvanced = serverGeneration > tile->calcGeneration;
        if ((tile->hasPending && (force || generationAdvanced)) || (generationAdvanced && force)) {
            fetch(int(key >> 32), int(quint32(key)), true);
        }
    };
    if (!m_visibleTiles.isEmpty()) {
        for (quint64 key : m_visibleTiles) maybeRefresh(key);
        return;
    }
    const auto keys = m_cache.keys();
    for (quint64 key : keys) maybeRefresh(key);
}
