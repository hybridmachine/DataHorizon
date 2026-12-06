// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QList>
#include <QRegularExpression>
#include <QString>
#include <QStringList>
#include <QtGlobal>

struct FunctionParamSpec {
    QString name;
    bool optional = false;
    bool variadic = false;
};

struct FunctionSignatureSpec {
    QString functionName;
    QList<FunctionParamSpec> params;
    bool isVariadic = false;
    int variadicGroupSize = 1;
    int variadicSeedStart = -1;
    QString rawSignature;

    int requiredCount() const {
        int count = 0;
        for (const auto &p : params) {
            if (!p.optional) ++count;
        }
        return count;
    }

    FunctionParamSpec paramAt(int index) const {
        if (index < 0) return {};
        if (index < params.size()) return params.at(index);
        if (!isVariadic || variadicSeedStart < 0 || variadicSeedStart >= params.size()) {
            return {QStringLiteral("arg%1").arg(index + 1), true, true};
        }
        const int groupSize = qMax(1, variadicGroupSize);
        const int offsetFromSeed = index - variadicSeedStart;
        const int memberIdx = offsetFromSeed % groupSize;
        const int groupStep = offsetFromSeed / groupSize;
        const int seedIndex = qBound(0, variadicSeedStart + memberIdx, params.size() - 1);
        const QString seedName = params.at(seedIndex).name;

        static const QRegularExpression trailingDigits(QStringLiteral("^(.*?)(\\d+)$"));
        const auto m = trailingDigits.match(seedName);
        QString synthesized;
        if (m.hasMatch()) {
            const int baseNum = m.captured(2).toInt();
            synthesized = m.captured(1) + QString::number(baseNum + groupStep);
        } else {
            synthesized = seedName + QString::number(groupStep + 1);
        }
        return {synthesized, true, true};
    }
};

struct FormulaArgSlice {
    int start = 0;
    int length = 0;
    QString rawText;
    QString trimmed;
};

struct FormulaCallSpan {
    QString functionName;
    int nameStart = -1;
    int openParen = -1;
    int closeParen = -1; // -1 when currently unclosed
    int activeArgIndex = 0;
    QList<FormulaArgSlice> args;
};

struct FormulaCallContext {
    QList<FormulaCallSpan> stack; // Outer-to-inner enclosing calls at cursor
    bool inQuotes = false;

    bool valid() const { return !inQuotes && !stack.isEmpty(); }
    bool hasCalls() const { return !stack.isEmpty(); }
    const FormulaCallSpan &innermost() const { return stack.constLast(); }
};

namespace FunctionSignatureDetail {

inline bool isFunctionNameChar(QChar ch) {
    return ch.isLetterOrNumber() || ch == QLatin1Char('_') || ch == QLatin1Char('.');
}

inline bool isEllipsisToken(const QString &token) {
    const QString t = token.trimmed();
    return t == QLatin1String("...") || t == QString(QChar(0x2026));
}

inline int trailingNumber(const QString &name, QString *prefixOut = nullptr) {
    static const QRegularExpression rx(QStringLiteral("^(.*?)(\\d+)$"));
    const auto m = rx.match(name.trimmed());
    if (!m.hasMatch()) return -1;
    if (prefixOut) *prefixOut = m.captured(1);
    return m.captured(2).toInt();
}

inline QString stripBracketsAndWhitespace(QString s) {
    s = s.trimmed();
    while (s.startsWith(QLatin1Char('[')) || s.startsWith(QLatin1Char(','))) {
        s.remove(0, 1);
        s = s.trimmed();
    }
    while (s.endsWith(QLatin1Char(']')) || s.endsWith(QLatin1Char(','))) {
        s.chop(1);
        s = s.trimmed();
    }
    return s;
}

} // namespace FunctionSignatureDetail

inline FunctionSignatureSpec parseFunctionSignature(const QString &signature) {
    FunctionSignatureSpec spec;
    spec.rawSignature = signature.trimmed();
    const int openIdx = spec.rawSignature.indexOf(QLatin1Char('('));
    if (openIdx <= 0) {
        spec.functionName = spec.rawSignature.toUpper();
        return spec;
    }
    spec.functionName = spec.rawSignature.left(openIdx).trimmed().toUpper();
    int closeIdx = static_cast<int>(spec.rawSignature.lastIndexOf(QLatin1Char(')')));
    if (closeIdx < openIdx) closeIdx = static_cast<int>(spec.rawSignature.size());

    const QString inner = spec.rawSignature.mid(openIdx + 1, closeIdx - openIdx - 1).trimmed();
    if (inner.isEmpty()) return spec;

    struct RawToken {
        QString text;
        bool optional = false;
    };
    QList<RawToken> rawTokens;
    int bracketDepth = 0;
    QString current;
    bool currentOptional = false;

    auto flush = [&]() {
        const QString cleaned = FunctionSignatureDetail::stripBracketsAndWhitespace(current);
        if (!cleaned.isEmpty()) {
            rawTokens.append({cleaned, currentOptional});
        }
        current.clear();
        currentOptional = (bracketDepth > 0);
    };

    for (int i = 0; i < inner.size(); ++i) {
        const QChar ch = inner.at(i);
        if (ch == QLatin1Char('[')) {
            if (!current.trimmed().isEmpty()) {
                flush();
            }
            ++bracketDepth;
            currentOptional = (bracketDepth > 0);
            continue;
        }
        if (ch == QLatin1Char(']')) {
            if (!current.trimmed().isEmpty()) {
                flush();
            }
            bracketDepth = qMax(0, bracketDepth - 1);
            currentOptional = (bracketDepth > 0);
            continue;
        }
        if (ch == QLatin1Char(',')) {
            flush();
            currentOptional = (bracketDepth > 0);
            continue;
        }
        if (current.isEmpty()) {
            currentOptional = (bracketDepth > 0);
        }
        current.append(ch);
    }
    flush();

    int ellipsisParamCount = -1;
    for (const auto &tok : rawTokens) {
        if (FunctionSignatureDetail::isEllipsisToken(tok.text)) {
            spec.isVariadic = true;
            if (ellipsisParamCount < 0) ellipsisParamCount = static_cast<int>(spec.params.size());
            continue;
        }
        // Handle tokens that may have trailing ellipsis glued on, e.g. "number2..."
        QString cleanName = tok.text;
        bool tokenVariadic = false;
        if (cleanName.endsWith(QLatin1String("..."))) {
            cleanName.chop(3);
            cleanName = cleanName.trimmed();
            spec.isVariadic = true;
            tokenVariadic = true;
        } else if (cleanName.endsWith(QChar(0x2026))) {
            cleanName.chop(1);
            cleanName = cleanName.trimmed();
            spec.isVariadic = true;
            tokenVariadic = true;
        }
        if (!cleanName.isEmpty()) {
            spec.params.append({cleanName, tok.optional, tokenVariadic});
            if (tokenVariadic && ellipsisParamCount < 0) {
                ellipsisParamCount = static_cast<int>(spec.params.size());
            }
        }
    }

    if (spec.isVariadic && !spec.params.isEmpty()) {
        const int n = (ellipsisParamCount > 0 && ellipsisParamCount <= static_cast<int>(spec.params.size()))
            ? ellipsisParamCount
            : static_cast<int>(spec.params.size());
        // Detect paired variadic templates like (range1, criteria1[, range2, criteria2, ...])
        // or (logical_test1, value_if_true1[, logical_test2, value_if_true2, ...]).
        if (n >= 2) {
            QString pA, pB;
            const int numA = FunctionSignatureDetail::trailingNumber(spec.params.at(n - 2).name, &pA);
            const int numB = FunctionSignatureDetail::trailingNumber(spec.params.at(n - 1).name, &pB);
            if (numA > 0 && numA == numB && pA != pB) {
                spec.variadicGroupSize = 2;
                spec.variadicSeedStart = n - 2;
                spec.params[n - 2].variadic = true;
                spec.params[n - 1].variadic = true;
            } else {
                spec.variadicGroupSize = 1;
                spec.variadicSeedStart = n - 1;
                spec.params[n - 1].variadic = true;
            }
        } else {
            spec.variadicGroupSize = 1;
            spec.variadicSeedStart = n - 1;
            spec.params[n - 1].variadic = true;
        }
    }

    return spec;
}

inline FormulaCallContext parseFormulaCallContext(const QString &formula, int cursor, bool allowUnclosedQuote = false) {
    FormulaCallContext result;
    if (!formula.startsWith(QLatin1Char('=')) || formula.size() > 65536) {
        return result;
    }
    const int boundedCursor = qBound(1, cursor, formula.size());

    struct OpenFrame {
        bool isFunction = false;
        QString name;
        int nameStart = -1;
        int openParen = -1;
        int activeArgAtCursor = 0;
    };

    QList<OpenFrame> activeFrames;
    QChar quote;
    int braceDepth = 0;

    // Pass 1: Walk from 1 to boundedCursor to capture the enclosing call stack & active arg indices.
    for (int i = 1; i < boundedCursor; ++i) {
        const QChar ch = formula.at(i);
        if (!quote.isNull()) {
            if (ch == quote) {
                if (i + 1 < boundedCursor && formula.at(i + 1) == quote) {
                    ++i;
                } else {
                    quote = QChar();
                }
            }
            continue;
        }
        if (ch == QLatin1Char('"') || ch == QLatin1Char('\'')) {
            quote = ch;
            continue;
        }
        if (ch == QLatin1Char('{')) {
            ++braceDepth;
            continue;
        }
        if (ch == QLatin1Char('}')) {
            braceDepth = qMax(0, braceDepth - 1);
            continue;
        }
        if (braceDepth > 0) continue;

        if (ch == QLatin1Char('(')) {
            int end = i;
            while (end > 1 && formula.at(end - 1).isSpace()) --end;
            int start = end;
            while (start > 1 && FunctionSignatureDetail::isFunctionNameChar(formula.at(start - 1))) --start;
            const QString fn = formula.mid(start, end - start).toUpper();
            const bool isFn = !fn.isEmpty() && !fn.at(0).isDigit();
            activeFrames.append({isFn, isFn ? fn : QString(), isFn ? start : -1, i, 0});
        } else if (ch == QLatin1Char(')')) {
            if (!activeFrames.isEmpty()) activeFrames.removeLast();
        } else if (ch == QLatin1Char(',')) {
            if (!activeFrames.isEmpty() && activeFrames.last().isFunction) {
                ++activeFrames.last().activeArgAtCursor;
            }
        }
    }

    if (!quote.isNull()) {
        result.inQuotes = true;
        if (!allowUnclosedQuote) {
            return result;
        }
    }

    // Helper: parse a single function call's full argument slices and matching closeParen
    auto populateCallSpan = [&](const OpenFrame &frame) -> FormulaCallSpan {
        FormulaCallSpan span;
        span.functionName = frame.name;
        span.nameStart = frame.nameStart;
        span.openParen = frame.openParen;
        span.activeArgIndex = frame.activeArgAtCursor;

        QChar q;
        int parenDepth = 0;
        int bDepth = 0;
        int argStart = frame.openParen + 1;
        bool sawAnyArgChar = false;
        bool sawComma = false;

        int i = frame.openParen + 1;
        for (; i < formula.size(); ++i) {
            const QChar ch = formula.at(i);
            if (!q.isNull()) {
                sawAnyArgChar = true;
                if (ch == q) {
                    if (i + 1 < formula.size() && formula.at(i + 1) == q) {
                        ++i;
                    } else {
                        q = QChar();
                    }
                }
                continue;
            }
            if (ch == QLatin1Char('"') || ch == QLatin1Char('\'')) {
                sawAnyArgChar = true;
                q = ch;
                continue;
            }
            if (ch == QLatin1Char('{')) {
                sawAnyArgChar = true;
                ++bDepth;
                continue;
            }
            if (ch == QLatin1Char('}')) {
                sawAnyArgChar = true;
                bDepth = qMax(0, bDepth - 1);
                continue;
            }
            if (ch == QLatin1Char('(')) {
                sawAnyArgChar = true;
                ++parenDepth;
                continue;
            }
            if (ch == QLatin1Char(')')) {
                if (parenDepth == 0 && bDepth == 0) {
                    span.closeParen = i;
                    break;
                }
                parenDepth = qMax(0, parenDepth - 1);
                continue;
            }
            if (ch == QLatin1Char(',') && parenDepth == 0 && bDepth == 0) {
                const QString raw = formula.mid(argStart, i - argStart);
                span.args.append({argStart, i - argStart, raw, raw.trimmed()});
                argStart = i + 1;
                sawComma = true;
                continue;
            }
            if (!ch.isSpace()) {
                sawAnyArgChar = true;
            }
        }

        const int endPos = (span.closeParen >= 0) ? span.closeParen : formula.size();
        if (sawComma || sawAnyArgChar) {
            const QString raw = formula.mid(argStart, endPos - argStart);
            span.args.append({argStart, endPos - argStart, raw, raw.trimmed()});
        }
        return span;
    };

    for (const auto &frame : activeFrames) {
        if (frame.isFunction) {
            result.stack.append(populateCallSpan(frame));
        }
    }
    return result;
}

inline QString rewriteFormulaCallArguments(const QString &formula,
                                           const FormulaCallSpan &call,
                                           const QStringList &fieldValues,
                                           bool ensureClosingParen = false,
                                           int activeArgIndex = -1,
                                           int *outCursorPos = nullptr) {
    if (call.openParen < 1 || call.openParen >= formula.size()) {
        if (outCursorPos) *outCursorPos = formula.size();
        return formula;
    }

    int lastNonEmpty = static_cast<int>(fieldValues.size()) - 1;
    while (lastNonEmpty >= 0 && fieldValues.at(lastNonEmpty).trimmed().isEmpty()) {
        --lastNonEmpty;
    }

    QStringList kept;
    for (int i = 0; i <= lastNonEmpty; ++i) {
        kept.append(fieldValues.at(i).trimmed());
    }

    QString argList;
    int cursorInArgs = -1;
    for (int i = 0; i < static_cast<int>(kept.size()); ++i) {
        if (i > 0) argList.append(QStringLiteral(", "));
        argList.append(kept.at(i));
        if (i == activeArgIndex) {
            cursorInArgs = static_cast<int>(argList.size());
        }
    }
    if (cursorInArgs < 0) {
        cursorInArgs = static_cast<int>(argList.size());
    }

    const int replaceStart = call.openParen + 1;
    const int replaceEnd = (call.closeParen >= 0) ? call.closeParen : static_cast<int>(formula.size());

    QString updated = formula.left(replaceStart) + argList;
    const int computedCursor = replaceStart + cursorInArgs;
    if (call.closeParen >= 0) {
        updated.append(formula.mid(replaceEnd));
    } else if (ensureClosingParen) {
        updated.append(QLatin1Char(')'));
    }

    if (outCursorPos) {
        const int updatedLen = static_cast<int>(updated.size());
        *outCursorPos = ensureClosingParen ? updatedLen : qBound(replaceStart, computedCursor, updatedLen);
    }
    return updated;
}

inline QString formatSignatureHtml(const FunctionSignatureSpec &spec, int activeArgIndex) {
    if (spec.functionName.isEmpty()) {
        return spec.rawSignature.toHtmlEscaped();
    }
    if (spec.params.isEmpty() && !spec.isVariadic) {
        return QStringLiteral("<b>%1</b>()").arg(spec.functionName.toHtmlEscaped());
    }

    const QString hlOpen = QStringLiteral("<span style=\"background-color:#CCFBF1;color:#0A3644;font-weight:700;\">&nbsp;");
    const QString hlClose = QStringLiteral("&nbsp;</span>");

    int highlightIdx = activeArgIndex;
    if (highlightIdx >= spec.params.size()) {
        if (spec.isVariadic && spec.variadicSeedStart >= 0 && spec.variadicSeedStart < spec.params.size()) {
            const int groupSize = qMax(1, spec.variadicGroupSize);
            highlightIdx = spec.variadicSeedStart + ((highlightIdx - spec.variadicSeedStart) % groupSize);
        } else {
            highlightIdx = -1;
        }
    }

    QString out = QStringLiteral("<b>%1</b>(").arg(spec.functionName.toHtmlEscaped());
    for (int i = 0; i < spec.params.size(); ++i) {
        if (i > 0) out.append(QStringLiteral(", "));
        const auto &p = spec.params.at(i);
        const QString escaped = p.name.toHtmlEscaped();
        const QString formatted = p.optional ? QStringLiteral("[%1]").arg(escaped) : escaped;
        if (i == highlightIdx) {
            out.append(hlOpen + formatted + hlClose);
        } else {
            out.append(formatted);
        }
    }
    if (spec.isVariadic) {
        if (!spec.params.isEmpty()) out.append(QStringLiteral(", "));
        out.append(QStringLiteral("…"));
    }
    out.append(QLatin1Char(')'));
    return out;
}
