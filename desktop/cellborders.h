// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QColor>
#include <QJsonObject>
#include <QPainter>
#include <QPen>
#include <QStringList>
#include <cmath>

namespace detail {

inline QColor resolveBorderColor(const QJsonObject &style, const QString &sideKey, const QColor &fallback, bool allowSharedFallback = true) {
    const QString specific = style.value(sideKey + QStringLiteral("_color")).toString();
    if (!specific.isEmpty()) {
        const QColor c(specific);
        if (c.isValid()) return c;
    }
    if (allowSharedFallback) {
        const QString shared = style.value(QStringLiteral("border_color")).toString();
        if (!shared.isEmpty()) {
            const QColor c(shared);
            if (c.isValid()) return c;
        }
    }
    return fallback;
}

inline QPen makeBorderPen(const QString &edge, const QColor &color, qreal *widthOut = nullptr) {
    qreal width = 2.0;
    Qt::PenStyle penStyle = Qt::SolidLine;
    QList<qreal> customDash;

    if (edge == QLatin1String("hair")) {
        width = 1.0;
        penStyle = Qt::CustomDashLine;
        customDash = {1.0, 1.0};
    } else if (edge == QLatin1String("thin")) {
        width = 2.0;
        penStyle = Qt::SolidLine;
    } else if (edge == QLatin1String("medium")) {
        width = 3.0;
        penStyle = Qt::SolidLine;
    } else if (edge == QLatin1String("thick")) {
        width = 4.0;
        penStyle = Qt::SolidLine;
    } else if (edge == QLatin1String("double")) {
        width = 1.0;
        penStyle = Qt::SolidLine;
    } else if (edge == QLatin1String("dashed")) {
        width = 2.0;
        penStyle = Qt::DashLine;
    } else if (edge == QLatin1String("dotted")) {
        width = 2.0;
        penStyle = Qt::DotLine;
    } else if (edge == QLatin1String("medium_dashed")) {
        width = 3.0;
        penStyle = Qt::DashLine;
    } else if (edge == QLatin1String("dash_dot")) {
        width = 2.0;
        penStyle = Qt::DashDotLine;
    } else if (edge == QLatin1String("medium_dash_dot")) {
        width = 3.0;
        penStyle = Qt::DashDotLine;
    } else if (edge == QLatin1String("dash_dot_dot")) {
        width = 2.0;
        penStyle = Qt::DashDotDotLine;
    } else if (edge == QLatin1String("medium_dash_dot_dot")) {
        width = 3.0;
        penStyle = Qt::DashDotDotLine;
    } else if (edge == QLatin1String("slant_dash_dot")) {
        width = 2.0;
        penStyle = Qt::CustomDashLine;
        customDash = {5.0, 2.0, 1.5, 2.0};
    }

    if (widthOut) *widthOut = width;
    QPen pen(color, width, penStyle, Qt::FlatCap);
    if (!customDash.isEmpty()) pen.setDashPattern(customDash);
    return pen;
}

inline void drawCardinalEdge(QPainter *painter, const QRect &rect, const QString &side, const QString &edge, const QColor &edgeColor) {
    if (edge == QLatin1String("double")) {
        painter->setPen(QPen(edgeColor, 1.0, Qt::SolidLine, Qt::FlatCap));
        const QRect outer = rect.adjusted(1, 1, -2, -2);
        const QRect inner = rect.adjusted(3, 3, -4, -4);
        if (side == QLatin1String("left")) {
            painter->drawLine(outer.topLeft(), outer.bottomLeft());
            painter->drawLine(inner.topLeft(), inner.bottomLeft());
        } else if (side == QLatin1String("right")) {
            painter->drawLine(outer.topRight(), outer.bottomRight());
            painter->drawLine(inner.topRight(), inner.bottomRight());
        } else if (side == QLatin1String("top")) {
            painter->drawLine(outer.topLeft(), outer.topRight());
            painter->drawLine(inner.topLeft(), inner.topRight());
        } else {
            painter->drawLine(outer.bottomLeft(), outer.bottomRight());
            painter->drawLine(inner.bottomLeft(), inner.bottomRight());
        }
        return;
    }
    qreal width = 2.0;
    painter->setPen(makeBorderPen(edge, edgeColor, &width));
    const int inset = width > 2.0 ? 2 : 1;
    const QRect box = rect.adjusted(inset, inset, -inset - 1, -inset - 1);
    if (side == QLatin1String("left")) painter->drawLine(box.topLeft(), box.bottomLeft());
    else if (side == QLatin1String("right")) painter->drawLine(box.topRight(), box.bottomRight());
    else if (side == QLatin1String("top")) painter->drawLine(box.topLeft(), box.topRight());
    else painter->drawLine(box.bottomLeft(), box.bottomRight());
}

inline void drawDiagonalEdge(QPainter *painter, const QRect &rect, bool down, const QString &edge, const QColor &edgeColor) {
    const QRectF box = QRectF(rect).adjusted(1.5, 1.5, -1.5, -1.5);
    const QPointF p1 = down ? box.topLeft() : box.bottomLeft();
    const QPointF p2 = down ? box.bottomRight() : box.topRight();
    const bool prevAA = painter->testRenderHint(QPainter::Antialiasing);
    painter->setRenderHint(QPainter::Antialiasing, true);
    if (edge == QLatin1String("double")) {
        const qreal dx = p2.x() - p1.x();
        const qreal dy = p2.y() - p1.y();
        const qreal len = std::hypot(dx, dy);
        if (len > 1.0) {
            const qreal nx = -dy / len * 1.5;
            const qreal ny = dx / len * 1.5;
            painter->setPen(QPen(edgeColor, 1.0, Qt::SolidLine, Qt::FlatCap));
            painter->drawLine(p1 + QPointF(nx, ny), p2 + QPointF(nx, ny));
            painter->drawLine(p1 - QPointF(nx, ny), p2 - QPointF(nx, ny));
        }
    } else {
        painter->setPen(makeBorderPen(edge, edgeColor));
        painter->drawLine(p1, p2);
    }
    painter->setRenderHint(QPainter::Antialiasing, prevAA);
}

} // namespace detail

inline void paintCellBorders(QPainter *painter, const QRect &rect, const QJsonObject &style, const QColor &color) {
    if (style.isEmpty()) return;
    painter->save();
    painter->setClipRect(rect);
    painter->setBrush(Qt::NoBrush);
    const QString fallbackEdge = style.value(QStringLiteral("border")).toString() == QLatin1String("box")
        ? QStringLiteral("thin") : QStringLiteral("none");
    for (const auto &side : QStringList{QStringLiteral("left"), QStringLiteral("right"), QStringLiteral("top"), QStringLiteral("bottom")}) {
        const QString key = QStringLiteral("border_") + side;
        const QString edge = style.value(key).toString(fallbackEdge);
        if (edge.isEmpty() || edge == QLatin1String("none")) continue;
        detail::drawCardinalEdge(painter, rect, side, edge, detail::resolveBorderColor(style, key, color));
    }
    for (const bool down : {true, false}) {
        const QString key = down ? QStringLiteral("border_diagonal_down") : QStringLiteral("border_diagonal_up");
        const QString edge = style.value(key).toString(QStringLiteral("none"));
        if (edge.isEmpty() || edge == QLatin1String("none")) continue;
        detail::drawDiagonalEdge(painter, rect, down, edge, detail::resolveBorderColor(style, key, color, false));
    }
    painter->restore();
}
