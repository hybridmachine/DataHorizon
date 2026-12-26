// SPDX-License-Identifier: GPL-3.0-only

#include "gridchrome.h"

#include "uiicons.h"
#include "uitheme.h"

#include <QAbstractItemModel>
#include <QAction>
#include <QColor>
#include <QCoreApplication>
#include <QEvent>
#include <QFont>
#include <QFontDatabase>
#include <QFrame>
#include <QHeaderView>
#include <QIcon>
#include <QItemSelectionModel>
#include <QLabel>
#include <QLayout>
#include <QLineEdit>
#include <QModelIndex>
#include <QObject>
#include <QPainter>
#include <QPalette>
#include <QPointer>
#include <QRect>
#include <QScopedValueRollback>
#include <QSize>
#include <QString>
#include <QStyle>
#include <QTabBar>
#include <QTableView>
#include <QToolButton>
#include <QWidget>
#include <QtGlobal>

namespace GridChromeDetail {

constexpr int kDefaultRowHeightPx = 26;
constexpr int kMinRowHeightPx = 18;
constexpr int kFormulaControlHeightPx = 28;
constexpr int kFormulaBarMinHeightPx = 36;
constexpr int kSheetTabBarMinHeightPx = 30;
constexpr int kSheetAddButtonSizePx = 26;
constexpr int kHeaderAccentThicknessPx = 2;

QString gridStyleSheet()
{
    // Deliberately omits any `QTableView::item` rule so SheetModel's
    // Qt::BackgroundRole fills, custom fonts, and CellDelegate borders /
    // formula reference outlines render completely untouched.
    return QStringLiteral(R"QSS(
QTableView {
    background-color: #FFFFFF;
    gridline-color: #EDF2F7;
    border: none;
    selection-background-color: #E6F7F4;
    selection-color: #0A3644;
}
QTableCornerButton::section {
    background-color: #F8FAFC;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #E2E8F0;
}
QHeaderView {
    background-color: #F8FAFC;
    border: none;
}
QHeaderView::section {
    background-color: #F8FAFC;
    color: #64748B;
    font-weight: 600;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #E2E8F0;
    padding: 2px 6px;
}
QHeaderView::section:hover {
    background-color: #F1F5F9;
    color: #334155;
}
QHeaderView::section:checked {
    background-color: #E6F7F4;
    color: #0F766E;
    font-weight: 700;
}
)QSS");
}

QString formulaBarStyleSheet()
{
    return QStringLiteral(R"QSS(
QWidget[dhFormulaBar="true"] {
    background-color: #F8FAFC;
    border-bottom: 1px solid #E2E8F0;
}
QWidget[dhFormulaBar="true"] QLineEdit {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 8px;
}
QWidget[dhFormulaBar="true"] QLineEdit:focus {
    border-color: #10B981;
}
QWidget[dhFormulaBar="true"] QToolButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 6px;
    color: #475569;
    font-weight: 600;
}
QWidget[dhFormulaBar="true"] QToolButton:hover {
    background-color: #F1F5F9;
    color: #0F172A;
}
QWidget[dhFormulaBar="true"] QToolButton:checked {
    background-color: #ECFDF5;
    border-color: #10B981;
    color: #0F766E;
}
QWidget[dhFormulaBar="true"] QToolButton:disabled {
    color: #94A3B8;
}
)QSS");
}

QString sheetTabBarStyleSheet()
{
    return QStringLiteral(R"QSS(
QTabBar[dhSheetTabBar="true"] {
    background-color: #F8FAFC;
    border-top: 1px solid #E2E8F0;
}
QTabBar[dhSheetTabBar="true"]::tab {
    background-color: transparent;
    color: #475569;
    font-weight: 600;
    padding: 4px 12px;
    margin: 2px 2px;
    border: 1px solid transparent;
    border-radius: 5px;
}
QTabBar[dhSheetTabBar="true"]::tab:hover {
    background-color: #E2E8F0;
    color: #0F172A;
}
QTabBar[dhSheetTabBar="true"]::tab:selected {
    background-color: #FFFFFF;
    color: #0A3644;
    border: 1px solid #E2E8F0;
    border-bottom: 2px solid #10B981;
}
QTabBar[dhSheetTabBar="true"][dhInactive="true"]::tab:selected {
    background-color: transparent;
    color: #475569;
    border: 1px solid transparent;
}
QTabBar[dhSheetTabBar="true"]:focus {
    border-top: 1px solid #0D9488;
}
)QSS");
}

QString sheetAddButtonStyleSheet()
{
    return QStringLiteral(R"QSS(
QToolButton[dhSheetAddButton="true"] {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    color: #475569;
    font-weight: 700;
}
QToolButton[dhSheetAddButton="true"]:hover {
    background-color: #E2E8F0;
    color: #0A3644;
}
QToolButton[dhSheetAddButton="true"]:pressed {
    background-color: #CBD5E1;
}
QToolButton[dhSheetAddButton="true"]:disabled {
    color: #94A3B8;
}
)QSS");
}

QFont makeFormulaFont(const QWidget *widget, bool bold)
{
    QFont mono = QFontDatabase::systemFont(QFontDatabase::FixedFont);
    if (widget) {
        const QFont current = widget->font();
        if (current.pointSizeF() > 0.0) {
            mono.setPointSizeF(current.pointSizeF());
        } else if (current.pixelSize() > 0) {
            mono.setPixelSize(current.pixelSize());
        }
    }
    mono.setBold(bold);
    return mono;
}

void applyButtonIcon(QToolButton *button, const QString &iconName, Qt::ToolButtonStyle style)
{
    if (!button) {
        return;
    }
    const QIcon ic = UiIcons::icon(iconName);
    if (!ic.isNull()) {
        button->setIcon(ic);
        if (QAction *act = button->defaultAction()) {
            if (act->icon().isNull()) {
                act->setIcon(ic);
            }
        }
    }
    button->setIconSize(QSize(16, 16));
    button->setToolButtonStyle(style);
    button->setFixedHeight(kFormulaControlHeightPx);
    button->setAutoRaise(false);
}

QString pillToneName(GridChrome::PillTone tone)
{
    switch (tone) {
    case GridChrome::PillTone::Neutral:
        return QStringLiteral("neutral");
    case GridChrome::PillTone::Ok:
        return QStringLiteral("ok");
    case GridChrome::PillTone::Info:
        return QStringLiteral("info");
    case GridChrome::PillTone::Warning:
        return QStringLiteral("warning");
    case GridChrome::PillTone::Error:
        return QStringLiteral("error");
    }
    return QStringLiteral("neutral");
}

class ActiveHeaderHighlight : public QObject {
    Q_OBJECT
    Q_PROPERTY(int dhActiveRow READ activeRow NOTIFY activeCellChanged)
    Q_PROPERTY(int dhActiveColumn READ activeColumn NOTIFY activeCellChanged)

public:
    explicit ActiveHeaderHighlight(QTableView *view, QTableView *sourceView = nullptr)
        : QObject(view)
        , m_view(view)
    {
        setObjectName(QStringLiteral("dhActiveHeaderHighlight"));
        if (m_view) {
            m_view->installEventFilter(this);
            setSourceView(sourceView);
            attachHeaders();
            ensureConnected();
        }
    }

    ~ActiveHeaderHighlight() override
    {
        disconnectTracked();
        if (m_view) {
            m_view->removeEventFilter(this);
        }
        if (m_sourceView && m_sourceView != m_view) {
            m_sourceView->removeEventFilter(this);
        }
        if (m_hViewport) {
            m_hViewport->removeEventFilter(this);
        }
        if (m_vViewport) {
            m_vViewport->removeEventFilter(this);
        }
    }

    void setSourceView(QTableView *sourceView)
    {
        QTableView *nextSource = sourceView ? sourceView : m_view.data();
        const bool nextExternal = (sourceView != nullptr && sourceView != m_view);
        if (nextSource == m_sourceView && nextExternal == m_usesExternalSource) {
            return;
        }
        if (m_sourceView && m_sourceView != m_view) {
            m_sourceView->removeEventFilter(this);
        }
        QObject::disconnect(m_sourceDestroyedConn);
        m_sourceView = nextSource;
        m_usesExternalSource = nextExternal;
        if (m_sourceView && m_sourceView != m_view) {
            m_sourceView->installEventFilter(this);
            m_sourceDestroyedConn = connect(m_sourceView,
                                            &QObject::destroyed,
                                            this,
                                            [this, tracked = m_sourceView.data()] {
                                                if (m_sourceView == tracked) {
                                                    m_sourceView.clear();
                                                    disconnectSourceModelAndSelection();
                                                    updateActive(-1, -1);
                                                }
                                            });
        }
    }

    int activeRow() const
    {
        const_cast<ActiveHeaderHighlight *>(this)->ensureConnected();
        return m_activeRow;
    }

    int activeColumn() const
    {
        const_cast<ActiveHeaderHighlight *>(this)->ensureConnected();
        return m_activeColumn;
    }

    void ensureConnected()
    {
        if (m_syncing || !m_view) {
            return;
        }
        QScopedValueRollback<bool> guard(m_syncing, true);

        attachHeaders();

        QTableView *src = trackingView();
        if (!src) {
            disconnectSourceModelAndSelection();
            updateActive(-1, -1);
            return;
        }

        QAbstractItemModel *currentModel = src->model();
        if (currentModel != m_model) {
            QObject::disconnect(m_modelResetConn);
            QObject::disconnect(m_modelDestroyedConn);
            m_model = currentModel;
            if (m_model) {
                m_modelResetConn = connect(m_model,
                                           &QAbstractItemModel::modelReset,
                                           this,
                                           &ActiveHeaderHighlight::syncCurrentIndex);
                m_modelDestroyedConn = connect(m_model,
                                               &QObject::destroyed,
                                               this,
                                               [this, tracked = m_model.data()] {
                                                   if (m_model == tracked) {
                                                       m_model.clear();
                                                       updateActive(-1, -1);
                                                   }
                                               });
            }
        }

        QItemSelectionModel *currentSel = src->selectionModel();
        if (currentSel != m_selectionModel) {
            QObject::disconnect(m_currentChangedConn);
            QObject::disconnect(m_selDestroyedConn);
            m_selectionModel = currentSel;
            if (m_selectionModel) {
                m_currentChangedConn = connect(m_selectionModel,
                                               &QItemSelectionModel::currentChanged,
                                               this,
                                               &ActiveHeaderHighlight::onCurrentChanged);
                m_selDestroyedConn = connect(m_selectionModel,
                                             &QObject::destroyed,
                                             this,
                                             [this, tracked = m_selectionModel.data()] {
                                                 if (m_selectionModel == tracked) {
                                                     m_selectionModel.clear();
                                                     updateActive(-1, -1);
                                                 }
                                             });
            }
        }

        const QModelIndex idx = src->currentIndex();
        updateActive(idx.isValid() ? idx.row() : -1,
                     idx.isValid() ? idx.column() : -1);
    }

signals:
    void activeCellChanged(int row, int column);

protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        if (!m_view || !event) {
            return QObject::eventFilter(object, event);
        }

        const QEvent::Type type = event->type();

        if (object == m_view || (m_usesExternalSource && object == m_sourceView)) {
            if (type == QEvent::ChildAdded || type == QEvent::ChildRemoved
                || type == QEvent::Show || type == QEvent::FocusIn
                || type == QEvent::Polish || type == QEvent::UpdateRequest) {
                ensureConnected();
            }
            return QObject::eventFilter(object, event);
        }

        if (type == QEvent::Paint && !m_painting
            && (object == m_hViewport || object == m_vViewport)) {
            ensureConnected();
            QScopedValueRollback<bool> paintGuard(m_painting, true);
            QCoreApplication::sendEvent(object, event);
            if (object == m_hViewport && m_hHeader) {
                paintHeaderHighlight(m_hHeader, Qt::Horizontal);
            } else if (object == m_vViewport && m_vHeader) {
                paintHeaderHighlight(m_vHeader, Qt::Vertical);
            }
            return true;
        }

        return QObject::eventFilter(object, event);
    }

private:
    void attachHeaders()
    {
        if (!m_view) {
            return;
        }

        QHeaderView *h = m_view->horizontalHeader();
        QWidget *hVp = h ? h->viewport() : nullptr;
        if (h != m_hHeader || hVp != m_hViewport) {
            QObject::disconnect(m_hCountConn);
            if (m_hViewport) {
                m_hViewport->removeEventFilter(this);
            }
            m_hHeader = h;
            m_hViewport = hVp;
            if (m_hViewport) {
                m_hViewport->installEventFilter(this);
            }
            if (m_hHeader) {
                m_hCountConn = connect(m_hHeader,
                                       &QHeaderView::sectionCountChanged,
                                       this,
                                       &ActiveHeaderHighlight::ensureConnected);
            }
        }

        QHeaderView *v = m_view->verticalHeader();
        QWidget *vVp = v ? v->viewport() : nullptr;
        if (v != m_vHeader || vVp != m_vViewport) {
            QObject::disconnect(m_vCountConn);
            if (m_vViewport) {
                m_vViewport->removeEventFilter(this);
            }
            m_vHeader = v;
            m_vViewport = vVp;
            if (m_vViewport) {
                m_vViewport->installEventFilter(this);
            }
            if (m_vHeader) {
                m_vCountConn = connect(m_vHeader,
                                       &QHeaderView::sectionCountChanged,
                                       this,
                                       &ActiveHeaderHighlight::ensureConnected);
            }
        }
    }

    QTableView *trackingView() const
    {
        return m_usesExternalSource ? m_sourceView.data() : m_view.data();
    }

    void disconnectSourceModelAndSelection()
    {
        QObject::disconnect(m_currentChangedConn);
        QObject::disconnect(m_selDestroyedConn);
        QObject::disconnect(m_modelResetConn);
        QObject::disconnect(m_modelDestroyedConn);
        m_model.clear();
        m_selectionModel.clear();
    }

    void disconnectTracked()
    {
        disconnectSourceModelAndSelection();
        QObject::disconnect(m_sourceDestroyedConn);
        QObject::disconnect(m_hCountConn);
        QObject::disconnect(m_vCountConn);
    }

    void syncCurrentIndex()
    {
        QTableView *src = trackingView();
        if (!src) {
            updateActive(-1, -1);
            return;
        }
        const QModelIndex idx = src->currentIndex();
        updateActive(idx.isValid() ? idx.row() : -1,
                     idx.isValid() ? idx.column() : -1);
    }

    void onCurrentChanged(const QModelIndex &current, const QModelIndex &previous)
    {
        Q_UNUSED(previous);
        updateActive(current.isValid() ? current.row() : -1,
                     current.isValid() ? current.column() : -1);
    }

    void updateActive(int row, int column)
    {
        if (row == m_activeRow && column == m_activeColumn) {
            return;
        }
        const bool rowChanged = (row != m_activeRow);
        const bool colChanged = (column != m_activeColumn);
        m_activeRow = row;
        m_activeColumn = column;

        if (colChanged && m_hViewport && m_hHeader && !m_hHeader->isHidden()) {
            m_hViewport->update();
        }
        if (rowChanged && m_vViewport && m_vHeader && !m_vHeader->isHidden()) {
            m_vViewport->update();
        }
        emit activeCellChanged(m_activeRow, m_activeColumn);
    }

    void paintHeaderHighlight(QHeaderView *header, Qt::Orientation orientation) const
    {
        if (!header || header->isHidden()) {
            return;
        }
        QWidget *vp = header->viewport();
        if (!vp) {
            return;
        }

        const int section = (orientation == Qt::Horizontal) ? m_activeColumn : m_activeRow;
        if (section < 0 || section >= header->count() || header->isSectionHidden(section)) {
            return;
        }

        const int size = header->sectionSize(section);
        if (size <= 0) {
            return;
        }

        const int pos = header->sectionViewportPosition(section);
        const QRect sectionRect = (orientation == Qt::Horizontal)
            ? QRect(pos, 0, size, vp->height())
            : QRect(0, pos, vp->width(), size);
        if (!sectionRect.intersects(vp->rect())) {
            return;
        }

        QPainter painter(vp);
        if (!painter.isActive()) {
            return;
        }
        painter.setClipRect(vp->rect(), Qt::IntersectClip);

        // Translucent emerald wash preserves razor-sharp header labels and hairlines.
        const QColor wash(0x10, 0xB9, 0x81, 32);
        painter.fillRect(sectionRect.adjusted(0, 0, -1, -1), wash);

        // Crisp 2px solid emerald accent bar on the inner edge facing the grid.
        const QColor accent = UiTheme::light().emerald;
        if (orientation == Qt::Horizontal) {
            const int barHeight = qMin(kHeaderAccentThicknessPx, sectionRect.height());
            const QRect barRect(sectionRect.left(),
                                sectionRect.bottom() - barHeight + 1,
                                sectionRect.width(),
                                barHeight);
            painter.fillRect(barRect, accent);
        } else {
            const int barWidth = qMin(kHeaderAccentThicknessPx, sectionRect.width());
            const QRect barRect(sectionRect.right() - barWidth + 1,
                                sectionRect.top(),
                                barWidth,
                                sectionRect.height());
            painter.fillRect(barRect, accent);
        }
    }

    QPointer<QTableView> m_view;
    QPointer<QTableView> m_sourceView;
    QPointer<QAbstractItemModel> m_model;
    QPointer<QItemSelectionModel> m_selectionModel;
    QPointer<QHeaderView> m_hHeader;
    QPointer<QHeaderView> m_vHeader;
    QPointer<QWidget> m_hViewport;
    QPointer<QWidget> m_vViewport;

    QMetaObject::Connection m_sourceDestroyedConn;
    QMetaObject::Connection m_currentChangedConn;
    QMetaObject::Connection m_selDestroyedConn;
    QMetaObject::Connection m_modelResetConn;
    QMetaObject::Connection m_modelDestroyedConn;
    QMetaObject::Connection m_hCountConn;
    QMetaObject::Connection m_vCountConn;

    int m_activeRow = -1;
    int m_activeColumn = -1;
    bool m_usesExternalSource = false;
    bool m_syncing = false;
    bool m_painting = false;
};

class SheetTabColorOverlay : public QObject
{
    Q_OBJECT

public:
    explicit SheetTabColorOverlay(QTabBar *tabs)
        : QObject(tabs)
        , m_tabs(tabs)
    {
        if (m_tabs) {
            m_tabs->installEventFilter(this);
        }
    }

    void setColors(const QHash<QString, QColor> &colors)
    {
        m_colors = colors;
        if (m_tabs) {
            m_tabs->update();
        }
    }

protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        if (object == m_tabs && event && event->type() == QEvent::Paint && !m_painting) {
            QScopedValueRollback<bool> guard(m_painting, true);
            QCoreApplication::sendEvent(object, event);
            paintAccents();
            return true;
        }
        return QObject::eventFilter(object, event);
    }

private:
    void paintAccents()
    {
        if (!m_tabs || m_colors.isEmpty()) {
            return;
        }
        QPainter painter(m_tabs);
        if (!painter.isActive()) {
            return;
        }
        painter.setRenderHint(QPainter::Antialiasing, false);
        const int current = m_tabs->currentIndex();
        for (int i = 0; i < m_tabs->count(); ++i) {
            const QString sheetId = m_tabs->tabData(i).toString();
            const QColor color = m_colors.value(sheetId);
            if (!color.isValid()) {
                continue;
            }
            const QRect rect = m_tabs->tabRect(i);
            if (!rect.isValid()) {
                continue;
            }
            const int barHeight = (i == current) ? 3 : 2;
            const QRect strip(rect.left() + 2, rect.bottom() - barHeight + 1,
                              qMax(0, rect.width() - 4), barHeight);
            painter.fillRect(strip, color);
            if (i != current) {
                QColor wash = color;
                wash.setAlpha(24);
                painter.fillRect(rect.adjusted(1, 1, -1, -barHeight), wash);
            }
        }
    }

    QPointer<QTabBar> m_tabs;
    QHash<QString, QColor> m_colors;
    bool m_painting = false;
};

} // namespace GridChromeDetail

namespace GridChrome {

void styleGridView(QTableView *view)
{
    if (!view) {
        return;
    }

    const UiTheme::PaletteTokens &tokens = UiTheme::light();
    QPalette pal = view->palette();
    pal.setColor(QPalette::Base, tokens.canvas);
    pal.setColor(QPalette::Text, tokens.inkPrimary);
    pal.setColor(QPalette::Highlight, QColor(0xE6, 0xF7, 0xF4));
    pal.setColor(QPalette::HighlightedText, tokens.petrolAnchor);
    pal.setColor(QPalette::Mid, tokens.gridline);
    view->setPalette(pal);

    view->setShowGrid(true);
    view->setGridStyle(Qt::SolidLine);
    view->setFrameShape(QFrame::NoFrame);
    view->setAlternatingRowColors(false);
    view->setMouseTracking(true);
    view->setProperty("dhStyledGrid", true);
    view->setStyleSheet(GridChromeDetail::gridStyleSheet());

    if (QHeaderView *hHeader = view->horizontalHeader()) {
        hHeader->setHighlightSections(true);
        hHeader->setDefaultAlignment(Qt::AlignCenter);
        hHeader->setMinimumHeight(GridChromeDetail::kDefaultRowHeightPx);
    }
    if (QHeaderView *vHeader = view->verticalHeader()) {
        vHeader->setHighlightSections(true);
        vHeader->setDefaultAlignment(Qt::AlignCenter);
        vHeader->setDefaultSectionSize(GridChromeDetail::kDefaultRowHeightPx);
        vHeader->setMinimumSectionSize(GridChromeDetail::kMinRowHeightPx);
    }
}

QObject *installActiveHeaderHighlight(QTableView *view, QTableView *sourceView)
{
    if (!view) {
        return nullptr;
    }

    if (auto *existing = view->findChild<GridChromeDetail::ActiveHeaderHighlight *>(
            QStringLiteral("dhActiveHeaderHighlight"), Qt::FindDirectChildrenOnly)) {
        if (sourceView != nullptr) {
            existing->setSourceView(sourceView);
        }
        existing->ensureConnected();
        return existing;
    }

    return new GridChromeDetail::ActiveHeaderHighlight(view, sourceView);
}

void styleFormulaBar(QWidget *container,
                     QLineEdit *address,
                     QLineEdit *source,
                     QToolButton *fxButton,
                     QToolButton *pickBtn,
                     QToolButton *otherSheetBtn)
{
    UiIcons::ensureResources();

    if (container) {
        if (container->objectName().isEmpty()) {
            container->setObjectName(QStringLiteral("formulaBarContainer"));
        }
        container->setAttribute(Qt::WA_StyledBackground, true);
        container->setProperty("dhFormulaBar", true);
        container->setMinimumHeight(GridChromeDetail::kFormulaBarMinHeightPx);
        if (QLayout *lay = container->layout()) {
            lay->setContentsMargins(8, 4, 8, 4);
            lay->setSpacing(6);
        }
        container->setStyleSheet(GridChromeDetail::formulaBarStyleSheet());
    }

    if (address) {
        address->setFont(GridChromeDetail::makeFormulaFont(address, true));
        address->setFixedHeight(GridChromeDetail::kFormulaControlHeightPx);
    }

    if (source) {
        source->setFont(GridChromeDetail::makeFormulaFont(source, false));
        source->setFixedHeight(GridChromeDetail::kFormulaControlHeightPx);
    }

    if (fxButton) {
        GridChromeDetail::applyButtonIcon(fxButton,
                                          QStringLiteral("fx"),
                                          Qt::ToolButtonIconOnly);
        fxButton->setMinimumWidth(GridChromeDetail::kFormulaControlHeightPx);
        if (fxButton->accessibleName().isEmpty()) {
            fxButton->setAccessibleName(
                QCoreApplication::translate("GridChrome", "Insert function"));
        }
    }

    if (pickBtn) {
        GridChromeDetail::applyButtonIcon(pickBtn,
                                          QStringLiteral("pick"),
                                          Qt::ToolButtonTextBesideIcon);
    }

    if (otherSheetBtn) {
        GridChromeDetail::applyButtonIcon(otherSheetBtn,
                                          QStringLiteral("sheet"),
                                          Qt::ToolButtonTextBesideIcon);
    }
}

void styleSheetTabBar(QTabBar *tabs, QToolButton *addButton)
{
    if (tabs) {
        tabs->setExpanding(false);
        tabs->setDrawBase(false);
        tabs->setDocumentMode(true);
        tabs->setElideMode(Qt::ElideRight);
        tabs->setUsesScrollButtons(true);
        tabs->setMinimumHeight(GridChromeDetail::kSheetTabBarMinHeightPx);
        tabs->setProperty("dhSheetTabBar", true);
        tabs->setStyleSheet(GridChromeDetail::sheetTabBarStyleSheet());
    }

    if (addButton) {
        addButton->setAutoRaise(true);
        addButton->setFixedSize(GridChromeDetail::kSheetAddButtonSizePx,
                                GridChromeDetail::kSheetAddButtonSizePx);
        if (addButton->text().isEmpty() && addButton->icon().isNull()) {
            addButton->setText(QStringLiteral("+"));
        }
        if (addButton->accessibleName().isEmpty()) {
            addButton->setAccessibleName(
                QCoreApplication::translate("GridChrome", "Add sheet"));
        }
        addButton->setProperty("dhSheetAddButton", true);
        addButton->setStyleSheet(GridChromeDetail::sheetAddButtonStyleSheet());
    }
}

void setTabBarActive(QTabBar *tabs, bool active)
{
    if (!tabs || tabs->property("dhInactive").toBool() == !active) {
        return;
    }
    tabs->setProperty("dhInactive", !active);
    tabs->style()->unpolish(tabs);
    tabs->style()->polish(tabs);
    tabs->update();
}

void setSheetTabColors(QTabBar *tabs, const QHash<QString, QColor> &colorsBySheetId)
{
    if (!tabs) {
        return;
    }
    auto *overlay = tabs->findChild<GridChromeDetail::SheetTabColorOverlay *>(
        QStringLiteral("dhSheetTabColorOverlay"), Qt::FindDirectChildrenOnly);
    if (!overlay) {
        overlay = new GridChromeDetail::SheetTabColorOverlay(tabs);
        overlay->setObjectName(QStringLiteral("dhSheetTabColorOverlay"));
    }
    overlay->setColors(colorsBySheetId);
}

void setPillTone(QLabel *label, PillTone tone)
{
    if (!label) {
        return;
    }

    label->setProperty("dhPillTone", GridChromeDetail::pillToneName(tone));
    if (QStyle *st = label->style()) {
        st->unpolish(label);
        st->polish(label);
    }
    label->update();
}

} // namespace GridChrome

#include "gridchrome.moc"
