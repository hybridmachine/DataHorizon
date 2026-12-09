// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <QString>

/**
 * @brief Resolved paths and provenance for launching the private DataHorizon Python service.
 * @ingroup desktop_core
 */
struct ServicePaths {
    QString python;        ///< Absolute path to the selected Python 3.11+ interpreter.
    QString launcher;      ///< Absolute path to `datahorizon/launch.py`.
    QString runtimeSource; ///< Origin of @ref python (`"override"`, `"bundled"`, `"development"`, or `"external"`).
    QString error;         ///< Non-empty diagnostic message when the service installation or runtime is incomplete.
    bool developmentFallback = false; ///< `true` when resolved from the source tree in a development build directory.
};

/**
 * @brief Resolves the service launcher and Python interpreter for the running binary.
 * @ingroup desktop_core
 *
 * Installed packages never fall back to compile-time developer source or interpreter paths;
 * if `datahorizon/launch.py` is missing from the installed layout, @ref ServicePaths::error is populated.
 *
 * @param applicationDir Directory containing the `DataHorizon` executable.
 * @param pythonOverride Optional explicit interpreter override (typically from `DATAHORIZON_PYTHON`).
 * @return Resolved @ref ServicePaths struct.
 */
ServicePaths resolveServicePaths(const QString &applicationDir, const QString &pythonOverride = {});
