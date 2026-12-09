// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QHash>
#include <QJsonObject>
#include <QPoint>
#include <QRect>
#include <QSize>
#include <QString>

/**
 * @brief Pure helpers over chart specifications in stored (catalog) and input (`chart_create`/`chart_update`) forms.
 * @ingroup desktop_features
 *
 * Contains no widgets and performs no network I/O.
 */
namespace ChartSpec {

/// Rebuilds an input-form spec from a catalog @p chart; returns empty (setting @p reason) if the chart has an issue or broken source.
QJsonObject inputSpec(const QJsonObject &chart,QString *reason=nullptr);
/// Returns `true` if @p chart references a dropped table, column, saved query, or deleted sheet/range.
bool hasBrokenSource(const QJsonObject &chart);
/**
 * @brief Like inputSpec(), but preserves broken sources in stored form (`"broken": true`)
 * so the authoring panel can display and replace them. Returns empty only on a chart issue.
 */
QJsonObject workingSpec(const QJsonObject &chart);
/// Returns `true` when a working spec still contains a stored broken source.
bool holdsBrokenSource(const QJsonObject &spec);
/// Explains why @p chart cannot be drawn, or returns empty for a readable chart.
QString stateReason(const QJsonObject &chart);

/// Returns @p spec converted to chart @p type with companion fields adjusted, or empty (setting @p refusal) if a required X source is missing.
QJsonObject withType(const QJsonObject &spec,const QString &type,QString *refusal=nullptr);
/// Returns `true` if @p type accepts a grouping mode (stacked / clustered).
bool takesGrouping(const QString &type);

/// Converts a catalog stored source object into `chart_create`/`chart_update` input form.
QJsonObject sourceToInput(const QJsonObject &storedSource);
/// Formats a stored source for display (`"Sheet1!A2:A13"`, `"Table.Column"`, or `"Query.Column"`).
QString sourceText(const QJsonObject &storedSource,const QHash<QString,QString> &sheetNames);
/// Formats a range source for a range input field (bare on @p ownSheetId, sheet-qualified otherwise; empty for a broken range without coordinates).
QString rangeText(const QJsonObject &source,const QHash<QString,QString> &sheetNames,const QString &ownSheetId);
/// Constructs an input-form range source JSON object for `[r1..r2] x [c1..c2]` on @p sheetId.
QJsonObject rangeSource(const QString &sheetId,int r1,int c1,int r2,int c2);
/// Parses `"A2:A13"`, `"Sheet1!A2:A13"`, or `"'Q1 Sales'!$A$2:$A$13"` into an input-form @p source object.
bool parseRange(const QString &text,const QHash<QString,QString> &sheetIdsByName,const QString &currentSheetId,QJsonObject *source);

/// Clamps a chart overlay @p size to supported minimum/maximum pixel bounds.
QSize clampSize(QSize size);
/// Computes the resized rectangle from @p start for resize @p handle (`0` top-left, clockwise to `7` left) moved by @p delta.
QRect resized(QRect start,int handle,QPoint delta);

}
