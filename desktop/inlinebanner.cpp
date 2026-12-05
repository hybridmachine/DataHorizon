// SPDX-License-Identifier: GPL-3.0-only
#include "inlinebanner.h"
#include "uiicons.h"

#include <QColor>
#include <QEvent>
#include <QHBoxLayout>
#include <QLabel>
#include <QPalette>
#include <QPixmap>
#include <QPushButton>
#include <QSizePolicy>
#include <QStyle>

namespace {

struct ToneVisuals {
    const char *background;
    const char *borderBottom;
    const char *accentLeft;
    const char *textColor;
    const char *buttonText;
    const char *buttonBorder;
    const char *buttonHover;
};

ToneVisuals visualsForTone(InlineBanner::Tone tone) {
    switch (tone) {
    case InlineBanner::Tone::Info:
        return {"#ECFDF5", "#99F6E4", "#0F766E", "#0A3644", "#0F766E", "#99F6E4", "#CCFBF1"};
    case InlineBanner::Tone::Filter:
        return {"#EFF6FF", "#BFDBFE", "#2563EB", "#1E3A8A", "#1D4ED8", "#BFDBFE", "#DBEAFE"};
    case InlineBanner::Tone::Picking:
        return {"#FFFBEB", "#FDE68A", "#D97706", "#78350F", "#92400E", "#FCD34D", "#FEF3C7"};
    case InlineBanner::Tone::Warning:
        return {"#FEF3C7", "#F59E0B", "#B45309", "#78350F", "#92400E", "#F59E0B", "#FDE68A"};
    case InlineBanner::Tone::Error:
        return {"#FFF1F2", "#FECDD3", "#E11D48", "#881337", "#BE123C", "#FDA4AF", "#FFE4E6"};
    }
    return {"#ECFDF5", "#99F6E4", "#0F766E", "#0A3644", "#0F766E", "#99F6E4", "#CCFBF1"};
}

} // namespace

InlineBanner::InlineBanner(QWidget *parent)
    : QFrame(parent) {
    setFrameShape(QFrame::NoFrame);
    setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    setMinimumHeight(34);
    setProperty("dhInlineBanner", true);
    setProperty("dhBannerTone", tonePropertyValue(m_tone));

    m_layout = new QHBoxLayout(this);
    m_layout->setContentsMargins(12, 5, 10, 5);
    m_layout->setSpacing(8);

    m_iconLabel = new QLabel(this);
    m_iconLabel->setObjectName(QStringLiteral("bannerIcon"));
    m_iconLabel->setFixedSize(16, 16);
    m_iconLabel->setAlignment(Qt::AlignCenter);
    m_iconLabel->setFocusPolicy(Qt::NoFocus);
    m_iconLabel->hide();
    m_layout->addWidget(m_iconLabel, 0, Qt::AlignVCenter);

    m_messageLabel = new QLabel(this);
    m_messageLabel->setObjectName(QStringLiteral("bannerMessage"));
    m_messageLabel->setWordWrap(false);
    m_messageLabel->setTextFormat(Qt::PlainText);
    m_messageLabel->setTextInteractionFlags(Qt::TextSelectableByMouse);
    m_messageLabel->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Preferred);
    m_messageLabel->setMinimumWidth(0);
    m_layout->addWidget(m_messageLabel, 1, Qt::AlignVCenter);

    applyToneStyle();
    hide();
}

void InlineBanner::showBanner(Tone tone,
                              const QString &iconName,
                              const QString &message,
                              const QList<ButtonSpec> &buttons) {
    const bool toneChanged = (m_tone != tone);
    m_tone = tone;
    m_iconName = iconName;
    m_message = message;

    setProperty("dhBannerTone", tonePropertyValue(m_tone));
    if (toneChanged || styleSheet().isEmpty()) {
        applyToneStyle();
    }

    updateIconPixmap();

    m_messageLabel->setText(m_message);
    m_messageLabel->setToolTip(m_message);
    m_messageLabel->setAccessibleName(m_message);

    clearButtons();
    for (const ButtonSpec &spec : buttons) {
        auto *button = new QPushButton(spec.text, this);
        if (!spec.objectName.isEmpty()) {
            button->setObjectName(spec.objectName);
        }
        button->setProperty("dhBannerButton", true);
        button->setCursor(Qt::PointingHandCursor);
        button->setFocusPolicy(Qt::StrongFocus);
        button->setAutoDefault(false);
        button->setDefault(false);
        button->setAccessibleName(spec.text);
        button->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
        const QString id = spec.id;
        connect(button, &QPushButton::clicked, this, [this, id]() {
            emit buttonClicked(id);
        });
        m_layout->addWidget(button, 0, Qt::AlignVCenter);
        m_buttons.append(button);
    }

    setAccessibleName(toneAccessibleName(m_tone));
    setAccessibleDescription(m_message);

    show();
}

void InlineBanner::clearBanner() {
    const bool wasActive = !isHidden() || !m_message.isEmpty() || !m_buttons.isEmpty();
    m_iconName.clear();
    m_message.clear();
    m_iconLabel->clear();
    m_iconLabel->hide();
    m_messageLabel->clear();
    m_messageLabel->setToolTip(QString());
    m_messageLabel->setAccessibleName(QString());
    setAccessibleDescription(QString());
    clearButtons();
    hide();
    if (wasActive) {
        emit dismissed();
    }
}

InlineBanner::Tone InlineBanner::tone() const {
    return m_tone;
}

QString InlineBanner::message() const {
    return m_message;
}

QLabel *InlineBanner::messageLabel() const {
    return m_messageLabel;
}

void InlineBanner::changeEvent(QEvent *event) {
    QFrame::changeEvent(event);
    if (event && event->type() == QEvent::DevicePixelRatioChange) {
        updateIconPixmap();
    }
}

void InlineBanner::applyToneStyle() {
    const ToneVisuals v = visualsForTone(m_tone);

    QPalette pal = palette();
    pal.setColor(QPalette::Window, QColor(QLatin1String(v.background)));
    pal.setColor(QPalette::WindowText, QColor(QLatin1String(v.textColor)));
    setPalette(pal);

    QPalette msgPal = m_messageLabel->palette();
    msgPal.setColor(QPalette::WindowText, QColor(QLatin1String(v.textColor)));
    m_messageLabel->setPalette(msgPal);

    setStyleSheet(QStringLiteral(
        "InlineBanner {"
        "  background-color: %1;"
        "  border-top: 0px;"
        "  border-right: 0px;"
        "  border-bottom: 1px solid %2;"
        "  border-left: 3px solid %3;"
        "}"
        "InlineBanner QLabel#bannerMessage {"
        "  color: %4;"
        "  background: transparent;"
        "  font-weight: 500;"
        "}"
        "InlineBanner QLabel#bannerIcon {"
        "  background: transparent;"
        "}"
        "InlineBanner QPushButton[dhBannerButton=\"true\"] {"
        "  background-color: #FFFFFF;"
        "  color: %5;"
        "  border: 1px solid %6;"
        "  border-radius: 5px;"
        "  padding: 3px 10px;"
        "  font-weight: 500;"
        "  min-height: 20px;"
        "}"
        "InlineBanner QPushButton[dhBannerButton=\"true\"]:hover {"
        "  background-color: %7;"
        "}"
        "InlineBanner QPushButton[dhBannerButton=\"true\"]:pressed {"
        "  background-color: %2;"
        "}"
        "InlineBanner QPushButton[dhBannerButton=\"true\"]:focus {"
        "  border: 1.5px solid %3;"
        "}")
                      .arg(QLatin1String(v.background))
                      .arg(QLatin1String(v.borderBottom))
                      .arg(QLatin1String(v.accentLeft))
                      .arg(QLatin1String(v.textColor))
                      .arg(QLatin1String(v.buttonText))
                      .arg(QLatin1String(v.buttonBorder))
                      .arg(QLatin1String(v.buttonHover)));

    if (QStyle *s = style()) {
        s->unpolish(this);
        s->polish(this);
    }
    update();
}

void InlineBanner::updateIconPixmap() {
    if (m_iconName.isEmpty()) {
        m_iconLabel->clear();
        m_iconLabel->hide();
        return;
    }
    const QPixmap pm = UiIcons::pixmap(m_iconName, 16, devicePixelRatioF());
    if (pm.isNull()) {
        m_iconLabel->clear();
        m_iconLabel->hide();
        return;
    }
    m_iconLabel->setPixmap(pm);
    m_iconLabel->show();
}

void InlineBanner::clearButtons() {
    for (QPushButton *button : m_buttons) {
        if (!button) {
            continue;
        }
        m_layout->removeWidget(button);
        button->hide();
        button->setParent(nullptr);
        button->deleteLater();
    }
    m_buttons.clear();
}

QString InlineBanner::tonePropertyValue(Tone tone) {
    switch (tone) {
    case Tone::Info:
        return QStringLiteral("info");
    case Tone::Filter:
        return QStringLiteral("filter");
    case Tone::Picking:
        return QStringLiteral("picking");
    case Tone::Warning:
        return QStringLiteral("warning");
    case Tone::Error:
        return QStringLiteral("error");
    }
    return QStringLiteral("info");
}

QString InlineBanner::toneAccessibleName(Tone tone) {
    switch (tone) {
    case Tone::Info:
        return tr("Information banner");
    case Tone::Filter:
        return tr("Active filter banner");
    case Tone::Picking:
        return tr("Reference picking banner");
    case Tone::Warning:
        return tr("Warning banner");
    case Tone::Error:
        return tr("Error banner");
    }
    return tr("Information banner");
}
