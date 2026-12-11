// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include "restclient.h"

#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDockWidget>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QList>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QString>
#include <QTreeWidget>
#include <QUrl>
#include <QVBoxLayout>
#include <functional>

/**
 * @brief Validation, internal location parsing, and hyperlink navigation safety helpers (format v14).
 * @ingroup desktop_grid
 *
 * Implements client-side validation mirroring native format v14 attachment rules,
 * explicit confirmation before launching external `http`/`https`/`mailto` links,
 * and inert handling of stored-only `file`/UNC targets.
 */
namespace CellAttachments {

/// Result of client-side hyperlink validation.
struct HyperlinkValidation {
    bool valid = false;
    QString targetKind;
    QString message;
};

/// Parsed internal workbook hyperlink location (cell/range or defined name).
struct ParsedLocation {
    bool isRange = false;
    QString sheetName;
    int r1 = 0;
    int c1 = 0;
    int r2 = 0;
    int c2 = 0;
    QString definedName;
};

/// Callback signature for launching verified external URLs (injectable for automated tests).
using ExternalUrlOpener = std::function<bool(const QUrl &)>;

/// Infers `url`, `mailto`, `file`, or `location` from @p target; returns empty string for empty or unsafe schemes.
QString inferHyperlinkKind(const QString &target);

/// Validates @p targetKind, @p target, @p display, and @p tooltip against native format v14 rules.
HyperlinkValidation validateHyperlink(const QString &targetKind,
                                      const QString &target,
                                      const QString &display = {},
                                      const QString &tooltip = {});

/// Parses an internal workbook location such as `Sheet2!A1`, `'My Sheet'!B2:D5`, `A1`, or a defined name.
ParsedLocation parseInternalLocation(const QString &target);

/// Overrides the external URL launcher (pass an empty function to restore `QDesktopServices::openUrl`).
void setExternalUrlOpener(ExternalUrlOpener opener);

/// Launches @p url via the configured opener (`QDesktopServices::openUrl` by default).
bool openExternalUrl(const QUrl &url);

/**
 * @brief Shows a modal confirmation displaying the exact target string before opening an external link.
 *
 * Returns `true` only when the user explicitly confirms and the opener succeeds.
 */
bool confirmAndOpenExternalLink(QWidget *parent, const QString &targetKind, const QString &target);

/**
 * @brief Shows an informational safety notice for stored-only `file`/UNC hyperlink targets.
 *
 * Never launches the path automatically.
 */
void showFileLinkSafetyNotice(QWidget *parent, const QString &target);

} // namespace CellAttachments

/**
 * @brief Modal dialog for creating, editing, or removing a cell hyperlink (`Insert -> Link...`).
 * @ingroup desktop_grid
 */
class HyperlinkDialog : public QDialog {
    Q_OBJECT
public:
    explicit HyperlinkDialog(const QString &cellAddress,
                             const QJsonObject &existing = {},
                             bool cellIsBlank = false,
                             QWidget *parent = nullptr);

    QString targetKind() const;
    QString target() const;
    QString tooltip() const;
    QString displayText() const;
    bool writeDisplayIfBlank() const;
    bool removeRequested() const { return m_removeRequested; }

    /// Builds a `hyperlink_set` or `hyperlink_delete` operation payload for `(sheet, row1, col1)`.
    QJsonObject savePayload(const QString &sheet, int row1, int col1) const;

private:
    void updateValidation();
    void updateTargetPlaceholder();

    bool m_editingExisting = false;
    bool m_cellIsBlank = false;
    bool m_removeRequested = false;
    QComboBox *m_kind = nullptr;
    QLineEdit *m_target = nullptr;
    QLabel *m_validationLabel = nullptr;
    QLineEdit *m_tooltip = nullptr;
    QLineEdit *m_display = nullptr;
    QCheckBox *m_writeDisplay = nullptr;
    QPushButton *m_ok = nullptr;
    QPushButton *m_remove = nullptr;
};

/**
 * @brief Dockable side panel listing active-sheet comments and editing the selected cell's thread.
 * @ingroup desktop_grid
 *
 * Reads full comment threads via `POST /v1/workbooks/{id}/attachments` with workbook/sheet/state
 * generation fencing and emits managed operation payloads for `MainWindow::submit()`.
 */
class CommentsPanel : public QDockWidget {
    Q_OBJECT
public:
    explicit CommentsPanel(RestClient *client, QWidget *parent = nullptr);

    /// Binds the panel to a workbook, active sheet, state token, and read-only flag.
    void bind(const QString &workbookId,
              const QString &sheetId,
              const QString &sheetName,
              const QString &state,
              bool readonly);

    /// Clears the bound workbook and resets the comment list and thread view.
    void clear();

    /// Updates busy/locked state while an operation or non-sheet view is active.
    void setBusy(bool busy);

    /// Selects the active cell `(row1, col1)` (1-based) to display its thread and composer.
    void setActiveCell(int row1, int col1);

    /// Fetches all comment threads for the currently bound sheet over REST.
    void refresh();

    /// Focuses the reply/add-comment composer input.
    void focusComposer();

    /// Clears the composer text after a committed `comment_add` operation.
    void clearComposer();

    bool isLoading() const { return m_loading; }
    int commentCount() const { return int(m_threads.size()); }
    int activeRow() const { return m_activeRow; }
    int activeCol() const { return m_activeCol; }
    QJsonObject activeThread() const;

signals:
    /// Emitted when the user selects a comment item in the sheet list to jump to its cell.
    void navigateToCell(int row1, int col1);
    /// Emitted when the user triggers a managed comment mutation (`comment_add`, `comment_edit`, `comment_delete`, `comment_resolve`).
    void operationRequested(QJsonObject operation);
    /// Emitted when the service reports a stale workbook state while listing comments.
    void staleState();
    /// Emitted after the active sheet's comment catalog finishes loading.
    void commentsLoaded();

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    struct ThreadRecord {
        int row = 0;
        int col = 0;
        QJsonObject payload;
    };

    static quint64 cellKey(int row1, int col1) {
        return (quint64(quint32(row1)) << 32) | quint32(col1);
    }

    void fetchPage(quint64 generation,
                   quint64 clientGeneration,
                   const QString &workbook,
                   const QString &sheet,
                   const QString &state,
                   const QJsonObject &afterCursor,
                   QList<ThreadRecord> accumulated,
                   int pageCount);
    void fetchSingleActiveCell(quint64 generation,
                               quint64 clientGeneration,
                               const QString &workbook,
                               const QString &sheet,
                               const QString &state,
                               int row1,
                               int col1);
    void rebuildList();
    void rebuildThreadView();
    void updateWriteControls();
    void submitComposer();
    void toggleResolveActive();
    void deleteActiveThread();
    bool canWrite() const;

    RestClient *m_client = nullptr;
    QString m_workbook;
    QString m_sheet;
    QString m_sheetName;
    QString m_state;
    bool m_readonly = true;
    bool m_busy = false;
    bool m_loading = false;
    bool m_loadedForBinding = false;
    bool m_truncated = false;
    bool m_syncingListSelection = false;
    quint64 m_generation = 0;
    int m_activeRow = 1;
    int m_activeCol = 1;
    QString m_editingEntryId;
    QList<ThreadRecord> m_orderedThreads;
    QHash<quint64, QJsonObject> m_threads;

    QCheckBox *m_showResolved = nullptr;
    QLabel *m_countLabel = nullptr;
    QTreeWidget *m_list = nullptr;
    QLabel *m_cellHeader = nullptr;
    QPushButton *m_resolveButton = nullptr;
    QPushButton *m_deleteThreadButton = nullptr;
    QScrollArea *m_threadScroll = nullptr;
    QWidget *m_threadContainer = nullptr;
    QVBoxLayout *m_threadLayout = nullptr;
    QLineEdit *m_authorEdit = nullptr;
    QPlainTextEdit *m_composer = nullptr;
    QPushButton *m_submitButton = nullptr;
    QLabel *m_statusLabel = nullptr;
};
