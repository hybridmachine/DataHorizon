// SPDX-License-Identifier: GPL-3.0-only
#include "pythonworkspace.h"
#include "codeapprovaldialog.h"
#include "codeeditor.h"
#include "macrodeclarationpanel.h"
#include "namemanager.h"
#include "uiicons.h"
#include "uitheme.h"
#include <QAction>
#include <QActionGroup>
#include <QCheckBox>
#include <QCloseEvent>
#include <QColor>
#include <QComboBox>
#include <QDialog>
#include <QDeadlineTimer>
#include <QDialogButtonBox>
#include <QDate>
#include <QFileInfo>
#include <QFont>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QInputDialog>
#include <QJsonDocument>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QMessageBox>
#include <QPalette>
#include <QPushButton>
#include <QRegularExpression>
#include <QScopedValueRollback>
#include <QSet>
#include <QSettings>
#include <QShortcut>
#include <QSize>
#include <QSplitter>
#include <QStackedWidget>
#include <QStatusBar>
#include <QStyle>
#include <QSyntaxHighlighter>
#include <QTabWidget>
#include <QTextCharFormat>
#include <QTime>
#include <QTimer>
#include <QToolBar>
#include <QUuid>
#include <QVariant>
#include <QVBoxLayout>
#include <cmath>

namespace {
const char *kNewPrefix="new:";
QString draftStatus(){return QObject::tr("Draft · not saved to the workbook");}
QString changedDuringReview(){return QObject::tr("The stored code changed while it was being reviewed. Review it again.");}
// A scalar as the service's JSON text: 20.5, true, "text" or null.
QString scalarText(const QJsonValue &value) {
    if(value.isNull() || value.isUndefined())return QStringLiteral("null");
    const auto text=QString::fromUtf8(QJsonDocument(QJsonArray{value}).toJson(QJsonDocument::Compact));
    return text.mid(1,text.size()-2);
}

// Display-only Python syntax highlighter calibrated for the dark-navy
// (#0B1924) code editor surface. Reads editor text only; never imports,
// compiles, or executes workbook code.
class DarkPythonHighlighter : public QSyntaxHighlighter {
public:
    explicit DarkPythonHighlighter(QTextDocument *document) : QSyntaxHighlighter(document) {
        auto makeFormat = [](const QColor &color, bool bold = false, bool italic = false) {
            QTextCharFormat fmt;
            fmt.setForeground(color);
            if (bold) {
                fmt.setFontWeight(QFont::Bold);
            }
            fmt.setFontItalic(italic);
            return fmt;
        };

        m_keyword = makeFormat(QColor(0x82, 0xAA, 0xFF), true);
        m_definition = makeFormat(QColor(0xFF, 0xCB, 0x6B), true);
        m_context = makeFormat(QColor(0x5E, 0xEA, 0xD4));
        m_number = makeFormat(QColor(0xF7, 0x8C, 0x6C));
        m_string = makeFormat(QColor(0xC3, 0xE8, 0x8D));
        m_comment = makeFormat(QColor(0x94, 0xA3, 0xB8), false, true);

        static const QStringList keywords{
            QStringLiteral("False"), QStringLiteral("None"), QStringLiteral("True"),
            QStringLiteral("and"), QStringLiteral("as"), QStringLiteral("assert"),
            QStringLiteral("async"), QStringLiteral("await"), QStringLiteral("break"),
            QStringLiteral("class"), QStringLiteral("continue"), QStringLiteral("def"),
            QStringLiteral("del"), QStringLiteral("elif"), QStringLiteral("else"),
            QStringLiteral("except"), QStringLiteral("finally"), QStringLiteral("for"),
            QStringLiteral("from"), QStringLiteral("global"), QStringLiteral("if"),
            QStringLiteral("import"), QStringLiteral("in"), QStringLiteral("is"),
            QStringLiteral("lambda"), QStringLiteral("nonlocal"), QStringLiteral("not"),
            QStringLiteral("or"), QStringLiteral("pass"), QStringLiteral("raise"),
            QStringLiteral("return"), QStringLiteral("try"), QStringLiteral("while"),
            QStringLiteral("with"), QStringLiteral("yield"), QStringLiteral("match"),
            QStringLiteral("case")
        };
        m_keywords = QRegularExpression(QStringLiteral("\\b(?:") + keywords.join(QLatin1Char('|')) + QStringLiteral(")\\b"));
        m_names = QRegularExpression(QStringLiteral("\\b(?:def|class)\\s+([A-Za-z_][A-Za-z0-9_]*)"));
        m_contextWord = QRegularExpression(QStringLiteral("\\bctx\\b"));
        m_numbers = QRegularExpression(QStringLiteral("\\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|[0-9][0-9_]*(?:\\.[0-9_]*)?(?:[eE][+-]?[0-9]+)?[jJ]?)\\b"));
    }

protected:
    void highlightBlock(const QString &text) override {
        for (auto match = m_keywords.globalMatch(text); match.hasNext();) {
            const auto item = match.next();
            setFormat(static_cast<int>(item.capturedStart()), static_cast<int>(item.capturedLength()), m_keyword);
        }
        for (auto match = m_numbers.globalMatch(text); match.hasNext();) {
            const auto item = match.next();
            setFormat(static_cast<int>(item.capturedStart()), static_cast<int>(item.capturedLength()), m_number);
        }
        for (auto match = m_contextWord.globalMatch(text); match.hasNext();) {
            const auto item = match.next();
            setFormat(static_cast<int>(item.capturedStart()), static_cast<int>(item.capturedLength()), m_context);
        }
        for (auto match = m_names.globalMatch(text); match.hasNext();) {
            const auto item = match.next();
            setFormat(static_cast<int>(item.capturedStart(1)), static_cast<int>(item.capturedLength(1)), m_definition);
        }

        // Strings and comments are scanned left to right so quotes inside
        // comments and hashes inside strings are coloured accurately. Block
        // state 1/2 carries an open ''' or """ string to the next line.
        int position = 0;
        const int length = static_cast<int>(text.size());
        QString open = previousBlockState() == 1 ? QStringLiteral("'''")
                     : previousBlockState() == 2 ? QStringLiteral("\"\"\"")
                                                 : QString();
        setCurrentBlockState(0);
        while (position < length) {
            if (!open.isEmpty()) {
                const int end = static_cast<int>(text.indexOf(open, position));
                if (end < 0) {
                    setFormat(position, length - position, m_string);
                    setCurrentBlockState(open.startsWith(u'\'') ? 1 : 2);
                    return;
                }
                setFormat(position, end + 3 - position, m_string);
                position = end + 3;
                open.clear();
                continue;
            }
            const QChar ch = text[position];
            if (ch == u'#') {
                setFormat(position, length - position, m_comment);
                return;
            }
            if (ch == u'\'' || ch == u'"') {
                const QString triple(3, ch);
                if (text.mid(position, 3) == triple) {
                    setFormat(position, 3, m_string);
                    open = triple;
                    position += 3;
                    continue;
                }
                int end = position + 1;
                while (end < length && text[end] != ch) {
                    if (text[end] == u'\\') {
                        ++end;
                    }
                    ++end;
                }
                setFormat(position, qMin(end + 1, length) - position, m_string);
                position = end + 1;
                continue;
            }
            ++position;
        }
    }

private:
    QTextCharFormat m_keyword, m_definition, m_context, m_number, m_string, m_comment;
    QRegularExpression m_keywords, m_names, m_contextWord, m_numbers;
};

void setPillTone(QLabel *label, const QString &tone) {
    if (!label || label->property("dhPillTone").toString() == tone) {
        return;
    }
    label->setProperty("dhPillTone", tone.isEmpty() ? QVariant() : QVariant(tone));
    if (QStyle *st = label->style()) {
        st->unpolish(label);
        st->polish(label);
    }
    label->update();
}

QString pythonWorkspaceStyleSheet() {
    // Strictly scoped to #pythonWorkspace and its named child widgets so
    // modal dialogs (CodeApprovalDialog, QInputDialog, QMessageBox) and
    // per-field invalid-input QLineEdit styles stay untouched.
    return QStringLiteral(R"QSS(
QMainWindow#pythonWorkspace QToolBar#workspaceToolbar {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                      stop:0 #FFFDF7, stop:1 #FEF9EC);
    border: none;
    border-bottom: 1px solid #FDE68A;
    spacing: 3px;
    padding: 2px 6px;
}
QMainWindow#pythonWorkspace QToolBar#workspaceToolbar QToolButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px 6px;
    color: #334155;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QToolBar#workspaceToolbar QToolButton:hover {
    background-color: #FEF3C7;
    border-color: #FCD34D;
    color: #92400E;
}
QMainWindow#pythonWorkspace QToolBar#workspaceToolbar QToolButton:checked {
    background-color: #FEF3C7;
    border-color: #D97706;
    color: #78350F;
}
QMainWindow#pythonWorkspace QToolBar#workspaceToolbar QToolButton:disabled {
    color: #94A3B8;
}
QMainWindow#pythonWorkspace QPlainTextEdit#codeEditor {
    background-color: #0B1924;
    color: #E2E8F0;
    border: 1px solid #1E293B;
    border-radius: 6px;
    selection-background-color: #B45309;
    selection-color: #FFFFFF;
}
QMainWindow#pythonWorkspace QPlainTextEdit#codeEditor:focus {
    border-color: #D97706;
}
QMainWindow#pythonWorkspace QPlainTextEdit#runOutput {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 4px 6px;
}
QMainWindow#pythonWorkspace QLabel#workspaceConflict {
    background-color: #FFFBEB;
    color: #92400E;
    border: 1px solid #FCD34D;
    border-radius: 6px;
    padding: 6px 8px;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QListWidget#moduleList,
QMainWindow#pythonWorkspace QListWidget#macroList,
QMainWindow#pythonWorkspace QListWidget#bindingList {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    outline: 0;
}
QMainWindow#pythonWorkspace QListWidget#moduleList::item,
QMainWindow#pythonWorkspace QListWidget#macroList::item,
QMainWindow#pythonWorkspace QListWidget#bindingList::item {
    padding: 4px 6px;
    border-radius: 4px;
}
QMainWindow#pythonWorkspace QListWidget#moduleList::item:hover,
QMainWindow#pythonWorkspace QListWidget#macroList::item:hover,
QMainWindow#pythonWorkspace QListWidget#bindingList::item:hover {
    background-color: #FFFBEB;
    color: #0F172A;
}
QMainWindow#pythonWorkspace QListWidget#moduleList::item:selected,
QMainWindow#pythonWorkspace QListWidget#macroList::item:selected,
QMainWindow#pythonWorkspace QListWidget#bindingList::item:selected {
    background-color: #FEF3C7;
    color: #78350F;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QTabWidget#workspaceTabs::pane {
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    background-color: #FFFFFF;
}
QMainWindow#pythonWorkspace QTabWidget#workspaceTabs > QTabBar::tab {
    background-color: #F1F5F9;
    color: #475569;
    font-weight: 600;
    padding: 3px 10px;
    margin-right: 3px;
    border: 1px solid #E2E8F0;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}
QMainWindow#pythonWorkspace QTabWidget#workspaceTabs > QTabBar::tab:hover {
    background-color: #FFFBEB;
    color: #92400E;
}
QMainWindow#pythonWorkspace QTabWidget#workspaceTabs > QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #0A3644;
    border-top: 2px solid #D97706;
}
QMainWindow#pythonWorkspace QPushButton#newModuleButton {
    background-color: #FFFBEB;
    color: #92400E;
    border: 1px solid #FCD34D;
    border-radius: 5px;
    padding: 2px 8px;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QPushButton#newModuleButton:hover {
    background-color: #FEF3C7;
    border-color: #D97706;
}
QMainWindow#pythonWorkspace QPushButton#newModuleButton:disabled {
    background-color: #F8FAFC;
    border-color: #E2E8F0;
    color: #94A3B8;
}
QMainWindow#pythonWorkspace QPushButton#runButton {
    background-color: #D97706;
    color: #FFFFFF;
    border: 1px solid #B45309;
    border-radius: 5px;
    padding: 3px 11px;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QPushButton#runButton:hover {
    background-color: #B45309;
}
QMainWindow#pythonWorkspace QPushButton#runButton:disabled {
    background-color: #FDE68A;
    border-color: #FDE68A;
    color: #92400E;
}
QMainWindow#pythonWorkspace QPushButton#cancelRunButton {
    background-color: #FFF1F2;
    color: #9F1239;
    border: 1px solid #FECDD3;
    border-radius: 5px;
    padding: 3px 10px;
    font-weight: 600;
}
QMainWindow#pythonWorkspace QPushButton#cancelRunButton:hover {
    background-color: #FFE4E6;
    border-color: #FB7185;
}
QMainWindow#pythonWorkspace QPushButton#cancelRunButton:disabled {
    background-color: #F8FAFC;
    border-color: #E2E8F0;
    color: #94A3B8;
}
QMainWindow#pythonWorkspace QStatusBar {
    background-color: #FFFFFF;
    border-top: 1px solid #E2E8F0;
}
)QSS");
}
}

PythonWorkspace::PythonWorkspace(RestClient *client,QWidget *owner):QMainWindow(owner,Qt::Window),m_client(client) {
    UiIcons::ensureResources();
    setObjectName("pythonWorkspace");setWindowTitle(tr("Python workspace"));setAccessibleName(tr("Python workspace"));
    UiTheme::apply(this);
    setStyleSheet(styleSheet()+pythonWorkspaceStyleSheet());

    auto *toolbar=addToolBar(tr("Workspace"));toolbar->setObjectName("workspaceToolbar");toolbar->setMovable(false);
    toolbar->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);toolbar->setIconSize(QSize(16,16));
    m_save=toolbar->addAction(UiIcons::icon(QStringLiteral("save")),tr("Save"));m_save->setObjectName("saveModuleAction");m_save->setShortcut(QKeySequence::Save);m_save->setShortcutContext(Qt::WindowShortcut);
    connect(m_save,&QAction::triggered,this,&PythonWorkspace::save);
    m_reviewApprove=toolbar->addAction(UiIcons::icon(QStringLiteral("approve")),tr("Review && approve"));m_reviewApprove->setObjectName("reviewApproveAction");
    connect(m_reviewApprove,&QAction::triggered,this,&PythonWorkspace::reviewApprove);
    toolbar->addSeparator();
    m_showMacro=toolbar->addAction(UiIcons::icon(QStringLiteral("rules")),tr("Declaration"));m_showMacro->setObjectName("showMacroAction");m_showMacro->setCheckable(true);m_showMacro->setChecked(true);
    m_showMacro->setToolTip(tr("Show the selected macro's declaration"));
    m_showNames=toolbar->addAction(UiIcons::icon(QStringLiteral("names")),tr("Names"));m_showNames->setObjectName("showNamesAction");m_showNames->setCheckable(true);
    m_showNames->setToolTip(tr("Show the workbook's names"));
    toolbar->addSeparator();
    m_pick=toolbar->addAction(UiIcons::icon(QStringLiteral("pick")),tr("Pick from sheet"));m_pick->setObjectName("pickFromSheetAction");m_pick->setCheckable(true);
    auto *sideGroup=new QActionGroup(this);sideGroup->setExclusionPolicy(QActionGroup::ExclusionPolicy::ExclusiveOptional);sideGroup->addAction(m_showMacro);sideGroup->addAction(m_showNames);
    m_find=new QAction(UiIcons::icon(QStringLiteral("search")),tr("Find…"),this);m_find->setObjectName("findAction");m_find->setShortcut(QKeySequence::Find);m_find->setShortcutContext(Qt::WindowShortcut);addAction(m_find);

    auto *vertical=new QSplitter(Qt::Vertical);vertical->setObjectName("workspaceVerticalSplitter");setCentralWidget(vertical);
    auto *splitter=new QSplitter(Qt::Horizontal);splitter->setObjectName("workspaceSplitter");vertical->addWidget(splitter);

    auto *modulesColumn=new QWidget;auto *modulesLayout=new QVBoxLayout(modulesColumn);modulesLayout->setContentsMargins(4,2,4,2);modulesLayout->setSpacing(3);
    modulesLayout->addWidget(new QLabel(tr("Modules")));
    m_modules=new QListWidget;m_modules->setObjectName("moduleList");m_modules->setAccessibleName(tr("Workbook modules"));m_modules->setMinimumHeight(48);modulesLayout->addWidget(m_modules,1);
    m_emptyHint=new QLabel(tr("This workbook has no Python modules yet. Create one to write macros."));m_emptyHint->setObjectName("moduleEmptyHint");m_emptyHint->setWordWrap(true);modulesLayout->addWidget(m_emptyHint);
    m_newModule=new QPushButton(UiIcons::icon(QStringLiteral("python")),tr("New module…"));m_newModule->setObjectName("newModuleButton");m_newModule->setIconSize(QSize(15,15));modulesLayout->addWidget(m_newModule);
    m_renameModule=new QPushButton(tr("Rename module…"));m_renameModule->setObjectName("renameModuleButton");modulesLayout->addWidget(m_renameModule);
    m_deleteModule=new QPushButton(UiIcons::icon(QStringLiteral("clear")),tr("Delete module…"));m_deleteModule->setObjectName("deleteModuleButton");m_deleteModule->setIconSize(QSize(14,14));modulesLayout->addWidget(m_deleteModule);
    m_discard=new QPushButton(tr("Discard draft…"));m_discard->setObjectName("discardDraftButton");modulesLayout->addWidget(m_discard);
    splitter->addWidget(modulesColumn);

    auto *editorColumn=new QWidget;auto *editorLayout=new QVBoxLayout(editorColumn);editorLayout->setContentsMargins(0,2,0,2);editorLayout->setSpacing(3);
    m_findBar=new QWidget;m_findBar->setObjectName("findBar");auto *findLayout=new QHBoxLayout(m_findBar);findLayout->setContentsMargins(0,0,0,0);
    findLayout->addWidget(new QLabel(tr("Find")));
    m_findField=new QLineEdit;m_findField->setObjectName("findField");m_findField->setAccessibleName(tr("Find in module"));m_findField->setPlaceholderText(tr("Return finds the next match"));findLayout->addWidget(m_findField,1);
    auto *closeFind=new QPushButton(tr("Close"));closeFind->setObjectName("closeFindButton");findLayout->addWidget(closeFind);
    m_findBar->hide();editorLayout->addWidget(m_findBar);
    // Persistent until the conflict is resolved or another module is selected;
    // ordinary messages never clear it.
    m_conflict=new QLabel;m_conflict->setObjectName("workspaceConflict");m_conflict->setAccessibleName(tr("Conflict with stored code"));m_conflict->setWordWrap(true);
    m_conflict->hide();editorLayout->addWidget(m_conflict);
    m_editor=new CodeEditor;m_editor->setObjectName("codeEditor");m_editor->setAccessibleName(tr("Module source"));m_editor->setMinimumHeight(60);
    {
        QPalette editorPal=m_editor->palette();
        editorPal.setColor(QPalette::Base,QColor(0x0B,0x19,0x24));
        editorPal.setColor(QPalette::Text,QColor(0xE2,0xE8,0xF0));
        editorPal.setColor(QPalette::AlternateBase,QColor(0x11,0x22,0x30));
        editorPal.setColor(QPalette::PlaceholderText,QColor(0x64,0x74,0x8B));
        editorPal.setColor(QPalette::Highlight,QColor(0xB4,0x53,0x09));
        editorPal.setColor(QPalette::HighlightedText,QColor(0xFF,0xFF,0xFF));
        m_editor->setPalette(editorPal);
    }
    editorLayout->addWidget(m_editor,1);
    new DarkPythonHighlighter(m_editor->document());
    splitter->addWidget(editorColumn);

    m_side=new QStackedWidget;m_side->setObjectName("sidePanel");
    auto *macroPage=m_macroPage=new QWidget;macroPage->setObjectName("macroPage");auto *macroLayout=new QVBoxLayout(macroPage);macroLayout->setContentsMargins(4,2,4,2);macroLayout->setSpacing(3);
    macroLayout->addWidget(new QLabel(tr("Macros")));
    m_macros=new QListWidget;m_macros->setObjectName("macroList");m_macros->setAccessibleName(tr("Declared macros"));m_macros->setMinimumHeight(40);m_macros->setMaximumHeight(140);macroLayout->addWidget(m_macros);
    auto *macroButtons=new QHBoxLayout;macroLayout->addLayout(macroButtons);
    m_addMacro=new QPushButton(tr("Add declaration…"));m_addMacro->setObjectName("addMacroButton");macroButtons->addWidget(m_addMacro);
    m_removeMacro=new QPushButton(tr("Remove declaration"));m_removeMacro->setObjectName("removeMacroButton");macroButtons->addWidget(m_removeMacro);
    m_panel=new MacroDeclarationPanel;macroLayout->addWidget(m_panel,1);
    m_side->addWidget(macroPage);
    m_namesPage=new QWidget;m_namesPage->setObjectName("namesPage");auto *namesLayout=new QVBoxLayout(m_namesPage);namesLayout->setContentsMargins(4,2,4,2);namesLayout->setSpacing(3);
    namesLayout->addWidget(new QLabel(tr("Names (double-click to insert)")));
    m_names=new NamesPanel;namesLayout->addWidget(m_names,1);
    m_side->addWidget(m_namesPage);splitter->addWidget(m_side);
    splitter->setStretchFactor(0,1);splitter->setStretchFactor(1,4);splitter->setStretchFactor(2,2);

    // Run, Output and Events share the bottom of the window.
    m_tabs=new QTabWidget;m_tabs->setObjectName("workspaceTabs");vertical->addWidget(m_tabs);
    vertical->setStretchFactor(0,3);vertical->setStretchFactor(1,1);
    auto *runTab=new QWidget;runTab->setObjectName("runTab");auto *runLayout=new QVBoxLayout(runTab);runLayout->setContentsMargins(6,4,6,4);runLayout->setSpacing(4);
    auto *macroRow=new QHBoxLayout;runLayout->addLayout(macroRow);
    auto *macroLabel=new QLabel(tr("Macro"));macroRow->addWidget(macroLabel);
    m_macroSelect=new QComboBox;m_macroSelect->setObjectName("macroSelect");m_macroSelect->setAccessibleName(tr("Macro to run"));macroLabel->setBuddy(m_macroSelect);
    m_macroSelect->setSizeAdjustPolicy(QComboBox::AdjustToContents);macroRow->addWidget(m_macroSelect);macroRow->addStretch(1);
    m_argumentsBox=new QWidget;m_argumentsBox->setObjectName("runArguments");m_argumentsLayout=new QFormLayout(m_argumentsBox);m_argumentsLayout->setContentsMargins(0,0,0,0);
    runLayout->addWidget(m_argumentsBox);
    auto *runButtons=new QHBoxLayout;runButtons->setSpacing(6);runLayout->addLayout(runButtons);
    m_run=new QPushButton(UiIcons::icon(QStringLiteral("run_macro")),tr("Run"));m_run->setObjectName("runButton");m_run->setIconSize(QSize(16,16));runButtons->addWidget(m_run);
    m_cancelRun=new QPushButton(UiIcons::icon(QStringLiteral("stop")),tr("Cancel run"));m_cancelRun->setObjectName("cancelRunButton");m_cancelRun->setIconSize(QSize(15,15));m_cancelRun->setToolTip(tr("Ask the service to stop this run. Nothing is stored unless it already finished."));
    runButtons->addWidget(m_cancelRun);runButtons->addStretch(1);runLayout->addStretch(1);
    m_tabs->addTab(runTab,UiIcons::icon(QStringLiteral("run_macro")),tr("Run"));
    m_outputTab=new QWidget;m_outputTab->setObjectName("outputTab");auto *outputLayout=new QVBoxLayout(m_outputTab);outputLayout->setContentsMargins(6,4,6,4);
    // Plain text only: everything here comes from the service or workbook code.
    m_output=new QPlainTextEdit;m_output->setObjectName("runOutput");m_output->setAccessibleName(tr("Run outcome, log and traceback"));m_output->setReadOnly(true);
    m_output->setTextInteractionFlags(Qt::TextSelectableByMouse|Qt::TextSelectableByKeyboard);m_output->setLineWrapMode(QPlainTextEdit::NoWrap);
    m_output->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));
    m_output->setToolTip(tr("Double-click or press Return on a traceback line in a workbook module to show it in the editor."));
    m_output->installEventFilter(this);m_output->viewport()->installEventFilter(this);outputLayout->addWidget(m_output);
    m_tabs->addTab(m_outputTab,UiIcons::icon(QStringLiteral("jobs")),tr("Output"));
    // Rules: a stored top-level function bound to edits in a scope. Rows and
    // choices show workbook text, so they are plain text only.
    auto *eventsTab=new QWidget;eventsTab->setObjectName("eventsTab");auto *eventsLayout=new QVBoxLayout(eventsTab);eventsLayout->setContentsMargins(6,4,6,4);eventsLayout->setSpacing(4);
    m_bindings=new QListWidget;m_bindings->setObjectName("bindingList");m_bindings->setAccessibleName(tr("Rules bound to edits"));m_bindings->setMinimumHeight(36);eventsLayout->addWidget(m_bindings,1);
    auto *bindingRow=new QHBoxLayout;bindingRow->setSpacing(6);eventsLayout->addLayout(bindingRow);
    m_bindingEvent=new QComboBox;m_bindingEvent->setObjectName("bindingEvent");m_bindingEvent->setAccessibleName(tr("Event"));
    m_bindingEvent->addItem(tr("cells change"),QStringLiteral("cell_change"));m_bindingEvent->addItem(tr("table records change"),QStringLiteral("table_change"));bindingRow->addWidget(m_bindingEvent);
    auto *inLabel=new QLabel(tr("in"));bindingRow->addWidget(inLabel);
    m_bindingScope=new QLineEdit;m_bindingScope->setObjectName("bindingScope");m_bindingScope->setAccessibleName(tr("Scope"));inLabel->setBuddy(m_bindingScope);bindingRow->addWidget(m_bindingScope,1);
    m_scopePick=new QPushButton(UiIcons::icon(QStringLiteral("pick")),tr("Pick"));m_scopePick->setObjectName("bindingScopePickButton");m_scopePick->setIconSize(QSize(14,14));m_scopePick->setCheckable(true);m_scopePick->setAccessibleName(tr("Pick the scope from the sheet"));bindingRow->addWidget(m_scopePick);
    auto *callsLabel=new QLabel(tr("calls"));bindingRow->addWidget(callsLabel);
    m_bindingFunction=new QComboBox;m_bindingFunction->setObjectName("bindingFunction");m_bindingFunction->setAccessibleName(tr("Function to call"));callsLabel->setBuddy(m_bindingFunction);
    m_bindingFunction->setSizeAdjustPolicy(QComboBox::AdjustToContents);bindingRow->addWidget(m_bindingFunction);
    m_bindingRequired=new QCheckBox(tr("Required"));m_bindingRequired->setObjectName("bindingRequired");m_bindingRequired->setChecked(true);
    m_bindingRequired->setToolTip(tr("A required rule blocks edits in its scope while its code is not approved or cannot be loaded; an optional one is skipped with a notice."));bindingRow->addWidget(m_bindingRequired);
    m_addBinding=new QPushButton(UiIcons::icon(QStringLiteral("rules")),tr("Add rule"));m_addBinding->setObjectName("addBindingButton");m_addBinding->setIconSize(QSize(14,14));bindingRow->addWidget(m_addBinding);
    m_removeBinding=new QPushButton(UiIcons::icon(QStringLiteral("clear")),tr("Remove rule"));m_removeBinding->setObjectName("removeBindingButton");m_removeBinding->setIconSize(QSize(14,14));bindingRow->addWidget(m_removeBinding);
    plainLabels(*eventsTab);
    m_tabs->addTab(eventsTab,UiIcons::icon(QStringLiteral("rules")),tr("Events"));
    macroLabel->setTextFormat(Qt::PlainText);

    m_status=new QLabel;m_status->setObjectName("workspaceStatus");m_status->setAccessibleName(tr("Draft or saved state"));
    m_approval=new QLabel;m_approval->setObjectName("workspaceApproval");m_approval->setAccessibleName(tr("Approval state"));
    m_message=new QLabel;m_message->setObjectName("workspaceMessage");m_message->setAccessibleName(tr("Workspace messages"));m_message->setWordWrap(true);
    m_message->setTextInteractionFlags(Qt::TextSelectableByMouse);
    for(auto *label:{m_emptyHint,m_conflict,m_status,m_approval,m_message})label->setTextFormat(Qt::PlainText);
    statusBar()->addWidget(m_status);statusBar()->addWidget(m_message,1);statusBar()->addPermanentWidget(m_approval);

    auto showSide=[this]{
        const bool names=m_showNames->isChecked();m_side->setVisible(names || m_showMacro->isChecked());
        m_side->setCurrentWidget(names?m_namesPage:m_macroPage);};
    connect(m_showMacro,&QAction::toggled,this,showSide);connect(m_showNames,&QAction::toggled,this,showSide);
    connect(m_names,&NamesPanel::insertRequested,this,[this](const QString &name){
        // Inserting is an ordinary edit: it needs an editable module and makes a draft.
        if(m_editor->isReadOnly()){showMessage(tr("Names are inserted only into an editable module. %1").arg(blockedReason()));return;}
        m_editor->insertAtCursor(QStringLiteral("\"%1\"").arg(name));m_editor->setFocus();});
    // Picking stays armed for several picks until Escape, a second press, or the
    // owning window ends it.
    m_pickEscape=new QShortcut(QKeySequence(Qt::Key_Escape),this,nullptr,nullptr,Qt::WindowShortcut);m_pickEscape->setEnabled(false);
    connect(m_pickEscape,&QShortcut::activated,this,[this]{if(m_scopePicking)emit scopePickRequested(false);else emit pickFromSheetRequested(false);});
    connect(m_pick,&QAction::triggered,this,[this](bool on){
        // Only one pick is armed at a time; ending the scope pick first leaves this one alone.
        if(on && m_scopePicking)emit scopePickRequested(false);
        if(on){m_pickModule=m_current;showMessage(tr("Click a cell or drag a range in the workbook window to insert its reference. Esc or Pick from sheet again ends picking."));}
        emit pickFromSheetRequested(on);
        m_pickEscape->setEnabled(m_pick->isChecked());});
    connect(m_find,&QAction::triggered,this,[this]{m_findBar->show();m_findField->setFocus();m_findField->selectAll();});
    connect(m_findField,&QLineEdit::returnPressed,this,&PythonWorkspace::findNext);
    connect(closeFind,&QPushButton::clicked,this,[this]{m_findBar->hide();m_editor->setFocus();});
    auto *escape=new QShortcut(QKeySequence(Qt::Key_Escape),m_findField,nullptr,nullptr,Qt::WidgetShortcut);
    connect(escape,&QShortcut::activated,this,[this]{m_findBar->hide();m_editor->setFocus();});
    connect(m_modules,&QListWidget::currentItemChanged,this,[this](QListWidgetItem *item){
        if(m_loading || !item)return;m_current=item->data(Qt::UserRole).toString();m_currentMacro=-1;loadCurrent();});
    connect(m_editor,&QPlainTextEdit::textChanged,this,[this]{
        if(m_loading || m_current.isEmpty())return;m_editor->clearMarks();updateDraft(m_editor->toPlainText(),effective(m_current).macros);});
    connect(m_macros,&QListWidget::currentRowChanged,this,[this](int row){if(m_loading)return;m_currentMacro=row;loadMacros();});
    connect(m_panel,&MacroDeclarationPanel::changed,this,[this]{
        if(m_loading || m_current.isEmpty())return;auto macros=effective(m_current).macros;
        if(m_currentMacro<0 || m_currentMacro>=macros.size())return;
        const auto declaration=m_panel->declaration();macros[m_currentMacro]=declaration;
        if(auto *item=m_macros->item(m_currentMacro))item->setText(declaration["name"].toString());
        updateDraft(m_editor->toPlainText(),macros);});
    connect(m_newModule,&QPushButton::clicked,this,&PythonWorkspace::newModule);
    connect(m_renameModule,&QPushButton::clicked,this,&PythonWorkspace::renameModule);
    connect(m_deleteModule,&QPushButton::clicked,this,&PythonWorkspace::deleteModule);
    connect(m_discard,&QPushButton::clicked,this,&PythonWorkspace::discardDraft);
    connect(m_addMacro,&QPushButton::clicked,this,&PythonWorkspace::addMacro);
    connect(m_removeMacro,&QPushButton::clicked,this,&PythonWorkspace::removeMacro);
    connect(m_macroSelect,&QComboBox::currentIndexChanged,this,[this]{loadArguments();updateState();});
    connect(m_run,&QPushButton::clicked,this,&PythonWorkspace::runMacro);
    connect(m_bindings,&QListWidget::currentRowChanged,this,[this]{updateState();});
    connect(m_bindingEvent,&QComboBox::currentIndexChanged,this,[this]{
        const bool table=m_bindingEvent->currentData().toString()==QLatin1String("table_change");
        m_bindingScope->setPlaceholderText(table?tr("Table name"):tr("Name, 'Sheet'!A1:B2 or sheet name"));updateState();});
    m_bindingScope->setPlaceholderText(tr("Name, 'Sheet'!A1:B2 or sheet name"));
    connect(m_bindingFunction,&QComboBox::currentIndexChanged,this,[this]{updateState();});
    connect(m_addBinding,&QPushButton::clicked,this,&PythonWorkspace::addBinding);
    connect(m_removeBinding,&QPushButton::clicked,this,&PythonWorkspace::removeBinding);
    connect(m_scopePick,&QPushButton::clicked,this,[this](bool on){
        if(!on){emit scopePickRequested(false);return;}
        if(m_pick->isChecked())emit pickFromSheetRequested(false);
        m_scopePicking=true;m_scopePick->setChecked(true);m_pickEscape->setEnabled(true);
        showMessage(tr("Click a cell or drag a range in the workbook window to use it as the rule's scope. Esc cancels."));
        emit scopePickRequested(true);});
    connect(m_cancelRun,&QPushButton::clicked,this,[this]{
        if(m_pending!=Pending::Run || m_pendingOperation.isEmpty() || m_runUnknown || m_cancelRequested)return;
        m_cancelRequested=true;m_output->appendPlainText(tr("Cancellation requested. Waiting for the final outcome…"));
        emit cancelRunRequested(m_pendingOperation);updateState();});
    updateState();
}

QString PythonWorkspace::fingerprint() const{return m_catalogReady?m_catalog["fingerprint"].toString():QString();}

void PythonWorkspace::showWorkspace() {
    if(!m_geometryRestored) {
        m_geometryRestored=true;bool restored=false;
        if(!m_viewStatePath.isEmpty()){QSettings settings(m_viewStatePath,QSettings::IniFormat);const auto geometry=settings.value("pythonWorkspace/geometry").toByteArray();restored=!geometry.isEmpty() && restoreGeometry(geometry);}
        if(!restored)resize(1000,680);
    }
    show();raise();activateWindow();
}

void PythonWorkspace::closeEvent(QCloseEvent *event) {
    // Closing the workspace only hides it; drafts stay in memory with the
    // workbook window, which asks about them when it closes.
    if(m_pick->isChecked())emit pickFromSheetRequested(false);
    if(isVisible() && !m_viewStatePath.isEmpty()){QSettings settings(m_viewStatePath,QSettings::IniFormat);settings.setValue("pythonWorkspace/geometry",saveGeometry());settings.sync();}
    event->accept();
}


void PythonWorkspace::bind(const QJsonObject &info) {
    const auto workbook=info["workbook_id"].toString();
    if(!workbook.isEmpty() && !m_workbookId.isEmpty() && workbook!=m_workbookId) {
        // Drafts are never dropped here. They stay listed, marked as belonging
        // to the previous workbook and unsaveable, until the user discards them.
        m_catalog={};m_catalogReady=false;if(!m_drafts.contains(m_current))m_current.clear();
        if(!m_drafts.isEmpty())emit issue(tr("Python drafts from the previously open workbook are kept in the Python workspace. They cannot be saved into this workbook; discard them when you no longer need them."));
    }
    if(!workbook.isEmpty())m_workbookId=workbook;
    // A new handle (reopen or service restart) needs a fresh catalog: approval
    // belongs to the service process, so it is never carried across. An
    // operation still in flight on the old handle is reconciled by the owning
    // window before this point; nothing here may stay waiting for it.
    if(info["id"]!=m_info["id"]) {
        m_catalogReady=false;resetPending();m_staleReviewFingerprint.clear();
        // Output and its frames belong to the previous handle's modules.
        m_output->clear();m_frames.clear();
        if(m_approvalInFlight){++m_approvalGeneration;approvalFailed(tr("Approval was not confirmed by the service. Review the code and try again."));}
    }
    m_info=info;
    if(info.isEmpty()){++m_readGeneration;m_catalogReady=false;m_catalog={};refreshMacroSelect();refreshBindings();updateState();return;}
    readCatalog();updateState();
}

void PythonWorkspace::resetPending() {
    m_pending=Pending::None;m_pendingOperation.clear();m_pendingKey.clear();m_pendingName.clear();m_pendingBase.clear();
    m_runUnknown=false;m_cancelRequested=false;
    m_awaitingAdmission=false;m_reviewChanges=false;m_rebaseFrom.clear();m_rebaseTo.clear();
}

void PythonWorkspace::setLocked(bool locked,bool unknown){m_locked=locked;m_unknown=unknown;updateState();}

void PythonWorkspace::readCatalog() {
    const auto generation=++m_readGeneration;
    m_client->request("/v1/workbooks/"+m_info["id"].toString()+"/code",{{"expected_state",m_info["state"]}},[this,generation](QJsonObject result,QString error){
        if(generation!=m_readGeneration)return;
        if(!error.isEmpty()){m_reviewChanges=false;showMessage(tr("Could not read workbook code: %1. It is read again when the workbook refreshes.").arg(error));return;}
        applyCatalog(result);
    });
}

QJsonObject PythonWorkspace::baseModule(const Draft &draft) const {
    for(const auto &value:m_catalogs.value(draft.baseFingerprint))if(value.toObject()["id"].toString()==draft.moduleId)return value.toObject();
    return {};
}

void PythonWorkspace::applyCatalog(const QJsonObject &catalog) {
    m_catalog=catalog;m_catalogReady=true;const auto current=catalog["fingerprint"].toString();m_catalogs[current]=catalogModules();
    if(!m_staleReviewFingerprint.isEmpty()) {
        // An approval was stopped by a stale read; the refreshed catalog says why.
        showMessage(current!=m_staleReviewFingerprint?changedDuringReview():tr("The workbook changed while the code was being reviewed. Nothing was approved; review it again."));
        m_staleReviewFingerprint.clear();
    }
    if(!m_rebaseTo.isEmpty()) {
        // Our own save moved the fingerprint; other drafts reviewed against the
        // previous catalog are still reviewed against everything but that save.
        if(m_rebaseTo==current)for(auto &draft:m_drafts)if(draft.baseFingerprint==m_rebaseFrom)draft.baseFingerprint=current;
        m_rebaseFrom.clear();m_rebaseTo.clear();
    }
    for(auto it=m_drafts.begin();it!=m_drafts.end();) {
        auto &draft=it.value();
        if(draft.workbookId!=m_workbookId || draft.moduleId.isEmpty()){++it;continue;}
        const auto stored=storedModule(draft.moduleId);
        // A draft that already matches the stored module (for example after a
        // reconciled save) is no longer a draft.
        if(!stored.isEmpty() && draft.name==stored["name"].toString() && draft.source==stored["source"].toString() && draft.macros==stored["macros"].toArray()){it=m_drafts.erase(it);continue;}
        // Its own module changed or was deleted since the draft's base: never
        // rebase silently; Save asks first.
        if(draft.baseFingerprint!=current && (!m_catalogs.contains(draft.baseFingerprint) || baseModule(draft)!=stored))draft.conflict=true;
        ++it;
    }
    if(m_reviewChanges) {
        m_reviewChanges=false;
        if(m_drafts.contains(m_pendingKey)) {
            auto &draft=m_drafts[m_pendingKey];const auto changes=describeChanges(m_catalogs.value(draft.baseFingerprint),catalogModules());
            if(draft.conflict)showMessage(tr("Workbook code changed since this draft began: %1. Save again to compare your draft with the stored module.").arg(changes));
            else {
                draft.baseFingerprint=current;
                showMessage(tr("Workbook code changed since this draft began: %1. This module is unchanged; your draft is kept and Save again stores it.").arg(changes));
            }
        }
        m_pendingKey.clear();
    }
    QSet<QString> referenced{current};for(const auto &draft:std::as_const(m_drafts))referenced.insert(draft.baseFingerprint);
    for(auto it=m_catalogs.begin();it!=m_catalogs.end();)it=referenced.contains(it.key())?std::next(it):m_catalogs.erase(it);
    refreshMacroSelect();
    refreshBindings();
    refreshList();
    emit codeCatalogRead(m_info["id"].toString(),catalog);
}

QString PythonWorkspace::describeChanges(const QJsonArray &before,const QJsonArray &after) const {
    QMap<QString,QJsonObject> old,now;for(const auto &value:before)old[value.toObject()["id"].toString()]=value.toObject();for(const auto &value:after)now[value.toObject()["id"].toString()]=value.toObject();
    QStringList changes;
    for(auto it=now.begin();it!=now.end();++it){if(!old.contains(it.key()))changes.append(tr("%1 added").arg(it.value()["name"].toString()));else if(old[it.key()]!=it.value())changes.append(tr("%1 changed").arg(it.value()["name"].toString()));}
    for(auto it=old.begin();it!=old.end();++it)if(!now.contains(it.key()))changes.append(tr("%1 deleted").arg(it.value()["name"].toString()));
    return changes.isEmpty()?tr("event bindings or other code changed"):changes.join(", ");
}

QJsonObject PythonWorkspace::storedModule(const QString &key) const {
    for(const auto &value:catalogModules())if(value.toObject()["id"].toString()==key)return value.toObject();
    return {};
}

bool PythonWorkspace::foreign(const QString &key) const{return m_drafts.contains(key) && m_drafts[key].workbookId!=m_workbookId;}

PythonWorkspace::Draft PythonWorkspace::effective(const QString &key) const {
    if(m_drafts.contains(key))return m_drafts[key];
    const auto stored=storedModule(key);
    return {stored["id"].toString(),stored["name"].toString(),stored["source"].toString(),stored["macros"].toArray(),fingerprint(),m_workbookId};
}

void PythonWorkspace::refreshList() {
    {
        QScopedValueRollback<bool> loading(m_loading,true);
        m_modules->clear();QSet<QString> listed;
        const QIcon moduleIcon=UiIcons::icon(QStringLiteral("python"));
        auto add=[this,&listed,&moduleIcon](const QString &key,const QString &name,const QString &tip){
            const bool draft=m_drafts.contains(key);QString text=draft?name+QStringLiteral(" •"):name;
            if(foreign(key))text+=tr(" (previous workbook)");
            auto *item=new QListWidgetItem(moduleIcon,text);
            item->setData(Qt::UserRole,key);item->setToolTip(draft?tip+"\n"+draftStatus():tip);m_modules->addItem(item);listed.insert(key);};
        for(const auto &value:catalogModules()){const auto module=value.toObject();add(module["id"].toString(),module["name"].toString(),tr("Stored module"));}
        for(auto it=m_drafts.begin();it!=m_drafts.end();++it)if(!listed.contains(it.key()))
            add(it.key(),it.value().name,foreign(it.key())?tr("Draft from the previously open workbook; it cannot be saved here"):
                it.key().startsWith(kNewPrefix)?tr("New module, not yet stored"):tr("No longer stored in the workbook"));
        if(!listed.contains(m_current)){m_current=m_modules->count()?m_modules->item(0)->data(Qt::UserRole).toString():QString();m_currentMacro=-1;}
        for(int row=0;row<m_modules->count();++row)if(m_modules->item(row)->data(Qt::UserRole).toString()==m_current)m_modules->setCurrentRow(row);
    }
    loadCurrent();
}

void PythonWorkspace::loadCurrent() {
    {
        QScopedValueRollback<bool> loading(m_loading,true);
        const auto module=effective(m_current);
        if(m_editor->toPlainText()!=module.source){m_editor->clearMarks();m_editor->setPlainText(module.source);}
        m_macros->clear();for(const auto &value:module.macros)m_macros->addItem(value.toObject()["name"].toString());
        if(m_currentMacro>=module.macros.size())m_currentMacro=int(module.macros.size())-1;
        if(m_currentMacro<0 && !module.macros.isEmpty())m_currentMacro=0;
        m_macros->setCurrentRow(m_currentMacro);
    }
    loadMacros();
}

void PythonWorkspace::loadMacros() {
    {
        QScopedValueRollback<bool> loading(m_loading,true);
        const auto macros=effective(m_current).macros;
        m_panel->setDeclaration(m_currentMacro>=0 && m_currentMacro<macros.size()?macros[m_currentMacro].toObject():QJsonObject{});
    }
    updateState();
}

bool PythonWorkspace::editable() const {
    return !m_info.isEmpty() && !m_info["readonly"].toBool() && !m_locked && m_catalogReady && m_pending==Pending::None && !m_awaitingAdmission;
}

QString PythonWorkspace::blockedReason() const {
    if(m_info["readonly"].toBool())return tr("Read-only workbook: reopen it for editing to change code.");
    if(foreign(m_current))return tr("This draft belongs to the previously open workbook and cannot be saved here. Discard it when you no longer need it.");
    if(m_info.isEmpty())return tr("Open a workbook first.");
    if(m_pending!=Pending::None || m_awaitingAdmission)return tr("Waiting for the workbook to confirm the last change…");
    if(editable() && m_current.isEmpty())return tr("Create or select a module first.");
    return tr("Wait for the current operation to finish.");
}

void PythonWorkspace::updateState() {
    const bool readonly=m_info["readonly"].toBool(),other=foreign(m_current),canEdit=editable() && !other,selected=!m_current.isEmpty(),draft=m_drafts.contains(m_current);
    const bool stored=!storedModule(m_current).isEmpty() && !other;
    const QString readOnlyReason=tr("Read-only workbook: reopen it for editing to change code.");
    const QString waitReason=m_info.isEmpty()?tr("Open a workbook first."):m_pending!=Pending::None || m_awaitingAdmission?tr("Waiting for the workbook to confirm the last change…"):tr("Wait for the current operation to finish.");
    const QString reason=blockedReason();
    m_editor->setReadOnly(!canEdit || !selected);
    m_save->setEnabled(canEdit && draft);
    m_save->setToolTip(!canEdit?reason:!draft?tr("No unsaved changes in this module."):tr("Save this module to the workbook"));
    m_newModule->setEnabled(editable() && m_modules->count()<16);
    m_newModule->setToolTip(!editable()?(readonly?readOnlyReason:waitReason):m_modules->count()>=16?tr("A workbook holds at most 16 modules."):tr("Create a module draft"));
    m_renameModule->setEnabled(canEdit && stored && !draft);
    m_renameModule->setToolTip(!canEdit?reason:!stored?tr("Save the new module before renaming it."):draft?tr("Save or discard this module's draft before renaming it."):tr("Rename this module in the workbook"));
    m_deleteModule->setEnabled(canEdit && stored);
    m_deleteModule->setToolTip(!canEdit?reason:!stored?tr("This module is not stored; use Discard draft instead."):tr("Delete this module from the workbook"));
    m_discard->setEnabled(draft && m_pending==Pending::None && !m_awaitingAdmission);
    m_addMacro->setEnabled(canEdit && selected);m_addMacro->setToolTip(!canEdit?reason:QString());
    m_removeMacro->setEnabled(canEdit && selected && m_currentMacro>=0);
    m_panel->setEnabled(canEdit && selected && m_currentMacro>=0);
    m_pick->setEnabled(canEdit && selected);
    m_pick->setToolTip(!canEdit || !selected?reason:tr("Click a cell or drag a range in the workbook window to insert its reference at the cursor. Addresses in code are not updated when rows, columns or sheets change; names keep code stable."));
    if(m_pick->isChecked() && !pickStillValid())emit pickFromSheetRequested(false);
    if(m_scopePicking && !scopePickStillValid())emit scopePickRequested(false);
    const auto ruleReason=bindingBlockedReason();
    const bool canAdd=ruleReason.isEmpty() && m_namesReady && m_bindingFunction->currentIndex()>=0 && m_bindings->count()<16;
    m_addBinding->setEnabled(canAdd);
    m_addBinding->setToolTip(!ruleReason.isEmpty()?ruleReason:!m_namesReady?tr("Names are being read. Try again in a moment."):m_bindingFunction->count()==0?tr("Save a module with a top-level function first."):m_bindings->count()>=16?tr("A workbook holds at most 16 rules."):tr("Bind the chosen function to edits in this scope"));
    m_removeBinding->setEnabled(ruleReason.isEmpty() && m_bindings->currentRow()>=0);
    m_removeBinding->setToolTip(!ruleReason.isEmpty()?ruleReason:m_bindings->currentRow()<0?tr("Choose the rule to remove."):tr("Remove the chosen rule from the workbook"));
    const bool cells=m_bindingEvent->currentData().toString()==QLatin1String("cell_change");
    m_scopePick->setEnabled(m_scopePicking || (ruleReason.isEmpty() && cells));
    m_scopePick->setToolTip(!ruleReason.isEmpty()?ruleReason:!cells?tr("Table rules are scoped by table name."):tr("Click a cell or drag a range in the workbook window to use it as the scope"));
    m_emptyHint->setVisible(m_modules->count()==0);
    const bool conflict=draft && m_drafts[m_current].conflict;
    m_conflict->setVisible(conflict);
    if(conflict)m_conflict->setText(storedModule(m_current).isEmpty()
        ?tr("%1 was deleted from the workbook since your draft began. Save asks whether to keep your draft or discard it.").arg(m_drafts[m_current].name)
        :tr("%1 changed in the workbook since your draft began. Save shows both versions before anything is replaced.").arg(m_drafts[m_current].name));
    m_status->setText(readonly?tr("Read-only workbook"):!selected?QString():draft?draftStatus():tr("Saved in workbook"));
    setPillTone(m_status,(readonly || draft)?QStringLiteral("warning"):selected?QStringLiteral("ok"):QString());
    const bool approved=m_catalogReady && m_catalog.value("approved").toBool();
    m_approval->setText(approved?tr("Approved for this session"):tr("Not approved to run"));
    setPillTone(m_approval,approved?QStringLiteral("ok"):QStringLiteral("warning"));
    const auto approvalReason=approvalBlockedReason();
    m_reviewApprove->setEnabled(approvalReason.isEmpty());
    m_reviewApprove->setToolTip(!approvalReason.isEmpty()?approvalReason:tr("Review the stored code and approve it to run in this session"));
    updateRunState();
}

bool PythonWorkspace::hasWorkbookDrafts() const {
    for(const auto &draft:m_drafts)if(draft.workbookId==m_workbookId)return true;
    return false;
}

QString PythonWorkspace::approvalBlockedReason() const {
    if(m_info.isEmpty())return tr("Open a workbook first.");
    if(m_approvalInFlight)return tr("Waiting for the service to confirm approval…");
    if(m_locked || m_pending!=Pending::None || m_awaitingAdmission)return tr("Wait for the current operation to finish.");
    if(!m_catalogReady)return tr("Reading the workbook's code…");
    if(catalogModules().isEmpty())return tr("This workbook has no stored Python modules to review.");
    if(hasWorkbookDrafts())return tr("Save or discard your drafts before approving.");
    return {};
}

void PythonWorkspace::serviceStopped() {
    // Approval belonged to the stopped process; the next bind reads the
    // catalog from the new one.
    ++m_readGeneration;m_catalogReady=false;m_staleReviewFingerprint.clear();
    if(m_approvalInFlight){++m_approvalGeneration;approvalFailed(tr("Approval was not confirmed by the service. Review the code and try again."));}
    updateState();
}

// The dialog shows one catalog snapshot, and only that snapshot's key can be
// sent: never a key from a catalog read later.
void PythonWorkspace::reviewApprove() {
    if(!approvalBlockedReason().isEmpty())return;
    const auto shown=m_catalog;const auto workbook=m_workbookId;
    const bool owned=m_ownsService && m_ownsService();
    std::optional<QJsonObject> last;if(m_approvedCatalogs.contains(workbook))last=m_approvedCatalogs[workbook];
    CodeApprovalDialog dialog(QFileInfo(m_info["path"].toString()).fileName(),shown,last,owned,this);
    if(dialog.exec()!=QDialog::Accepted || !owned || shown["approved"].toBool())return;
    if(m_workbookId!=workbook || shown["activation_key"].toString()!=workbook+":"+shown["fingerprint"].toString()){showMessage(changedDuringReview());readCatalog();return;}
    confirmAndGrant(shown);
}

void PythonWorkspace::confirmAndGrant(const QJsonObject &shown) {
    const auto generation=++m_approvalGeneration;const auto workbook=m_workbookId;
    m_approvalInFlight=true;showMessage(tr("Checking that the stored code is unchanged…"));updateState();
    m_client->request("/v1/workbooks/"+m_info["id"].toString()+"/code",{{"expected_state",m_info["state"]}},[this,shown,generation,workbook](QJsonObject result,QString error){
        if(generation!=m_approvalGeneration)return;
        if(!error.isEmpty()) {
            m_approvalInFlight=false;updateState();
            // The workbook changed outside this window: refresh, and the new
            // catalog tells whether the reviewed code is still stored.
            if(result["code"]=="STALE_STATE"){m_staleReviewFingerprint=shown["fingerprint"].toString();showMessage(tr("The workbook changed while the code was being reviewed…"));emit refreshRequested();return;}
            approvalFailed(tr("Could not confirm the stored code: %1. Nothing was approved.").arg(error));return;
        }
        if(m_workbookId!=workbook || result["fingerprint"]!=shown["fingerprint"] || result["activation_key"]!=shown["activation_key"]) {
            m_approvalInFlight=false;showMessage(changedDuringReview());readCatalog();updateState();return;
        }
        if(!m_grant || !m_grant(shown["activation_key"].toString())){approvalFailed(tr("Approval could not be sent to the local service. Nothing was approved."));return;}
        showMessage(tr("Waiting for the service to confirm approval…"));
        pollApproval(shown,generation,QDeadlineTimer(3000),{});
    });
}

void PythonWorkspace::pollApproval(const QJsonObject &shown,quint64 generation,QDeadlineTimer deadline,QString refreshedFor) {
    const auto state=m_info["state"].toString();
    m_client->request("/v1/workbooks/"+m_info["id"].toString()+"/code",{{"expected_state",state}},[this,shown,generation,deadline,state,refreshedFor](QJsonObject result,QString error) mutable {
        if(generation!=m_approvalGeneration)return;
        if(error.isEmpty() && result["fingerprint"]==shown["fingerprint"] && result["approved"].toBool()) {
            m_approvalInFlight=false;m_approvedCatalogs[m_workbookId]=shown;
            ++m_readGeneration;applyCatalog(result);showMessage(tr("Approved this code for this session."));return;
        }
        if(error.isEmpty() && result["fingerprint"]!=shown["fingerprint"]){m_approvalInFlight=false;showMessage(changedDuringReview());++m_readGeneration;applyCatalog(result);return;}
        // An unrelated change moved the workbook on: refresh once for that
        // state and keep polling with the refreshed state in the same budget.
        if(result["code"]=="STALE_STATE" && refreshedFor!=state){refreshedFor=state;emit refreshRequested();}
        if(deadline.hasExpired()){approvalFailed(tr("Approval was not confirmed by the service. Review the code and try again."));return;}
        QTimer::singleShot(150,this,[this,shown,generation,deadline,refreshedFor]{if(generation==m_approvalGeneration)pollApproval(shown,generation,deadline,refreshedFor);});
    });
}

void PythonWorkspace::approvalFailed(const QString &text) {
    m_approvalInFlight=false;showMessage(text);emit issue(text);updateState();
}

void PythonWorkspace::showMessage(const QString &text){m_message->setText(text);}

void PythonWorkspace::insertPickedReference(const QString &reference) {
    // A Python string literal; the reference never contains a newline.
    m_editor->insertAtCursor(QStringLiteral("\"%1\"").arg(QString(reference).replace("\\","\\\\").replace("\"","\\\"")));
}

bool PythonWorkspace::pickStillValid() const {
    return m_pick->isChecked() && !m_editor->isReadOnly() && !m_current.isEmpty() && m_current==m_pickModule;
}

void PythonWorkspace::pickFinished(const QString &problem) {
    if(m_scopePicking) {
        m_scopePicking=false;m_scopePick->setChecked(false);m_pickEscape->setEnabled(false);
        showMessage(problem.isEmpty()?QString():tr("Picking could not start: %1").arg(problem));
        return;
    }
    m_pick->setChecked(false);m_pickEscape->setEnabled(false);m_pickModule.clear();
    showMessage(problem.isEmpty()?QString():tr("Picking could not start: %1").arg(problem));
}

// The picked text is the scope itself: a name or a quoted, qualified address.
void PythonWorkspace::insertPickedScope(const QString &reference){m_bindingScope->setText(reference);m_bindingScope->setFocus();}

bool PythonWorkspace::scopePickStillValid() const{return m_scopePicking && bindingBlockedReason().isEmpty();}

void PythonWorkspace::updateDraft(const QString &source,const QJsonArray &macros) {
    m_discardConfirmed=false;
    const auto stored=storedModule(m_current);
    Draft draft=m_drafts.contains(m_current)?m_drafts[m_current]:Draft{stored["id"].toString(),stored["name"].toString(),{},{},fingerprint(),m_workbookId};
    draft.source=source;draft.macros=macros;
    const bool unchanged=!stored.isEmpty() && !draft.conflict && draft.workbookId==m_workbookId && draft.name==stored["name"].toString() && source==stored["source"].toString() && macros==stored["macros"].toArray();
    if(unchanged)m_drafts.remove(m_current);else m_drafts[m_current]=draft;
    for(int row=0;row<m_modules->count();++row) {
        auto *item=m_modules->item(row);if(item->data(Qt::UserRole).toString()!=m_current)continue;
        item->setText(unchanged?draft.name:draft.name+QStringLiteral(" •"));
    }
    updateState();
}

bool PythonWorkspace::validName(const QString &name,QString *problem) const {
    static const QStringList keywords{"False","None","True","and","as","assert","async","await","break","class","continue","def","del","elif","else","except",
        "finally","for","from","global","if","import","in","is","lambda","nonlocal","not","or","pass","raise","return","try","while","with","yield"};
    static const QRegularExpression identifier(QStringLiteral("^[A-Za-z][A-Za-z0-9_]{0,63}$"));
    if(!identifier.match(name).hasMatch() || keywords.contains(name)) {
        *problem=tr("Use a name that starts with a letter and has only ASCII letters, digits and underscores (at most 64 characters). Python keywords are not allowed.");return false;
    }
    return true;
}

bool PythonWorkspace::nameTaken(const QString &name,const QString &except) const {
    for(int row=0;row<m_modules->count();++row) {
        const auto key=m_modules->item(row)->data(Qt::UserRole).toString();
        if(key!=except && !foreign(key) && effective(key).name==name)return true;
    }
    return false;
}

void PythonWorkspace::newModule() {
    if(!editable())return;
    QInputDialog input(this);input.setObjectName("newModuleName");input.setWindowTitle(tr("New module"));input.setLabelText(tr("Module name"));
    input.setTextValue(QString("Module%1").arg(m_modules->count()+1));
    if(input.exec()!=QDialog::Accepted || !editable())return;
    const auto name=input.textValue().trimmed();QString problem;
    if(!validName(name,&problem)){showMessage(problem);return;}
    if(nameTaken(name,{})){showMessage(tr("A module named %1 already exists.").arg(name));return;}
    const auto key=QString(kNewPrefix)+QUuid::createUuid().toString(QUuid::WithoutBraces);
    m_discardConfirmed=false;
    m_drafts[key]=Draft{{},name,{},{},fingerprint(),m_workbookId};m_current=key;m_currentMacro=-1;showMessage({});
    refreshList();m_editor->setFocus();
}

void PythonWorkspace::renameModule() {
    const auto key=m_current;const auto stored=storedModule(key);
    if(!editable() || stored.isEmpty() || m_drafts.contains(key))return;
    QInputDialog input(this);input.setObjectName("renameModuleName");input.setWindowTitle(tr("Rename module"));input.setLabelText(tr("New name for %1").arg(stored["name"].toString()));plainLabels(input);
    input.setTextValue(stored["name"].toString());
    if(input.exec()!=QDialog::Accepted || !editable() || m_current!=key || m_drafts.contains(key))return;
    const auto name=input.textValue().trimmed();QString problem;
    if(name==stored["name"].toString())return;
    if(!validName(name,&problem)){showMessage(problem);return;}
    if(nameTaken(name,key)){showMessage(tr("A module named %1 already exists.").arg(name));return;}
    if(!confirmHistory())return;
    startOperation({{"action","module_save"},{"module",key},{"name",name},{"source",stored["source"]},{"macros",stored["macros"]},{"fingerprint",fingerprint()},{"label","Rename Python module"}},
        Pending::Rename,key,name,fingerprint());
}

void PythonWorkspace::deleteModule() {
    const auto key=m_current;const auto stored=storedModule(key);
    if(!editable() || stored.isEmpty())return;
    const auto name=stored["name"].toString();
    QMessageBox box(QMessageBox::Warning,tr("Delete module?"),tr("Delete module %1? This cannot be undone with Undo.").arg(name),QMessageBox::Yes|QMessageBox::Cancel,this);
    box.setObjectName("deleteModuleConfirm");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    if(m_drafts.contains(key))box.setInformativeText(tr("Your unsaved draft of this module is discarded once the delete is stored."));
    if(box.exec()!=QMessageBox::Yes || !editable() || m_current!=key)return;
    if(!confirmHistory())return;
    startOperation({{"action","module_delete"},{"module",key},{"fingerprint",fingerprint()},{"label","Delete Python module"}},Pending::Delete,key,name,fingerprint());
}

void PythonWorkspace::discardDraft() {
    if(!m_drafts.contains(m_current))return;
    QMessageBox box(QMessageBox::Question,tr("Discard draft?"),tr("Discard your unsaved changes to %1? The stored workbook code is not changed.").arg(m_drafts[m_current].name),QMessageBox::Discard|QMessageBox::Cancel,this);
    box.setObjectName("discardModuleDraft");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    if(box.exec()!=QMessageBox::Discard)return;
    m_drafts.remove(m_current);refreshList();
}

void PythonWorkspace::addMacro() {
    if(!editable() || m_current.isEmpty() || foreign(m_current))return;
    QDialog dialog(this);dialog.setObjectName("addMacroDialog");dialog.setWindowTitle(tr("Add macro declaration"));dialog.resize(520,380);
    auto *layout=new QVBoxLayout(&dialog);
    auto *explanation=new QLabel(tr("Declare the function's typed arguments and result. If the module has no function with this name, a stub is added to the end of the source."));
    explanation->setWordWrap(true);layout->addWidget(explanation);
    auto *panel=new MacroDeclarationPanel;panel->setObjectName("newMacroPanel");layout->addWidget(panel,1);
    auto *buttons=new QDialogButtonBox(QDialogButtonBox::Ok|QDialogButtonBox::Cancel);layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    if(dialog.exec()!=QDialog::Accepted || !editable())return;
    const auto declaration=panel->declaration();const auto name=declaration["name"].toString();QString problem;
    if(!validName(name,&problem)){showMessage(tr("Macro not added. %1").arg(problem));return;}
    auto module=effective(m_current);
    for(const auto &value:module.macros)if(value.toObject()["name"].toString()==name){showMessage(tr("%1 is already declared in this module.").arg(name));return;}
    module.macros.append(declaration);
    auto source=m_editor->toPlainText();
    const QRegularExpression defined(QStringLiteral("^def\\s+%1\\s*\\(").arg(QRegularExpression::escape(name)),QRegularExpression::MultilineOption);
    if(!defined.match(source).hasMatch()) {
        QStringList arguments{QStringLiteral("ctx")};arguments.append(panel->argumentNames());
        if(!source.isEmpty())source+=source.endsWith('\n')?QStringLiteral("\n\n"):QStringLiteral("\n\n\n");
        source+=QStringLiteral("def %1(%2):\n    pass\n").arg(name,arguments.join(QStringLiteral(", ")));
        QScopedValueRollback<bool> loading(m_loading,true);m_editor->setPlainText(source);m_editor->moveCursor(QTextCursor::End);
    }
    updateDraft(source,module.macros);m_currentMacro=int(module.macros.size())-1;loadCurrent();
}

void PythonWorkspace::removeMacro() {
    if(!editable() || m_currentMacro<0)return;
    auto macros=effective(m_current).macros;if(m_currentMacro>=macros.size())return;
    macros.removeAt(m_currentMacro);updateDraft(m_editor->toPlainText(),macros);loadCurrent();
}

bool PythonWorkspace::confirmHistoryClear(QWidget *parent,const QJsonObject &info,const QString &text,const QString &name) {
    if(s_skipHistoryPrompt || !(info["undo"].isString() || info["redo"].isString()))return true;
    QMessageBox box(QMessageBox::Question,tr("Clear Undo history?"),text,QMessageBox::Yes|QMessageBox::Cancel,parent);
    box.setObjectName(name+"Prompt");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    auto *again=new QCheckBox(tr("Don't ask again this session"));again->setObjectName(name+"DontAsk");box.setCheckBox(again);
    if(box.exec()!=QMessageBox::Yes)return false;
    if(again->isChecked())s_skipHistoryPrompt=true;
    return true;
}

bool PythonWorkspace::confirmHistory() {
    return confirmHistoryClear(this,m_info,tr("Saving code clears Undo history for this workbook. Continue?"),QStringLiteral("codeSaveHistory")) && editable();
}

void PythonWorkspace::setNames(const QJsonArray &names) {
    m_nameList=names;m_names->setNames(names);
    QStringList identifiers;for(const auto &value:names)identifiers.append(value.toObject()["name"].toString());
    m_editor->setCompletionNames(identifiers);
}

// Shows the stored module beside the draft. True means "keep mine": the draft
// is rebased onto the current catalog and Save continues.
bool PythonWorkspace::resolveConflict() {
    const auto key=m_current;const Draft draft=m_drafts[key];const auto stored=storedModule(draft.moduleId);
    QDialog dialog(this);dialog.setObjectName("codeConflictDialog");dialog.setWindowTitle(tr("This module changed in the workbook"));dialog.resize(900,520);
    auto *layout=new QVBoxLayout(&dialog);
    auto *explanation=new QLabel(stored.isEmpty()
        ?tr("%1 was deleted from the workbook after your draft began. Keeping your draft stores it as a new module.").arg(draft.name)
        :tr("Someone else changed %1 after your draft began. Compare the versions before choosing.").arg(draft.name));
    explanation->setWordWrap(true);layout->addWidget(explanation);
    auto *panes=new QHBoxLayout;layout->addLayout(panes,1);
    auto pane=[&](const QString &title,const QString &name,const QString &text){
        auto *column=new QVBoxLayout;column->addWidget(new QLabel(title));
        auto *view=new QPlainTextEdit(text);view->setObjectName(name);view->setReadOnly(true);view->setAccessibleName(title);view->setLineWrapMode(QPlainTextEdit::NoWrap);
        view->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));column->addWidget(view,1);panes->addLayout(column,1);};
    pane(stored.isEmpty()?tr("Stored version (deleted)"):tr("Stored version (%1)").arg(stored["name"].toString()),"conflictStoredSource",stored["source"].toString());
    pane(tr("Your draft"),"conflictDraftSource",draft.source);
    auto *buttons=new QDialogButtonBox;layout->addWidget(buttons);
    auto *keep=buttons->addButton(tr("Keep mine and replace"),QDialogButtonBox::AcceptRole);keep->setObjectName("conflictKeepMine");
    auto *take=buttons->addButton(tr("Discard mine and take the stored version"),QDialogButtonBox::DestructiveRole);take->setObjectName("conflictTakeStored");
    auto *cancel=buttons->addButton(QDialogButtonBox::Cancel);cancel->setObjectName("conflictCancel");cancel->setDefault(true);
    plainLabels(dialog);
    int choice=0;
    connect(keep,&QPushButton::clicked,&dialog,[&]{choice=1;dialog.accept();});
    connect(take,&QPushButton::clicked,&dialog,[&]{choice=2;dialog.accept();});
    connect(cancel,&QPushButton::clicked,&dialog,&QDialog::reject);
    dialog.exec();
    if(!m_drafts.contains(key) || m_current!=key)return false;
    if(choice==1) {
        auto &kept=m_drafts[key];kept.baseFingerprint=fingerprint();kept.conflict=false;
        if(stored.isEmpty())kept.moduleId.clear();
        return true;
    }
    if(choice==2){m_drafts.remove(key);showMessage(tr("Loaded the stored version of %1.").arg(stored["name"].toString()));refreshList();}
    return false;
}

void PythonWorkspace::save() {
    if(!editable() || !m_drafts.contains(m_current) || foreign(m_current))return;
    QString problem;
    if(!validName(m_drafts[m_current].name,&problem)){showMessage(problem);return;}
    const auto key=m_current;const Draft before=m_drafts[key];
    if(before.conflict && !resolveConflict())return;
    if(!confirmHistory() || !m_drafts.contains(m_current)) {
        // Declining the history prompt leaves a conflicted draft unresolved.
        if(before.conflict && m_drafts.contains(key))m_drafts[key]=before;
        updateState();return;
    }
    const auto draft=m_drafts[m_current];
    QJsonObject request{{"action","module_save"},{"name",draft.name},{"source",draft.source},{"macros",draft.macros},{"fingerprint",draft.baseFingerprint},{"label","Save Python module"}};
    if(!draft.moduleId.isEmpty())request["module"]=draft.moduleId;
    m_editor->clearMarks();
    startOperation(request,Pending::Save,m_current,draft.name,draft.baseFingerprint);
}

void PythonWorkspace::startOperation(QJsonObject request,Pending kind,const QString &key,const QString &name,const QString &base) {
    m_pendingKey=key;m_pendingName=name;m_pendingBase=base;
    m_awaitingAdmission=true;updateState();
    emit submitRequested(request);
    if(m_awaitingAdmission){m_awaitingAdmission=false;m_pendingKey.clear();showMessage(tr("The change did not start. Wait for the current operation to finish, then try again."));updateState();return;}
    m_pending=kind;updateState();
}

void PythonWorkspace::operationAdmitted(const QString &operation) {
    if(!m_awaitingAdmission)return;
    m_awaitingAdmission=false;m_pendingOperation=operation;showMessage(tr("Storing %1…").arg(m_pendingName));
}

void PythonWorkspace::operationReceipt(const QJsonObject &receipt) {
    if(m_pendingOperation.isEmpty() || receipt["operation_id"].toString()!=m_pendingOperation)return;
    if(m_pending==Pending::Run){showRunReceipt(receipt);return;}
    const auto outcome=receipt["outcome"].toString();const auto name=m_pendingName;const auto key=m_pendingKey;const auto kind=m_pending;
    if(outcome=="unknown"){showMessage(kind==Pending::Binding?tr("The outcome of the rule change is unknown. It is being checked."):tr("The outcome for %1 is unknown. Your draft is kept while the operation is reconciled.").arg(name));return;}
    m_pending=Pending::None;m_pendingOperation.clear();
    if(outcome=="committed") {
        m_pendingKey.clear();
        // The shown catalog is now stale: editing stays off until the owning
        // window's refresh binds the new state and the catalog is re-read
        // (a failed read is retried on the next bind or refresh).
        m_catalogReady=false;
        if(kind==Pending::Save) {
            m_drafts.remove(key);
            if(m_current==key && receipt["module_id"].isString())m_current=receipt["module_id"].toString();
            if(receipt["code_fingerprint"].isString()){m_rebaseFrom=m_pendingBase;m_rebaseTo=receipt["code_fingerprint"].toString();}
            showMessage(tr("Saved %1 in the workbook.").arg(name));
        } else if(kind==Pending::Binding) {
            showMessage(m_bindingNotice.isEmpty()?tr("Rules changed. Review & approve the code before it can run."):tr("Rules changed. Review & approve the code before it can run. %1").arg(m_bindingNotice));
            m_bindingNotice.clear();
        } else if(kind==Pending::Rename) {
            showMessage(tr("Renamed the module to %1.").arg(name));
        } else {
            m_drafts.remove(key);showMessage(tr("Deleted %1 from the workbook.").arg(name));
        }
    } else if(kind==Pending::Binding) {
        m_bindingNotice.clear();
        const auto code=receipt["code"].toString(),message=receipt["message"].toString();
        showMessage(tr("The rule was not changed (%1): %2").arg(code,message));
        emit issue(tr("Rule %1 was not changed (%2): %3").arg(name,code,message));
        m_pendingKey.clear();if(code=="CODE_CHANGED" || code=="BINDING_NOT_FOUND")readCatalog();
    } else {
        const auto code=receipt["code"].toString(),message=receipt["message"].toString();
        const auto what=kind==Pending::Rename?tr("renamed"):kind==Pending::Delete?tr("deleted"):tr("saved");
        showMessage(tr("%1 was not %2 (%3): %4").arg(name,what,code,message));
        emit issue(tr("Python module %1 was not %2 (%3): %4 Nothing was changed; drafts are kept.").arg(name,what,code,message));
        static const QRegularExpression line(QStringLiteral("line (\\d+)"));const auto match=line.match(message);
        if(kind==Pending::Save && code=="INVALID_CODE" && match.hasMatch() && m_current==key)m_editor->markLine(match.captured(1).toInt(),true);
        if(code=="CODE_CHANGED" && kind==Pending::Save){m_reviewChanges=true;readCatalog();}
        else{m_pendingKey.clear();if(code=="CODE_CHANGED")readCatalog();}
    }
    updateState();
}

bool PythonWorkspace::resolveDrafts() {
    if(m_drafts.isEmpty() || m_discardConfirmed)return true;
    QStringList names;for(auto it=m_drafts.cbegin();it!=m_drafts.cend();++it)names.append(foreign(it.key())?tr("%1 (previous workbook)").arg(it.value().name):it.value().name);
    QString saveable;
    if(m_drafts.contains(m_current) && !foreign(m_current))saveable=m_current;
    else for(auto it=m_drafts.cbegin();it!=m_drafts.cend();++it)if(!foreign(it.key())){saveable=it.key();break;}
    const bool canSave=editable() && !saveable.isEmpty();
    QMessageBox box(QMessageBox::Question,tr("Unsaved Python drafts"),
        tr("These Python modules have changes that are not saved to the workbook: %1").arg(names.join(", ")),
        (canSave?QMessageBox::Save:QMessageBox::NoButton)|QMessageBox::Discard|QMessageBox::Cancel,isVisible()?static_cast<QWidget *>(this):parentWidget());
    box.setObjectName("pythonDraftsPrompt");box.setOption(QMessageBox::Option::DontUseNativeDialog);box.setTextFormat(Qt::PlainText);box.setDefaultButton(QMessageBox::Cancel);
    box.setInformativeText(canSave?tr("Save stores one draft and keeps this window open. Discard drops every draft."):tr("Discard drops every draft."));
    const auto answer=box.exec();
    if(answer==QMessageBox::Discard){m_discardConfirmed=true;return true;}
    if(answer==QMessageBox::Save) {
        if(m_current!=saveable){m_current=saveable;m_currentMacro=-1;refreshList();}
        showWorkspace();save();
    }
    return false;
}

void PythonWorkspace::commitDiscard() {
    if(!m_discardConfirmed)return;
    m_discardConfirmed=false;m_drafts.clear();refreshList();
}

void PythonWorkspace::findNext() {
    const auto text=m_findField->text();if(text.isEmpty())return;
    if(!m_editor->find(text)) {
        auto cursor=m_editor->textCursor();cursor.movePosition(QTextCursor::Start);m_editor->setTextCursor(cursor);
        if(!m_editor->find(text)){showMessage(tr("No match for %1.").arg(text));return;}
    }
}

// The Run tab lists every stored macro as <module>.<macro>. Drafts are not
// runnable, so only the catalog is listed.
void PythonWorkspace::refreshMacroSelect() {
    const auto previous=m_macroSelect->currentText();
    {
        QSignalBlocker blocker(m_macroSelect);m_macroSelect->clear();
        for(const auto &value:catalogModules()) {
            const auto module=value.toObject();
            for(const auto &macro:module["macros"].toArray()) {
                m_macroSelect->addItem(module["name"].toString()+QLatin1Char('.')+macro.toObject()["name"].toString());
                const int row=m_macroSelect->count()-1;
                m_macroSelect->setItemData(row,module["id"].toString(),Qt::UserRole);m_macroSelect->setItemData(row,macro.toObject()["name"].toString(),Qt::UserRole+1);
            }
        }
        const int index=m_macroSelect->findText(previous);
        m_macroSelect->setCurrentIndex(index>=0?index:m_macroSelect->count()?0:-1);
    }
    loadArguments();
}

QJsonObject PythonWorkspace::selectedMacro() const {
    const int row=m_macroSelect->currentIndex();if(row<0)return {};
    const auto id=m_macroSelect->itemData(row,Qt::UserRole).toString(),name=m_macroSelect->itemData(row,Qt::UserRole+1).toString();
    for(const auto &value:storedModule(id)["macros"].toArray())if(value.toObject()["name"].toString()==name)
        return {{"module",id},{"module_name",storedModule(id)["name"]},{"declaration",value}};
    return {};
}

// One field per declared parameter, pre-filled with its default. Fields keep
// what was typed while the same declaration stays selected.
void PythonWorkspace::loadArguments() {
    const auto selected=selectedMacro();
    if(selected==m_argumentsFor)return;
    m_argumentsFor=selected;m_arguments.clear();
    while(m_argumentsLayout->rowCount())m_argumentsLayout->removeRow(0);
    for(const auto &value:selected["declaration"].toObject()["parameters"].toArray()) {
        const auto parameter=value.toObject();const auto name=parameter["name"].toString();
        auto *row=new QWidget;auto *layout=new QHBoxLayout(row);layout->setContentsMargins(0,0,0,0);
        auto *field=new QLineEdit;field->setObjectName("argument_"+name);field->setAccessibleName(tr("Argument %1").arg(name));layout->addWidget(field,1);
        const auto type=parameter["type"].toString();
        if(type=="boolean")field->setPlaceholderText(tr("true or false"));
        else if(type=="date")field->setPlaceholderText(tr("YYYY-MM-DD"));
        else if(type=="time")field->setPlaceholderText(tr("HH:MM:SS"));
        else if(type=="datetime")field->setPlaceholderText(tr("YYYY-MM-DDTHH:MM:SS"));
        QCheckBox *null=nullptr;
        if(parameter["nullable"].toBool()) {
            null=new QCheckBox(tr("null"));null->setObjectName("argument_"+name+"_null");null->setAccessibleName(tr("%1 is null").arg(name));layout->addWidget(null);
            connect(null,&QCheckBox::toggled,field,[field](bool on){field->setEnabled(!on);});
        }
        if(parameter.contains("default")) {
            const auto fallback=parameter["default"];
            if(fallback.isNull()){if(null)null->setChecked(true);}
            else field->setText(fallback.isString()?fallback.toString():scalarText(fallback));
        }
        connect(field,&QLineEdit::textChanged,field,[field]{
            if(!field->property("invalid").toBool())return;
            field->setProperty("invalid",false);field->setStyleSheet({});field->setToolTip({});});
        auto *label=new QLabel(tr("%1 (%2)").arg(name,type));label->setTextFormat(Qt::PlainText);label->setBuddy(field);
        m_argumentsLayout->addRow(label,row);
        m_arguments.append({parameter,field,null});
    }
}

QString PythonWorkspace::argumentValue(const QJsonObject &parameter,const QString &text,QJsonValue *value) {
    const auto name=parameter["name"].toString(),type=parameter["type"].toString();
    // Whole-string matches: "$" alone would also accept a trailing newline.
    static const QRegularExpression integer(QRegularExpression::anchoredPattern(QStringLiteral("[+-]?[0-9]+"))),
        date(QRegularExpression::anchoredPattern(QStringLiteral("[0-9]{4}-[0-9]{2}-[0-9]{2}"))),
        time(QRegularExpression::anchoredPattern(QStringLiteral("[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?")));
    auto validDate=[](const QString &part){return date.match(part).hasMatch() && QDate::fromString(part,Qt::ISODate).isValid();};
    auto validTime=[](const QString &part){
        if(!time.match(part).hasMatch())return false;
        return part.left(2).toInt()<=23 && part.mid(3,2).toInt()<=59 && part.mid(6,2).toInt()<=59;};
    if(type=="text") {
        if(text.toUtf8().size()>65536)return tr("%1 is longer than 64 KiB.").arg(name);
        *value=text;return {};
    }
    if(type=="integer") {
        bool ok=false;const auto number=text.toLongLong(&ok);
        constexpr qint64 limit=(qint64(1)<<53)-1;
        if(!integer.match(text).hasMatch() || !ok || number>limit || number< -limit)return tr("%1 needs a whole number.").arg(name);
        *value=number;return {};
    }
    if(type=="number") {
        bool ok=false;const auto number=text.toDouble(&ok);
        if(!ok || !std::isfinite(number))return tr("%1 needs a finite number.").arg(name);
        *value=number;return {};
    }
    if(type=="boolean") {
        if(text!="true" && text!="false")return tr("%1 needs true or false.").arg(name);
        *value=text=="true";return {};
    }
    if(type=="date") {
        if(!validDate(text))return tr("%1 needs an ISO date such as 2026-11-10.").arg(name);
        *value=text;return {};
    }
    if(type=="time") {
        if(!validTime(text))return tr("%1 needs an ISO time such as 13:30:00.").arg(name);
        *value=text;return {};
    }
    if(type=="datetime") {
        if(text.size()<19 || text[10]!=u'T' || !validDate(text.left(10)) || !validTime(text.mid(11)))return tr("%1 needs an ISO date and time such as 2026-11-10T13:30:00.").arg(name);
        *value=text;return {};
    }
    return tr("%1 has a type this window does not know: %2.").arg(name,type);
}

// The first condition that keeps Run disabled, or empty when it may run.
QString PythonWorkspace::runBlockedReason() const {
    if(m_info.isEmpty())return tr("Open a workbook first.");
    if(m_unknown || m_runUnknown)return tr("An earlier operation has an unknown outcome. Resolve it first.");
    if(m_info["readonly"].toBool())return tr("This workbook is read-only.");
    if(!m_catalogReady)return tr("Reading the workbook's code…");
    if(hasWorkbookDrafts())return tr("Save or discard your drafts before running.");
    if(m_macroSelect->count()==0)return tr("No macro is declared in this workbook.");
    if(!m_catalog["approved"].toBool())return tr("Approve the code before running (Review & approve).");
    if(m_locked || m_pending!=Pending::None || m_awaitingAdmission || m_approvalInFlight)return tr("Wait for the current operation to finish.");
    if(selectedMacro().isEmpty())return tr("Choose a macro to run.");
    return {};
}

void PythonWorkspace::updateRunState() {
    const auto reason=runBlockedReason();
    m_run->setEnabled(reason.isEmpty());
    m_run->setToolTip(reason.isEmpty()?plainToolTip(tr("Run %1").arg(m_macroSelect->currentText())):reason);
    const bool running=m_pending==Pending::Run;
    m_cancelRun->setEnabled(running && !m_pendingOperation.isEmpty() && !m_runUnknown && !m_cancelRequested);
    // The shown arguments are the ones the run was sent with.
    m_macroSelect->setEnabled(!running && m_macroSelect->count()>0);m_argumentsBox->setEnabled(!running);
}

void PythonWorkspace::runMacro() {
    if(!runBlockedReason().isEmpty())return;
    const auto selected=selectedMacro();const auto id=selected["module"].toString(),macro=selected["declaration"].toObject()["name"].toString();
    QJsonObject arguments;QLineEdit *first=nullptr;QString problem;
    for(const auto &argument:std::as_const(m_arguments)) {
        const auto name=argument.parameter["name"].toString();
        if(argument.null && argument.null->isChecked()){arguments[name]=QJsonValue::Null;continue;}
        QJsonValue value;const auto issue=argumentValue(argument.parameter,argument.field->text(),&value);
        if(issue.isEmpty()){arguments[name]=value;continue;}
        argument.field->setProperty("invalid",true);argument.field->setStyleSheet(QStringLiteral("QLineEdit{border:2px solid #c62828;}"));argument.field->setToolTip(plainToolTip(issue));
        if(!first){first=argument.field;problem=issue;}
    }
    if(first){showMessage(problem);first->setFocus();return;}
    const auto label=selected["module_name"].toString()+QLatin1Char('.')+macro;
    m_editor->clearMarks();m_cancelRequested=false;m_frames.clear();
    m_output->setPlainText(tr("Running %1…").arg(label));m_tabs->setCurrentWidget(m_outputTab);
    startOperation({{"action","macro_run"},{"module",id},{"macro",macro},{"fingerprint",fingerprint()},{"arguments",arguments},{"label","Run "+label}},Pending::Run,id,label,fingerprint());
    if(m_pending!=Pending::Run){m_output->setPlainText(tr("The run did not start. Wait for the current operation to finish, then try again."));return;}
    showMessage(tr("Running %1…").arg(label));
}

// The workbook frames of a Python traceback, read the way Python prints one:
// the header line, then frame lines ("  File ..., line N, in f"), each
// followed by its indented source echo. Scanning stops at the first other
// line, so the exception message and anything after it is never a frame,
// whatever text the code put there.
QList<PythonWorkspace::Frame> PythonWorkspace::tracebackFrames(const QString &traceback) {
    static const QRegularExpression anyFrame(QRegularExpression::anchoredPattern(QStringLiteral("  File \"[^\"\\n]*\", line [0-9]+, in \\S+"))),
        workbook(QRegularExpression::anchoredPattern(QStringLiteral("  File \"<workbook:([A-Za-z][A-Za-z0-9_]{0,63})>\", line ([0-9]{1,9}), in \\S+")));
    const auto lines=traceback.split(QLatin1Char('\n'));
    QList<Frame> frames;
    if(lines.isEmpty() || lines[0]!=QLatin1String("Traceback (most recent call last):"))return frames;
    bool inFrame=false;
    for(int index=1;index<lines.size();++index) {
        const auto &text=lines[index];
        if(anyFrame.match(text).hasMatch()) {
            inFrame=true;
            if(const auto match=workbook.match(text);match.hasMatch())frames.append({index,match.captured(1),match.captured(2).toInt()});
            continue;
        }
        if(inFrame && text.startsWith(QLatin1String("    ")))continue;
        break;
    }
    return frames;
}

// Outcome first, then the failure, log tail, traceback and skipped rules.
// *tracebackLine is the output line where the traceback starts, or -1.
QString PythonWorkspace::runOutputText(const QJsonObject &receipt,int *tracebackLine) {
    const auto outcome=receipt["outcome"].toString();
    const auto macro=receipt["macro"].toObject();const auto code=receipt["code"].toString();
    QStringList lines;const auto traceback=macro["traceback"].toString();
    if(tracebackLine)*tracebackLine=-1;
    if(outcome=="committed") {
        const auto changed=receipt["changed_cells"].toInteger()+receipt["changed_records"].toInteger();
        lines<<tr("Committed · returned %1 · %2 cells changed").arg(scalarText(receipt["macro_result"]),QString::number(changed));
    } else {
        lines<<(code=="CANCELLED"?tr("Cancelled"):code=="TIMEOUT" || code=="MACRO_TIMEOUT"?tr("Timed out"):tr("Rolled back"));
        auto message=receipt["message"].toString();
        // A Python failure's message is its traceback; show only its last line here.
        if(!traceback.isEmpty() && message.trimmed()==traceback.trimmed())message=traceback.trimmed().section(QLatin1Char('\n'),-1);
        if(!message.isEmpty())lines<<message;
        if(macro["context_code"].isString())lines<<tr("Context error: %1").arg(macro["context_code"].toString());
    }
    const auto logs=macro["logs"].toString();
    if(!logs.isEmpty())lines<<tr("Log:")<<(logs.endsWith(QLatin1Char('\n'))?logs.chopped(1):logs);
    if(!traceback.isEmpty()) {
        lines<<tr("Traceback:");
        if(tracebackLine)*tracebackLine=int(lines.join(QLatin1Char('\n')).count(QLatin1Char('\n')))+1;
        lines<<(traceback.endsWith(QLatin1Char('\n'))?traceback.chopped(1):traceback);
    }
    for(const auto &value:receipt["binding_notices"].toArray())
        lines<<tr("Rule skipped: %1 (%2)").arg(value.toObject()["function"].toString(),skippedReason(value.toObject()["reason"].toString()));
    return lines.join(QLatin1Char('\n'));
}

QString PythonWorkspace::skippedReason(const QString &code) {
    if(code==QLatin1String("BINDING_NOT_APPROVED"))return tr("its code is not approved");
    if(code==QLatin1String("BINDING_UNAVAILABLE"))return tr("its code could not be loaded");
    return code;
}

void PythonWorkspace::showRunReceipt(const QJsonObject &receipt) {
    const auto outcome=receipt["outcome"].toString();const auto label=m_pendingName;
    m_frames.clear();
    if(outcome=="unknown") {
        // Never re-sent: the owning window reconciles this operation ID and the
        // final receipt arrives here.
        m_runUnknown=true;
        m_output->setPlainText(tr("Outcome unknown")+QLatin1Char('\n')+tr("The service did not confirm the result. It is being checked; do not run again until it is resolved."));
        showMessage(tr("The outcome of %1 is unknown. It is being checked.").arg(label));updateState();return;
    }
    m_pending=Pending::None;m_pendingOperation.clear();m_pendingKey.clear();m_runUnknown=false;m_cancelRequested=false;
    const auto code=receipt["code"].toString();
    int tracebackLine=-1;m_output->setPlainText(runOutputText(receipt,&tracebackLine));
    const auto frames=tracebackLine<0?QList<Frame>{}:tracebackFrames(receipt["macro"].toObject()["traceback"].toString());
    for(const auto &frame:frames)m_frames.insert(tracebackLine+frame.index,frame);
    if(outcome=="committed")showMessage(tr("Ran %1.").arg(label));
    else {
        showMessage(tr("%1 did not change the workbook (%2).").arg(label,code));
        // Mark the innermost workbook frame when its module is the one shown.
        if(!frames.isEmpty()) {
            const auto &innermost=frames.last();
            if(!foreign(m_current) && effective(m_current).name==innermost.module && !storedModule(m_current).isEmpty())m_editor->markLine(innermost.line,true);
        }
    }
    // The catalog this run was checked against is out of date: read it again so
    // the approval and Run state reflect the service.
    if(code=="CODE_CHANGED" || code=="CODE_NOT_APPROVED")readCatalog();
    updateState();
}

// Shows the traceback frame on an output line in its stored module; false
// when that line is not a workbook frame of the shown traceback.
bool PythonWorkspace::activateFrame(int outputLine) {
    if(!m_frames.contains(outputLine))return false;
    const auto frame=m_frames[outputLine];const auto name=frame.module;const int line=frame.line;
    QString key;for(const auto &value:catalogModules())if(value.toObject()["name"].toString()==name)key=value.toObject()["id"].toString();
    if(key.isEmpty()){showMessage(tr("%1 is no longer stored in this workbook.").arg(name));return true;}
    if(key!=m_current)for(int row=0;row<m_modules->count();++row)if(m_modules->item(row)->data(Qt::UserRole).toString()==key)m_modules->setCurrentRow(row);
    if(m_current!=key)return true;
    const auto block=m_editor->document()->findBlockByNumber(line-1);if(!block.isValid())return true;
    m_editor->clearMarks();m_editor->markLine(line,true);
    m_editor->setTextCursor(QTextCursor(block));m_editor->centerCursor();m_editor->setFocus();
    return true;
}

bool PythonWorkspace::eventFilter(QObject *object,QEvent *event) {
    if(object==m_output->viewport() && event->type()==QEvent::MouseButtonDblClick) {
        const auto position=static_cast<QMouseEvent *>(event)->position().toPoint();
        if(activateFrame(m_output->cursorForPosition(position).blockNumber()))return true;
    }
    if(object==m_output && event->type()==QEvent::KeyPress) {
        const int key=static_cast<QKeyEvent *>(event)->key();
        if((key==Qt::Key_Return || key==Qt::Key_Enter) && activateFrame(m_output->textCursor().blockNumber()))return true;
    }
    return QMainWindow::eventFilter(object,event);
}

// The Events tab: one row per stored rule, and the functions a rule can call.
// Candidates come from a line scan of stored source ("def name(" at column 0);
// nothing is imported or run, and the service makes the authoritative check.
void PythonWorkspace::refreshBindings() {
    const auto selected=m_bindings->currentItem()?m_bindings->currentItem()->data(Qt::UserRole).toString():QString();
    {
        QSignalBlocker blocker(m_bindings);m_bindings->clear();
        for(const auto &value:m_catalog.value("bindings").toArray()) {
            const auto binding=value.toObject();
            auto *item=new QListWidgetItem(bindingText(binding),m_bindings);item->setData(Qt::UserRole,binding["id"].toString());
            const auto kind=binding["scope"].toObject()["kind"].toString();
            item->setToolTip(binding["broken"].toBool()?tr("The cells this rule covered no longer exist. Remove it and add it again for the cells you want.")
                :(kind=="name" || kind=="range") && binding["reference"].isString()?plainToolTip(binding["reference"].toString()):plainToolTip(item->text()));
            if(binding["id"].toString()==selected)m_bindings->setCurrentItem(item);
        }
    }
    const auto previous=m_bindingFunction->currentText();
    {
        QSignalBlocker blocker(m_bindingFunction);m_bindingFunction->clear();
        static const QRegularExpression definition(QStringLiteral("^def ([A-Za-z_][A-Za-z0-9_]*)\\("),QRegularExpression::MultilineOption);
        for(const auto &value:catalogModules()) {
            const auto module=value.toObject();
            for(auto match=definition.globalMatch(module["source"].toString());match.hasNext();) {
                const auto function=match.next().captured(1);
                m_bindingFunction->addItem(module["name"].toString()+QLatin1Char('.')+function);
                const int row=m_bindingFunction->count()-1;
                m_bindingFunction->setItemData(row,module["id"].toString(),Qt::UserRole);m_bindingFunction->setItemData(row,function,Qt::UserRole+1);
            }
        }
        const int index=m_bindingFunction->findText(previous);
        m_bindingFunction->setCurrentIndex(index>=0?index:m_bindingFunction->count()?0:-1);
    }
}

// "<event> in <scope> → <module>.<function>", marked optional or broken.
QString PythonWorkspace::bindingText(const QJsonObject &binding) const {
    const auto scope=binding["scope"].toObject();const auto kind=scope["kind"].toString();
    auto named=[](const QJsonArray &items,const QString &id){
        for(const auto &value:items)if(value.toObject()["id"].toString()==id)return value.toObject()["name"].toString();
        return QString();};
    QString where;
    if(kind=="range")where=binding["reference"].toString();
    else if(kind=="name")where=named(m_nameList,scope["name_id"].toString());
    else if(kind=="sheet")where=named(m_info["sheets"].toArray(),scope["sheet_id"].toString());
    else if(kind=="table")where=named(m_info["tables"].toArray(),scope["table_id"].toString());
    const bool broken=binding["broken"].toBool();if(broken && kind!="name")where.clear();
    // The kind is spelled out: a name and a sheet may share a spelling.
    if(!where.isEmpty())where=(kind=="name"?tr("name %1"):kind=="sheet"?tr("sheet %1"):kind=="range"?tr("range %1"):tr("table %1")).arg(where);
    const auto event=binding["event"].toString()=="table_change"?tr("table records change"):tr("cells change");
    const auto target=(binding["module"].isString()?binding["module"].toString():QStringLiteral("?"))+QLatin1Char('.')+binding["function"].toString();
    auto text=where.isEmpty()?tr("%1 → %2").arg(event,target):tr("%1 in %2 → %3").arg(event,where,target);
    if(!binding["required"].toBool())text+=tr(" (optional)");
    if(broken)text+=tr(" · Broken: its cells no longer exist");
    return text;
}

QString PythonWorkspace::bindingBlockedReason() const {
    if(m_info.isEmpty())return tr("Open a workbook first.");
    if(m_info["readonly"].toBool())return tr("Read-only workbook: reopen it for editing to change rules.");
    if(m_locked || m_pending!=Pending::None || m_awaitingAdmission || m_approvalInFlight)return tr("Wait for the current operation to finish.");
    if(!m_catalogReady)return tr("Reading the workbook's code…");
    if(hasWorkbookDrafts())return tr("Save or discard your drafts before changing rules.");
    return {};
}

// The request scope for the typed text: a name, then a qualified address,
// then a sheet; a table name for table rules. Empty with *problem set when
// the text is none of these.
QJsonObject PythonWorkspace::bindingScopeRequest(QString *problem) const {
    const auto text=m_bindingScope->text().trimmed();
    auto find=[&text](const QJsonArray &items){
        for(const auto &value:items)if(value.toObject()["name"].toString().compare(text,Qt::CaseInsensitive)==0)return value.toObject()["name"].toString();
        return QString();};
    if(m_bindingEvent->currentData().toString()==QLatin1String("table_change")) {
        const auto table=text.isEmpty()?QString():find(m_info["tables"].toArray());
        if(table.isEmpty()){*problem=tr("Enter the name of a table in this workbook.");return {};}
        return {{"kind","table"},{"table",table}};
    }
    if(!text.isEmpty()) {
        if(const auto name=find(m_nameList);!name.isEmpty())return {{"kind","name"},{"name",name}};
        // An existing sheet is checked before treating the text as an address.
        if(const auto sheet=find(m_info["sheets"].toArray());!sheet.isEmpty())return {{"kind","sheet"},{"sheet",sheet}};
        if(text.contains(QLatin1Char('!')))return {{"kind","range"},{"reference",text}};
    }
    *problem=tr("Enter a name, a sheet-qualified range such as 'Supplies'!B2:B4, or a sheet name.");
    return {};
}

void PythonWorkspace::addBinding() {
    if(const auto reason=bindingBlockedReason();!reason.isEmpty()){showMessage(reason);return;}
    const int row=m_bindingFunction->currentIndex();
    if(row<0){showMessage(tr("Save a module with a top-level function first."));return;}
    if(!m_namesReady){showMessage(tr("Names are being read. Try again in a moment."));return;}
    QString problem;const auto scope=bindingScopeRequest(&problem);
    if(scope.isEmpty()){showMessage(problem);return;}
    // The name wins over a sheet of the same spelling; say so.
    QString notice;
    if(scope["kind"]=="name")for(const auto &value:m_info["sheets"].toArray())if(value.toObject()["name"].toString().compare(scope["name"].toString(),Qt::CaseInsensitive)==0)
        notice=tr("Bound to the name %1. To bind the whole sheet, rename the name or use a range.").arg(scope["name"].toString());
    const auto module=m_bindingFunction->itemData(row,Qt::UserRole).toString(),function=m_bindingFunction->itemData(row,Qt::UserRole+1).toString();
    const auto label=m_bindingFunction->itemText(row);
    if(!confirmHistoryClear(this,m_info,tr("Changing a rule clears Undo history for this workbook. Continue?"),QStringLiteral("bindingHistory")) || !bindingBlockedReason().isEmpty())return;
    startOperation({{"action","binding_save"},{"event",m_bindingEvent->currentData().toString()},{"scope",scope},{"module",module},{"function",function},
        {"required",m_bindingRequired->isChecked()},{"fingerprint",fingerprint()},{"label","Add rule"}},Pending::Binding,{},label,fingerprint());
    m_bindingNotice=m_pending==Pending::Binding?notice:QString();
}

void PythonWorkspace::removeBinding() {
    if(const auto reason=bindingBlockedReason();!reason.isEmpty()){showMessage(reason);return;}
    auto *item=m_bindings->currentItem();if(!item)return;
    const auto id=item->data(Qt::UserRole).toString();QString label;
    for(const auto &value:m_catalog.value("bindings").toArray())if(value.toObject()["id"].toString()==id)
        label=value.toObject()["module"].toString()+QLatin1Char('.')+value.toObject()["function"].toString();
    if(!confirmHistoryClear(this,m_info,tr("Changing a rule clears Undo history for this workbook. Continue?"),QStringLiteral("bindingHistory")) || !bindingBlockedReason().isEmpty())return;
    startOperation({{"action","binding_delete"},{"binding_id",id},{"fingerprint",fingerprint()},{"label","Remove rule"}},Pending::Binding,{},label,fingerprint());
}
