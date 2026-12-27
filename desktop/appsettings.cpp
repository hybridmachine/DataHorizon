// SPDX-License-Identifier: GPL-3.0-only

#include "appsettings.h"
#include "uiicons.h"

#include <QAbstractItemView>
#include <QCheckBox>
#include <QDir>
#include <QFileInfo>
#include <QFont>
#include <QFontDatabase>
#include <QFrame>
#include <QHBoxLayout>
#include <QLabel>
#include <QListWidget>
#include <QListWidgetItem>
#include <QPushButton>
#include <QSettings>
#include <QSignalBlocker>
#include <QSize>
#include <QStackedWidget>
#include <QtGlobal>
#include <QVBoxLayout>
#include <QWidget>
#include <filesystem>
#include <system_error>

namespace {

constexpr const char *kShowFunctionHelperKey = "formulaHelper/showOnFunctionEdit";
constexpr const char *kShowTooltipWhenOffKey = "formulaHelper/showTooltipWhenOff";
constexpr const char *kRecentWorkbooksKey = "recentWorkbooks/paths";

// One spelling for each file. A file that is gone has no canonical path, so its absolute path has to do.
QString normalizedPath(const QString &path)
{
    if (path.isEmpty()) {
        return {};
    }
    const QFileInfo info(path);
    const QString canonical = info.canonicalFilePath();
    return canonical.isEmpty() ? QDir::cleanPath(info.absoluteFilePath()) : canonical;
}

bool samePath(const QString &left, const QString &right)
{
    if (left == right) {
        return true;
    }
#if defined(Q_OS_WIN)
    return left.compare(right, Qt::CaseInsensitive) == 0;
#elif defined(Q_OS_MACOS)
    // A volume can tell upper from lower case, so ask whether the two names lead to one file.
    std::error_code error;
    return left.compare(right, Qt::CaseInsensitive) == 0
        && std::filesystem::equivalent(QFileInfo(left).filesystemFilePath(), QFileInfo(right).filesystemFilePath(), error);
#else
    return false;
#endif
}

void removePath(QStringList &paths, const QString &path)
{
    paths.removeIf([&path](const QString &listed) {
        return samePath(listed, path) || samePath(normalizedPath(listed), path);
    });
}

QFont makeHeadingFont(const QFont &base)
{
    QFont font = base;
    font.setWeight(QFont::Bold);
    if (font.pointSizeF() > 0.0) {
        font.setPointSizeF(font.pointSizeF() + 3.0);
    } else if (font.pixelSize() > 0) {
        font.setPixelSize(font.pixelSize() + 4);
    }
    return font;
}

QFont makeSubheadingFont(const QFont &base)
{
    QFont font = base;
    font.setWeight(QFont::DemiBold);
    return font;
}

QFont makeCaptionFont(const QFont &base)
{
    QFont font = base;
    if (font.pointSizeF() > 0.0) {
        font.setPointSizeF(qMax(8.5, font.pointSizeF() - 1.0));
    } else if (font.pixelSize() > 0) {
        font.setPixelSize(qMax(10, font.pixelSize() - 1));
    }
    return font;
}

} // namespace

AppSettings::AppSettings(const QString &uiSettingsPath)
    : m_uiSettingsPath(uiSettingsPath)
{
}

bool AppSettings::showFunctionHelperOnEdit() const
{
    if (m_uiSettingsPath.isEmpty()) {
        return true;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    return settings.value(QString::fromLatin1(kShowFunctionHelperKey), true).toBool();
}

void AppSettings::setShowFunctionHelperOnEdit(bool enabled)
{
    if (m_uiSettingsPath.isEmpty()) {
        return;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    settings.setValue(QString::fromLatin1(kShowFunctionHelperKey), enabled);
    settings.sync();
}

bool AppSettings::showCompactTooltipWhenHelperOff() const
{
    if (m_uiSettingsPath.isEmpty()) {
        return true;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    return settings.value(QString::fromLatin1(kShowTooltipWhenOffKey), true).toBool();
}

void AppSettings::setShowCompactTooltipWhenHelperOff(bool enabled)
{
    if (m_uiSettingsPath.isEmpty()) {
        return;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    settings.setValue(QString::fromLatin1(kShowTooltipWhenOffKey), enabled);
    settings.sync();
}

void AppSettings::resetFormulaHelperDefaults()
{
    if (m_uiSettingsPath.isEmpty()) {
        return;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    settings.setValue(QString::fromLatin1(kShowFunctionHelperKey), true);
    settings.setValue(QString::fromLatin1(kShowTooltipWhenOffKey), true);
    settings.sync();
}

QStringList AppSettings::recentWorkbooks() const
{
    if (m_uiSettingsPath.isEmpty()) {
        return {};
    }
    const QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    QStringList paths;
    // The file can be edited by hand, so the list is checked again.
    for (const QString &path : settings.value(QString::fromLatin1(kRecentWorkbooksKey)).toStringList()) {
        if (paths.size() < MaxRecentWorkbooks && QFileInfo(path).isAbsolute()) {
            paths.append(path);
        }
    }
    return paths;
}

void AppSettings::addRecentWorkbook(const QString &path)
{
    const QString normalized = normalizedPath(path);
    if (normalized.isEmpty()) {
        return;
    }
    QStringList paths = recentWorkbooks();
    removePath(paths, normalized);
    paths.prepend(normalized);
    setRecentWorkbooks(paths.mid(0, MaxRecentWorkbooks));
}

void AppSettings::removeRecentWorkbook(const QString &path)
{
    QStringList paths = recentWorkbooks();
    removePath(paths, normalizedPath(path));
    setRecentWorkbooks(paths);
}

void AppSettings::clearRecentWorkbooks()
{
    setRecentWorkbooks({});
}

void AppSettings::setRecentWorkbooks(const QStringList &paths)
{
    if (m_uiSettingsPath.isEmpty()) {
        return;
    }
    QSettings settings(m_uiSettingsPath, QSettings::IniFormat);
    if (paths.isEmpty()) {
        settings.remove(QString::fromLatin1(kRecentWorkbooksKey));
    } else {
        settings.setValue(QString::fromLatin1(kRecentWorkbooksKey), paths);
    }
    settings.sync();
}

QString AppSettings::settingsFilePath() const
{
    return m_uiSettingsPath;
}

AppSettingsDialog::AppSettingsDialog(const QString &uiSettingsPath, QWidget *parent)
    : QDialog(parent)
    , m_settings(uiSettingsPath)
{
    setObjectName(QStringLiteral("appSettingsDialog"));
    setWindowTitle(tr("DataHorizon Settings"));
    setAccessibleName(tr("DataHorizon Settings"));
    setMinimumSize(640, 420);
    resize(680, 450);

    auto *rootLayout = new QVBoxLayout(this);
    rootLayout->setContentsMargins(0, 0, 0, 0);
    rootLayout->setSpacing(0);

    auto *bodyWidget = new QWidget(this);
    bodyWidget->setObjectName(QStringLiteral("settingsBody"));
    auto *bodyLayout = new QHBoxLayout(bodyWidget);
    bodyLayout->setContentsMargins(0, 0, 0, 0);
    bodyLayout->setSpacing(0);

    m_categoryList = new QListWidget(bodyWidget);
    m_categoryList->setObjectName(QStringLiteral("settingsCategoryList"));
    m_categoryList->setAccessibleName(tr("Settings categories"));
    m_categoryList->setFixedWidth(164);
    m_categoryList->setFrameShape(QFrame::NoFrame);
    m_categoryList->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_categoryList->setSelectionMode(QAbstractItemView::SingleSelection);
    m_categoryList->setFocusPolicy(Qt::StrongFocus);
    m_categoryList->setIconSize(QSize(16, 16));

    auto *generalItem = new QListWidgetItem(tr("General"), m_categoryList);
    generalItem->setSizeHint(QSize(148, 34));

    auto *formulasItem = new QListWidgetItem(UiIcons::icon(QStringLiteral("fx")),
                                             tr("Formulas"),
                                             m_categoryList);
    formulasItem->setSizeHint(QSize(148, 34));

    auto *appearanceItem = new QListWidgetItem(tr("Appearance"), m_categoryList);
    appearanceItem->setSizeHint(QSize(148, 34));

    bodyLayout->addWidget(m_categoryList);

    m_pages = new QStackedWidget(bodyWidget);
    m_pages->setObjectName(QStringLiteral("settingsPages"));
    m_pages->addWidget(buildGeneralPage());
    m_pages->addWidget(buildFormulasPage());
    m_pages->addWidget(buildAppearancePage());
    bodyLayout->addWidget(m_pages, 1);

    rootLayout->addWidget(bodyWidget, 1);

    auto *footer = new QWidget(this);
    footer->setObjectName(QStringLiteral("settingsFooter"));
    auto *footerLayout = new QHBoxLayout(footer);
    footerLayout->setContentsMargins(16, 12, 16, 12);
    footerLayout->setSpacing(12);

    m_resetDefaultsButton = new QPushButton(tr("Reset Defaults"), footer);
    m_resetDefaultsButton->setObjectName(QStringLiteral("settingsResetDefaultsButton"));
    m_resetDefaultsButton->setAccessibleName(tr("Reset Defaults"));
    m_resetDefaultsButton->setAutoDefault(false);
    footerLayout->addWidget(m_resetDefaultsButton);

    m_savedNote = new QLabel(tr("Changes apply immediately"), footer);
    m_savedNote->setObjectName(QStringLiteral("settingsSavedNote"));
    m_savedNote->setFont(makeCaptionFont(font()));
    footerLayout->addWidget(m_savedNote);

    footerLayout->addStretch(1);

    m_closeButton = new QPushButton(tr("Close"), footer);
    m_closeButton->setObjectName(QStringLiteral("settingsCloseButton"));
    m_closeButton->setAccessibleName(tr("Close"));
    m_closeButton->setDefault(true);
    m_closeButton->setAutoDefault(true);
    footerLayout->addWidget(m_closeButton);

    rootLayout->addWidget(footer);

    connect(m_categoryList, &QListWidget::currentRowChanged, this, [this](int row) {
        if (row >= 0 && row < m_pages->count()) {
            m_pages->setCurrentIndex(row);
        }
    });

    connect(m_showFunctionHelperCheckbox, &QCheckBox::toggled, this, [this](bool enabled) {
        m_settings.setShowFunctionHelperOnEdit(enabled);
        emit showFunctionHelperChanged(enabled);
    });

    connect(m_showTooltipWhenOffCheckbox, &QCheckBox::toggled, this, [this](bool enabled) {
        m_settings.setShowCompactTooltipWhenHelperOff(enabled);
        emit showTooltipWhenOffChanged(enabled);
    });

    connect(m_resetDefaultsButton, &QPushButton::clicked, this, &AppSettingsDialog::applyResetDefaults);
    connect(m_closeButton, &QPushButton::clicked, this, &QDialog::accept);

    openPage(Page::Formulas);
}

void AppSettingsDialog::openPage(Page page)
{
    const int index = static_cast<int>(page);
    if (!m_pages || index < 0 || index >= m_pages->count()) {
        return;
    }
    if (m_categoryList && m_categoryList->currentRow() != index) {
        const QSignalBlocker blocker(m_categoryList);
        m_categoryList->setCurrentRow(index);
    }
    m_pages->setCurrentIndex(index);
}

AppSettingsDialog::Page AppSettingsDialog::currentPage() const
{
    const int index = m_pages ? m_pages->currentIndex() : static_cast<int>(Page::Formulas);
    switch (index) {
    case 0:
        return Page::General;
    case 1:
        return Page::Formulas;
    case 2:
        return Page::Appearance;
    default:
        return Page::Formulas;
    }
}

QWidget *AppSettingsDialog::buildGeneralPage()
{
    auto *page = new QWidget(m_pages);
    page->setObjectName(QStringLiteral("settingsGeneralPage"));

    auto *layout = new QVBoxLayout(page);
    layout->setContentsMargins(24, 20, 24, 20);
    layout->setSpacing(14);

    auto *title = new QLabel(tr("General"), page);
    title->setObjectName(QStringLiteral("settingsGeneralTitle"));
    title->setFont(makeHeadingFont(font()));
    layout->addWidget(title);

    auto *subtitle = new QLabel(
        tr("User preferences are saved automatically in a local settings file."),
        page);
    subtitle->setObjectName(QStringLiteral("settingsGeneralSubtitle"));
    subtitle->setWordWrap(true);
    layout->addWidget(subtitle);

    auto *card = new QFrame(page);
    card->setObjectName(QStringLiteral("settingsGeneralCard"));
    card->setFrameShape(QFrame::StyledPanel);
    auto *cardLayout = new QVBoxLayout(card);
    cardLayout->setContentsMargins(16, 14, 16, 14);
    cardLayout->setSpacing(8);

    auto *storageHeading = new QLabel(tr("Preferences Storage Path"), card);
    storageHeading->setFont(makeSubheadingFont(font()));
    cardLayout->addWidget(storageHeading);

    const QString pathText = m_settings.settingsFilePath().isEmpty()
        ? tr("(Not configured)")
        : m_settings.settingsFilePath();
    auto *pathLabel = new QLabel(pathText, card);
    pathLabel->setObjectName(QStringLiteral("settingsStoragePathLabel"));
    pathLabel->setWordWrap(true);
    pathLabel->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::TextSelectableByKeyboard);
    pathLabel->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));
    cardLayout->addWidget(pathLabel);

    layout->addWidget(card);
    layout->addStretch(1);
    return page;
}

QWidget *AppSettingsDialog::buildFormulasPage()
{
    auto *page = new QWidget(m_pages);
    page->setObjectName(QStringLiteral("settingsFormulasPage"));

    auto *layout = new QVBoxLayout(page);
    layout->setContentsMargins(24, 20, 24, 20);
    layout->setSpacing(14);

    auto *title = new QLabel(tr("Formulas"), page);
    title->setObjectName(QStringLiteral("settingsFormulasTitle"));
    title->setFont(makeHeadingFont(font()));
    layout->addWidget(title);

    auto *subtitle = new QLabel(
        tr("Configure inline formula editing assistance and parameter hints."),
        page);
    subtitle->setObjectName(QStringLiteral("settingsFormulasSubtitle"));
    subtitle->setWordWrap(true);
    layout->addWidget(subtitle);

    // Primary highlighted card
    auto *primaryCard = new QFrame(page);
    primaryCard->setObjectName(QStringLiteral("settingsPrimaryCard"));
    primaryCard->setFrameShape(QFrame::StyledPanel);
    auto *primaryLayout = new QVBoxLayout(primaryCard);
    primaryLayout->setContentsMargins(16, 14, 16, 14);
    primaryLayout->setSpacing(8);

    auto *primaryHeaderRow = new QHBoxLayout();
    primaryHeaderRow->setContentsMargins(0, 0, 0, 0);
    primaryHeaderRow->setSpacing(8);

    m_showFunctionHelperCheckbox = new QCheckBox(
        tr("Show function helper on function edit"),
        primaryCard);
    m_showFunctionHelperCheckbox->setObjectName(QStringLiteral("settingsShowFunctionHelperCheckbox"));
    m_showFunctionHelperCheckbox->setAccessibleName(tr("Show function helper on function edit"));
    m_showFunctionHelperCheckbox->setFont(makeSubheadingFont(font()));
    m_showFunctionHelperCheckbox->setChecked(m_settings.showFunctionHelperOnEdit());
    primaryHeaderRow->addWidget(m_showFunctionHelperCheckbox);

    primaryHeaderRow->addStretch(1);

    auto *defaultPill = new QLabel(tr("Default: On"), primaryCard);
    defaultPill->setObjectName(QStringLiteral("settingsDefaultPill"));
    defaultPill->setAlignment(Qt::AlignCenter);
    defaultPill->setFont(makeCaptionFont(font()));
    primaryHeaderRow->addWidget(defaultPill, 0, Qt::AlignVCenter);

    primaryLayout->addLayout(primaryHeaderRow);

    auto *primaryDescription = new QLabel(
        tr("Automatically display parameter input fields and function documentation directly below the active cell when starting or editing a function."),
        primaryCard);
    primaryDescription->setObjectName(QStringLiteral("settingsPrimaryDescription"));
    primaryDescription->setWordWrap(true);
    primaryLayout->addWidget(primaryDescription);

    auto *syncCaption = new QLabel(
        tr("Stays synchronized with the \"Show on function edit\" checkbox in the Function Helper dialog."),
        primaryCard);
    syncCaption->setObjectName(QStringLiteral("settingsSyncCaption"));
    syncCaption->setWordWrap(true);
    syncCaption->setFont(makeCaptionFont(font()));
    primaryLayout->addWidget(syncCaption);

    layout->addWidget(primaryCard);

    // Secondary card
    auto *secondaryCard = new QFrame(page);
    secondaryCard->setObjectName(QStringLiteral("settingsSecondaryCard"));
    secondaryCard->setFrameShape(QFrame::StyledPanel);
    auto *secondaryLayout = new QVBoxLayout(secondaryCard);
    secondaryLayout->setContentsMargins(16, 14, 16, 14);
    secondaryLayout->setSpacing(8);

    m_showTooltipWhenOffCheckbox = new QCheckBox(
        tr("Show compact 1-line argument signature tooltip when helper is off"),
        secondaryCard);
    m_showTooltipWhenOffCheckbox->setObjectName(QStringLiteral("settingsShowTooltipWhenOffCheckbox"));
    m_showTooltipWhenOffCheckbox->setAccessibleName(
        tr("Show compact 1-line argument signature tooltip when helper is off"));
    m_showTooltipWhenOffCheckbox->setFont(makeSubheadingFont(font()));
    m_showTooltipWhenOffCheckbox->setChecked(m_settings.showCompactTooltipWhenHelperOff());
    secondaryLayout->addWidget(m_showTooltipWhenOffCheckbox);

    auto *secondaryDescription = new QLabel(
        tr("Keep a lightweight single-line argument hint visible while editing formulas when automatic Function Helper display is turned off."),
        secondaryCard);
    secondaryDescription->setObjectName(QStringLiteral("settingsSecondaryDescription"));
    secondaryDescription->setWordWrap(true);
    secondaryLayout->addWidget(secondaryDescription);

    layout->addWidget(secondaryCard);
    layout->addStretch(1);
    return page;
}

QWidget *AppSettingsDialog::buildAppearancePage()
{
    auto *page = new QWidget(m_pages);
    page->setObjectName(QStringLiteral("settingsAppearancePage"));

    auto *layout = new QVBoxLayout(page);
    layout->setContentsMargins(24, 20, 24, 20);
    layout->setSpacing(14);

    auto *title = new QLabel(tr("Appearance"), page);
    title->setObjectName(QStringLiteral("settingsAppearanceTitle"));
    title->setFont(makeHeadingFont(font()));
    layout->addWidget(title);

    auto *card = new QFrame(page);
    card->setObjectName(QStringLiteral("settingsAppearanceCard"));
    card->setFrameShape(QFrame::StyledPanel);
    auto *cardLayout = new QVBoxLayout(card);
    cardLayout->setContentsMargins(16, 14, 16, 14);
    cardLayout->setSpacing(8);

    auto *note = new QLabel(
        tr("Command Band density and Workbook Navigator layout are managed from the View tab and saved alongside these preferences."),
        card);
    note->setObjectName(QStringLiteral("settingsAppearanceNote"));
    note->setWordWrap(true);
    cardLayout->addWidget(note);

    layout->addWidget(card);
    layout->addStretch(1);
    return page;
}

void AppSettingsDialog::applyResetDefaults()
{
    const bool prevHelperSetting = m_settings.showFunctionHelperOnEdit();
    const bool prevTooltipSetting = m_settings.showCompactTooltipWhenHelperOff();
    const bool prevHelperChecked = m_showFunctionHelperCheckbox->isChecked();
    const bool prevTooltipChecked = m_showTooltipWhenOffCheckbox->isChecked();

    m_settings.resetFormulaHelperDefaults();

    const bool nextHelper = m_settings.showFunctionHelperOnEdit();
    const bool nextTooltip = m_settings.showCompactTooltipWhenHelperOff();

    {
        const QSignalBlocker helperBlocker(m_showFunctionHelperCheckbox);
        const QSignalBlocker tooltipBlocker(m_showTooltipWhenOffCheckbox);
        m_showFunctionHelperCheckbox->setChecked(nextHelper);
        m_showTooltipWhenOffCheckbox->setChecked(nextTooltip);
    }

    if (nextHelper != prevHelperSetting || nextHelper != prevHelperChecked) {
        emit showFunctionHelperChanged(nextHelper);
    }
    if (nextTooltip != prevTooltipSetting || nextTooltip != prevTooltipChecked) {
        emit showTooltipWhenOffChanged(nextTooltip);
    }
}
