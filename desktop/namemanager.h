// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QPushButton>
#include <QSignalBlocker>
#include <QStringList>
#include <QVBoxLayout>

// Workbook-supplied text (names, sheet names, service messages) is never
// interpreted as markup.
inline void plainLabels(QWidget &widget){for(auto *label:widget.findChildren<QLabel *>())label->setTextFormat(Qt::PlainText);}
// A tooltip whose text shows literally even when it looks like markup.
inline QString plainToolTip(const QString &text){return text.isEmpty()?text:QStringLiteral("<qt>%1</qt>").arg(text.toHtmlEscaped());}

// Modal dialog for creating or editing a v13 defined name (workbook- or
// sheet-scoped, range or formula/constant expression, comment, hidden).
class NameDefinitionDialog : public QDialog {
    Q_OBJECT
public:
    explicit NameDefinitionDialog(const QStringList &sheetNames,
                                  const QString &defaultReference = {},
                                  const QJsonObject &existing = {},
                                  QWidget *parent = nullptr)
        : QDialog(parent), m_existing(existing) {
        const bool editing = !m_existing.isEmpty();
        setObjectName(QStringLiteral("nameDefinitionDialog"));
        setWindowTitle(editing ? tr("Edit defined name") : tr("New defined name"));
        setModal(true);
        resize(460, 290);

        auto *layout = new QVBoxLayout(this);
        auto *form = new QFormLayout;
        layout->addLayout(form);

        m_name = new QLineEdit(editing ? m_existing["name"].toString() : QString(), this);
        m_name->setObjectName(QStringLiteral("nameDefinitionName"));
        m_name->setAccessibleName(tr("Defined name identifier"));
        m_name->setMaxLength(255);
        form->addRow(tr("Name"), m_name);

        m_kind = new QComboBox(this);
        m_kind->setObjectName(QStringLiteral("nameDefinitionKind"));
        m_kind->addItem(tr("Range reference"), QStringLiteral("range"));
        m_kind->addItem(tr("Expression / formula"), QStringLiteral("expression"));
        const QString initKind = editing ? m_existing["kind"].toString(QStringLiteral("range")) : QStringLiteral("expression");
        const int kindIdx = m_kind->findData(initKind);
        if (kindIdx >= 0) m_kind->setCurrentIndex(kindIdx);
        form->addRow(tr("Kind"), m_kind);

        m_scope = new QComboBox(this);
        m_scope->setObjectName(QStringLiteral("nameDefinitionScope"));
        m_scope->addItem(tr("Workbook"), QString());
        for (const auto &sheet : sheetNames) m_scope->addItem(sheet, sheet);
        const QString initScope = editing ? m_existing["scope_sheet"].toString() : QString();
        const int scopeIdx = m_scope->findData(initScope);
        if (scopeIdx >= 0) m_scope->setCurrentIndex(scopeIdx);
        form->addRow(tr("Scope"), m_scope);

        m_valueLabel = new QLabel(this);
        const QString initVal = editing
            ? (initKind == QLatin1String("expression") ? m_existing["formula"].toString() : m_existing["reference"].toString())
            : (initKind == QLatin1String("range") ? defaultReference : QStringLiteral("="));
        m_value = new QLineEdit(initVal, this);
        m_value->setObjectName(QStringLiteral("nameDefinitionValue"));
        m_value->setAccessibleName(tr("Defined name target or expression"));
        form->addRow(m_valueLabel, m_value);

        m_comment = new QLineEdit(editing ? m_existing["comment"].toString() : QString(), this);
        m_comment->setObjectName(QStringLiteral("nameDefinitionComment"));
        m_comment->setAccessibleName(tr("Defined name comment"));
        m_comment->setMaxLength(1024);
        form->addRow(tr("Comment"), m_comment);

        m_hidden = new QCheckBox(tr("Hidden name"), this);
        m_hidden->setObjectName(QStringLiteral("nameDefinitionHidden"));
        m_hidden->setChecked(editing && m_existing["hidden"].toBool());
        layout->addWidget(m_hidden);

        auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, this);
        m_ok = buttons->button(QDialogButtonBox::Ok);
        if (m_ok) {
            m_ok->setObjectName(QStringLiteral("nameDefinitionSaveButton"));
            m_ok->setText(editing ? tr("Save") : tr("Create"));
        }
        layout->addWidget(buttons);

        connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
        connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
        connect(m_kind, &QComboBox::currentIndexChanged, this, [this, defaultReference] {
            updateKindUi(defaultReference);
            updateValid();
        });
        connect(m_name, &QLineEdit::textChanged, this, [this] { updateValid(); });
        connect(m_value, &QLineEdit::textChanged, this, [this] { updateValid(); });
        plainLabels(*this);
        updateKindUi(defaultReference);
        updateValid();
    }

    QJsonObject savePayload() const {
        const QString kind = m_kind->currentData().toString();
        const QString scope = m_scope->currentData().toString();
        const QString rawVal = m_value->text().trimmed();
        QJsonObject payload{
            {"action", "name_save"},
            {"name", m_name->text().trimmed()},
            {"kind", kind},
            {"hidden", m_hidden->isChecked()},
            {"label", m_existing.isEmpty() ? QStringLiteral("Create name") : QStringLiteral("Edit name")},
        };
        if (!m_existing.isEmpty()) payload["name_id"] = m_existing["id"].toString();
        if (!scope.isEmpty()) payload["scope_sheet"] = scope;
        else payload["scope_sheet"] = QJsonValue::Null;
        const QString comment = m_comment->text();
        if (!comment.isEmpty()) payload["comment"] = comment;
        else if (!m_existing.isEmpty() && !m_existing["comment"].toString().isEmpty()) payload["comment"] = QJsonValue::Null;
        if (kind == QLatin1String("expression")) {
            payload["formula"] = rawVal.startsWith(QLatin1Char('=')) ? rawVal : (QStringLiteral("=") + rawVal);
        } else {
            payload["reference"] = rawVal;
        }
        return payload;
    }

private:
    void updateKindUi(const QString &defaultReference) {
        const bool isExpr = (m_kind->currentData().toString() == QLatin1String("expression"));
        m_valueLabel->setText(isExpr ? tr("Formula") : tr("Refers to"));
        m_value->setPlaceholderText(isExpr ? tr("=0.0825 or =LAMBDA(x, x*2)") : tr("'Sheet1'!A1:B10"));
        if (!isExpr && m_value->text().trimmed() == QLatin1String("=") && !defaultReference.isEmpty()) {
            m_value->setText(defaultReference);
        }
    }
    void updateValid() {
        const QString n = m_name->text().trimmed();
        const QString v = m_value->text().trimmed();
        const bool isExpr = (m_kind->currentData().toString() == QLatin1String("expression"));
        const bool okVal = isExpr ? (!v.isEmpty() && v != QLatin1String("=")) : !v.isEmpty();
        if (m_ok) m_ok->setEnabled(!n.isEmpty() && okVal);
    }

    QJsonObject m_existing;
    QLineEdit *m_name = nullptr;
    QComboBox *m_kind = nullptr;
    QComboBox *m_scope = nullptr;
    QLabel *m_valueLabel = nullptr;
    QLineEdit *m_value = nullptr;
    QLineEdit *m_comment = nullptr;
    QCheckBox *m_hidden = nullptr;
    QPushButton *m_ok = nullptr;
};

// Lists workbook names in the service's shape ({id, name, kind, reference, formula, scope_sheet, broken, comment, ...})
// and asks for changes through signals. It never changes names itself: the
// owning window validates the selection and submits managed operations.
class NamesPanel : public QWidget {
    Q_OBJECT
public:
    static constexpr int NameRole=Qt::UserRole+1;
    static constexpr int KindRole=Qt::UserRole+2;

    explicit NamesPanel(QWidget *parent=nullptr):QWidget(parent) {
        setObjectName("namesPanel");
        auto *layout=new QVBoxLayout(this);layout->setContentsMargins(0,0,0,0);
        m_list=new QListWidget;m_list->setObjectName("namesList");m_list->setAccessibleName(tr("Workbook names"));layout->addWidget(m_list,1);
        m_empty=new QLabel(tr("No names yet. Select cells in the workbook window or create an expression name."));m_empty->setObjectName("namesEmptyHint");m_empty->setWordWrap(true);layout->addWidget(m_empty);
        auto *createRow=new QHBoxLayout;layout->addLayout(createRow);
        m_new=new QPushButton(tr("New name from selection…"));m_new->setObjectName("newNameButton");createRow->addWidget(m_new);
        m_newDef=new QPushButton(tr("New expression / scoped…"));m_newDef->setObjectName("newDefinitionButton");createRow->addWidget(m_newDef);
        auto *row=new QHBoxLayout;layout->addLayout(row);
        m_editDef=new QPushButton(tr("Edit…"));m_editDef->setObjectName("editDefinitionButton");row->addWidget(m_editDef);
        m_rename=new QPushButton(tr("Rename…"));m_rename->setObjectName("renameNameButton");row->addWidget(m_rename);
        m_retarget=new QPushButton(tr("Retarget to selection"));m_retarget->setObjectName("retargetNameButton");row->addWidget(m_retarget);
        m_delete=new QPushButton(tr("Delete…"));m_delete->setObjectName("deleteNameButton");row->addWidget(m_delete);
        m_message=new QLabel;m_message->setObjectName("namesMessage");m_message->setAccessibleName(tr("Name messages"));m_message->setWordWrap(true);
        m_message->setTextInteractionFlags(Qt::TextSelectableByMouse);layout->addWidget(m_message);
        plainLabels(*this);
        connect(m_list,&QListWidget::itemDoubleClicked,this,[this](QListWidgetItem *item){emit insertRequested(item->data(NameRole).toString());});
        connect(m_list,&QListWidget::currentItemChanged,this,[this]{updateState();emit currentChanged();});
        connect(m_new,&QPushButton::clicked,this,&NamesPanel::createRequested);
        connect(m_newDef,&QPushButton::clicked,this,&NamesPanel::createDefinitionRequested);
        connect(m_editDef,&QPushButton::clicked,this,[this]{if(!currentId().isEmpty())emit editDefinitionRequested(currentId());});
        connect(m_rename,&QPushButton::clicked,this,[this]{if(!currentId().isEmpty())emit editRequested(currentId());});
        connect(m_retarget,&QPushButton::clicked,this,[this]{if(!currentId().isEmpty())emit retargetRequested(currentId());});
        connect(m_delete,&QPushButton::clicked,this,[this]{if(!currentId().isEmpty())emit deleteRequested(currentId());});
        updateState();
    }
    void setNames(const QJsonArray &names) {
        const auto keep=currentId();
        {
            QSignalBlocker blocker(m_list);m_list->clear();
            for(const auto &value:names) {
                const auto name=value.toObject();
                const QString kind=name["kind"].toString(QStringLiteral("range"));
                const bool isExpr=(kind==QLatin1String("expression"));
                const bool broken=!isExpr && name["broken"].toBool();
                const QString scope=name["scope_sheet"].toString();
                const QString rhs=isExpr ? name["formula"].toString() : (broken ? tr("Broken") : name["reference"].toString());
                const QString label=scope.isEmpty()
                    ? tr("%1 — %2").arg(name["name"].toString(),rhs)
                    : tr("%1 [%2] — %3").arg(name["name"].toString(),scope,rhs);
                auto *item=new QListWidgetItem(label,m_list);
                item->setData(Qt::UserRole,name["id"].toString());
                item->setData(NameRole,name["name"].toString());
                item->setData(KindRole,kind);
                QString tip=broken?tr("This name no longer refers to any cells. Retarget it to a selection or delete it."):rhs;
                if(!scope.isEmpty()) tip += QStringLiteral("\n") + tr("Scope: %1").arg(scope);
                const QString comment=name["comment"].toString();
                if(!comment.isEmpty()) tip += QStringLiteral("\n") + comment;
                item->setToolTip(plainToolTip(tip));
                if(broken){auto font=item->font();font.setItalic(true);item->setFont(font);}
                if(name["id"].toString()==keep)m_list->setCurrentItem(item);
            }
        }
        m_empty->setVisible(names.isEmpty());updateState();emit currentChanged();
    }
    // Changes are offered only while the workbook can accept them; the reason
    // explains disabled controls.
    void setWritable(bool writable,const QString &reason){m_writable=writable;m_reason=reason;updateState();}
    void showMessage(const QString &text){m_message->setText(text);}
    QString currentId() const{return m_list->currentItem()?m_list->currentItem()->data(Qt::UserRole).toString():QString();}
signals:
    void insertRequested(QString name);
    void createRequested();
    void createDefinitionRequested();
    void editDefinitionRequested(QString nameId);
    void editRequested(QString nameId);
    void retargetRequested(QString nameId);
    void deleteRequested(QString nameId);
    void currentChanged();
private:
    void updateState() {
        const auto *cur=m_list->currentItem();
        const bool chosen=(cur!=nullptr);
        const bool isExpr=chosen && cur->data(KindRole).toString()==QLatin1String("expression");
        const QString choose=tr("Choose a name in the list first.");
        m_new->setEnabled(m_writable);m_new->setToolTip(m_writable?tr("Name the selected cells in the workbook window"):m_reason);
        m_newDef->setEnabled(m_writable);m_newDef->setToolTip(m_writable?tr("Create a workbook- or sheet-scoped range or expression defined name"):m_reason);
        for(auto *button:{m_editDef,m_rename,m_delete}){button->setEnabled(m_writable && chosen);if(!m_writable)button->setToolTip(m_reason);else if(!chosen)button->setToolTip(choose);}
        m_retarget->setEnabled(m_writable && chosen && !isExpr);
        if(!m_writable) m_retarget->setToolTip(m_reason);
        else if(!chosen) m_retarget->setToolTip(choose);
        else if(isExpr) m_retarget->setToolTip(tr("Expression names are edited with Edit… rather than retargeted to a selection."));
        else m_retarget->setToolTip(tr("Make this name refer to the cells selected in the workbook window"));
        if(m_writable && chosen) {
            m_editDef->setToolTip(tr("Edit this name's scope, target or formula, and comment"));
            m_rename->setToolTip(tr("Give this name a different identifier"));
            m_delete->setToolTip(tr("Delete this name from the workbook"));
        }
    }
    QListWidget *m_list;
    QLabel *m_empty,*m_message;
    QPushButton *m_new,*m_newDef,*m_editDef,*m_rename,*m_retarget,*m_delete;
    bool m_writable=false;
    QString m_reason;
};

// The main window's Name Manager: the shared names list plus the selected
// name's identifier, kind, scope, definition, and comment. It is not modal, so
// the grid selection can change while it is open; every change still goes
// through the owning window.
class NameManagerDialog : public QDialog {
    Q_OBJECT
public:
    explicit NameManagerDialog(QWidget *parent=nullptr):QDialog(parent) {
        setObjectName("nameManagerDialog");setWindowTitle(tr("Name manager"));resize(560,480);
        auto *layout=new QVBoxLayout(this);
        auto *hint=new QLabel(tr("Defined names can be workbook- or sheet-scoped ranges, constants, or formulas and are usable in spreadsheet formulas, Python code, and the address box. Double-click a range name to go to it."));hint->setWordWrap(true);layout->addWidget(hint);
        m_panel=new NamesPanel;layout->addWidget(m_panel,1);
        auto *form=new QFormLayout;layout->addLayout(form);
        m_name=new QLineEdit;m_name->setObjectName("nameManagerName");m_name->setReadOnly(true);m_name->setAccessibleName(tr("Selected name"));form->addRow(tr("Name"),m_name);
        m_scope=new QLineEdit;m_scope->setObjectName("nameManagerScope");m_scope->setReadOnly(true);m_scope->setAccessibleName(tr("Selected name's scope"));form->addRow(tr("Scope"),m_scope);
        m_kind=new QLineEdit;m_kind->setObjectName("nameManagerKind");m_kind->setReadOnly(true);m_kind->setAccessibleName(tr("Selected name's kind"));form->addRow(tr("Kind"),m_kind);
        m_reference=new QLineEdit;m_reference->setObjectName("nameManagerReference");m_reference->setReadOnly(true);m_reference->setAccessibleName(tr("Selected name's reference"));form->addRow(tr("Refers to"),m_reference);
        m_used=new QLineEdit;m_used->setObjectName("nameManagerUsedBy");m_used->setReadOnly(true);m_used->setAccessibleName(tr("Saved views that use the selected name"));form->addRow(tr("Used by"),m_used);
        m_comment=new QLineEdit;m_comment->setObjectName("nameManagerComment");m_comment->setReadOnly(true);m_comment->setAccessibleName(tr("Selected name's comment"));form->addRow(tr("Comment"),m_comment);
        auto *buttons=new QDialogButtonBox(QDialogButtonBox::Close);buttons->button(QDialogButtonBox::Close)->setObjectName("closeNameManagerButton");layout->addWidget(buttons);
        connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);
        connect(m_panel,&NamesPanel::currentChanged,this,&NameManagerDialog::showCurrent);
        plainLabels(*this);
    }
    NamesPanel *panel() const{return m_panel;}
    void setNames(const QJsonArray &names){m_names=names;m_panel->setNames(names);}
    /// Which views use each name, in words, by name ID.
    void setUse(const QHash<QString,QString> &use){m_use=use;showCurrent();}
private:
    void showCurrent() {
        const auto id=m_panel->currentId();QJsonObject name;
        for(const auto &value:std::as_const(m_names))if(value.toObject()["id"].toString()==id)name=value.toObject();
        m_name->setText(name["name"].toString());m_used->setText(name.isEmpty()?QString():m_use.value(id,tr("No saved view")));
        if (name.isEmpty()) {
            m_scope->clear();m_kind->clear();m_reference->clear();m_comment->clear();
            return;
        }
        const QString scope=name["scope_sheet"].toString();
        m_scope->setText(scope.isEmpty()?tr("Workbook"):scope);
        const QString kind=name["kind"].toString(QStringLiteral("range"));
        const bool isExpr=(kind==QLatin1String("expression"));
        m_kind->setText(isExpr?tr("Expression / formula"):tr("Range"));
        m_reference->setText(isExpr
            ? name["formula"].toString()
            : (name["broken"].toBool()?tr("Broken: no longer refers to any cells"):name["reference"].toString()));
        m_comment->setText(name["comment"].toString());
    }
    NamesPanel *m_panel;
    QLineEdit *m_name,*m_scope,*m_kind,*m_reference,*m_comment,*m_used;
    QJsonArray m_names;QHash<QString,QString> m_use;
};
