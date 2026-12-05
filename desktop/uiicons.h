// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QIcon>
#include <QPixmap>
#include <QString>
#include <QStringList>
#include <QtGlobal>

namespace UiIcons {

// Initializes the static-library Qt resource bundle `modern_ui_icons` once.
void ensureResources();

// Returns a cached multi-DPI QIcon loaded from `:/ui-icons/<name>.svg`.
// Returns a null QIcon if the icon does not exist.
QIcon icon(const QString &name);

// Renders `:/ui-icons/<name>.svg` onto a transparent ARGB32 pixmap at the
// requested logical pixel size and device pixel ratio.
QPixmap pixmap(const QString &name, int logicalPx, qreal dpr = 1.0);

// Returns a sorted list of all bundled icon names (without `.svg` extension).
QStringList allIconNames();

} // namespace UiIcons
