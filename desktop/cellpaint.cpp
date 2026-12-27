// SPDX-License-Identifier: GPL-3.0-only
#include "cellpaint.h"
#include "sheetmodel.h"

#include <QApplication>
#include <QBrush>
#include <QCache>
#include <QColor>
#include <QFontMetricsF>
#include <QImage>
#include <QJsonArray>
#include <QLinearGradient>
#include <QRadialGradient>
#include <QStyle>
#include <QTableView>
#include <QTextCharFormat>
#include <QTextLayout>
#include <QTextOption>
#include <QVector>
#include <QtMath>
#include <algorithm>
#include <cmath>

namespace {

QImage buildPatternTile(const QString &pattern, const QColor &fg, const QColor &bg) {
    QImage pm(8, 8, QImage::Format_ARGB32_Premultiplied);
    pm.fill(bg.isValid() ? bg : Qt::transparent);
    QPainter p(&pm);
    p.setPen(QPen(fg, 1));
    p.setBrush(Qt::NoBrush);

    if (pattern == QLatin1String("dark_gray")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if ((x + y) % 2 == 0 || (x % 2 == 0 && y % 2 == 0)) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("medium_gray")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if ((x + y) % 2 == 0) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("light_gray")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if ((x % 2 == 0) && (y % 2 == 0)) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("gray125")) {
        for (int y = 0; y < 8; y += 2)
            for (int x = (y % 4 == 0 ? 0 : 2); x < 8; x += 4)
                p.drawPoint(x, y);
    } else if (pattern == QLatin1String("gray0625")) {
        p.drawPoint(0, 0);
        p.drawPoint(4, 4);
    } else if (pattern == QLatin1String("dark_horizontal")) {
        p.fillRect(0, 0, 8, 2, fg);
        p.fillRect(0, 4, 8, 2, fg);
    } else if (pattern == QLatin1String("dark_vertical")) {
        p.fillRect(0, 0, 2, 8, fg);
        p.fillRect(4, 0, 2, 8, fg);
    } else if (pattern == QLatin1String("dark_down")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x - y + 8) % 4) < 2) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("dark_up")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x + y) % 4) < 2) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("dark_grid")) {
        p.fillRect(0, 0, 8, 2, fg);
        p.fillRect(0, 4, 8, 2, fg);
        p.fillRect(0, 0, 2, 8, fg);
        p.fillRect(4, 0, 2, 8, fg);
    } else if (pattern == QLatin1String("dark_trellis")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x - y + 8) % 4) < 2 || ((x + y) % 4) < 2) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("light_horizontal")) {
        p.drawLine(0, 1, 7, 1);
        p.drawLine(0, 5, 7, 5);
    } else if (pattern == QLatin1String("light_vertical")) {
        p.drawLine(1, 0, 1, 7);
        p.drawLine(5, 0, 5, 7);
    } else if (pattern == QLatin1String("light_down")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x - y + 8) % 4) == 0) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("light_up")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x + y) % 4) == 0) p.drawPoint(x, y);
    } else if (pattern == QLatin1String("light_grid")) {
        p.drawLine(0, 1, 7, 1);
        p.drawLine(0, 5, 7, 5);
        p.drawLine(1, 0, 1, 7);
        p.drawLine(5, 0, 5, 7);
    } else if (pattern == QLatin1String("light_trellis")) {
        for (int y = 0; y < 8; ++y)
            for (int x = 0; x < 8; ++x)
                if (((x - y + 8) % 4) == 0 || ((x + y) % 4) == 0) p.drawPoint(x, y);
    } else {
        pm.fill(fg);
    }
    return pm;
}

QImage cachedPatternTile(const QString &pattern, const QColor &fg, const QColor &bg) {
    static QCache<QString, QImage> cache(256);
    const QString key = pattern + QLatin1Char('|') + fg.name(QColor::HexArgb) + QLatin1Char('|') + bg.name(QColor::HexArgb);
    if (auto *img = cache.object(key)) return *img;
    auto *img = new QImage(buildPatternTile(pattern, fg, bg));
    QImage copy = *img;
    cache.insert(key, img, 1);
    return copy;
}

Qt::Alignment resolveAlignment(const QJsonObject &style, const QJsonObject &item) {
    const QString align = style.value(QStringLiteral("align")).toString();
    Qt::Alignment horizontal = Qt::AlignLeft;
    if (align == QLatin1String("center") || align == QLatin1String("center_across")) {
        horizontal = Qt::AlignHCenter;
    } else if (align == QLatin1String("right") || (align.isEmpty() && item.value(QStringLiteral("value")).isDouble())) {
        horizontal = Qt::AlignRight;
    } else if (align == QLatin1String("justify") || align == QLatin1String("distributed")) {
        horizontal = style.value(QStringLiteral("wrap")).toBool() ? Qt::AlignJustify : Qt::AlignLeft;
    }

    const QString valign = style.value(QStringLiteral("valign")).toString();
    Qt::Alignment vertical = Qt::AlignVCenter;
    if (valign == QLatin1String("top")) vertical = Qt::AlignTop;
    else if (valign == QLatin1String("bottom")) vertical = Qt::AlignBottom;
    else if (valign == QLatin1String("middle") || valign == QLatin1String("justify") || valign == QLatin1String("distributed")) vertical = Qt::AlignVCenter;
    return horizontal | vertical;
}

QFont shrinkFontToFit(const QFont &font, const QString &text, qreal maxWidth) {
    if (text.isEmpty() || maxWidth <= 2.0) return font;
    QFontMetricsF fm(font);
    if (fm.horizontalAdvance(text) <= maxWidth) return font;

    const qreal baseSize = font.pointSizeF() > 0.0 ? font.pointSizeF() : qreal(font.pointSize() > 0 ? font.pointSize() : 10);
    qreal lo = qMin(4.0, baseSize);
    qreal hi = baseSize;
    QFont fitted = font;
    for (int iter = 0; iter < 8; ++iter) {
        const qreal mid = (lo + hi) * 0.5;
        QFont candidate = font;
        candidate.setPointSizeF(mid);
        if (QFontMetricsF(candidate).horizontalAdvance(text) <= maxWidth) {
            fitted = candidate;
            lo = mid;
        } else {
            hi = mid;
        }
    }
    fitted.setPointSizeF(lo);
    return fitted;
}

void drawUnderlineDecoration(QPainter *painter, const QRectF &textRect, const QFont &font, const QString &text,
                             Qt::Alignment align, const QString &underline, const QColor &ink) {
    if (underline != QLatin1String("double")
        && underline != QLatin1String("double_accounting")
        && underline != QLatin1String("single_accounting")) {
        return;
    }
    const QFontMetricsF fm(font);
    qreal x1 = textRect.left();
    qreal x2 = textRect.right();
    if (underline == QLatin1String("double")) {
        const qreal textW = qMin(textRect.width(), fm.horizontalAdvance(text));
        if (align & Qt::AlignHCenter) {
            x1 = textRect.center().x() - textW * 0.5;
            x2 = x1 + textW;
        } else if (align & Qt::AlignRight) {
            x2 = textRect.right();
            x1 = x2 - textW;
        } else {
            x1 = textRect.left();
            x2 = x1 + textW;
        }
    }

    qreal baselineY = textRect.center().y() + (fm.ascent() - fm.descent()) * 0.5;
    if (align & Qt::AlignTop) baselineY = textRect.top() + fm.ascent();
    else if (align & Qt::AlignBottom) baselineY = textRect.bottom() - fm.descent();

    const qreal y1 = qMin(textRect.bottom() - 2.5, baselineY + 1.5);
    painter->setPen(QPen(ink, 1.0, Qt::SolidLine, Qt::FlatCap));
    painter->drawLine(QPointF(x1, y1), QPointF(x2, y1));
    if (underline == QLatin1String("double") || underline == QLatin1String("double_accounting")) {
        const qreal y2 = qMin(textRect.bottom() - 0.5, y1 + 2.0);
        painter->drawLine(QPointF(x1, y2), QPointF(x2, y2));
    }
}

void drawDistributedSingleLine(QPainter *painter, const QRectF &textRect, const QFont &font,
                               const QString &text, Qt::Alignment align) {
    const QString trimmed = text.trimmed();
    if (trimmed.isEmpty()) return;
    const QFontMetricsF fm(font);
    const QStringList words = trimmed.split(QLatin1Char(' '), Qt::SkipEmptyParts);
    if (words.size() > 1) {
        qreal totalWords = 0.0;
        for (const auto &w : words) totalWords += fm.horizontalAdvance(w);
        if (totalWords < textRect.width()) {
            const qreal gap = (textRect.width() - totalWords) / qreal(words.size() - 1);
            qreal x = textRect.left();
            for (const auto &w : words) {
                const qreal ww = fm.horizontalAdvance(w);
                painter->drawText(QRectF(x, textRect.top(), ww + 2.0, textRect.height()),
                                  int((align & Qt::AlignVertical_Mask) | Qt::AlignLeft), w);
                x += ww + gap;
            }
            return;
        }
    }
    painter->drawText(textRect, int(align), trimmed);
}

QVector<int> buildCodepointToUtf16Map(const QString &text) {
    QVector<int> map;
    map.reserve(text.size() + 1);
    for (int i = 0; i < text.size(); ) {
        map.append(i);
        if (text.at(i).isHighSurrogate() && i + 1 < text.size() && text.at(i + 1).isLowSurrogate()) {
            i += 2;
        } else {
            ++i;
        }
    }
    map.append(int(text.size()));
    return map;
}

void drawRichTextRuns(QPainter *painter,
                      const QRectF &drawRect,
                      const QFont &baseFont,
                      const QFont &optionFont,
                      const QJsonObject &textStyle,
                      const QString &text,
                      const QJsonArray &runs,
                      Qt::Alignment alignment,
                      bool wrap,
                      int rotation,
                      const QColor &ink,
                      bool selected,
                      bool hasHyperlink,
                      bool defaultBold) {
    QString layoutText = text;
    layoutText.replace(QLatin1Char('\n'), QChar(QChar::LineSeparator));
    const QVector<int> cpMap = buildCodepointToUtf16Map(layoutText);
    const int maxCp = int(cpMap.size()) - 1;
    const int textLen16 = int(layoutText.size());

    struct DoubleUnderlineSpan {
        int start16 = 0;
        int end16 = 0;
        QColor color;
    };
    QList<DoubleUnderlineSpan> doubleUnderlines;

    QList<QTextLayout::FormatRange> formats;
    formats.reserve(runs.size() + 4);

    // Optional cell-level super/subscript format for uncovered gaps between runs.
    const QString cellVertAlign = textStyle.value(QStringLiteral("vert_align")).toString();
    const bool hasCellScript = (cellVertAlign == QLatin1String("superscript")
                                || cellVertAlign == QLatin1String("subscript"));
    const QString cellUnderline = textStyle.value(QStringLiteral("underline")).toString();
    const bool cellHasDoubleUl = (cellUnderline == QLatin1String("double")
                                  || cellUnderline == QLatin1String("double_accounting"));

    auto appendGapFormat = [&](int gapStart16, int gapEnd16) {
        if (gapStart16 >= gapEnd16) return;
        if (cellHasDoubleUl) {
            doubleUnderlines.append(DoubleUnderlineSpan{gapStart16, gapEnd16, ink});
        }
        if (!hasCellScript && !cellHasDoubleUl) return;
        QTextCharFormat gapFmt;
        gapFmt.setFont(baseFont);
        if (cellHasDoubleUl) gapFmt.setFontUnderline(true);
        if (cellVertAlign == QLatin1String("superscript")) {
            gapFmt.setVerticalAlignment(QTextCharFormat::AlignSuperScript);
        } else if (cellVertAlign == QLatin1String("subscript")) {
            gapFmt.setVerticalAlignment(QTextCharFormat::AlignSubScript);
        }
        gapFmt.setForeground(ink);
        QTextLayout::FormatRange gapRange;
        gapRange.start = gapStart16;
        gapRange.length = gapEnd16 - gapStart16;
        gapRange.format = gapFmt;
        formats.append(gapRange);
    };

    int cursor16 = 0;
    for (const QJsonValue &val : runs) {
        const QJsonObject runObj = val.toObject();
        int startCp = runObj.value(QStringLiteral("start")).toInt(-1);
        int endCp = runObj.value(QStringLiteral("end")).toInt(-1);
        if (startCp < 0 || endCp <= startCp) continue;
        startCp = qBound(0, startCp, maxCp);
        endCp = qBound(0, endCp, maxCp);
        if (startCp >= endCp) continue;

        const int start16 = cpMap.at(startCp);
        const int end16 = cpMap.at(endCp);
        if (start16 >= end16) continue;

        if (start16 > cursor16) {
            appendGapFormat(cursor16, start16);
        }
        cursor16 = qMax(cursor16, end16);

        const QJsonObject runStyle = runObj.value(QStringLiteral("style")).toObject();
        QJsonObject mergedStyle = textStyle;
        for (auto it = runStyle.begin(); it != runStyle.end(); ++it) {
            mergedStyle.insert(it.key(), it.value());
        }

        // Pass applyScriptScale = false so QTextCharFormat::AlignSuperScript / AlignSubScript
        // handles script scaling & baseline offset once without double-shrinking.
        QFont runBaseFont = optionFont;
        if (defaultBold && !mergedStyle.contains(QStringLiteral("bold"))) {
            runBaseFont.setBold(true);
        }
        QFont runFont = CellPaint::buildCellFont(runBaseFont, mergedStyle, false);
        if (hasHyperlink && !mergedStyle.contains(QStringLiteral("underline"))) {
            runFont.setUnderline(true);
        }

        QTextCharFormat fmt;
        fmt.setFont(runFont);
        const QString runUl = mergedStyle.value(QStringLiteral("underline")).toString();
        const bool isDoubleUl = (runUl == QLatin1String("double")
                                 || runUl == QLatin1String("double_accounting"));
        if (isDoubleUl) {
            fmt.setFontUnderline(true);
        }
        const QString runVa = mergedStyle.value(QStringLiteral("vert_align")).toString();
        if (runVa == QLatin1String("superscript")) {
            fmt.setVerticalAlignment(QTextCharFormat::AlignSuperScript);
        } else if (runVa == QLatin1String("subscript")) {
            fmt.setVerticalAlignment(QTextCharFormat::AlignSubScript);
        }

        QColor runInk = ink;
        if (!selected && runStyle.contains(QStringLiteral("text_color"))) {
            const QColor runColor(runStyle.value(QStringLiteral("text_color")).toString());
            if (runColor.isValid()) runInk = runColor;
        }
        fmt.setForeground(runInk);

        if (isDoubleUl) {
            doubleUnderlines.append(DoubleUnderlineSpan{start16, end16, runInk});
        }

        QTextLayout::FormatRange range;
        range.start = start16;
        range.length = end16 - start16;
        range.format = fmt;
        formats.append(range);
    }
    if (cursor16 < textLen16) {
        appendGapFormat(cursor16, textLen16);
    }

    QTextLayout layout(layoutText, baseFont);
    layout.setFormats(formats);

    const bool useWrappedAlignment = wrap && rotation == 0;
    QTextOption textOpt(useWrappedAlignment ? (alignment & Qt::AlignHorizontal_Mask) : Qt::AlignLeft);
    textOpt.setWrapMode(useWrappedAlignment ? QTextOption::WrapAtWordBoundaryOrAnywhere : QTextOption::NoWrap);
    layout.setTextOption(textOpt);

    const qreal wrapWidth = qMax(1.0, drawRect.width());
    layout.beginLayout();
    qreal y = 0.0;
    while (true) {
        QTextLine line = layout.createLine();
        if (!line.isValid()) break;
        if (useWrappedAlignment) {
            line.setLineWidth(wrapWidth);
            line.setPosition(QPointF(0.0, y));
        } else if (rotation != 0) {
            line.setPosition(QPointF(-line.naturalTextWidth() * 0.5, y));
        } else {
            qreal lineX = 0.0;
            if (alignment & Qt::AlignHCenter) {
                lineX = (drawRect.width() - line.naturalTextWidth()) * 0.5;
            } else if (alignment & Qt::AlignRight) {
                lineX = drawRect.width() - line.naturalTextWidth();
            }
            line.setPosition(QPointF(lineX, y));
        }
        y += line.height();
    }
    layout.endLayout();

    auto paintDoubleUnderlineStrokes = [&](const QPointF &origin) {
        if (doubleUnderlines.isEmpty()) return;
        for (int li = 0; li < layout.lineCount(); ++li) {
            const QTextLine line = layout.lineAt(li);
            const int lineStart = line.textStart();
            const int lineEnd = lineStart + line.textLength();
            const qreal baselineY = origin.y() + line.position().y() + line.ascent();
            const qreal secondStrokeY = baselineY + 3.0;
            for (const DoubleUnderlineSpan &span : doubleUnderlines) {
                const int segStart = qMax(lineStart, span.start16);
                const int segEnd = qMin(lineEnd, span.end16);
                if (segStart >= segEnd) continue;
                const qreal x1 = origin.x() + line.position().x() + line.cursorToX(segStart);
                const qreal x2 = origin.x() + line.position().x() + line.cursorToX(segEnd);
                if (x2 > x1) {
                    painter->setPen(QPen(span.color, 1.0, Qt::SolidLine, Qt::FlatCap));
                    painter->drawLine(QPointF(x1, secondStrokeY), QPointF(x2, secondStrokeY));
                }
            }
        }
    };

    painter->setPen(ink);
    if (rotation != 0) {
        painter->save();
        painter->translate(drawRect.center());
        painter->rotate(-qreal(rotation));
        const QPointF origin(0.0, -y * 0.5);
        layout.draw(painter, origin);
        paintDoubleUnderlineStrokes(origin);
        painter->restore();
        return;
    }

    qreal topY = drawRect.top() + (drawRect.height() - y) * 0.5;
    if (alignment & Qt::AlignTop) {
        topY = drawRect.top();
    } else if (alignment & Qt::AlignBottom) {
        topY = drawRect.bottom() - y;
    }

    const QPointF origin(drawRect.left(), topY);
    layout.draw(painter, origin);
    paintDoubleUnderlineStrokes(origin);
}

} // namespace

namespace CellPaint {

QFont buildCellFont(const QFont &baseFont, const QJsonObject &style, bool applyScriptScale) {
    QFont font = baseFont;
    if (style.contains(QStringLiteral("font_family"))) {
        const QString family = style.value(QStringLiteral("font_family")).toString();
        if (!family.isEmpty()) font.setFamily(family);
    }
    if (style.contains(QStringLiteral("font_size"))) {
        const double pts = style.value(QStringLiteral("font_size")).toDouble(0.0);
        if (pts > 0.0) font.setPointSizeF(pts);
    }
    if (style.contains(QStringLiteral("bold"))) font.setBold(style.value(QStringLiteral("bold")).toBool());
    if (style.contains(QStringLiteral("italic"))) font.setItalic(style.value(QStringLiteral("italic")).toBool());
    if (style.value(QStringLiteral("strike")).toBool()) font.setStrikeOut(true);

    const QString underline = style.value(QStringLiteral("underline")).toString();
    if (underline == QLatin1String("single")) {
        font.setUnderline(true);
    }

    if (applyScriptScale) {
        const QString vertAlign = style.value(QStringLiteral("vert_align")).toString();
        if (vertAlign == QLatin1String("superscript") || vertAlign == QLatin1String("subscript")) {
            const qreal cur = font.pointSizeF() > 0.0 ? font.pointSizeF() : qreal(font.pointSize() > 0 ? font.pointSize() : 10);
            font.setPointSizeF(qMax(1.0, cur * 0.72));
        }
    }
    return font;
}

bool paintCellFill(QPainter *painter, const QRect &rect, const QJsonObject &style) {
    if (style.isEmpty() || !rect.isValid()) return false;
    if (style.contains(QStringLiteral("fill"))) {
        const QJsonObject fill = style.value(QStringLiteral("fill")).toObject();
        const QString type = fill.value(QStringLiteral("type")).toString();
        if (type == QLatin1String("pattern")) {
            const QString pattern = fill.value(QStringLiteral("pattern")).toString();
            if (pattern.isEmpty() || pattern == QLatin1String("none")) return false;
            const QColor fg(fill.value(QStringLiteral("fg_color")).toString());
            const QColor bg(fill.value(QStringLiteral("bg_color")).toString());
            if (pattern == QLatin1String("solid")) {
                const QColor solid = fg.isValid() ? fg : bg;
                if (solid.isValid()) {
                    painter->fillRect(rect, solid);
                    return true;
                }
                return false;
            }
            const QColor effectiveFg = fg.isValid() ? fg : QColor(Qt::black);
            const QImage tile = cachedPatternTile(pattern, effectiveFg, bg);
            painter->save();
            painter->setClipRect(rect);
            painter->setBrushOrigin(rect.topLeft());
            painter->fillRect(rect, QBrush(tile));
            painter->restore();
            return true;
        }
        if (type == QLatin1String("gradient")) {
            const QJsonArray stops = fill.value(QStringLiteral("stops")).toArray();
            if (stops.size() < 2) return false;
            const QString gradType = fill.value(QStringLiteral("gradient_type")).toString(QStringLiteral("linear"));
            if (gradType == QLatin1String("path")) {
                const double left = fill.value(QStringLiteral("left")).toDouble(0.5);
                const double right = fill.value(QStringLiteral("right")).toDouble(0.5);
                const double top = fill.value(QStringLiteral("top")).toDouble(0.5);
                const double bottom = fill.value(QStringLiteral("bottom")).toDouble(0.5);
                const QPointF center(rect.left() + rect.width() * (left + right) * 0.5,
                                     rect.top() + rect.height() * (top + bottom) * 0.5);
                qreal radius = 1.0;
                for (const QPointF &corner : {QPointF(rect.topLeft()), QPointF(rect.topRight()),
                                              QPointF(rect.bottomLeft()), QPointF(rect.bottomRight())}) {
                    radius = qMax(radius, std::hypot(corner.x() - center.x(), corner.y() - center.y()));
                }
                QRadialGradient grad(center, radius);
                for (const auto &entry : stops) {
                    const auto obj = entry.toObject();
                    const QColor c(obj.value(QStringLiteral("color")).toString());
                    if (c.isValid()) grad.setColorAt(qBound(0.0, obj.value(QStringLiteral("position")).toDouble(), 1.0), c);
                }
                painter->fillRect(rect, grad);
            } else {
                const double deg = fill.value(QStringLiteral("degree")).toDouble(0.0);
                const double rad = qDegreesToRadians(deg);
                const double dx = std::cos(rad);
                const double dy = std::sin(rad);
                const QPointF center = QRectF(rect).center();
                const double halfSpan = 0.5 * (std::abs(dx) * rect.width() + std::abs(dy) * rect.height());
                const QPointF p1(center.x() - dx * halfSpan, center.y() - dy * halfSpan);
                const QPointF p2(center.x() + dx * halfSpan, center.y() + dy * halfSpan);
                QLinearGradient grad(p1, p2);
                for (const auto &entry : stops) {
                    const auto obj = entry.toObject();
                    const QColor c(obj.value(QStringLiteral("color")).toString());
                    if (c.isValid()) grad.setColorAt(qBound(0.0, obj.value(QStringLiteral("position")).toDouble(), 1.0), c);
                }
                painter->fillRect(rect, grad);
            }
            return true;
        }
    }
    const QString bgHex = style.value(QStringLiteral("background")).toString();
    if (!bgHex.isEmpty()) {
        const QColor bg(bgHex);
        if (bg.isValid()) {
            painter->fillRect(rect, bg);
            return true;
        }
    }
    return false;
}

bool needsCustomCellPaint(const QJsonObject &style) {
    if (style.isEmpty()) return false;
    if (style.contains(QStringLiteral("fill"))) return true;
    const QString ul = style.value(QStringLiteral("underline")).toString();
    if (ul == QLatin1String("double") || ul == QLatin1String("double_accounting") || ul == QLatin1String("single_accounting")) {
        return true;
    }
    const QString va = style.value(QStringLiteral("vert_align")).toString();
    if (va == QLatin1String("superscript") || va == QLatin1String("subscript")) return true;
    if (style.value(QStringLiteral("indent")).toInt(0) > 0) return true;
    if (style.value(QStringLiteral("rotation")).toInt(0) != 0) return true;
    if (style.value(QStringLiteral("vertical_text")).toBool()) return true;
    if (style.value(QStringLiteral("shrink_to_fit")).toBool()) return true;
    const QString align = style.value(QStringLiteral("align")).toString();
    if (align == QLatin1String("center_across") || align == QLatin1String("justify")
        || align == QLatin1String("fill") || align == QLatin1String("distributed")) {
        return true;
    }
    return false;
}

bool needsCustomCellPaint(const QJsonObject &style, const QJsonObject &cell) {
    if (needsCustomCellPaint(style)) return true;
    if (cell.isEmpty()) return false;
    if (cell.contains(QStringLiteral("hyperlink")) && cell.value(QStringLiteral("hyperlink")).isObject()) return true;
    if (cell.contains(QStringLiteral("comment")) && cell.value(QStringLiteral("comment")).isObject()) return true;
    if (cell.contains(QStringLiteral("rich_text"))
        && !cell.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty()) {
        return true;
    }
    return false;
}

void paintCellContent(QPainter *painter,
                      const QStyleOptionViewItem &option,
                      const QModelIndex &index,
                      const SheetModel *model,
                      const QJsonObject &style,
                      const QTableView *view,
                      const SheetTablesIndex::CellCue &tableCue) {
    painter->save();
    painter->setClipRect(option.rect);

    const bool selected = (option.state & QStyle::State_Selected) != 0;
    QJsonObject item = index.data(SheetModel::CellRole).toJsonObject();
    QString text = index.data(Qt::DisplayRole).toString();
    QJsonObject textStyle = style;

    // 1. Background / Pattern / Gradient fill (with subtle Excel table fallback cues when no visible fill is painted)
    const bool paintedExplicitFill = paintCellFill(painter, option.rect, style);
    QColor surfaceColor = option.palette.color(QPalette::Base);
    if (paintedExplicitFill) {
        const QString bgHex = style.value(QStringLiteral("background")).toString();
        if (!bgHex.isEmpty()) {
            const QColor explicitBg(bgHex);
            if (explicitBg.isValid()) surfaceColor = explicitBg;
        } else if (style.contains(QStringLiteral("fill"))) {
            const QJsonObject fillObj = style.value(QStringLiteral("fill")).toObject();
            if (fillObj.value(QStringLiteral("pattern")).toString() == QLatin1String("solid")) {
                const QColor fg(fillObj.value(QStringLiteral("fg_color")).toString());
                if (fg.isValid()) surfaceColor = fg;
            }
        }
    }
    bool paintedTableFill = false;
    if (!paintedExplicitFill && tableCue.inTable) {
        const bool dark = surfaceColor.lightness() < 128;
        if (tableCue.isHeader) {
            surfaceColor = dark ? QColor(42, 62, 88) : QColor(232, 239, 248);
            painter->fillRect(option.rect, surfaceColor);
            paintedTableFill = true;
        } else if (tableCue.isTotals) {
            surfaceColor = dark ? QColor(36, 48, 64) : QColor(242, 245, 250);
            painter->fillRect(option.rect, surfaceColor);
            paintedTableFill = true;
        } else if (tableCue.isStripedRow || tableCue.isStripedCol) {
            surfaceColor = dark ? QColor(34, 40, 48) : QColor(246, 249, 253);
            painter->fillRect(option.rect, surfaceColor);
            paintedTableFill = true;
        }
    }
    const auto visuals=item.value("conditional_visuals").toObject();
    const auto bar=visuals["data_bar"].toObject(), icon=visuals["icon"].toObject();
    if (!bar.isEmpty()) {
        QRectF bounds=QRectF(option.rect).adjusted(2,3,-2,-3);
        const qreal origin=bar["zero"].toDouble(), end=bar["end"].toDouble();
        QColor tint(bar["color"].toString());
        tint.setAlpha(150);
        painter->fillRect(QRectF(bounds.left()+qMin(origin,end)*bounds.width(),bounds.top(),
                                 qAbs(origin-end)*bounds.width(),bounds.height()),tint);
        if (!bar["show_value"].toBool(true)) text.clear();
    }
    bool lightSelectedSurface = false;
    if (selected) {
        QColor hi = option.palette.color(QPalette::Highlight);
        const bool translucent = paintedExplicitFill || paintedTableFill || !bar.isEmpty();
        hi.setAlpha(translucent ? 105 : 220);
        painter->fillRect(option.rect, hi);
        const qreal a = hi.alphaF();
        const QColor composited = QColor::fromRgbF(
            float(hi.redF() * a + surfaceColor.redF() * (1.0 - a)),
            float(hi.greenF() * a + surfaceColor.greenF() * (1.0 - a)),
            float(hi.blueF() * a + surfaceColor.blueF() * (1.0 - a)));
        surfaceColor = composited;
        if (translucent) {
            lightSelectedSurface = composited.lightness() >= 140;
        }
    }

    // Subtle table structural rules (header divider, totals top rule, and outer frame)
    if (tableCue.inTable) {
        const QColor accent = option.palette.color(QPalette::Highlight);
        QColor frame = accent;
        frame.setAlpha(110);
        painter->setPen(QPen(frame, 1.0));
        if (tableCue.isHeader) {
            QColor headerRule = accent;
            headerRule.setAlpha(180);
            painter->setPen(QPen(headerRule, 1.5));
            painter->drawLine(option.rect.bottomLeft(), option.rect.bottomRight());
            painter->setPen(QPen(frame, 1.0));
        }
        if (tableCue.isTotals) {
            QColor totalsRule = accent;
            totalsRule.setAlpha(170);
            painter->setPen(QPen(totalsRule, 1.5));
            painter->drawLine(option.rect.topLeft(), option.rect.topRight());
            painter->setPen(QPen(frame, 1.0));
        }
        if (tableCue.topEdge && !tableCue.isTotals) painter->drawLine(option.rect.topLeft(), option.rect.topRight());
        if (tableCue.bottomEdge && !tableCue.isHeader) painter->drawLine(option.rect.bottomLeft(), option.rect.bottomRight());
        if (tableCue.leftEdge) painter->drawLine(option.rect.topLeft(), option.rect.bottomLeft());
        if (tableCue.rightEdge) painter->drawLine(option.rect.topRight(), option.rect.bottomRight());
    }

    // Capture the painted cell's own comment before center_across replaces `item` with the anchor cell.
    const QJsonObject commentObj = item.value(QStringLiteral("comment")).toObject();
    const bool hasComment = item.contains(QStringLiteral("comment")) && !commentObj.isEmpty();
    const bool commentResolved = hasComment && commentObj.value(QStringLiteral("resolved")).toBool(false);

    // 2. Center across selection (cross-column centering over contiguous empty center_across cells)
    const qreal rightPad = tableCue.hasFilterChevron ? 20.0 : 4.0;
    QRectF drawRect = QRectF(option.rect).adjusted(4.0, 2.0, -rightPad, -2.0);
    if (!icon.isEmpty()) {
        painter->save();
        const QString set=icon["set"].toString();
        const int level=icon["index"].toInt(), count=qMax(3,set.left(1).toInt());
        const qreal strength=qreal(level)/(count-1);
        const qreal side=qMax(0.0,qMin(16.0,qMin(drawRect.height(),drawRect.width())));
        const QRectF box(drawRect.left(),drawRect.center().y()-side/2,side,side);
        painter->setRenderHint(QPainter::Antialiasing);
        painter->setPen(QPen(surfaceColor.lightness()>128?Qt::black:Qt::white,0.7));
        painter->setBrush(QColor::fromHsvF(float(strength/3),0.8,0.86));
        if(set.contains("Arrows")) {
            painter->translate(box.center());
            painter->rotate(180*(1-strength));
            painter->scale(side,side);
            painter->setPen(Qt::NoPen);
            painter->drawPolygon(QPolygonF{{0,-.48},{.45,0},{.17,0},{.17,.44},{-.17,.44},{-.17,0},{-.45,0}});
        } else if(set.contains("Flags")) {
            painter->drawLine(box.topLeft(),box.bottomLeft());
            painter->drawRect(box.adjusted(0,0,-1,-side*.4));
        } else {
            painter->drawEllipse(box.adjusted(1,1,-1,-1));
            if(set.contains("Symbols")) painter->drawText(box,Qt::AlignCenter,QStringList{"×","!","✓"}.value(level));
        }
        painter->restore();
        drawRect.adjust(side+3,0,0,0);
        if (!icon["show_value"].toBool(true)) text.clear();
    }
    bool centerAcrossSpan = false;
    if (style.value(QStringLiteral("align")).toString() == QLatin1String("center_across")
        && model && !model->projected() && view && index.isValid()) {
        const int row = index.row();
        const int col = index.column();
        int anchorCol = col;
        if (text.isEmpty()) {
            // Walk left to find an anchor non-empty center_across cell in loaded tiles.
            for (int c = col - 1; c >= 0 && (col - c) <= 64; --c) {
                const QModelIndex probe = model->index(row, c);
                if (!model->hasDisplayTile(probe)) { anchorCol = -1; break; }
                const QJsonObject pStyle = model->displayEffectiveStyle(probe);
                if (pStyle.value(QStringLiteral("align")).toString() != QLatin1String("center_across")) {
                    anchorCol = -1;
                    break;
                }
                const QString pText = probe.data(Qt::DisplayRole).toString();
                if (!pText.isEmpty()) {
                    anchorCol = c;
                    text = pText;
                    textStyle = pStyle;
                    item = probe.data(SheetModel::CellRole).toJsonObject();
                    break;
                }
            }
            if (anchorCol == col) anchorCol = -1;
        }
        if (anchorCol >= 0 && !text.isEmpty()) {
            int endCol = anchorCol;
            const int maxCols = model->columnCount();
            for (int c = anchorCol + 1; c < maxCols && (c - anchorCol) <= 64; ++c) {
                const QModelIndex probe = model->index(row, c);
                if (!model->hasDisplayTile(probe)) break;
                const QJsonObject pStyle = model->displayEffectiveStyle(probe);
                if (pStyle.value(QStringLiteral("align")).toString() != QLatin1String("center_across")) break;
                if (!probe.data(Qt::DisplayRole).toString().isEmpty()) break;
                endCol = c;
            }
            if (endCol > anchorCol) {
                qreal leftOffset = 0.0;
                for (int c = anchorCol; c < col; ++c) leftOffset += view->columnWidth(c);
                qreal totalWidth = 0.0;
                for (int c = anchorCol; c <= endCol; ++c) totalWidth += view->columnWidth(c);
                drawRect = QRectF(option.rect.left() - leftOffset + 4.0, option.rect.top() + 2.0,
                                  qMax(0.0, totalWidth - 4.0 - rightPad), option.rect.height() - 4.0);
                centerAcrossSpan = true;
            }
        }
    }

    const bool hasHyperlink = item.contains(QStringLiteral("hyperlink")) && item.value(QStringLiteral("hyperlink")).isObject();
    const QJsonArray richRuns = item.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray();
    const bool hasRichText = !richRuns.isEmpty() && item.value(QStringLiteral("kind")).toString() == QLatin1String("text");

    if (text.isEmpty() && !tableCue.hasFilterChevron && !hasComment) {
        painter->restore();
        return;
    }

    if (!text.isEmpty()) {
    // 3. Ink color
    const bool darkSurface = surfaceColor.lightness() < 128;
    QColor ink = option.palette.color(selected && !lightSelectedSurface ? QPalette::HighlightedText : QPalette::Text);
    if (selected && lightSelectedSurface && ink.lightness() > 140) {
        ink = QColor(Qt::black);
    }
    if (!selected) {
        if (item.contains(QStringLiteral("error"))) {
            ink = QColor(QStringLiteral("#b3261e"));
        } else if (textStyle.contains(QStringLiteral("text_color"))) {
            const QColor custom(textStyle.value(QStringLiteral("text_color")).toString());
            if (custom.isValid()) ink = custom;
        } else if (hasHyperlink) {
            ink = darkSurface ? QColor(QStringLiteral("#8AB4F8")) : QColor(QStringLiteral("#0B57D0"));
        }
    }
    painter->setPen(ink);

    // 4. Font & Alignment
    const bool useRichText = hasRichText
        && !textStyle.value(QStringLiteral("vertical_text")).toBool()
        && textStyle.value(QStringLiteral("align")).toString() != QLatin1String("fill");
    QFont font = buildCellFont(option.font, textStyle, !useRichText);
    const bool defaultBold = (tableCue.isHeader || tableCue.isTotals) && !textStyle.contains(QStringLiteral("bold"));
    if (defaultBold) {
        font.setBold(true);
    }
    if (hasHyperlink && !textStyle.contains(QStringLiteral("underline"))) {
        font.setUnderline(true);
    }
    const bool wrap = textStyle.value(QStringLiteral("wrap")).toBool();
    const int indent = textStyle.value(QStringLiteral("indent")).toInt(0);
    const int rotation = textStyle.value(QStringLiteral("rotation")).toInt(0);
    const bool verticalText = textStyle.value(QStringLiteral("vertical_text")).toBool();
    const bool shrink = textStyle.value(QStringLiteral("shrink_to_fit")).toBool();
    const QString alignName = textStyle.value(QStringLiteral("align")).toString();
    const QString vertAlign = textStyle.value(QStringLiteral("vert_align")).toString();
    const QString underline = textStyle.value(QStringLiteral("underline")).toString();

    const Qt::Alignment alignment = resolveAlignment(textStyle, item);
    if (!centerAcrossSpan && indent > 0) {
        const qreal pad = qMin(drawRect.width() * 0.6, qreal(indent * 10));
        if (alignment & Qt::AlignRight) drawRect.adjust(0.0, 0.0, -pad, 0.0);
        else drawRect.adjust(pad, 0.0, 0.0, 0.0);
    }

    if (!useRichText) {
        if (vertAlign == QLatin1String("superscript")) {
            drawRect.translate(0.0, -qMax(2.0, drawRect.height() * 0.16));
        } else if (vertAlign == QLatin1String("subscript")) {
            drawRect.translate(0.0, qMax(2.0, drawRect.height() * 0.16));
        }
    }

    // 5. Render text according to rich-text runs or orientation / special alignment
    if (useRichText) {
        drawRichTextRuns(painter, drawRect, font, option.font, textStyle, text, richRuns,
                         alignment, wrap, rotation, ink, selected, hasHyperlink, defaultBold);
    } else if (verticalText) {
        QString stacked;
        const qsizetype limit = qMin<qsizetype>(text.size(), 256);
        stacked.reserve(limit * 2);
        for (qsizetype i = 0; i < limit; ++i) {
            if (i > 0) stacked.append(QLatin1Char('\n'));
            stacked.append(text.at(i));
        }
        painter->setFont(font);
        painter->drawText(drawRect, int(Qt::AlignHCenter | (alignment & Qt::AlignVertical_Mask)), stacked);
    } else if (rotation != 0) {
        painter->setFont(font);
        painter->save();
        painter->translate(drawRect.center());
        painter->rotate(-qreal(rotation));
        const QFontMetricsF fm(font);
        const qreal tw = fm.horizontalAdvance(text) + 6.0;
        const qreal th = fm.height() + 4.0;
        painter->drawText(QRectF(-tw * 0.5, -th * 0.5, tw, th), Qt::AlignCenter, text);
        painter->restore();
    } else if (alignName == QLatin1String("fill")) {
        painter->setFont(font);
        const QFontMetricsF fm(font);
        const qreal unitW = fm.horizontalAdvance(text);
        QString repeated = text;
        if (unitW > 0.5 && drawRect.width() > unitW) {
            const int reps = qMin(256, int(std::ceil(drawRect.width() / unitW)) + 1);
            repeated = text.repeated(reps);
        }
        painter->drawText(drawRect, int(Qt::AlignLeft | (alignment & Qt::AlignVertical_Mask)), repeated);
        drawUnderlineDecoration(painter, drawRect, font, repeated, alignment, underline, ink);
    } else if (alignName == QLatin1String("distributed") && !wrap) {
        painter->setFont(font);
        drawDistributedSingleLine(painter, drawRect, font, text, alignment);
        drawUnderlineDecoration(painter, drawRect, font, text, alignment, underline, ink);
    } else {
        if (shrink && !wrap) {
            font = shrinkFontToFit(font, text, drawRect.width());
        }
        painter->setFont(font);
        const int flags = int(alignment) | (wrap ? Qt::TextWordWrap : 0);
        painter->drawText(drawRect, flags, text);
        drawUnderlineDecoration(painter, drawRect, font, text, alignment, underline, ink);
    }
    } // end if (!text.isEmpty())

    // 6. AutoFilter dropdown chevron cue
    if (tableCue.hasFilterChevron && option.rect.width() >= 18 && option.rect.height() >= 14) {
        const int sz = qMin(13, option.rect.height() - 4);
        const QRect badge(option.rect.right() - sz - 3, option.rect.center().y() - sz / 2, sz, sz);
        const QColor accent = option.palette.color(QPalette::Highlight);
        QColor bg = tableCue.hasActiveFilter ? accent : option.palette.color(QPalette::Button);
        if (!tableCue.hasActiveFilter) bg.setAlpha(210);
        QColor border = tableCue.hasActiveFilter ? accent : option.palette.color(QPalette::Mid);
        painter->setRenderHint(QPainter::Antialiasing, true);
        painter->setPen(QPen(border, 1.0));
        painter->setBrush(bg);
        painter->drawRoundedRect(QRectF(badge).adjusted(0.5, 0.5, -0.5, -0.5), 2.0, 2.0);
        const QColor triColor = tableCue.hasActiveFilter
            ? option.palette.color(QPalette::HighlightedText)
            : option.palette.color(QPalette::ButtonText);
        painter->setPen(Qt::NoPen);
        painter->setBrush(triColor);
        const qreal cx = badge.center().x() + 0.5;
        const qreal cy = badge.center().y() + 0.5;
        QPolygonF tri;
        tri << QPointF(cx - 3.0, cy - 1.5) << QPointF(cx + 3.0, cy - 1.5) << QPointF(cx, cy + 2.2);
        painter->drawPolygon(tri);
    }

    // 7. Comment top-right 6 px corner triangle indicator (unresolved vs resolved)
    if (hasComment && option.rect.width() >= 8 && option.rect.height() >= 8) {
        const bool darkSurface = surfaceColor.lightness() < 128;
        const QColor triColor = commentResolved
            ? (darkSurface ? QColor(QStringLiteral("#6EE7B7")) : QColor(QStringLiteral("#2E7D32")))
            : (darkSurface ? QColor(QStringLiteral("#A78BFA")) : QColor(QStringLiteral("#6D28D9")));
        constexpr qreal kTriSize = 6.0;
        const qreal right = option.rect.right() + 1.0;
        const qreal top = option.rect.top();
        QPolygonF corner;
        corner << QPointF(right - kTriSize, top)
               << QPointF(right, top)
               << QPointF(right, top + kTriSize);
        painter->setRenderHint(QPainter::Antialiasing, false);
        painter->setPen(Qt::NoPen);
        painter->setBrush(triColor);
        painter->drawPolygon(corner);
    }

    painter->restore();
}

} // namespace CellPaint
