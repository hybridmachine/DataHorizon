// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <QRegularExpression>
#include <QString>
#include <QtGlobal>
#include <utility>

// Tracks the most recently inserted click/drag reference so consecutive clicks
// replace it, Shift+Click extends it, and drags update it live (Excel Point mode).
struct FormulaPointSpan {
    bool active = false;
    int start = -1;
    int length = 0;
    QString sheetId;
    int anchorRow = 0; // 1-based source row
    int anchorCol = 0; // 1-based column
    int endRow = 0;
    int endCol = 0;

    void clear() { *this = {}; }
    int end() const { return active ? start + length : -1; }
};

struct FormulaPointSlot {
    enum class Kind {
        None,
        Insert,
        ReplaceSelection,
        ReplaceLive,
        ExtendLive,
        AppendComma
    };
    Kind kind = Kind::None;
    int start = -1;
    int length = 0;
    bool prependComma = false;
    bool afterColon = false;

    bool valid() const { return kind != Kind::None && start >= 1 && length >= 0; }
};

namespace FormulaPointDetail {

struct ScanState {
    bool inQuotes = false;
    bool inFunctionCall = false;
};

inline ScanState scanPrefix(const QString &text, int limit) {
    ScanState state;
    QChar quote;
    QList<bool> parenIsFunction;
    auto nameChar = [](QChar ch) { return ch.isLetterOrNumber() || ch == '_'; };
    for (int i = 1; i < limit; ++i) {
        const QChar ch = text[i];
        if (!quote.isNull()) {
            if (ch == quote) {
                if (i + 1 < limit && text[i + 1] == quote) {
                    ++i;
                } else {
                    quote = QChar();
                }
            }
            continue;
        }
        if (ch == '"' || ch == '\'') {
            quote = ch;
            continue;
        }
        if (ch == '(') {
            int end = i;
            while (end > 1 && text[end - 1].isSpace()) --end;
            int start = end;
            while (start > 1 && nameChar(text[start - 1])) --start;
            parenIsFunction.append(end > start);
        } else if (ch == ')') {
            if (!parenIsFunction.isEmpty()) parenIsFunction.removeLast();
        }
    }
    state.inQuotes = !quote.isNull();
    state.inFunctionCall = !parenIsFunction.isEmpty() && parenIsFunction.last();
    return state;
}

inline QChar previousNonSpace(const QString &text, int pos, int *outIndex = nullptr) {
    int i = pos;
    while (i > 1 && text[i - 1].isSpace()) --i;
    if (outIndex) *outIndex = i;
    return i >= 1 ? text[i - 1] : QChar();
}

inline bool isOperandBoundary(const QString &text, int pos, bool *afterColon = nullptr) {
    int idx = 0;
    const QChar prev = previousNonSpace(text, pos, &idx);
    if (afterColon) *afterColon = (idx > 1 && prev == ':');
    if (idx == 1) return true; // Immediately after leading '='
    return QStringLiteral("(,+-*/^&=<>:").contains(prev);
}

inline QString columnName(int oneBased) {
    QString out;
    int col = oneBased;
    while (col > 0) {
        int rem = (col - 1) % 26;
        out.prepend(QChar('A' + rem));
        col = (col - 1) / 26;
    }
    return out;
}

} // namespace FormulaPointDetail

// Determines whether clicking or dragging on the grid should insert, replace,
// extend, or comma-append a reference in the active formula editor.
inline FormulaPointSlot formulaPointSlot(const QString &text,
                                         int cursor,
                                         int selStart,
                                         int selLength,
                                         const FormulaPointSpan &live = {},
                                         bool shiftHeld = false,
                                         bool ctrlHeld = false,
                                         const QString &targetSheetId = {}) {
    if (!text.startsWith('=') || text.size() > 65536) return {};
    cursor = qBound(0, cursor, int(text.size()));
    if (selLength <= 0) {
        selStart = -1;
        selLength = 0;
    }

    // 1. Live pointed reference span (consecutive clicks replace; Shift extends;
    // Ctrl/Cmd inside a function call appends ",ref").
    if (live.active && live.start >= 1 && live.length > 0 && live.start + live.length <= text.size()) {
        const bool caretAtLiveEnd = (selLength == 0 && cursor == live.start + live.length);
        const bool selMatchesLive = (selLength > 0 && selStart == live.start && selLength == live.length);
        if (caretAtLiveEnd || selMatchesLive) {
            if (ctrlHeld && caretAtLiveEnd) {
                const auto state = FormulaPointDetail::scanPrefix(text, cursor);
                if (!state.inQuotes && state.inFunctionCall) {
                    return {FormulaPointSlot::Kind::AppendComma, cursor, 0, true, false};
                }
            }
            bool afterColon = false;
            FormulaPointDetail::isOperandBoundary(text, live.start, &afterColon);
            if (shiftHeld && !targetSheetId.isEmpty() && targetSheetId == live.sheetId
                && live.anchorRow >= 1 && live.anchorCol >= 1 && !afterColon) {
                return {FormulaPointSlot::Kind::ExtendLive, live.start, live.length, false, false};
            }
            return {FormulaPointSlot::Kind::ReplaceLive, live.start, live.length, false, afterColon};
        }
    }

    // 2. Explicit text selection in the formula editor.
    if (selLength > 0) {
        int start = selStart;
        int length = selLength;
        if (start == 0) {
            start = 1;
            --length;
        }
        if (start < 1 || length <= 0 || start + length > text.size()) return {};
        const auto state = FormulaPointDetail::scanPrefix(text, start);
        if (state.inQuotes) return {};
        bool afterColon = false;
        if (FormulaPointDetail::isOperandBoundary(text, start, &afterColon)) {
            return {FormulaPointSlot::Kind::ReplaceSelection, start, length, false, afterColon};
        }
        return {};
    }

    // 3. Caret with no selection: eligible after '=', operators, '(', ',', ':'.
    if (cursor < 1) return {};
    const auto state = FormulaPointDetail::scanPrefix(text, cursor);
    if (state.inQuotes) return {};
    bool afterColon = false;
    if (FormulaPointDetail::isOperandBoundary(text, cursor, &afterColon)) {
        return {FormulaPointSlot::Kind::Insert, cursor, 0, false, afterColon};
    }

    // 4. Ctrl/Cmd+Click immediately after a completed argument inside a function call.
    if (ctrlHeld && state.inFunctionCall) {
        const QChar prev = FormulaPointDetail::previousNonSpace(text, cursor);
        if (!prev.isNull() && (prev.isLetterOrNumber() || prev == ')' || prev == '"' || prev == '%')) {
            return {FormulaPointSlot::Kind::AppendComma, cursor, 0, true, false};
        }
    }

    return {};
}

inline bool sheetNameNeedsQuotes(const QString &name) {
    if (name.isEmpty()) return true;
    static const QRegularExpression simple(QStringLiteral("^[A-Za-z_][A-Za-z_0-9]*$"));
    if (!simple.match(name).hasMatch()) return true;
    static const QRegularExpression cellLike(QStringLiteral("^([A-Za-z]{1,3})([1-9][0-9]*)$"));
    const auto match = cellLike.match(name);
    if (match.hasMatch()) {
        int col = 0;
        for (const QChar ch : match.captured(1).toUpper()) {
            col = col * 26 + ch.unicode() - 'A' + 1;
        }
        bool ok = false;
        const int row = match.captured(2).toInt(&ok);
        if (ok && col >= 1 && col <= 16384 && row >= 1 && row <= 1048576) return true;
    }
    const QString upper = name.toUpper();
    if (upper == QLatin1String("TRUE") || upper == QLatin1String("FALSE")) return true;
    return false;
}

inline QString formatPointReference(const QString &originSheetId,
                                    const QString &targetSheetId,
                                    const QString &targetSheetName,
                                    int r1,
                                    int c1,
                                    int r2,
                                    int c2) {
    if (r1 < 1 || c1 < 1 || r2 < 1 || c2 < 1) return {};
    if (r1 > r2) std::swap(r1, r2);
    if (c1 > c2) std::swap(c1, c2);
    const QString first = FormulaPointDetail::columnName(c1) + QString::number(r1);
    const QString last = FormulaPointDetail::columnName(c2) + QString::number(r2);
    const QString range = (first == last) ? first : (first + QStringLiteral(":") + last);
    if (targetSheetId.isEmpty() || targetSheetId == originSheetId || targetSheetName.isEmpty()) {
        return range;
    }
    if (sheetNameNeedsQuotes(targetSheetName)) {
        QString escaped = targetSheetName;
        escaped.replace(QLatin1Char('\''), QStringLiteral("''"));
        return QStringLiteral("'") + escaped + QStringLiteral("'!") + range;
    }
    return targetSheetName + QStringLiteral("!") + range;
}

// Returns the unescaped sheet name qualifying the cell immediately before ':',
// or an empty string if the left endpoint is unqualified (origin sheet).
inline QString colonLeftSheetName(const QString &text, int pos) {
    int idx = 0;
    if (FormulaPointDetail::previousNonSpace(text, pos, &idx) != QLatin1Char(':') || idx < 2) {
        return {};
    }
    const QString left = text.left(idx - 1).trimmed();
    static const QRegularExpression leftRef(
        QStringLiteral("(?:(?:'((?:[^']|'')+)'|([A-Za-z_][A-Za-z_0-9]*))!)?\\$?[A-Za-z]{1,3}\\$?[1-9][0-9]*$"));
    const auto match = leftRef.match(left);
    if (!match.hasMatch()) return {};
    if (!match.captured(1).isEmpty()) {
        QString sheet = match.captured(1);
        sheet.replace(QStringLiteral("''"), QStringLiteral("'"));
        return sheet;
    }
    return match.captured(2);
}
