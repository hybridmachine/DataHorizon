// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QDialog>
#include <QString>

class QCheckBox;
class QLabel;
class QListWidget;
class QPushButton;
class QStackedWidget;
class QWidget;

class AppSettings {
public:
    explicit AppSettings(const QString &uiSettingsPath);

    bool showFunctionHelperOnEdit() const;
    void setShowFunctionHelperOnEdit(bool enabled);

    bool showCompactTooltipWhenHelperOff() const;
    void setShowCompactTooltipWhenHelperOff(bool enabled);

    void resetFormulaHelperDefaults();
    QString settingsFilePath() const;

private:
    QString m_uiSettingsPath;
};

class AppSettingsDialog : public QDialog {
    Q_OBJECT
public:
    enum class Page {
        General = 0,
        Formulas = 1,
        Appearance = 2
    };

    explicit AppSettingsDialog(const QString &uiSettingsPath, QWidget *parent = nullptr);

    void openPage(Page page);
    Page currentPage() const;

signals:
    void showFunctionHelperChanged(bool enabled);
    void showTooltipWhenOffChanged(bool enabled);

private:
    QWidget *buildGeneralPage();
    QWidget *buildFormulasPage();
    QWidget *buildAppearancePage();
    void applyResetDefaults();

    AppSettings m_settings;
    QListWidget *m_categoryList = nullptr;
    QStackedWidget *m_pages = nullptr;
    QCheckBox *m_showFunctionHelperCheckbox = nullptr;
    QCheckBox *m_showTooltipWhenOffCheckbox = nullptr;
    QPushButton *m_resetDefaultsButton = nullptr;
    QPushButton *m_closeButton = nullptr;
    QLabel *m_savedNote = nullptr;
};
