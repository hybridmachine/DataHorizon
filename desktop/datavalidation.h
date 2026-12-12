// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QDialog>
#include <QJsonObject>
#include <QJsonArray>
#include <QLabel>
#include <QSet>

class QCheckBox;
class QComboBox;
class QLineEdit;
class QPlainTextEdit;

class SheetValidationsIndex {
public:
    using Cells = QSet<QPair<int,int>>;
    void setRules(const QJsonArray &rules);
    QJsonObject ruleAt(int row, int col) const;
    bool mixed(const QJsonArray &area, const QJsonObject &current) const;
    QString description(int row, int col) const;
    bool invalid(int row, int col) const { return circles.contains({row,col}); }
    Cells circles;
private:
    struct Range { int top, left, bottom, right, index; };
    QList<Range> areas;
    QJsonArray rules;
};

class ValidationPromptCard : public QLabel {
public:
    explicit ValidationPromptCard(QWidget *parent);
    void present(QWidget *viewport, const QRect &cell, const QString &message);
};

class DataValidationDialog : public QDialog {
    Q_OBJECT
public:
    DataValidationDialog(QWidget *parent, QJsonArray area, QJsonObject rule, bool mixed, bool inspect);
    QJsonObject operation() const;
private:
    QJsonArray area;
    QJsonObject initial;
    QComboBox *type, *comparison, *severity;
    QCheckBox *allowBlank, *dropdown, *showPrompt, *showAlert;
    QLineEdit *first, *second, *promptTitle, *alertTitle;
    QPlainTextEdit *prompt, *alert;
    bool clear = false;
};
