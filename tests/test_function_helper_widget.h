// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "functionhelper.h"

#include <QCheckBox>
#include <QCoreApplication>
#include <QFrame>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMouseEvent>
#include <QPointF>
#include <QPushButton>
#include <QScrollArea>
#include <QSignalSpy>
#include <QTextBrowser>
#include <QToolButton>
#include <QWidget>
#include <QtTest>

namespace FunctionHelperWidgetTests {

inline QJsonObject makeCatalogEntry(const QString &name,
                                    const QString &signature,
                                    const QString &category,
                                    const QString &summary,
                                    const QString &rules,
                                    const QJsonArray &examples = {})
{
    QJsonObject entry;
    entry.insert(QStringLiteral("name"), name);
    entry.insert(QStringLiteral("signature"), signature);
    entry.insert(QStringLiteral("category"), category);
    entry.insert(QStringLiteral("summary"), summary);
    entry.insert(QStringLiteral("rules"), rules);
    entry.insert(QStringLiteral("examples"), examples);
    return entry;
}

inline void testVlookupFieldsDocsAndNonDestructiveResync()
{
    QWidget host;
    host.resize(1000, 720);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();
    QCoreApplication::processEvents();

    QCOMPARE(helper.objectName(), QStringLiteral("functionHelperDialog"));
    QCOMPARE(helper.frameShape(), QFrame::StyledPanel);
    QVERIFY(!helper.accessibleName().isEmpty());

    QJsonArray examples;
    QJsonObject ex;
    QJsonArray inputs;
    inputs.append(QJsonObject{
        {QStringLiteral("col"), 1},
        {QStringLiteral("row"), 2},
        {QStringLiteral("source"), QStringLiteral("SKU-10")},
    });
    ex.insert(QStringLiteral("inputs"), inputs);
    ex.insert(QStringLiteral("formula"), QStringLiteral("=VLOOKUP(A2, A2:C4, 3, FALSE)"));
    ex.insert(QStringLiteral("result"), 42);
    examples.append(ex);

    const QJsonObject vlookupEntry = makeCatalogEntry(
        QStringLiteral("VLOOKUP"),
        QStringLiteral("VLOOKUP(lookup_value, table_array, col_index_num[, range_lookup])"),
        QStringLiteral("Lookup"),
        QStringLiteral("Searches the first column of a range and returns a value in the same row."),
        QStringLiteral("Set range_lookup to FALSE for exact matches."),
        examples);

    const QString formula = QStringLiteral("=VLOOKUP(A2, A2:C4, 3, FALSE)");
    const FormulaCallContext ctx = parseFormulaCallContext(formula, 15); // inside table_array (arg 1)
    QVERIFY(ctx.valid());
    QCOMPARE(ctx.innermost().activeArgIndex, 1);

    helper.setFunctionContext(vlookupEntry, ctx, 0, true);
    QCoreApplication::processEvents();

    QCOMPARE(helper.activeFunctionName(), QStringLiteral("VLOOKUP"));
    QCOMPARE(helper.selectedStackIndex(), 0);

    auto *p0 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
    auto *p1 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1"));
    auto *p2 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_2"));
    auto *p3 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_3"));
    QVERIFY(p0 != nullptr);
    QVERIFY(p1 != nullptr);
    QVERIFY(p2 != nullptr);
    QVERIFY(p3 != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_4")) == nullptr);

    QCOMPARE(p0->text(), QStringLiteral("A2"));
    QCOMPARE(p1->text(), QStringLiteral("A2:C4"));
    QCOMPARE(p2->text(), QStringLiteral("3"));
    QCOMPARE(p3->text(), QStringLiteral("FALSE"));
    QCOMPARE(helper.parameterValues(), (QStringList{QStringLiteral("A2"), QStringLiteral("A2:C4"),
                                                    QStringLiteral("3"), QStringLiteral("FALSE")}));

    QVERIFY(helper.isHelperWidget(&helper));
    QVERIFY(helper.isHelperWidget(p1));
    QVERIFY(!helper.isHelperWidget(&host));
    QVERIFY(!helper.isHelperWidget(nullptr));

    auto *category = helper.findChild<QLabel *>(QStringLiteral("functionHelperCategory"));
    QVERIFY(category != nullptr);
    QCOMPARE(category->text(), QStringLiteral("Lookup"));

    auto *docView = helper.findChild<QTextBrowser *>(QStringLiteral("functionHelperDocView"));
    QVERIFY(docView != nullptr);
    const QString docHtml = docView->toHtml();
    const QString docPlain = docView->toPlainText();
    QVERIFY(docHtml.contains(QStringLiteral("#ccfbf1"), Qt::CaseInsensitive));
    QVERIFY(docPlain.contains(QStringLiteral("table_array")));
    QVERIFY(docPlain.contains(QStringLiteral("Searches the first column of a range")));
    QVERIFY(docPlain.contains(QStringLiteral("Set range_lookup to FALSE")));
    QVERIFY(docPlain.contains(QStringLiteral("Input A2: SKU-10")));
    QVERIFY(docPlain.contains(QStringLiteral("=VLOOKUP(A2, A2:C4, 3, FALSE)")));

    // Non-destructive re-sync preserves existing QLineEdit pointers
    const QString updatedFormula = QStringLiteral("=VLOOKUP(B5, A2:C4, 3, FALSE)");
    const FormulaCallContext updatedCtx = parseFormulaCallContext(updatedFormula, 10);
    helper.setFunctionContext(vlookupEntry, updatedCtx, 0, true);
    QCOMPARE(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0")), p0);
    QCOMPARE(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1")), p1);
    QCOMPARE(p0->text(), QStringLiteral("B5"));

    // Programmatic setParameterValue updates field and emits parametersEdited
    QSignalSpy editedSpy(&helper, &FunctionHelperDialog::parametersEdited);
    helper.setParameterValue(1, QStringLiteral("D2:F9"), 5, true);
    QCOMPARE(p1->text(), QStringLiteral("D2:F9"));
    QCOMPARE(p1->cursorPosition(), 5);
    QCOMPARE(editedSpy.count(), qsizetype(1));
    QCOMPARE(editedSpy.at(0).at(0).toInt(), 0);
    QCOMPARE(editedSpy.at(0).at(2).toInt(), 1);
}

inline void testZeroArgFunctionToday()
{
    QWidget host;
    host.resize(800, 600);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    const QJsonObject todayEntry = makeCatalogEntry(
        QStringLiteral("TODAY"),
        QStringLiteral("TODAY()"),
        QStringLiteral("Date"),
        QStringLiteral("Returns the current date."),
        QStringLiteral("Takes no arguments."));

    const FormulaCallContext ctx = parseFormulaCallContext(QStringLiteral("=TODAY("), 7);
    QVERIFY(ctx.valid());

    helper.setFunctionContext(todayEntry, ctx, 0, true);
    QCoreApplication::processEvents();

    auto *notice = helper.findChild<QFrame *>(QStringLiteral("functionHelperZeroArgNotice"));
    QVERIFY(notice != nullptr);
    QVERIFY(notice->isVisible());

    auto *paramsHeader = helper.findChild<QWidget *>(QStringLiteral("functionHelperParamsHeader"));
    QVERIFY(paramsHeader != nullptr);
    QVERIFY(paramsHeader->isHidden());

    QCOMPARE(helper.findChildren<QLineEdit *>().size(), qsizetype(0));
    QCOMPARE(helper.parameterValues().size(), qsizetype(0));
    QCOMPARE(helper.focusedParameterIndex(), -1);
    QVERIFY(helper.focusedParameterEdit() == nullptr);
}

inline void testVariadicSingleAndPairedExpansion()
{
    QWidget host;
    host.resize(900, 700);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    // Single variadic: SUM
    const QJsonObject sumEntry = makeCatalogEntry(
        QStringLiteral("SUM"),
        QStringLiteral("SUM(number1[, number2, ...])"),
        QStringLiteral("Math"),
        QStringLiteral("Adds all its arguments."),
        QStringLiteral("Ignores empty cells."));

    const FormulaCallContext sumCtx = parseFormulaCallContext(QStringLiteral("=SUM("), 5);
    helper.setFunctionContext(sumEntry, sumCtx, 0, true);
    QCoreApplication::processEvents();

    auto *s0 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
    auto *s1 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1"));
    QVERIFY(s0 != nullptr);
    QVERIFY(s1 != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_2")) == nullptr);

    QSignalSpy editedSpy(&helper, &FunctionHelperDialog::parametersEdited);
    s1->setFocus();
    QTest::keyClicks(s1, QStringLiteral("B1:B5"));
    QCoreApplication::processEvents();

    auto *s2 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_2"));
    QVERIFY(s2 != nullptr);
    QCOMPARE(s1->text(), QStringLiteral("B1:B5"));
    QVERIFY(editedSpy.count() >= qsizetype(1));

    // Paired variadic: SUMIFS
    const QJsonObject sumifsEntry = makeCatalogEntry(
        QStringLiteral("SUMIFS"),
        QStringLiteral("SUMIFS(sum_range, range1, criteria1[, range2, criteria2, ...])"),
        QStringLiteral("Math"),
        QStringLiteral("Adds cells matching multiple criteria."),
        QStringLiteral("Criteria ranges must have matching shapes."));

    const FormulaCallContext sumifsCtx = parseFormulaCallContext(QStringLiteral("=SUMIFS("), 8);
    helper.setFunctionContext(sumifsEntry, sumifsCtx, 0, true);
    QCoreApplication::processEvents();

    // Starts with 5 slots: sum_range(0), range1(1), criteria1(2), range2(3), criteria2(4)
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_3")) != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_4")) != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_5")) == nullptr);

    auto *range2 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_3"));
    range2->setFocus();
    QTest::keyClicks(range2, QStringLiteral("C2:C10"));
    QCoreApplication::processEvents();

    // Editing range2 appends BOTH range3 (5) and criteria3 (6)
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_5")) != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_6")) != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_7")) == nullptr);

    // Trailing-param variadic: LET and LAMBDA
    const QJsonObject letEntry = makeCatalogEntry(
        QStringLiteral("LET"),
        QStringLiteral("LET(name1, name_value1[, name2, name_value2, \u2026], calculation)"),
        QStringLiteral("Logical"),
        QStringLiteral("Assigns names to calculation results."),
        QStringLiteral("Final argument is the calculation."));
    helper.setFunctionContext(letEntry, parseFormulaCallContext(QStringLiteral("=LET("), 5), 0, true);
    QCoreApplication::processEvents();
    auto *letL2 = helper.findChild<QLabel *>(QStringLiteral("functionHelperParamLabel_2"));
    QVERIFY(letL2 != nullptr);
    QCOMPARE(letL2->text(), QStringLiteral("name2 / calculation"));
    auto *letP2 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_2"));
    QVERIFY(letP2 != nullptr);
    letP2->setFocus();
    QTest::keyClicks(letP2, QStringLiteral("y"));
    QCoreApplication::processEvents();
    auto *letL4 = helper.findChild<QLabel *>(QStringLiteral("functionHelperParamLabel_4"));
    QVERIFY(letL4 != nullptr);
    QCOMPARE(letL4->text(), QStringLiteral("name3 / calculation"));

    const QJsonObject lambdaEntry = makeCatalogEntry(
        QStringLiteral("LAMBDA"),
        QStringLiteral("LAMBDA([parameter1, \u2026], calculation)"),
        QStringLiteral("Logical"),
        QStringLiteral("Creates a custom reusable function."),
        QStringLiteral("Final argument is the calculation."));
    helper.setFunctionContext(lambdaEntry, parseFormulaCallContext(QStringLiteral("=LAMBDA("), 8), 0, true);
    QCoreApplication::processEvents();
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0")) != nullptr);
    QVERIFY(helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1")) != nullptr);
    auto *lamL1 = helper.findChild<QLabel *>(QStringLiteral("functionHelperParamLabel_1"));
    QVERIFY(lamL1 != nullptr);
    QCOMPARE(lamL1->text(), QStringLiteral("parameter2 / calculation"));
}

inline void testNestedBreadcrumbNavigation()
{
    QWidget host;
    host.resize(900, 700);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    const QJsonObject sumEntry = makeCatalogEntry(
        QStringLiteral("SUM"),
        QStringLiteral("SUM(number1[, number2, ...])"),
        QStringLiteral("Math"),
        QStringLiteral("Adds numbers."),
        QStringLiteral("Standard sum."));

    const QString formula = QStringLiteral("=IF(SUM(B2:B5)>100, \"High\", \"Low\")");
    const FormulaCallContext ctx = parseFormulaCallContext(formula, 10); // inside SUM
    QVERIFY(ctx.valid());
    QCOMPARE(ctx.stack.size(), qsizetype(2));
    QCOMPARE(ctx.stack.at(0).functionName, QStringLiteral("IF"));
    QCOMPARE(ctx.stack.at(1).functionName, QStringLiteral("SUM"));

    helper.setFunctionContext(sumEntry, ctx, 1, true);
    QCoreApplication::processEvents();

    auto *outerBtn = helper.findChild<QToolButton *>(QStringLiteral("functionHelperBreadcrumb_0"));
    auto *activeName = helper.findChild<QLabel *>(QStringLiteral("functionHelperName"));
    QVERIFY(outerBtn != nullptr);
    QCOMPARE(outerBtn->text(), QStringLiteral("IF"));
    QVERIFY(activeName != nullptr);
    QCOMPARE(activeName->text(), QStringLiteral("SUM"));

    QSignalSpy crumbSpy(&helper, &FunctionHelperDialog::breadcrumbSelected);
    outerBtn->click();
    QCOMPARE(crumbSpy.count(), qsizetype(1));
    QCOMPARE(crumbSpy.at(0).at(0).toInt(), 0);
}

inline void testCloseButtonAndShowOnEditToggle()
{
    QWidget host;
    host.resize(900, 700);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    const QJsonObject entry = makeCatalogEntry(
        QStringLiteral("SUM"),
        QStringLiteral("SUM(number1[, number2, ...])"),
        QStringLiteral("Math"),
        QStringLiteral("Adds numbers."),
        QStringLiteral("Standard sum."));
    const FormulaCallContext ctx = parseFormulaCallContext(QStringLiteral("=SUM("), 5);
    helper.setFunctionContext(entry, ctx, 0, true);
    QCoreApplication::processEvents();

    auto *closeBtn = helper.findChild<QToolButton *>(QStringLiteral("functionHelperCloseButton"));
    auto *showCheck = helper.findChild<QCheckBox *>(QStringLiteral("functionHelperShowOnEdit"));
    auto *disabledNote = helper.findChild<QLabel *>(QStringLiteral("functionHelperDisabledNote"));
    QVERIFY(closeBtn != nullptr);
    QVERIFY(showCheck != nullptr);
    QVERIFY(disabledNote != nullptr);

    QVERIFY(showCheck->isChecked());
    QVERIFY(!disabledNote->isVisible());

    // Clicking X emits dismissRequested without unchecking checkbox
    QSignalSpy dismissSpy(&helper, &FunctionHelperDialog::dismissRequested);
    QSignalSpy toggleSpy(&helper, &FunctionHelperDialog::showOnFunctionEditToggled);
    closeBtn->click();
    QCOMPARE(dismissSpy.count(), qsizetype(1));
    QCOMPARE(toggleSpy.count(), qsizetype(0));
    QVERIFY(showCheck->isChecked());
    QVERIFY(!disabledNote->isVisible());

    // Unchecking Show on function edit emits toggled(false) and reveals disabled note
    showCheck->setChecked(false);
    QCoreApplication::processEvents();
    QCOMPARE(toggleSpy.count(), qsizetype(1));
    QCOMPARE(toggleSpy.at(0).at(0).toBool(), false);
    QVERIFY(disabledNote->isVisible());

    // Re-checking emits toggled(true) and hides disabled note
    showCheck->setChecked(true);
    QCoreApplication::processEvents();
    QCOMPARE(toggleSpy.count(), qsizetype(2));
    QCOMPARE(toggleSpy.at(1).at(0).toBool(), true);
    QVERIFY(!disabledNote->isVisible());
}

inline void testParameterKeyboardHandling()
{
    QWidget host;
    host.resize(900, 700);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    const QJsonObject entry = makeCatalogEntry(
        QStringLiteral("VLOOKUP"),
        QStringLiteral("VLOOKUP(lookup_value, table_array, col_index_num[, range_lookup])"),
        QStringLiteral("Lookup"),
        QStringLiteral("Vertical lookup."),
        QStringLiteral("Exact match with FALSE."));
    const FormulaCallContext ctx = parseFormulaCallContext(QStringLiteral("=VLOOKUP(A2, A2:C4, 3)"), 10);
    helper.setFunctionContext(entry, ctx, 0, true);
    QCoreApplication::processEvents();

    auto *p0 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_0"));
    auto *p1 = helper.findChild<QLineEdit *>(QStringLiteral("functionHelperParam_1"));
    QVERIFY(p0 != nullptr);
    QVERIFY(p1 != nullptr);

    // F4 cycles A2 -> $A$2 -> A$2 -> $A2 -> A2
    QSignalSpy editedSpy(&helper, &FunctionHelperDialog::parametersEdited);
    p0->setFocus();
    p0->setCursorPosition(2);
    QTest::keyClick(p0, Qt::Key_F4);
    QCOMPARE(p0->text(), QStringLiteral("$A$2"));
    QCOMPARE(editedSpy.count(), qsizetype(1));

    QTest::keyClick(p0, Qt::Key_F4);
    QCOMPARE(p0->text(), QStringLiteral("A$2"));
    QTest::keyClick(p0, Qt::Key_F4);
    QCOMPARE(p0->text(), QStringLiteral("$A2"));
    QTest::keyClick(p0, Qt::Key_F4);
    QCOMPARE(p0->text(), QStringLiteral("A2"));

    // Tab cycles forward and Backtab cycles backward
    QTest::keyClick(p0, Qt::Key_Tab);
    QCOMPARE(helper.focusedParameterIndex(), 1);
    QCOMPARE(helper.focusedParameterEdit(), p1);

    QTest::keyClick(p1, Qt::Key_Backtab);
    QCOMPARE(helper.focusedParameterIndex(), 0);
    QCOMPARE(helper.focusedParameterEdit(), p0);

    // Enter emits applyRequested, Esc emits dismissRequested
    QSignalSpy applySpy(&helper, &FunctionHelperDialog::applyRequested);
    QSignalSpy dismissSpy(&helper, &FunctionHelperDialog::dismissRequested);
    QTest::keyClick(p0, Qt::Key_Return);
    QCOMPARE(applySpy.count(), qsizetype(1));

    QTest::keyClick(p0, Qt::Key_Escape);
    QCOMPARE(dismissSpy.count(), qsizetype(1));
}

inline void testAnchoringFlipClampingAndDragOffset()
{
    QWidget host;
    host.resize(1000, 720);
    host.show();

    FunctionHelperDialog helper(&host);
    helper.show();

    const QJsonObject entry = makeCatalogEntry(
        QStringLiteral("SUM"),
        QStringLiteral("SUM(number1[, number2, ...])"),
        QStringLiteral("Math"),
        QStringLiteral("Adds numbers."),
        QStringLiteral("Standard sum."));
    const FormulaCallContext ctx = parseFormulaCallContext(QStringLiteral("=SUM("), 5);
    helper.setFunctionContext(entry, ctx, 0, true);
    QCoreApplication::processEvents();

    const QRect viewport(0, 0, 1000, 720);

    // 1. Anchors 4 px below normal cell
    const QRect topCell(100, 80, 120, 24);
    helper.anchorToRect(topCell, viewport);
    QCOMPARE(helper.width(), 392);
    QCOMPARE(helper.x(), 100);
    QCOMPARE(helper.y(), topCell.y() + topCell.height() + 4);

    // 2. Flips 4 px above when near bottom of viewport
    const QRect bottomCell(100, 660, 120, 24);
    helper.anchorToRect(bottomCell, viewport);
    QCOMPARE(helper.y() + helper.height(), bottomCell.y() - 4);

    // 3. Clamps horizontally near right edge
    const QRect rightCell(880, 80, 100, 24);
    helper.anchorToRect(rightCell, viewport);
    QVERIFY(helper.x() + helper.width() <= viewport.x() + viewport.width() - 8);
    QVERIFY(helper.x() < rightCell.x());

    // 4. Clamps width gracefully on narrow viewport
    const QRect narrowViewport(0, 0, 340, 720);
    helper.anchorToRect(QRect(20, 80, 100, 24), narrowViewport);
    QCOMPARE(helper.width(), 324);

    // 5. Header drag offset applies on re-anchor until resetUserDragOffset()
    helper.anchorToRect(topCell, viewport);
    const QPoint anchoredPos = helper.pos();
    auto *header = helper.findChild<QWidget *>(QStringLiteral("functionHelperHeader"));
    QVERIFY(header != nullptr);

    // Press in the header margin, clear of the breadcrumb buttons. Deliver
    // each event before constructing the next one on the same pointing device.
    const QPoint localStart(5, 16);
    const QPoint globalStart = header->mapToGlobal(localStart);
    const QPoint dragDelta(50, 30);
    QMouseEvent pressEv(QEvent::MouseButtonPress, QPointF(localStart), QPointF(globalStart),
                        Qt::LeftButton, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(header, &pressEv);
    QCOMPARE(header->cursor().shape(), Qt::ClosedHandCursor);
    QMouseEvent moveEv(QEvent::MouseMove, QPointF(localStart + dragDelta), QPointF(globalStart + dragDelta),
                       Qt::NoButton, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(header, &moveEv);
    QMouseEvent releaseEv(QEvent::MouseButtonRelease, QPointF(localStart), QPointF(globalStart + dragDelta),
                          Qt::LeftButton, Qt::NoButton, Qt::NoModifier);
    QCoreApplication::sendEvent(header, &releaseEv);

    QCOMPARE(helper.pos(), anchoredPos + dragDelta);
    helper.anchorToRect(topCell, viewport);
    QCOMPARE(helper.pos(), anchoredPos + dragDelta);

    helper.resetUserDragOffset();
    helper.anchorToRect(topCell, viewport);
    QCOMPARE(helper.pos(), anchoredPos);

    // 6. Programmatic setShowOnFunctionEdit(false, true) re-anchors when flipped above bottom cell
    helper.anchorToRect(bottomCell, viewport);
    helper.setShowOnFunctionEdit(false, true);
    QCoreApplication::processEvents();
    QCOMPARE(helper.y() + helper.height(), bottomCell.y() - 4);
}

inline void runAll()
{
    testVlookupFieldsDocsAndNonDestructiveResync();
    testZeroArgFunctionToday();
    testVariadicSingleAndPairedExpansion();
    testNestedBreadcrumbNavigation();
    testCloseButtonAndShowOnEditToggle();
    testParameterKeyboardHandling();
    testAnchoringFlipClampingAndDragOffset();
}

} // namespace FunctionHelperWidgetTests
