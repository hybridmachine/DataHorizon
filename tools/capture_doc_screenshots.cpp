// SPDX-License-Identifier: GPL-3.0-only
// Deterministic high-DPI screenshot capture driver for DataHorizon user docs.
#include "mainwindow.h"
#include "pythonworkspace.h"
#include "chartlayer.h"

#include <QAction>
#include <QApplication>
#include <QDialog>
#include <QDir>
#include <QDockWidget>
#include <QElapsedTimer>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QPainter>
#include <QProcess>
#include <QPushButton>
#include <QSignalSpy>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <QTreeWidget>
#include <iostream>
#include <stdexcept>

static void require(bool ok, const char *msg) {
    if (!ok) throw std::runtime_error(msg);
}

template <class Pred>
static void waitFor(Pred pred, const char *msg, int timeoutMs = 15000) {
    QElapsedTimer t;
    t.start();
    while (!pred() && t.elapsed() < timeoutMs) {
        QTest::qWait(15);
    }
    require(pred(), msg);
}

static void saveGrab(QWidget *w, const QString &path) {
    QCoreApplication::processEvents();
    QTest::qWait(120);
    w->repaint();
    QCoreApplication::processEvents();
    const QPixmap pm = w->grab();
    require(!pm.isNull() && pm.save(path), qPrintable("Failed saving " + path));
    std::cout << "Captured " << path.toStdString() << " (" << pm.width() << "x" << pm.height() << ")\n";
}

static void saveWithOverlay(QWidget *bg, QWidget *overlay, const QString &path) {
    QCoreApplication::processEvents();
    QTest::qWait(120);
    bg->repaint();
    overlay->repaint();
    QCoreApplication::processEvents();
    QPixmap base = bg->grab();
    QPixmap dlg = overlay->grab();
    require(!base.isNull() && !dlg.isNull(), "Overlay grab failed");
    const qreal dpr = base.devicePixelRatio();
    QPainter p(&base);
    p.fillRect(QRectF(QPointF(0, 0), QSizeF(base.size()) / dpr), QColor(15, 23, 42, 70));
    const QSizeF baseLogical = QSizeF(base.size()) / dpr;
    const QSizeF dlgLogical = QSizeF(dlg.size()) / dpr;
    const QPointF pos((baseLogical.width() - dlgLogical.width()) / 2.0,
                      qMax(48.0, (baseLogical.height() - dlgLogical.height()) / 2.5));
    // Subtle drop shadow
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(15, 23, 42, 42));
    p.drawRoundedRect(QRectF(pos + QPointF(0, 8), dlgLogical), 10, 10);
    p.drawPixmap(pos, dlg);
    p.end();
    require(base.save(path), qPrintable("Failed saving overlay " + path));
    std::cout << "Captured " << path.toStdString() << " (" << base.width() << "x" << base.height() << ")\n";
}

void captureViewGuide(const QString &outDir);  // capture_view_screenshots.cpp

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    const QString part = argc > 2 ? QString::fromLocal8Bit(argv[2]) : QStringLiteral("all");
    if (argc < 2 || !QStringList{"all", "views"}.contains(part)) {
        std::cerr << "Usage: doc_screenshots <output-img-dir> [all|views]\n";
        return 2;
    }
    const QString outDir = QString::fromLocal8Bit(argv[1]);
    QDir().mkpath(outDir);
    if (part == "views") {
        try {
            captureViewGuide(outDir);
            return 0;
        } catch (const std::exception &e) {
            std::cerr << "Error: " << e.what() << "\n";
            return 1;
        }
    }

    QTemporaryDir temp;
    // cppcheck-suppress throwInEntryPoint ; a failure must stop the tool
    require(temp.isValid(), "Temporary directory failed");

    // Pre-create Supplies.dhwb via examples/supplies_workspace.py so it has real
    // workbook Python code, macro declaration, event rule, and Workbook Names.
    const QString suppliesPath = temp.filePath("Supplies.dhwb");
    QString activationKey;
    {
        QProcess py;
        QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
        env.insert("PYTHONPATH", QStringLiteral(DATAHORIZON_SERVICE_DIR));
        py.setProcessEnvironment(env);
        const QString script = QDir(QStringLiteral(DATAHORIZON_SERVICE_DIR)).filePath("../examples/supplies_workspace.py");
        py.start(QStringLiteral(DATAHORIZON_PYTHON), {script, "create", suppliesPath});
        require(py.waitForFinished(30000) && py.exitCode() == 0, "supplies_workspace.py create failed");
        const QJsonObject created = QJsonDocument::fromJson(py.readAllStandardOutput()).object();
        activationKey = created.value("activation_key").toString();
        // Also polish Supplies formatting and export a sample Supplies.xlsx for import review screenshot
        const QString sampleXlsx = temp.filePath("SuppliesExport.xlsx");
        QProcess fmt;
        fmt.setProcessEnvironment(env);
        const QString fmtCode =
            "import sys\n"
            "from datahorizon.client import LocalService\n"
            "path, key, xlsx_out = sys.argv[1], sys.argv[2], sys.argv[3]\n"
            "with LocalService(approved_code=[key] if key else []) as client, client.open(path) as book:\n"
            "    cells = []\n"
            "    for c in range(1, 5):\n"
            "        cells.append({'row': 1, 'col': c, 'style': {'bold': True, 'border': 'box'}})\n"
            "    for r in range(2, 5):\n"
            "        for c in range(1, 5):\n"
            "            st = {'border': 'box'}\n"
            "            if c >= 3: st['format'] = 'fixed2'\n"
            "            cells.append({'row': r, 'col': c, 'style': st})\n"
            "    cells.append({'row': 6, 'col': 3, 'style': {'bold': True, 'border': 'box'}})\n"
            "    cells.append({'row': 6, 'col': 4, 'style': {'bold': True, 'border': 'box', 'format': 'fixed2'}})\n"
            "    book.apply('edit', sheet='Supplies', cells=cells)\n"
            "    book.export_spreadsheet_file(xlsx_out, format='xlsx', overwrite=True)\n";
        fmt.start(QStringLiteral(DATAHORIZON_PYTHON), {"-c", fmtCode, suppliesPath, activationKey, sampleXlsx});
        require(fmt.waitForFinished(30000) && fmt.exitCode() == 0,
                qPrintable("Supplies format failed: " + QString::fromUtf8(fmt.readAllStandardError())));
    }
    const QString sampleXlsx = temp.filePath("SuppliesExport.xlsx");

    // Create a second workbook for structured Tables & SQL screenshot
    const QString relationalPath = temp.filePath("CustomersOrders.dhwb");
    {
        QProcess py;
        QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
        env.insert("PYTHONPATH", QStringLiteral(DATAHORIZON_SERVICE_DIR));
        py.setProcessEnvironment(env);
        const QString code =
            "import sys\n"
            "from datahorizon.client import LocalService\n"
            "with LocalService() as client, client.open(sys.argv[1], create=True) as book:\n"
            "    book.create_table('Customers', [\n"
            "        {'name': 'CustomerId', 'type': 'integer', 'required': True, 'unique': True},\n"
            "        {'name': 'Name', 'type': 'text', 'required': True},\n"
            "        {'name': 'Region', 'type': 'text'},\n"
            "        {'name': 'Active', 'type': 'boolean'}\n"
            "    ])\n"
            "    book.create_table('Orders', [\n"
            "        {'name': 'OrderId', 'type': 'integer', 'required': True, 'unique': True},\n"
            "        {'name': 'CustomerId', 'type': 'integer', 'required': True},\n"
            "        {'name': 'OrderDate', 'type': 'date', 'required': True},\n"
            "        {'name': 'Amount', 'type': 'number', 'required': True}\n"
            "    ])\n"
            "    book.create_relationship('OrdersByCustomer', 'Customers', 'CustomerId', 'Orders', 'CustomerId')\n"
            "    book.insert_records('Customers', [\n"
            "        {'CustomerId': 101, 'Name': 'Northwind Studio', 'Region': 'West', 'Active': True},\n"
            "        {'CustomerId': 102, 'Name': 'Harbor Press', 'Region': 'East', 'Active': True},\n"
            "        {'CustomerId': 103, 'Name': 'Summit Labs', 'Region': 'Central', 'Active': True},\n"
            "        {'CustomerId': 104, 'Name': 'Cedar Supply', 'Region': 'West', 'Active': False}\n"
            "    ])\n"
            "    book.insert_records('Orders', [\n"
            "        {'OrderId': 5001, 'CustomerId': 101, 'OrderDate': '2026-11-02', 'Amount': 420.50},\n"
            "        {'OrderId': 5002, 'CustomerId': 102, 'OrderDate': '2026-11-05', 'Amount': 185.00},\n"
            "        {'OrderId': 5003, 'CustomerId': 101, 'OrderDate': '2026-11-11', 'Amount': 610.25},\n"
            "        {'OrderId': 5004, 'CustomerId': 103, 'OrderDate': '2026-11-14', 'Amount': 299.95},\n"
            "        {'OrderId': 5005, 'CustomerId': 102, 'OrderDate': '2026-11-18', 'Amount': 540.00}\n"
            "    ])\n"
            "    pv = book.preview_query('RevenueByCustomer',\n"
            "        'SELECT c.Name, c.Region, COUNT(o.OrderId) AS OrderCount, ROUND(SUM(o.Amount), 2) AS TotalRevenue '\n"
            "        'FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId '\n"
            "        'GROUP BY c.Name, c.Region ORDER BY TotalRevenue DESC')\n"
            "    book.save_query(pv)\n";
        py.start(QStringLiteral(DATAHORIZON_PYTHON), {"-c", code, relationalPath});
        require(py.waitForFinished(30000) && py.exitCode() == 0,
                qPrintable("Relational setup failed: " + QString::fromUtf8(py.readAllStandardError())));
    }

    try {
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath("views.ini");
        opts.recoveryDirectory = temp.filePath("recovery");

        MainWindow window(opts);
        window.resize(1360, 780);
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.show();
        waitFor([&] { return ready.count() >= 1; }, "Service never became ready");

        // Open Supplies.dhwb (pre-formatted) and approve session code
        const int openBefore = int(opened.count());
        window.openBook(suppliesPath);
        waitFor([&] { return opened.count() > openBefore; }, "Supplies did not open");
        waitFor([&] { return window.model()->data(window.model()->index(5, 3)).toString() == "18" ||
                             window.model()->data(window.model()->index(5, 3)).toString() == "18.00"; },
                "Supplies total did not evaluate");
        if (!activationKey.isEmpty()) {
            window.grantCodeApproval(activationKey);
            QTest::qWait(400);
        }
        // Hide Issues dock so the workspace shots show a clean, spacious grid
        for (auto *dock : window.findChildren<QDockWidget *>()) {
            if (dock->windowTitle().contains("Issues", Qt::CaseInsensitive)) {
                dock->hide();
            }
        }

        auto *grid = window.findChild<QTableView *>("grid");
        require(grid != nullptr, "Grid missing");
        grid->setCurrentIndex(window.model()->index(5, 3)); // D6 (=SUM(D2:D4))
        QTest::qWait(250);

        // 1. workspace-supplies.png
        saveGrab(&window, QDir(outDir).filePath("workspace-supplies.png"));

        // 2. formula-pointing.png (editing D2 =B2*C2 with colored cell reference highlights)
        grid->setCurrentIndex(window.model()->index(1, 3)); // D2
        auto *formulaBar = window.findChild<QLineEdit *>("source");
        require(formulaBar != nullptr, "Formula bar missing");
        formulaBar->setFocus();
        formulaBar->setText("=B2*C2");
        formulaBar->setCursorPosition(6);
        QTest::qWait(180);
        saveGrab(&window, QDir(outDir).filePath("formula-pointing.png"));
        QTest::keyClick(formulaBar, Qt::Key_Escape);
        QTest::qWait(120);

        // 3. function-helper.png (D6 with inline Function Helper open for SUM)
        grid->setCurrentIndex(window.model()->index(5, 3)); // D6
        formulaBar->setFocus();
        formulaBar->setText("=SUM(D2:D4)");
        formulaBar->setCursorPosition(8);
        if (auto *fhAct = window.findChild<QAction *>("functionHelperAction")) {
            fhAct->trigger();
        }
        QTest::qWait(280);
        saveGrab(&window, QDir(outDir).filePath("function-helper.png"));
        QTest::keyClick(formulaBar, Qt::Key_Escape);
        QTest::qWait(150);

        // 4. chart-design.png (Insert chart on A1:B4 -> Chart Design contextual tab + Chart Panel)
        QDockWidget *navDock = nullptr;
        for (auto *dock : window.findChildren<QDockWidget *>()) {
            if (dock->windowTitle().contains("Workbook", Qt::CaseInsensitive)) navDock = dock;
        }
        grid->setFocus();
        grid->selectionModel()->select(
            QItemSelection(window.model()->index(0, 0), window.model()->index(3, 1)),
            QItemSelectionModel::ClearAndSelect);
        grid->selectionModel()->setCurrentIndex(window.model()->index(0, 0), QItemSelectionModel::NoUpdate);
        QTest::qWait(120);
        auto *insertChartAct = window.findChild<QAction *>("insertChartAction");
        require(insertChartAct != nullptr, "insertChartAction missing");
        insertChartAct->trigger();
        auto *layer = window.findChild<ChartLayer *>("chartLayer");
        require(layer != nullptr, "ChartLayer missing");
        waitFor([&] { return !layer->overlays().isEmpty() && !layer->selectedChart().isEmpty(); },
                "Chart overlay did not appear");
        if (navDock) navDock->hide();
        QTest::qWait(900);
        saveGrab(&window, QDir(outDir).filePath("chart-design.png"));
        if (navDock) navDock->show();

        // Hide Chart dock before next shots
        for (auto *dock : window.findChildren<QDockWidget *>()) {
            if (dock->windowTitle().contains("Chart", Qt::CaseInsensitive) ||
                dock->windowTitle().contains("Issues", Qt::CaseInsensitive)) {
                dock->hide();
            }
        }

        // 5. command-palette-filter.png (Command Palette open over Supplies sheet)
        QTest::keyClick(grid, Qt::Key_Escape);
        QTest::qWait(150);
        {
            bool paletteCaptured = false;
            QTimer::singleShot(180, [&] {
                if (auto *modal = QApplication::activeModalWidget()) {
                    if (auto *inp = modal->findChild<QLineEdit *>()) {
                        inp->setText("chart");
                    }
                    QTest::qWait(120);
                    saveWithOverlay(&window, modal, QDir(outDir).filePath("command-palette-filter.png"));
                    paletteCaptured = true;
                    modal->close();
                }
            });
            auto *palAct = window.findChild<QAction *>("commandPaletteAction");
            require(palAct != nullptr, "commandPaletteAction missing");
            palAct->trigger();
            waitFor([&] { return paletteCaptured; }, "Command palette screenshot was not captured");  // It opens without blocking.
        }
        QTest::qWait(180);

        // 6. python-workspace.png (side-by-side Python Workspace window)
        if (auto *pyAct = window.findChild<QAction *>("pythonWorkspaceAction")) {
            pyAct->trigger();
        }
        PythonWorkspace *ws = nullptr;
        waitFor([&] {
            for (auto *w : QApplication::topLevelWidgets()) {
                auto *candidate = qobject_cast<PythonWorkspace *>(w);
                if (candidate != nullptr && candidate->isVisible()) {
                    ws = candidate;
                    return true;
                }
            }
            return false;
        }, "Python workspace did not open");
        ws->resize(1080, 680);
        QTest::qWait(450);
        saveGrab(ws, QDir(outDir).filePath("python-workspace.png"));
        ws->close();
        QTest::qWait(150);

        // 7. import-review.png (Whole-workbook XLSX Import Review dialog)
        {
            bool captured = false;
            QTimer poll;
            poll.setInterval(40);
            QObject::connect(&poll, &QTimer::timeout, [&] {
                if (captured) return;
                auto *modal = QApplication::activeModalWidget();
                if (modal && modal->objectName() == "largeImportReview") {
                    captured = true;
                    poll.stop();
                    QTest::qWait(220);
                    saveWithOverlay(&window, modal, QDir(outDir).filePath("import-review.png"));
                    if (auto *cancelBtn = modal->findChild<QPushButton *>("importCancel")) {
                        cancelBtn->click();
                    } else if (auto *dlg = qobject_cast<QDialog *>(modal)) {
                        dlg->reject();
                    } else {
                        modal->close();
                    }
                }
            });
            poll.start();
            window.importWorkbookFile(sampleXlsx, "xlsx", "mixed", "add_sheets");
            waitFor([&] { return captured; }, "Workbook import review dialog did not appear");
            QTest::qWait(250);
        }

        // 8. table-sql-workbench.png (Open CustomersOrders.dhwb and show Table & SQL Workbench)
        const int relOpenBefore = int(opened.count());
        window.openBook(relationalPath);
        waitFor([&] { return opened.count() > relOpenBefore; }, "CustomersOrders did not open");
        if (auto *relAct = window.findChild<QAction *>("relationalWorkbenchAction")) {
            relAct->trigger();
        }
        for (auto *dock : window.findChildren<QDockWidget *>()) {
            if (dock->windowTitle().contains("Chart", Qt::CaseInsensitive) ||
                dock->windowTitle().contains("Issues", Qt::CaseInsensitive)) {
                dock->hide();
            }
        }
        QTest::qWait(600);
        // Select Customers table in the relational workbench tree so its live records & schema appear
        for (auto *tree : window.findChildren<QTreeWidget *>()) {
            bool picked = false;
            for (int i = 0; i < tree->topLevelItemCount() && !picked; ++i) {
                auto *top = tree->topLevelItem(i);
                for (int j = 0; j < top->childCount() && !picked; ++j) {
                    auto *child = top->child(j);
                    if (child->text(0) == "Customers") {
                        tree->setCurrentItem(child);
                        picked = true;
                    }
                }
            }
        }
        QTest::qWait(700);
        saveGrab(&window, QDir(outDir).filePath("table-sql-workbench.png"));

        window.close();
        captureViewGuide(outDir);
        return 0;
    } catch (const std::exception &e) {
        std::cerr << "Error: " << e.what() << "\n";
        return 1;
    }
}
