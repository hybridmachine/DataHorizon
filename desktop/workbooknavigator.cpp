// SPDX-License-Identifier: GPL-3.0-only

#include "workbooknavigator.h"
#include "uiicons.h"
#include "uitheme.h"

#include <QAbstractItemView>
#include <QAction>
#include <QBrush>
#include <QChar>
#include <QColor>
#include <QEvent>
#include <QFont>
#include <QFrame>
#include <QHBoxLayout>
#include <QJsonObject>
#include <QJsonValue>
#include <QKeyEvent>
#include <QLabel>
#include <QList>
#include <QMenu>
#include <QPoint>
#include <QScopeGuard>
#include <QSignalBlocker>
#include <QSize>
#include <QSizePolicy>
#include <QStringList>
#include <QStyle>
#include <QToolButton>
#include <QTreeWidget>
#include <QTreeWidgetItem>
#include <QVBoxLayout>

namespace {

enum ItemDataRole {
    KindRole = Qt::UserRole + 1,
    IdRole = Qt::UserRole + 2,
    StateKeyRole = Qt::UserRole + 3,
};

QString formatForeignKey(const QJsonValue &fkVal)
{
    if (fkVal.isString()) {
        return fkVal.toString().trimmed();
    }
    if (fkVal.isObject()) {
        const QJsonObject fkObj = fkVal.toObject();
        const QString targetTable = fkObj.value(QStringLiteral("table")).toString().trimmed();
        const QString targetCol = fkObj.value(QStringLiteral("column")).toString().trimmed();
        if (!targetTable.isEmpty() && !targetCol.isEmpty()) {
            return QStringLiteral("%1.%2").arg(targetTable, targetCol);
        }
        return targetTable;
    }
    return {};
}

QString formatColumnLabel(const QJsonObject &colObj)
{
    const QString name = colObj.value(QStringLiteral("name")).toString().trimmed();
    const QString type = colObj.value(QStringLiteral("type")).toString().trimmed();
    const bool isPk = colObj.value(QStringLiteral("primary_key")).toBool(false);
    const QString fk = formatForeignKey(colObj.value(QStringLiteral("foreign_key")));

    QStringList details;
    if (!type.isEmpty()) {
        details.append(type);
    }
    if (isPk) {
        details.append(QStringLiteral("PK"));
    }
    if (!fk.isEmpty()) {
        details.append(QStringLiteral("FK -> %1").arg(fk));
    }

    if (details.isEmpty()) {
        return name;
    }
    const QString emDash(QChar(0x2014));
    return QStringLiteral("%1 %2 %3").arg(name, emDash, details.join(QLatin1Char(' ')));
}

QString extractEntryName(const QJsonValue &value)
{
    if (value.isString()) {
        return value.toString().trimmed();
    }
    if (value.isObject()) {
        return value.toObject().value(QStringLiteral("name")).toString().trimmed();
    }
    return {};
}

QFont makeSubtleFont(const QFont &base, qreal scale, bool bold)
{
    QFont f = base;
    f.setBold(bold);
    if (f.pointSizeF() > 0.0) {
        f.setPointSizeF(qMax(8.0, f.pointSizeF() * scale));
    } else if (f.pixelSize() > 0) {
        f.setPixelSize(qMax(10, qRound(static_cast<qreal>(f.pixelSize()) * scale)));
    }
    return f;
}

} // namespace

WorkbookNavigator::WorkbookNavigator(QWidget *parent)
    : QWidget(parent)
{
    setObjectName(QStringLiteral("workbookNavigator"));
    setAccessibleName(tr("Workbook navigator"));
    setAccessibleDescription(
        tr("Browse sheets, SQLite tables, saved queries, and Python modules in the open workbook"));
    setMinimumWidth(190);
    setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Expanding);

    const UiTheme::PaletteTokens &tokens = UiTheme::light();

    auto *rootLayout = new QVBoxLayout(this);
    rootLayout->setContentsMargins(0, 0, 0, 0);
    rootLayout->setSpacing(0);

    // Compact header bar ("Workbook" + quick actions + collapse button).
    m_header = new QWidget(this);
    m_header->setObjectName(QStringLiteral("workbookNavigatorHeader"));
    m_header->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    m_header->setStyleSheet(QStringLiteral(
        "QWidget#workbookNavigatorHeader {"
        "  background-color: #F8FAFC;"
        "  border-bottom: 1px solid #E2E8F0;"
        "}"
        "QLabel#workbookNavigatorTitle {"
        "  color: #0A3644;"
        "  font-weight: 700;"
        "  background: transparent;"
        "}"
        "QToolButton#workbookNavigatorAddSheetButton,"
        "QToolButton#workbookNavigatorNewViewButton,"
        "QToolButton#workbookNavigatorNewQueryButton {"
        "  background-color: transparent;"
        "  border: 1px solid transparent;"
        "  border-radius: 5px;"
        "  padding: 2px;"
        "}"
        "QToolButton#workbookNavigatorAddSheetButton:hover,"
        "QToolButton#workbookNavigatorNewViewButton:hover,"
        "QToolButton#workbookNavigatorNewQueryButton:hover {"
        "  background-color: #E2E8F0;"
        "  border-color: #CBD5E1;"
        "}"
        "QToolButton#workbookNavigatorAddSheetButton:focus,"
        "QToolButton#workbookNavigatorNewQueryButton:focus,"
        "QToolButton#workbookNavigatorNewViewButton:focus,"
        "QToolButton#workbookNavigatorCollapseButton:focus {"
        "  border: 1.5px solid #0D9488;"
        "}"));

    auto *headerLayout = new QHBoxLayout(m_header);
    headerLayout->setContentsMargins(10, 6, 6, 6);
    headerLayout->setSpacing(4);

    m_titleLabel = new QLabel(tr("Workbook"), m_header);
    m_titleLabel->setObjectName(QStringLiteral("workbookNavigatorTitle"));
    m_titleLabel->setAccessibleName(tr("Workbook"));
    headerLayout->addWidget(m_titleLabel, 1, Qt::AlignVCenter);

    m_addSheetButton = new QToolButton(m_header);
    m_addSheetButton->setObjectName(QStringLiteral("workbookNavigatorAddSheetButton"));
    m_addSheetButton->setIcon(UiIcons::icon(QStringLiteral("sheet")));
    m_addSheetButton->setIconSize(QSize(14, 14));
    m_addSheetButton->setFixedSize(24, 24);
    m_addSheetButton->setAutoRaise(true);
    m_addSheetButton->setCursor(Qt::PointingHandCursor);
    m_addSheetButton->setFocusPolicy(Qt::StrongFocus);
    m_addSheetButton->setToolTip(tr("Add sheet"));
    m_addSheetButton->setAccessibleName(tr("Add sheet"));
    connect(m_addSheetButton, &QToolButton::clicked, this, &WorkbookNavigator::addSheetRequested);
    headerLayout->addWidget(m_addSheetButton, 0, Qt::AlignVCenter);

    m_newQueryButton = new QToolButton(m_header);
    m_newQueryButton->setObjectName(QStringLiteral("workbookNavigatorNewQueryButton"));
    m_newQueryButton->setIcon(UiIcons::icon(QStringLiteral("sql")));
    m_newQueryButton->setIconSize(QSize(14, 14));
    m_newQueryButton->setFixedSize(24, 24);
    m_newQueryButton->setAutoRaise(true);
    m_newQueryButton->setCursor(Qt::PointingHandCursor);
    m_newQueryButton->setFocusPolicy(Qt::StrongFocus);
    m_newQueryButton->setToolTip(tr("New saved query"));
    m_newQueryButton->setAccessibleName(tr("New saved query"));
    connect(m_newQueryButton, &QToolButton::clicked, this, &WorkbookNavigator::newQueryRequested);
    headerLayout->addWidget(m_newQueryButton, 0, Qt::AlignVCenter);

    m_newViewButton = new QToolButton(m_header);
    m_newViewButton->setObjectName(QStringLiteral("workbookNavigatorNewViewButton"));
    m_newViewButton->setIcon(UiIcons::icon(QStringLiteral("eye")));
    m_newViewButton->setIconSize(QSize(14, 14));
    m_newViewButton->setFixedSize(24, 24);
    m_newViewButton->setAutoRaise(true);
    m_newViewButton->setCursor(Qt::PointingHandCursor);
    m_newViewButton->setFocusPolicy(Qt::StrongFocus);
    m_newViewButton->setToolTip(tr("New view: a live table made from sheets, tables and other views"));
    m_newViewButton->setAccessibleName(tr("New view"));
    connect(m_newViewButton, &QToolButton::clicked, this, &WorkbookNavigator::newViewRequested);
    headerLayout->addWidget(m_newViewButton, 0, Qt::AlignVCenter);

    m_collapseButton = new QToolButton(m_header);
    m_collapseButton->setObjectName(QStringLiteral("workbookNavigatorCollapseButton"));
    m_collapseButton->setText(QString(QChar(0x00AB)));
    m_collapseButton->setFixedSize(24, 24);
    m_collapseButton->setAutoRaise(true);
    m_collapseButton->setCursor(Qt::PointingHandCursor);
    m_collapseButton->setFocusPolicy(Qt::StrongFocus);
    m_collapseButton->setToolTip(tr("Collapse workbook navigator"));
    m_collapseButton->setAccessibleName(tr("Collapse workbook navigator"));
    connect(m_collapseButton, &QToolButton::clicked, this, &WorkbookNavigator::collapseRequested);
    headerLayout->addWidget(m_collapseButton, 0, Qt::AlignVCenter);

    rootLayout->addWidget(m_header, 0);

    // Main hierarchical object tree.
    m_tree = new QTreeWidget(this);
    m_tree->setObjectName(QStringLiteral("workbookNavigatorTree"));
    m_tree->setAccessibleName(tr("Workbook objects"));
    m_tree->setAccessibleDescription(
        tr("Navigate sheets, SQLite tables, saved queries, views, and Python modules"));
    m_tree->setColumnCount(1);
    m_tree->setHeaderHidden(true);
    m_tree->setFrameShape(QFrame::NoFrame);
    m_tree->setIndentation(14);
    m_tree->setRootIsDecorated(true);
    m_tree->setAnimated(true);
    m_tree->setUniformRowHeights(true);
    m_tree->setExpandsOnDoubleClick(true);
    m_tree->setSelectionMode(QAbstractItemView::SingleSelection);
    m_tree->setSelectionBehavior(QAbstractItemView::SelectRows);
    m_tree->setEditTriggers(QAbstractItemView::NoEditTriggers);
    m_tree->setHorizontalScrollMode(QAbstractItemView::ScrollPerPixel);
    m_tree->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
    m_tree->setTextElideMode(Qt::ElideRight);
    m_tree->setIconSize(QSize(16, 16));
    m_tree->setFocusPolicy(Qt::StrongFocus);
    m_tree->setContextMenuPolicy(Qt::CustomContextMenu);
    m_tree->installEventFilter(this);

    connect(m_tree, &QTreeWidget::itemClicked, this, &WorkbookNavigator::handleItemClicked);
    connect(m_tree, &QTreeWidget::itemActivated, this, &WorkbookNavigator::handleItemActivated);
    connect(m_tree, &QTreeWidget::customContextMenuRequested,
            this, &WorkbookNavigator::showContextMenu);

    rootLayout->addWidget(m_tree, 1);

    // Subtle footer note about direct SQLite interoperability.
    m_footerLabel = new QLabel(tr("Direct SQLite access: standard .dhwb file"), this);
    m_footerLabel->setObjectName(QStringLiteral("workbookNavigatorFooter"));
    m_footerLabel->setWordWrap(true);
    m_footerLabel->setFont(makeSubtleFont(font(), 0.88, false));
    m_footerLabel->setAccessibleName(
        tr("Storage note: Direct SQLite access: standard .dhwb file"));
    m_footerLabel->setStyleSheet(QStringLiteral(
        "QLabel#workbookNavigatorFooter {"
        "  background-color: #F8FAFC;"
        "  color: %1;"
        "  border-top: 1px solid #E2E8F0;"
        "  padding: 6px 10px;"
        "}")
                                     .arg(tokens.inkMuted.name()));
    rootLayout->addWidget(m_footerLabel, 0);
}

void WorkbookNavigator::setSnapshot(const Snapshot &snapshot)
{
    // Capture current expanded/collapsed states BEFORE rebuilding so ordinary
    // refreshes never collapse expanded table schemas or sections.
    captureExpansionState();

    m_snapshot = snapshot;

    m_rebuilding = true;
    const auto resetRebuilding = qScopeGuard([this]() { m_rebuilding = false; });
    const QSignalBlocker blocker(m_tree);

    m_tree->clear();

    const UiTheme::PaletteTokens &tokens = UiTheme::light();
    const QFont sectionFont = makeSubtleFont(m_tree->font(), 0.94, true);
    const QFont metadataFont = makeSubtleFont(m_tree->font(), 0.92, false);
    const QBrush sectionBrush(tokens.inkSecondary);
    const QBrush metadataBrush(tokens.inkSecondary);
    const QBrush approvedBrush(tokens.teal);
    const QBrush unapprovedBrush(QColor(0x92, 0x40, 0x0E));

    QString targetKind = snapshot.activeObjectKind.trimmed();
    QString targetId = snapshot.activeObjectId;
    if (targetKind.isEmpty() && !snapshot.activeSheetId.isEmpty()) {
        targetKind = QStringLiteral("sheet");
        targetId = snapshot.activeSheetId;
    } else if (targetKind == QLatin1String("sheet") && targetId.isEmpty()) {
        targetId = snapshot.activeSheetId;
    }

    QTreeWidgetItem *activeItem = nullptr;

    auto makeSection = [&](const QString &sectionId, const QString &title,
                           const QString &accessibleTitle) -> QTreeWidgetItem * {
        auto *section = new QTreeWidgetItem();
        section->setText(0, title);
        section->setFont(0, sectionFont);
        section->setForeground(0, sectionBrush);
        section->setFlags(Qt::ItemIsEnabled);
        section->setData(0, KindRole, QStringLiteral("section"));
        section->setData(0, IdRole, sectionId);
        section->setData(0, StateKeyRole, QStringLiteral("section:%1").arg(sectionId));
        section->setData(0, Qt::AccessibleTextRole, accessibleTitle);
        m_tree->addTopLevelItem(section);
        return section;
    };

    // 1. Sheets (N)
    QList<QJsonObject> validSheets;
    for (const QJsonValue &val : snapshot.sheets) {
        if (!val.isObject()) {
            continue;
        }
        const QJsonObject obj = val.toObject();
        if (!obj.value(QStringLiteral("id")).toString().isEmpty()
            || !obj.value(QStringLiteral("name")).toString().isEmpty()) {
            validSheets.append(obj);
        }
    }
    QTreeWidgetItem *sheetsSection = makeSection(
        QStringLiteral("sheets"),
        tr("Sheets (%1)").arg(validSheets.size()),
        tr("Sheets section, %1 items").arg(validSheets.size()));
    const QIcon sheetIcon = UiIcons::icon(QStringLiteral("sheet"));
    for (const QJsonObject &obj : validSheets) {
        QString id = obj.value(QStringLiteral("id")).toString();
        QString name = obj.value(QStringLiteral("name")).toString();
        if (name.isEmpty()) {
            name = id;
        }
        if (id.isEmpty()) {
            id = name;
        }
        const bool isHidden = obj.value(QStringLiteral("hidden")).toBool(false);
        auto *item = new QTreeWidgetItem();
        item->setText(0, isHidden ? tr("%1 (hidden)").arg(name) : name);
        item->setIcon(0, sheetIcon);
        item->setToolTip(0, isHidden
            ? tr("Hidden sheet: %1 (use Sheet ▸ Unhide sheet… to show)").arg(name)
            : tr("Sheet: %1").arg(name));
        if (isHidden) {
            QFont hiddenFont = item->font(0);
            hiddenFont.setItalic(true);
            item->setFont(0, hiddenFont);
            item->setForeground(0, metadataBrush);
            item->setFlags(Qt::ItemIsEnabled);
        } else {
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
        }
        item->setData(0, KindRole, isHidden ? QStringLiteral("hidden_sheet") : QStringLiteral("sheet"));
        item->setData(0, IdRole, id);
        item->setData(0, StateKeyRole, QStringLiteral("sheet:%1").arg(id));
        item->setData(0, Qt::AccessibleTextRole,
                      isHidden ? tr("Hidden sheet %1").arg(name) : tr("Sheet %1").arg(name));
        sheetsSection->addChild(item);

        if (!isHidden && targetKind == QLatin1String("sheet") && !targetId.isEmpty() && id == targetId) {
            activeItem = item;
        }
    }

    // 2. SQLite Tables (N)
    QList<QJsonObject> validTables;
    for (const QJsonValue &val : snapshot.tables) {
        if (!val.isObject()) {
            continue;
        }
        const QJsonObject obj = val.toObject();
        if (!obj.value(QStringLiteral("id")).toString().isEmpty()
            || !obj.value(QStringLiteral("name")).toString().isEmpty()) {
            validTables.append(obj);
        }
    }
    QTreeWidgetItem *tablesSection = makeSection(
        QStringLiteral("tables"),
        tr("SQLite Tables (%1)").arg(validTables.size()),
        tr("SQLite Tables section, %1 items").arg(validTables.size()));
    const QIcon tableIcon = UiIcons::icon(QStringLiteral("table"));
    for (const QJsonObject &obj : validTables) {
        QString id = obj.value(QStringLiteral("id")).toString();
        QString name = obj.value(QStringLiteral("name")).toString();
        if (name.isEmpty()) {
            name = id;
        }
        if (id.isEmpty()) {
            id = name;
        }
        const QJsonArray columns = obj.value(QStringLiteral("columns")).toArray();

        auto *tableItem = new QTreeWidgetItem();
        tableItem->setText(0, name);
        tableItem->setIcon(0, tableIcon);
        tableItem->setToolTip(0, tr("SQLite table: %1 (%2 columns)").arg(name).arg(columns.size()));
        tableItem->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
        tableItem->setData(0, KindRole, QStringLiteral("table"));
        tableItem->setData(0, IdRole, id);
        tableItem->setData(0, StateKeyRole, QStringLiteral("table:%1").arg(id));
        tableItem->setData(0, Qt::AccessibleTextRole,
                           tr("SQLite table %1, %2 columns").arg(name).arg(columns.size()));
        tablesSection->addChild(tableItem);

        for (const QJsonValue &colVal : columns) {
            if (!colVal.isObject()) {
                continue;
            }
            const QJsonObject colObj = colVal.toObject();
            const QString colLabel = formatColumnLabel(colObj);
            if (colLabel.isEmpty()) {
                continue;
            }
            auto *colItem = new QTreeWidgetItem();
            colItem->setText(0, colLabel);
            colItem->setFont(0, metadataFont);
            colItem->setForeground(0, metadataBrush);
            colItem->setToolTip(0, colLabel);
            colItem->setFlags(Qt::ItemIsEnabled);
            colItem->setData(0, KindRole, QStringLiteral("column"));
            colItem->setData(0, IdRole, colObj.value(QStringLiteral("name")).toString());
            colItem->setData(0, Qt::AccessibleTextRole, tr("Column %1").arg(colLabel));
            tableItem->addChild(colItem);
        }

        if (targetKind == QLatin1String("table") && !targetId.isEmpty() && id == targetId) {
            activeItem = tableItem;
        }
    }

    // 3. Saved Queries (N)
    QList<QJsonObject> validQueries;
    for (const QJsonValue &val : snapshot.queries) {
        if (!val.isObject()) {
            continue;
        }
        const QJsonObject obj = val.toObject();
        if (!obj.value(QStringLiteral("id")).toString().isEmpty()
            || !obj.value(QStringLiteral("name")).toString().isEmpty()) {
            validQueries.append(obj);
        }
    }
    QTreeWidgetItem *queriesSection = makeSection(
        QStringLiteral("queries"),
        tr("Saved Queries (%1)").arg(validQueries.size()),
        tr("Saved Queries section, %1 items").arg(validQueries.size()));
    const QIcon sqlIcon = UiIcons::icon(QStringLiteral("sql"));
    for (const QJsonObject &obj : validQueries) {
        QString id = obj.value(QStringLiteral("id")).toString();
        QString name = obj.value(QStringLiteral("name")).toString();
        if (name.isEmpty()) {
            name = id;
        }
        if (id.isEmpty()) {
            id = name;
        }
        auto *item = new QTreeWidgetItem();
        item->setText(0, name);
        item->setIcon(0, sqlIcon);
        item->setToolTip(0, tr("Saved query: %1").arg(name));
        item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
        item->setData(0, KindRole, QStringLiteral("query"));
        item->setData(0, IdRole, id);
        item->setData(0, StateKeyRole, QStringLiteral("query:%1").arg(id));
        item->setData(0, Qt::AccessibleTextRole, tr("Saved query %1").arg(name));
        queriesSection->addChild(item);

        if (targetKind == QLatin1String("query") && !targetId.isEmpty() && id == targetId) {
            activeItem = item;
        }
    }

    // Views (N), directly after the queries. The section appears with the first view.
    QTreeWidgetItem *viewsSection = nullptr;
    const auto used = [&snapshot](const QString &id) {
        const auto readers = snapshot.usedBy.value(id).toArray();
        return readers.isEmpty() ? QString()
            : readers.size() == 1 ? tr("Used by 1 view") : tr("Used by %1 views").arg(readers.size());
    };
    if (!snapshot.views.isEmpty()) {
        viewsSection = makeSection(QStringLiteral("views"), tr("Views (%1)").arg(snapshot.views.size()),
                                   tr("Views section, %1 items").arg(snapshot.views.size()));
        const QIcon viewIcon = UiIcons::icon(QStringLiteral("eye"));
        for (const QJsonValue &value : snapshot.views) {
            const auto view = value.toObject();
            const QString id = view.value(QStringLiteral("id")).toString();
            const QString name = view.value(QStringLiteral("name")).toString();
            const QString attention = view.value(QStringLiteral("attention")).toString();
            const QString use = used(id);
            auto *item = new QTreeWidgetItem();
            item->setText(0, attention.isEmpty() ? name : tr("%1 (needs attention)").arg(name));
            item->setIcon(0, viewIcon);
            item->setToolTip(0, !attention.isEmpty() ? attention
                : use.isEmpty() ? tr("View: %1").arg(name) : tr("View: %1. %2").arg(name, use));
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
            item->setData(0, KindRole, QStringLiteral("view"));
            item->setData(0, IdRole, id);
            item->setData(0, StateKeyRole, QStringLiteral("view:%1").arg(id));
            item->setData(0, Qt::AccessibleTextRole, attention.isEmpty()
                ? tr("View %1").arg(name) : tr("View %1, needs attention").arg(name));
            viewsSection->addChild(item);
            if (targetKind == QLatin1String("view") && id == targetId) {
                activeItem = item;
            }
        }
    }
    for (int i = 0; i < tablesSection->childCount(); ++i) {
        auto *table = tablesSection->child(i);
        const QString use = used(table->data(0, IdRole).toString());
        if (!use.isEmpty()) table->setToolTip(0, table->toolTip(0) + QStringLiteral(". ") + use);
    }

    // 4. Python Modules (N)
    QList<QJsonObject> validModules;
    for (const QJsonValue &val : snapshot.modules) {
        if (!val.isObject()) {
            continue;
        }
        const QJsonObject obj = val.toObject();
        if (!obj.value(QStringLiteral("name")).toString().isEmpty()) {
            validModules.append(obj);
        }
    }
    QTreeWidgetItem *modulesSection = makeSection(
        QStringLiteral("modules"),
        tr("Python Modules (%1)").arg(validModules.size()),
        tr("Python Modules section, %1 items").arg(validModules.size()));
    const QIcon pythonIcon = UiIcons::icon(QStringLiteral("python"));
    const QIcon rulesIcon = UiIcons::icon(QStringLiteral("rules"));
    const QIcon macroIcon = UiIcons::icon(QStringLiteral("run_macro"));
    const QString emDash(QChar(0x2014));

    for (const QJsonObject &obj : validModules) {
        const QString name = obj.value(QStringLiteral("name")).toString();
        if (name.isEmpty()) {
            continue;
        }
        const bool approved = obj.value(QStringLiteral("approved")).toBool(false);
        const QString approvalLabel = approved ? tr("Approved") : tr("Unapproved");
        const QJsonArray rules = obj.value(QStringLiteral("rules")).toArray();
        const QJsonArray macros = obj.value(QStringLiteral("macros")).toArray();

        auto *moduleItem = new QTreeWidgetItem();
        moduleItem->setText(0, QStringLiteral("%1 %2 %3").arg(name, emDash, approvalLabel));
        moduleItem->setIcon(0, pythonIcon);
        moduleItem->setForeground(0, approved ? approvedBrush : unapprovedBrush);
        moduleItem->setToolTip(
            0,
            tr("Python module: %1 (%2, %3 rules, %4 macros)")
                .arg(name, approvalLabel)
                .arg(rules.size())
                .arg(macros.size()));
        moduleItem->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
        moduleItem->setData(0, KindRole, QStringLiteral("module"));
        moduleItem->setData(0, IdRole, name);
        moduleItem->setData(0, StateKeyRole, QStringLiteral("module:%1").arg(name));
        moduleItem->setData(0, Qt::AccessibleTextRole,
                            tr("Python module %1, %2").arg(name, approvalLabel));
        modulesSection->addChild(moduleItem);

        for (const QJsonValue &ruleVal : rules) {
            const QString ruleName = extractEntryName(ruleVal);
            if (ruleName.isEmpty()) {
                continue;
            }
            auto *ruleItem = new QTreeWidgetItem();
            ruleItem->setText(0, ruleName);
            ruleItem->setIcon(0, rulesIcon);
            ruleItem->setFont(0, metadataFont);
            ruleItem->setForeground(0, metadataBrush);
            ruleItem->setToolTip(0, tr("Event rule: %1").arg(ruleName));
            ruleItem->setFlags(Qt::ItemIsEnabled);
            ruleItem->setData(0, KindRole, QStringLiteral("rule"));
            ruleItem->setData(0, IdRole, ruleName);
            ruleItem->setData(0, Qt::AccessibleTextRole, tr("Rule %1").arg(ruleName));
            moduleItem->addChild(ruleItem);
        }

        for (const QJsonValue &macroVal : macros) {
            const QString macroName = extractEntryName(macroVal);
            if (macroName.isEmpty()) {
                continue;
            }
            auto *macroItem = new QTreeWidgetItem();
            macroItem->setText(0, macroName);
            macroItem->setIcon(0, macroIcon);
            macroItem->setFont(0, metadataFont);
            macroItem->setForeground(0, metadataBrush);
            macroItem->setToolTip(0, tr("Macro: %1").arg(macroName));
            macroItem->setFlags(Qt::ItemIsEnabled);
            macroItem->setData(0, KindRole, QStringLiteral("macro"));
            macroItem->setData(0, IdRole, macroName);
            macroItem->setData(0, Qt::AccessibleTextRole, tr("Macro %1").arg(macroName));
            moduleItem->addChild(macroItem);
        }

        if (targetKind == QLatin1String("module") && !targetId.isEmpty() && name == targetId) {
            activeItem = moduleItem;
        }
    }

    // Restore expansion states AFTER attaching all items to the tree.
    restoreExpansionState(sheetsSection, true);
    restoreExpansionState(tablesSection, true);
    restoreExpansionState(queriesSection, true);
    if (viewsSection) restoreExpansionState(viewsSection, true);
    restoreExpansionState(modulesSection, true);

    if (activeItem != nullptr) {
        QFont activeFont = activeItem->font(0);
        activeFont.setBold(true);
        activeItem->setFont(0, activeFont);
        QTreeWidgetItem *parentSection = activeItem->parent();
        if (parentSection == nullptr || parentSection->isExpanded()) {
            m_tree->setCurrentItem(activeItem);
        }
    } else {
        m_tree->setCurrentItem(nullptr);
        m_tree->clearSelection();
    }
}

void WorkbookNavigator::clear()
{
    m_rebuilding = true;
    const auto resetRebuilding = qScopeGuard([this]() { m_rebuilding = false; });
    const QSignalBlocker blocker(m_tree);

    m_snapshot = Snapshot{};
    m_expandedState.clear();
    m_tree->clear();
}

void WorkbookNavigator::setQuickActionsEnabled(bool addSheetEnabled, bool newQueryEnabled, bool newViewEnabled)
{
    m_newViewEnabled = newViewEnabled;
    if (m_newViewButton) {
        m_newViewButton->setEnabled(newViewEnabled);
    }
    m_addSheetEnabled = addSheetEnabled;
    m_newQueryEnabled = newQueryEnabled;
    if (m_addSheetButton) {
        m_addSheetButton->setEnabled(addSheetEnabled);
    }
    if (m_newQueryButton) {
        m_newQueryButton->setEnabled(newQueryEnabled);
    }
}

bool WorkbookNavigator::hasRichObjects() const
{
    return m_snapshot.sheets.size() >= 2
        || !m_snapshot.tables.isEmpty()
        || !m_snapshot.queries.isEmpty()
        || !m_snapshot.views.isEmpty()
        || !m_snapshot.modules.isEmpty();
}

QSize WorkbookNavigator::sizeHint() const
{
    return QSize(236, 420);
}

bool WorkbookNavigator::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == m_tree && event != nullptr && event->type() == QEvent::KeyPress) {
        auto *keyEvent = static_cast<QKeyEvent *>(event);
        const Qt::KeyboardModifiers mods = keyEvent->modifiers();
        if ((keyEvent->key() == Qt::Key_Return || keyEvent->key() == Qt::Key_Enter)
            && (mods == Qt::NoModifier || mods == Qt::KeypadModifier)) {
            if (QTreeWidgetItem *current = m_tree->currentItem()) {
                const QString kind = current->data(0, KindRole).toString();
                if (kind == QLatin1String("section")) {
                    current->setExpanded(!current->isExpanded());
                    return true;
                }
                if (activateItem(current)) {
                    return true;
                }
            }
        }
    }
    return QWidget::eventFilter(watched, event);
}

void WorkbookNavigator::captureExpansionState()
{
    for (int i = 0; i < m_tree->topLevelItemCount(); ++i) {
        captureItemExpansion(m_tree->topLevelItem(i));
    }
}

void WorkbookNavigator::captureItemExpansion(const QTreeWidgetItem *item)
{
    if (!item) {
        return;
    }
    const QString key = item->data(0, StateKeyRole).toString();
    const bool expanded = item->isExpanded();
    // Childless items always report isExpanded() == false in QTreeView; only
    // record explicit expansion state for items that currently have children.
    if (!key.isEmpty() && item->childCount() > 0) {
        m_expandedState.insert(key, expanded);
    }
    // Only capture descendants while this item is expanded; collapsed ancestors
    // hide descendants from QTreeView's view-item list.
    if (expanded) {
        for (int i = 0; i < item->childCount(); ++i) {
            captureItemExpansion(item->child(i));
        }
    }
}

void WorkbookNavigator::restoreExpansionState(QTreeWidgetItem *item, bool defaultExpanded)
{
    if (!item) {
        return;
    }
    const QString key = item->data(0, StateKeyRole).toString();
    const bool targetExpanded =
        (!key.isEmpty() && m_expandedState.contains(key))
            ? m_expandedState.value(key)
            : defaultExpanded;

    // Expand parent temporarily while applying child expansion states so Qt's
    // QTreeView attaches child view items before setExpanded() runs on them.
    if (item->childCount() > 0) {
        item->setExpanded(true);
        for (int i = 0; i < item->childCount(); ++i) {
            restoreExpansionState(item->child(i), false);
        }
    }
    item->setExpanded(targetExpanded);
}

bool WorkbookNavigator::activateItem(QTreeWidgetItem *item)
{
    if (m_rebuilding || item == nullptr) {
        return false;
    }
    return emitActivation(item->data(0, KindRole).toString(),
                          item->data(0, IdRole).toString());
}

bool WorkbookNavigator::emitActivation(const QString &kind, const QString &id)
{
    if (m_rebuilding || id.isEmpty()) {
        return false;
    }
    if (kind == QLatin1String("sheet")) {
        emit sheetActivated(id);
        return true;
    }
    if (kind == QLatin1String("table")) {
        emit tableActivated(id);
        return true;
    }
    if (kind == QLatin1String("query")) {
        emit queryActivated(id);
        return true;
    }
    if (kind == QLatin1String("view")) {
        emit viewActivated(id);
        return true;
    }
    if (kind == QLatin1String("module")) {
        emit pythonModuleActivated(id);
        return true;
    }
    return false;
}

void WorkbookNavigator::handleItemClicked(QTreeWidgetItem *item, int /*column*/)
{
    if (m_rebuilding || item == nullptr) {
        return;
    }
    // On single-click activation styles, itemActivated immediately follows itemClicked.
    if (m_tree->style() != nullptr
        && m_tree->style()->styleHint(QStyle::SH_ItemView_ActivateItemOnSingleClick,
                                      nullptr, m_tree) != 0) {
        return;
    }
    activateItem(item);
}

void WorkbookNavigator::handleItemActivated(QTreeWidgetItem *item, int /*column*/)
{
    activateItem(item);
}

void WorkbookNavigator::showContextMenu(const QPoint &pos)
{
    QTreeWidgetItem *item = m_tree->itemAt(pos);
    QMenu menu(this);

    const QString kind = item ? item->data(0, KindRole).toString() : QString();
    const QString id = item ? item->data(0, IdRole).toString() : QString();

    if (kind == QLatin1String("sheet") || kind == QLatin1String("table")
        || kind == QLatin1String("query") || kind == QLatin1String("view") || kind == QLatin1String("module")) {
        QAction *openAction = menu.addAction(tr("Open %1").arg(item->text(0)));
        connect(openAction, &QAction::triggered, this, [this, kind, id]() {
            emitActivation(kind, id);
        });
        if (kind == QLatin1String("view")) {
            QAction *editAction = menu.addAction(tr("Edit view…"));
            connect(editAction, &QAction::triggered, this, [this, id]() { emit viewEditRequested(id); });
        }
        menu.addSeparator();
    }

    if (item == nullptr
        || kind == QLatin1String("sheet")
        || (kind == QLatin1String("section") && id == QLatin1String("sheets"))) {
        QAction *addSheetAction = menu.addAction(UiIcons::icon(QStringLiteral("sheet")),
                                                 tr("Add sheet"));
        addSheetAction->setEnabled(m_addSheetEnabled);
        connect(addSheetAction, &QAction::triggered,
                this, &WorkbookNavigator::addSheetRequested);
    }

    if (item == nullptr
        || kind == QLatin1String("query")
        || (kind == QLatin1String("section") && id == QLatin1String("queries"))) {
        QAction *newQueryAction = menu.addAction(UiIcons::icon(QStringLiteral("sql")),
                                                 tr("New saved query"));
        newQueryAction->setEnabled(m_newQueryEnabled);
        connect(newQueryAction, &QAction::triggered,
                this, &WorkbookNavigator::newQueryRequested);
    }

    if (item == nullptr
        || kind == QLatin1String("view")
        || (kind == QLatin1String("section") && id == QLatin1String("views"))) {
        QAction *newViewAction = menu.addAction(UiIcons::icon(QStringLiteral("eye")), tr("New view…"));
        newViewAction->setEnabled(m_newViewEnabled);
        connect(newViewAction, &QAction::triggered,
                this, &WorkbookNavigator::newViewRequested);
    }

    if (!menu.isEmpty()) {
        menu.exec(m_tree->viewport()->mapToGlobal(pos));
    }
}
