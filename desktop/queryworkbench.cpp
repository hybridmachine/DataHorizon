// SPDX-License-Identifier: GPL-3.0-only
#include "queryworkbench.h"
#include "pythonworkspace.h"
#include "recordinputdialog.h"
#include "relationalexport.h"
#include "uiicons.h"
#include <QApplication>
#include <QClipboard>
#include <QCheckBox>
#include <QColor>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFont>
#include <QFontDatabase>
#include <QHeaderView>
#include <QJsonDocument>
#include <QLabel>
#include <QListWidget>
#include <QMimeData>
#include <QPalette>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QMenu>
#include <QRegularExpression>
#include <QSize>
#include <QSplitter>
#include <QSyntaxHighlighter>
#include <QTableWidget>
#include <QTextCharFormat>
#include <QTimer>
#include <QTreeWidget>
#include <QUuid>
#include <QVBoxLayout>
#include <QShortcut>
#include <QFileInfo>

namespace {

// Lightweight display-only SQLite SQL syntax highlighter calibrated for the
// dark-navy (#0B1924) query editor surface.
class SqlSyntaxHighlighter : public QSyntaxHighlighter {
public:
    explicit SqlSyntaxHighlighter(QTextDocument *document) : QSyntaxHighlighter(document) {
        auto makeFormat = [](const QColor &color, bool bold = false, bool italic = false) {
            QTextCharFormat fmt;
            fmt.setForeground(color);
            if (bold) {
                fmt.setFontWeight(QFont::Bold);
            }
            fmt.setFontItalic(italic);
            return fmt;
        };

        m_keyword = makeFormat(QColor(0x60, 0xA5, 0xFA), true);
        m_function = makeFormat(QColor(0x34, 0xD3, 0x99), true);
        m_parameter = makeFormat(QColor(0xFB, 0xBF, 0x24), true);
        m_number = makeFormat(QColor(0xFB, 0x92, 0x3C));
        m_identifier = makeFormat(QColor(0xC4, 0xB5, 0xFD));
        m_string = makeFormat(QColor(0x86, 0xEF, 0xAC));
        m_comment = makeFormat(QColor(0x64, 0x74, 0x8B), false, true);

        static const QStringList keywords{
            QStringLiteral("SELECT"), QStringLiteral("DISTINCT"), QStringLiteral("ALL"),
            QStringLiteral("FROM"), QStringLiteral("WHERE"), QStringLiteral("AS"),
            QStringLiteral("JOIN"), QStringLiteral("INNER"), QStringLiteral("LEFT"),
            QStringLiteral("RIGHT"), QStringLiteral("FULL"), QStringLiteral("OUTER"),
            QStringLiteral("CROSS"), QStringLiteral("NATURAL"), QStringLiteral("ON"),
            QStringLiteral("USING"), QStringLiteral("GROUP"), QStringLiteral("BY"),
            QStringLiteral("HAVING"), QStringLiteral("ORDER"), QStringLiteral("ASC"),
            QStringLiteral("DESC"), QStringLiteral("NULLS"), QStringLiteral("FIRST"),
            QStringLiteral("LAST"), QStringLiteral("LIMIT"), QStringLiteral("OFFSET"),
            QStringLiteral("WITH"), QStringLiteral("RECURSIVE"), QStringLiteral("UNION"),
            QStringLiteral("INTERSECT"), QStringLiteral("EXCEPT"), QStringLiteral("VALUES"),
            QStringLiteral("CASE"), QStringLiteral("WHEN"), QStringLiteral("THEN"),
            QStringLiteral("ELSE"), QStringLiteral("END"), QStringLiteral("AND"),
            QStringLiteral("OR"), QStringLiteral("NOT"), QStringLiteral("IN"),
            QStringLiteral("IS"), QStringLiteral("NULL"), QStringLiteral("BETWEEN"),
            QStringLiteral("LIKE"), QStringLiteral("GLOB"), QStringLiteral("EXISTS"),
            QStringLiteral("CAST"), QStringLiteral("COLLATE"), QStringLiteral("OVER"),
            QStringLiteral("PARTITION"), QStringLiteral("WINDOW"), QStringLiteral("FILTER"),
            QStringLiteral("TRUE"), QStringLiteral("FALSE"),
            // Managed SQL change (DML) keywords. REPLACE stays a function when
            // followed by "(", which the function pass below re-formats.
            QStringLiteral("INSERT"), QStringLiteral("INTO"), QStringLiteral("UPDATE"),
            QStringLiteral("SET"), QStringLiteral("DELETE"), QStringLiteral("CONFLICT"),
            QStringLiteral("DO"), QStringLiteral("NOTHING"), QStringLiteral("REPLACE"),
            QStringLiteral("RETURNING"), QStringLiteral("EXCLUDED")
        };
        static const QStringList functions{
            QStringLiteral("COUNT"), QStringLiteral("SUM"), QStringLiteral("AVG"),
            QStringLiteral("MIN"), QStringLiteral("MAX"), QStringLiteral("ROUND"),
            QStringLiteral("ABS"), QStringLiteral("COALESCE"), QStringLiteral("IFNULL"),
            QStringLiteral("NULLIF"), QStringLiteral("LOWER"), QStringLiteral("UPPER"),
            QStringLiteral("LENGTH"), QStringLiteral("SUBSTR"), QStringLiteral("SUBSTRING"),
            QStringLiteral("TRIM"), QStringLiteral("LTRIM"), QStringLiteral("RTRIM"),
            QStringLiteral("REPLACE"), QStringLiteral("INSTR"), QStringLiteral("TYPEOF"),
            QStringLiteral("TOTAL"), QStringLiteral("GROUP_CONCAT"), QStringLiteral("DATE"),
            QStringLiteral("TIME"), QStringLiteral("DATETIME"), QStringLiteral("STRFTIME"),
            QStringLiteral("PRINTF"), QStringLiteral("JSON"), QStringLiteral("JSON_EXTRACT")
        };

        m_keywords = QRegularExpression(
            QStringLiteral("\\b(?:") + keywords.join(QLatin1Char('|')) + QStringLiteral(")\\b"),
            QRegularExpression::CaseInsensitiveOption);
        m_functions = QRegularExpression(
            QStringLiteral("\\b(?:") + functions.join(QLatin1Char('|')) + QStringLiteral(")\\b(?=\\s*\\()"),
            QRegularExpression::CaseInsensitiveOption);
        m_parameters = QRegularExpression(QStringLiteral(":[A-Za-z_][A-Za-z0-9_]*"));
        m_numbers = QRegularExpression(QStringLiteral("\\b[0-9]+(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\\b"));
    }

protected:
    void highlightBlock(const QString &text) override {
        for (auto it = m_keywords.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_keyword);
        }
        for (auto it = m_functions.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_function);
        }
        for (auto it = m_numbers.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_number);
        }
        for (auto it = m_parameters.globalMatch(text); it.hasNext();) {
            const auto m = it.next();
            setFormat(static_cast<int>(m.capturedStart()), static_cast<int>(m.capturedLength()), m_parameter);
        }

        // Scan strings, double-quoted identifiers, and comments left-to-right so
        // keywords/parameters inside quotes or comments are formatted accurately.
        // Block state 1 carries an open /* ... */ block comment across lines.
        const int length = static_cast<int>(text.size());
        int pos = 0;
        bool inBlockComment = (previousBlockState() == 1);
        setCurrentBlockState(0);

        while (pos < length) {
            if (inBlockComment) {
                const int end = static_cast<int>(text.indexOf(QStringLiteral("*/"), pos));
                if (end < 0) {
                    setFormat(pos, length - pos, m_comment);
                    setCurrentBlockState(1);
                    return;
                }
                setFormat(pos, end + 2 - pos, m_comment);
                pos = end + 2;
                inBlockComment = false;
                continue;
            }

            const QChar ch = text[pos];
            if (ch == u'-' && pos + 1 < length && text[pos + 1] == u'-') {
                setFormat(pos, length - pos, m_comment);
                return;
            }
            if (ch == u'/' && pos + 1 < length && text[pos + 1] == u'*') {
                const int end = static_cast<int>(text.indexOf(QStringLiteral("*/"), pos + 2));
                if (end < 0) {
                    setFormat(pos, length - pos, m_comment);
                    setCurrentBlockState(1);
                    return;
                }
                setFormat(pos, end + 2 - pos, m_comment);
                pos = end + 2;
                continue;
            }
            if (ch == u'\'' || ch == u'"') {
                const QTextCharFormat &fmt = (ch == u'\'') ? m_string : m_identifier;
                int end = pos + 1;
                while (end < length) {
                    if (text[end] == ch) {
                        if (end + 1 < length && text[end + 1] == ch) {
                            end += 2;
                            continue;
                        }
                        ++end;
                        break;
                    }
                    ++end;
                }
                setFormat(pos, end - pos, fmt);
                pos = end;
                continue;
            }
            ++pos;
        }
    }

private:
    QTextCharFormat m_keyword, m_function, m_parameter, m_number, m_identifier, m_string, m_comment;
    QRegularExpression m_keywords, m_functions, m_parameters, m_numbers;
};

QString queryWorkbenchStyleSheet() {
    // Strictly scoped to #queryWorkbench and its named controls so child modal
    // dialogs (parameter input, column chooser, save review) stay unaffected.
    return QStringLiteral(R"QSS(
QWidget#queryWorkbench {
    background-color: #F8FAFC;
    color: #0F172A;
}
QWidget#queryWorkbench QLabel#querySourceBanner {
    background-color: #EFF6FF;
    color: #1E40AF;
    border: 1px solid #BFDBFE;
    border-radius: 6px;
    padding: 4px 10px;
    font-weight: 600;
}
QWidget#queryWorkbench QLabel#savedQueryName {
    color: #0A3644;
    font-weight: 700;
    padding: 2px 4px;
}
QWidget#queryWorkbench QPlainTextEdit#querySql {
    background-color: #0B1924;
    color: #E2E8F0;
    border: 1px solid #1E293B;
    border-radius: 7px;
    padding: 6px 8px;
    selection-background-color: #1D4ED8;
    selection-color: #FFFFFF;
}
QWidget#queryWorkbench QPlainTextEdit#querySql:focus {
    border-color: #2563EB;
}
QWidget#queryWorkbench QTreeWidget#querySchema {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    outline: 0;
}
QWidget#queryWorkbench QTreeWidget#querySchema::item {
    padding: 4px 6px;
    border-radius: 4px;
}
QWidget#queryWorkbench QTreeWidget#querySchema::item:hover {
    background-color: #EFF6FF;
    color: #0F172A;
}
QWidget#queryWorkbench QTreeWidget#querySchema::item:selected {
    background-color: #DBEAFE;
    color: #1E3A8A;
    font-weight: 600;
}
QWidget#queryWorkbench QTableWidget#queryParameters,
QWidget#queryWorkbench QTableWidget#queryResults {
    background-color: #FFFFFF;
    gridline-color: #EDF2F7;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
}
QWidget#queryWorkbench QTableWidget#queryParameters QHeaderView::section,
QWidget#queryWorkbench QTableWidget#queryResults QHeaderView::section {
    background-color: #F1F5F9;
    color: #0F172A;
    font-weight: 600;
    padding: 4px 8px;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #CBD5E1;
}
QWidget#queryWorkbench QPushButton#saveQueryDefinition,
QWidget#queryWorkbench QPushButton#saveQueryAs,
QWidget#queryWorkbench QPushButton#deleteSavedQuery,
QWidget#queryWorkbench QPushButton#addQueryParameter,
QWidget#queryWorkbench QPushButton#removeQueryParameter,
QWidget#queryWorkbench QPushButton#cancelQuery,
QWidget#queryWorkbench QPushButton#queryChooseColumns,
QWidget#queryWorkbench QPushButton#copyQueryValues,
QWidget#queryWorkbench QPushButton#exportQueryResult,
QWidget#queryWorkbench QPushButton#refreshQuerySource,
QWidget#queryWorkbench QPushButton#previousQueryPage,
QWidget#queryWorkbench QPushButton#nextQueryPage {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 4px 10px;
    color: #1E293B;
    font-weight: 600;
}
QWidget#queryWorkbench QPushButton#saveQueryDefinition:hover,
QWidget#queryWorkbench QPushButton#saveQueryAs:hover,
QWidget#queryWorkbench QPushButton#addQueryParameter:hover,
QWidget#queryWorkbench QPushButton#queryChooseColumns:hover,
QWidget#queryWorkbench QPushButton#copyQueryValues:hover,
QWidget#queryWorkbench QPushButton#exportQueryResult:hover,
QWidget#queryWorkbench QPushButton#refreshQuerySource:hover,
QWidget#queryWorkbench QPushButton#previousQueryPage:hover,
QWidget#queryWorkbench QPushButton#nextQueryPage:hover {
    background-color: #EFF6FF;
    border-color: #93C5FD;
    color: #1E40AF;
}
QWidget#queryWorkbench QPushButton#deleteSavedQuery:hover,
QWidget#queryWorkbench QPushButton#removeQueryParameter:hover,
QWidget#queryWorkbench QPushButton#cancelQuery:hover {
    background-color: #FFF1F2;
    border-color: #FECDD3;
    color: #9F1239;
}
QWidget#queryWorkbench QPushButton#saveQueryDefinition:disabled,
QWidget#queryWorkbench QPushButton#saveQueryAs:disabled,
QWidget#queryWorkbench QPushButton#deleteSavedQuery:disabled,
QWidget#queryWorkbench QPushButton#addQueryParameter:disabled,
QWidget#queryWorkbench QPushButton#removeQueryParameter:disabled,
QWidget#queryWorkbench QPushButton#cancelQuery:disabled,
QWidget#queryWorkbench QPushButton#queryChooseColumns:disabled,
QWidget#queryWorkbench QPushButton#copyQueryValues:disabled,
QWidget#queryWorkbench QPushButton#exportQueryResult:disabled,
QWidget#queryWorkbench QPushButton#refreshQuerySource:disabled,
QWidget#queryWorkbench QPushButton#previousQueryPage:disabled,
QWidget#queryWorkbench QPushButton#nextQueryPage:disabled {
    background-color: #F8FAFC;
    border-color: #E2E8F0;
    color: #94A3B8;
}
QWidget#queryWorkbench QPushButton#runQuery {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    border-radius: 5px;
    padding: 5px 14px;
    font-weight: 600;
}
QWidget#queryWorkbench QPushButton#runQuery:hover {
    background-color: #1D4ED8;
}
QWidget#queryWorkbench QPushButton#runQuery:disabled {
    background-color: #93C5FD;
    border-color: #93C5FD;
    color: #FFFFFF;
}
QWidget#queryWorkbench QPushButton#runSqlChange {
    background-color: #FFFFFF;
    color: #9A3412;
    border: 1px solid #FDBA74;
    border-radius: 5px;
    padding: 5px 14px;
    font-weight: 600;
}
QWidget#queryWorkbench QPushButton#runSqlChange:hover {
    background-color: #FFF7ED;
    border-color: #F97316;
}
QWidget#queryWorkbench QPushButton#runSqlChange:disabled {
    background-color: #F8FAFC;
    border-color: #E2E8F0;
    color: #94A3B8;
}
QWidget#queryWorkbench QLabel#queryStatus {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 5px;
    padding: 5px 8px;
    color: #334155;
}
)QSS");
}

} // namespace

static constexpr int SourceRole=Qt::UserRole+2;
static QString sqlName(QString name){name.replace('"',"\"\"");return '"'+name+'"';}
static QString resultText(const QJsonValue &value){return value.isObject() && value.toObject()["type"]=="integer"?value.toObject()["value"].toString():tableValueText(value);}

QueryWorkbench::QueryWorkbench(RestClient *client,QWidget *parent):QWidget(parent),m_client(client){
    UiIcons::ensureResources();
    setObjectName("queryWorkbench");
    setStyleSheet(queryWorkbenchStyleSheet());
    auto *layout=new QVBoxLayout(this);layout->setContentsMargins(10,8,10,8);layout->setSpacing(8);
    m_source=new QLabel;m_source->setObjectName("querySourceBanner");m_source->setWordWrap(true);layout->addWidget(m_source);
    auto *definitions=new QHBoxLayout;definitions->setSpacing(6);m_savedName=new QLabel(tr("Unsaved SQL"));m_savedName->setObjectName("savedQueryName");definitions->addWidget(m_savedName,1);
    m_save=new QPushButton(UiIcons::icon(QStringLiteral("save")),tr("Save definition…"));m_save->setObjectName("saveQueryDefinition");
    m_saveAs=new QPushButton(UiIcons::icon(QStringLiteral("save")),tr("Save as…"));m_saveAs->setObjectName("saveQueryAs");
    m_delete=new QPushButton(UiIcons::icon(QStringLiteral("clear")),tr("Delete saved definition…"));m_delete->setObjectName("deleteSavedQuery");
    for(auto *button:{m_save,m_saveAs,m_delete}){button->setIconSize(QSize(15,15));definitions->addWidget(button);}layout->addLayout(definitions);
    connect(m_save,&QPushButton::clicked,this,[this]{saveDefinition();});connect(m_saveAs,&QPushButton::clicked,this,[this]{saveDefinition(true);});connect(m_delete,&QPushButton::clicked,this,&QueryWorkbench::deleteDefinition);
    auto *splitter=new QSplitter;layout->addWidget(splitter,1);m_schema=new QTreeWidget;m_schema->setHeaderLabel(tr("SQL schema — double-click to insert"));m_schema->setObjectName("querySchema");m_schema->setAccessibleName(tr("Registered SQL tables and columns"));splitter->addWidget(m_schema);
    auto *editor=new QWidget;auto *form=new QVBoxLayout(editor);form->setContentsMargins(6,0,0,0);form->setSpacing(6);
    m_sql=new QPlainTextEdit;m_sql->setObjectName("querySql");m_sql->setAccessibleName(tr("Read-only SQL editor"));m_sql->setTabChangesFocus(true);
    m_sql->setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));
    m_sql->setPlaceholderText(tr("SELECT ... FROM ... WHERE key = :parameter"));
    {
        QPalette sqlPal=m_sql->palette();
        sqlPal.setColor(QPalette::PlaceholderText,QColor(0x64,0x74,0x8B));
        m_sql->setPalette(sqlPal);
    }
    new SqlSyntaxHighlighter(m_sql->document());
    form->addWidget(m_sql,2);
    m_parameters=new QTableWidget(0,3);m_parameters->setObjectName("queryParameters");m_parameters->setAccessibleName(tr("Named parameter declarations"));m_parameters->setHorizontalHeaderLabels({tr("Name after colon"),tr("Type"),tr("Allow NULL")});m_parameters->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);form->addWidget(m_parameters,1);
    auto *parameterButtons=new QHBoxLayout;parameterButtons->setSpacing(6);auto *add=new QPushButton(tr("Add parameter")),*remove=new QPushButton(tr("Remove parameter"));add->setObjectName("addQueryParameter");remove->setObjectName("removeQueryParameter");parameterButtons->addWidget(add);parameterButtons->addWidget(remove);form->addLayout(parameterButtons);connect(add,&QPushButton::clicked,this,[this]{addParameter();});connect(remove,&QPushButton::clicked,this,[this]{if(m_parameters->currentRow()>=0)m_parameters->removeRow(m_parameters->currentRow());});splitter->addWidget(editor);splitter->setStretchFactor(1,3);
    auto *actions=new QHBoxLayout;actions->setSpacing(6);
    m_run=new QPushButton(UiIcons::icon(QStringLiteral("run_macro")),tr("Run / Refresh"));m_run->setObjectName("runQuery");
    m_runChange=new QPushButton(UiIcons::icon(QStringLiteral("edit")),tr("Run as Change…"));m_runChange->setObjectName("runSqlChange");
    m_runChange->setToolTip(tr("Preview INSERT, UPDATE, DELETE or UPSERT in a rolled-back savepoint, review the affected rows, then apply as one undoable change (Ctrl+Shift+Return)."));
    m_runChange->setAccessibleDescription(m_runChange->toolTip());
    m_cancel=new QPushButton(UiIcons::icon(QStringLiteral("stop")),tr("Cancel / Discard result"));m_cancel->setObjectName("cancelQuery");
    m_columns=new QPushButton(UiIcons::icon(QStringLiteral("panels")),tr("Displayed columns…"));m_columns->setObjectName("queryChooseColumns");
    m_copy=new QPushButton(UiIcons::icon(QStringLiteral("copy")),tr("Copy selected values"));m_copy->setObjectName("copyQueryValues");
    for(auto *button:{m_run,m_runChange,m_cancel,m_columns,m_copy}){button->setIconSize(QSize(16,16));actions->addWidget(button);}layout->addLayout(actions);
    auto *exports=new QHBoxLayout;exports->setSpacing(6);
    m_export=new QPushButton(UiIcons::icon(QStringLiteral("export_file")),tr("Export complete result…"));m_export->setObjectName("exportQueryResult");m_export->setIconSize(QSize(15,15));exports->addWidget(m_export);
    auto *refresh=new QPushButton(UiIcons::icon(QStringLiteral("recalc")),tr("Refresh stored data"));refresh->setObjectName("refreshQuerySource");refresh->setIconSize(QSize(15,15));exports->addWidget(refresh);exports->addStretch();layout->addLayout(exports);connect(refresh,&QPushButton::clicked,this,&QueryWorkbench::refreshRequested);connect(m_export,&QPushButton::clicked,this,[this]{const auto target=RelationalExport::destination(this);if(!target.first.isEmpty())exportTo(target.first,target.second);});
    m_grid=new QTableWidget;m_grid->setObjectName("queryResults");m_grid->setAccessibleName(tr("Read-only query result page"));m_grid->setEditTriggers(QAbstractItemView::NoEditTriggers);layout->addWidget(m_grid,2);
    auto *paging=new QHBoxLayout;m_previous=new QPushButton(tr("Previous page"));m_previous->setObjectName("previousQueryPage");m_next=new QPushButton(tr("Next page"));m_next->setObjectName("nextQueryPage");paging->addWidget(m_previous);paging->addWidget(m_next);paging->addStretch();layout->addLayout(paging);m_status=new QLabel(tr("Run one read-only SELECT or CTE. Results are private, frozen and ephemeral."));m_status->setObjectName("queryStatus");m_status->setAccessibleName(tr("SQL execution and result status"));m_status->setWordWrap(true);m_status->setTextInteractionFlags(Qt::TextSelectableByMouse);layout->addWidget(m_status);
    connect(m_run,&QPushButton::clicked,this,&QueryWorkbench::run);connect(m_cancel,&QPushButton::clicked,this,&QueryWorkbench::cancel);connect(m_columns,&QPushButton::clicked,this,&QueryWorkbench::chooseColumns);connect(m_copy,&QPushButton::clicked,this,&QueryWorkbench::copyValues);
    auto *runKey=new QShortcut(QKeySequence(Qt::CTRL|Qt::Key_Return),this);runKey->setContext(Qt::WidgetWithChildrenShortcut);connect(runKey,&QShortcut::activated,m_run,&QPushButton::click);
    connect(m_runChange,&QPushButton::clicked,this,&QueryWorkbench::runChange);
    auto *changeKey=new QShortcut(QKeySequence(Qt::CTRL|Qt::SHIFT|Qt::Key_Return),this);changeKey->setContext(Qt::WidgetWithChildrenShortcut);connect(changeKey,&QShortcut::activated,m_runChange,&QPushButton::click);
    connect(m_next,&QPushButton::clicked,this,[this]{if(m_page.value("next_offset").isDouble()){m_previousPages.append(m_page.value("offset").toInt());page(m_page.value("next_offset").toInt());}});connect(m_previous,&QPushButton::clicked,this,[this]{if(!m_previousPages.isEmpty())page(m_previousPages.takeLast());});
    connect(m_schema,&QTreeWidget::itemExpanded,this,[this](QTreeWidgetItem *node){
        if(node->parent())return;for(int i=0;i<m_schema->topLevelItemCount();++i){auto *other=m_schema->topLevelItem(i);if(other!=node){other->setExpanded(false);qDeleteAll(other->takeChildren());}}
        if(node->childCount())return;for(const auto &entry:m_catalog.value("tables").toArray()){const auto table=entry.toObject();if(table["id"]!=node->data(0,Qt::UserRole+1).toJsonValue())continue;auto *identity=new QTreeWidgetItem(node,{"_dh_row_id (identity)"});identity->setData(0,Qt::UserRole,sqlName(table["name"].toString())+".\"_dh_row_id\"");for(const auto &column:table["columns"].toArray()){const auto col=column.toObject();auto *child=new QTreeWidgetItem(node,{col["name"].toString()+" ("+col["type"].toString()+")"});child->setData(0,Qt::UserRole,sqlName(table["name"].toString())+"."+sqlName(col["name"].toString()));}}
        const auto source=node->data(0,SourceRole).toString();if(source.isEmpty())return;
        const auto column=[node,&source](const QString &name,const QString &label){auto *child=new QTreeWidgetItem(node,{label});child->setData(0,Qt::UserRole,sqlName(source)+"."+sqlName(name));};
        for(const auto &entry:m_catalog.value("sources").toArray())if(entry.toObject()["id"]==node->data(0,Qt::UserRole+1).toJsonValue())
            for(const auto &value:entry.toObject()["columns"].toArray()){const auto name=value.toObject()["name"].toString();column(name,name);}
        column("_row",tr("_row (sheet row)"));column("_errors",tr("_errors (error cells in the row)"));
    });
    m_schema->setContextMenuPolicy(Qt::CustomContextMenu);connect(m_schema,&QTreeWidget::customContextMenuRequested,this,&QueryWorkbench::sourceMenu);
    connect(m_schema,&QTreeWidget::itemDoubleClicked,this,[this](QTreeWidgetItem *item){m_sql->insertPlainText(item->data(0,Qt::UserRole).toString());m_sql->setFocus();});
    connect(m_sql,&QPlainTextEdit::textChanged,this,&QueryWorkbench::draftChanged);connect(m_parameters,&QTableWidget::itemChanged,this,&QueryWorkbench::draftChanged);connect(m_parameters->model(),&QAbstractItemModel::rowsRemoved,this,&QueryWorkbench::draftChanged);connect(m_parameters->model(),&QAbstractItemModel::rowsInserted,this,&QueryWorkbench::draftChanged);
    connect(m_client,&RestClient::configured,this,[this]{++m_generation;++m_pageGeneration;m_job.clear();m_running=false;m_startPending=false;m_result={};m_previewPending=m_awaitingChange=false;m_changeOperation.clear();m_changeState.clear();suspendView();m_info={};setLocked(true);});buttons();
}
QString QueryWorkbench::base()const{return "/v1/workbooks/"+m_info.value("id").toString()+"/queries/jobs";}
void QueryWorkbench::bind(const QJsonObject &info){
    if(m_info.value("id")!=info["id"]){++m_generation;m_job.clear();m_result={};m_running=false;m_startPending=false;m_catalog={};m_schema->clear();m_saved={};m_savedDigest.clear();m_previewPending=m_awaitingChange=false;m_changeOperation.clear();m_changeState.clear();suspendView();}
    else if(m_info.value("state")!=info["state"]){
        // The refresh that follows a committed SQL change keeps its RETURNING rows and summary.
        m_result={};if(m_changeState.isEmpty() || info["state"].toString()!=m_changeState){m_changeState.clear();suspendView();m_status->setText(tr("Stored inputs changed. Rerun explicitly with reviewed parameter values."));}
    }
    m_info=info;m_source->setText(tr("Read-only SQL — %1").arg(QFileInfo(info["path"].toString()).fileName()));m_source->setToolTip(info["path"].toString());m_source->setAccessibleDescription(info["path"].toString());buttons();
}
void QueryWorkbench::setCatalog(const QJsonObject &catalog){
    m_catalog=catalog;m_schema->clear();
    const QIcon tableIcon=UiIcons::icon(QStringLiteral("table"));
    for(const auto &entry:catalog["tables"].toArray()){const auto table=entry.toObject();auto *node=new QTreeWidgetItem(m_schema,{table["name"].toString()});node->setIcon(0,tableIcon);node->setData(0,Qt::UserRole,sqlName(table["name"].toString()));node->setData(0,Qt::UserRole+1,table["id"]);node->setChildIndicatorPolicy(QTreeWidgetItem::ShowIndicator);}
    const QIcon sheetIcon=UiIcons::icon(QStringLiteral("sheet"));
    for(const auto &entry:catalog["sources"].toArray()) {
        const auto source=entry.toObject();const auto name=source["name"].toString();
        auto *node=new QTreeWidgetItem(m_schema,{tr("%1 (sheet)").arg(name)});node->setIcon(0,sheetIcon);
        node->setToolTip(0,tr("Live data from a sheet. Edits in the sheet show up the next time you run a query."));
        node->setData(0,Qt::UserRole,sqlName(name));node->setData(0,Qt::UserRole+1,source["id"]);node->setData(0,SourceRole,name);
        node->setChildIndicatorPolicy(QTreeWidgetItem::ShowIndicator);
    }
}

bool QueryWorkbench::startWithSource(const QString &name){
    if(hasUnsavedDefinition()){m_status->setText(tr("%1 is ready. Double-click it in the schema list to use it in your query.").arg(name));return false;}
    discardDefinition();m_starter=QStringLiteral("SELECT *\nFROM %1\nLIMIT 100").arg(sqlName(name));m_sql->setPlainText(m_starter);m_sql->setFocus(Qt::OtherFocusReason);
    m_status->setText(tr("%1 is ready to query. Run shows its first 100 rows.").arg(name));return true;
}

void QueryWorkbench::sourceMenu(const QPoint &position){
    const auto *item=m_schema->itemAt(position);const auto name=item?item->data(0,SourceRole).toString():QString{};if(name.isEmpty())return;
    const auto id=item->data(0,Qt::UserRole+1);QMenu menu(this);menu.setObjectName("sourceMenu");
    auto *remove=menu.addAction(tr("Stop querying %1").arg(name));remove->setObjectName("removeSourceAction");
    remove->setEnabled(!m_locked && !m_info.value("readonly").toBool() && !m_info.value("repair").toBool());
    connect(remove,&QAction::triggered,this,[this,id]{
        if(!PythonWorkspace::confirmHistoryClear(this,m_info,tr("Removing this name clears Undo history for this workbook. The sheet data stays. Continue?"),QStringLiteral("sourceHistory")))return;
        emit submitRequested({{"action","source_delete"},{"source",id.toJsonValue()}});
    });
    menu.exec(m_schema->viewport()->mapToGlobal(position));
}

void QueryWorkbench::setLocked(bool locked){m_locked=locked;buttons();}
void QueryWorkbench::draftChanged(){++m_editorRevision;m_result={};suspendView();if(!m_job.isEmpty())m_status->setText(tr("SQL or parameter declarations changed. Run explicitly to produce output for this draft."));}
void QueryWorkbench::buttons(){
    m_run->setEnabled(!m_locked && !m_info.isEmpty() && !m_info.value("repair").toBool() && !m_running && !m_closing);m_cancel->setEnabled(!m_job.isEmpty() && !m_startPending);m_columns->setEnabled(!m_result.isEmpty() && !m_closing);m_copy->setEnabled(!m_page.isEmpty() && !m_closing);m_previous->setEnabled(!m_previousPages.isEmpty() && !m_closing);m_next->setEnabled(m_page.value("next_offset").isDouble() && !m_closing);
    const bool writable=!m_locked && !m_info.isEmpty() && !m_info.value("readonly").toBool() && !m_info.value("repair").toBool();m_save->setEnabled(writable);m_saveAs->setEnabled(writable);m_delete->setEnabled(writable && !m_saved.isEmpty());m_export->setEnabled(!m_locked && !m_result.isEmpty() && !m_closing);if(m_runChange)m_runChange->setEnabled(canRunChange());m_savedName->setText(m_saved.isEmpty()?tr("Unsaved SQL"):m_saved.value("name").toString());
}
void QueryWorkbench::addParameter(const QJsonObject &parameter){
    if(m_parameters->rowCount()>=64)return;const int row=m_parameters->rowCount();m_parameters->insertRow(row);m_parameters->setItem(row,0,new QTableWidgetItem(parameter["name"].toString("parameter"+QString::number(row+1))));auto *type=new QComboBox;type->addItems({"text","integer","number","boolean","date","time","datetime"});type->setCurrentText(parameter["type"].toString("text"));type->setAccessibleName(tr("Parameter %1 type").arg(row+1));m_parameters->setCellWidget(row,1,type);auto *nullable=new QCheckBox;nullable->setChecked(parameter["nullable"].toBool());nullable->setAccessibleName(tr("Parameter %1 allows NULL").arg(row+1));m_parameters->setCellWidget(row,2,nullable);connect(type,&QComboBox::currentTextChanged,this,&QueryWorkbench::draftChanged);connect(nullable,&QCheckBox::toggled,this,&QueryWorkbench::draftChanged);
}
QJsonObject QueryWorkbench::definition()const{
    QJsonArray parameters;for(int row=0;row<m_parameters->rowCount();++row)parameters.append(QJsonObject{{"name",m_parameters->item(row,0)->text()},{"type",qobject_cast<QComboBox *>(m_parameters->cellWidget(row,1))->currentText()},{"nullable",qobject_cast<QCheckBox *>(m_parameters->cellWidget(row,2))->isChecked()}});return {{"sql",m_sql->toPlainText()},{"parameters",parameters}};
}
void QueryWorkbench::setDefinition(const QJsonObject &definition){m_sql->setPlainText(definition["sql"].toString());m_parameters->setRowCount(0);for(const auto &parameter:definition["parameters"].toArray())addParameter(parameter.toObject());m_values=definition["defaults"].toObject();m_result={};suspendView();}
void QueryWorkbench::run(){
    if(m_locked || m_running || m_info.isEmpty())return;auto request=definition();const QJsonValue declarations=request.value("parameters");
    if(!m_saved.isEmpty() && request["sql"]==m_saved.value("sql") && request["parameters"]==m_saved.value("parameters")){request={{"query",m_saved.value("id")},{"definition_digest",m_savedDigest}};}
    request["expected_state"]=m_info.value("state");request["job_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);
    const auto parameters=declarations.toArray();if(parameters.isEmpty()){request["values"]=QJsonObject{};start(request);return;}
    QJsonArray fields;for(const auto &parameter:parameters){const auto p=parameter.toObject();fields.append(QJsonObject{{"id",p["name"]},{"name",p["name"]},{"type",p["type"]},{"required",!p["nullable"].toBool()}});}
    RecordInputDialog editor(fields,m_values,this);editor.setObjectName("queryParameterValues");editor.setWindowTitle(tr("Review bound SQL parameters"));editor.explain(tr("Values are bound separately from SQL. Numbers use dot decimals, dates/times use ISO text, and NULL is explicit. These invocation values remain session drafts unless defaults are explicitly saved."));
    editor.applyRequested=[this,&editor,request]()mutable{m_values=editor.values();request["values"]=m_values;editor.pending(true);start(request,&editor);};editor.inspectRequested=[this]{poll();};editor.exec();m_parameterEditor=nullptr;
}
void QueryWorkbench::start(QJsonObject request,QPointer<RecordInputDialog> editor){
    if(m_locked || m_running)return;if(request["expected_state"]!=m_info.value("state")){if(editor)editor->stale(tr("Stored data changed. Close this review and run again."));return;}
    if(!m_job.isEmpty()){
        const auto job=m_job,root=base();m_client->request(root+"/"+job+"/release",{},[this,request,editor,job](QJsonObject,QString error){if(m_job!=job)return;if(!error.isEmpty()){if(editor)editor->error(error);else m_status->setText(error);return;}m_job.clear();start(request,editor);});return;
    }
    m_runRevision=m_editorRevision;m_parameterEditor=editor;m_result={};m_projection={};suspendView();m_job=request["job_id"].toString();m_running=true;m_startPending=true;buttons();m_status->setText(tr("Preparing private query snapshot…"));const auto generation=m_generation;
    m_client->request(base(),request,[this,generation,editor](QJsonObject result,QString error){
        if(generation!=m_generation)return;m_startPending=false;
        if(!error.isEmpty()){
            if(!result.isEmpty() && result["code"].isString()){m_running=false;m_job.clear();if(editor)editor->error(error);m_status->setText(error);buttons();if(m_closing)releaseForClose();return;}
            m_status->setText(tr("Query admission reply unavailable. Inspecting its ID; Cancel remains available."));
            if(editor)editor->unknown(tr("Query admission reply unavailable. Inspect its ID or close this parameter draft and use Cancel."));
        }else{if(editor)editor->accept();}
        buttons();if(m_closing)cancel();else poll();
    });
}
void QueryWorkbench::poll(){
    if(m_job.isEmpty() || m_startPending)return;const auto job=m_job;const auto generation=m_generation;
    m_client->request(base()+"/"+job,{},[this,job,generation](QJsonObject result,QString error){
        if(generation!=m_generation || job!=m_job)return;
        if(!error.isEmpty()){m_status->setText(error);if(m_closing){if(result["code"]=="JOB_NOT_FOUND"){m_job.clear();releaseForClose();}else{m_closing=false;auto done=std::move(m_closeCompletion);if(done)done(error);}}buttons();return;}
        if(result["job_id"].toString()!=job || !result["state"].isString() || !result["generation"].isDouble()){m_status->setText(tr("Invalid query status response. Inspect or cancel the captured job ID."));return;}
        if(m_parameterEditor)m_parameterEditor->accept();
        m_status->setText(tr("%1 — %2 rows processed. Job %3").arg(result["phase"].toString()).arg(result["rows_processed"].toInt()).arg(job));
        if(result["status"]=="running"){QTimer::singleShot(80,this,&QueryWorkbench::poll);return;}terminal(result);
    },false);
}
static QString skippedErrors(const QJsonArray &sources){
    QStringList parts;for(const auto &entry:sources){const auto source=entry.toObject();if(source["count"].toInt()>0)parts.append(QStringLiteral("%1: %L2").arg(source["name"].toString()).arg(source["count"].toInt()));}
    return parts.isEmpty()?QString{}:QLatin1Char(' ')+QueryWorkbench::tr("Cells with errors read as empty: %1.").arg(parts.join(QStringLiteral(", ")));
}
void QueryWorkbench::terminal(const QJsonObject &status){
    if(status["status"]=="completed" && (status["state"]!=m_info.value("state") || m_runRevision!=m_editorRevision)){auto stale=status;stale["status"]="stale";stale.remove("result");terminal(stale);return;}
    m_running=false;m_result=status["status"]=="completed"?status["result"].toObject():QJsonObject{};
    if(!m_result.isEmpty()){m_result["state"]=status["state"];m_result["generation"]=status["generation"];m_status->setText(tr("Complete: %1 rows, %2 values. SQL results are read-only; column aliases do not imply types.").arg(m_result.value("row_count").toInt()).arg(m_result.value("value_count").toInt())+skippedErrors(m_result.value("source_errors").toArray()));if(isVisible() && !m_closing)page();}
    else{m_status->setText(status["status"].toString()+": "+status["error"].toObject()["message"].toString());suspendView();}
    buttons();if(m_closing)releaseForClose();
}
void QueryWorkbench::page(int offset){
    if(m_result.isEmpty() || m_result.value("state")!=m_info.value("state") || m_job.isEmpty())return;const auto generation=++m_pageGeneration;const auto job=m_job;const auto state=m_info.value("state");
    QJsonObject request{{"offset",offset},{"preview",true},{"limit",qMin(128,2048/qMax(1,m_projection.isEmpty()?16:int(m_projection.size())))},{"expected_state",state}};if(!m_projection.isEmpty())request["columns"]=m_projection;
    m_client->request(base()+"/"+job+"/page",request,[this,generation,job,state,offset](QJsonObject result,QString error){
        if(generation!=m_pageGeneration || job!=m_job || state!=m_info.value("state"))return;if(!error.isEmpty()){m_status->setText(error);m_result={};suspendView();buttons();return;}
        const auto columns=result["columns"].toArray(),rows=result["rows"].toArray();
        bool valid=result["job_id"].toString()==job && result["state"]==state && result["generation"]==m_result.value("generation") && !columns.isEmpty() && columns.size()<=256 && rows.size()<=128 && columns.size()*rows.size()<=2048;
        for(const auto &row:rows)valid=valid && row.isObject() && row.toObject()["values"].isArray() && row.toObject()["values"].toArray().size()==columns.size();
        if(!valid){m_status->setText(tr("Invalid or mismatched query page response; no result displayed."));return;}
        const auto charge=3*(QJsonDocument(m_catalog).toJson(QJsonDocument::Compact).size()+QJsonDocument(result).toJson(QJsonDocument::Compact).size()+QJsonDocument(m_result).toJson(QJsonDocument::Compact).size())+512*rows.size()*columns.size();if(charge>16*1024*1024){m_status->setText(tr("Choose fewer columns to stay within the desktop cache budget."));return;}
        m_page=result;m_page["offset"]=offset;m_grid->clear();m_grid->setRowCount(rows.size());m_grid->setColumnCount(columns.size());QStringList labels;for(const auto &col:columns)labels.append(QString::number(col.toObject()["id"].toString().toInt()+1)+": "+col.toObject()["name"].toString());m_grid->setHorizontalHeaderLabels(labels);
        for(int r=0;r<rows.size();++r){const auto row=rows[r].toObject();for(int c=0;c<columns.size();++c){const bool omitted=row["omitted_columns"].toArray().contains(columns[c].toObject()["id"]);auto *cell=new QTableWidgetItem(resultText(row["values"].toArray()[c])+(omitted?"…":""));cell->setFlags(cell->flags()&~Qt::ItemIsEditable);cell->setToolTip(omitted?tr("Text preview. Copy retrieves the full frozen value."):tr("Read-only result row %1; no editable record identity.").arg(row["row"].toInt()+1));m_grid->setItem(r,c,cell);}}buttons();
    });
}
void QueryWorkbench::suspendView(){++m_pageGeneration;m_page={};m_grid->setRowCount(0);m_grid->setColumnCount(0);m_previousPages.clear();buttons();}
void QueryWorkbench::resumeView(){if(!m_result.isEmpty() && !m_running)page();}
QJsonObject QueryWorkbench::cacheMetrics()const{return {{"estimated_bytes",3*(QJsonDocument(m_page).toJson(QJsonDocument::Compact).size()+QJsonDocument(m_result).toJson(QJsonDocument::Compact).size())+512*m_grid->rowCount()*m_grid->columnCount()},{"loaded_values",m_grid->rowCount()*m_grid->columnCount()}};}
void QueryWorkbench::chooseColumns(){
    if(m_result.isEmpty())return;QDialog dialog(this);dialog.setWindowTitle(tr("Displayed result columns"));QVBoxLayout layout(&dialog);QListWidget list;for(int i=0;i<m_result.value("columns").toArray().size();++i){const auto col=m_result.value("columns").toArray()[i].toObject();auto *item=new QListWidgetItem(QString::number(i+1)+": "+col["name"].toString(),&list);item->setFlags(item->flags()|Qt::ItemIsUserCheckable);item->setCheckState((m_projection.isEmpty()?i<16:m_projection.contains(col["id"]))?Qt::Checked:Qt::Unchecked);item->setData(Qt::UserRole,col["id"]);}layout.addWidget(&list);QDialogButtonBox buttons(QDialogButtonBox::Ok|QDialogButtonBox::Cancel);layout.addWidget(&buttons);connect(&buttons,&QDialogButtonBox::accepted,&dialog,&QDialog::accept);connect(&buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);if(dialog.exec()!=QDialog::Accepted)return;QJsonArray selected;for(int i=0;i<list.count();++i)if(list.item(i)->checkState()==Qt::Checked)selected.append(list.item(i)->data(Qt::UserRole).toJsonValue());if(selected.isEmpty())return;m_projection=selected;m_previousPages.clear();page();
}
void QueryWorkbench::copyValues(){
    const auto ranges=m_grid->selectedRanges();if(ranges.size()!=1 || m_page.isEmpty())return;const auto range=ranges.first();const auto job=m_job;const auto state=m_info.value("state");QJsonArray columns;for(int c=range.leftColumn();c<=range.rightColumn();++c)columns.append(m_page.value("columns").toArray()[c].toObject()["id"]);
    m_client->request(base()+"/"+job+"/page",{{"offset",m_page.value("offset").toInt()+range.topRow()},{"limit",range.rowCount()},{"columns",columns},{"expected_state",state}},[this,job,state](QJsonObject result,QString error){if(job!=m_job || state!=m_info.value("state"))return;if(!error.isEmpty()){emit issue(error);return;}QJsonArray values;QStringList lines;for(const auto &row:result["rows"].toArray()){const auto fields=row.toObject()["values"].toArray();values.append(fields);QStringList line;for(const auto &field:fields)line.append(field.isNull()?QString{}:resultText(field));lines.append(line.join('\t'));}auto *mime=new QMimeData;mime->setData("application/x-datahorizon-table-values",QJsonDocument(QJsonObject{{"version",1},{"rows",values}}).toJson(QJsonDocument::Compact));mime->setText(lines.join('\n'));QApplication::clipboard()->setMimeData(mime);});
}
void QueryWorkbench::cancel(){
    if(m_job.isEmpty() || m_startPending)return;const auto job=m_job;m_client->request(base()+"/"+job+"/cancel",{},[this,job](QJsonObject result,QString error){if(job!=m_job)return;if(!error.isEmpty()){m_status->setText(error);if(result["code"]=="JOB_NOT_FOUND"){m_job.clear();m_running=false;m_result={};suspendView();if(m_closing)releaseForClose();}return;}if(result["status"]=="running")poll();else terminal(result);});
}
void QueryWorkbench::closeJob(std::function<void(QString)> completion){m_closing=true;m_closeCompletion=std::move(completion);buttons();if(m_startPending)return;if(m_job.isEmpty())releaseForClose();else cancel();}
void QueryWorkbench::releaseForClose(){
    if(m_job.isEmpty()){m_running=false;m_closing=false;auto done=std::move(m_closeCompletion);buttons();if(done)done({});return;}
    const auto job=m_job;m_client->request(base()+"/"+job+"/release",{},[this,job](QJsonObject result,QString error){if(job!=m_job)return;if(error.isEmpty() || result["code"]=="JOB_NOT_FOUND"){m_job.clear();m_result={};suspendView();error.clear();}m_closing=false;auto done=std::move(m_closeCompletion);buttons();if(done)done(error);});
}

// ---- Managed SQL change: preview -> review -> sql_execute -> receipt ------
// docs/design/managed-sql-plan.md §5.4. The preview never commits or runs hooks;
// Apply submits the reviewed statement through the shared managed operation path.

namespace {
// NULL, empty text and an absent side (insert "before" / delete "after") stay visibly distinct.
QTableWidgetItem *changeValueItem(const QJsonValue &value){
    auto *item=new QTableWidgetItem;item->setFlags(item->flags()&~Qt::ItemIsEditable);
    if(value.isUndefined()){item->setData(Qt::UserRole,QStringLiteral("absent"));return item;}
    const bool null=value.isNull(),empty=value.isString() && value.toString().isEmpty();
    if(null || empty){
        item->setText(null?QStringLiteral("NULL"):QObject::tr("(empty text)"));
        QFont font=item->font();font.setItalic(true);item->setFont(font);item->setForeground(QColor(0x64,0x74,0x8B));
        item->setToolTip(null?QObject::tr("SQL NULL: no value"):QObject::tr("Empty text: a stored value, distinct from NULL"));
        item->setData(Qt::UserRole,null?QStringLiteral("null"):QStringLiteral("empty"));return item;
    }
    item->setText(resultText(value));item->setToolTip(item->text());item->setData(Qt::UserRole,QStringLiteral("value"));return item;
}
// Explicit English plurals: untranslated %n would print a literal "row(s)".
QString countText(int count,const QString &noun){return QStringLiteral("%1 %2%3").arg(count).arg(noun,count==1?QString():QStringLiteral("s"));}
QTableWidgetItem *changeTextItem(const QString &text){auto *item=new QTableWidgetItem(text);item->setFlags(item->flags()&~Qt::ItemIsEditable);return item;}
QString changeErrorText(const QJsonObject &body,const QString &fallback){
    auto message=body.value("message").toString();if(message.isEmpty())message=fallback;
    const auto code=body.value("code").toString();return code.isEmpty()?message:QStringLiteral("%1 (%2)").arg(message,code);
}
}

bool QueryWorkbench::canRunChange()const{
    return !m_locked && !m_info.isEmpty() && !m_info.value("readonly").toBool() && !m_info.value("repair").toBool() && !m_running && !m_closing && !hasPendingChange() && !m_sql->toPlainText().trimmed().isEmpty();
}
QString QueryWorkbench::columnName(const QString &table,const QString &column)const{
    for(const auto &entry:m_catalog.value("tables").toArray()){const auto t=entry.toObject();if(t["id"].toString()!=table)continue;for(const auto &c:t["columns"].toArray())if(c.toObject()["id"].toString()==column)return c.toObject()["name"].toString();}
    return column;
}
void QueryWorkbench::runChange(){
    if(!canRunChange())return;
    const auto draft=definition();const auto parameters=draft["parameters"].toArray();
    QJsonObject request{{"sql",draft["sql"]},{"parameters",parameters},{"values",QJsonObject{}},{"sample_limit",20}};
    if(!parameters.isEmpty()){
        // Same typed parameter prompt as Run / Refresh; values stay session drafts.
        QJsonArray fields;for(const auto &parameter:parameters){const auto p=parameter.toObject();fields.append(QJsonObject{{"id",p["name"]},{"name",p["name"]},{"type",p["type"]},{"required",!p["nullable"].toBool()}});}
        const auto info=m_info;const auto revision=m_editorRevision;bool reviewed=false;
        RecordInputDialog editor(fields,m_values,this);editor.setObjectName("sqlChangeParameterValues");editor.setWindowTitle(tr("Review bound SQL change parameters"));
        editor.explain(tr("Values are bound separately from SQL. Numbers use dot decimals, dates/times use ISO text, and NULL is explicit. A rolled-back preview of the affected rows follows; nothing is stored until you choose Apply Change."));
        editor.applyRequested=[&editor,&reviewed]{reviewed=true;editor.accept();};editor.exec();
        if(!reviewed)return;
        m_values=editor.values();request["values"]=m_values;
        if(info!=m_info || revision!=m_editorRevision || !canRunChange()){const auto message=tr("SQL or stored data changed while parameters were reviewed. Run as Change again.");m_status->setText(message);emit issue(message);return;}
    }
    previewChange(request);
}
void QueryWorkbench::previewChange(QJsonObject request){
    if(!canRunChange())return;
    const auto info=m_info;const auto revision=m_editorRevision;const auto generation=m_generation;request["expected_state"]=info["state"];
    m_previewPending=true;m_result={};suspendView();m_status->setText(tr("Previewing SQL change in a rolled-back savepoint…"));emit busyRequested(true);
    m_client->request("/v1/workbooks/"+info["id"].toString()+"/sql/preview",request,[this,info,revision,generation,request](QJsonObject result,QString error){
        emit busyRequested(false);if(generation!=m_generation || info["id"]!=m_info.value("id"))return;m_previewPending=false;
        auto fail=[this](const QString &message){m_status->setText(message);buttons();emit issue(message);};
        if(!error.isEmpty()){fail(tr("SQL change preview failed: %1 Stored data is unchanged.").arg(changeErrorText(result,error)));return;}
        if(!result["review_digest"].isString() || result["review_digest"].toString().isEmpty() || !result["summary"].isObject() || result["state"]!=info["state"]){fail(tr("Invalid SQL change preview response. Nothing was applied."));return;}
        if(info["state"]!=m_info.value("state") || revision!=m_editorRevision){fail(tr("SQL or stored data changed during preview. Nothing was applied; run as change again."));return;}
        m_status->setText(tr("Review the SQL change preview. Nothing is stored until Apply Change."));buttons();
        if(!reviewChange(result)){m_status->setText(tr("SQL change cancelled. Stored data is unchanged; the SQL draft is retained."));buttons();return;}
        if(info!=m_info || revision!=m_editorRevision || !canRunChange()){fail(tr("SQL, stored data or workbook access changed during review. Nothing was applied; run as change again."));return;}
        const QJsonObject operation{{"action","sql_execute"},{"sql",request["sql"]},{"parameters",request["parameters"]},{"values",request["values"]},{"review_digest",result["review_digest"]},{"workbook",info["id"]},{"expected_state",info["state"]}};
        m_awaitingChange=true;buttons();m_status->setText(tr("Applying the reviewed SQL change. Required Python rules and event bindings run now…"));
        emit submitRequested(operation);
    });
}
bool QueryWorkbench::reviewChange(const QJsonObject &preview){
    const auto summary=preview["summary"].toObject();const auto tables=summary["tables"].toArray();const auto samples=preview["samples"].toArray();const bool canApply=preview["can_apply"].toBool();
    QDialog review(this);review.setObjectName("sqlChangeReview");review.setWindowTitle(tr("Review SQL Change"));review.resize(860,580);auto *layout=new QVBoxLayout(&review);
    auto *headline=new QLabel(tr("%1 will change: %2 inserted, %3 updated, %4 deleted.").arg(countText(summary["net_rows"].toInt(),tr("net row"))).arg(summary["inserted"].toInt()).arg(summary["updated"].toInt()).arg(summary["deleted"].toInt()));
    headline->setObjectName("sqlChangeHeadline");QFont strong=headline->font();strong.setBold(true);headline->setFont(strong);layout->addWidget(headline);
    QStringList notes{tr("Preview ran in a rolled-back savepoint; nothing was stored. Required Python rules and event bindings did not run and will run on Apply, so they may still reject or adjust this change.")};
    for(const auto &line:preview["report"].toArray())if(line.isString() && !line.toString().isEmpty())notes.append(line.toString());
    if(!canApply)notes.append(tr("Apply is blocked for this statement. Review the report above."));
    auto *notice=new QLabel(notes.join('\n'));notice->setObjectName("sqlChangePreviewNotice");notice->setWordWrap(true);notice->setTextInteractionFlags(Qt::TextSelectableByMouse);
    notice->setStyleSheet(QStringLiteral("QLabel{background-color:#FFFBEB;color:#78350F;border:1px solid #FCD34D;border-radius:6px;padding:6px 10px;}"));layout->addWidget(notice);
    auto *perTable=new QTableWidget(int(tables.size()),5);perTable->setObjectName("sqlChangeSummary");perTable->setAccessibleName(tr("Rows changed per table"));perTable->setHorizontalHeaderLabels({tr("Table"),tr("Inserted"),tr("Updated"),tr("Deleted"),tr("Net rows")});perTable->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);perTable->verticalHeader()->hide();perTable->setEditTriggers(QAbstractItemView::NoEditTriggers);
    for(int row=0;row<tables.size();++row){
        const auto t=tables[row].toObject();perTable->setItem(row,0,changeTextItem(t["table_name"].toString(t["table_id"].toString())));
        int col=1;for(const char *key:{"inserted","updated","deleted","net_rows"}){auto *count=changeTextItem(QString::number(t[QLatin1String(key)].toInt()));count->setTextAlignment(Qt::AlignRight|Qt::AlignVCenter);perTable->setItem(row,col++,count);}
    }
    perTable->setMaximumHeight(qMin(200,40+28*int(tables.size())));layout->addWidget(perTable);
    // One row per changed column: an update lists only differing columns; insert/delete list the whole row.
    auto *diff=new QTableWidget(0,6);diff->setObjectName("sqlChangeSamples");diff->setAccessibleName(tr("Sample rows before and after the change"));diff->setHorizontalHeaderLabels({tr("Table"),tr("Row"),tr("Change"),tr("Column"),tr("Before"),tr("After")});diff->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);diff->verticalHeader()->hide();diff->setEditTriggers(QAbstractItemView::NoEditTriggers);
    // The review tables are read-only. Keep arrows for cell navigation and
    // let Tab and Shift+Tab move between tables and the decision buttons.
    perTable->setTabKeyNavigation(false);
    diff->setTabKeyNavigation(false);
    constexpr int maxDiffRows=2000;
    for(const auto &entry:samples){
        const auto sample=entry.toObject();const auto table=sample["table_id"].toString();const auto op=sample["op"].toString();const auto before=sample["before"].toObject(),after=sample["after"].toObject();
        QStringList keys;for(const auto &t:m_catalog.value("tables").toArray())if(t.toObject()["id"].toString()==table)for(const auto &c:t.toObject()["columns"].toArray())keys.append(c.toObject()["id"].toString());
        for(const auto &key:before.keys()+after.keys())if(!keys.contains(key))keys.append(key);
        const QString change=op=="insert"?tr("Insert"):op=="delete"?tr("Delete"):op=="update"?tr("Update"):op;
        for(const auto &key:keys){
            if(diff->rowCount()>=maxDiffRows)break;
            if(!before.contains(key) && !after.contains(key))continue;
            if(op=="update" && before.value(key)==after.value(key))continue;
            const int row=diff->rowCount();diff->insertRow(row);
            diff->setItem(row,0,changeTextItem(sample["table_name"].toString(table)));diff->setItem(row,1,changeTextItem(sample["row_id"].isString()?sample["row_id"].toString():resultText(sample["row_id"])));diff->setItem(row,2,changeTextItem(change));diff->setItem(row,3,changeTextItem(columnName(table,key)));
            diff->setItem(row,4,changeValueItem(before.contains(key)?before.value(key):QJsonValue(QJsonValue::Undefined)));diff->setItem(row,5,changeValueItem(after.contains(key)?after.value(key):QJsonValue(QJsonValue::Undefined)));
        }
    }
    auto *sampleNote=new QLabel(samples.isEmpty()?tr("No sample rows: the statement changes no stored rows."):tr("Showing %1. NULL and (empty text) appear in italics; they are different stored values.").arg(countText(int(samples.size()),tr("sample row"))));sampleNote->setObjectName("sqlChangeSampleNote");sampleNote->setWordWrap(true);layout->addWidget(sampleNote);layout->addWidget(diff,1);
    // Create the default Cancel button first. Otherwise tabbing into the
    // button box can skip Apply Change and return straight to Cancel.
    auto *buttons=new QDialogButtonBox;
    auto *cancel=buttons->addButton(QDialogButtonBox::Cancel);cancel->setObjectName("cancelSqlChange");cancel->setAutoDefault(true);cancel->setDefault(true);
    auto *apply=buttons->addButton(tr("Apply Change"),QDialogButtonBox::AcceptRole);apply->setObjectName("applySqlChange");apply->setEnabled(canApply);apply->setAutoDefault(false);
    layout->addWidget(buttons);
    connect(buttons,&QDialogButtonBox::accepted,&review,&QDialog::accept);connect(buttons,&QDialogButtonBox::rejected,&review,&QDialog::reject);cancel->setFocus();
    const int outcome=m_changeReviewHandler?m_changeReviewHandler(review):review.exec();
    return outcome==QDialog::Accepted && canApply;
}
void QueryWorkbench::showReturning(const QJsonObject &returning){
    const auto columns=returning["columns"].toArray(),rows=returning["rows"].toArray();if(columns.isEmpty() || columns.size()>256)return;
    const int count=int(qMin<qsizetype>(rows.size(),1000));m_grid->clear();m_grid->setColumnCount(int(columns.size()));m_grid->setRowCount(count);
    QStringList labels;for(const auto &column:columns)labels.append(column.isObject()?column.toObject()["name"].toString():column.toString());m_grid->setHorizontalHeaderLabels(labels);
    for(int r=0;r<count;++r){
        const auto row=rows[r];const auto values=row.isObject()?row.toObject()["values"].toArray():row.toArray();
        for(int c=0;c<columns.size();++c){auto *cell=changeValueItem(c<values.size()?values[c]:QJsonValue(QJsonValue::Undefined));if(cell->toolTip().isEmpty())cell->setToolTip(tr("RETURNING row %1 of the applied SQL change").arg(r+1));m_grid->setItem(r,c,cell);}
    }
}
bool QueryWorkbench::changeReceipt(const QJsonObject &receipt){
    if(m_changeOperation.isEmpty() || receipt["operation_id"].toString()!=m_changeOperation)return false;
    const auto outcome=receipt["outcome"].toString();
    if(outcome=="committed"){
        m_changeOperation.clear();m_changeState=receipt["state"].toString();m_result={};suspendView();
        const auto summary=receipt["sql_summary"].toObject();
        auto text=tr("SQL change applied: %1 (%2 inserted, %3 updated, %4 deleted). Undo reverses it as one step.").arg(countText(summary["net_rows"].toInt(),tr("net row"))).arg(summary["inserted"].toInt()).arg(summary["updated"].toInt()).arg(summary["deleted"].toInt());
        if(receipt["returning"].isObject()){const auto returning=receipt["returning"].toObject();showReturning(returning);text+=' '+tr("%1 shown below.").arg(countText(m_grid->rowCount(),tr("RETURNING row")));if(returning["truncated"].toBool())text+=' '+tr("RETURNING output was truncated.");}
        m_status->setText(text);buttons();emit refreshRequested();
    }else if(outcome=="rolled_back" || outcome=="rejected"){
        m_changeOperation.clear();const auto message=(outcome=="rejected"?tr("SQL change rejected: %1"):tr("SQL change rolled back: %1")).arg(changeErrorText(receipt,tr("No reason was reported.")));
        m_status->setText(message+' '+tr("Stored data is unchanged; the SQL draft is retained."));buttons();emit issue(message);
    }else m_status->setText(tr("SQL change outcome unknown. Reconcile operation %1 before another change; the SQL draft is retained.").arg(m_changeOperation));
    buttons();return true;
}
