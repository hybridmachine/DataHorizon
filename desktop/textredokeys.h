// SPDX-License-Identifier: GPL-3.0-only
// Redo keys in text fields. Qt knows only the standard keys of the platform, so another Redo key of the window, such as
// Command+Y, would redo in the sheet while someone types in a panel.
#pragma once
#include "excelkeys.h"
#include "formulaeditor.h"
#include <QAbstractSpinBox>
#include <QComboBox>
#include <QLineEdit>
#include <QPlainTextEdit>
#include <QTextEdit>
#include <functional>

/// Install this on the application: a floating panel does not pass its keys on to the window.
class TextRedoKeys : public QObject {
public:
    using QObject::QObject;
    bool eventFilter(QObject *object, QEvent *event) override {
        if ((event->type() != QEvent::ShortcutOverride && event->type() != QEvent::KeyPress)
            || !ExcelKeys::matches(static_cast<QKeyEvent *>(event), ExcelKeys::Command::Redo)) return false;
        const auto redo = redoOf(object);
        if (!redo) return false;
        if (event->type() == QEvent::KeyPress) redo();
        event->accept();
        return true;
    }
private:
    static std::function<void()> redoOf(QObject *object) {
        // A formula editor does this itself, after the window has seen the key.
        if (dynamic_cast<FormulaLineEdit *>(object)) return {};
        auto *line = qobject_cast<QLineEdit *>(object);
        if (auto *box = qobject_cast<QComboBox *>(object)) line = box->lineEdit();
        else if (auto *spin = qobject_cast<QAbstractSpinBox *>(object)) line = spin->findChild<QLineEdit *>();
        if (editable(line)) return [line] { line->redo(); };
        if (auto *text = qobject_cast<QTextEdit *>(object); editable(text)) return [text] { text->redo(); };
        if (auto *text = qobject_cast<QPlainTextEdit *>(object); editable(text)) return [text] { text->redo(); };
        return {};
    }
    template <typename Text> static bool editable(const Text *text) { return text && text->isEnabled() && !text->isReadOnly(); }
};
