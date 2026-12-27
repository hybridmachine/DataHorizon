// SPDX-License-Identifier: GPL-3.0-only

#include "commandband.h"
#include "uiicons.h"
#include "uitheme.h"

#include <QAction>
#include <QBoxLayout>
#include <QButtonGroup>
#include <QEvent>
#include <QFontMetrics>
#include <QFrame>
#include <QHBoxLayout>
#include <QIcon>
#include <QKeyEvent>
#include <QLabel>
#include <QPixmap>
#include <QResizeEvent>
#include <QScrollArea>
#include <QSignalBlocker>
#include <QSize>
#include <QSizePolicy>
#include <QStackedWidget>
#include <QStyle>
#include <QTabBar>
#include <QToolButton>
#include <QVBoxLayout>

namespace {

constexpr int kHeaderHeightPx = 36;
constexpr int kExpandedBandHeightPx = 58;
constexpr int kCompactBandHeightPx = 36;

void repolishWidget(QWidget *widget)
{
    if (!widget) {
        return;
    }
    if (QStyle *s = widget->style()) {
        s->unpolish(widget);
        s->polish(widget);
    }
    widget->update();
}

QString stripMnemonic(const QString &text)
{
    QString out;
    out.reserve(text.size());
    for (qsizetype i = 0; i < text.size(); ++i) {
        if (text.at(i) == QLatin1Char('&')) {
            if (i + 1 < text.size() && text.at(i + 1) == QLatin1Char('&')) {
                out.append(QLatin1Char('&'));
                ++i;
            }
            continue;
        }
        out.append(text.at(i));
    }
    return out.trimmed();
}

QFrame *createVerticalDivider(QWidget *parent, const QString &objectName, int heightPx)
{
    auto *line = new QFrame(parent);
    line->setObjectName(objectName);
    line->setFrameShape(QFrame::NoFrame);
    line->setFixedSize(1, heightPx);
    line->setFocusPolicy(Qt::NoFocus);
    return line;
}

QString pageSlug(int pageIndex)
{
    switch (pageIndex) {
    case 0:
        return QStringLiteral("home");
    case 1:
        return QStringLiteral("insert");
    case 2:
        return QStringLiteral("formulas");
    case 3:
        return QStringLiteral("data");
    case 4:
        return QStringLiteral("python");
    case 5:
        return QStringLiteral("view");
    case 6:
        return QStringLiteral("chartDesign");
    case 7:
        return QStringLiteral("tableSql");
    default:
        return QStringLiteral("page");
    }
}

QString commandBandLocalStyleSheet()
{
    // Strictly scoped to CommandBand internal sub-elements so UiTheme rules
    // stay authoritative and nothing leaks to external widgets or dialogs.
    return QStringLiteral(R"QSS(
QWidget#commandBand QFrame#commandBandHeaderDivider,
QWidget#commandBand QFrame#commandBandGroupDivider {
    background-color: #CBD5E1;
    border: none;
}

QWidget#commandBand QFrame#workspaceModeSwitch {
    background-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] {
    background: transparent;
    border: none;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] > QWidget > QWidget {
    background: transparent;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar:horizontal {
    height: 5px;
    background: transparent;
    margin: 0px 4px 1px 4px;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::handle:horizontal {
    background: #CBD5E1;
    border-radius: 2px;
    min-width: 24px;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::handle:horizontal:hover {
    background: #94A3B8;
}

QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::add-line:horizontal,
QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::sub-line:horizontal,
QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::add-page:horizontal,
QWidget#commandBand QScrollArea[dhCommandBandScroll="true"] QScrollBar::sub-page:horizontal {
    background: none;
    width: 0px;
}
)QSS");
}

} // namespace

CommandBand::CommandBand(QWidget *parent)
    : QWidget(parent)
{
    UiIcons::ensureResources();

    setObjectName(QStringLiteral("commandBand"));
    setAttribute(Qt::WA_StyledBackground, true);
    setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    setAccessibleName(tr("Command Band"));
    setStyleSheet(commandBandLocalStyleSheet());

    auto *rootLayout = new QVBoxLayout(this);
    rootLayout->setContentsMargins(0, 0, 0, 0);
    rootLayout->setSpacing(0);

    buildHeader();
    buildPages();

    rootLayout->addWidget(m_header);
    rootLayout->addWidget(m_stack);

    updateBrandIcon();
    applyBandDensity(m_density);
    updateDensityControls();
    updateGroupVisibility();
    updateContextTone();
}

void CommandBand::buildHeader()
{
    m_header = new QWidget(this);
    m_header->setObjectName(QStringLiteral("commandBandHeader"));
    m_header->setAttribute(Qt::WA_StyledBackground, true);
    m_header->setFixedHeight(kHeaderHeightPx);
    m_header->setMinimumWidth(0);
    m_header->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);

    auto *headerLayout = new QHBoxLayout(m_header);
    headerLayout->setContentsMargins(8, 3, 8, 3);
    headerLayout->setSpacing(6);

    // Brand emblem
    m_brandIconLabel = new QLabel(m_header);
    m_brandIconLabel->setObjectName(QStringLiteral("commandBandBrandIcon"));
    m_brandIconLabel->setFixedSize(20, 20);
    m_brandIconLabel->setAlignment(Qt::AlignCenter);
    m_brandIconLabel->setFocusPolicy(Qt::NoFocus);
    m_brandIconLabel->setAccessibleName(tr("DataHorizon"));
    headerLayout->addWidget(m_brandIconLabel, 0, Qt::AlignVCenter);

    // Quick Access buttons hosted in separate containers so enablement gating
    // never fights QAction::changed() notifications on QToolButton::setDefaultAction.
    m_quickSaveHost = new QWidget(m_header);
    m_quickSaveHost->setObjectName(QStringLiteral("commandBandQuickSaveHost"));
    m_quickSaveHost->setAutoFillBackground(false);
    auto *quickSaveLayout = new QHBoxLayout(m_quickSaveHost);
    quickSaveLayout->setContentsMargins(0, 0, 0, 0);
    quickSaveLayout->setSpacing(0);
    m_quickSaveHost->setEnabled(m_quickSaveAllowed);
    m_quickSaveHost->setVisible(false);
    headerLayout->addWidget(m_quickSaveHost, 0, Qt::AlignVCenter);

    m_quickHistoryHost = new QWidget(m_header);
    m_quickHistoryHost->setObjectName(QStringLiteral("commandBandQuickHistoryHost"));
    m_quickHistoryHost->setAutoFillBackground(false);
    auto *quickHistoryLayout = new QHBoxLayout(m_quickHistoryHost);
    quickHistoryLayout->setContentsMargins(0, 0, 0, 0);
    quickHistoryLayout->setSpacing(4);
    m_quickHistoryHost->setEnabled(m_quickUndoRedoAllowed);
    m_quickHistoryHost->setVisible(false);
    headerLayout->addWidget(m_quickHistoryHost, 0, Qt::AlignVCenter);

    const QList<ActionSpec> quickSpecs = {
        {QStringLiteral("save"), QStringLiteral("save"), tr("Save")},
        {QStringLiteral("undo"), QStringLiteral("undo"), tr("Undo")},
        {QStringLiteral("redo"), QStringLiteral("redo"), tr("Redo")},
    };
    for (const ActionSpec &spec : quickSpecs) {
        const bool isSave = (spec.key == QLatin1String("save"));
        QWidget *host = isSave ? m_quickSaveHost : m_quickHistoryHost;
        QHBoxLayout *hostLayout = isSave ? quickSaveLayout : quickHistoryLayout;

        auto *btn = new QToolButton(host);
        btn->setObjectName(QStringLiteral("commandBandQuick_%1").arg(spec.key));
        btn->setAutoRaise(true);
        btn->setToolButtonStyle(Qt::ToolButtonIconOnly);
        btn->setIconSize(QSize(16, 16));
        btn->setFixedSize(26, 26);
        btn->setFocusPolicy(Qt::StrongFocus);
        btn->setCursor(Qt::PointingHandCursor);
        btn->setAccessibleName(spec.fallbackLabel);
        btn->setEnabled(false);
        btn->setVisible(false);
        hostLayout->addWidget(btn, 0, Qt::AlignVCenter);

        ActionSlot slot;
        slot.actionKey = spec.key;
        slot.fallbackIcon = spec.fallbackIcon;
        slot.fallbackLabel = spec.fallbackLabel;
        slot.button = btn;
        slot.isPrimary = false;
        slot.isQuickAccess = true;
        m_actionSlots.append(slot);
    }

    m_quickAccessDivider = createVerticalDivider(
        m_header, QStringLiteral("commandBandHeaderDivider"), 18);
    m_quickAccessDivider->setVisible(false);
    headerLayout->addWidget(m_quickAccessDivider, 0, Qt::AlignVCenter);

    // Workbook title + storage pill
    m_workbookTitleLabel = new QLabel(tr("Untitled"), m_header);
    m_workbookTitleLabel->setObjectName(QStringLiteral("workbookTitleLabel"));
    m_workbookTitleLabel->setTextFormat(Qt::PlainText);
    m_workbookTitleLabel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    m_workbookTitleLabel->setMinimumWidth(0);
    m_workbookTitleLabel->setAccessibleName(tr("Workbook title"));
    updateWorkbookTitleMaxWidth();
    headerLayout->addWidget(m_workbookTitleLabel, 1, Qt::AlignVCenter);

    m_workbookStoragePill = new QLabel(m_header);
    m_workbookStoragePill->setObjectName(QStringLiteral("workbookStoragePill"));
    m_workbookStoragePill->setTextFormat(Qt::PlainText);
    m_workbookStoragePill->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    m_workbookStoragePill->setProperty("dhPillTone", QStringLiteral("neutral"));
    m_workbookStoragePill->setProperty("dhReadOnly", QStringLiteral("false"));
    m_workbookStoragePill->setAccessibleName(tr("Workbook storage status"));
    m_workbookStoragePill->setVisible(false);
    headerLayout->addWidget(m_workbookStoragePill, 0, Qt::AlignVCenter);

    auto *tabsDivider = createVerticalDivider(
        m_header, QStringLiteral("commandBandHeaderDivider"), 18);
    headerLayout->addWidget(tabsDivider, 0, Qt::AlignVCenter);

    // Primary & contextual tab bar
    m_tabBar = new QTabBar(m_header);
    m_tabBar->setObjectName(QStringLiteral("commandBandTabs"));
    m_tabBar->setDrawBase(false);
    m_tabBar->setExpanding(false);
    m_tabBar->setDocumentMode(true);
    m_tabBar->setUsesScrollButtons(true);
    m_tabBar->setElideMode(Qt::ElideNone);
    m_tabBar->setFocusPolicy(Qt::StrongFocus);
    m_tabBar->setMinimumWidth(0);
    m_tabBar->setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Fixed);
    m_tabBar->setAccessibleName(tr("Command Band tabs"));

    const QStringList primaryTabLabels = {
        tr("Home"),
        tr("Insert"),
        tr("Formulas"),
        tr("Data"),
        tr("Python"),
        tr("View"),
    };
    for (qsizetype i = 0; i < primaryTabLabels.size(); ++i) {
        const int tabIdx = m_tabBar->addTab(primaryTabLabels.at(i));
        m_tabBar->setTabData(tabIdx, static_cast<int>(i));
#if QT_CONFIG(accessibility)
        m_tabBar->setAccessibleTabName(tabIdx, primaryTabLabels.at(i));
#endif
    }

    m_tabBar->installEventFilter(this);
    connect(m_tabBar, &QTabBar::currentChanged, this, &CommandBand::onCurrentTabChanged);
    connect(m_tabBar, &QTabBar::tabBarClicked, this, &CommandBand::onTabBarClicked);

    headerLayout->addWidget(m_tabBar, 0, Qt::AlignVCenter);

    // Flexible stretch keeps left tabs and right controls anchored with zero jump
    // when contextual tabs are added or removed.
    headerLayout->addStretch(1);

    // Command palette launcher button
    m_paletteButton = new QToolButton(m_header);
    m_paletteButton->setObjectName(QStringLiteral("commandBandPaletteButton"));
    m_paletteButton->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    m_paletteButton->setIcon(UiIcons::icon(QStringLiteral("search")));
    m_paletteButton->setIconSize(QSize(14, 14));
    m_paletteButton->setFixedHeight(26);
    m_paletteButton->setFocusPolicy(Qt::StrongFocus);
    m_paletteButton->setCursor(Qt::PointingHandCursor);
#ifdef Q_OS_MACOS
    const QString shortcutHint = QString(QChar(0x2318)) + QString(QChar(0x21E7)) + QStringLiteral("P");
#else
    const QString shortcutHint = QStringLiteral("Ctrl+Shift+P");
#endif
    m_paletteFullText =
        tr("Quick command%1 %2").arg(QChar(0x2026)).arg(shortcutHint);
    m_paletteButton->setText(m_paletteFullText);
    m_paletteButton->setToolTip(tr("Open Quick Command Palette (%1)").arg(shortcutHint));
    m_paletteButton->setAccessibleName(tr("Quick command palette"));
    connect(m_paletteButton, &QToolButton::clicked, this, &CommandBand::commandPaletteRequested);
    headerLayout->addWidget(m_paletteButton, 0, Qt::AlignVCenter);

    // Segmented Sheets | Tables & SQL mode switch
    m_modeSwitchContainer = new QFrame(m_header);
    m_modeSwitchContainer->setObjectName(QStringLiteral("workspaceModeSwitch"));
    m_modeSwitchContainer->setFrameShape(QFrame::NoFrame);
    m_modeSwitchContainer->setFixedHeight(26);
    auto *modeLayout = new QHBoxLayout(m_modeSwitchContainer);
    modeLayout->setContentsMargins(2, 2, 2, 2);
    modeLayout->setSpacing(2);

    m_modeButtonGroup = new QButtonGroup(this);
    m_modeButtonGroup->setExclusive(true);

    m_modeSheetsButton = new QToolButton(m_modeSwitchContainer);
    m_modeSheetsButton->setObjectName(QStringLiteral("workspaceModeSheetsButton"));
    m_modeSheetsButton->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    m_modeSheetsButton->setIcon(UiIcons::icon(QStringLiteral("sheet")));
    m_modeSheetsButton->setIconSize(QSize(14, 14));
    m_modeSheetsButton->setText(tr("Sheets"));
    m_modeSheetsButton->setCheckable(true);
    m_modeSheetsButton->setChecked(true);
    m_modeSheetsButton->setFixedHeight(22);
    m_modeSheetsButton->setFocusPolicy(Qt::StrongFocus);
    m_modeSheetsButton->setCursor(Qt::PointingHandCursor);
    m_modeSheetsButton->setToolTip(tr("Switch to spreadsheet grid mode"));
    m_modeSheetsButton->setAccessibleName(tr("Sheets workspace mode"));
    m_modeButtonGroup->addButton(m_modeSheetsButton, static_cast<int>(WorkspaceMode::Sheets));
    modeLayout->addWidget(m_modeSheetsButton);

    m_modeSqlButton = new QToolButton(m_modeSwitchContainer);
    m_modeSqlButton->setObjectName(QStringLiteral("workspaceModeSqlButton"));
    m_modeSqlButton->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    m_modeSqlButton->setIcon(UiIcons::icon(QStringLiteral("sql")));
    m_modeSqlButton->setIconSize(QSize(14, 14));
    m_modeSqlButton->setText(tr("Tables & SQL"));
    m_modeSqlButton->setCheckable(true);
    m_modeSqlButton->setFixedHeight(22);
    m_modeSqlButton->setFocusPolicy(Qt::StrongFocus);
    m_modeSqlButton->setCursor(Qt::PointingHandCursor);
    m_modeSqlButton->setToolTip(tr("Switch to structured SQLite tables and SQL mode"));
    m_modeSqlButton->setAccessibleName(tr("Tables and SQL workspace mode"));
    m_modeButtonGroup->addButton(m_modeSqlButton, static_cast<int>(WorkspaceMode::TablesAndSql));
    modeLayout->addWidget(m_modeSqlButton);

    connect(m_modeSheetsButton, &QToolButton::clicked, this, [this]() {
        m_workspaceMode = WorkspaceMode::Sheets;
        emit workspaceModeRequested(WorkspaceMode::Sheets);
    });
    connect(m_modeSqlButton, &QToolButton::clicked, this, [this]() {
        m_workspaceMode = WorkspaceMode::TablesAndSql;
        emit workspaceModeRequested(WorkspaceMode::TablesAndSql);
    });

    headerLayout->addWidget(m_modeSwitchContainer, 0, Qt::AlignVCenter);

    // Density toggle chevron button
    m_densityButton = new QToolButton(m_header);
    m_densityButton->setObjectName(QStringLiteral("commandBandDensityButton"));
    m_densityButton->setToolButtonStyle(Qt::ToolButtonTextOnly);
    m_densityButton->setFixedSize(26, 26);
    m_densityButton->setFocusPolicy(Qt::StrongFocus);
    m_densityButton->setCursor(Qt::PointingHandCursor);
    connect(m_densityButton, &QToolButton::clicked, this, &CommandBand::cycleDensity);
    headerLayout->addWidget(m_densityButton, 0, Qt::AlignVCenter);
}

QWidget *CommandBand::createScrollablePage(QWidget *&contentOut, QHBoxLayout *&layoutOut)
{
    auto *scroll = new QScrollArea(m_stack);
    scroll->setProperty("dhCommandBandScroll", true);
    scroll->setFrameShape(QFrame::NoFrame);
    scroll->setWidgetResizable(true);
    scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAsNeeded);
    scroll->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    scroll->setFocusPolicy(Qt::NoFocus);
    if (scroll->viewport()) {
        scroll->viewport()->setAutoFillBackground(false);
    }

    contentOut = new QWidget(scroll);
    contentOut->setAutoFillBackground(false);
    layoutOut = new QHBoxLayout(contentOut);
    layoutOut->setContentsMargins(8, 3, 8, 3);
    layoutOut->setSpacing(6);

    scroll->setWidget(contentOut);
    return scroll;
}

CommandBand::BandGroup &CommandBand::addGroup(int pageIndex,
                                              QWidget *pageContent,
                                              QHBoxLayout *pageLayout,
                                              bool withLeadingDivider)
{
    QFrame *divider = nullptr;
    if (withLeadingDivider) {
        divider = createVerticalDivider(
            pageContent, QStringLiteral("commandBandGroupDivider"), 34);
        pageLayout->addWidget(divider, 0, Qt::AlignVCenter);
        m_groupDividers.append(divider);
    }

    auto *container = new QWidget(pageContent);
    container->setAutoFillBackground(false);
    auto *layout = new QHBoxLayout(container);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(3);
    pageLayout->addWidget(container, 0, Qt::AlignVCenter);

    BandGroup group;
    group.container = container;
    group.layout = layout;
    group.leadingDivider = divider;
    m_pageGroups[pageIndex].append(group);
    return m_pageGroups[pageIndex].last();
}

QToolButton *CommandBand::addPrimaryAction(BandGroup &group,
                                           int pageIndex,
                                           const ActionSpec &spec)
{
    auto *btn = new QToolButton(group.container);
    btn->setObjectName(
        QStringLiteral("commandBandAction_%1_%2").arg(pageSlug(pageIndex), spec.key));
    btn->setAutoRaise(true);
    btn->setFocusPolicy(Qt::StrongFocus);
    btn->setCursor(Qt::PointingHandCursor);
    btn->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    btn->setAccessibleName(spec.fallbackLabel);
    btn->setEnabled(false);
    btn->setVisible(false);

    group.layout->addWidget(btn, 0, Qt::AlignVCenter);
    group.trackedItems.append(btn);
    m_bandPrimaryButtons.append(btn);

    ActionSlot slot;
    slot.actionKey = spec.key;
    slot.fallbackIcon = spec.fallbackIcon;
    slot.fallbackLabel = spec.fallbackLabel;
    slot.button = btn;
    slot.isPrimary = true;
    slot.isQuickAccess = false;
    m_actionSlots.append(slot);
    return btn;
}

void CommandBand::addSecondaryPair(BandGroup &group,
                                   int pageIndex,
                                   const QList<ActionSpec> &specs)
{
    auto *pairContainer = new QWidget(group.container);
    pairContainer->setAutoFillBackground(false);
    auto *pairLayout = new QBoxLayout(QBoxLayout::TopToBottom, pairContainer);
    pairLayout->setContentsMargins(0, 0, 0, 0);
    pairLayout->setSpacing(1);

    SecondaryPair pair;
    pair.container = pairContainer;
    pair.layout = pairLayout;

    for (const ActionSpec &spec : specs) {
        auto *btn = new QToolButton(pairContainer);
        btn->setObjectName(
            QStringLiteral("commandBandAction_%1_%2").arg(pageSlug(pageIndex), spec.key));
        btn->setAutoRaise(true);
        btn->setFocusPolicy(Qt::StrongFocus);
        btn->setCursor(Qt::PointingHandCursor);
        btn->setSizePolicy(QSizePolicy::Minimum, QSizePolicy::Fixed);
        btn->setAccessibleName(spec.fallbackLabel);
        btn->setEnabled(false);
        btn->setVisible(false);

        pairLayout->addWidget(btn);
        pair.buttons.append(btn);
        m_bandSecondaryButtons.append(btn);

        ActionSlot slot;
        slot.actionKey = spec.key;
        slot.fallbackIcon = spec.fallbackIcon;
        slot.fallbackLabel = spec.fallbackLabel;
        slot.button = btn;
        slot.isPrimary = false;
        slot.isQuickAccess = false;
        m_actionSlots.append(slot);
    }

    pairContainer->setVisible(false);
    group.layout->addWidget(pairContainer, 0, Qt::AlignVCenter);
    group.trackedItems.append(pairContainer);
    m_secondaryPairs.append(pair);
}

QToolButton *CommandBand::addBuiltInPrimaryButton(BandGroup &group,
                                                  const QString &objectName,
                                                  const QString &iconName,
                                                  const QString &label,
                                                  const QString &accessibleName)
{
    auto *btn = new QToolButton(group.container);
    btn->setObjectName(objectName);
    btn->setAutoRaise(true);
    btn->setFocusPolicy(Qt::StrongFocus);
    btn->setCursor(Qt::PointingHandCursor);
    btn->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    btn->setText(label);
    if (!iconName.isEmpty()) {
        btn->setIcon(UiIcons::icon(iconName));
    }
    btn->setToolTip(accessibleName);
    btn->setAccessibleName(accessibleName);

    group.layout->addWidget(btn, 0, Qt::AlignVCenter);
    group.trackedItems.append(btn);
    m_bandPrimaryButtons.append(btn);
    return btn;
}

void CommandBand::buildPages()
{
    m_stack = new QStackedWidget(this);
    m_stack->setObjectName(QStringLiteral("commandBandStack"));
    m_stack->setAttribute(Qt::WA_StyledBackground, true);
    m_stack->setMinimumWidth(0);
    m_stack->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    m_stack->installEventFilter(this);

    // Page 0: Home
    {
        const int p = static_cast<int>(PrimaryTab::Home);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("paste"), QStringLiteral("paste"), tr("Paste")});
            addSecondaryPair(g, p, {
                {QStringLiteral("copy"), QStringLiteral("copy"), tr("Copy")},
                {QStringLiteral("cut"), QStringLiteral("cut"), tr("Cut")},
            });
            addPrimaryAction(g, p, {QStringLiteral("painter"), QStringLiteral("painter"), tr("Painter")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("bold"), QString(), tr("Bold")},
                {QStringLiteral("italic"), QString(), tr("Italic")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("underline"), QString(), tr("Underline")},
                {QStringLiteral("strike"), QString(), tr("Strike")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("borders"), QStringLiteral("borders"), tr("Borders")},
                {QStringLiteral("fillColor"), QStringLiteral("fill_color"), tr("Fill Color")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("alignLeft"), QString(), tr("Align Left")},
                {QStringLiteral("alignCenter"), QString(), tr("Center")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("alignRight"), QString(), tr("Align Right")},
                {QStringLiteral("wrap"), QStringLiteral("wrap"), tr("Wrap")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("mergeCenter"), QStringLiteral("merge_cells"), tr("Merge & Center")},
                {QStringLiteral("unmerge"), QStringLiteral("unmerge_cells"), tr("Unmerge")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("generalFmt"), QString(), tr("General")},
                {QStringLiteral("fixed2"), QString(), tr("0.00")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("percent2"), QString(), tr("%")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("moreDecimals"), QString(), tr("More Decimals")},
                {QStringLiteral("fewerDecimals"), QString(), tr("Fewer Decimals")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("fillDown"), QStringLiteral("fill_series"), tr("Fill Down")},
                {QStringLiteral("clearContents"), QStringLiteral("clear"), tr("Clear")},
            });
            addPrimaryAction(g, p, {QStringLiteral("sortFilter"), QStringLiteral("sort_filter"), tr("Sort & Filter")});
            addPrimaryAction(g, p, {QStringLiteral("find"), QStringLiteral("search"), tr("Find")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {"conditionalFormats","rules",tr("Conditional Formatting")});
            addPrimaryAction(g, p, {QStringLiteral("insertChart"), QStringLiteral("chart_col"), tr("Chart")});
            addPrimaryAction(g, p, {QStringLiteral("pythonWorkspace"), QStringLiteral("python"), tr("Python")});
        }
        layout->addStretch(1);
    }

    // Page 1: Insert
    {
        const int p = static_cast<int>(PrimaryTab::Insert);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("insertChart"), QStringLiteral("chart_col"), tr("Insert Chart")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("tableFromSelection"), QStringLiteral("table"), tr("Table")});
            addSecondaryPair(g, p, {
                {QStringLiteral("insertRows"), QStringLiteral("rows_cols"), tr("Insert Rows")},
                {QStringLiteral("insertCols"), QStringLiteral("rows_cols"), tr("Insert Columns")},
            });
            addPrimaryAction(g, p, {QStringLiteral("addSheet"), QStringLiteral("sheet"), tr("Add Sheet")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("nameManager"), QStringLiteral("names"), tr("Define Name")});
            addPrimaryAction(g, p, {QStringLiteral("enterTemporal"), QStringLiteral("calendar"), tr("Date & Time")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("insertLink"), QStringLiteral("relations"), tr("Link")},
                {QStringLiteral("insertComment"), QStringLiteral("issues"), tr("Comment")},
            });
        }
        layout->addStretch(1);
    }

    // Page 2: Formulas
    {
        const int p = static_cast<int>(PrimaryTab::Formulas);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("functionHelp"), QStringLiteral("fx"), tr("Functions")});
            addPrimaryAction(g, p, {QStringLiteral("autosum"), QStringLiteral("autosum"), tr("AutoSum")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("nameManager"), QStringLiteral("names"), tr("Name Manager")});
            addPrimaryAction(g, p, {QStringLiteral("pickReference"), QStringLiteral("pick"), tr("Pick Reference")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addSecondaryPair(g, p, {
                {QStringLiteral("tracePrecedents"), QStringLiteral("trace_prec"), tr("Trace Precedents")},
                {QStringLiteral("traceDependents"), QStringLiteral("trace_dep"), tr("Trace Dependents")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("calculateSelection"), QStringLiteral("recalc"), tr("Recalculate")});
            addPrimaryAction(g, p, {QStringLiteral("operationJobs"), QStringLiteral("jobs"), tr("Calc Jobs")});

            m_calculationBadge = new QLabel(g.container);
            m_calculationBadge->setObjectName(QStringLiteral("commandBandCalculationBadge"));
            m_calculationBadge->setTextFormat(Qt::PlainText);
            m_calculationBadge->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
            m_calculationBadge->setProperty("dhPillTone", QStringLiteral("neutral"));
            m_calculationBadge->setAccessibleName(tr("Calculation status"));
            m_calculationBadge->setVisible(false);
            g.layout->addWidget(m_calculationBadge, 0, Qt::AlignVCenter);
            g.trackedItems.append(m_calculationBadge);
        }
        layout->addStretch(1);
    }

    // Page 3: Data
    {
        const int p = static_cast<int>(PrimaryTab::Data);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("sortFilter"), QStringLiteral("sort_filter"), tr("Sort & Filter")});
            addSecondaryPair(g, p, {
                {QStringLiteral("saveNamedView"), QStringLiteral("save"), tr("Save View")},
                {QStringLiteral("applyNamedView"), QStringLiteral("eye"), tr("Apply View")},
            });
            addPrimaryAction(g, p, {QStringLiteral("clearList"), QStringLiteral("clear"), tr("Clear Filter")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g,p,{"dataValidation","rules",tr("Data Validation")});
            addSecondaryPair(g,p,{{"circleInvalid","find",tr("Circle Invalid")},{"clearCircles","clear",tr("Clear Circles")}});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("relationalWorkbench"), QStringLiteral("sql"), tr("Tables & SQL")});
            addPrimaryAction(g, p, {QStringLiteral("tableFromSelection"), QStringLiteral("table"), tr("Create Table")});
            addPrimaryAction(g, p, {QStringLiteral("relationships"), QStringLiteral("relations"), tr("Relationships")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("importFile"), QStringLiteral("import_file"), tr("Import")});
            addPrimaryAction(g, p, {QStringLiteral("exportFile"), QStringLiteral("export_file"), tr("Export")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("refreshStored"), QStringLiteral("recalc"), tr("Refresh Stored")});
            addPrimaryAction(g, p, {QStringLiteral("operationJobs"), QStringLiteral("jobs"), tr("Jobs")});
        }
        layout->addStretch(1);
    }

    // Page 4: Python
    {
        const int p = static_cast<int>(PrimaryTab::Python);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("pythonWorkspace"), QStringLiteral("python"), tr("Python Workspace")});
            addPrimaryAction(g, p, {QStringLiteral("runMacro"), QStringLiteral("run_macro"), tr("Run Macro")});
            addPrimaryAction(g, p, {QStringLiteral("approveCode"), QStringLiteral("approve"), tr("Review & Approve")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            m_pythonApprovalBadge = new QLabel(g.container);
            m_pythonApprovalBadge->setObjectName(QStringLiteral("commandBandPythonApprovalBadge"));
            m_pythonApprovalBadge->setTextFormat(Qt::PlainText);
            m_pythonApprovalBadge->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
            m_pythonApprovalBadge->setProperty("dhPillTone", QStringLiteral("neutral"));
            m_pythonApprovalBadge->setAccessibleName(tr("Python approval status"));
            m_pythonApprovalBadge->setVisible(false);
            g.layout->addWidget(m_pythonApprovalBadge, 0, Qt::AlignVCenter);
            g.trackedItems.append(m_pythonApprovalBadge);
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("nameManager"), QStringLiteral("names"), tr("Workbook Names")});
            addPrimaryAction(g, p, {QStringLiteral("operationJobs"), QStringLiteral("jobs"), tr("Jobs & Logs")});
            addPrimaryAction(g, p, {QStringLiteral("issuesToggle"), QStringLiteral("issues"), tr("Rule Issues")});
        }
        layout->addStretch(1);
    }

    // Page 5: View
    {
        const int p = static_cast<int>(PrimaryTab::View);
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            m_viewSheetGroups.append(g.container);
            addSecondaryPair(g, p, {
                {QStringLiteral("freezeTopRow"), QStringLiteral("freeze"), tr("Freeze Top Row")},
                {QStringLiteral("freezeFirstColumn"), QStringLiteral("freeze"), tr("Freeze First Col")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("freezePanes"), QStringLiteral("freeze"), tr("Freeze Panes")},
                {QStringLiteral("unfreezePanes"), QStringLiteral("freeze"), tr("Unfreeze")},
            });
            addPrimaryAction(g, p, {QStringLiteral("fitColumns"), QStringLiteral("fit_cols"), tr("Auto-Fit")});
            addPrimaryAction(g, p, {QStringLiteral("showHidden"), QStringLiteral("eye"), tr("Show Hidden")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            m_viewSheetGroups.append(g.container);
            addSecondaryPair(g, p, {
                {QStringLiteral("savePortableView"), QStringLiteral("portable"), tr("Save View")},
                {QStringLiteral("loadPortableView"), QStringLiteral("portable"), tr("Load View")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            m_viewNonSheetGroups.append(g.container);
            addPrimaryAction(g, p, {QStringLiteral("navigatorToggle"), QStringLiteral("panels"), tr("Navigator")});
            addSecondaryPair(g, p, {
                {QStringLiteral("chartDockToggle"), QStringLiteral("chart_col"), tr("Chart Panel")},
                {QStringLiteral("commentsDockToggle"), QStringLiteral("issues"), tr("Comments")},
            });
            addPrimaryAction(g, p, {QStringLiteral("issuesDockToggle"), QStringLiteral("issues"), tr("Issues")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            m_viewNonSheetGroups.append(g.container);
            auto *densityBtn = addBuiltInPrimaryButton(
                g,
                QStringLiteral("commandBandViewDensityButton"),
                QStringLiteral("density"),
                tr("Band Density"),
                tr("Cycle Command Band density"));
            connect(densityBtn, &QToolButton::clicked, this, &CommandBand::cycleDensity);
        }
        layout->addStretch(1);
    }

    // Page 6: Chart Design (contextual)
    {
        const int p = kPageChartDesign;
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            struct ChartTypeButtonSpec {
                const char *type=nullptr;
                const char *icon=nullptr;
                QString label;
            };
            const QList<ChartTypeButtonSpec> chartTypes = {
                {"column", "chart_col", tr("Column")},
                {"bar", "chart_bar", tr("Bar")},
                {"line", "chart_line", tr("Line")},
                {"area", "chart_area", tr("Area")},
                {"pie", "chart_pie", tr("Pie")},
                {"scatter", "chart_scatter", tr("Scatter")},
            };
            for (const ChartTypeButtonSpec &spec : chartTypes) {
                const QString typeStr = QString::fromLatin1(spec.type);
                auto *btn = addBuiltInPrimaryButton(
                    g,
                    QStringLiteral("commandBandChartType_%1").arg(typeStr),
                    QString::fromLatin1(spec.icon),
                    spec.label,
                    tr("Switch chart type to %1").arg(spec.label));
                btn->setCheckable(true);
                m_chartTypeButtons.insert(typeStr, btn);
                connect(btn, &QToolButton::clicked, this, [this, typeStr]() {
                    setActiveChartType(m_activeChartType);
                    emit chartTypeQuickRequested(typeStr);
                });
            }
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("editChart"), QStringLiteral("chart_col"), tr("Edit Chart")});
            addSecondaryPair(g, p, {
                {QStringLiteral("chartToFront"), QStringLiteral("panels"), tr("Bring Forward")},
                {QStringLiteral("chartToBack"), QStringLiteral("panels"), tr("Send Backward")},
            });
            addSecondaryPair(g, p, {
                {QStringLiteral("selectPrevChart"), QString(), tr("Prev Chart")},
                {QStringLiteral("selectNextChart"), QString(), tr("Next Chart")},
            });
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("deleteChart"), QStringLiteral("clear"), tr("Delete Chart")});
        }
        layout->addStretch(1);
    }

    // Page 7: Table & SQL (contextual)
    {
        const int p = kPageTableAndSql;
        QWidget *content = nullptr;
        QHBoxLayout *layout = nullptr;
        m_stack->addWidget(createScrollablePage(content, layout));

        {
            auto &g = addGroup(p, content, layout, false);
            addPrimaryAction(g, p, {QStringLiteral("relationalWorkbench"), QStringLiteral("sql"), tr("SQL Workbench")});
            addPrimaryAction(g, p, {QStringLiteral("relationships"), QStringLiteral("relations"), tr("Relationships")});
        }
        {
            auto &g = addGroup(p, content, layout, true);
            addPrimaryAction(g, p, {QStringLiteral("exportFile"), QStringLiteral("export_file"), tr("Export")});
            addPrimaryAction(g, p, {QStringLiteral("refreshStored"), QStringLiteral("recalc"), tr("Refresh Stored")});
            addPrimaryAction(g, p, {QStringLiteral("operationJobs"), QStringLiteral("jobs"), tr("Jobs")});
        }
        layout->addStretch(1);
    }
}

void CommandBand::bindActions(const ActionSet &actions)
{
    bool anyQuickSaveBound = false;
    bool anyQuickHistoryBound = false;

    for (ActionSlot &slot : m_actionSlots) {
        QAction *nextAction = actions.byKey.value(slot.actionKey, nullptr);

        if (slot.boundAction && slot.boundAction != nextAction) {
            slot.button->removeAction(slot.boundAction);
            slot.button->setDefaultAction(nullptr);
        }

        if (nextAction) {
            if (nextAction->icon().isNull() && !slot.fallbackIcon.isEmpty()) {
                const QIcon fallback = UiIcons::icon(slot.fallbackIcon);
                if (!fallback.isNull()) {
                    nextAction->setIcon(fallback);
                }
            }
            slot.button->setDefaultAction(nextAction);
            slot.boundAction = nextAction;

            const QString cleanText = stripMnemonic(nextAction->text());
            slot.button->setAccessibleName(
                cleanText.isEmpty() ? slot.fallbackLabel : cleanText);
            slot.button->setVisible(true);
            if (slot.isQuickAccess) {
                if (slot.actionKey == QLatin1String("save")) {
                    anyQuickSaveBound = true;
                } else {
                    anyQuickHistoryBound = true;
                }
            }
        } else {
            slot.boundAction = nullptr;
            slot.button->setDefaultAction(nullptr);
            slot.button->setEnabled(false);
            slot.button->setVisible(false);
        }
    }

    if (m_quickSaveHost) {
        m_quickSaveHost->setVisible(anyQuickSaveBound);
        m_quickSaveHost->setEnabled(m_quickSaveAllowed);
    }
    if (m_quickHistoryHost) {
        m_quickHistoryHost->setVisible(anyQuickHistoryBound);
        m_quickHistoryHost->setEnabled(m_quickUndoRedoAllowed);
    }
    if (m_quickAccessDivider) {
        m_quickAccessDivider->setVisible(anyQuickSaveBound || anyQuickHistoryBound);
    }

    updateGroupVisibility();
    applyBandDensity(m_density == Density::Compact ? Density::Compact : Density::Expanded);
}

void CommandBand::setWorkbookInfo(const QString &title,
                                  const QString &storagePill,
                                  bool readOnly)
{
    const QString displayTitle = title.isEmpty() ? tr("Untitled") : title;
    m_workbookTitleLabel->setText(displayTitle);
    m_workbookTitleLabel->setToolTip(displayTitle);
    m_workbookTitleLabel->setAccessibleName(tr("Workbook title: %1").arg(displayTitle));
    updateWorkbookTitleMaxWidth();

    m_storagePillText = storagePill;
    m_workbookStoragePill->setText(storagePill);
    m_workbookStoragePill->setToolTip(
        readOnly ? tr("%1 (Read-only)").arg(storagePill) : storagePill);
    m_workbookStoragePill->setVisible(!storagePill.isEmpty() && !m_compactHeader);
    m_workbookStoragePill->setProperty(
        "dhReadOnly", readOnly ? QStringLiteral("true") : QStringLiteral("false"));
    const QString pillTone = readOnly
        ? QStringLiteral("warning")
        : (storagePill.isEmpty() ? QStringLiteral("neutral") : QStringLiteral("ok"));
    m_workbookStoragePill->setProperty("dhPillTone", pillTone);
    m_workbookStoragePill->setAccessibleName(
        readOnly ? tr("Workbook storage: %1, read-only").arg(storagePill)
                 : tr("Workbook storage: %1").arg(storagePill));
    repolishWidget(m_workbookStoragePill);
}

void CommandBand::setWorkspaceMode(WorkspaceMode mode)
{
    m_workspaceMode = mode;
    if (mode == WorkspaceMode::Sheets) {
        m_modeSheetsButton->setChecked(true);
    } else {
        m_modeSqlButton->setChecked(true);
    }
}

CommandBand::WorkspaceMode CommandBand::workspaceMode() const
{
    return m_workspaceMode;
}

void CommandBand::setContextTab(ContextTab ctx, bool autoSwitch)
{
    const int currentIdx = m_tabBar->currentIndex();
    if (currentIdx >= 0 && currentIdx < kPrimaryTabCount) {
        m_lastPrimaryTab = static_cast<PrimaryTab>(currentIdx);
    }

    if (ctx == ContextTab::None) {
        const bool wasOnContextTab = (m_tabBar->currentIndex() == kPrimaryTabCount);
        m_contextTab = ContextTab::None;

        if (wasOnContextTab) {
            m_tabBar->setCurrentIndex(static_cast<int>(m_lastPrimaryTab));
        }
        if (m_tabBar->count() > kPrimaryTabCount) {
            m_tabBar->removeTab(kPrimaryTabCount);
        }
        m_stack->setCurrentIndex(stackIndexForTab(m_tabBar->currentIndex()));
        updateContextTone();
        return;
    }

    m_contextTab = ctx;
    const QString label = (ctx == ContextTab::ChartDesign)
        ? tr("Chart Design")
        : tr("Table & SQL");
    const QColor accentColor = (ctx == ContextTab::ChartDesign)
        ? UiTheme::light().violet
        : UiTheme::light().sapphire;

    if (m_tabBar->count() <= kPrimaryTabCount) {
        m_tabBar->addTab(label);
    } else {
        m_tabBar->setTabText(kPrimaryTabCount, label);
    }
    m_tabBar->setTabData(kPrimaryTabCount, static_cast<int>(ctx));
    m_tabBar->setTabTextColor(kPrimaryTabCount, accentColor);
#if QT_CONFIG(accessibility)
    m_tabBar->setAccessibleTabName(kPrimaryTabCount, label);
#endif

    if (autoSwitch) {
        m_tabBar->setCurrentIndex(kPrimaryTabCount);
    }

    m_stack->setCurrentIndex(stackIndexForTab(m_tabBar->currentIndex()));
    updateContextTone();
}

CommandBand::ContextTab CommandBand::contextTab() const
{
    return m_contextTab;
}

void CommandBand::setDensity(Density density)
{
    const bool densityChangedFlag = (m_density != density);
    m_density = density;
    m_transientReveal = false;

    if (m_density == Density::Hidden) {
        m_stack->hide();
    } else {
        applyBandDensity(m_density);
        m_stack->show();
    }

    updateDensityControls();
    updateGeometry();

    if (densityChangedFlag) {
        emit densityChanged(m_density);
    }
}

CommandBand::Density CommandBand::density() const
{
    return m_density;
}

void CommandBand::cycleDensity()
{
    switch (m_density) {
    case Density::Expanded:
        setDensity(Density::Compact);
        return;
    case Density::Compact:
        setDensity(Density::Hidden);
        return;
    case Density::Hidden:
        setDensity(Density::Expanded);
        return;
    }
    setDensity(Density::Expanded);
}

void CommandBand::setPythonApprovalBadge(const QString &text, bool approved)
{
    if (!m_pythonApprovalBadge) {
        return;
    }
    m_pythonApprovalBadge->setText(text);
    m_pythonApprovalBadge->setToolTip(text);
    m_pythonApprovalBadge->setVisible(!text.isEmpty());
    m_pythonApprovalBadge->setProperty(
        "dhPillTone",
        text.isEmpty() ? QStringLiteral("neutral")
                       : (approved ? QStringLiteral("ok") : QStringLiteral("warning")));
    m_pythonApprovalBadge->setAccessibleName(
        tr("Python code approval status: %1").arg(text));
    repolishWidget(m_pythonApprovalBadge);
    updateGroupVisibility();
}

void CommandBand::setCalculationBadge(const QString &text, bool fresh)
{
    if (!m_calculationBadge) {
        return;
    }
    m_calculationBadge->setText(text);
    m_calculationBadge->setToolTip(text);
    m_calculationBadge->setVisible(!text.isEmpty());
    m_calculationBadge->setProperty(
        "dhPillTone",
        text.isEmpty() ? QStringLiteral("neutral")
                       : (fresh ? QStringLiteral("ok") : QStringLiteral("warning")));
    m_calculationBadge->setAccessibleName(tr("Calculation status: %1").arg(text));
    repolishWidget(m_calculationBadge);
    updateGroupVisibility();
}

void CommandBand::setActiveTab(PrimaryTab tab)
{
    m_lastPrimaryTab = tab;
    m_tabBar->setCurrentIndex(static_cast<int>(tab));
    m_stack->setCurrentIndex(stackIndexForTab(m_tabBar->currentIndex()));
    updateContextTone();
}

int CommandBand::currentTabIndex() const
{
    return m_tabBar ? m_tabBar->currentIndex() : -1;
}

QSize CommandBand::minimumSizeHint() const
{
    const QSize base = QWidget::minimumSizeHint();
    const int minWidth = base.width() > 0 ? qMin(base.width(), 440) : 440;
    return QSize(minWidth, base.height());
}

bool CommandBand::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == m_tabBar && event) {
        if (event->type() == QEvent::MouseButtonPress) {
            m_tabIndexBeforePress = m_tabBar->currentIndex();
        } else if (event->type() == QEvent::KeyPress) {
            auto *keyEvent = static_cast<QKeyEvent *>(event);
            if (keyEvent->key() == Qt::Key_Escape
                && m_density == Density::Hidden
                && m_transientReveal) {
                m_transientReveal = false;
                m_stack->hide();
                return true;
            }
        }
    } else if (watched == m_stack && event && event->type() == QEvent::KeyPress) {
        auto *keyEvent = static_cast<QKeyEvent *>(event);
        if (keyEvent->key() == Qt::Key_Escape
            && m_density == Density::Hidden
            && m_transientReveal) {
            m_transientReveal = false;
            m_stack->hide();
            return true;
        }
    }
    return QWidget::eventFilter(watched, event);
}

void CommandBand::changeEvent(QEvent *event)
{
    QWidget::changeEvent(event);
    if (!event) {
        return;
    }
    if (event->type() == QEvent::DevicePixelRatioChange) {
        updateBrandIcon();
    } else if (event->type() == QEvent::FontChange || event->type() == QEvent::StyleChange) {
        updateWorkbookTitleMaxWidth();
    }
}

void CommandBand::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    if (!event) {
        return;
    }
    const bool compact = event->size().width() < 860;
    if (compact != m_compactHeader) {
        m_compactHeader = compact;
        updateResponsiveHeader();
    }
}

void CommandBand::setChartTypeControlsEnabled(bool enabled)
{
    for (auto it = m_chartTypeButtons.begin(); it != m_chartTypeButtons.end(); ++it) {
        if (it.value()) {
            it.value()->setEnabled(enabled);
        }
    }
}

void CommandBand::setActiveChartType(const QString &type)
{
    m_activeChartType = type;
    for (auto it = m_chartTypeButtons.begin(); it != m_chartTypeButtons.end(); ++it) {
        if (it.value()) {
            QSignalBlocker blocker(it.value());
            it.value()->setChecked(!type.isEmpty() && it.key() == type);
        }
    }
}

void CommandBand::setQuickAccessEnabled(bool saveEnabled, bool undoRedoEnabled)
{
    m_quickSaveAllowed = saveEnabled;
    m_quickUndoRedoAllowed = undoRedoEnabled;
    if (m_quickSaveHost) {
        m_quickSaveHost->setEnabled(saveEnabled);
    }
    if (m_quickHistoryHost) {
        m_quickHistoryHost->setEnabled(undoRedoEnabled);
    }
}

void CommandBand::setRelationalCommandsEnabled(bool enabled)
{
    if (!m_stack) {
        return;
    }
    if (QWidget *page = m_stack->widget(kPageTableAndSql)) {
        page->setEnabled(enabled);
    }
}

void CommandBand::setSheetCommandsEnabled(bool enabled)
{
    if (!m_stack) {
        return;
    }
    for (int idx : {0, 1, 2, 3, kPageChartDesign}) {
        if (QWidget *page = m_stack->widget(idx)) {
            page->setEnabled(enabled);
        }
    }
    for (QWidget *group : m_viewSheetGroups) {
        if (group) {
            group->setEnabled(enabled);
        }
    }
}

void CommandBand::setViewDocksGroupEnabled(bool enabled)
{
    for (QWidget *group : m_viewNonSheetGroups) {
        if (group) {
            group->setEnabled(enabled);
        }
    }
}

void CommandBand::setWorkspaceModeSwitchEnabled(bool enabled)
{
    if (m_modeSheetsButton) {
        m_modeSheetsButton->setEnabled(enabled);
    }
    if (m_modeSqlButton) {
        m_modeSqlButton->setEnabled(enabled);
    }
}

void CommandBand::updateBrandIcon()
{
    if (!m_brandIconLabel) {
        return;
    }

    const qreal dpr = devicePixelRatioF() > 0.0 ? devicePixelRatioF() : 1.0;
    const int logicalPx = 18;
    const int physicalPx = qMax(1, qRound(static_cast<qreal>(logicalPx) * dpr));

    QPixmap brand(QStringLiteral(":/icons/datahorizon.png"));
    if (!brand.isNull()) {
        QPixmap scaled = brand.scaled(
            physicalPx, physicalPx, Qt::KeepAspectRatio, Qt::SmoothTransformation);
        scaled.setDevicePixelRatio(dpr);
        m_brandIconLabel->setPixmap(scaled);
        return;
    }

    const QPixmap fallback = UiIcons::pixmap(QStringLiteral("sheet"), logicalPx, dpr);
    if (!fallback.isNull()) {
        m_brandIconLabel->setPixmap(fallback);
        return;
    }

    m_brandIconLabel->setPixmap(
        UiIcons::icon(QStringLiteral("sheet")).pixmap(logicalPx, logicalPx));
}

void CommandBand::updateContextTone()
{
    QString tone;
    const int stackIdx = m_stack ? m_stack->currentIndex() : 0;
    if (stackIdx == kPageChartDesign) {
        tone = QStringLiteral("violet");
    } else if (stackIdx == kPageTableAndSql) {
        tone = QStringLiteral("sapphire");
    } else if (stackIdx == static_cast<int>(PrimaryTab::Python)) {
        tone = QStringLiteral("amber");
    }

    if (property("dhContextTone").toString() != tone) {
        setProperty("dhContextTone", tone);
        repolishWidget(this);
        repolishWidget(m_stack);
    }
}

void CommandBand::updateDensityControls()
{
    if (!m_densityButton) {
        return;
    }

    const QString upChevron(QChar(0x2303));
    const QString downChevron(QChar(0x2304));

    switch (m_density) {
    case Density::Expanded:
        m_densityButton->setText(upChevron);
        m_densityButton->setToolTip(tr("Command Band: Expanded (click for Compact)"));
        m_densityButton->setAccessibleName(
            tr("Command Band density: Expanded. Activate to switch to Compact."));
        break;
    case Density::Compact:
        m_densityButton->setText(upChevron);
        m_densityButton->setToolTip(tr("Command Band: Compact (click to Hide)"));
        m_densityButton->setAccessibleName(
            tr("Command Band density: Compact. Activate to hide Command Band."));
        break;
    case Density::Hidden:
        m_densityButton->setText(downChevron);
        m_densityButton->setToolTip(tr("Command Band: Hidden (click to Expand)"));
        m_densityButton->setAccessibleName(
            tr("Command Band density: Hidden. Activate to expand Command Band."));
        break;
    }
}

void CommandBand::updateWorkbookTitleMaxWidth()
{
    if (!m_workbookTitleLabel) {
        return;
    }
    const int textWidth =
        m_workbookTitleLabel->fontMetrics().horizontalAdvance(m_workbookTitleLabel->text());
    m_workbookTitleLabel->setMaximumWidth(qBound(24, textWidth + 8, 180));
}

void CommandBand::updateResponsiveHeader()
{
    if (m_workbookStoragePill) {
        m_workbookStoragePill->setVisible(!m_storagePillText.isEmpty() && !m_compactHeader);
    }
    if (m_paletteButton) {
        if (m_compactHeader) {
            m_paletteButton->setToolButtonStyle(Qt::ToolButtonIconOnly);
            m_paletteButton->setText(QString());
            m_paletteButton->setFixedWidth(26);
        } else {
            m_paletteButton->setMinimumWidth(0);
            m_paletteButton->setMaximumWidth(QWIDGETSIZE_MAX);
            m_paletteButton->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
            m_paletteButton->setText(m_paletteFullText);
        }
    }
}

void CommandBand::applyBandDensity(Density effectiveDensity)
{
    const bool compact = (effectiveDensity == Density::Compact);
    m_stack->setFixedHeight(compact ? kCompactBandHeightPx : kExpandedBandHeightPx);

    for (QToolButton *btn : m_bandPrimaryButtons) {
        if (!btn) {
            continue;
        }
        if (compact) {
            btn->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
            btn->setIconSize(QSize(16, 16));
            btn->setFixedHeight(26);
        } else {
            btn->setToolButtonStyle(Qt::ToolButtonTextUnderIcon);
            btn->setIconSize(QSize(20, 20));
            btn->setFixedHeight(48);
        }
    }

    for (QToolButton *btn : m_bandSecondaryButtons) {
        if (!btn) {
            continue;
        }
        btn->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
        if (compact) {
            btn->setIconSize(QSize(16, 16));
            btn->setFixedHeight(26);
        } else {
            btn->setIconSize(QSize(14, 14));
            btn->setFixedHeight(23);
        }
    }

    for (const SecondaryPair &pair : m_secondaryPairs) {
        if (!pair.layout) {
            continue;
        }
        pair.layout->setDirection(
            compact ? QBoxLayout::LeftToRight : QBoxLayout::TopToBottom);
        pair.layout->setSpacing(compact ? 3 : 1);
    }

    const int dividerHeight = compact ? 20 : 34;
    for (QFrame *divider : m_groupDividers) {
        if (divider) {
            divider->setFixedHeight(dividerHeight);
        }
    }
}

void CommandBand::updateGroupVisibility()
{
    for (const SecondaryPair &pair : m_secondaryPairs) {
        bool anyVisible = false;
        for (QToolButton *btn : pair.buttons) {
            if (btn && !btn->isHidden()) {
                anyVisible = true;
                break;
            }
        }
        if (pair.container) {
            pair.container->setVisible(anyVisible);
        }
    }

    for (int p = 0; p < kTotalPageCount; ++p) {
        bool anyPriorGroupVisible = false;
        for (BandGroup &group : m_pageGroups[p]) {
            bool groupVisible = false;
            for (QWidget *item : group.trackedItems) {
                if (item && !item->isHidden()) {
                    groupVisible = true;
                    break;
                }
            }
            if (group.container) {
                group.container->setVisible(groupVisible);
            }
            if (group.leadingDivider) {
                group.leadingDivider->setVisible(groupVisible && anyPriorGroupVisible);
            }
            if (groupVisible) {
                anyPriorGroupVisible = true;
            }
        }
    }
}

int CommandBand::stackIndexForTab(int tabIndex) const
{
    if (tabIndex >= 0 && tabIndex < kPrimaryTabCount) {
        return tabIndex;
    }
    if (tabIndex == kPrimaryTabCount) {
        if (m_contextTab == ContextTab::ChartDesign) {
            return kPageChartDesign;
        }
        if (m_contextTab == ContextTab::TableAndSql) {
            return kPageTableAndSql;
        }
    }
    return 0;
}

void CommandBand::onCurrentTabChanged(int index)
{
    if (index >= 0 && index < kPrimaryTabCount) {
        m_lastPrimaryTab = static_cast<PrimaryTab>(index);
    }
    m_stack->setCurrentIndex(stackIndexForTab(index));
    updateContextTone();
}

void CommandBand::onTabBarClicked(int index)
{
    const int previousIndex = m_tabIndexBeforePress;
    m_tabIndexBeforePress = -1;

    if (index < 0 || m_density != Density::Hidden) {
        return;
    }

    if (m_transientReveal && previousIndex == index) {
        m_transientReveal = false;
        m_stack->hide();
    } else {
        m_transientReveal = true;
        applyBandDensity(Density::Expanded);
        m_stack->show();
    }
}
