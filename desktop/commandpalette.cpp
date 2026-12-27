// SPDX-License-Identifier: GPL-3.0-only
#include "commandpalette.h"
#include "uiicons.h"

#include <QAction>
#include <QColor>
#include <QEvent>
#include <QFont>
#include <QFontMetrics>
#include <QFrame>
#include <QGuiApplication>
#include <QHBoxLayout>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QListWidgetItem>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QPixmap>
#include <QPointer>
#include <QRect>
#include <QScreen>
#include <QSignalBlocker>
#include <QStyledItemDelegate>
#include <QVBoxLayout>
#include <algorithm>
#include <optional>

namespace {

enum PaletteItemRole {
    IdRole = Qt::UserRole + 1,
    CategoryRole,
    ShortcutRole,
    EntryIndexRole
};

struct BadgeColors {
    QColor background;
    QColor border;
    QColor text;
};

BadgeColors badgeColorsForCategory(const QString &category) {
    const QString key = category.trimmed().toLower();
    if (key.contains(QLatin1String("python")) || key.contains(QLatin1String("macro"))
        || key.contains(QLatin1String("rule"))) {
        return {QColor("#FFFBEB"), QColor("#FDE68A"), QColor("#B45309")};
    }
    if (key.contains(QLatin1String("data")) || key.contains(QLatin1String("table"))
        || key.contains(QLatin1String("sql")) || key.contains(QLatin1String("query"))
        || key.contains(QLatin1String("relation"))) {
        return {QColor("#EFF6FF"), QColor("#BFDBFE"), QColor("#1D4ED8")};
    }
    if (key.contains(QLatin1String("chart")) || key.contains(QLatin1String("view"))
        || key.contains(QLatin1String("insert"))) {
        return {QColor("#F5F3FF"), QColor("#DDD6FE"), QColor("#6D28D9")};
    }
    if (key.contains(QLatin1String("home")) || key.contains(QLatin1String("formula"))
        || key.contains(QLatin1String("sheet"))) {
        return {QColor("#ECFDF5"), QColor("#A7F3D0"), QColor("#0F766E")};
    }
    return {QColor("#F1F5F9"), QColor("#E2E8F0"), QColor("#475569")};
}

class CommandPaletteDelegate : public QStyledItemDelegate {
public:
    explicit CommandPaletteDelegate(QObject *parent = nullptr)
        : QStyledItemDelegate(parent) {}

    QSize sizeHint(const QStyleOptionViewItem &option, const QModelIndex &index) const override {
        Q_UNUSED(index)
        return QSize(option.rect.width(), 40);
    }

    void paint(QPainter *painter,
               const QStyleOptionViewItem &option,
               const QModelIndex &index) const override {
        painter->save();
        painter->setRenderHint(QPainter::Antialiasing, true);

        const bool selected = (option.state & QStyle::State_Selected) != 0;
        const bool hovered = (option.state & QStyle::State_MouseOver) != 0;

        const QRect rowRect = option.rect.adjusted(6, 2, -6, -2);
        if (selected) {
            QPainterPath path;
            path.addRoundedRect(rowRect, 6.0, 6.0);
            painter->fillPath(path, QColor("#ECFDF5"));
            painter->setPen(QPen(QColor("#99F6E4"), 1.0));
            painter->drawPath(path);
        } else if (hovered) {
            QPainterPath path;
            path.addRoundedRect(rowRect, 6.0, 6.0);
            painter->fillPath(path, QColor("#F8FAFC"));
        }

        QRect content = rowRect.adjusted(10, 4, -10, -4);

        const QIcon icon = qvariant_cast<QIcon>(index.data(Qt::DecorationRole));
        if (!icon.isNull()) {
            const QRect iconRect(content.left(),
                                 content.top() + (content.height() - 18) / 2,
                                 18,
                                 18);
            icon.paint(painter, iconRect, Qt::AlignCenter, QIcon::Normal);
            content.setLeft(iconRect.right() + 10);
        }

        QFont pillFont = option.font;
        if (pillFont.pointSizeF() > 0.0) {
            pillFont.setPointSizeF(qMax(8.5, pillFont.pointSizeF() - 1.5));
        } else if (pillFont.pixelSize() > 0) {
            pillFont.setPixelSize(qMax(10, pillFont.pixelSize() - 2));
        }
        const QFontMetrics pillMetrics(pillFont);

        const QString shortcut = index.data(ShortcutRole).toString();
        if (!shortcut.isEmpty()) {
            const int pillW = pillMetrics.horizontalAdvance(shortcut) + 14;
            const int pillH = 22;
            const QRect pillRect(content.right() - pillW + 1,
                                 content.top() + (content.height() - pillH) / 2,
                                 pillW,
                                 pillH);
            if (pillRect.left() > content.left() + 40) {
                QPainterPath pillPath;
                pillPath.addRoundedRect(pillRect, 4.0, 4.0);
                painter->fillPath(pillPath, selected ? QColor("#FFFFFF") : QColor("#F1F5F9"));
                painter->setPen(QPen(selected ? QColor("#99F6E4") : QColor("#CBD5E1"), 1.0));
                painter->drawPath(pillPath);
                painter->setFont(pillFont);
                painter->setPen(selected ? QColor("#0F766E") : QColor("#475569"));
                painter->drawText(pillRect, Qt::AlignCenter, shortcut);
                content.setRight(pillRect.left() - 8);
            }
        }

        const QString category = index.data(CategoryRole).toString();
        if (!category.isEmpty()) {
            QFont badgeFont = pillFont;
            badgeFont.setWeight(QFont::Medium);
            const QFontMetrics badgeMetrics(badgeFont);
            const int badgeW = badgeMetrics.horizontalAdvance(category) + 14;
            const int badgeH = 20;
            const QRect badgeRect(content.right() - badgeW + 1,
                                  content.top() + (content.height() - badgeH) / 2,
                                  badgeW,
                                  badgeH);
            if (badgeRect.left() > content.left() + 40) {
                const BadgeColors colors = badgeColorsForCategory(category);
                QPainterPath badgePath;
                badgePath.addRoundedRect(badgeRect, 10.0, 10.0);
                painter->fillPath(badgePath, colors.background);
                painter->setPen(QPen(colors.border, 1.0));
                painter->drawPath(badgePath);
                painter->setFont(badgeFont);
                painter->setPen(colors.text);
                painter->drawText(badgeRect, Qt::AlignCenter, category);
                content.setRight(badgeRect.left() - 10);
            }
        }

        const QString label = index.data(Qt::DisplayRole).toString();
        QFont labelFont = option.font;
        labelFont.setWeight(selected ? QFont::DemiBold : QFont::Medium);
        const QFontMetrics labelMetrics(labelFont);
        const QString elided = labelMetrics.elidedText(label, Qt::ElideRight, qMax(0, content.width()));
        painter->setFont(labelFont);
        painter->setPen(selected ? QColor("#0A3644") : QColor("#0F172A"));
        painter->drawText(content, Qt::AlignVCenter | Qt::AlignLeft, elided);

        painter->restore();
    }
};

QString wordInitials(const QString &text) {
    QString initials;
    bool prevAlphaNum = false;
    for (const QChar ch : text) {
        const bool isAlphaNum = ch.isLetterOrNumber();
        if (isAlphaNum && !prevAlphaNum) {
            initials.append(ch.toLower());
        }
        prevAlphaNum = isAlphaNum;
    }
    return initials;
}

int findWordPrefixMatch(const QString &haystackLower, const QString &needleLower) {
    qsizetype pos = haystackLower.indexOf(needleLower);
    while (pos >= 0) {
        if (pos == 0 || !haystackLower.at(pos - 1).isLetterOrNumber()) {
            return static_cast<int>(pos);
        }
        pos = haystackLower.indexOf(needleLower, pos + 1);
    }
    return -1;
}

bool allTokensPresent(const QStringList &tokens, const QString &haystackLower) {
    for (const QString &token : tokens) {
        if (!haystackLower.contains(token)) {
            return false;
        }
    }
    return true;
}

int findSubsequenceStart(const QString &compactNeedle, const QString &haystackLower) {
    if (compactNeedle.isEmpty()) {
        return -1;
    }
    qsizetype needleIdx = 0;
    int firstPos = -1;
    for (qsizetype i = 0; i < haystackLower.size() && needleIdx < compactNeedle.size(); ++i) {
        if (haystackLower.at(i) == compactNeedle.at(needleIdx)) {
            if (firstPos < 0) {
                firstPos = static_cast<int>(i);
            }
            ++needleIdx;
        }
    }
    return (needleIdx == compactNeedle.size()) ? firstPos : -1;
}

struct MatchScore {
    int rank = 999;
    int matchPos = 9999;
};

std::optional<MatchScore> scoreEntry(const CommandPaletteDialog::Entry &entry,
                                     const QString &queryLower,
                                     const QStringList &tokens,
                                     const QString &compactQuery) {
    const QString labelLower = entry.label.toLower();
    const QString catLower = entry.category.toLower();
    const QString combinedLower = catLower.isEmpty()
        ? labelLower
        : (labelLower + QLatin1Char(' ') + catLower);

    if (labelLower == queryLower) {
        return MatchScore{0, 0};
    }
    if (labelLower.startsWith(queryLower)) {
        return MatchScore{1, 0};
    }
    const int wordPos = findWordPrefixMatch(labelLower, queryLower);
    if (wordPos >= 0) {
        return MatchScore{2, wordPos};
    }
    const qsizetype subPos = labelLower.indexOf(queryLower);
    if (subPos >= 0) {
        return MatchScore{3, static_cast<int>(subPos)};
    }
    if (tokens.size() > 1 && allTokensPresent(tokens, labelLower)) {
        return MatchScore{4, 0};
    }
    const QString labelInitials = wordInitials(labelLower);
    if (!compactQuery.isEmpty() && labelInitials.startsWith(compactQuery)) {
        return MatchScore{5, 0};
    }
    const int labelSeqPos = findSubsequenceStart(compactQuery, labelLower);
    if (labelSeqPos >= 0) {
        return MatchScore{6, labelSeqPos};
    }
    if (tokens.size() > 1 && allTokensPresent(tokens, combinedLower)) {
        return MatchScore{7, 0};
    }
    if (!catLower.isEmpty() && catLower.startsWith(queryLower)) {
        return MatchScore{8, 0};
    }
    if (!catLower.isEmpty()) {
        const qsizetype catSubPos = catLower.indexOf(queryLower);
        if (catSubPos >= 0) {
            return MatchScore{9, static_cast<int>(catSubPos)};
        }
    }
    if (!compactQuery.isEmpty() && wordInitials(combinedLower).contains(compactQuery)) {
        return MatchScore{10, 0};
    }
    const int combinedSeqPos = findSubsequenceStart(compactQuery, combinedLower);
    if (combinedSeqPos >= 0) {
        return MatchScore{11, combinedSeqPos};
    }
    return std::nullopt;
}

bool isEntryAvailable(const CommandPaletteDialog::Entry &entry) {
    if (entry.action) {
        return entry.action->isEnabled();
    }
    return static_cast<bool>(entry.callback);
}

} // namespace

CommandPaletteDialog::CommandPaletteDialog(QWidget *parent)
    : QDialog(parent, Qt::Dialog | Qt::FramelessWindowHint) {
    setObjectName(QStringLiteral("commandPaletteDialog"));
    setWindowTitle(tr("Command Palette"));
    setAccessibleName(tr("Command Palette"));
    setAccessibleDescription(tr("Search and run commands, sheets, tables, queries, and macros"));
    setWindowModality(parent ? Qt::WindowModal : Qt::NonModal);
    setMinimumWidth(480);
    resize(540, 380);

    auto *outerLayout = new QVBoxLayout(this);
    outerLayout->setContentsMargins(0, 0, 0, 0);
    outerLayout->setSpacing(0);

    auto *frame = new QFrame(this);
    frame->setObjectName(QStringLiteral("commandPaletteFrame"));
    frame->setFrameShape(QFrame::NoFrame);
    outerLayout->addWidget(frame);

    auto *frameLayout = new QVBoxLayout(frame);
    frameLayout->setContentsMargins(0, 0, 0, 0);
    frameLayout->setSpacing(0);

    auto *searchRow = new QWidget(frame);
    searchRow->setObjectName(QStringLiteral("commandPaletteSearchRow"));
    auto *searchLayout = new QHBoxLayout(searchRow);
    searchLayout->setContentsMargins(14, 10, 12, 10);
    searchLayout->setSpacing(10);

    m_searchIcon = new QLabel(searchRow);
    m_searchIcon->setObjectName(QStringLiteral("commandPaletteSearchIcon"));
    m_searchIcon->setFixedSize(16, 16);
    m_searchIcon->setAlignment(Qt::AlignCenter);
    m_searchIcon->setFocusPolicy(Qt::NoFocus);
    searchLayout->addWidget(m_searchIcon, 0, Qt::AlignVCenter);

    m_input = new QLineEdit(searchRow);
    m_input->setObjectName(QStringLiteral("commandPaletteInput"));
    m_input->setPlaceholderText(tr("Type a command, sheet, table, or query..."));
    m_input->setAccessibleName(tr("Search commands"));
    m_input->setClearButtonEnabled(true);
    m_input->setFrame(false);
    m_input->installEventFilter(this);
    searchLayout->addWidget(m_input, 1);

    auto *escHint = new QLabel(tr("Esc"), searchRow);
    escHint->setObjectName(QStringLiteral("commandPaletteEscHint"));
    escHint->setFocusPolicy(Qt::NoFocus);
    searchLayout->addWidget(escHint, 0, Qt::AlignVCenter);

    frameLayout->addWidget(searchRow);

    auto *divider = new QFrame(frame);
    divider->setObjectName(QStringLiteral("commandPaletteDivider"));
    divider->setFrameShape(QFrame::NoFrame);
    divider->setFixedHeight(1);
    frameLayout->addWidget(divider);

    m_list = new QListWidget(frame);
    m_list->setObjectName(QStringLiteral("commandPaletteList"));
    m_list->setAccessibleName(tr("Matching commands"));
    m_list->setFrameShape(QFrame::NoFrame);
    m_list->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_list->setSelectionMode(QAbstractItemView::SingleSelection);
    m_list->setUniformItemSizes(true);
    m_list->setMouseTracking(true);
    m_list->setItemDelegate(new CommandPaletteDelegate(m_list));
    m_list->installEventFilter(this);
    frameLayout->addWidget(m_list, 1);

    m_emptyLabel = new QLabel(tr("No matching commands"), frame);
    m_emptyLabel->setObjectName(QStringLiteral("commandPaletteEmptyLabel"));
    m_emptyLabel->setAlignment(Qt::AlignCenter);
    m_emptyLabel->setMinimumHeight(88);
    m_emptyLabel->hide();
    frameLayout->addWidget(m_emptyLabel, 1);

    auto *footerDivider = new QFrame(frame);
    footerDivider->setObjectName(QStringLiteral("commandPaletteFooterDivider"));
    footerDivider->setFrameShape(QFrame::NoFrame);
    footerDivider->setFixedHeight(1);
    frameLayout->addWidget(footerDivider);

    auto *footer = new QLabel(
        tr("\u2191\u2193 Navigate   \u00B7   \u21B5 Run   \u00B7   Esc Close"),
        frame);
    footer->setObjectName(QStringLiteral("commandPaletteFooter"));
    footer->setAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    footer->setFocusPolicy(Qt::NoFocus);
    frameLayout->addWidget(footer);

    setStyleSheet(QStringLiteral(
        "CommandPaletteDialog#commandPaletteDialog {"
        "  background-color: #FFFFFF;"
        "}"
        "QFrame#commandPaletteFrame {"
        "  background-color: #FFFFFF;"
        "  border: 1px solid #CBD5E1;"
        "}"
        "QWidget#commandPaletteSearchRow {"
        "  background-color: #FFFFFF;"
        "}"
        "QLineEdit#commandPaletteInput {"
        "  background: transparent;"
        "  color: #0F172A;"
        "  font-size: 14px;"
        "  padding: 2px 0px;"
        "}"
        "QLabel#commandPaletteEscHint {"
        "  background-color: #F1F5F9;"
        "  color: #64748B;"
        "  border: 1px solid #E2E8F0;"
        "  border-radius: 4px;"
        "  padding: 2px 6px;"
        "  font-size: 11px;"
        "}"
        "QFrame#commandPaletteDivider, QFrame#commandPaletteFooterDivider {"
        "  background-color: #E2E8F0;"
        "}"
        "QListWidget#commandPaletteList {"
        "  background-color: #FFFFFF;"
        "  outline: 0px;"
        "  padding: 4px 0px;"
        "}"
        "QLabel#commandPaletteEmptyLabel {"
        "  background-color: #FFFFFF;"
        "  color: #64748B;"
        "  font-size: 13px;"
        "}"
        "QLabel#commandPaletteFooter {"
        "  background-color: #F8FAFC;"
        "  color: #64748B;"
        "  font-size: 11px;"
        "  padding: 6px 14px;"
        "}"));

    updateSearchIcon();

    connect(m_input, &QLineEdit::textChanged, this, [this](const QString &text) {
        rebuildList(text);
    });

    connect(m_list, &QListWidget::itemClicked, this, [this](QListWidgetItem *item) {
        if (!item) {
            return;
        }
        const int idx = item->data(EntryIndexRole).toInt();
        if (idx >= 0 && idx < static_cast<int>(m_filteredEntries.size())) {
            triggerEntry(m_filteredEntries.at(idx));
        }
    });
}

void CommandPaletteDialog::setEntries(const QList<Entry> &entries) {
    m_allEntries = entries;
    rebuildList(m_input ? m_input->text() : QString());
}

void CommandPaletteDialog::openPalette() {
    {
        const QSignalBlocker blocker(m_input);
        m_input->clear();
    }
    updateSearchIcon();
    rebuildList(QString());
    positionNearParent();
    show();
    raise();
    activateWindow();
    m_input->setFocus(Qt::OtherFocusReason);
}

QList<CommandPaletteDialog::Entry> CommandPaletteDialog::filterEntries(
    const QList<Entry> &all,
    const QString &query) {
    const QString trimmed = query.trimmed();
    if (trimmed.isEmpty()) {
        QList<Entry> enabled;
        enabled.reserve(all.size());
        for (const Entry &entry : all) {
            if (!isEntryAvailable(entry)) {
                continue;
            }
            enabled.append(entry);
        }
        return enabled;
    }

    const QString queryLower = trimmed.toLower();
    const QStringList tokens = queryLower.split(QLatin1Char(' '), Qt::SkipEmptyParts);
    QString compactQuery;
    compactQuery.reserve(queryLower.size());
    for (const QChar ch : queryLower) {
        if (!ch.isSpace()) {
            compactQuery.append(ch);
        }
    }

    struct ScoredEntry {
        int rank = 999;
        int matchPos = 9999;
        qsizetype labelLength = 0;
        qsizetype originalIndex = 0;
        Entry entry;
    };

    QList<ScoredEntry> scored;
    scored.reserve(all.size());
    for (qsizetype i = 0; i < all.size(); ++i) {
        const Entry &entry = all.at(i);
        if (!isEntryAvailable(entry)) {
            continue;
        }
        const auto match = scoreEntry(entry, queryLower, tokens, compactQuery);
        if (match.has_value()) {
            scored.append(ScoredEntry{
                match->rank,
                match->matchPos,
                entry.label.size(),
                i,
                entry
            });
        }
    }

    std::sort(scored.begin(), scored.end(), [](const ScoredEntry &a, const ScoredEntry &b) {
        if (a.rank != b.rank) {
            return a.rank < b.rank;
        }
        if (a.matchPos != b.matchPos) {
            return a.matchPos < b.matchPos;
        }
        if (a.labelLength != b.labelLength) {
            return a.labelLength < b.labelLength;
        }
        return a.originalIndex < b.originalIndex;
    });

    QList<Entry> results;
    results.reserve(scored.size());
    for (const ScoredEntry &item : scored) {
        results.append(item.entry);
    }
    return results;
}

bool CommandPaletteDialog::eventFilter(QObject *watched, QEvent *event) {
    if ((watched == m_input || watched == m_list) && event && event->type() == QEvent::KeyPress) {
        const auto *keyEvent = static_cast<QKeyEvent *>(event);
        switch (keyEvent->key()) {
        case Qt::Key_Down:
            moveSelection(1);
            return true;
        case Qt::Key_Up:
            moveSelection(-1);
            return true;
        case Qt::Key_PageDown:
            moveSelection(5);
            return true;
        case Qt::Key_PageUp:
            moveSelection(-5);
            return true;
        case Qt::Key_Return:
        case Qt::Key_Enter:
            triggerCurrentEntry();
            return true;
        case Qt::Key_Escape:
            reject();
            return true;
        default:
            break;
        }
    }
    return QDialog::eventFilter(watched, event);
}

void CommandPaletteDialog::changeEvent(QEvent *event) {
    QDialog::changeEvent(event);
    if (event && event->type() == QEvent::DevicePixelRatioChange) {
        updateSearchIcon();
    }
}

void CommandPaletteDialog::rebuildList(const QString &query) {
    m_filteredEntries = filterEntries(m_allEntries, query);
    m_list->clear();

    for (int i = 0; i < static_cast<int>(m_filteredEntries.size()); ++i) {
        const Entry &entry = m_filteredEntries.at(i);
        auto *item = new QListWidgetItem(m_list);
        item->setData(Qt::DisplayRole, entry.label);
        if (!entry.icon.isNull()) {
            item->setData(Qt::DecorationRole, entry.icon);
        }
        item->setData(IdRole, entry.id);
        item->setData(CategoryRole, entry.category);
        item->setData(ShortcutRole, entry.shortcutText);
        item->setData(EntryIndexRole, i);

        QString accessible = entry.label;
        if (!entry.category.isEmpty()) {
            accessible += QStringLiteral(", ") + entry.category;
        }
        if (!entry.shortcutText.isEmpty()) {
            accessible += QStringLiteral(", ") + entry.shortcutText;
        }
        item->setData(Qt::AccessibleTextRole, accessible);
    }

    const bool hasItems = !m_filteredEntries.isEmpty();
    m_list->setVisible(hasItems);
    m_emptyLabel->setVisible(!hasItems);
    if (hasItems) {
        m_list->setCurrentRow(0);
    }
}

void CommandPaletteDialog::triggerCurrentEntry() {
    const int row = m_list->currentRow();
    if (row < 0 || row >= static_cast<int>(m_filteredEntries.size())) {
        return;
    }
    triggerEntry(m_filteredEntries.at(row));
}

void CommandPaletteDialog::triggerEntry(const Entry &entry) {
    if (!isEntryAvailable(entry)) {
        return;
    }
    // NOLINTNEXTLINE(performance-unnecessary-copy-initialization): the entry must outlive the dialog
    const Entry chosen = entry;
    const QString id = chosen.id;
    QPointer<CommandPaletteDialog> self(this);
    accept();
    bool triggered = false;
    if (chosen.action) {
        if (chosen.action->isEnabled()) {
            chosen.action->trigger();
            triggered = true;
        }
    } else if (chosen.callback) {
        chosen.callback();
        triggered = true;
    }
    if (self && triggered) {
        emit entryTriggered(id);
    }
}

void CommandPaletteDialog::moveSelection(int delta) {
    const int count = m_list->count();
    if (count <= 0) {
        return;
    }
    int row = m_list->currentRow();
    if (row < 0) {
        row = 0;
    } else if (delta == 1) {
        row = (row + 1) % count;
    } else if (delta == -1) {
        row = (row - 1 + count) % count;
    } else {
        row = std::clamp(row + delta, 0, count - 1);
    }
    m_list->setCurrentRow(row);
    m_list->scrollToItem(m_list->item(row), QAbstractItemView::EnsureVisible);
}

void CommandPaletteDialog::positionNearParent() {
    QWidget *anchor = parentWidget() ? parentWidget()->window() : nullptr;
    if (!anchor) {
        return;
    }
    const QRect anchorGeom = anchor->frameGeometry();
    const int targetWidth = qMin(560, qMax(420, anchorGeom.width() - 48));
    const int targetHeight = qMin(400, qMax(260, anchorGeom.height() - 120));
    resize(targetWidth, targetHeight);

    int x = anchorGeom.x() + (anchorGeom.width() - width()) / 2;
    int y = anchorGeom.y() + 64;

    if (QScreen *screen = anchor->screen() ? anchor->screen() : QGuiApplication::primaryScreen()) {
        const QRect avail = screen->availableGeometry();
        x = std::clamp(x, avail.left() + 8, qMax(avail.left() + 8, avail.right() - width() - 8));
        y = std::clamp(y, avail.top() + 8, qMax(avail.top() + 8, avail.bottom() - height() - 8));
    }
    move(x, y);
}

void CommandPaletteDialog::updateSearchIcon() {
    if (!m_searchIcon) {
        return;
    }
    const QPixmap pm = UiIcons::pixmap(QStringLiteral("search"), 16, devicePixelRatioF());
    if (pm.isNull()) {
        m_searchIcon->clear();
        m_searchIcon->hide();
        return;
    }
    m_searchIcon->setPixmap(pm);
    m_searchIcon->show();
}
