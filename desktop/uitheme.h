// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QColor>
#include <QString>

class QWidget;

/**
 * @brief Scoped light-first theme tokens and stylesheet helpers for DataHorizon desktop UI.
 * @ingroup desktop_ui
 */
namespace UiTheme {

/**
 * @brief Semantic color palette tokens for chrome, surfaces, hairlines, and typography.
 * @ingroup desktop_ui
 */
struct PaletteTokens {
    QColor petrolAnchor{0x0A, 0x36, 0x44};
    QColor emerald{0x10, 0xB9, 0x81};
    QColor teal{0x0F, 0x76, 0x6E};
    QColor sapphire{0x25, 0x63, 0xEB};
    QColor amber{0xD9, 0x77, 0x06};
    QColor violet{0x7C, 0x3A, 0xED};
    QColor coral{0xE1, 0x1D, 0x48};
    QColor canvas{0xFF, 0xFF, 0xFF};
    QColor bandSurface{0xF8, 0xFA, 0xFC};
    QColor headerSurface{0xF1, 0xF5, 0xF9};
    QColor hairline{0xE2, 0xE8, 0xF0};
    QColor gridline{0xED, 0xF2, 0xF7};
    QColor inkPrimary{0x0F, 0x17, 0x2A};
    QColor inkSecondary{0x47, 0x55, 0x69};
    QColor inkMuted{0x64, 0x74, 0x8B};
};

/// Returns the light-first semantic palette tokens for DataHorizon.
const PaletteTokens &light();

/**
 * @brief Returns strictly scoped QSS for named DataHorizon modern UI surfaces.
 *
 * Never overrides @ref SheetModel / custom cell paint colors or native Qt dialogs.
 */
QString applicationStyleSheet();

/// Applies the light-first `QPalette` and scoped QSS to @p window.
void apply(QWidget *window);

} // namespace UiTheme
