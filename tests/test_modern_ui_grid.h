// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "frozenpanes.h"
#include "gridchrome.h"
#include "uitheme.h"

#include <QAction>
#include <QColor>
#include <QCoreApplication>
#include <QFontDatabase>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QImage>
#include <QLabel>
#include <QLineEdit>
#include <QPoint>
#include <QRect>
#include <QStandardItemModel>
#include <QString>
#include <QTabBar>
#include <QTableView>
#include <QToolButton>
#include <QWidget>
#include <QtTest>

namespace ModernUiGridTests {

inline void testStyleGridViewPreservesCellBackground()
{
    // Null pointer must be handled safely.
    GridChrome::styleGridView(nullptr);

    QStandardItemModel model(4, 4);
    const QColor cellFill(0xFE, 0xF0, 0x8A);
    model.setData(model.index(1, 1), cellFill, Qt::BackgroundRole);

    QTableView view;
    view.setObjectName(QStringLiteral("grid"));
    view.setModel(&model);
    GridChrome::styleGridView(&view);

    QCOMPARE(view.objectName(), QStringLiteral("grid"));
    QVERIFY(view.showGrid());
    QCOMPARE(view.gridStyle(), Qt::SolidLine);
    QVERIFY(!view.alternatingRowColors());
    QCOMPARE(view.verticalHeader()->defaultSectionSize(), 26);

    const QString qss = view.styleSheet();
    QVERIFY(qss.contains(QStringLiteral("#EDF2F7")));
    QVERIFY(qss.contains(QStringLiteral("#F8FAFC")));
    QVERIFY2(!qss.contains(QStringLiteral("QTableView::item")),
             "styleGridView must not add a blanket QTableView::item rule");
    QCOMPARE(model.data(model.index(1, 1), Qt::BackgroundRole).value<QColor>(), cellFill);

    // Render the viewport offscreen and confirm the cell's Qt::BackgroundRole
    // fill actually paints through intact when unselected.
    view.resize(440, 220);
    view.setCurrentIndex(model.index(0, 0));
    view.show();
    QCoreApplication::processEvents();

    const QRect cellRect = view.visualRect(model.index(1, 1));
    QVERIFY(cellRect.isValid());
    QVERIFY(!cellRect.isEmpty());

    QWidget *vp = view.viewport();
    QVERIFY(vp != nullptr);
    QImage rendered(vp->size(), QImage::Format_ARGB32_Premultiplied);
    rendered.fill(Qt::white);
    vp->render(&rendered);

    const QPoint center = cellRect.center();
    QVERIFY(rendered.rect().contains(center));
    QCOMPARE(rendered.pixelColor(center), cellFill);
}

inline void testInstallActiveHeaderHighlight()
{
    // Null pointer must be handled safely.
    QCOMPARE(GridChrome::installActiveHeaderHighlight(nullptr), nullptr);

    QStandardItemModel model1(5, 4);
    QStandardItemModel model2(6, 5);
    QStandardItemModel model3(6, 5);
    QTableView view;
    view.setObjectName(QStringLiteral("grid"));
    view.setModel(&model1);
    GridChrome::styleGridView(&view);

    QObject *helper = GridChrome::installActiveHeaderHighlight(&view);
    QVERIFY(helper != nullptr);
    QCOMPARE(helper->parent(), &view);

    // Calling installActiveHeaderHighlight a second time is idempotent.
    QCOMPARE(GridChrome::installActiveHeaderHighlight(&view), helper);

    // Moving selection updates dhActiveRow and dhActiveColumn.
    view.setCurrentIndex(model1.index(2, 1));
    QCOMPARE(helper->property("dhActiveRow").toInt(), 2);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), 1);

    view.setCurrentIndex(model1.index(4, 3));
    QCOMPARE(helper->property("dhActiveRow").toInt(), 4);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), 3);

    // Render headers and verify the 2px emerald accent bar paints on active sections.
    view.resize(480, 260);
    view.setCurrentIndex(model1.index(2, 1));
    view.show();
    QCoreApplication::processEvents();

    QHeaderView *hHeader = view.horizontalHeader();
    QHeaderView *vHeader = view.verticalHeader();
    QVERIFY(hHeader != nullptr);
    QVERIFY(vHeader != nullptr);

    {
        QWidget *hVp = hHeader->viewport();
        QVERIFY(hVp != nullptr);
        QImage hImg(hVp->size(), QImage::Format_ARGB32_Premultiplied);
        hImg.fill(Qt::white);
        hVp->render(&hImg);

        const int x = hHeader->sectionViewportPosition(1) + hHeader->sectionSize(1) / 2;
        const int y = hVp->height() - 1;
        QVERIFY(hImg.rect().contains(x, y));
        QCOMPARE(hImg.pixelColor(x, y), UiTheme::light().emerald);
    }

    {
        QWidget *vVp = vHeader->viewport();
        QVERIFY(vVp != nullptr);
        QImage vImg(vVp->size(), QImage::Format_ARGB32_Premultiplied);
        vImg.fill(Qt::white);
        vVp->render(&vImg);

        const int x = vVp->width() - 1;
        const int y = vHeader->sectionViewportPosition(2) + vHeader->sectionSize(2) / 2;
        QVERIFY(vImg.rect().contains(x, y));
        QCOMPARE(vImg.pixelColor(x, y), UiTheme::light().emerald);
    }

    // Replacing the model with a differently sized model reconnects safely.
    view.setModel(&model2);
    view.setCurrentIndex(model2.index(5, 4));
    QCOMPARE(helper->property("dhActiveRow").toInt(), 5);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), 4);

    // Replacing the model with an identically sized model also reconnects safely.
    view.setModel(&model3);
    view.setCurrentIndex(model3.index(1, 2));
    QCOMPARE(helper->property("dhActiveRow").toInt(), 1);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), 2);

    // Subsequent moves on the replacement model continue updating via signal.
    view.setCurrentIndex(model3.index(3, 0));
    QCOMPARE(helper->property("dhActiveRow").toInt(), 3);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), 0);

    // Detaching the model resets active coordinates cleanly.
    view.setModel(nullptr);
    QCOMPARE(helper->property("dhActiveRow").toInt(), -1);
    QCOMPARE(helper->property("dhActiveColumn").toInt(), -1);
}

inline void testFrozenPanesCompatibility()
{
    QStandardItemModel model(6, 5);
    QTableView body;
    body.setObjectName(QStringLiteral("grid"));
    body.setModel(&model);

    QHeaderView *origH = body.horizontalHeader();
    QHeaderView *origV = body.verticalHeader();

    FrozenPanes frozen(&body);

    GridChrome::styleGridView(&body);
    QObject *bodyHelper = GridChrome::installActiveHeaderHighlight(&body);
    QVERIFY(bodyHelper != nullptr);

    for (QTableView *pane : frozen.views()) {
        GridChrome::styleGridView(pane);
        QVERIFY(GridChrome::installActiveHeaderHighlight(pane, &body) != nullptr);
    }

    QObject *topHelper = GridChrome::installActiveHeaderHighlight(frozen.view(), &body);
    QObject *leftHelper = GridChrome::installActiveHeaderHighlight(frozen.leftView(), &body);
    QObject *cornerHelper = GridChrome::installActiveHeaderHighlight(frozen.cornerView(), &body);
    QVERIFY(topHelper != nullptr);
    QVERIFY(leftHelper != nullptr);
    QVERIFY(cornerHelper != nullptr);
    QCOMPARE(GridChrome::installActiveHeaderHighlight(frozen.view(), &body), topHelper);

    QCOMPARE(body.horizontalHeader(), origH);
    QCOMPARE(body.verticalHeader(), origV);

    frozen.setFrozen(true);
    frozen.setFirstColumnFrozen(true);
    QVERIFY(frozen.active());
    QVERIFY(frozen.columnActive());

    body.setCurrentIndex(model.index(3, 2));
    QCOMPARE(bodyHelper->property("dhActiveRow").toInt(), 3);
    QCOMPARE(bodyHelper->property("dhActiveColumn").toInt(), 2);
    QCOMPARE(topHelper->property("dhActiveRow").toInt(), 3);
    QCOMPARE(topHelper->property("dhActiveColumn").toInt(), 2);
    QCOMPARE(leftHelper->property("dhActiveRow").toInt(), 3);
    QCOMPARE(leftHelper->property("dhActiveColumn").toInt(), 2);
    QCOMPARE(cornerHelper->property("dhActiveRow").toInt(), 3);
    QCOMPARE(cornerHelper->property("dhActiveColumn").toInt(), 2);

    body.setCurrentIndex(model.index(0, 0));
    QCOMPARE(topHelper->property("dhActiveRow").toInt(), 0);
    QCOMPARE(topHelper->property("dhActiveColumn").toInt(), 0);
    QCOMPARE(leftHelper->property("dhActiveRow").toInt(), 0);
    QCOMPARE(leftHelper->property("dhActiveColumn").toInt(), 0);
    QCOMPARE(cornerHelper->property("dhActiveRow").toInt(), 0);
    QCOMPARE(cornerHelper->property("dhActiveColumn").toInt(), 0);

    frozen.resizeSection(true, 1, 140);
    QCOMPARE(body.columnWidth(1), 140);
}

inline void testStyleFormulaBar()
{
    // Null pointers must be handled safely.
    GridChrome::styleFormulaBar(nullptr, nullptr, nullptr, nullptr, nullptr, nullptr);

    QAction pickAction(QStringLiteral("Pick reference"));
    QAction otherSheetAction(QStringLiteral("Other sheet"));

    QWidget container;
    auto *layout = new QHBoxLayout(&container);
    auto *address = new QLineEdit(QStringLiteral("A1"), &container);
    address->setObjectName(QStringLiteral("address"));
    auto *fxButton = new QToolButton(&container);
    fxButton->setObjectName(QStringLiteral("formulaFxButton"));
    auto *source = new QLineEdit(&container);
    source->setObjectName(QStringLiteral("source"));

    auto *pickBtn = new QToolButton(&container);
    pickBtn->setObjectName(QStringLiteral("pickReferenceButton"));
    pickBtn->setDefaultAction(&pickAction);

    auto *otherSheetBtn = new QToolButton(&container);
    otherSheetBtn->setObjectName(QStringLiteral("pickOtherSheetReferenceButton"));
    otherSheetBtn->setDefaultAction(&otherSheetAction);

    layout->addWidget(address);
    layout->addWidget(fxButton);
    layout->addWidget(source, 1);
    layout->addWidget(pickBtn);
    layout->addWidget(otherSheetBtn);

    GridChrome::styleFormulaBar(&container, address, source, fxButton, pickBtn, otherSheetBtn);

    QCOMPARE(container.objectName(), QStringLiteral("formulaBarContainer"));
    QCOMPARE(address->objectName(), QStringLiteral("address"));
    QCOMPARE(source->objectName(), QStringLiteral("source"));
    QCOMPARE(fxButton->objectName(), QStringLiteral("formulaFxButton"));
    QCOMPARE(pickBtn->objectName(), QStringLiteral("pickReferenceButton"));
    QCOMPARE(otherSheetBtn->objectName(), QStringLiteral("pickOtherSheetReferenceButton"));

    QVERIFY(!fxButton->icon().isNull());
    QVERIFY(!pickBtn->icon().isNull());
    QVERIFY(!otherSheetBtn->icon().isNull());

    // Default actions also keep non-null icons so ActionChanged events never clear them.
    QVERIFY(!pickAction.icon().isNull());
    QVERIFY(!otherSheetAction.icon().isNull());

    const QString fixedFamily = QFontDatabase::systemFont(QFontDatabase::FixedFont).family();
    QCOMPARE(address->font().family(), fixedFamily);
    QCOMPARE(source->font().family(), fixedFamily);
    QVERIFY(address->font().bold());
    QVERIFY(!source->font().bold());
    QCOMPARE(address->minimumHeight(), 28);
    QCOMPARE(source->minimumHeight(), 28);

    // Existing non-empty container objectName must be preserved.
    QWidget namedContainer;
    namedContainer.setObjectName(QStringLiteral("customFormulaHost"));
    GridChrome::styleFormulaBar(&namedContainer, nullptr, nullptr, nullptr, nullptr, nullptr);
    QCOMPARE(namedContainer.objectName(), QStringLiteral("customFormulaHost"));
}

inline void testStyleSheetTabBar()
{
    // Null pointers must be handled safely.
    GridChrome::styleSheetTabBar(nullptr, nullptr);

    QTabBar tabs;
    tabs.setObjectName(QStringLiteral("sheets"));
    tabs.addTab(QStringLiteral("Supplies"));
    tabs.addTab(QStringLiteral("Summary"));

    QToolButton addButton;
    addButton.setObjectName(QStringLiteral("addSheetButton"));

    GridChrome::styleSheetTabBar(&tabs, &addButton);

    QCOMPARE(tabs.objectName(), QStringLiteral("sheets"));
    QCOMPARE(addButton.objectName(), QStringLiteral("addSheetButton"));
    QVERIFY(!tabs.expanding());
    QVERIFY(!tabs.drawBase());
    QVERIFY(tabs.documentMode());
    QVERIFY(tabs.styleSheet().contains(QStringLiteral("#10B981")));
    QCOMPARE(addButton.text(), QStringLiteral("+"));
    QVERIFY(addButton.autoRaise());
}

inline void testSetPillTone()
{
    // Null pointer must be handled safely.
    GridChrome::setPillTone(nullptr, GridChrome::PillTone::Neutral);
    GridChrome::setPillTone(nullptr, GridChrome::PillTone::Error);

    QLabel statusLabel(QStringLiteral("SQLite • Managed"));
    statusLabel.setObjectName(QStringLiteral("storageStatus"));

    struct ToneCase {
        GridChrome::PillTone tone;
        const char *expected;
    };
    const ToneCase cases[] = {
        {GridChrome::PillTone::Neutral, "neutral"},
        {GridChrome::PillTone::Ok, "ok"},
        {GridChrome::PillTone::Info, "info"},
        {GridChrome::PillTone::Warning, "warning"},
        {GridChrome::PillTone::Error, "error"},
    };

    for (const ToneCase &tc : cases) {
        GridChrome::setPillTone(&statusLabel, tc.tone);
        QCOMPARE(statusLabel.property("dhPillTone").toString(),
                 QString::fromLatin1(tc.expected));
        QCOMPARE(statusLabel.objectName(), QStringLiteral("storageStatus"));
    }
}

inline void runAll()
{
    testStyleGridViewPreservesCellBackground();
    if (QTest::currentTestFailed()) {
        return;
    }
    testInstallActiveHeaderHighlight();
    if (QTest::currentTestFailed()) {
        return;
    }
    testFrozenPanesCompatibility();
    if (QTest::currentTestFailed()) {
        return;
    }
    testStyleFormulaBar();
    if (QTest::currentTestFailed()) {
        return;
    }
    testStyleSheetTabBar();
    if (QTest::currentTestFailed()) {
        return;
    }
    testSetPillTone();
}

} // namespace ModernUiGridTests
