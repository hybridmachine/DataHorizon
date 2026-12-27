// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "exportwriter.h"
#include <QCryptographicHash>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QSet>

namespace CsvExport {
struct Snapshot {
    QByteArray csv;
    QByteArray companion;
};

inline QString digest(const QByteArray &bytes) {
    return QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex());
}

// Check the exact data before showing a review or opening either file.
// A date and a Text cell can have identical bytes in the CSV, so the
// companion carries a separate digest in the response.
inline bool decode(const QJsonObject &result,Snapshot &snapshot) {
    const auto rows=result["rows"].toInt(), columns=result["columns"].toInt();
    const auto report=result["report"].toArray();
    if(rows<1 || columns<1 || qint64(rows)*columns>10000 || report.isEmpty()) return false;
    for(const auto &line:report) if(line.toString().isEmpty()) return false;
    const auto csv=result["csv"].toString().toUtf8();
    if(!csv.endsWith("\r\n") || result["csv_sha256"]!=digest(csv)) return false;
    QByteArray companion;
    if(result.contains("temporal_schema")) {
        const auto schema=result["temporal_schema"].toObject();
        const auto cells=schema["cells"].toArray();
        if(schema.size()!=3 || schema["version"].toInt()!=1 || schema["sha256"]!=result["csv_sha256"]
           || cells.isEmpty() || cells.size()>qint64(rows)*columns) return false;
        QSet<int> seen;
        for(const auto &item:cells) {
            const auto cell=item.toObject();
            const int row=cell["row"].toInt(), col=cell["col"].toInt();
            const auto kind=cell["kind"].toString();
            if(cell.size()!=3 || row<1 || row>rows || col<1 || col>columns
               || (kind!="date" && kind!="time" && kind!="datetime")) return false;
            const int index=(row-1)*columns+col;
            if(seen.contains(index)) return false;
            seen.insert(index);
        }
        // V1 is compact JSON with sorted ASCII keys, strings and small integers.
        companion=QJsonDocument(schema).toJson(QJsonDocument::Compact);
        if(result["temporal_sha256"]!=digest(companion)) return false;
    } else if(!result["temporal_sha256"].isNull()) return false;
    snapshot={csv,companion};
    return true;
}

inline QString invalidSnapshot() {
    return QStringLiteral("Incomplete or inconsistent CSV or date/time companion. No files written. Check the service version and export again.");
}

// Refuse existing companions. Publish the companion first so a failed
// companion write cannot replace a user's existing CSV.
template<class Sink>
bool write(const QString &path,const Snapshot &snapshot,const QString &native,Sink &csv,QString &error) {
    const auto companion=path+".dh-types.json";
    const bool paired=!snapshot.companion.isEmpty();
    const auto available=[&] {
        if(ExportWriter::conflictsWithNative(path,native) || ExportWriter::conflictsWithNative(companion,native)) {
            error=ExportWriter::conflictMessage();
            return false;
        }
        if(QFileInfo::exists(companion) || QFileInfo(companion).isSymLink()) {
            error="Choose another CSV path. Its companion file already exists.";
            return false;
        }
        // QSaveFile follows the link at open. An absent target can be the
        // companion we are about to publish, even through parent aliases.
        // On Windows QFileInfo::exists can report the link itself even
        // when its target is absent. Follow it before publishing either file.
        const QFileInfo destination(path);
        std::error_code ec;
        if(paired && destination.isSymLink() && !std::filesystem::exists(destination.filesystemFilePath(),ec)) {
            error="Choose a CSV file without a dangling symbolic link for a date/time export.";
            return false;
        }
        return true;
    };
    if(snapshot.csv.isEmpty()) { error=invalidSnapshot(); return false; }
    if(!available()) return false;
    if(!csv.open(QIODevice::WriteOnly) || csv.write(snapshot.csv)!=snapshot.csv.size()) {
        error="CSV destination failed: "+csv.errorString();
        return false;
    }
    if(paired) {
        QSaveFile types(companion);
        if(!types.open(QIODevice::WriteOnly) || types.write(snapshot.companion)!=snapshot.companion.size()) {
            error="CSV companion failed: "+types.errorString();
            return false;
        }
        if(!available()) return false;
        if(!types.commit()) { error="CSV companion failed: "+types.errorString(); return false; }
    } else if(!available()) return false;
    if(ExportWriter::conflictsWithNative(path,native)) error=ExportWriter::conflictMessage();
    else if(paired && ExportWriter::sameFile(path,companion)) error="CSV destination points to its date/time companion.";
    else if(!csv.commit()) error="CSV commit failed: "+csv.errorString();
    else return true;
    if(paired) error+="\nCSV was not published. Inspect the saved date/time companion at "+QDir::toNativeSeparators(companion);
    return false;
}

inline bool save(const QString &path,const Snapshot &snapshot,const QString &native,QString &error) {
    QSaveFile csv(path);
    return write(path,snapshot,native,csv,error);
}
}
