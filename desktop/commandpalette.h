// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QAction>
#include <QDialog>
#include <QIcon>
#include <QList>
#include <QPointer>
#include <QString>
#include <functional>

class QEvent;
class QLabel;
class QLineEdit;
class QListWidget;

class CommandPaletteDialog : public QDialog {
    Q_OBJECT
public:
    struct Entry {
        QString id;
        QString label;
        QString category;
        QString shortcutText;
        QIcon icon;
        QPointer<QAction> action;
        std::function<void()> callback;
    };

    explicit CommandPaletteDialog(QWidget *parent = nullptr);

    void setEntries(const QList<Entry> &entries);
    void openPalette();
    static QList<Entry> filterEntries(const QList<Entry> &all, const QString &query);

signals:
    void entryTriggered(const QString &id);

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;
    void changeEvent(QEvent *event) override;

private:
    void rebuildList(const QString &query);
    void triggerCurrentEntry();
    void triggerEntry(const Entry &entry);
    void moveSelection(int delta);
    void positionNearParent();
    void updateSearchIcon();

    QList<Entry> m_allEntries;
    QList<Entry> m_filteredEntries;
    QLineEdit *m_input = nullptr;
    QListWidget *m_list = nullptr;
    QLabel *m_emptyLabel = nullptr;
    QLabel *m_searchIcon = nullptr;
};
