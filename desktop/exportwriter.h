// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <QFileInfo>
#include <QJsonObject>
#include <QSaveFile>
#include <QStringList>
#include <filesystem>

namespace ExportWriter {
inline bool sameFile(const QString &left, const QString &right) {
    std::error_code error;
    return std::filesystem::equivalent(QFileInfo(left).filesystemFilePath(),
                                      QFileInfo(right).filesystemFilePath(), error);
}

inline bool conflictsWithNative(QString output, const QString &native) {
    if (output.isEmpty() || native.isEmpty()) return false;
    const QFileInfo source(native);
    const auto matchesSource = [&](const QString &path) {
        return sameFile(path, native) || QFileInfo(path).absoluteFilePath() == source.absoluteFilePath();
    };
    // QSaveFile can follow a final symlink. Check the chosen name as well
    // as each link target, even if the journal does not currently exist.
    static const QStringList suffixes{"-journal", "-wal", "-shm"};
    for (int depth=0; depth<40; ++depth) {
        if (matchesSource(output)) return true;
        for (const auto &suffix : suffixes) {
            if (sameFile(output, native+suffix)) return true;
            if (output.endsWith(suffix, Qt::CaseInsensitive) && matchesSource(output.chopped(suffix.size())))
                return true;
        }
        const QFileInfo entry(output);
        if (!entry.isSymLink()) return false;
        output=entry.symLinkTarget();
        if (output.isEmpty()) return true;
    }
    return true;
}

inline QString conflictMessage() {
    return QStringLiteral("Export destination resolves to the native workbook or one of its SQLite recovery files. Choose another file.");
}

// The sink parameter permits deterministic write/commit failure verification.
template<class Sink>
bool write(const QString &path, const QString &native, const QByteArray &bytes,
           Sink &file, QString &error) {
    if (conflictsWithNative(path,native)) {
        error=conflictMessage();
        return false;
    }
    if (bytes.isEmpty()) { error="Empty or invalid spreadsheet export response; destination retained."; return false; }
    if (!file.open(QIODevice::WriteOnly) || file.write(bytes)!=bytes.size()) {
        error="Spreadsheet destination failed: "+file.errorString();
        return false;
    }
    if (conflictsWithNative(path,native)) {
        error=conflictMessage();
        return false;
    }
    if (!file.commit()) {
        error="Spreadsheet destination failed: "+file.errorString();
        return false;
    }
    return true;
}

inline bool save(const QString &path, const QString &native, const QJsonObject &snapshot, QString &error) {
    const auto bytes=QByteArray::fromBase64(snapshot["file_base64"].toString().toLatin1(),
                                         QByteArray::AbortOnBase64DecodingErrors);
    QSaveFile file(path);
    return write(path,native,bytes,file,error);
}
}
