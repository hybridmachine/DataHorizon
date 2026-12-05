// SPDX-License-Identifier: GPL-3.0-only

#include "uiicons.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QHash>
#include <QImage>
#include <QPainter>
#include <QRectF>
#include <QSvgRenderer>

#include <mutex>

// Q_INIT_RESOURCE expands to an extern declaration that must live in the
// global namespace so static-library linkage resolves qInitResources_*.
static void initModernUiIconsResource()
{
    Q_INIT_RESOURCE(modern_ui_icons);
}

namespace UiIcons {
namespace {

QString resourcePathFor(const QString &name)
{
    return QStringLiteral(":/ui-icons/%1.svg").arg(name);
}

QPixmap renderSvgPixmap(QSvgRenderer &renderer, int logicalPx, qreal dpr)
{
    const qreal safeDpr = (dpr > 0.0) ? dpr : 1.0;
    const int physicalPx = qMax(1, qRound(static_cast<qreal>(logicalPx) * safeDpr));

    QImage image(physicalPx, physicalPx, QImage::Format_ARGB32_Premultiplied);
    image.fill(Qt::transparent);

    {
        QPainter painter(&image);
        painter.setRenderHint(QPainter::Antialiasing, true);
        painter.setRenderHint(QPainter::SmoothPixmapTransform, true);
        renderer.render(&painter, QRectF(0.0, 0.0,
                                         static_cast<qreal>(physicalPx),
                                         static_cast<qreal>(physicalPx)));
    }

    QPixmap pm = QPixmap::fromImage(image);
    pm.setDevicePixelRatio(safeDpr);
    return pm;
}

QHash<QString, QIcon> &iconCache()
{
    static QHash<QString, QIcon> cache;
    return cache;
}

void clearIconCache()
{
    iconCache().clear();
}

void ensureCacheCleanupRegistered()
{
    static std::once_flag cleanupOnce;
    std::call_once(cleanupOnce, [] {
        qAddPostRoutine(clearIconCache);
    });
}

} // namespace

void ensureResources()
{
    static std::once_flag resourceOnce;
    std::call_once(resourceOnce, [] {
        initModernUiIconsResource();
    });
}

QPixmap pixmap(const QString &name, int logicalPx, qreal dpr)
{
    if (name.isEmpty() || logicalPx <= 0) {
        return {};
    }

    ensureResources();
    const QString path = resourcePathFor(name);
    if (!QFile::exists(path)) {
        return {};
    }

    QSvgRenderer renderer(path);
    if (!renderer.isValid()) {
        return {};
    }

    return renderSvgPixmap(renderer, logicalPx, dpr);
}

QIcon icon(const QString &name)
{
    if (name.isEmpty()) {
        return {};
    }

    ensureResources();
    ensureCacheCleanupRegistered();

    auto &cache = iconCache();
    const auto it = cache.constFind(name);
    if (it != cache.constEnd()) {
        return it.value();
    }

    const QString path = resourcePathFor(name);
    if (!QFile::exists(path)) {
        return {};
    }

    QSvgRenderer renderer(path);
    if (!renderer.isValid()) {
        return {};
    }

    constexpr int kLogicalSizes[] = {16, 20, 24, 32};
    constexpr qreal kDevicePixelRatios[] = {1.0, 2.0};
    QIcon built;
    for (const int logicalPx : kLogicalSizes) {
        for (const qreal dpr : kDevicePixelRatios) {
            const QPixmap pm = renderSvgPixmap(renderer, logicalPx, dpr);
            if (!pm.isNull()) {
                built.addPixmap(pm, QIcon::Normal, QIcon::Off);
            }
        }
    }

    if (!built.isNull()) {
        cache.insert(name, built);
    }
    return built;
}

QStringList allIconNames()
{
    ensureResources();
    const QDir dir(QStringLiteral(":/ui-icons"));
    const QStringList files = dir.entryList({QStringLiteral("*.svg")}, QDir::Files, QDir::Name);
    QStringList names;
    names.reserve(files.size());
    for (const QString &file : files) {
        if (file.endsWith(QStringLiteral(".svg"), Qt::CaseInsensitive) && file.size() > 4) {
            names.append(file.chopped(4));
        }
    }
    names.sort();
    return names;
}

} // namespace UiIcons
