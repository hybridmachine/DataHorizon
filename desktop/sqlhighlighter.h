// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <QColor>
#include <QFont>
#include <QPlainTextEdit>
#include <QRegularExpression>
#include <QSyntaxHighlighter>
#include <QTextCharFormat>

// Lightweight display-only SQLite SQL syntax highlighter calibrated for the
// dark-navy (#0B1924) query editor surface.
class SqlSyntaxHighlighter : public QSyntaxHighlighter {
public:
    explicit SqlSyntaxHighlighter(QTextDocument *document) : QSyntaxHighlighter(document) {
        auto makeFormat = [](const QColor &color, bool bold = false, bool italic = false) {
            QTextCharFormat fmt;
            fmt.setForeground(color);
            if (bold) {
                fmt.setFontWeight(QFont::Bold);
            }
            fmt.setFontItalic(italic);
            return fmt;
        };

        m_keyword = makeFormat(QColor(0x60, 0xA5, 0xFA), true);
        m_function = makeFormat(QColor(0x34, 0xD3, 0x99), true);
        m_parameter = makeFormat(QColor(0xFB, 0xBF, 0x24), true);
        m_number = makeFormat(QColor(0xFB, 0x92, 0x3C));
        m_identifier = makeFormat(QColor(0xC4, 0xB5, 0xFD));
        m_string = makeFormat(QColor(0x86, 0xEF, 0xAC));
        m_comment = makeFormat(QColor(0x64, 0x74, 0x8B), false, true);

        static const QStringList keywords{
            QStringLiteral("SELECT"), QStringLiteral("DISTINCT"), QStringLiteral("ALL"),
            QStringLiteral("FROM"), QStringLiteral("WHERE"), QStringLiteral("AS"),
            QStringLiteral("JOIN"), QStringLiteral("INNER"), QStringLiteral("LEFT"),
            QStringLiteral("RIGHT"), QStringLiteral("FULL"), QStringLiteral("OUTER"),
            QStringLiteral("CROSS"), QStringLiteral("NATURAL"), QStringLiteral("ON"),
            QStringLiteral("USING"), QStringLiteral("GROUP"), QStringLiteral("BY"),
            QStringLiteral("HAVING"), QStringLiteral("ORDER"), QStringLiteral("ASC"),
            QStringLiteral("DESC"), QStringLiteral("NULLS"), QStringLiteral("FIRST"),
            QStringLiteral("LAST"), QStringLiteral("LIMIT"), QStringLiteral("OFFSET"),
            QStringLiteral("WITH"), QStringLiteral("RECURSIVE"), QStringLiteral("UNION"),
            QStringLiteral("INTERSECT"), QStringLiteral("EXCEPT"), QStringLiteral("VALUES"),
            QStringLiteral("CASE"), QStringLiteral("WHEN"), QStringLiteral("THEN"),
            QStringLiteral("ELSE"), QStringLiteral("END"), QStringLiteral("AND"),
            QStringLiteral("OR"), QStringLiteral("NOT"), QStringLiteral("IN"),
            QStringLiteral("IS"), QStringLiteral("NULL"), QStringLiteral("BETWEEN"),
            QStringLiteral("LIKE"), QStringLiteral("GLOB"), QStringLiteral("EXISTS"),
            QStringLiteral("CAST"), QStringLiteral("COLLATE"), QStringLiteral("OVER"),
            QStringLiteral("PARTITION"), QStringLiteral("WINDOW"), QStringLiteral("FILTER"),
            QStringLiteral("TRUE"), QStringLiteral("FALSE"),
            // Managed SQL change (DML) keywords. REPLACE stays a function when
            // followed by "(", which the function pass below re-formats.
            QStringLiteral("INSERT"), QStringLiteral("INTO"), QStringLiteral("UPDATE"),
            QStringLiteral("SET"), QStringLiteral("DELETE"), QStringLiteral("CONFLICT"),
            QStringLiteral("DO"), QStringLiteral("NOTHING"), QStringLiteral("REPLACE"),
            QStringLiteral("RETURNING"), QStringLiteral("EXCLUDED")
        };
        static const QStringList functions{
            QStringLiteral("COUNT"), QStringLiteral("SUM"), QStringLiteral("AVG"),
            QStringLiteral("MIN"), QStringLiteral("MAX"), QStringLiteral("ROUND"),
            QStringLiteral("ABS"), QStringLiteral("COALESCE"), QStringLiteral("IFNULL"),
            QStringLiteral("NULLIF"), QStringLiteral("LOWER"), QStringLiteral("UPPER"),
            QStringLiteral("LENGTH"), QStringLiteral("SUBSTR"), QStringLiteral("SUBSTRING"),
            QStringLiteral("TRIM"), QStringLiteral("LTRIM"), QStringLiteral("RTRIM"),
            QStringLiteral("REPLACE"), QStringLiteral("INSTR"), QStringLiteral("TYPEOF"),
            QStringLiteral("TOTAL"), QStringLiteral("GROUP_CONCAT"), QStringLiteral("DATE"),
            QStringLiteral("TIME"), QStringLiteral("DATETIME"), QStringLiteral("STRFTIME"),
            QStringLiteral("PRINTF"), QStringLiteral("JSON"), QStringLiteral("JSON_EXTRACT")
        };

        m_keywords = QRegularExpression(
            QStringLiteral("\\b(?:") + keywords.join(QLatin1Char('|')) + QStringLiteral(")\\b"),
            QRegularExpression::CaseInsensitiveOption);
        m_functions = QRegularExpression(
            QStringLiteral("\\b(?:") + functions.join(QLatin1Char('|')) + QStringLiteral(")\\b(?=\\s*\\()"),
            QRegularExpression::CaseInsensitiveOption);
        m_parameters = QRegularExpression(QStringLiteral(":[A-Za-z_][A-Za-z0-9_]*"));
        m_numbers = QRegularExpression(QStringLiteral("\\b[0-9]+(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\\b"));
    }

protected:
    void highlightBlock(const QString &text) override {
        for (auto it = m_keywords.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_keyword);
        }
        for (auto it = m_functions.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_function);
        }
        for (auto it = m_numbers.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_number);
        }
        for (auto it = m_parameters.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_parameter);
        }

        // Scan strings, double-quoted identifiers, and comments left-to-right so
        // keywords/parameters inside quotes or comments are formatted accurately.
        // Block state 1 carries an open /* ... */ block comment across lines.
        const int length = static_cast<int>(text.size());
        int pos = 0;
        bool inBlockComment = (previousBlockState() == 1);
        setCurrentBlockState(0);

        while (pos < length) {
            if (inBlockComment) {
                const int end = static_cast<int>(text.indexOf(QStringLiteral("*/"), pos));
                if (end < 0) {
                    setFormat(pos, length - pos, m_comment);
                    setCurrentBlockState(1);
                    return;
                }
                setFormat(pos, end + 2 - pos, m_comment);
                pos = end + 2;
                inBlockComment = false;
                continue;
            }

            const QChar ch = text[pos];
            if (ch == u'-' && pos + 1 < length && text[pos + 1] == u'-') {
                setFormat(pos, length - pos, m_comment);
                return;
            }
            if (ch == u'/' && pos + 1 < length && text[pos + 1] == u'*') {
                const int end = static_cast<int>(text.indexOf(QStringLiteral("*/"), pos + 2));
                if (end < 0) {
                    setFormat(pos, length - pos, m_comment);
                    setCurrentBlockState(1);
                    return;
                }
                setFormat(pos, end + 2 - pos, m_comment);
                pos = end + 2;
                continue;
            }
            if (ch == u'\'' || ch == u'"') {
                const QTextCharFormat &fmt = (ch == u'\'') ? m_string : m_identifier;
                int end = pos + 1;
                while (end < length) {
                    if (text[end] == ch) {
                        if (end + 1 < length && text[end + 1] == ch) {
                            end += 2;
                            continue;
                        }
                        ++end;
                        break;
                    }
                    ++end;
                }
                setFormat(pos, end - pos, fmt);
                pos = end;
                continue;
            }
            ++pos;
        }
    }

private:
    QTextCharFormat m_keyword, m_function, m_parameter, m_number, m_identifier, m_string, m_comment;
    QRegularExpression m_keywords, m_functions, m_parameters, m_numbers;
};

/// The look of every SQL editor. It has its own dark surface, so it is the same in light and dark themes.
inline QString sqlEditorStyle(const QString &selector) {
    return selector+QStringLiteral("{background-color:#0B1924;color:#E2E8F0;border:1px solid #1E293B;border-radius:7px;padding:6px 8px;"
        "selection-background-color:#1D4ED8;selection-color:#FFFFFF;}")
        +selector+QStringLiteral(":focus{border-color:#60A5FA;}");
}

/// Converts a position that the service counts in characters to one that Qt counts in UTF-16 units.
inline int sqlOffset(const QString &sql,int characters) {
    int at=0;
    while(characters-->0 && at<sql.size())at+=sql.at(at).isHighSurrogate() && at+1<sql.size()?2:1;
    return at;
}

/// Puts the cursor where the service found a problem.
inline void showSqlPosition(QPlainTextEdit *editor,int characters) {
    auto cursor=editor->textCursor();cursor.setPosition(sqlOffset(editor->toPlainText(),characters));
    editor->setTextCursor(cursor);editor->centerCursor();editor->setFocus(Qt::OtherFocusReason);
}
