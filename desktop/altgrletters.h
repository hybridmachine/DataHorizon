// SPDX-License-Identifier: GPL-3.0-only
// Letters that need AltGr, such as the Polish ć or the @ of a German keyboard, in tables and lists.
// Windows reports AltGr as Ctrl+Alt. Text fields of Qt know that, but its tables take such a key for a command and ignore it,
// so the letter would not start an edit.
#pragma once
#include "excelkeys.h"
#include <QAbstractItemView>
#include <QCoreApplication>

/// Install this on the application. It gives a table the letter without Ctrl and Alt.
class AltGrLetters : public QObject {
public:
#ifdef Q_OS_WIN
    static constexpr bool Windows = true;
#else
    static constexpr bool Windows = false;
#endif
    /// @p windows lets tests have the behavior of Windows on any computer.
    explicit AltGrLetters(QObject *parent = nullptr, bool windows = Windows) : QObject(parent), m_windows(windows) {}
    bool eventFilter(QObject *object, QEvent *event) override {
        if (!m_windows || event->type() != QEvent::KeyPress || !qobject_cast<QAbstractItemView *>(object)) return false;
        const auto *key = static_cast<QKeyEvent *>(event);
        constexpr auto altGr = Qt::ControlModifier | Qt::AltModifier;
        const auto text = key->text();
        // Ctrl+Alt with a key that makes no letter stays a command.
        if ((key->modifiers() & (altGr | Qt::MetaModifier)) != altGr || text.isEmpty() || !(text[0].isPrint() || text[0].isSurrogate())) return false;
        QKeyEvent letter(QEvent::KeyPress, key->key(), key->modifiers() & ~altGr, text, key->isAutoRepeat(), static_cast<quint16>(key->count()));
        QCoreApplication::sendEvent(object, &letter);
        return true;
    }
private:
    bool m_windows;
};
