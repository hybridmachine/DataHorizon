// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QSize>
#include <QString>
#include <QWidget>

class QEvent;
class QLabel;
class QPoint;
class QToolButton;
class QTreeWidget;
class QTreeWidgetItem;

class WorkbookNavigator : public QWidget {
    Q_OBJECT
public:
    struct Snapshot {
        QJsonArray sheets;        // [{id, name}]
        QString activeSheetId;
        QJsonArray tables;        // [{id, name, columns: [{name, type, primary_key, foreign_key}]}]
        QJsonArray queries;       // [{id, name}]
        QJsonArray views;         // [{id, name, attention}]
        QJsonObject usedBy;       // table or view ID: [{id, name}] of the views that read it
        QJsonArray modules;       // [{name, approved, rules: [...], macros: [...]}]
        QString activeObjectKind; // "sheet", "table", "query", "view", "module"
        QString activeObjectId;
    };

    explicit WorkbookNavigator(QWidget *parent = nullptr);

    void setSnapshot(const Snapshot &snapshot);
    void clear();
    void setQuickActionsEnabled(bool addSheetEnabled, bool newQueryEnabled, bool newViewEnabled = true);
    bool hasRichObjects() const;
    QSize sizeHint() const override;

signals:
    void sheetActivated(const QString &sheetId);
    void tableActivated(const QString &tableId);
    void queryActivated(const QString &queryId);
    void viewActivated(const QString &viewId);
    void viewEditRequested(const QString &viewId);
    void pythonModuleActivated(const QString &moduleName);
    void addSheetRequested();
    void newQueryRequested();
    void newViewRequested();
    void collapseRequested();

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    void captureExpansionState();
    void captureItemExpansion(const QTreeWidgetItem *item);
    void restoreExpansionState(QTreeWidgetItem *item, bool defaultExpanded);
    bool activateItem(QTreeWidgetItem *item);
    bool emitActivation(const QString &kind, const QString &id);
    void handleItemClicked(QTreeWidgetItem *item, int column);
    void handleItemActivated(QTreeWidgetItem *item, int column);
    void showContextMenu(const QPoint &pos);

    Snapshot m_snapshot;
    QHash<QString, bool> m_expandedState;
    bool m_rebuilding = false;
    bool m_addSheetEnabled = true;
    bool m_newQueryEnabled = true;
    bool m_newViewEnabled = true;

    QWidget *m_header = nullptr;
    QLabel *m_titleLabel = nullptr;
    QToolButton *m_addSheetButton = nullptr;
    QToolButton *m_newQueryButton = nullptr;
    QToolButton *m_newViewButton = nullptr;
    QToolButton *m_collapseButton = nullptr;
    QTreeWidget *m_tree = nullptr;
    QLabel *m_footerLabel = nullptr;
};
