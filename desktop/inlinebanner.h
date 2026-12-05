// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QFrame>
#include <QList>
#include <QString>

class QEvent;
class QHBoxLayout;
class QLabel;
class QPushButton;

class InlineBanner : public QFrame {
    Q_OBJECT
public:
    enum class Tone { Info, Filter, Picking, Warning, Error };
    Q_ENUM(Tone)

    struct ButtonSpec {
        QString id;
        QString text;
        QString objectName;
    };

    explicit InlineBanner(QWidget *parent = nullptr);

    void showBanner(Tone tone,
                    const QString &iconName,
                    const QString &message,
                    const QList<ButtonSpec> &buttons = {});
    void clearBanner();

    Tone tone() const;
    QString message() const;
    QLabel *messageLabel() const;

signals:
    void buttonClicked(const QString &id);
    void dismissed();

protected:
    void changeEvent(QEvent *event) override;

private:
    void applyToneStyle();
    void updateIconPixmap();
    void clearButtons();
    static QString tonePropertyValue(Tone tone);
    static QString toneAccessibleName(Tone tone);

    Tone m_tone = Tone::Info;
    QString m_iconName;
    QString m_message;
    QHBoxLayout *m_layout = nullptr;
    QLabel *m_iconLabel = nullptr;
    QLabel *m_messageLabel = nullptr;
    QList<QPushButton *> m_buttons;
};
