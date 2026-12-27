// SPDX-License-Identifier: GPL-3.0-only

#include "functionhelper.h"

#include "excelkeys.h"
#include "referencecycle.h"
#include "uiicons.h"

#include <QAbstractButton>
#include <QApplication>
#include <QCheckBox>
#include <QColor>
#include <QEvent>
#include <QFont>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QKeyEvent>
#include <QLabel>
#include <QLayoutItem>
#include <QLineEdit>
#include <QMouseEvent>
#include <QPalette>
#include <QPixmap>
#include <QPushButton>
#include <QScrollArea>
#include <QScrollBar>
#include <QSignalBlocker>
#include <QStyle>
#include <QTextBrowser>
#include <QToolButton>
#include <QVariant>
#include <QVBoxLayout>

namespace {

constexpr int kPreferredWidth = 392;
constexpr int kMinWidth = 300;
constexpr int kHeaderHeight = 36;
constexpr int kMaxParamsHeight = 228;
constexpr int kMaxDocHeight = 148;
constexpr int kMaxVariadicSlots = 32;
constexpr int kAnchorGap = 4;
constexpr int kViewportMargin = 8;

class BoundedParamsScrollArea : public QScrollArea {
public:
    explicit BoundedParamsScrollArea(QWidget *parent = nullptr)
        : QScrollArea(parent)
    {
        setWidgetResizable(true);
        setFrameShape(QFrame::NoFrame);
        setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        setVerticalScrollBarPolicy(Qt::ScrollBarAsNeeded);
        setMaximumHeight(kMaxParamsHeight);
        setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Preferred);
    }

    QSize sizeHint() const override
    {
        const QSize base = QScrollArea::sizeHint();
        const int contentHeight = widget() ? widget()->sizeHint().height() : 36;
        const int capped = qBound(36, contentHeight + 4, maximumHeight());
        return QSize(base.width(), capped);
    }

    QSize minimumSizeHint() const override
    {
        return QSize(120, qMin(sizeHint().height(), maximumHeight()));
    }
};

void repolishWidget(QWidget *widget)
{
    if (!widget || !widget->style()) {
        return;
    }
    widget->style()->unpolish(widget);
    widget->style()->polish(widget);
}

QString columnIndexToLetters(int column)
{
    QString address;
    while (column > 0) {
        --column;
        address.prepend(QChar(static_cast<ushort>('A' + (column % 26))));
        column /= 26;
    }
    return address;
}

} // namespace

FunctionHelperDialog::FunctionHelperDialog(QWidget *parent)
    : QFrame(parent)
{
    setObjectName(QStringLiteral("functionHelperDialog"));
    setAccessibleName(tr("Function helper"));
    setFrameShape(QFrame::StyledPanel);
    setFrameShadow(QFrame::Plain);
    setAutoFillBackground(true);
    setFixedWidth(kPreferredWidth);

    auto *rootLayout = new QVBoxLayout(this);
    rootLayout->setContentsMargins(0, 0, 0, 0);
    rootLayout->setSpacing(0);

    // 1. Header
    m_header = new QWidget(this);
    m_header->setObjectName(QStringLiteral("functionHelperHeader"));
    m_header->setFixedHeight(kHeaderHeight);
    m_header->setCursor(Qt::OpenHandCursor);
    m_header->installEventFilter(this);

    auto *headerLayout = new QHBoxLayout(m_header);
    headerLayout->setContentsMargins(10, 4, 8, 4);
    headerLayout->setSpacing(6);

    m_fxBadge = new QLabel(m_header);
    m_fxBadge->setObjectName(QStringLiteral("functionHelperFxBadge"));
    m_fxBadge->setFixedSize(22, 22);
    m_fxBadge->setAlignment(Qt::AlignCenter);
    const QPixmap fxPixmap = UiIcons::icon(QStringLiteral("fx")).pixmap(14, 14);
    if (!fxPixmap.isNull()) {
        m_fxBadge->setPixmap(fxPixmap);
    } else {
        m_fxBadge->setText(QStringLiteral("fx"));
    }
    headerLayout->addWidget(m_fxBadge);

    m_breadcrumbLayout = new QHBoxLayout();
    m_breadcrumbLayout->setObjectName(QStringLiteral("functionHelperBreadcrumb"));
    m_breadcrumbLayout->setContentsMargins(0, 0, 0, 0);
    m_breadcrumbLayout->setSpacing(2);
    headerLayout->addLayout(m_breadcrumbLayout);

    m_categoryLabel = new QLabel(m_header);
    m_categoryLabel->setObjectName(QStringLiteral("functionHelperCategory"));
    m_categoryLabel->hide();
    headerLayout->addWidget(m_categoryLabel);

    headerLayout->addStretch(1);

    m_closeButton = new QToolButton(m_header);
    m_closeButton->setObjectName(QStringLiteral("functionHelperCloseButton"));
    m_closeButton->setFixedSize(24, 24);
    m_closeButton->setAutoRaise(true);
    m_closeButton->setText(QString(QChar(0x00D7)));
    m_closeButton->setToolTip(tr("Close function helper (Esc)"));
    m_closeButton->setAccessibleName(tr("Close function helper"));
    m_closeButton->setCursor(Qt::PointingHandCursor);
    connect(m_closeButton, &QToolButton::clicked, this, &FunctionHelperDialog::dismissRequested);
    headerLayout->addWidget(m_closeButton);

    rootLayout->addWidget(m_header);

    // 2. Parameters Section
    m_paramsHeader = new QWidget(this);
    m_paramsHeader->setObjectName(QStringLiteral("functionHelperParamsHeader"));
    auto *paramsHeaderLayout = new QHBoxLayout(m_paramsHeader);
    paramsHeaderLayout->setContentsMargins(12, 8, 12, 4);
    paramsHeaderLayout->setSpacing(6);

    auto *paramsTitle = new QLabel(tr("PARAMETERS"), m_paramsHeader);
    paramsTitle->setObjectName(QStringLiteral("functionHelperParamsTitle"));
    QFont microFont = paramsTitle->font();
    microFont.setBold(true);
    microFont.setPointSizeF(qMax(9.0, microFont.pointSizeF() - 2.0));
    paramsTitle->setFont(microFont);
    paramsHeaderLayout->addWidget(paramsTitle);

    paramsHeaderLayout->addStretch(1);

    m_paramsCountLabel = new QLabel(m_paramsHeader);
    m_paramsCountLabel->setObjectName(QStringLiteral("functionHelperParamsCount"));
    QFont countFont = m_paramsCountLabel->font();
    countFont.setPointSizeF(qMax(9.0, countFont.pointSizeF() - 1.5));
    m_paramsCountLabel->setFont(countFont);
    paramsHeaderLayout->addWidget(m_paramsCountLabel);

    rootLayout->addWidget(m_paramsHeader);

    m_paramsScroll = new BoundedParamsScrollArea(this);
    m_paramsScroll->setObjectName(QStringLiteral("functionHelperParams"));
    m_paramsContainer = new QWidget(m_paramsScroll);
    m_paramsContainer->setObjectName(QStringLiteral("functionHelperParamsContainer"));
    m_paramsLayout = new QVBoxLayout(m_paramsContainer);
    m_paramsLayout->setContentsMargins(12, 2, 12, 8);
    m_paramsLayout->setSpacing(6);
    m_paramsScroll->setWidget(m_paramsContainer);
    rootLayout->addWidget(m_paramsScroll);

    // 3. Documentation Section
    m_docContainer = new QFrame(this);
    m_docContainer->setObjectName(QStringLiteral("functionHelperDocContainer"));
    m_docContainer->setFrameShape(QFrame::NoFrame);

    auto *docLayout = new QVBoxLayout(m_docContainer);
    docLayout->setContentsMargins(12, 8, 12, 8);
    docLayout->setSpacing(6);

    auto *docHeaderLayout = new QHBoxLayout();
    docHeaderLayout->setContentsMargins(0, 0, 0, 0);
    docHeaderLayout->setSpacing(6);

    auto *docTitle = new QLabel(tr("DOCUMENTATION"), m_docContainer);
    docTitle->setObjectName(QStringLiteral("functionHelperDocTitle"));
    docTitle->setFont(microFont);
    docHeaderLayout->addWidget(docTitle);

    docHeaderLayout->addStretch(1);

    auto *docSource = new QLabel(QStringLiteral("/v1/functions"), m_docContainer);
    docSource->setObjectName(QStringLiteral("functionHelperDocSource"));
    docSource->setFont(countFont);
    docHeaderLayout->addWidget(docSource);

    docLayout->addLayout(docHeaderLayout);

    m_docView = new QTextBrowser(m_docContainer);
    m_docView->setObjectName(QStringLiteral("functionHelperDocView"));
    m_docView->setFrameShape(QFrame::NoFrame);
    m_docView->setMaximumHeight(kMaxDocHeight);
    m_docView->setMinimumHeight(88);
    m_docView->setReadOnly(true);
    m_docView->setOpenExternalLinks(false);
    m_docView->setAccessibleName(tr("Function documentation"));
    m_docView->setFocusPolicy(Qt::ClickFocus);
    docLayout->addWidget(m_docView);

    rootLayout->addWidget(m_docContainer);

    // 4. Footer
    m_footer = new QWidget(this);
    m_footer->setObjectName(QStringLiteral("functionHelperFooter"));
    auto *footerLayout = new QVBoxLayout(m_footer);
    footerLayout->setContentsMargins(12, 8, 12, 8);
    footerLayout->setSpacing(6);

    auto *footerTopRow = new QHBoxLayout();
    footerTopRow->setContentsMargins(0, 0, 0, 0);
    footerTopRow->setSpacing(8);

    m_showOnEditCheckBox = new QCheckBox(tr("Show on function edit"), m_footer);
    m_showOnEditCheckBox->setObjectName(QStringLiteral("functionHelperShowOnEdit"));
    m_showOnEditCheckBox->setChecked(true);
    m_showOnEditCheckBox->setAccessibleName(tr("Show function helper on function edit"));
    footerTopRow->addWidget(m_showOnEditCheckBox);

    footerTopRow->addStretch(1);

    m_applyButton = new QPushButton(tr("Apply"), m_footer);
    m_applyButton->setObjectName(QStringLiteral("functionHelperApplyButton"));
    m_applyButton->setAccessibleName(tr("Apply function parameters"));
    m_applyButton->setCursor(Qt::PointingHandCursor);
    connect(m_applyButton, &QPushButton::clicked, this, &FunctionHelperDialog::applyRequested);
    footerTopRow->addWidget(m_applyButton);

    footerLayout->addLayout(footerTopRow);

    m_disabledNote = new QLabel(
        tr("Auto-open turned off for future function edits. Re-enable anytime in Settings \u2192 Formulas."),
        m_footer);
    m_disabledNote->setObjectName(QStringLiteral("functionHelperDisabledNote"));
    m_disabledNote->setWordWrap(true);
    m_disabledNote->setVisible(false);
    footerLayout->addWidget(m_disabledNote);

    connect(m_showOnEditCheckBox, &QCheckBox::toggled, this, [this](bool checked) {
        if (m_updatingShowOnEdit) {
            return;
        }
        m_disabledNote->setVisible(!checked);
        adjustSize();
        if (m_hasAnchor) {
            reapplyAnchor();
        }
        emit showOnFunctionEditToggled(checked);
    });

    rootLayout->addWidget(m_footer);
}

void FunctionHelperDialog::setFunctionContext(const QJsonObject &catalogEntry,
                                              const FormulaCallContext &context,
                                              int selectedStackIndex,
                                              bool showOnEditPref)
{
    int clampedStackIndex = -1;
    QStringList incomingValues;
    int activeArg = 0;

    if (!context.stack.isEmpty()) {
        clampedStackIndex = qBound(0, selectedStackIndex, static_cast<int>(context.stack.size()) - 1);
        const FormulaCallSpan &span = context.stack.at(clampedStackIndex);
        activeArg = qMax(0, span.activeArgIndex);
        incomingValues.reserve(span.args.size());
        for (const FormulaArgSlice &slice : span.args) {
            incomingValues.append(slice.trimmed);
        }
    }

    FunctionSignatureSpec newSpec =
        parseFunctionSignature(catalogEntry.value(QStringLiteral("signature")).toString());
    if (newSpec.functionName.isEmpty()) {
        newSpec.functionName = catalogEntry.value(QStringLiteral("name")).toString().trimmed().toUpper();
    }

    const bool newZeroArg = newSpec.params.isEmpty() && newSpec.trailingParams.isEmpty() && !newSpec.isVariadic;
    const bool oldZeroArg = m_spec.params.isEmpty() && m_spec.trailingParams.isEmpty() && !m_spec.isVariadic;
    const int desiredSlots = computeSlotCount(newSpec, incomingValues);
    const bool sameFunction = !m_spec.functionName.isEmpty()
        && m_spec.functionName == newSpec.functionName
        && m_spec.rawSignature == newSpec.rawSignature
        && m_selectedStackIndex == clampedStackIndex
        && (newZeroArg == oldZeroArg);

    const bool canReuseInPlace = sameFunction
        && (newZeroArg || (!m_paramEdits.isEmpty()
                           && (desiredSlots >= static_cast<int>(m_paramEdits.size()) || hasFieldFocus())));

    const bool catalogChanged = (m_catalogEntry != catalogEntry);
    m_catalogEntry = catalogEntry;
    m_spec = newSpec;
    m_selectedStackIndex = clampedStackIndex;
    m_activeArgIndex = activeArg;

    // Update category pill
    const QString category = m_catalogEntry.value(QStringLiteral("category")).toString().trimmed();
    m_categoryLabel->setText(category);
    m_categoryLabel->setVisible(!category.isEmpty());

    // Rebuild breadcrumb only if stack names or selected index changed
    QStringList stackNames;
    stackNames.reserve(context.stack.size());
    for (const FormulaCallSpan &span : context.stack) {
        stackNames.append(span.functionName);
    }
    if (!canReuseInPlace || stackNames != m_lastBreadcrumbNames || !m_nameLabel) {
        m_lastBreadcrumbNames = stackNames;
        rebuildBreadcrumb(context, clampedStackIndex);
    }

    if (canReuseInPlace) {
        if (!newZeroArg) {
            updateParameterValues(incomingValues, activeArg);
        }
        if (catalogChanged) {
            updateDocumentationHtml(activeArg, /*preserveScroll=*/true);
        }
    } else {
        m_focusedParamIndex = -1;
        m_lastDocActiveArg = -2;
        updateParamsHeader();
        rebuildParameterRows(incomingValues);
        updateActiveParamHighlight(activeArg, /*forceDocRefresh=*/true);
    }

    // Preserve any visible inline disabled notice if preference was already unchecked
    if (m_showOnEditCheckBox->isChecked() != showOnEditPref) {
        setShowOnFunctionEdit(showOnEditPref, /*showInlineNotice=*/false);
    }

    updateScrollSizing();
}

void FunctionHelperDialog::updateParameterValues(const QStringList &values, int activeArgIndex)
{
    if (m_spec.params.isEmpty() && m_spec.trailingParams.isEmpty() && !m_spec.isVariadic) {
        m_activeArgIndex = 0;
        return;
    }

    const int desiredSlots = computeSlotCount(m_spec, values);
    bool addedRows = false;
    while (static_cast<int>(m_paramEdits.size()) < desiredSlots) {
        const int nextIndex = static_cast<int>(m_paramEdits.size());
        const QString initial = (nextIndex < static_cast<int>(values.size())) ? values.at(nextIndex) : QString();
        appendParameterRow(nextIndex, initial);
        addedRows = true;
    }

    for (int i = 0; i < static_cast<int>(m_paramEdits.size()); ++i) {
        QLineEdit *edit = m_paramEdits.at(i);
        const QString newVal = (i < static_cast<int>(values.size())) ? values.at(i) : QString();
        if (edit->text() != newVal) {
            const QSignalBlocker blocker(edit);
            edit->setText(newVal);
        }
    }

    m_activeArgIndex = qMax(0, activeArgIndex);
    updateActiveParamHighlight(m_activeArgIndex);
    if (addedRows) {
        updateScrollSizing();
    }
}

void FunctionHelperDialog::setShowOnFunctionEdit(bool enabled, bool showInlineNotice)
{
    m_updatingShowOnEdit = true;
    m_showOnEditCheckBox->setChecked(enabled);
    m_updatingShowOnEdit = false;

    const bool showNote = !enabled && showInlineNotice;
    if (m_disabledNote->isVisibleTo(this) != showNote) {
        m_disabledNote->setVisible(showNote);
        adjustSize();
        if (m_hasAnchor) {
            reapplyAnchor();
        }
    }
}

QString FunctionHelperDialog::activeFunctionName() const
{
    return m_spec.functionName;
}

int FunctionHelperDialog::selectedStackIndex() const
{
    return m_selectedStackIndex;
}

int FunctionHelperDialog::focusedParameterIndex() const
{
    QWidget *appFocus = QApplication::focusWidget();
    QWidget *winFocus = window() ? window()->focusWidget() : nullptr;
    for (int i = 0; i < static_cast<int>(m_paramEdits.size()); ++i) {
        QLineEdit *edit = m_paramEdits.at(i);
        if (edit && (edit->hasFocus() || appFocus == edit || winFocus == edit)) {
            return i;
        }
    }
    if (m_focusedParamIndex >= 0 && m_focusedParamIndex < static_cast<int>(m_paramEdits.size())) {
        return m_focusedParamIndex;
    }
    return -1;
}

QLineEdit *FunctionHelperDialog::focusedParameterEdit() const
{
    const int idx = focusedParameterIndex();
    if (idx >= 0 && idx < static_cast<int>(m_paramEdits.size())) {
        return m_paramEdits.at(idx);
    }
    return nullptr;
}

QStringList FunctionHelperDialog::parameterValues() const
{
    QStringList values;
    values.reserve(m_paramEdits.size());
    for (QLineEdit *edit : m_paramEdits) {
        values.append(edit ? edit->text() : QString());
    }
    return values;
}

bool FunctionHelperDialog::hasFieldFocus() const
{
    QWidget *appFocus = QApplication::focusWidget();
    QWidget *winFocus = window() ? window()->focusWidget() : nullptr;
    for (QLineEdit *edit : m_paramEdits) {
        if (edit && (edit->hasFocus() || appFocus == edit || winFocus == edit)) {
            return true;
        }
    }
    return false;
}

bool FunctionHelperDialog::hasActiveParameterTarget() const
{
    if (hasFieldFocus()) {
        return true;
    }
    return m_fieldTargetActive
        && m_focusedParamIndex >= 0
        && m_focusedParamIndex < static_cast<int>(m_paramEdits.size());
}

void FunctionHelperDialog::rememberFocusedParameter(int index)
{
    if (index >= 0 && index < static_cast<int>(m_paramEdits.size())) {
        m_fieldTargetActive = true;
        m_focusedParamIndex = index;
        m_activeArgIndex = index;
        updateActiveParamHighlight(index);
    }
}

void FunctionHelperDialog::clearActiveParameterTarget()
{
    m_fieldTargetActive = false;
    m_focusedParamIndex = -1;
}

void FunctionHelperDialog::hideEvent(QHideEvent *event)
{
    m_dragging = false;
    m_fieldTargetActive = false;
    m_focusedParamIndex = -1;
    QFrame::hideEvent(event);
}

bool FunctionHelperDialog::isHelperWidget(QWidget *w) const
{
    return w != nullptr && (w == this || isAncestorOf(w));
}

void FunctionHelperDialog::setParameterValue(int index, const QString &value, int cursorPos, bool emitEdited)
{
    if (index < 0) {
        return;
    }
    if (index >= static_cast<int>(m_paramEdits.size())) {
        if (!m_spec.isVariadic || index >= kMaxVariadicSlots) {
            return;
        }
        const int targetSlots = qMin(kMaxVariadicSlots, index + 1);
        while (static_cast<int>(m_paramEdits.size()) < targetSlots) {
            appendParameterRow(static_cast<int>(m_paramEdits.size()));
        }
        updateScrollSizing();
    }

    QLineEdit *edit = m_paramEdits.at(index);
    {
        const QSignalBlocker blocker(edit);
        edit->setText(value);
        const int targetCursor = (cursorPos >= 0)
            ? qBound(0, cursorPos, static_cast<int>(value.size()))
            : static_cast<int>(value.size());
        edit->setCursorPosition(targetCursor);
    }

    m_activeArgIndex = index;
    maybeExpandVariadicRows();
    updateActiveParamHighlight(index);

    if (emitEdited) {
        emit parametersEdited(m_selectedStackIndex, parameterValues(), index);
    }
}

void FunctionHelperDialog::anchorToRect(const QRect &anchorRect, const QRect &viewportBounds)
{
    m_lastAnchorRect = anchorRect;
    m_lastViewportBounds = viewportBounds;
    m_hasAnchor = true;

    const int targetWidth = qBound(kMinWidth, kPreferredWidth, qMax(kMinWidth, viewportBounds.width() - 2 * kViewportMargin));
    if (width() != targetWidth || minimumWidth() != targetWidth || maximumWidth() != targetWidth) {
        setFixedWidth(targetWidth);
    }
    if (layout()) {
        layout()->activate();
    }
    adjustSize();

    const int w = width();
    const int h = height();

    const int viewportRightEdge = viewportBounds.x() + viewportBounds.width();
    const int viewportBottomEdge = viewportBounds.y() + viewportBounds.height();
    const int anchorBottomEdge = anchorRect.y() + anchorRect.height();

    const int minX = viewportBounds.x() + kViewportMargin;
    const int maxX = qMax(minX, viewportRightEdge - kViewportMargin - w);
    int x = qBound(minX, anchorRect.x(), maxX);

    const int belowY = anchorBottomEdge + kAnchorGap;
    const int aboveY = anchorRect.y() - kAnchorGap - h;
    const int spaceBelow = viewportBottomEdge - kViewportMargin - belowY;
    const int spaceAbove = anchorRect.y() - kAnchorGap - (viewportBounds.y() + kViewportMargin);

    int y = belowY;
    if (spaceBelow < h && spaceAbove > spaceBelow) {
        y = aboveY;
    }

    const int minY = viewportBounds.y() + kViewportMargin;
    const int maxY = qMax(minY, viewportBottomEdge - kViewportMargin - h);
    y = qBound(minY, y, maxY);

    x = qBound(minX, x + m_userDragOffset.x(), maxX);
    y = qBound(minY, y + m_userDragOffset.y(), maxY);

    move(x, y);
}

void FunctionHelperDialog::resetUserDragOffset()
{
    m_userDragOffset = QPoint(0, 0);
}

bool FunctionHelperDialog::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == m_header) {
        if (event->type() == QEvent::MouseButtonPress) {
            auto *me = static_cast<QMouseEvent *>(event);
            if (me->button() == Qt::LeftButton) {
                QWidget *child = m_header->childAt(me->position().toPoint());
                if (qobject_cast<QAbstractButton *>(child) != nullptr) {
                    return false;
                }
                m_dragging = true;
                m_dragStartGlobal = me->globalPosition().toPoint();
                m_dragStartOffset = m_userDragOffset;
                m_dragStartPos = pos();
                m_header->setCursor(Qt::ClosedHandCursor);
                return true;
            }
        } else if (event->type() == QEvent::MouseMove) {
            if (m_dragging) {
                auto *me = static_cast<QMouseEvent *>(event);
                const QPoint delta = me->globalPosition().toPoint() - m_dragStartGlobal;
                QPoint target = m_dragStartPos + delta;
                if (QWidget *parent = parentWidget()) {
                    const QRect bounds = parent->rect();
                    const int minX = bounds.x() + 4;
                    const int minY = bounds.y() + 4;
                    const int maxX = qMax(minX, bounds.x() + bounds.width() - width() - 4);
                    const int maxY = qMax(minY, bounds.y() + bounds.height() - height() - 4);
                    target.setX(qBound(minX, target.x(), maxX));
                    target.setY(qBound(minY, target.y(), maxY));
                }
                m_userDragOffset = m_dragStartOffset + (target - m_dragStartPos);
                move(target);
                return true;
            }
        } else if (event->type() == QEvent::MouseButtonRelease) {
            auto *me = static_cast<QMouseEvent *>(event);
            if (m_dragging && me->button() == Qt::LeftButton) {
                m_dragging = false;
                m_header->setCursor(Qt::OpenHandCursor);
                return true;
            }
        }
        return false;
    }

    if (auto *edit = qobject_cast<QLineEdit *>(watched)) {
        const QVariant idxProp = edit->property("dhParamIndex");
        if (idxProp.isValid()) {
            const int index = idxProp.toInt();
            if (event->type() == QEvent::FocusIn || event->type() == QEvent::MouseButtonPress) {
                m_fieldTargetActive = true;
                m_focusedParamIndex = index;
                m_activeArgIndex = index;
                updateActiveParamHighlight(index);
                emit activeParameterChanged(index);
                return false;
            }
            if (event->type() == QEvent::ShortcutOverride && ExcelKeys::cyclesReference(static_cast<QKeyEvent *>(event))) {
                event->accept();
                return true;
            }
            if (event->type() == QEvent::KeyPress) {
                return handleParameterKeyPress(edit, index, static_cast<QKeyEvent *>(event));
            }
        }
    }

    return QFrame::eventFilter(watched, event);
}

void FunctionHelperDialog::keyPressEvent(QKeyEvent *event)
{
    if (event->key() == Qt::Key_Escape) {
        event->accept();
        emit dismissRequested();
        return;
    }
    QFrame::keyPressEvent(event);
}

int FunctionHelperDialog::computeSlotCount(const FunctionSignatureSpec &spec, const QStringList &values) const
{
    if (spec.params.isEmpty() && spec.trailingParams.isEmpty() && !spec.isVariadic) {
        return 0;
    }

    const int declaredCount = static_cast<int>(spec.params.size());
    const int valueCount = static_cast<int>(values.size());
    int count = qMax(declaredCount, valueCount);

    if (spec.isVariadic) {
        const int groupSize = qMax(1, spec.variadicGroupSize);
        const int seedStart = qMax(0, spec.variadicSeedStart);
        count = qMax(count, seedStart + groupSize);

        const int rem = (count - seedStart) % groupSize;
        if (rem != 0) {
            count += (groupSize - rem);
        }

        // If the repeating seed itself is required (e.g., SUM(value, ...)), or if the
        // signature has a required trailing parameter with only 1 declared pre-ellipsis
        // slot (e.g., LAMBDA([parameter1, ...], calculation)), show 2 initial slots.
        if (count == seedStart + groupSize
            && ((seedStart < declaredCount && !spec.params.at(seedStart).optional)
                || (!spec.trailingParams.isEmpty() && count < 2))) {
            if (count + groupSize <= kMaxVariadicSlots) {
                count += groupSize;
            }
        }

        // If any slot in the trailing variadic group is already populated, append one more group.
        bool lastGroupPopulated = false;
        const int lastGroupStart = qMax(seedStart, count - groupSize);
        for (int i = lastGroupStart; i < count; ++i) {
            if (i < valueCount && !values.at(i).trimmed().isEmpty()) {
                lastGroupPopulated = true;
                break;
            }
        }
        if (lastGroupPopulated && count + groupSize <= kMaxVariadicSlots) {
            count += groupSize;
        }

        const int hardCap = qMax(valueCount, kMaxVariadicSlots);
        count = qMin(count, hardCap);
    }

    return count;
}

void FunctionHelperDialog::rebuildBreadcrumb(const FormulaCallContext &context, int selectedStackIndex)
{
    m_nameLabel = nullptr;
    while (QLayoutItem *item = m_breadcrumbLayout->takeAt(0)) {
        if (QWidget *w = item->widget()) {
            w->hide();
            w->setParent(nullptr);
            w->deleteLater();
        }
        delete item;
    }

    auto makeNameLabel = [this](const QString &name) -> QLabel * {
        auto *label = new QLabel(name, m_header);
        label->setObjectName(QStringLiteral("functionHelperName"));
        QFont f = label->font();
        f.setBold(true);
        label->setFont(f);
        return label;
    };

    if (context.stack.size() > 1) {
        for (int i = 0; i < static_cast<int>(context.stack.size()); ++i) {
            if (i > 0) {
                auto *sep = new QLabel(QString(QChar(0x203A)), m_header);
                sep->setObjectName(QStringLiteral("functionHelperBreadcrumbSep"));
                m_breadcrumbLayout->addWidget(sep);
            }
            const QString fnName = context.stack.at(i).functionName;
            if (i == selectedStackIndex) {
                m_nameLabel = makeNameLabel(fnName);
                m_breadcrumbLayout->addWidget(m_nameLabel);
            } else {
                auto *btn = new QToolButton(m_header);
                btn->setObjectName(QStringLiteral("functionHelperBreadcrumb_%1").arg(i));
                btn->setProperty("dhBreadcrumb", true);
                btn->setText(fnName);
                btn->setAutoRaise(true);
                btn->setCursor(Qt::PointingHandCursor);
                btn->setToolTip(tr("Switch function helper to %1").arg(fnName));
                btn->setAccessibleName(tr("Switch function helper to %1").arg(fnName));
                connect(btn, &QToolButton::clicked, this, [this, i]() {
                    emit breadcrumbSelected(i);
                });
                m_breadcrumbLayout->addWidget(btn);
            }
        }
    } else {
        const QString displayName = !m_spec.functionName.isEmpty()
            ? m_spec.functionName
            : m_catalogEntry.value(QStringLiteral("name")).toString().trimmed().toUpper();
        m_nameLabel = makeNameLabel(displayName);
        m_breadcrumbLayout->addWidget(m_nameLabel);
    }
}

void FunctionHelperDialog::updateParamsHeader()
{
    const bool isZeroArg = m_spec.params.isEmpty() && m_spec.trailingParams.isEmpty() && !m_spec.isVariadic;
    m_paramsHeader->setVisible(!isZeroArg);
    if (isZeroArg) {
        m_paramsCountLabel->clear();
        return;
    }

    QStringList parts;
    const int req = m_spec.requiredCount();
    const int totalDeclared = static_cast<int>(m_spec.params.size() + m_spec.trailingParams.size());
    const int opt = qMax(0, totalDeclared - req);
    if (req > 0) {
        parts.append(tr("%1 required").arg(req));
    }
    if (m_spec.isVariadic) {
        parts.append(opt > 0 ? tr("%1+ optional").arg(opt) : tr("variadic"));
    } else if (opt > 0) {
        parts.append(tr("%1 optional").arg(opt));
    }
    m_paramsCountLabel->setText(parts.join(QStringLiteral(" \u2022 ")));
}

void FunctionHelperDialog::clearParameterRows()
{
    m_paramRows.clear();
    m_paramEdits.clear();
    m_zeroArgNotice = nullptr;
    m_fieldTargetActive = false;
    m_focusedParamIndex = -1;

    while (QLayoutItem *item = m_paramsLayout->takeAt(0)) {
        if (QWidget *w = item->widget()) {
            w->hide();
            w->setParent(nullptr);
            w->deleteLater();
        }
        delete item;
    }
}

void FunctionHelperDialog::rebuildParameterRows(const QStringList &values)
{
    clearParameterRows();

    if (m_spec.params.isEmpty() && m_spec.trailingParams.isEmpty() && !m_spec.isVariadic) {
        m_zeroArgNotice = new QFrame(m_paramsContainer);
        m_zeroArgNotice->setObjectName(QStringLiteral("functionHelperZeroArgNotice"));
        m_zeroArgNotice->setFrameShape(QFrame::StyledPanel);
        auto *noticeLayout = new QHBoxLayout(m_zeroArgNotice);
        noticeLayout->setContentsMargins(10, 8, 10, 8);
        auto *noticeLabel = new QLabel(tr("This function takes no parameters."), m_zeroArgNotice);
        noticeLabel->setWordWrap(true);
        noticeLayout->addWidget(noticeLabel);
        m_paramsLayout->addWidget(m_zeroArgNotice);
        return;
    }

    const int slotCount = computeSlotCount(m_spec, values);
    for (int i = 0; i < slotCount; ++i) {
        const QString val = (i < static_cast<int>(values.size())) ? values.at(i) : QString();
        appendParameterRow(i, val);
    }
}

void FunctionHelperDialog::appendParameterRow(int index, const QString &initialValue)
{
    const FunctionParamSpec paramSpec = m_spec.paramAt(index);

    auto *row = new QWidget(m_paramsContainer);
    row->setObjectName(QStringLiteral("functionHelperParamRow_%1").arg(index));
    auto *rowLayout = new QVBoxLayout(row);
    rowLayout->setContentsMargins(0, 0, 0, 0);
    rowLayout->setSpacing(2);

    auto *labelRow = new QHBoxLayout();
    labelRow->setContentsMargins(0, 0, 0, 0);
    labelRow->setSpacing(4);

    auto *nameLabel = new QLabel(paramSpec.name, row);
    nameLabel->setObjectName(QStringLiteral("functionHelperParamLabel_%1").arg(index));
    QFont nameFont = nameLabel->font();
    nameFont.setBold(true);
    nameFont.setPointSizeF(qMax(9.5, nameFont.pointSizeF() - 1.0));
    nameLabel->setFont(nameFont);
    labelRow->addWidget(nameLabel);

    if (!paramSpec.optional) {
        auto *reqLabel = new QLabel(QStringLiteral("*"), row);
        reqLabel->setObjectName(QStringLiteral("functionHelperParamRequired"));
        reqLabel->setProperty("dhParamBadge", QStringLiteral("required"));
        QFont reqFont = reqLabel->font();
        reqFont.setBold(true);
        reqLabel->setFont(reqFont);
        QPalette reqPal = reqLabel->palette();
        reqPal.setColor(QPalette::WindowText, QColor(0x10, 0xB9, 0x81));
        reqLabel->setPalette(reqPal);
        labelRow->addWidget(reqLabel);
    } else {
        auto *optLabel = new QLabel(tr("optional"), row);
        optLabel->setObjectName(QStringLiteral("functionHelperParamOptional"));
        optLabel->setProperty("dhParamBadge", QStringLiteral("optional"));
        QFont optFont = optLabel->font();
        optFont.setPointSizeF(qMax(8.5, optFont.pointSizeF() - 2.0));
        optLabel->setFont(optFont);
        QPalette optPal = optLabel->palette();
        optPal.setColor(QPalette::WindowText, QColor(0x64, 0x74, 0x8B));
        optLabel->setPalette(optPal);
        labelRow->addWidget(optLabel);
    }

    labelRow->addStretch(1);
    rowLayout->addLayout(labelRow);

    auto *edit = new QLineEdit(row);
    edit->setObjectName(QStringLiteral("functionHelperParam_%1").arg(index));
    edit->setMaxLength(65536);
    edit->setFixedHeight(26);
    edit->setPlaceholderText(paramSpec.optional
        ? tr("Optional (%1)").arg(paramSpec.name)
        : paramSpec.name);
    edit->setAccessibleName(tr("Parameter %1: %2 (%3)")
        .arg(index + 1)
        .arg(paramSpec.name, paramSpec.optional ? tr("optional") : tr("required")));
    edit->setProperty("dhParamIndex", index);
    edit->installEventFilter(this);

    if (!initialValue.isEmpty()) {
        const QSignalBlocker blocker(edit);
        edit->setText(initialValue);
    }

    connect(edit, &QLineEdit::textEdited, this, [this, index](const QString &) {
        handleParameterTextEdited(index);
    });

    rowLayout->addWidget(edit);

    m_paramsLayout->addWidget(row);
    m_paramRows.append(row);
    m_paramEdits.append(edit);
}

void FunctionHelperDialog::maybeExpandVariadicRows()
{
    if (!m_spec.isVariadic || m_paramEdits.isEmpty()) {
        return;
    }

    const int currentCount = static_cast<int>(m_paramEdits.size());
    const int groupSize = qMax(1, m_spec.variadicGroupSize);
    if (currentCount + groupSize > kMaxVariadicSlots) {
        return;
    }

    const int seedStart = qMax(0, m_spec.variadicSeedStart);
    const int lastGroupStart = qMax(seedStart, currentCount - groupSize);
    bool lastGroupPopulated = false;
    for (int i = lastGroupStart; i < currentCount; ++i) {
        if (!m_paramEdits.at(i)->text().trimmed().isEmpty()) {
            lastGroupPopulated = true;
            break;
        }
    }

    if (!lastGroupPopulated) {
        return;
    }

    for (int k = 0; k < groupSize; ++k) {
        appendParameterRow(currentCount + k);
    }
    updateScrollSizing();
}

void FunctionHelperDialog::handleParameterTextEdited(int index)
{
    m_activeArgIndex = index;
    maybeExpandVariadicRows();
    m_fieldTargetActive = true;
    m_focusedParamIndex = index;
    m_activeArgIndex = index;
    updateActiveParamHighlight(index);
    emit parametersEdited(m_selectedStackIndex, parameterValues(), index);
}

bool FunctionHelperDialog::handleParameterKeyPress(QLineEdit *edit, int index, QKeyEvent *event)
{
    if (event->key() == Qt::Key_Tab || event->key() == Qt::Key_Backtab) {
        if (!m_paramEdits.isEmpty()) {
            const bool backward = (event->key() == Qt::Key_Backtab)
                || ((event->modifiers() & Qt::ShiftModifier) != 0);
            const int n = static_cast<int>(m_paramEdits.size());
            const int nextIndex = backward ? ((index - 1 + n) % n) : ((index + 1) % n);
            QLineEdit *nextEdit = m_paramEdits.at(nextIndex);
            nextEdit->setFocus(backward ? Qt::BacktabFocusReason : Qt::TabFocusReason);
            nextEdit->selectAll();
            m_paramsScroll->ensureWidgetVisible(nextEdit);
            if (m_focusedParamIndex != nextIndex) {
                m_fieldTargetActive = true;
                m_focusedParamIndex = nextIndex;
                m_activeArgIndex = nextIndex;
                updateActiveParamHighlight(nextIndex);
                emit activeParameterChanged(nextIndex);
            }
        }
        event->accept();
        return true;
    }

    if (event->key() == Qt::Key_Return || event->key() == Qt::Key_Enter) {
        event->accept();
        emit applyRequested();
        return true;
    }

    if (event->key() == Qt::Key_Escape) {
        event->accept();
        emit dismissRequested();
        return true;
    }

    if (ExcelKeys::cyclesReference(event)) {
        const QString synthetic = QLatin1Char('=') + edit->text();
        const int cursorPos = edit->cursorPosition() + 1;
        const int selStart = edit->hasSelectedText() ? edit->selectionStart() : -1;
        const int selLen = edit->hasSelectedText() ? static_cast<int>(edit->selectedText().size()) : 0;
        const ReferenceCycle cycled = cycleFormulaReference(
            synthetic,
            cursorPos,
            selStart >= 0 ? selStart + 1 : -1,
            selLen);

        if (cycled.start >= 1 && cycled.length > 0) {
            QString updatedSynthetic = synthetic;
            updatedSynthetic.replace(cycled.start, cycled.length, cycled.replacement);
            const QString newText = updatedSynthetic.mid(1);
            if (newText.size() > edit->maxLength() || newText.toUtf8().size() > 65536) {
                event->accept();
                return true;
            }
            const int newCursor = qBound(
                0,
                (cycled.start - 1) + static_cast<int>(cycled.replacement.size()),
                static_cast<int>(newText.size()));
            {
                const QSignalBlocker blocker(edit);
                edit->setText(newText);
                edit->setCursorPosition(newCursor);
            }
            maybeExpandVariadicRows();
            emit parameterReferenceCycled(index, newText, newCursor);
            emit parametersEdited(m_selectedStackIndex, parameterValues(), index);
        }
        event->accept();
        return true;
    }

    return false;
}

void FunctionHelperDialog::updateActiveParamHighlight(int activeArgIndex, bool forceDocRefresh)
{
    for (int i = 0; i < static_cast<int>(m_paramEdits.size()); ++i) {
        const bool active = (i == activeArgIndex);
        if (i < static_cast<int>(m_paramRows.size())) {
            QWidget *row = m_paramRows.at(i);
            if (row->property("dhActiveParam").toBool() != active) {
                row->setProperty("dhActiveParam", active);
                repolishWidget(row);
            }
        }
        QLineEdit *edit = m_paramEdits.at(i);
        if (edit->property("dhActiveParam").toBool() != active) {
            edit->setProperty("dhActiveParam", active);
            repolishWidget(edit);
        }
    }

    if (forceDocRefresh || activeArgIndex != m_lastDocActiveArg) {
        updateDocumentationHtml(activeArgIndex, /*preserveScroll=*/!forceDocRefresh);
    }
}

void FunctionHelperDialog::updateDocumentationHtml(int activeArgIndex, bool preserveScroll)
{
    m_lastDocActiveArg = activeArgIndex;

    QString html;
    html.append(QStringLiteral(
        "<div style=\"background-color:#FFFFFF;border:1px solid #E2E8F0;"
        "padding:6px 8px;margin-bottom:8px;font-family:monospace;font-size:12px;color:#0F172A;\">"));
    html.append(formatSignatureHtml(m_spec, activeArgIndex));
    html.append(QStringLiteral("</div>"));

    const QString summary = m_catalogEntry.value(QStringLiteral("summary")).toString().trimmed();
    if (!summary.isEmpty()) {
        html.append(QStringLiteral("<p style=\"margin:0 0 6px 0;color:#0F172A;\"><b>%1</b></p>")
            .arg(summary.toHtmlEscaped()));
    }

    const QString rules = m_catalogEntry.value(QStringLiteral("rules")).toString().trimmed();
    if (!rules.isEmpty()) {
        html.append(QStringLiteral("<p style=\"margin:0 0 8px 0;color:#475569;\">%1</p>")
            .arg(rules.toHtmlEscaped()));
    }

    const QJsonArray examples = m_catalogEntry.value(QStringLiteral("examples")).toArray();
    if (!examples.isEmpty()) {
        html.append(QStringLiteral("<p style=\"margin:0 0 4px 0;color:#334155;font-weight:600;\">%1</p>")
            .arg(tr("Examples").toHtmlEscaped()));
        for (const QJsonValue &val : examples) {
            const QJsonObject example = val.toObject();
            const QString resultJson = QString::fromUtf8(
                QJsonDocument(QJsonArray{example.value(QStringLiteral("result"))}).toJson(QJsonDocument::Compact));
            const QString resultStr = (resultJson.size() >= 2)
                ? resultJson.mid(1, resultJson.size() - 2)
                : resultJson;

            for (const QJsonValue &inputVal : example.value(QStringLiteral("inputs")).toArray()) {
                const QJsonObject cell = inputVal.toObject();
                const QString address = columnIndexToLetters(cell.value(QStringLiteral("col")).toInt());
                const QString inputLine = tr("Input %1%2: %3")
                    .arg(address)
                    .arg(cell.value(QStringLiteral("row")).toInt())
                    .arg(cell.value(QStringLiteral("source")).toString());
                html.append(QStringLiteral("<div style=\"margin:0 0 2px 0;color:#64748B;font-size:11px;\">%1</div>")
                    .arg(inputLine.toHtmlEscaped()));
            }

            const QString formulaLine = example.value(QStringLiteral("formula")).toString()
                + QStringLiteral(" \u2192 ") + resultStr;
            html.append(QStringLiteral(
                "<div style=\"margin:0 0 6px 0;font-family:monospace;font-size:11px;color:#0A3644;\">%1</div>")
                .arg(formulaLine.toHtmlEscaped()));
        }
    }

    const int savedScroll = (preserveScroll && m_docView->verticalScrollBar())
        ? m_docView->verticalScrollBar()->value()
        : 0;
    m_docView->setHtml(html);
    if (preserveScroll && m_docView->verticalScrollBar()) {
        m_docView->verticalScrollBar()->setValue(savedScroll);
    }
}

void FunctionHelperDialog::updateScrollSizing()
{
    m_paramsLayout->activate();
    m_paramsContainer->adjustSize();
    m_paramsScroll->updateGeometry();
    if (layout()) {
        layout()->activate();
    }
    adjustSize();
    if (m_hasAnchor) {
        reapplyAnchor();
    }
}

void FunctionHelperDialog::reapplyAnchor()
{
    if (!m_hasAnchor) {
        return;
    }
    anchorToRect(m_lastAnchorRect, m_lastViewportBounds);
}
