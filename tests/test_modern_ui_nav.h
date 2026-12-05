// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "workbooknavigator.h"

#include <QChar>
#include <QCoreApplication>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QRect>
#include <QSignalSpy>
#include <QString>
#include <QToolButton>
#include <QTreeWidget>
#include <QTreeWidgetItem>
#include <QtTest>

namespace ModernUiNavTests {

namespace detail {

inline QJsonObject makeSheet(const QString &id, const QString &name)
{
    return QJsonObject{
        {QStringLiteral("id"), id},
        {QStringLiteral("name"), name},
    };
}

inline QJsonObject makeColumn(const QString &name,
                              const QString &type,
                              bool primaryKey = false,
                              const QString &foreignKey = QString())
{
    QJsonObject obj{
        {QStringLiteral("name"), name},
        {QStringLiteral("type"), type},
        {QStringLiteral("primary_key"), primaryKey},
    };
    if (!foreignKey.isEmpty()) {
        obj.insert(QStringLiteral("foreign_key"), foreignKey);
    }
    return obj;
}

inline QJsonObject makeTable(const QString &id, const QString &name, const QJsonArray &columns)
{
    return QJsonObject{
        {QStringLiteral("id"), id},
        {QStringLiteral("name"), name},
        {QStringLiteral("columns"), columns},
    };
}

inline QJsonObject makeQuery(const QString &id, const QString &name)
{
    return QJsonObject{
        {QStringLiteral("id"), id},
        {QStringLiteral("name"), name},
    };
}

inline QJsonObject makeModule(const QString &name,
                              bool approved,
                              const QJsonArray &rules,
                              const QJsonArray &macros)
{
    return QJsonObject{
        {QStringLiteral("name"), name},
        {QStringLiteral("approved"), approved},
        {QStringLiteral("rules"), rules},
        {QStringLiteral("macros"), macros},
    };
}

inline WorkbookNavigator::Snapshot makeRichSnapshot()
{
    WorkbookNavigator::Snapshot snap;
    snap.sheets = QJsonArray{
        makeSheet(QStringLiteral("sheet_supplies"), QStringLiteral("Supplies")),
        makeSheet(QStringLiteral("sheet_summary"), QStringLiteral("Summary")),
    };
    snap.activeSheetId = QStringLiteral("sheet_supplies");
    snap.tables = QJsonArray{
        makeTable(
            QStringLiteral("tbl_orders"),
            QStringLiteral("Orders"),
            QJsonArray{
                makeColumn(QStringLiteral("OrderID"), QStringLiteral("Integer"), true),
                makeColumn(QStringLiteral("CustomerID"), QString(), false, QStringLiteral("Customers")),
                makeColumn(QStringLiteral("Amount"), QStringLiteral("Numeric")),
            }),
        makeTable(
            QStringLiteral("tbl_customers"),
            QStringLiteral("Customers"),
            QJsonArray{
                makeColumn(QStringLiteral("CustomerID"), QStringLiteral("Text"), true),
                makeColumn(QStringLiteral("Name"), QStringLiteral("Text")),
            }),
    };
    snap.queries = QJsonArray{
        makeQuery(QStringLiteral("qry_open"), QStringLiteral("Open Orders")),
    };
    snap.modules = QJsonArray{
        makeModule(
            QStringLiteral("inventory.py"),
            true,
            QJsonArray{QStringLiteral("check_quantity")},
            QJsonArray{QStringLiteral("restock_pens")}),
        makeModule(
            QStringLiteral("draft_hooks.py"),
            false,
            QJsonArray{},
            QJsonArray{QStringLiteral("sync_prices")}),
    };
    snap.activeObjectKind = QStringLiteral("sheet");
    snap.activeObjectId = QStringLiteral("sheet_supplies");
    return snap;
}

} // namespace detail

inline void testObjectNamesAndHeaderButtons()
{
    WorkbookNavigator nav;
    QCOMPARE(nav.objectName(), QStringLiteral("workbookNavigator"));

    auto *tree = nav.findChild<QTreeWidget *>(QStringLiteral("workbookNavigatorTree"));
    auto *collapseBtn =
        nav.findChild<QToolButton *>(QStringLiteral("workbookNavigatorCollapseButton"));
    auto *addSheetBtn =
        nav.findChild<QToolButton *>(QStringLiteral("workbookNavigatorAddSheetButton"));
    auto *newQueryBtn =
        nav.findChild<QToolButton *>(QStringLiteral("workbookNavigatorNewQueryButton"));
    auto *footerLabel =
        nav.findChild<QLabel *>(QStringLiteral("workbookNavigatorFooter"));

    QVERIFY(tree != nullptr);
    QVERIFY(collapseBtn != nullptr);
    QVERIFY(addSheetBtn != nullptr);
    QVERIFY(newQueryBtn != nullptr);
    QVERIFY(footerLabel != nullptr);

    QCOMPARE(collapseBtn->accessibleName(), QStringLiteral("Collapse workbook navigator"));
    QCOMPARE(footerLabel->text(), QStringLiteral("Direct SQLite access: standard .dhwb file"));
    QVERIFY(!nav.accessibleName().isEmpty());
    QVERIFY(!tree->accessibleName().isEmpty());

    QSignalSpy collapseSpy(&nav, &WorkbookNavigator::collapseRequested);
    QSignalSpy addSheetSpy(&nav, &WorkbookNavigator::addSheetRequested);
    QSignalSpy newQuerySpy(&nav, &WorkbookNavigator::newQueryRequested);

    collapseBtn->click();
    addSheetBtn->click();
    newQueryBtn->click();

    QCOMPARE(collapseSpy.count(), qsizetype(1));
    QCOMPARE(addSheetSpy.count(), qsizetype(1));
    QCOMPARE(newQuerySpy.count(), qsizetype(1));

    // setQuickActionsEnabled gates header quick-action buttons independently.
    nav.setQuickActionsEnabled(false, true);
    QVERIFY(!addSheetBtn->isEnabled());
    QVERIFY(newQueryBtn->isEnabled());
    addSheetBtn->click();
    newQueryBtn->click();
    QCOMPARE(addSheetSpy.count(), qsizetype(1));
    QCOMPARE(newQuerySpy.count(), qsizetype(2));

    nav.setQuickActionsEnabled(true, false);
    QVERIFY(addSheetBtn->isEnabled());
    QVERIFY(!newQueryBtn->isEnabled());
    addSheetBtn->click();
    newQueryBtn->click();
    QCOMPARE(addSheetSpy.count(), qsizetype(2));
    QCOMPARE(newQuerySpy.count(), qsizetype(2));

    nav.setQuickActionsEnabled(true, true);
    QVERIFY(addSheetBtn->isEnabled());
    QVERIFY(newQueryBtn->isEnabled());
}

inline void testHasRichObjects()
{
    WorkbookNavigator nav;
    QVERIFY(!nav.hasRichObjects());

    // Single sheet with empty tables/queries/modules -> false.
    WorkbookNavigator::Snapshot singleSheet;
    singleSheet.sheets = QJsonArray{
        detail::makeSheet(QStringLiteral("s1"), QStringLiteral("Sheet1")),
    };
    singleSheet.activeSheetId = QStringLiteral("s1");
    nav.setSnapshot(singleSheet);
    QVERIFY(!nav.hasRichObjects());

    // Two sheets -> true.
    WorkbookNavigator::Snapshot twoSheets = singleSheet;
    twoSheets.sheets.append(detail::makeSheet(QStringLiteral("s2"), QStringLiteral("Sheet2")));
    nav.setSnapshot(twoSheets);
    QVERIFY(nav.hasRichObjects());

    // Single sheet + one table -> true.
    WorkbookNavigator::Snapshot withTable = singleSheet;
    withTable.tables = QJsonArray{
        detail::makeTable(QStringLiteral("t1"), QStringLiteral("Items"), QJsonArray{}),
    };
    nav.setSnapshot(withTable);
    QVERIFY(nav.hasRichObjects());

    // Single sheet + one saved query -> true.
    WorkbookNavigator::Snapshot withQuery = singleSheet;
    withQuery.queries = QJsonArray{
        detail::makeQuery(QStringLiteral("q1"), QStringLiteral("Top Items")),
    };
    nav.setSnapshot(withQuery);
    QVERIFY(nav.hasRichObjects());

    // Single sheet + one Python module -> true.
    WorkbookNavigator::Snapshot withModule = singleSheet;
    withModule.modules = QJsonArray{
        detail::makeModule(QStringLiteral("rules.py"), true, QJsonArray{}, QJsonArray{}),
    };
    nav.setSnapshot(withModule);
    QVERIFY(nav.hasRichObjects());

    // Back to single sheet -> false.
    nav.setSnapshot(singleSheet);
    QVERIFY(!nav.hasRichObjects());
}

inline void testSnapshotPopulationAndExpansionPreservation()
{
    WorkbookNavigator nav;
    auto *tree = nav.findChild<QTreeWidget *>(QStringLiteral("workbookNavigatorTree"));
    QVERIFY(tree != nullptr);

    // First populate with empty tables so we also verify that adding a table
    // later still opens the SQLite Tables section rather than remembering false.
    WorkbookNavigator::Snapshot initial;
    initial.sheets = QJsonArray{
        detail::makeSheet(QStringLiteral("sheet_supplies"), QStringLiteral("Supplies")),
    };
    initial.activeSheetId = QStringLiteral("sheet_supplies");
    nav.setSnapshot(initial);
    QCOMPARE(tree->topLevelItemCount(), 4);
    QCOMPARE(tree->topLevelItem(1)->childCount(), 0);

    const WorkbookNavigator::Snapshot rich = detail::makeRichSnapshot();
    nav.setSnapshot(rich);

    QCOMPARE(tree->topLevelItemCount(), 4);
    QTreeWidgetItem *sheetsSec = tree->topLevelItem(0);
    QTreeWidgetItem *tablesSec = tree->topLevelItem(1);
    QTreeWidgetItem *queriesSec = tree->topLevelItem(2);
    QTreeWidgetItem *modulesSec = tree->topLevelItem(3);

    QCOMPARE(sheetsSec->text(0), QStringLiteral("Sheets (2)"));
    QCOMPARE(tablesSec->text(0), QStringLiteral("SQLite Tables (2)"));
    QCOMPARE(queriesSec->text(0), QStringLiteral("Saved Queries (1)"));
    QCOMPARE(modulesSec->text(0), QStringLiteral("Python Modules (2)"));

    QVERIFY(sheetsSec->isExpanded());
    QVERIFY(tablesSec->isExpanded());
    QVERIFY(queriesSec->isExpanded());
    QVERIFY(modulesSec->isExpanded());

    QCOMPARE(sheetsSec->childCount(), 2);
    QCOMPARE(tablesSec->childCount(), 2);
    QCOMPARE(queriesSec->childCount(), 1);
    QCOMPARE(modulesSec->childCount(), 2);

    // Verify table column children formatting.
    QTreeWidgetItem *ordersTable = tablesSec->child(0);
    QTreeWidgetItem *customersTable = tablesSec->child(1);
    QVERIFY(ordersTable != nullptr);
    QVERIFY(customersTable != nullptr);
    QCOMPARE(ordersTable->childCount(), 3);
    QCOMPARE(customersTable->childCount(), 2);

    const QString emDash(QChar(0x2014));
    QCOMPARE(ordersTable->child(0)->text(0),
             QStringLiteral("OrderID %1 Integer PK").arg(emDash));
    QCOMPARE(ordersTable->child(1)->text(0),
             QStringLiteral("CustomerID %1 FK -> Customers").arg(emDash));
    QCOMPARE(ordersTable->child(2)->text(0),
             QStringLiteral("Amount %1 Numeric").arg(emDash));
    QCOMPARE(customersTable->child(0)->text(0),
             QStringLiteral("CustomerID %1 Text PK").arg(emDash));

    // Verify Python module approval suffixes and rule/macro children.
    QTreeWidgetItem *approvedMod = modulesSec->child(0);
    QTreeWidgetItem *unapprovedMod = modulesSec->child(1);
    QVERIFY(approvedMod != nullptr);
    QVERIFY(unapprovedMod != nullptr);
    QVERIFY(approvedMod->text(0).contains(QStringLiteral("inventory.py")));
    QVERIFY(approvedMod->text(0).contains(QStringLiteral("Approved")));
    QVERIFY(unapprovedMod->text(0).contains(QStringLiteral("draft_hooks.py")));
    QVERIFY(unapprovedMod->text(0).contains(QStringLiteral("Unapproved")));
    QCOMPARE(approvedMod->childCount(), 2);
    QCOMPARE(approvedMod->child(0)->text(0), QStringLiteral("check_quantity"));
    QCOMPARE(approvedMod->child(1)->text(0), QStringLiteral("restock_pens"));

    // Verify icons loaded cleanly.
    QVERIFY(!sheetsSec->child(0)->icon(0).isNull());
    QVERIFY(!ordersTable->icon(0).isNull());
    QVERIFY(!queriesSec->child(0)->icon(0).isNull());
    QVERIFY(!approvedMod->icon(0).isNull());
    QVERIFY(!approvedMod->child(0)->icon(0).isNull());
    QVERIFY(!approvedMod->child(1)->icon(0).isNull());

    // Tables and modules start collapsed by default.
    QVERIFY(!ordersTable->isExpanded());
    QVERIFY(!customersTable->isExpanded());
    QVERIFY(!approvedMod->isExpanded());

    // User expands Orders table & inventory.py module, and collapses Saved Queries section.
    ordersTable->setExpanded(true);
    approvedMod->setExpanded(true);
    queriesSec->setExpanded(false);
    QVERIFY(ordersTable->isExpanded());
    QVERIFY(approvedMod->isExpanded());
    QVERIFY(!queriesSec->isExpanded());

    // Subsequent setSnapshot() (e.g. after ordinary cell edit + another table)
    // must preserve the expanded state of Orders and inventory.py and the
    // collapsed state of Saved Queries, while leaving Customers collapsed.
    WorkbookNavigator::Snapshot updated = rich;
    updated.tables.append(detail::makeTable(
        QStringLiteral("tbl_invoices"),
        QStringLiteral("Invoices"),
        QJsonArray{detail::makeColumn(QStringLiteral("InvoiceID"), QStringLiteral("Integer"), true)}));
    nav.setSnapshot(updated);

    QTreeWidgetItem *tablesSec2 = tree->topLevelItem(1);
    QTreeWidgetItem *queriesSec2 = tree->topLevelItem(2);
    QTreeWidgetItem *modulesSec2 = tree->topLevelItem(3);
    QCOMPARE(tablesSec2->childCount(), 3);

    QVERIFY(tablesSec2->isExpanded());
    QVERIFY(tablesSec2->child(0)->isExpanded());  // Orders stays expanded
    QVERIFY(!tablesSec2->child(1)->isExpanded()); // Customers stays collapsed
    QVERIFY(!tablesSec2->child(2)->isExpanded()); // New Invoices starts collapsed
    QVERIFY(!queriesSec2->isExpanded());          // Saved Queries stays collapsed
    QVERIFY(modulesSec2->child(0)->isExpanded()); // inventory.py stays expanded
}

inline void testActivationSignalsAndClear()
{
    WorkbookNavigator nav;
    nav.resize(260, 480);
    nav.show();
    QCoreApplication::processEvents();

    auto *tree = nav.findChild<QTreeWidget *>(QStringLiteral("workbookNavigatorTree"));
    QVERIFY(tree != nullptr);

    QSignalSpy sheetSpy(&nav, &WorkbookNavigator::sheetActivated);
    QSignalSpy tableSpy(&nav, &WorkbookNavigator::tableActivated);
    QSignalSpy querySpy(&nav, &WorkbookNavigator::queryActivated);
    QSignalSpy moduleSpy(&nav, &WorkbookNavigator::pythonModuleActivated);

    // setSnapshot() itself must emit ZERO activation signals even though it selects the active item.
    nav.setSnapshot(detail::makeRichSnapshot());
    QCoreApplication::processEvents();
    QCOMPARE(sheetSpy.count(), qsizetype(0));
    QCOMPARE(tableSpy.count(), qsizetype(0));
    QCOMPARE(querySpy.count(), qsizetype(0));
    QCOMPARE(moduleSpy.count(), qsizetype(0));

    QTreeWidgetItem *sheetItem = tree->topLevelItem(0)->child(1);   // Summary
    QTreeWidgetItem *tableItem = tree->topLevelItem(1)->child(0);   // Orders
    QTreeWidgetItem *queryItem = tree->topLevelItem(2)->child(0);   // Open Orders
    QTreeWidgetItem *moduleItem = tree->topLevelItem(3)->child(0);  // inventory.py
    QVERIFY(sheetItem != nullptr);
    QVERIFY(tableItem != nullptr);
    QVERIFY(queryItem != nullptr);
    QVERIFY(moduleItem != nullptr);

    // Activate sheet via single mouse click.
    tree->scrollToItem(sheetItem);
    const QRect sheetRect = tree->visualItemRect(sheetItem);
    QVERIFY(!sheetRect.isEmpty());
    QTest::mouseClick(tree->viewport(), Qt::LeftButton, Qt::NoModifier, sheetRect.center());
    QCOMPARE(sheetSpy.count(), qsizetype(1));
    QCOMPARE(sheetSpy.at(0).at(0).toString(), QStringLiteral("sheet_summary"));

    // Activate table via keyboard Return.
    tree->setCurrentItem(tableItem);
    QTest::keyClick(tree, Qt::Key_Return);
    QCOMPARE(tableSpy.count(), qsizetype(1));
    QCOMPARE(tableSpy.at(0).at(0).toString(), QStringLiteral("tbl_orders"));

    // Activate query via single mouse click.
    tree->scrollToItem(queryItem);
    const QRect queryRect = tree->visualItemRect(queryItem);
    QVERIFY(!queryRect.isEmpty());
    QTest::mouseClick(tree->viewport(), Qt::LeftButton, Qt::NoModifier, queryRect.center());
    QCOMPARE(querySpy.count(), qsizetype(1));
    QCOMPARE(querySpy.at(0).at(0).toString(), QStringLiteral("qry_open"));

    // Activate Python module via keyboard Return.
    tree->setCurrentItem(moduleItem);
    QTest::keyClick(tree, Qt::Key_Return);
    QCOMPARE(moduleSpy.count(), qsizetype(1));
    QCOMPARE(moduleSpy.at(0).at(0).toString(), QStringLiteral("inventory.py"));

    // Activating a column metadata row must not emit spurious signals.
    tableItem->setExpanded(true);
    QTreeWidgetItem *colItem = tableItem->child(0);
    QVERIFY(colItem != nullptr);
    tree->setCurrentItem(colItem);
    QTest::keyClick(tree, Qt::Key_Return);
    QCOMPARE(sheetSpy.count(), qsizetype(1));
    QCOMPARE(tableSpy.count(), qsizetype(1));
    QCOMPARE(querySpy.count(), qsizetype(1));
    QCOMPARE(moduleSpy.count(), qsizetype(1));

    // clear() empties the tree, resets hasRichObjects(), and emits no signals.
    QVERIFY(nav.hasRichObjects());
    nav.clear();
    QCOMPARE(tree->topLevelItemCount(), 0);
    QVERIFY(!nav.hasRichObjects());
    QCOMPARE(sheetSpy.count(), qsizetype(1));
    QCOMPARE(tableSpy.count(), qsizetype(1));
    QCOMPARE(querySpy.count(), qsizetype(1));
    QCOMPARE(moduleSpy.count(), qsizetype(1));
}

inline void runAll()
{
    testObjectNamesAndHeaderButtons();
    if (QTest::currentTestFailed()) {
        return;
    }
    testHasRichObjects();
    if (QTest::currentTestFailed()) {
        return;
    }
    testSnapshotPopulationAndExpansionPreservation();
    if (QTest::currentTestFailed()) {
        return;
    }
    testActivationSignalsAndClear();
}

} // namespace ModernUiNavTests
