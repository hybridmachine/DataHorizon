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

/**
 * @brief Responsive top command band (ribbon) with primary tabs, contextual tabs, and density modes.
 * @ingroup desktop_ui
 *
 * Binds `QAction` instances owned by @ref MainWindow into grouped Home, Insert, Formulas,
 * Data, Python, and View pages plus contextual Chart Design and Table & SQL tabs. Supports
 * Expanded, Compact, and Hidden (transient-reveal) densities and responsive header collapsing.
 */
class CommandBand : public QWidget {
    Q_OBJECT

public:
    /// Visual density of the command stack below the tab header.
    enum class Density { Expanded, Compact, Hidden };
    Q_ENUM(Density)

    /// Top-level workspace switcher state.
    enum class WorkspaceMode { Sheets, TablesAndSql };
    Q_ENUM(WorkspaceMode)

    /// Always-visible primary tabs in the Command Band.
    enum class PrimaryTab { Home, Insert, Formulas, Data, Python, View };
    Q_ENUM(PrimaryTab)

    /// Optional contextual tab surfaced for an active selection or mode.
    enum class ContextTab { None, ChartDesign, TableAndSql };
    Q_ENUM(ContextTab)

    /// Map of action keys to existing `QAction` objects bound into the band.
    struct ActionSet {
        QHash<QString, QAction *> byKey;
    };

    explicit CommandBand(QWidget *parent = nullptr);

    /// Wires @p actions into quick-access and tabbed ribbon controls.
    void bindActions(const ActionSet &actions);
    /// Updates the workbook title, storage status pill, and read-only styling.
    void setWorkbookInfo(const QString &title, const QString &storagePill, bool readOnly);

    /// Updates the segmented Sheets / Tables & SQL workspace toggle.
    void setWorkspaceMode(WorkspaceMode mode);
    WorkspaceMode workspaceMode() const;

    /// Shows or hides a contextual tab, optionally switching to it immediately.
    void setContextTab(ContextTab ctx, bool autoSwitch = true);
    ContextTab contextTab() const;

    /// Sets the command band density mode (Expanded, Compact, or Hidden).
    void setDensity(Density density);
    Density density() const;
    /// Cycles through Expanded -> Compact -> Hidden -> Expanded.
    void cycleDensity();

    /// Updates the Python code-approval status badge on the Python tab.
    void setPythonApprovalBadge(const QString &text, bool approved);
    /// Updates the stored calculation freshness badge on the Formulas tab.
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
