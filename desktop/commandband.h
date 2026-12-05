// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QAction>
#include <QHash>
#include <QList>
#include <QPointer>
#include <QSize>
#include <QString>
#include <QWidget>

class QBoxLayout;
class QButtonGroup;
class QEvent;
class QFrame;
class QHBoxLayout;
class QLabel;
class QResizeEvent;
class QStackedWidget;
class QTabBar;
class QToolButton;

class CommandBand : public QWidget {
    Q_OBJECT

public:
    enum class Density { Expanded, Compact, Hidden };
    Q_ENUM(Density)

    enum class WorkspaceMode { Sheets, TablesAndSql };
    Q_ENUM(WorkspaceMode)

    enum class PrimaryTab { Home, Insert, Formulas, Data, Python, View };
    Q_ENUM(PrimaryTab)

    enum class ContextTab { None, ChartDesign, TableAndSql };
    Q_ENUM(ContextTab)

    struct ActionSet {
        QHash<QString, QAction *> byKey;
    };

    explicit CommandBand(QWidget *parent = nullptr);

    void bindActions(const ActionSet &actions);
    void setWorkbookInfo(const QString &title, const QString &storagePill, bool readOnly);

    void setWorkspaceMode(WorkspaceMode mode);
    WorkspaceMode workspaceMode() const;

    void setContextTab(ContextTab ctx, bool autoSwitch = true);
    ContextTab contextTab() const;

    void setDensity(Density density);
    Density density() const;
    void cycleDensity();

    void setPythonApprovalBadge(const QString &text, bool approved);
    void setCalculationBadge(const QString &text, bool fresh);

    void setChartTypeControlsEnabled(bool enabled);
    void setActiveChartType(const QString &type);
    void setQuickAccessEnabled(bool saveEnabled, bool undoRedoEnabled);
    void setRelationalCommandsEnabled(bool enabled);
    void setSheetCommandsEnabled(bool enabled);
    void setViewDocksGroupEnabled(bool enabled);
    void setWorkspaceModeSwitchEnabled(bool enabled);

    void setActiveTab(PrimaryTab tab);
    int currentTabIndex() const;
    QSize minimumSizeHint() const override;

signals:
    void workspaceModeRequested(WorkspaceMode mode);
    void commandPaletteRequested();
    void densityChanged(Density density);
    void chartTypeQuickRequested(const QString &type);

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;
    void changeEvent(QEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;

private:
    struct ActionSlot {
        QString actionKey;
        QString fallbackIcon;
        QString fallbackLabel;
        QToolButton *button = nullptr;
        QPointer<QAction> boundAction;
        bool isPrimary = true;
        bool isQuickAccess = false;
    };

    struct SecondaryPair {
        QWidget *container = nullptr;
        QBoxLayout *layout = nullptr;
        QList<QToolButton *> buttons;
    };

    struct BandGroup {
        QWidget *container = nullptr;
        QHBoxLayout *layout = nullptr;
        QFrame *leadingDivider = nullptr;
        QList<QWidget *> trackedItems;
    };

    struct ActionSpec {
        QString key;
        QString fallbackIcon;
        QString fallbackLabel;
    };

    void buildHeader();
    void buildPages();
    QWidget *createScrollablePage(QWidget *&contentOut, QHBoxLayout *&layoutOut);
    BandGroup &addGroup(int pageIndex, QWidget *pageContent, QHBoxLayout *pageLayout,
                        bool withLeadingDivider);
    QToolButton *addPrimaryAction(BandGroup &group, int pageIndex, const ActionSpec &spec);
    void addSecondaryPair(BandGroup &group, int pageIndex, const QList<ActionSpec> &specs);
    QToolButton *addBuiltInPrimaryButton(BandGroup &group, const QString &objectName,
                                         const QString &iconName, const QString &label,
                                         const QString &accessibleName);

    void updateBrandIcon();
    void updateContextTone();
    void updateDensityControls();
    void updateWorkbookTitleMaxWidth();
    void updateResponsiveHeader();
    void applyBandDensity(Density effectiveDensity);
    void updateGroupVisibility();
    int stackIndexForTab(int tabIndex) const;
    void onCurrentTabChanged(int index);
    void onTabBarClicked(int index);

    static constexpr int kPrimaryTabCount = 6;
    static constexpr int kPageChartDesign = 6;
    static constexpr int kPageTableAndSql = 7;
    static constexpr int kTotalPageCount = 8;

    QWidget *m_header = nullptr;
    QLabel *m_brandIconLabel = nullptr;
    QWidget *m_quickSaveHost = nullptr;
    QWidget *m_quickHistoryHost = nullptr;
    QFrame *m_quickAccessDivider = nullptr;
    QLabel *m_workbookTitleLabel = nullptr;
    QLabel *m_workbookStoragePill = nullptr;
    QTabBar *m_tabBar = nullptr;
    QToolButton *m_paletteButton = nullptr;
    QFrame *m_modeSwitchContainer = nullptr;
    QButtonGroup *m_modeButtonGroup = nullptr;
    QToolButton *m_modeSheetsButton = nullptr;
    QToolButton *m_modeSqlButton = nullptr;
    QToolButton *m_densityButton = nullptr;

    QStackedWidget *m_stack = nullptr;
    QHash<QString, QToolButton *> m_chartTypeButtons;
    QLabel *m_pythonApprovalBadge = nullptr;
    QLabel *m_calculationBadge = nullptr;

    QList<ActionSlot> m_actionSlots;
    QList<QToolButton *> m_bandPrimaryButtons;
    QList<QToolButton *> m_bandSecondaryButtons;
    QList<SecondaryPair> m_secondaryPairs;
    QList<QFrame *> m_groupDividers;
    QList<BandGroup> m_pageGroups[kTotalPageCount];
    QList<QWidget *> m_viewSheetGroups;
    QList<QWidget *> m_viewNonSheetGroups;

    Density m_density = Density::Expanded;
    WorkspaceMode m_workspaceMode = WorkspaceMode::Sheets;
    PrimaryTab m_lastPrimaryTab = PrimaryTab::Home;
    ContextTab m_contextTab = ContextTab::None;
    QString m_activeChartType;
    QString m_storagePillText;
    QString m_paletteFullText;
    bool m_quickSaveAllowed = true;
    bool m_quickUndoRedoAllowed = true;
    bool m_compactHeader = false;
    bool m_transientReveal = false;
    int m_tabIndexBeforePress = -1;
};
