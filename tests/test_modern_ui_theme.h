// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "uiicons.h"
#include "uitheme.h"

#include <QColor>
#include <QIcon>
#include <QImage>
#include <QPalette>
#include <QPixmap>
#include <QScopeGuard>
#include <QString>
#include <QStringList>
#include <QWidget>
#include <QtGlobal>
#include <QtTest>

namespace ModernUiThemeTests {

namespace detail {

inline QStringList *&warningSink()
{
    static QStringList *sink = nullptr;
    return sink;
}

inline QtMessageHandler &previousHandler()
{
    static QtMessageHandler prev = nullptr;
    return prev;
}

inline void captureHandler(QtMsgType type, const QMessageLogContext &ctx, const QString &msg)
{
    if (type == QtWarningMsg || type == QtCriticalMsg) {
        if (QStringList *sink = warningSink()) {
            sink->append(msg);
        }
    }
    if (QtMessageHandler prev = previousHandler()) {
        prev(type, ctx, msg);
    }
}

inline bool hasNonTransparentPixel(const QImage &image)
{
    const QImage rgba = image.convertToFormat(QImage::Format_ARGB32);
    for (int y = 0; y < rgba.height(); ++y) {
        const QRgb *line = reinterpret_cast<const QRgb *>(rgba.constScanLine(y));
        for (int x = 0; x < rgba.width(); ++x) {
            if (qAlpha(line[x]) > 0) {
                return true;
            }
        }
    }
    return false;
}

} // namespace detail

inline void testIconsCatalogAndRendering()
{
    QStringList warnings;
    detail::warningSink() = &warnings;
    detail::previousHandler() = qInstallMessageHandler(detail::captureHandler);
    const auto restoreHandler = qScopeGuard([] {
        qInstallMessageHandler(detail::previousHandler());
        detail::previousHandler() = nullptr;
        detail::warningSink() = nullptr;
    });

    // ensureResources must be safe and idempotent.
    UiIcons::ensureResources();
    UiIcons::ensureResources();

    const QStringList names = UiIcons::allIconNames();
    QVERIFY2(names.size() >= 48,
             qPrintable(QStringLiteral("Expected at least 48 icons, found %1").arg(names.size())));

    QStringList sorted = names;
    sorted.sort();
    QCOMPARE(names, sorted);

    // Representative icons across all 5 semantic domains must be bundled.
    const QStringList requiredNames = {
        QStringLiteral("save"),        QStringLiteral("new_book"),
        QStringLiteral("open_book"),   QStringLiteral("undo"),
        QStringLiteral("redo"),        QStringLiteral("sheet"),
        QStringLiteral("fx"),          QStringLiteral("autosum"),
        QStringLiteral("recalc"),      QStringLiteral("trace_prec"),
        QStringLiteral("trace_dep"),   QStringLiteral("names"),
        QStringLiteral("pick"),        QStringLiteral("paste"),
        QStringLiteral("copy"),        QStringLiteral("cut"),
        QStringLiteral("painter"),     QStringLiteral("borders"),
        QStringLiteral("fill_color"),  QStringLiteral("wrap"),
        QStringLiteral("fill_series"), QStringLiteral("search"),
        QStringLiteral("sort_filter"), QStringLiteral("table"),
        QStringLiteral("relations"),   QStringLiteral("sql"),
        QStringLiteral("import_file"), QStringLiteral("export_file"),
        QStringLiteral("jobs"),        QStringLiteral("python"),
        QStringLiteral("run_macro"),   QStringLiteral("rules"),
        QStringLiteral("approve"),     QStringLiteral("chart_col"),
        QStringLiteral("chart_bar"),   QStringLiteral("chart_line"),
        QStringLiteral("chart_area"),  QStringLiteral("chart_pie"),
        QStringLiteral("chart_scatter"), QStringLiteral("freeze"),
        QStringLiteral("panels"),      QStringLiteral("eye"),
        QStringLiteral("fit_cols"),    QStringLiteral("clear"),
        QStringLiteral("issues"),      QStringLiteral("rows_cols"),
        QStringLiteral("calendar"),    QStringLiteral("portable"),
        QStringLiteral("density"),     QStringLiteral("stop"),
    };
    for (const QString &req : requiredNames) {
        QVERIFY2(names.contains(req),
                 qPrintable(QStringLiteral("Missing required icon: %1").arg(req)));
    }

    for (const QString &name : names) {
        const QIcon ic = UiIcons::icon(name);
        QVERIFY2(!ic.isNull(),
                 qPrintable(QStringLiteral("UiIcons::icon returned null for %1").arg(name)));

        // Second lookup exercises the QIcon cache.
        const QIcon cached = UiIcons::icon(name);
        QVERIFY2(!cached.isNull(),
                 qPrintable(QStringLiteral("Cached UiIcons::icon returned null for %1").arg(name)));

        constexpr int kLogicalSizes[] = {16, 20, 24};
        constexpr qreal kDevicePixelRatios[] = {1.0, 2.0};
        for (const int logicalPx : kLogicalSizes) {
            for (const qreal dpr : kDevicePixelRatios) {
                const QPixmap pm = UiIcons::pixmap(name, logicalPx, dpr);
                QVERIFY2(!pm.isNull(),
                         qPrintable(QStringLiteral("Pixmap null for %1 (%2px @%3x)")
                                        .arg(name).arg(logicalPx).arg(dpr)));
                const int expectedPx = qRound(static_cast<qreal>(logicalPx) * dpr);
                QCOMPARE(pm.width(), expectedPx);
                QCOMPARE(pm.height(), expectedPx);
                QCOMPARE(pm.devicePixelRatio(), dpr);

                const QImage img = pm.toImage();
                QVERIFY(img.hasAlphaChannel());
                QVERIFY2(detail::hasNonTransparentPixel(img),
                         qPrintable(QStringLiteral("Rendered pixmap is empty for %1").arg(name)));
                QCOMPARE(qAlpha(img.pixel(0, 0)), 0);
            }
        }
    }

    // Unknown and invalid arguments must fail cleanly without warnings.
    QVERIFY(UiIcons::icon(QString()).isNull());
    QVERIFY(UiIcons::icon(QStringLiteral("__nonexistent_ui_icon__")).isNull());
    QVERIFY(UiIcons::pixmap(QStringLiteral("__nonexistent_ui_icon__"), 20, 1.0).isNull());
    QVERIFY(UiIcons::pixmap(QStringLiteral("save"), 0, 1.0).isNull());

    QVERIFY2(warnings.isEmpty(),
             qPrintable(QStringLiteral("Unexpected Qt warnings during SVG rendering:\n%1")
                            .arg(warnings.join(QLatin1Char('\n')))));
}

inline void testThemeTokensAndStyleSheet()
{
    const UiTheme::PaletteTokens &t = UiTheme::light();
    QCOMPARE(t.petrolAnchor, QColor(QStringLiteral("#0A3644")));
    QCOMPARE(t.emerald, QColor(QStringLiteral("#10B981")));
    QCOMPARE(t.teal, QColor(QStringLiteral("#0F766E")));
    QCOMPARE(t.sapphire, QColor(QStringLiteral("#2563EB")));
    QCOMPARE(t.amber, QColor(QStringLiteral("#D97706")));
    QCOMPARE(t.violet, QColor(QStringLiteral("#7C3AED")));
    QCOMPARE(t.coral, QColor(QStringLiteral("#E11D48")));
    QCOMPARE(t.canvas, QColor(QStringLiteral("#FFFFFF")));
    QCOMPARE(t.bandSurface, QColor(QStringLiteral("#F8FAFC")));
    QCOMPARE(t.headerSurface, QColor(QStringLiteral("#F1F5F9")));
    QCOMPARE(t.hairline, QColor(QStringLiteral("#E2E8F0")));
    QCOMPARE(t.gridline, QColor(QStringLiteral("#EDF2F7")));
    QCOMPARE(t.inkPrimary, QColor(QStringLiteral("#0F172A")));
    QCOMPARE(t.inkSecondary, QColor(QStringLiteral("#475569")));
    QCOMPARE(t.inkMuted, QColor(QStringLiteral("#64748B")));

    const QString qss = UiTheme::applicationStyleSheet();
    QVERIFY(!qss.isEmpty());
    QVERIFY2(!qss.contains(QStringLiteral("QTableView::item")),
             "Theme QSS must never declare a blanket QTableView::item selector");
    QVERIFY(qss.contains(QStringLiteral("#commandBand")));
    QVERIFY(qss.contains(QStringLiteral("#formulaBarContainer")));
    QVERIFY(qss.contains(QStringLiteral("#workbookNavigator")));
    QVERIFY(qss.contains(QStringLiteral("#inlineBanner")));
    QVERIFY(qss.contains(QStringLiteral("#commandPaletteDialog")));
    QVERIFY(qss.contains(QStringLiteral("QTabBar#sheets")));
    QVERIFY(qss.contains(QStringLiteral("QLabel[dhPillTone")));

    // Null widget must be handled safely.
    UiTheme::apply(nullptr);

    QWidget w;
    UiTheme::apply(&w);
    QVERIFY(!w.styleSheet().isEmpty());
    QCOMPARE(w.palette().color(QPalette::Window), t.bandSurface);
    QCOMPARE(w.palette().color(QPalette::Base), t.canvas);
    QCOMPARE(w.palette().color(QPalette::WindowText), t.inkPrimary);
}

inline void runAll()
{
    testIconsCatalogAndRendering();
    if (QTest::currentTestFailed()) {
        return;
    }
    testThemeTokensAndStyleSheet();
}

} // namespace ModernUiThemeTests
