// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "functionsignature.h"

#include <QFrame>
#include <QJsonObject>
#include <QList>
#include <QPoint>
#include <QRect>
#include <QString>
#include <QStringList>

class QCheckBox;
class QEvent;
class QHBoxLayout;
class QKeyEvent;
class QLabel;
class QLineEdit;
class QPushButton;
class QScrollArea;
class QTextBrowser;
class QToolButton;
class QVBoxLayout;
class QWidget;

class FunctionHelperDialog : public QFrame {
    Q_OBJECT
public:
    explicit FunctionHelperDialog(QWidget *parent = nullptr);

    void setFunctionContext(const QJsonObject &catalogEntry,
                            const FormulaCallContext &context,
                            int selectedStackIndex,
                            bool showOnEditPref);
    void updateParameterValues(const QStringList &values, int activeArgIndex);
    void setShowOnFunctionEdit(bool enabled, bool showInlineNotice = false);

    QString activeFunctionName() const;
    int selectedStackIndex() const;
    int focusedParameterIndex() const;
    QLineEdit *focusedParameterEdit() const;
    QStringList parameterValues() const;
    bool hasFieldFocus() const;
    bool hasActiveParameterTarget() const;
    void rememberFocusedParameter(int index);
    void clearActiveParameterTarget();
    bool isHelperWidget(QWidget *w) const;

    void setParameterValue(int index, const QString &value, int cursorPos = -1, bool emitEdited = true);
    void anchorToRect(const QRect &anchorRect, const QRect &viewportBounds);
    void resetUserDragOffset();

signals:
    void parametersEdited(int stackIndex, const QStringList &values, int activeArgIndex);
    void activeParameterChanged(int paramIndex);
    void breadcrumbSelected(int stackIndex);
    void applyRequested();
    void dismissRequested();
    void showOnFunctionEditToggled(bool enabled);
    void parameterReferenceCycled(int paramIndex, const QString &newValue, int newCursor);

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;

private:
    int computeSlotCount(const FunctionSignatureSpec &spec, const QStringList &values) const;
    void rebuildBreadcrumb(const FormulaCallContext &context, int selectedStackIndex);
    void updateParamsHeader();
    void clearParameterRows();
    void rebuildParameterRows(const QStringList &values);
    void appendParameterRow(int index, const QString &initialValue = QString());
    void maybeExpandVariadicRows();
    void handleParameterTextEdited(int index);
    bool handleParameterKeyPress(QLineEdit *edit, int index, QKeyEvent *event);
    void updateActiveParamHighlight(int activeArgIndex, bool forceDocRefresh = false);
    void updateDocumentationHtml(int activeArgIndex, bool preserveScroll);
    void updateScrollSizing();
    void reapplyAnchor();

    QWidget *m_header = nullptr;
    QLabel *m_fxBadge = nullptr;
    QHBoxLayout *m_breadcrumbLayout = nullptr;
    QLabel *m_nameLabel = nullptr;
    QLabel *m_categoryLabel = nullptr;
    QToolButton *m_closeButton = nullptr;

    QWidget *m_paramsHeader = nullptr;
    QLabel *m_paramsCountLabel = nullptr;
    QScrollArea *m_paramsScroll = nullptr;
    QWidget *m_paramsContainer = nullptr;
    QVBoxLayout *m_paramsLayout = nullptr;
    QFrame *m_zeroArgNotice = nullptr;
    QList<QWidget *> m_paramRows;
    QList<QLineEdit *> m_paramEdits;

    QFrame *m_docContainer = nullptr;
    QTextBrowser *m_docView = nullptr;

    QWidget *m_footer = nullptr;
    QCheckBox *m_showOnEditCheckBox = nullptr;
    QPushButton *m_applyButton = nullptr;
    QLabel *m_disabledNote = nullptr;

    QJsonObject m_catalogEntry;
    FunctionSignatureSpec m_spec;
    QStringList m_lastBreadcrumbNames;
    int m_selectedStackIndex = -1;
    int m_activeArgIndex = 0;
    int m_focusedParamIndex = -1;
    int m_lastDocActiveArg = -2;
    bool m_updatingShowOnEdit = false;

    QPoint m_userDragOffset;
    bool m_dragging = false;
    bool m_fieldTargetActive = false;
    QPoint m_dragStartGlobal;
    QPoint m_dragStartOffset;
    QPoint m_dragStartPos;
    QRect m_lastAnchorRect;
    QRect m_lastViewportBounds;
    bool m_hasAnchor = false;
};
