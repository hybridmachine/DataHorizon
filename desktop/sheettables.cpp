// SPDX-License-Identifier: GPL-3.0-only
#include "sheettables.h"
#include "namemanager.h"

#include <QDialogButtonBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QVBoxLayout>

void SheetTablesIndex::clear() {
    m_tables.clear();
    m_autoFilter = {};
}

void SheetTablesIndex::setData(const QJsonArray &tables, const QJsonObject &autoFilter) {
    m_tables.clear();
    m_tables.reserve(tables.size());
    for (const auto &value : tables) {
        const QJsonObject obj = value.toObject();
        TableEntry entry;
        entry.id = obj.value(QStringLiteral("id")).toString();
        entry.name = obj.value(QStringLiteral("name")).toString();
        entry.r1 = obj.value(QStringLiteral("r1")).toInt();
        entry.c1 = obj.value(QStringLiteral("c1")).toInt();
        entry.r2 = obj.value(QStringLiteral("r2")).toInt();
        entry.c2 = obj.value(QStringLiteral("c2")).toInt();
        entry.headerRow = obj.value(QStringLiteral("header_row")).toBool(true);
        entry.totalsRow = obj.value(QStringLiteral("totals_row")).toBool(false);
        entry.autoFilter = obj.value(QStringLiteral("auto_filter")).toBool(true);
        entry.columns = obj.value(QStringLiteral("columns")).toArray();
        entry.filters = obj.value(QStringLiteral("filters")).toArray();
        for (const auto &f : entry.filters) {
            const int col = f.toObject().value(QStringLiteral("col")).toInt();
            if (col >= entry.c1 && col <= entry.c2) entry.filteredCols.insert(col);
        }
        const QJsonObject style = obj.value(QStringLiteral("style")).toObject();
        entry.styleName = style.value(QStringLiteral("name")).toString();
        entry.showRowStripes = style.isEmpty() ? true : style.value(QStringLiteral("show_row_stripes")).toBool(true);
        entry.showColumnStripes = style.value(QStringLiteral("show_column_stripes")).toBool(false);
        entry.showFirstColumn = style.value(QStringLiteral("show_first_column")).toBool(false);
        entry.showLastColumn = style.value(QStringLiteral("show_last_column")).toBool(false);
        if (entry.isValid()) {
            m_tables.append(entry);
        }
    }

    m_autoFilter = {};
    if (!autoFilter.isEmpty()) {
        const int r1 = autoFilter.value(QStringLiteral("r1")).toInt();
        const int c1 = autoFilter.value(QStringLiteral("c1")).toInt();
        const int r2 = autoFilter.value(QStringLiteral("r2")).toInt();
        const int c2 = autoFilter.value(QStringLiteral("c2")).toInt();
        if (r1 >= 1 && r2 >= r1 && c1 >= 1 && c2 >= c1) {
            m_autoFilter.active = true;
            m_autoFilter.r1 = r1;
            m_autoFilter.c1 = c1;
            m_autoFilter.r2 = r2;
            m_autoFilter.c2 = c2;
            m_autoFilter.filters = autoFilter.value(QStringLiteral("filters")).toArray();
            for (const auto &f : m_autoFilter.filters) {
                const int col = f.toObject().value(QStringLiteral("col")).toInt();
                if (col >= c1 && col <= c2) m_autoFilter.filteredCols.insert(col);
            }
        }
    }
}

SheetTablesIndex::TableEntry SheetTablesIndex::tableAt(int row1, int col1) const {
    for (const auto &entry : m_tables) {
        if (entry.contains(row1, col1)) return entry;
    }
    return {};
}

bool SheetTablesIndex::overlapsAnyTable(int r1, int c1, int r2, int c2) const {
    for (const auto &entry : m_tables) {
        if (r1 <= entry.r2 && entry.r1 <= r2 && c1 <= entry.c2 && entry.c1 <= c2) return true;
    }
    return false;
}

SheetTablesIndex::CellCue SheetTablesIndex::cellCue(int row1, int col1) const {
    CellCue cue;
    if (row1 < 1 || col1 < 1) return cue;

    for (const auto &entry : m_tables) {
        if (!entry.contains(row1, col1)) continue;
        cue.inTable = true;
        cue.topEdge = (row1 == entry.r1);
        cue.bottomEdge = (row1 == entry.r2);
        cue.leftEdge = (col1 == entry.c1);
        cue.rightEdge = (col1 == entry.c2);
        if (entry.headerRow && row1 == entry.r1) {
            cue.isHeader = true;
            if (entry.autoFilter) {
                cue.hasFilterChevron = true;
                cue.hasActiveFilter = entry.filteredCols.contains(col1);
            }
        } else if (entry.totalsRow && row1 == entry.r2) {
            cue.isTotals = true;
        } else {
            const int dataStart = entry.r1 + (entry.headerRow ? 1 : 0);
            if (entry.showRowStripes && ((row1 - dataStart) % 2 == 1)) {
                cue.isStripedRow = true;
            }
            if (entry.showColumnStripes && ((col1 - entry.c1) % 2 == 1)) {
                cue.isStripedCol = true;
            }
        }
        return cue;
    }

    if (m_autoFilter.active && row1 == m_autoFilter.r1 && col1 >= m_autoFilter.c1 && col1 <= m_autoFilter.c2) {
        cue.hasFilterChevron = true;
        cue.hasActiveFilter = m_autoFilter.filteredCols.contains(col1);
    }
    return cue;
}

QString SheetTablesIndex::nextDefaultTableName(const QSet<QString> &extraUsed) const {
    QSet<QString> used = extraUsed;
    for (const auto &entry : m_tables) used.insert(entry.name.toLower());
    for (int n = 1; n <= 512; ++n) {
        const QString cand = QStringLiteral("Table%1").arg(n);
        if (!used.contains(cand.toLower())) return cand;
    }
    return QStringLiteral("Table1");
}

TableDialog::TableDialog(const QString &rangeText,
                         const SheetTablesIndex::TableEntry &existing,
                         const QString &suggestedName,
                         QWidget *parent,
                         int rowCount)
    : QDialog(parent), m_existing(existing), m_rowCount(rowCount) {
    const bool editing = m_existing.isValid();
    setObjectName(QStringLiteral("tableDialog"));
    setWindowTitle(editing ? tr("Edit Table") : tr("Insert Table"));
    setModal(true);
    resize(380, 260);

    auto *layout = new QVBoxLayout(this);
    auto *hint = new QLabel(
        editing ? tr("Update table name and options. Renaming rewrites structured references across the workbook.")
                : tr("Format the selected range as an Excel-compatible table usable in structured references (e.g. Table1[Column])."),
        this);
    hint->setWordWrap(true);
    layout->addWidget(hint);

    auto *form = new QFormLayout;
    layout->addLayout(form);

    m_range = new QLabel(rangeText, this);
    m_range->setObjectName(QStringLiteral("tableRangeLabel"));
    form->addRow(tr("Range"), m_range);

    m_name = new QLineEdit(editing ? m_existing.name : suggestedName, this);
    m_name->setObjectName(QStringLiteral("tableNameEdit"));
    m_name->setAccessibleName(tr("Table name"));
    m_name->setMaxLength(255);
    form->addRow(tr("Table name"), m_name);

    m_headers = new QCheckBox(tr("My table has headers"), this);
    m_headers->setObjectName(QStringLiteral("tableHeaderCheck"));
    m_headers->setChecked(editing ? m_existing.headerRow : true);
    layout->addWidget(m_headers);

    m_totals = new QCheckBox(tr("Totals row"), this);
    m_totals->setObjectName(QStringLiteral("tableTotalsCheck"));
    m_totals->setChecked(editing ? m_existing.totalsRow : false);
    layout->addWidget(m_totals);

    m_autoFilter = new QCheckBox(tr("Filter buttons (AutoFilter)"), this);
    m_autoFilter->setObjectName(QStringLiteral("tableAutoFilterCheck"));
    m_autoFilter->setChecked(editing ? m_existing.autoFilter : true);
    layout->addWidget(m_autoFilter);

    m_rowStripes = new QCheckBox(tr("Banded rows"), this);
    m_rowStripes->setObjectName(QStringLiteral("tableRowStripesCheck"));
    m_rowStripes->setChecked(editing ? m_existing.showRowStripes : true);
    layout->addWidget(m_rowStripes);

    auto *bottom = new QHBoxLayout;
    layout->addLayout(bottom);
    if (editing) {
        m_delete = new QPushButton(tr("Remove Table"), this);
        m_delete->setObjectName(QStringLiteral("tableDeleteButton"));
        connect(m_delete, &QPushButton::clicked, this, [this] {
            m_deleteRequested = true;
            accept();
        });
        bottom->addWidget(m_delete);
    }
    bottom->addStretch(1);

    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, this);
    m_ok = buttons->button(QDialogButtonBox::Ok);
    if (m_ok) {
        m_ok->setObjectName(QStringLiteral("tableSaveButton"));
        m_ok->setText(editing ? tr("Save Table") : tr("Create Table"));
    }
    connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
    connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
    bottom->addWidget(buttons);

    connect(m_name, &QLineEdit::textChanged, this, &TableDialog::updateAcceptEnabled);
    connect(m_headers, &QCheckBox::toggled, this, &TableDialog::updateAcceptEnabled);
    connect(m_totals, &QCheckBox::toggled, this, &TableDialog::updateAcceptEnabled);
    plainLabels(*this);
    updateAcceptEnabled();
}

void TableDialog::setUse(const QString &text) {
    auto *use = new QLabel(text, this);
    use->setObjectName(QStringLiteral("tableUsedBy"));
    use->setTextFormat(Qt::PlainText);
    use->setWordWrap(true);
    static_cast<QVBoxLayout *>(layout())->insertWidget(2, use);
}

QString TableDialog::tableName() const { return m_name->text().trimmed(); }
bool TableDialog::hasHeaders() const { return m_headers->isChecked(); }
bool TableDialog::hasTotals() const { return m_totals->isChecked(); }
bool TableDialog::hasAutoFilter() const { return m_autoFilter->isChecked(); }
bool TableDialog::showRowStripes() const { return m_rowStripes->isChecked(); }

void TableDialog::updateAcceptEnabled() {
    const int minRows = (hasHeaders() ? 1 : 0) + (hasTotals() ? 1 : 0);
    const bool rowsOk = (m_rowCount <= 0) || (m_rowCount >= minRows);
    if (m_ok) m_ok->setEnabled(!tableName().isEmpty() && rowsOk);
}

QJsonObject TableDialog::savePayload(const QString &sheet, int r1, int c1, int r2, int c2) const {
    QJsonObject payload{
        {"action", "sheet_table_save"},
        {"sheet", sheet},
        {"name", tableName()},
        {"r1", m_existing.isValid() ? m_existing.r1 : r1},
        {"c1", m_existing.isValid() ? m_existing.c1 : c1},
        {"r2", m_existing.isValid() ? m_existing.r2 : r2},
        {"c2", m_existing.isValid() ? m_existing.c2 : c2},
        {"header_row", hasHeaders()},
        {"totals_row", hasTotals()},
        {"auto_filter", hasAutoFilter()},
        {"style", QJsonObject{
            {"name", m_existing.styleName.isEmpty() ? QStringLiteral("TableStyleMedium2") : m_existing.styleName},
            {"show_first_column", m_existing.showFirstColumn},
            {"show_last_column", m_existing.showLastColumn},
            {"show_row_stripes", showRowStripes()},
            {"show_column_stripes", m_existing.showColumnStripes},
        }},
    };
    if (m_existing.isValid()) {
        payload["table_id"] = m_existing.id;
        payload["columns"] = m_existing.columns;
        payload["filters"] = m_existing.filters;
        payload["label"] = QStringLiteral("Update table");
    } else {
        payload["label"] = QStringLiteral("Insert table");
    }
    return payload;
}
