// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "functionhelp.h"
#include "functionsignature.h"
#include "uitheme.h"

#include <QJsonArray>
#include <QJsonObject>
#include <QString>
#include <QStringList>
#include <QtTest>

namespace FunctionHelperSigTests {

namespace detail {

inline QJsonObject makeCatalogEntry(const QString &name, const QString &signature)
{
    QJsonObject entry;
    entry.insert(QStringLiteral("name"), name);
    entry.insert(QStringLiteral("signature"), signature);
    entry.insert(QStringLiteral("summary"), QStringLiteral("Summary for %1").arg(name));
    entry.insert(QStringLiteral("rules"), QStringLiteral("Rules for %1").arg(name));
    entry.insert(QStringLiteral("examples"), QJsonArray{});
    entry.insert(QStringLiteral("category"), QStringLiteral("Test"));
    return entry;
}

inline QJsonObject makeSyntheticCatalog(int count)
{
    QJsonArray fns;
    for (int i = 0; i < count; ++i) {
        const QString name = QStringLiteral("FN_%1").arg(i, 4, 10, QLatin1Char('0'));
        fns.append(makeCatalogEntry(name, QStringLiteral("%1(x)").arg(name)));
    }
    QJsonObject catalog;
    catalog.insert(QStringLiteral("version"), 1);
    catalog.insert(QStringLiteral("functions"), fns);
    return catalog;
}

} // namespace detail

inline void testCatalogValidation()
{
    // Catalog cap was lifted from 256 to 4096 so the 479+ function catalog loads cleanly.
    const QJsonObject cat500 = detail::makeSyntheticCatalog(500);
    QVERIFY2(validFunctionCatalog(cat500),
             "validFunctionCatalog must accept a 500-function catalog (cap lifted to 4096)");

    // Empty catalog must be rejected.
    QJsonObject emptyCat;
    emptyCat.insert(QStringLiteral("version"), 1);
    emptyCat.insert(QStringLiteral("functions"), QJsonArray{});
    QVERIFY(!validFunctionCatalog(emptyCat));

    // Wrong version must be rejected.
    QJsonObject badVersion = detail::makeSyntheticCatalog(3);
    badVersion.insert(QStringLiteral("version"), 2);
    QVERIFY(!validFunctionCatalog(badVersion));

    // Duplicate function names must be rejected.
    QJsonObject dupCat;
    dupCat.insert(QStringLiteral("version"), 1);
    dupCat.insert(QStringLiteral("functions"), QJsonArray{
        detail::makeCatalogEntry(QStringLiteral("SUM"), QStringLiteral("SUM(value, \u2026)")),
        detail::makeCatalogEntry(QStringLiteral("SUM"), QStringLiteral("SUM(value, \u2026)")),
    });
    QVERIFY(!validFunctionCatalog(dupCat));

    // Missing or empty name / missing required fields must be rejected.
    QJsonObject emptyNameCat;
    emptyNameCat.insert(QStringLiteral("version"), 1);
    emptyNameCat.insert(QStringLiteral("functions"), QJsonArray{
        detail::makeCatalogEntry(QString(), QStringLiteral("BAD()")),
    });
    QVERIFY(!validFunctionCatalog(emptyNameCat));

    QJsonObject missingExamples = detail::makeCatalogEntry(QStringLiteral("FOO"), QStringLiteral("FOO()"));
    missingExamples.remove(QStringLiteral("examples"));
    QJsonObject invalidEntryCat;
    invalidEntryCat.insert(QStringLiteral("version"), 1);
    invalidEntryCat.insert(QStringLiteral("functions"), QJsonArray{missingExamples});
    QVERIFY(!validFunctionCatalog(invalidEntryCat));

    // Exceeding the 4096 upper sanity bound must still be rejected.
    const QJsonObject cat4097 = detail::makeSyntheticCatalog(4097);
    QVERIFY(!validFunctionCatalog(cat4097));
}

inline void testSignatureParsing()
{
    // Zero-arg: TODAY()
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(QStringLiteral("TODAY()"));
        QCOMPARE(spec.functionName, QStringLiteral("TODAY"));
        QVERIFY(spec.params.isEmpty());
        QCOMPARE(spec.requiredCount(), 0);
        QVERIFY(!spec.isVariadic);
        QCOMPARE(spec.rawSignature, QStringLiteral("TODAY()"));
    }

    // Trailing single optional: VLOOKUP
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("VLOOKUP(lookup_value, table_array, col_index_num[, range_lookup])"));
        QCOMPARE(spec.functionName, QStringLiteral("VLOOKUP"));
        QCOMPARE(spec.params.size(), qsizetype(4));
        QCOMPARE(spec.requiredCount(), 3);
        QVERIFY(!spec.isVariadic);
        QCOMPARE(spec.params.at(0).name, QStringLiteral("lookup_value"));
        QVERIFY(!spec.params.at(0).optional);
        QCOMPARE(spec.params.at(1).name, QStringLiteral("table_array"));
        QVERIFY(!spec.params.at(1).optional);
        QCOMPARE(spec.params.at(2).name, QStringLiteral("col_index_num"));
        QVERIFY(!spec.params.at(2).optional);
        QCOMPARE(spec.params.at(3).name, QStringLiteral("range_lookup"));
        QVERIFY(spec.params.at(3).optional);
    }

    // Nested trailing optionals: XLOOKUP
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("XLOOKUP(value, lookup_range, return_range[, if_not_found[, match_mode[, search_mode]]])"));
        QCOMPARE(spec.functionName, QStringLiteral("XLOOKUP"));
        QCOMPARE(spec.params.size(), qsizetype(6));
        QCOMPARE(spec.requiredCount(), 3);
        QVERIFY(!spec.isVariadic);
        QCOMPARE(spec.params.at(0).name, QStringLiteral("value"));
        QCOMPARE(spec.params.at(1).name, QStringLiteral("lookup_range"));
        QCOMPARE(spec.params.at(2).name, QStringLiteral("return_range"));
        QCOMPARE(spec.params.at(3).name, QStringLiteral("if_not_found"));
        QCOMPARE(spec.params.at(4).name, QStringLiteral("match_mode"));
        QCOMPARE(spec.params.at(5).name, QStringLiteral("search_mode"));
        for (int i = 0; i < 3; ++i) {
            QVERIFY(!spec.params.at(i).optional);
        }
        for (int i = 3; i < 6; ++i) {
            QVERIFY(spec.params.at(i).optional);
        }
    }

    // Middle optional: DCOUNT
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("DCOUNT(database, [field], criteria)"));
        QCOMPARE(spec.functionName, QStringLiteral("DCOUNT"));
        QCOMPARE(spec.params.size(), qsizetype(3));
        QCOMPARE(spec.requiredCount(), 2);
        QVERIFY(!spec.isVariadic);
        QCOMPARE(spec.params.at(0).name, QStringLiteral("database"));
        QVERIFY(!spec.params.at(0).optional);
        QCOMPARE(spec.params.at(1).name, QStringLiteral("field"));
        QVERIFY(spec.params.at(1).optional);
        QCOMPARE(spec.params.at(2).name, QStringLiteral("criteria"));
        QVERIFY(!spec.params.at(2).optional);
    }

    // Single variadic with Unicode ellipsis: SUM(value, …)
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("SUM(value, \u2026)"));
        QCOMPARE(spec.functionName, QStringLiteral("SUM"));
        QCOMPARE(spec.params.size(), qsizetype(1));
        QCOMPARE(spec.requiredCount(), 1);
        QVERIFY(spec.isVariadic);
        QCOMPARE(spec.variadicGroupSize, 1);
        QCOMPARE(spec.variadicSeedStart, 0);

        const FunctionParamSpec p0 = spec.paramAt(0);
        const FunctionParamSpec p1 = spec.paramAt(1);
        const FunctionParamSpec p2 = spec.paramAt(2);
        QCOMPARE(p0.name, QStringLiteral("value"));
        QVERIFY(!p0.optional);
        QVERIFY(p0.variadic);
        QCOMPARE(p1.name, QStringLiteral("value2"));
        QVERIFY(p1.optional);
        QVERIFY(p1.variadic);
        QCOMPARE(p2.name, QStringLiteral("value3"));
        QVERIFY(p2.optional);
        QVERIFY(p2.variadic);
    }

    // Single variadic with ASCII ellipsis & numbered seed: MODE(number1[, number2, ...])
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("MODE(number1[, number2, ...])"));
        QCOMPARE(spec.functionName, QStringLiteral("MODE"));
        QCOMPARE(spec.params.size(), qsizetype(2));
        QCOMPARE(spec.requiredCount(), 1);
        QVERIFY(spec.isVariadic);
        QCOMPARE(spec.variadicGroupSize, 1);
        QCOMPARE(spec.variadicSeedStart, 1);

        QCOMPARE(spec.paramAt(0).name, QStringLiteral("number1"));
        QVERIFY(!spec.paramAt(0).optional);
        QCOMPARE(spec.paramAt(1).name, QStringLiteral("number2"));
        QVERIFY(spec.paramAt(1).optional);
        QVERIFY(spec.paramAt(1).variadic);
        QCOMPARE(spec.paramAt(2).name, QStringLiteral("number3"));
        QVERIFY(spec.paramAt(2).optional);
        QVERIFY(spec.paramAt(2).variadic);
        QCOMPARE(spec.paramAt(3).name, QStringLiteral("number4"));
    }

    // Paired variadic (groupSize == 2): SUMIFS
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("SUMIFS(sum_range, range1, criteria1[, range2, criteria2, \u2026])"));
        QCOMPARE(spec.functionName, QStringLiteral("SUMIFS"));
        QCOMPARE(spec.params.size(), qsizetype(5));
        QCOMPARE(spec.requiredCount(), 3);
        QVERIFY(spec.isVariadic);
        QCOMPARE(spec.variadicGroupSize, 2);
        QCOMPARE(spec.variadicSeedStart, 3);

        QCOMPARE(spec.paramAt(5).name, QStringLiteral("range3"));
        QVERIFY(spec.paramAt(5).optional);
        QVERIFY(spec.paramAt(5).variadic);
        QCOMPARE(spec.paramAt(6).name, QStringLiteral("criteria3"));
        QVERIFY(spec.paramAt(6).optional);
        QVERIFY(spec.paramAt(6).variadic);
        QCOMPARE(spec.paramAt(7).name, QStringLiteral("range4"));
        QCOMPARE(spec.paramAt(8).name, QStringLiteral("criteria4"));
    }

    // Paired variadic (groupSize == 2): COUNTIFS
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("COUNTIFS(range1, criteria1[, range2, criteria2, \u2026])"));
        QCOMPARE(spec.functionName, QStringLiteral("COUNTIFS"));
        QCOMPARE(spec.params.size(), qsizetype(4));
        QCOMPARE(spec.requiredCount(), 2);
        QVERIFY(spec.isVariadic);
        QCOMPARE(spec.variadicGroupSize, 2);
        QCOMPARE(spec.variadicSeedStart, 2);

        QCOMPARE(spec.paramAt(4).name, QStringLiteral("range3"));
        QCOMPARE(spec.paramAt(5).name, QStringLiteral("criteria3"));
    }

    // Slash parameter name: AGGREGATE
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("AGGREGATE(function_num, options, ref1[, ref2 / k, \u2026])"));
        QCOMPARE(spec.functionName, QStringLiteral("AGGREGATE"));
        QCOMPARE(spec.params.size(), qsizetype(4));
        QCOMPARE(spec.requiredCount(), 3);
        QVERIFY(spec.isVariadic);
        QCOMPARE(spec.variadicGroupSize, 1);
        QCOMPARE(spec.params.at(0).name, QStringLiteral("function_num"));
        QCOMPARE(spec.params.at(1).name, QStringLiteral("options"));
        QCOMPARE(spec.params.at(2).name, QStringLiteral("ref1"));
        QCOMPARE(spec.params.at(3).name, QStringLiteral("ref2 / k"));
        QVERIFY(spec.params.at(3).optional);
        QVERIFY(spec.params.at(3).variadic);
    }

    // Trailing parameters after ellipsis: LET, LAMBDA, MAP, SWITCH
    {
        const FunctionSignatureSpec letSpec = parseFunctionSignature(
            QStringLiteral("LET(name1, name_value1[, name2, name_value2, \u2026], calculation)"));
        QCOMPARE(letSpec.functionName, QStringLiteral("LET"));
        QCOMPARE(letSpec.params.size(), qsizetype(4));
        QCOMPARE(letSpec.trailingParams.size(), qsizetype(1));
        QCOMPARE(letSpec.trailingParams.at(0).name, QStringLiteral("calculation"));
        QVERIFY(!letSpec.trailingParams.at(0).optional);
        QCOMPARE(letSpec.requiredCount(), 3);
        QVERIFY(letSpec.isVariadic);
        QCOMPARE(letSpec.variadicGroupSize, 2);
        QCOMPARE(letSpec.variadicSeedStart, 2);
        QCOMPARE(letSpec.paramAt(0).name, QStringLiteral("name1"));
        QCOMPARE(letSpec.paramAt(1).name, QStringLiteral("name_value1"));
        QCOMPARE(letSpec.paramAt(2).name, QStringLiteral("name2 / calculation"));
        QCOMPARE(letSpec.paramAt(3).name, QStringLiteral("name_value2"));
        QCOMPARE(letSpec.paramAt(4).name, QStringLiteral("name3 / calculation"));
        QCOMPARE(letSpec.paramAt(5).name, QStringLiteral("name_value3"));

        const FunctionSignatureSpec lambdaSpec = parseFunctionSignature(
            QStringLiteral("LAMBDA([parameter1, \u2026], calculation)"));
        QCOMPARE(lambdaSpec.params.size(), qsizetype(1));
        QCOMPARE(lambdaSpec.trailingParams.size(), qsizetype(1));
        QCOMPARE(lambdaSpec.requiredCount(), 1);
        QVERIFY(lambdaSpec.isVariadic);
        QCOMPARE(lambdaSpec.variadicGroupSize, 1);
        QCOMPARE(lambdaSpec.variadicSeedStart, 0);
        QCOMPARE(lambdaSpec.paramAt(0).name, QStringLiteral("parameter1 / calculation"));
        QCOMPARE(lambdaSpec.paramAt(1).name, QStringLiteral("parameter2 / calculation"));
        QCOMPARE(lambdaSpec.paramAt(2).name, QStringLiteral("parameter3 / calculation"));

        const FunctionSignatureSpec mapSpec = parseFunctionSignature(
            QStringLiteral("MAP(array1[, array2, \u2026], lambda)"));
        QCOMPARE(mapSpec.params.size(), qsizetype(2));
        QCOMPARE(mapSpec.trailingParams.size(), qsizetype(1));
        QCOMPARE(mapSpec.requiredCount(), 2);
        QCOMPARE(mapSpec.paramAt(0).name, QStringLiteral("array1"));
        QCOMPARE(mapSpec.paramAt(1).name, QStringLiteral("array2 / lambda"));
        QCOMPARE(mapSpec.paramAt(2).name, QStringLiteral("array3 / lambda"));

        const FunctionSignatureSpec switchSpec = parseFunctionSignature(
            QStringLiteral("SWITCH(expression, value1, result1[, value2, result2, \u2026][, default])"));
        QCOMPARE(switchSpec.params.size(), qsizetype(5));
        QCOMPARE(switchSpec.trailingParams.size(), qsizetype(1));
        QVERIFY(switchSpec.trailingParams.at(0).optional);
        QCOMPARE(switchSpec.requiredCount(), 3);
        QCOMPARE(switchSpec.variadicGroupSize, 2);
        QCOMPARE(switchSpec.variadicSeedStart, 3);
        QCOMPARE(switchSpec.paramAt(3).name, QStringLiteral("value2 / default"));
        QCOMPARE(switchSpec.paramAt(4).name, QStringLiteral("result2"));
        QCOMPARE(switchSpec.paramAt(5).name, QStringLiteral("value3 / default"));
        QCOMPARE(switchSpec.paramAt(6).name, QStringLiteral("result3"));
    }
}

inline void testFormulaCallContext()
{
    // Unclosed call: =VLOOKUP(
    {
        const QString formula = QStringLiteral("=VLOOKUP(");
        const FormulaCallContext ctx = parseFormulaCallContext(formula, static_cast<int>(formula.size()));
        QVERIFY(ctx.valid());
        QVERIFY(!ctx.inQuotes);
        QCOMPARE(ctx.stack.size(), qsizetype(1));
        QCOMPARE(ctx.innermost().functionName, QStringLiteral("VLOOKUP"));
        QCOMPARE(ctx.innermost().nameStart, 1);
        QCOMPARE(ctx.innermost().openParen, 8);
        QCOMPARE(ctx.innermost().closeParen, -1);
        QCOMPARE(ctx.innermost().activeArgIndex, 0);
        QVERIFY(ctx.innermost().args.isEmpty());
    }

    // Populated call at each argument position
    {
        const QString formula = QStringLiteral("=VLOOKUP(A2, A2:C4, 3, FALSE)");
        const int pos0 = static_cast<int>(formula.indexOf(QStringLiteral("A2"))) + 1;
        const int pos1 = static_cast<int>(formula.indexOf(QStringLiteral("A2:C4"))) + 2;
        const int pos2 = static_cast<int>(formula.indexOf(QStringLiteral("3"))) + 1;
        const int pos3 = static_cast<int>(formula.indexOf(QStringLiteral("FALSE"))) + 2;

        const int positions[4] = {pos0, pos1, pos2, pos3};
        for (int expectedArg = 0; expectedArg < 4; ++expectedArg) {
            const FormulaCallContext ctx = parseFormulaCallContext(formula, positions[expectedArg]);
            QVERIFY(ctx.valid());
            QCOMPARE(ctx.stack.size(), qsizetype(1));
            QCOMPARE(ctx.innermost().functionName, QStringLiteral("VLOOKUP"));
            QCOMPARE(ctx.innermost().activeArgIndex, expectedArg);
            QCOMPARE(ctx.innermost().closeParen, static_cast<int>(formula.size()) - 1);
            QCOMPARE(ctx.innermost().args.size(), qsizetype(4));
            QCOMPARE(ctx.innermost().args.at(0).trimmed, QStringLiteral("A2"));
            QCOMPARE(ctx.innermost().args.at(1).trimmed, QStringLiteral("A2:C4"));
            QCOMPARE(ctx.innermost().args.at(2).trimmed, QStringLiteral("3"));
            QCOMPARE(ctx.innermost().args.at(3).trimmed, QStringLiteral("FALSE"));
        }

        // Past closing paren is outside the call
        const FormulaCallContext afterClose = parseFormulaCallContext(formula, static_cast<int>(formula.size()));
        QVERIFY(!afterClose.valid());
        QVERIFY(afterClose.stack.isEmpty());
    }

    // Nested calls: =IF(SUM(B2:B5)>100, "High", "Low")
    {
        const QString formula = QStringLiteral("=IF(SUM(B2:B5)>100, \"High\", \"Low\")");
        const int cursor = static_cast<int>(formula.indexOf(QStringLiteral("B2:B5"))) + 2;
        const FormulaCallContext ctx = parseFormulaCallContext(formula, cursor);
        QVERIFY(ctx.valid());
        QCOMPARE(ctx.stack.size(), qsizetype(2));
        QCOMPARE(ctx.stack.at(0).functionName, QStringLiteral("IF"));
        QCOMPARE(ctx.stack.at(0).activeArgIndex, 0);
        QCOMPARE(ctx.stack.at(0).args.size(), qsizetype(3));
        QCOMPARE(ctx.stack.at(0).args.at(0).trimmed, QStringLiteral("SUM(B2:B5)>100"));
        QCOMPARE(ctx.stack.at(0).args.at(1).trimmed, QStringLiteral("\"High\""));
        QCOMPARE(ctx.stack.at(0).args.at(2).trimmed, QStringLiteral("\"Low\""));

        QCOMPARE(ctx.stack.at(1).functionName, QStringLiteral("SUM"));
        QCOMPARE(ctx.innermost().functionName, QStringLiteral("SUM"));
        QCOMPARE(ctx.innermost().activeArgIndex, 0);
        QCOMPARE(ctx.innermost().args.size(), qsizetype(1));
        QCOMPARE(ctx.innermost().args.at(0).trimmed, QStringLiteral("B2:B5"));
    }

    // Quoted strings with commas and escaped quotes
    {
        const QString formula = QStringLiteral("=CONCAT(\"a,b\", C1)");
        const int c1Cursor = static_cast<int>(formula.indexOf(QStringLiteral("C1"))) + 1;
        const FormulaCallContext ctx = parseFormulaCallContext(formula, c1Cursor);
        QVERIFY(ctx.valid());
        QCOMPARE(ctx.innermost().functionName, QStringLiteral("CONCAT"));
        QCOMPARE(ctx.innermost().activeArgIndex, 1);
        QCOMPARE(ctx.innermost().args.size(), qsizetype(2));
        QCOMPARE(ctx.innermost().args.at(0).trimmed, QStringLiteral("\"a,b\""));
        QCOMPARE(ctx.innermost().args.at(1).trimmed, QStringLiteral("C1"));

        // Cursor inside quotes must set inQuotes == true and valid() == false
        const int inQuoteCursor = static_cast<int>(formula.indexOf(QStringLiteral("a,b"))) + 1;
        const FormulaCallContext quotedCtx = parseFormulaCallContext(formula, inQuoteCursor);
        QVERIFY(quotedCtx.inQuotes);
        QVERIFY(!quotedCtx.valid());

        // Escaped double quotes ""
        const QString escaped = QStringLiteral("=CONCAT(\"a\"\"b,c\", C1)");
        const int escCursor = static_cast<int>(escaped.indexOf(QStringLiteral("C1"))) + 1;
        const FormulaCallContext escCtx = parseFormulaCallContext(escaped, escCursor);
        QVERIFY(escCtx.valid());
        QCOMPARE(escCtx.innermost().activeArgIndex, 1);
        QCOMPARE(escCtx.innermost().args.size(), qsizetype(2));
        QCOMPARE(escCtx.innermost().args.at(0).trimmed, QStringLiteral("\"a\"\"b,c\""));
        QCOMPARE(escCtx.innermost().args.at(1).trimmed, QStringLiteral("C1"));
    }

    // Array constant braces: commas inside {1,2;3,4} must not split arguments
    {
        const QString formula = QStringLiteral("=SUM({1,2;3,4}, A1)");
        const int a1Cursor = static_cast<int>(formula.indexOf(QStringLiteral("A1"))) + 1;
        const FormulaCallContext ctx = parseFormulaCallContext(formula, a1Cursor);
        QVERIFY(ctx.valid());
        QCOMPARE(ctx.innermost().functionName, QStringLiteral("SUM"));
        QCOMPARE(ctx.innermost().activeArgIndex, 1);
        QCOMPARE(ctx.innermost().args.size(), qsizetype(2));
        QCOMPARE(ctx.innermost().args.at(0).trimmed, QStringLiteral("{1,2;3,4}"));
        QCOMPARE(ctx.innermost().args.at(1).trimmed, QStringLiteral("A1"));

        const int braceCursor = static_cast<int>(formula.indexOf(QStringLiteral("3,4")));
        const FormulaCallContext insideBrace = parseFormulaCallContext(formula, braceCursor);
        QVERIFY(insideBrace.valid());
        QCOMPARE(insideBrace.innermost().activeArgIndex, 0);
        QCOMPARE(insideBrace.innermost().args.size(), qsizetype(2));
    }

    // Non-formula string is invalid
    {
        const FormulaCallContext ctx = parseFormulaCallContext(QStringLiteral("SUM(A1, A2)"), 6);
        QVERIFY(!ctx.valid());
    }
}

inline void testRewriteFormulaCallArguments()
{
    // Filling 3 of 4 VLOOKUP params omits trailing blank optional
    {
        const QString formula = QStringLiteral("=VLOOKUP(");
        const FormulaCallContext ctx = parseFormulaCallContext(formula, static_cast<int>(formula.size()));
        QVERIFY(ctx.valid());

        const QStringList vals = {
            QStringLiteral("A2"),
            QStringLiteral("A2:C4"),
            QStringLiteral("3"),
            QString(),
        };

        int cursorOpen = -1;
        const QString openResult = rewriteFormulaCallArguments(
            formula, ctx.innermost(), vals, /*ensureClosingParen=*/false, 2, &cursorOpen);
        QCOMPARE(openResult, QStringLiteral("=VLOOKUP(A2, A2:C4, 3"));
        QCOMPARE(cursorOpen, static_cast<int>(openResult.size()));

        int cursorClosed = -1;
        const QString closedResult = rewriteFormulaCallArguments(
            formula, ctx.innermost(), vals, /*ensureClosingParen=*/true, 2, &cursorClosed);
        QCOMPARE(closedResult, QStringLiteral("=VLOOKUP(A2, A2:C4, 3)"));
        QCOMPARE(cursorClosed, static_cast<int>(closedResult.size()));
    }

    // Skipping middle optional in XLOOKUP preserves the empty comma slot
    {
        const QString formula = QStringLiteral("=XLOOKUP(");
        const FormulaCallContext ctx = parseFormulaCallContext(formula, static_cast<int>(formula.size()));
        QVERIFY(ctx.valid());

        const QStringList vals = {
            QStringLiteral("A2"),
            QStringLiteral("B2:B10"),
            QStringLiteral("C2:C10"),
            QString(),
            QStringLiteral("2"),
            QString(),
        };

        const QString result = rewriteFormulaCallArguments(
            formula, ctx.innermost(), vals, /*ensureClosingParen=*/true, 4);
        QCOMPARE(result, QStringLiteral("=XLOOKUP(A2, B2:B10, C2:C10, , 2)"));
    }

    // Rewriting inner call preserves outer IF(...) intact
    {
        const QString formula = QStringLiteral("=IF(SUM(B2:B5)>100, \"High\", \"Low\")");
        const int cursor = static_cast<int>(formula.indexOf(QStringLiteral("B2:B5"))) + 2;
        const FormulaCallContext ctx = parseFormulaCallContext(formula, cursor);
        QVERIFY(ctx.valid());
        QCOMPARE(ctx.innermost().functionName, QStringLiteral("SUM"));

        int newCursor = -1;
        const QString updated = rewriteFormulaCallArguments(
            formula,
            ctx.innermost(),
            {QStringLiteral("C2:C10"), QStringLiteral("D2:D10")},
            /*ensureClosingParen=*/false,
            1,
            &newCursor);
        QCOMPARE(updated, QStringLiteral("=IF(SUM(C2:C10, D2:D10)>100, \"High\", \"Low\")"));
        QCOMPARE(newCursor, static_cast<int>(updated.indexOf(QStringLiteral(")>100"))));
    }

    // Cached bounds preserve outer formula suffix across transiently unclosed quotes/parens
    {
        const QString prefix = QStringLiteral("=VLOOKUP(");
        const QString suffix = QStringLiteral(") + 10");
        const QString midQuote = buildFormulaFromCachedBounds(
            prefix, suffix, {QStringLiteral("\"Widget"), QStringLiteral("A2:C4"), QStringLiteral("3"), QStringLiteral("FALSE")}, false, 0);
        QCOMPARE(midQuote, QStringLiteral("=VLOOKUP(\"Widget, A2:C4, 3, FALSE) + 10"));

        const QString closedQuote = buildFormulaFromCachedBounds(
            prefix, suffix, {QStringLiteral("\"Widget\""), QStringLiteral("A2:C4"), QStringLiteral("3"), QStringLiteral("FALSE")}, false, 0);
        QCOMPARE(closedQuote, QStringLiteral("=VLOOKUP(\"Widget\", A2:C4, 3, FALSE) + 10"));

        // Nested unclosed parens are balanced on Apply
        const QString nestedClosed = buildFormulaFromCachedBounds(
            QStringLiteral("=IF(SUM("), QString(), {QStringLiteral("A1"), QStringLiteral("A2")}, true, -1);
        QCOMPARE(nestedClosed, QStringLiteral("=IF(SUM(A1, A2))"));
        QCOMPARE(countUnclosedFormulaParens(nestedClosed), 0);
    }
}

inline void testFormatSignatureHtml()
{
    // Zero-arg signature
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(QStringLiteral("TODAY()"));
        QCOMPARE(formatSignatureHtml(spec, 0), QStringLiteral("<b>TODAY</b>()"));
    }

    // Active parameter highlight and optional brackets
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("VLOOKUP(lookup_value, table_array, col_index_num[, range_lookup])"));
        const QString htmlArg1 = formatSignatureHtml(spec, 1);
        QVERIFY(htmlArg1.startsWith(QStringLiteral("<b>VLOOKUP</b>(")));
        QVERIFY(htmlArg1.contains(QStringLiteral("background-color:#CCFBF1")));
        QVERIFY(htmlArg1.contains(QStringLiteral("&nbsp;table_array&nbsp;</span>")));
        QVERIFY(htmlArg1.contains(QStringLiteral("[range_lookup]")));

        const QString htmlArg3 = formatSignatureHtml(spec, 3);
        QVERIFY(htmlArg3.contains(QStringLiteral("&nbsp;[range_lookup]&nbsp;</span>")));
    }

    // Variadic index clamps onto repeating template group
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("SUMIFS(sum_range, range1, criteria1[, range2, criteria2, \u2026])"));
        const QString htmlRange3 = formatSignatureHtml(spec, 5);
        QVERIFY(htmlRange3.contains(QStringLiteral("&nbsp;[range2]&nbsp;</span>")));
        QVERIFY(htmlRange3.contains(QChar(0x2026)));

        const QString htmlCrit3 = formatSignatureHtml(spec, 6);
        QVERIFY(htmlCrit3.contains(QStringLiteral("&nbsp;[criteria2]&nbsp;</span>")));
    }

    // Trailing parameters after ellipsis render after the ellipsis
    {
        const FunctionSignatureSpec letSpec = parseFunctionSignature(
            QStringLiteral("LET(name1, name_value1[, name2, name_value2, \u2026], calculation)"));
        const QString html = formatSignatureHtml(letSpec, 0);
        const qsizetype ellipsisPos = html.indexOf(QChar(0x2026));
        const qsizetype calcPos = html.indexOf(QStringLiteral("calculation"));
        QVERIFY(ellipsisPos > 0);
        QVERIFY(calcPos > ellipsisPos);

        const FunctionSignatureSpec switchSpec = parseFunctionSignature(
            QStringLiteral("SWITCH(expression, value1, result1[, value2, result2, \u2026][, default])"));
        const QString swHtml = formatSignatureHtml(switchSpec, 1);
        QVERIFY(swHtml.contains(QStringLiteral("[default]")));
        QVERIFY(swHtml.indexOf(QStringLiteral("[default]")) > swHtml.indexOf(QChar(0x2026)));
    }

    // Special HTML characters are escaped cleanly
    {
        const FunctionSignatureSpec spec = parseFunctionSignature(
            QStringLiteral("TEST(a<b, c&d, e>f)"));
        const QString html = formatSignatureHtml(spec, 1);
        QVERIFY(html.contains(QStringLiteral("a&lt;b")));
        QVERIFY(html.contains(QStringLiteral("&nbsp;c&amp;d&nbsp;</span>")));
        QVERIFY(html.contains(QStringLiteral("e&gt;f")));
        QVERIFY(!html.contains(QStringLiteral("a<b")));
        QVERIFY(!html.contains(QStringLiteral("c&d")));
    }
}

inline void testThemeStyleSheetSelectors()
{
    const QString qss = UiTheme::applicationStyleSheet();
    QVERIFY(!qss.isEmpty());
    QVERIFY2(!qss.contains(QStringLiteral("QTableView::item")),
             "Theme QSS must never declare a blanket QTableView::item selector");

    const QStringList requiredSelectors = {
        QStringLiteral("QFrame#functionHelperDialog"),
        QStringLiteral("QWidget#functionHelperHeader"),
        QStringLiteral("QLabel#functionHelperFxBadge"),
        QStringLiteral("QLabel#functionHelperName"),
        QStringLiteral("QLabel#functionHelperCategory"),
        QStringLiteral("QToolButton#functionHelperCloseButton"),
        QStringLiteral("QToolButton[dhBreadcrumb=\"true\"]"),
        QStringLiteral("QScrollArea#functionHelperParams"),
        QStringLiteral("QLabel[dhParamBadge=\"optional\"]"),
        QStringLiteral("QLabel[dhParamBadge=\"required\"]"),
        QStringLiteral("QFrame#functionHelperZeroArgNotice"),
        QStringLiteral("QFrame#functionHelperDocContainer"),
        QStringLiteral("QTextBrowser#functionHelperDocView"),
        QStringLiteral("QWidget#functionHelperFooter"),
        QStringLiteral("QPushButton#functionHelperApplyButton"),
        QStringLiteral("QLabel#functionHelperDisabledNote"),
        QStringLiteral("QDialog#appSettingsDialog"),
        QStringLiteral("QListWidget#settingsCategoryList"),
        QStringLiteral("QWidget#settingsGeneralPage"),
        QStringLiteral("QWidget#settingsFormulasPage"),
        QStringLiteral("QWidget#settingsAppearancePage"),
        QStringLiteral("QFrame#settingsPrimaryCard"),
        QStringLiteral("QFrame#settingsSecondaryCard"),
        QStringLiteral("QLabel#settingsDefaultPill"),
        QStringLiteral("QWidget#settingsFooter"),
        QStringLiteral("QPushButton#settingsCloseButton"),
        QStringLiteral("QPushButton#settingsResetDefaultsButton"),
    };
    for (const QString &sel : requiredSelectors) {
        QVERIFY2(qss.contains(sel),
                 qPrintable(QStringLiteral("Missing expected QSS selector: %1").arg(sel)));
    }
}

inline void runAll()
{
    testCatalogValidation();
    if (QTest::currentTestFailed()) return;
    testSignatureParsing();
    if (QTest::currentTestFailed()) return;
    testFormulaCallContext();
    if (QTest::currentTestFailed()) return;
    testRewriteFormulaCallArguments();
    if (QTest::currentTestFailed()) return;
    testFormatSignatureHtml();
    if (QTest::currentTestFailed()) return;
    testThemeStyleSheetSelectors();
}

} // namespace FunctionHelperSigTests
