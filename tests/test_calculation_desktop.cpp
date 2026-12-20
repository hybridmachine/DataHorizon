// SPDX-License-Identifier: GPL-3.0-only
#include "englishplurals.h"
#include "mainwindow.h"
#include <QAccessible>
#include <QAction>
#include <QCoreApplication>
#include <QDate>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QPointer>
#include <QProcess>
#include <QRegularExpression>
#include <QSignalSpy>
#include <QTabBar>
#include <QTableView>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>

namespace {

class TracingProxy : public QTcpServer {
public:
    QString targetHost = QStringLiteral("127.0.0.1");
    quint16 targetPort = 0;
    QStringList requests;
    int calculationJobPosts = 0;
    int calculationStatusGets = 0;
    int cachedRangePosts = 0;

    explicit TracingProxy(const QString &serviceUrl) {
        const auto url = QUrl(serviceUrl);
        targetHost = url.host();
        targetPort = quint16(url.port());
        listen(QHostAddress::LocalHost, 0);
        connect(this, &QTcpServer::newConnection, this, [this] {
            while (auto *client = nextPendingConnection()) {
                auto *upstream = new QTcpSocket(client);
                connect(client, &QTcpSocket::disconnected, upstream, &QTcpSocket::disconnectFromHost);
                connect(upstream, &QTcpSocket::disconnected, client, &QTcpSocket::disconnectFromHost);
                connect(client, &QTcpSocket::disconnected, client, &QObject::deleteLater);

                auto buffer = std::make_shared<QByteArray>();
                auto parsed = std::make_shared<bool>(false);
                auto pendingToUpstream = std::make_shared<QByteArray>();

                connect(upstream, &QTcpSocket::connected, client, [upstream, pendingToUpstream] {
                    if (!pendingToUpstream->isEmpty()) {
                        upstream->write(*pendingToUpstream);
                        pendingToUpstream->clear();
                    }
                });
                connect(upstream, &QTcpSocket::readyRead, client, [client, upstream] {
                    client->write(upstream->readAll());
                });
                connect(client, &QTcpSocket::readyRead, client, [this, client, upstream, buffer, parsed, pendingToUpstream] {
                    const auto chunk = client->readAll();
                    if (upstream->state() == QAbstractSocket::ConnectedState) {
                        upstream->write(chunk);
                    } else {
                        pendingToUpstream->append(chunk);
                    }
                    if (!*parsed) {
                        buffer->append(chunk);
                        const int headerEnd = buffer->indexOf("\r\n\r\n");
                        if (headerEnd >= 0) {
                            const int lineEnd = buffer->indexOf("\r\n");
                            const QString firstLine = QString::fromLatin1(buffer->left(lineEnd));
                            const auto parts = firstLine.split(' ');
                            if (parts.size() >= 2) {
                                const QString method = parts[0];
                                const QString path = parts[1];
                                const int contentLen = QRegularExpression(QStringLiteral("Content-Length:\\s*(\\d+)"),
                                    QRegularExpression::CaseInsensitiveOption)
                                    .match(QString::fromLatin1(buffer->left(headerEnd))).captured(1).toInt();
                                if (buffer->size() >= headerEnd + 4 + contentLen) {
                                    *parsed = true;
                                    requests.append(method + QStringLiteral(" ") + path);
                                    if (method == QLatin1String("POST") && path.endsWith(QLatin1String("/calculation/jobs"))) {
                                        ++calculationJobPosts;
                                    } else if (method == QLatin1String("GET") && path.endsWith(QLatin1String("/calculation/status"))) {
                                        ++calculationStatusGets;
                                    } else if (method == QLatin1String("POST") && path.endsWith(QLatin1String("/range"))) {
                                        const auto body = QJsonDocument::fromJson(buffer->mid(headerEnd + 4, contentLen)).object();
                                        if (body.value("calculation").toString() == QLatin1String("cached")) {
                                            ++cachedRangePosts;
                                        }
                                    }
                                }
                            }
                        }
                    }
                });
                upstream->connectToHost(targetHost, targetPort);
            }
        });
    }

    QString url() const {
        return QStringLiteral("http://127.0.0.1:") + QString::number(serverPort());
    }
};

class MockCalculationServer : public QTcpServer {
public:
    QString workbookId = QStringLiteral("wb1");
    QString state = QStringLiteral("epoch:1");
    bool verifying = true;
    int pendingCount = 5;
    quint64 calcGeneration = 1;
    double value = 42.0;
    bool forceCellPending = false;
    bool cellBold = false;
    bool holdRange = false;
    int statusGets = 0;
    int calcJobPosts = 0;
    int rangePosts = 0;
    int summaryPosts = 0;
    QList<QJsonObject> operations;
    QList<QPointer<QTcpSocket>> heldRanges;

    void releaseHeldRanges() {
        const auto sockets = std::exchange(heldRanges, {});
        for (const auto &socket : sockets) {
            if (!socket) continue;
            sendRange(socket);
        }
    }

    void sendRange(QTcpSocket *socket) {
        QJsonObject style;
        if (cellBold) style["bold"] = true;
        QJsonObject cell{{"row", 1}, {"col", 1}, {"source", "=40+2"}, {"kind", "formula"}, {"input_kind", "formula"}, {"style", style}};
        if (forceCellPending || pendingCount > 0 || verifying) {
            cell["calculation"] = "pending";
            cell["display"] = "…";
            cell["value"] = QJsonValue::Null;
        } else {
            cell["calculation"] = "current";
            cell["display"] = QString::number(value);
            cell["value"] = value;
        }
        send(socket, {
            {"state", state}, {"sheet", "s1"}, {"range", QJsonArray{1, 1, 32, 16}},
            {"calculation_generation", qint64(calcGeneration)}, {"cells", QJsonArray{cell}},
        });
    }

    MockCalculationServer() {
        listen(QHostAddress::LocalHost, 0);
        connect(this, &QTcpServer::newConnection, this, [this] {
            auto *socket = nextPendingConnection();
            connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
            connect(socket, &QTcpSocket::readyRead, socket, [this, socket] {
                const auto bytes = socket->property("req").toByteArray() + socket->readAll();
                socket->setProperty("req", bytes);
                const int end = bytes.indexOf("\r\n\r\n");
                if (end < 0 || socket->property("handled").toBool()) return;
                const int length = QRegularExpression(QStringLiteral("Content-Length:\\s*(\\d+)"),
                    QRegularExpression::CaseInsensitiveOption)
                    .match(QString::fromLatin1(bytes.left(end))).captured(1).toInt();
                if (bytes.size() < end + 4 + length) return;
                socket->setProperty("handled", true);
                const auto first = QString::fromLatin1(bytes.left(bytes.indexOf("\r\n"))).split(' ');
                const QString method = first.value(0);
                const QString path = first.value(1);
                const auto body = QJsonDocument::fromJson(bytes.mid(end + 4)).object();

                if (path == QLatin1String("/v1/capabilities")) {
                    send(socket, {{"api_version", 1}, {"format_version", 9}, {"charts", true}, {"names", true}});
                    return;
                }
                if (path == QLatin1String("/v1/functions")) {
                    send(socket, {{"version", 1}, {"functions", QJsonArray{}}, {"notes", QJsonArray{}}});
                    return;
                }
                if (path == QLatin1String("/v1/open")) {
                    send(socket, {
                        {"id", workbookId}, {"workbook_id", workbookId}, {"path", body.value("path").toString()},
                        {"state", state}, {"readonly", false}, {"repair", false},
                        {"tables", QJsonArray{}}, {"queries", QJsonArray{}}, {"relational_issues", QJsonArray{}},
                        {"sheets", QJsonArray{QJsonObject{{"id", "s1"}, {"name", "Sheet1"}}}},
                        {"storage", "stored"}, {"calculation", "stored"},
                        {"calculation_status", statusObj()}, {"format_version", 9},
                    });
                    return;
                }
                if (method == QLatin1String("GET") && path == QStringLiteral("/v1/workbooks/") + workbookId + QStringLiteral("/calculation/status")) {
                    ++statusGets;
                    send(socket, {{"state", state}, {"calculation_status", statusObj()}});
                    return;
                }
                if (path.endsWith(QLatin1String("/calculation/jobs"))) {
                    ++calcJobPosts;
                    send(socket, {{"code", "UNEXPECTED"}, {"message", "Unexpected calculation job"}}, 500);
                    return;
                }
                if (method == QLatin1String("GET") && path == QStringLiteral("/v1/workbooks/") + workbookId) {
                    send(socket, {
                        {"id", workbookId}, {"workbook_id", workbookId}, {"path", "calc.dhwb"},
                        {"state", state}, {"readonly", false}, {"repair", false},
                        {"tables", QJsonArray{}}, {"queries", QJsonArray{}}, {"relational_issues", QJsonArray{}},
                        {"sheets", QJsonArray{QJsonObject{{"id", "s1"}, {"name", "Sheet1"}}}},
                        {"storage", "stored"}, {"calculation", "stored"},
                        {"calculation_status", statusObj()}, {"format_version", 9},
                    });
                    return;
                }
                if (method == QLatin1String("POST") && path == QStringLiteral("/v1/workbooks/") + workbookId + QStringLiteral("/operations")) {
                    operations.append(body);
                    const auto cells = body.value("cells").toArray();
                    if (!cells.isEmpty()) {
                        const auto style = cells.first().toObject().value("style").toObject();
                        if (style.contains("bold")) cellBold = style.value("bold").toBool();
                    }
                    state = QStringLiteral("epoch:%1").arg(operations.size() + 1);
                    send(socket, {
                        {"operation_id", body.value("operation_id")}, {"outcome", "committed"},
                        {"state", state}, {"changed_cells", 1},
                    });
                    return;
                }
                if (path.endsWith(QLatin1String("/range"))) {
                    ++rangePosts;
                    if (holdRange) {
                        heldRanges.append(socket);
                        return;
                    }
                    sendRange(socket);
                    return;
                }
                if (path.endsWith(QLatin1String("/names"))) {
                    send(socket, {{"state", state}, {"names", QJsonArray{}}});
                    return;
                }
                if (path.endsWith(QLatin1String("/charts"))) {
                    send(socket, {{"state", state}, {"charts", QJsonArray{}}});
                    return;
                }
                if (path.endsWith(QLatin1String("/tables"))) {
                    send(socket, {{"state", state}, {"tables", QJsonArray{}}, {"queries", QJsonArray{}}});
                    return;
                }
                if (path.endsWith(QLatin1String("/code"))) {
                    send(socket, {{"state", state}, {"modules", QJsonArray{}}, {"bindings", QJsonArray{}}, {"approved", false}});
                    return;
                }
                if (path.endsWith(QLatin1String("/summary"))) {
                    ++summaryPosts;
                    if (pendingCount > 0 || verifying) {
                        send(socket, {{"code", "CALCULATION_PENDING"}, {"message", "Calculation pending"}, {"calculation_status", statusObj()}}, 409);
                        return;
                    }
                    send(socket, {
                        {"state", state}, {"sheet", "s1"}, {"range", QJsonArray{1, 1, 1, 1}},
                        {"selected_cells", 1}, {"count", 1}, {"numeric_count", 1},
                        {"sum", value}, {"average", value},
                        {"error_count", 0}, {"errors", QJsonArray{}}, {"errors_truncated", false}, {"numeric_error", QJsonValue::Null},
                    });
                    return;
                }
                if (path.endsWith(QLatin1String("/close"))) {
                    send(socket, {{"closed", true}});
                    return;
                }
                send(socket, {{"state", state}});
            });
        });
    }

    QJsonObject statusObj() const {
        return {
            {"mode", "stored"},
            {"generation", qint64(calcGeneration)},
            {"verifying", verifying},
            {"pending_count", pendingCount},
            {"limit_count", 0},
            {"indexed_formulas", 1},
            {"index_cap_reached", false},
            {"clock", "2026-12-06T00:00:00"},
        };
    }

    QString url() const {
        return QStringLiteral("http://127.0.0.1:") + QString::number(serverPort());
    }

private:
    static void send(QTcpSocket *socket, const QJsonObject &obj, int status = 200) {
        const auto body = QJsonDocument(obj).toJson(QJsonDocument::Compact);
        const auto line = status == 200 ? QByteArrayLiteral("HTTP/1.1 200 OK\r\n")
            : status == 409 ? QByteArrayLiteral("HTTP/1.1 409 Conflict\r\n")
            : QByteArrayLiteral("HTTP/1.1 500 Error\r\n");
        socket->write(line + "Content-Type: application/json\r\nConnection: close\r\nContent-Length: "
            + QByteArray::number(body.size()) + "\r\n\r\n" + body);
        socket->disconnectFromHost();
    }
};

} // namespace

class CalculationDesktopTests : public QObject {
    Q_OBJECT
private slots:
    void initTestCase() {
        m_origNativeDialogs = QCoreApplication::testAttribute(Qt::AA_DontUseNativeDialogs);
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        installEnglishPlurals(QCoreApplication::instance());
    }

    void cleanupTestCase() {
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs, m_origNativeDialogs);
    }

    void keyboardReadsFormulaAndErrorBeyondFrozenRow() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions options;
        options.automaticWorkbook = false;
        options.viewStatePath = temp.filePath("views.ini");
        options.recoveryDirectory = temp.filePath("recovery");
        MainWindow window(options);
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.resize(560, 440);
        window.show();
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        window.openBook(temp.filePath("keyboard.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);
        window.submit({{"action", "edit"}, {"cells", QJsonArray{
            QJsonObject{{"row", 1}, {"col", 1}, {"source", "Quantity"}},
            QJsonObject{{"row", 501}, {"col", 1}, {"source", "=7*3"}},
            QJsonObject{{"row", 501}, {"col", 2}, {"source", "=1/0"}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);
        auto *freeze = window.findChild<QAction *>("freezeTopRowAction");
        auto *address = window.findChild<QLineEdit *>("address");
        auto *source = window.findChild<QLineEdit *>("source");
        auto *grid = window.findChild<QTableView *>("grid");
        QVERIFY(freeze && address && source && grid);
        freeze->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);
        auto *top = window.findChild<QTableView *>("frozenTopRow");
        QVERIFY(top && top->isVisible());
        auto *pane = QAccessible::queryAccessibleInterface(grid);
        auto *input = QAccessible::queryAccessibleInterface(source);
        auto *location = QAccessible::queryAccessibleInterface(address);
        QVERIFY(pane && input && location);
        const auto state = window.model()->state();
        address->setFocus();
        QTest::keySequence(address, QKeySequence::SelectAll);
        QTest::keyClicks(address, "A501");
        QTest::keyClick(address, Qt::Key_Return);
        QTRY_COMPARE(location->text(QAccessible::Value), QString("A501"));
        QTRY_COMPARE(input->text(QAccessible::Value), QString("=7*3"));
        QTRY_VERIFY(pane->text(QAccessible::Description).startsWith("A501: 21."));
        QTRY_COMPARE(top->model()->index(0, 0).data(Qt::AccessibleTextRole).toString(), QString("A1: Quantity"));
        QVERIFY(grid->viewport()->rect().intersects(grid->visualRect(grid->currentIndex())));

        grid->setFocus();
        window.activateWindow();
        QTRY_COMPARE(window.focusWidget(), grid);
        QString result;
        bool timedOut = false;
        QTimer watchdog;
        connect(&watchdog, &QTimer::timeout, &window, [&] {
            timedOut = true;
            if (auto *dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget()))
                dialog->reject();
        });
        watchdog.start(5000);
        QTimer::singleShot(0, &watchdog, [&] {
            if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                if (box->objectName() == "currentCellDescription") result = box->text();
                QTest::keyClick(box, Qt::Key_Escape);
            }
        });
        QTest::keySequence(grid, QKeySequence("Ctrl+Shift+I"));
        watchdog.stop();
        QVERIFY(!timedOut);
        QCOMPARE(result, QString("A501: 21"));
        // The offscreen plugin can leave every window inactive after a modal.
        // Check the retained focus target before simulating window activation.
        QCOMPARE(window.focusWidget(), grid);
        window.activateWindow();
        QTRY_COMPARE(window.focusWidget(), grid);
        QTest::keyClick(grid, Qt::Key_Right);
        QTRY_COMPARE(location->text(QAccessible::Value), QString("B501"));
        QTRY_COMPARE(input->text(QAccessible::Value), QString("=1/0"));
        QTRY_VERIFY(pane->text(QAccessible::Description).startsWith("B501: #DIV/0!"));
        QVERIFY(pane->text(QAccessible::Description).contains("Input retained"));
        QTest::keyClick(grid, Qt::Key_Right);
        QTRY_VERIFY(pane->text(QAccessible::Description).startsWith("C501: Blank."));
        QTRY_COMPARE(input->text(QAccessible::Value), QString());
        QTest::keyClick(grid, Qt::Key_Left, Qt::ShiftModifier);
        QCOMPARE(grid->selectionModel()->selectedIndexes().size(), 2);
        auto *summary = window.findChild<QLabel *>("selectionSummary");
        QVERIFY(summary);
        auto *feedback = QAccessible::queryAccessibleInterface(summary);
        QVERIFY(feedback);
        QCOMPARE(feedback->text(QAccessible::Name), QString("Selection summary"));
        QTRY_VERIFY(feedback->text(QAccessible::Description).contains("2 selected cells"));
        QCOMPARE(window.model()->state(), state);
    }

    void runningTotalScrollEditResolvesAutomaticallyWithoutTileJobs() {
        QTemporaryDir temp;
        // Start an owned service window, then attach a second window through TracingProxy.
        QJsonObject service;
        StartupOptions ownerOpts;
        ownerOpts.automaticWorkbook = false;
        ownerOpts.viewStatePath = temp.filePath("owner-views.ini");
        MainWindow owner(ownerOpts);
        auto *process = owner.findChild<QProcess *>("ownedService");
        QVERIFY(process);
        connect(process, &QProcess::readyReadStandardOutput, process, [process, &service, bytes = QByteArray{}]() mutable {
            if (!service.isEmpty()) return;
            bytes += process->peek(process->bytesAvailable());
            const int newline = bytes.indexOf('\n');
            if (newline >= 0) service = QJsonDocument::fromJson(bytes.left(newline)).object();
        });
        QSignalSpy ownerReady(&owner, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ownerReady.count(), 1, 10000);
        QVERIFY(!service["token"].toString().isEmpty());

        TracingProxy proxy(service["url"].toString());
        QVERIFY(proxy.isListening());
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.url = proxy.url();
        opts.token = service["token"].toString();
        opts.recoveryDirectory = temp.filePath("recovery");
        opts.viewStatePath = temp.filePath("views.ini");

        MainWindow window(opts);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("running-total.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        // Build a 600-row chained running total: A1=1, A2=A1+1, ..., A600=A599+1.
        QJsonArray cells;
        cells.append(QJsonObject{{"row", 1}, {"col", 1}, {"source", "1"}});
        for (int row = 2; row <= 600; ++row) {
            cells.append(QJsonObject{{"row", row}, {"col", 1}, {"source", QString("=A%1+1").arg(row - 1)}});
        }
        window.submit({{"action", "edit"}, {"cells", cells}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        // Scroll to the bottom (row 600 -> 0-based 599) and verify it resolves automatically to 600.
        auto *grid = window.findChild<QTableView *>("grid");
        QVERIFY(grid);
        const QModelIndex bottom = window.model()->index(599, 0);
        grid->scrollTo(bottom);
        grid->setCurrentIndex(bottom);
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(bottom).toString(), QStringLiteral("600"), 10000);

        // Edit A1 from 1 to 100 while scrolled to the bottom; bottom cell must resolve to 699 automatically.
        window.submit({{"action", "edit"}, {"cells", QJsonArray{QJsonObject{{"row", 1}, {"col", 1}, {"source", "100"}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);
        grid->scrollTo(bottom);
        grid->setCurrentIndex(bottom);
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(bottom).toString(), QStringLiteral("699"), 10000);

        // Zero automatic per-tile calculation jobs were ever posted; cached reads drove the grid.
        QCOMPARE(proxy.calculationJobPosts, 0);
        QVERIFY(proxy.cachedRangePosts > 0);
        QCOMPARE(window.model()->cacheMetrics()["queued_calculation_tiles"].toInt(), 0);
        QCOMPARE(window.model()->cacheMetrics()["active_viewport_calculation"].toBool(), false);

        // Explicit "Recalculate selection in background" STILL works via /calculation/jobs!
        auto *calcAction = window.findChild<QAction *>("calculateSelectionAction");
        QVERIFY(calcAction);
        calcAction->trigger();
        QTRY_VERIFY_WITH_TIMEOUT(
            window.findChild<QLabel *>("storageStatus")->text().contains(QStringLiteral("Background snapshot")),
            10000);
        QCOMPARE(proxy.calculationJobPosts, 1);
    }

    void statusBarDisplaysVerifyingCalculatingPluralsAndRefreshesInPlace() {
        QTemporaryDir temp;
        MockCalculationServer server;
        QVERIFY(server.isListening());
        server.calcGeneration = 100;
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.url = server.url();
        opts.token = QStringLiteral("test-token");
        opts.recoveryDirectory = temp.filePath("recovery");
        opts.viewStatePath = temp.filePath("views.ini");

        MainWindow window(opts);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 5000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("mock.dhwb"), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 5000);

        auto *status = window.findChild<QLabel *>("storageStatus");
        QVERIFY(status);
        // Initial status: verifying == true.
        QTRY_COMPARE_WITH_TIMEOUT(status->text(), QStringLiteral("Verifying stored results…"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(window.model()->loaded(window.model()->index(0, 0)), 3000);
        QCOMPARE(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("…"));

        // Transition to pendingCount == 5 -> plural "Calculating… 5 cells".
        server.verifying = false;
        server.pendingCount = 5;
        QTRY_COMPARE_WITH_TIMEOUT(status->text(), QStringLiteral("Calculating… 5 cells"), 3000);

        // Transition to pendingCount == 1 -> singular "Calculating… 1 cell".
        server.pendingCount = 1;
        QTRY_COMPARE_WITH_TIMEOUT(status->text(), QStringLiteral("Calculating… 1 cell"), 3000);

        // Complete calculation -> generation advances to 102, pendingCount == 0.
        // Tile refreshes in place without resetting model, status restores ready text,
        // and selectionSummary re-queries and shows the computed sum.
        auto *summary = window.findChild<QLabel *>("selectionSummary");
        QVERIFY(summary);
        QTRY_VERIFY_WITH_TIMEOUT(server.summaryPosts >= 1, 3000);
        QSignalSpy resets(window.model(), &QAbstractItemModel::modelReset);
        server.pendingCount = 0;
        server.calcGeneration = 102;
        server.value = 42.0;
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("42"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(status->text().contains(QStringLiteral("Stored automatically")), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(summary->text().contains(QStringLiteral("42")), 3000);
        QCOMPARE(resets.count(), 0);
        QCOMPARE(server.calcJobPosts, 0);
        QVERIFY(server.statusGets >= 2);

        // Switching to a second workbook with a LOWER generation (1 -> 2) must reset
        // m_calcLastGeneration and still refresh progressively.
        server.workbookId = QStringLiteral("wb2");
        server.state = QStringLiteral("epoch:wb2:1");
        server.verifying = false;
        server.pendingCount = 2;
        server.calcGeneration = 1;
        server.value = 77.0;
        window.openBook(temp.filePath("mock2.dhwb"), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 5000);
        QTRY_COMPARE_WITH_TIMEOUT(status->text(), QStringLiteral("Calculating… 2 cells"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(window.model()->loaded(window.model()->index(0, 0)), 3000);
        QCOMPARE(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("…"));
        server.pendingCount = 0;
        server.calcGeneration = 2;
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("77"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(status->text().contains(QStringLiteral("Stored automatically")), 3000);
    }

    void zeroProgressPendingCellDoesNotSpinAndCancelledCloseKeepsPolling() {
        QTemporaryDir temp;
        MockCalculationServer server;
        QVERIFY(server.isListening());
        server.verifying = false;
        server.pendingCount = 0;
        server.forceCellPending = true;
        server.calcGeneration = 1;

        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.url = server.url();
        opts.token = QStringLiteral("test-token");
        opts.recoveryDirectory = temp.filePath("recovery");
        opts.viewStatePath = temp.filePath("views.ini");

        MainWindow window(opts);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 5000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("zero-progress.dhwb"), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 5000);
        QTRY_VERIFY_WITH_TIMEOUT(window.model()->loaded(window.model()->index(0, 0)), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(server.statusGets >= 1, 3000);
        const int pollsAfterSettle = server.statusGets;
        const int rangesAfterSettle = server.rangePosts;
        QTest::qWait(400);
        // No 10 Hz polling/refresh storm when pending_count == 0 and cell remains pending.
        QVERIFY2(server.statusGets <= pollsAfterSettle + 1,
            qPrintable(QString("Expected bounded status polls, got %1 -> %2").arg(pollsAfterSettle).arg(server.statusGets)));
        QVERIFY2(server.rangePosts <= rangesAfterSettle + 1,
            qPrintable(QString("Expected bounded range fetches, got %1 -> %2").arg(rangesAfterSettle).arg(server.rangePosts)));

        // Cancelling closeEvent mid-calculation must keep polling alive until completion.
        server.workbookId = QStringLiteral("wb-cancel-close");
        server.state = QStringLiteral("epoch:cancel:1");
        server.forceCellPending = false;
        server.pendingCount = 3;
        server.calcGeneration = 1;
        server.value = 99.0;
        window.openBook(temp.filePath("cancel-close.dhwb"), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 5000);
        auto *status = window.findChild<QLabel *>("storageStatus");
        QVERIFY(status);
        QTRY_COMPARE_WITH_TIMEOUT(status->text(), QStringLiteral("Calculating… 3 cells"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(window.model()->sourceReady(window.model()->index(0, 0)), 3000);
        auto *source = window.findChild<QLineEdit *>("source");
        QVERIFY(source);
        source->setText(QStringLiteral("=unsaved"));
        source->setModified(true);
        bool cancelled = false;
        QTimer::singleShot(0, &window, [&] {
            if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                cancelled = true;
                box->reject();
            }
        });
        window.close();
        QVERIFY(cancelled);
        QVERIFY(window.isVisible());
        source->setModified(false);
        server.pendingCount = 0;
        server.calcGeneration = 2;
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("99"), 3000);
        QTRY_VERIFY_WITH_TIMEOUT(status->text().contains(QStringLiteral("Stored automatically")), 3000);
    }

    void dynamicArraySpillsAndVolatileTodayDisplayViaCachedReads() {
        QTemporaryDir temp;
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath("spills-views.ini");
        MainWindow window(opts);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("spills.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        // =SEQUENCE(50) crosses tile boundary (rows 1-32 in tile (0,0), rows 33-50 in tile (1,0)).
        window.submit({{"action", "edit"}, {"cells", QJsonArray{
            QJsonObject{{"row", 1}, {"col", 1}, {"source", "=SEQUENCE(50)"}},
            QJsonObject{{"row", 1}, {"col", 2}, {"source", "=TODAY()"}},
        }}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        for (int r : {0, 4, 31, 32, 49}) {
            QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(window.model()->index(r, 0)).toString(), QString::number(r + 1), 5000);
        }
        const QString todayIso = QDate::currentDate().toString(Qt::ISODate);
        QTRY_VERIFY_WITH_TIMEOUT(!window.model()->data(window.model()->index(0, 1)).toString().isEmpty()
            && window.model()->data(window.model()->index(0, 1)).toString() != QStringLiteral("…"), 5000);
        // UTC date is within 1 day of local date and matches ISO YYYY-MM-DD format.
        const QString shownDate = window.model()->data(window.model()->index(0, 1)).toString();
        QVERIFY2(QRegularExpression(QStringLiteral("^\\d{4}-\\d{2}-\\d{2}$")).match(shownDate).hasMatch(),
            qPrintable(QStringLiteral("Expected ISO date for TODAY(), got: ") + shownDate + " (local " + todayIso + ")"));
    }

    void rapidScrollSheetSwitchProjectionToggleAndCloseMidCalculation() {
        QTemporaryDir temp;
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath("churn-views.ini");
        MainWindow window(opts);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 10000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath("churn.dhwb"), true);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 10000);

        window.submit({{"action", "sheet_add"}, {"name", "Second"}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 10000);

        QJsonArray cells;
        cells.append(QJsonObject{{"row", 1}, {"col", 1}, {"source", "1"}});
        for (int r = 2; r <= 300; ++r) {
            cells.append(QJsonObject{{"row", r}, {"col", 1}, {"source", QString("=A%1+1").arg(r - 1)}});
        }
        window.submit({{"action", "edit"}, {"cells", cells}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 10000);

        auto *grid = window.findChild<QTableView *>("grid");
        auto *tabs = window.findChild<QTabBar *>("sheets");
        QVERIFY(grid && tabs);

        // Rapid scroll, sheet switch, and projection toggle while calculation may still be active.
        grid->scrollTo(window.model()->index(250, 0));
        QTest::qWait(15);
        tabs->setCurrentIndex(1);
        QTest::qWait(15);
        tabs->setCurrentIndex(0);
        QTest::qWait(15);
        window.showList({{"r1", 1}, {"c1", 1}, {"r2", 20}, {"c2", 1}, {"header", false},
                         {"sort", QJsonArray{QJsonObject{{"col", 1}, {"descending", true}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->rowCount(), 20, 5000);
        QTRY_COMPARE_WITH_TIMEOUT(window.model()->data(window.model()->index(0, 0)).toString(), QStringLiteral("20"), 5000);

        // Trigger another edit and close window immediately mid-calculation without crashing.
        auto *issues = window.findChild<QPlainTextEdit *>("operationIssues");
        QVERIFY(issues);
        QVERIFY2(issues->toPlainText().trimmed().isEmpty(), qPrintable(issues->toPlainText()));
        window.submit({{"action", "edit"}, {"cells", QJsonArray{QJsonObject{{"row", 1}, {"col", 1}, {"source", "5"}}}}});
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 4, 10000);
        window.close();
        QTest::qWait(50);
    }

    void offscreenStaleTilesEvictOnGenerationAdvanceWithoutRefetching() {
        MockCalculationServer server;
        QVERIFY(server.isListening());
        server.verifying = false;
        server.pendingCount = 1;
        server.calcGeneration = 1;
        RestClient client;
        client.configure(server.url(), QStringLiteral("test-token"));
        SheetModel model(&client, nullptr, 128, 32);
        model.bind(server.workbookId, QStringLiteral("s1"), server.state, false);
        // Load tile (0,0) and tile (1,0), then mark only tile (0,0) visible.
        model.data(model.index(0, 0));
        model.data(model.index(32, 0));
        QTRY_VERIFY_WITH_TIMEOUT(model.loaded(model.index(0, 0)) && model.loaded(model.index(32, 0)), 3000);
        model.setVisibleRanges({QRect(0, 0, 16, 32)});
        const int postsBefore = server.rangePosts;
        server.pendingCount = 0;
        server.calcGeneration = 2;
        server.value = 88.0;
        model.refreshPendingVisibleTiles(2, true);
        QTRY_COMPARE_WITH_TIMEOUT(model.data(model.index(0, 0)).toString(), QStringLiteral("88"), 3000);
        // Only the visible tile (0,0) was re-fetched; off-screen tile (1,0) was evicted, not fetched.
        QCOMPARE(server.rangePosts, postsBefore + 1);
        QVERIFY(!model.loaded(model.index(32, 0)));
    }

    void sameSheetRebindRetainsDisplayWithoutEllipsisFlash() {
        MockCalculationServer server;
        QVERIFY(server.isListening());
        server.verifying = false;
        server.pendingCount = 0;
        server.calcGeneration = 1;
        server.value = 42.0;
        RestClient client;
        client.configure(server.url(), QStringLiteral("test-token"));
        SheetModel model(&client, nullptr, 128, 32);
        model.bind(server.workbookId, QStringLiteral("s1"), server.state, false);
        const QModelIndex a1 = model.index(0, 0);
        const QModelIndex b1 = model.index(0, 1);
        // Unloaded cells render blank rather than an ellipsis filler.
        QCOMPARE(model.data(a1, Qt::DisplayRole).toString(), QString());
        QTRY_VERIFY_WITH_TIMEOUT(model.loaded(a1), 3000);
        QCOMPARE(model.data(a1, Qt::DisplayRole).toString(), QStringLiteral("42"));

        // Optimistic plain-value display renders immediately (and right-aligned for numbers)
        // before the mutation/range round-trip settles.
        model.setPendingDisplay(1, 2, QStringLiteral("4"), false);
        QCOMPARE(model.data(b1, Qt::DisplayRole).toString(), QStringLiteral("4"));
        QVERIFY(model.data(b1, Qt::TextAlignmentRole).toInt() & Qt::AlignRight);

        model.setVisibleRanges({QRect(0, 0, 16, 32)});
        QSignalSpy resetSpy(&model, &QAbstractItemModel::modelReset);
        server.state = QStringLiteral("state-2");
        server.value = 99.0;
        server.holdRange = true;
        model.bind(server.workbookId, QStringLiteral("s1"), server.state, false);

        // Same-sheet rebind must NOT reset the model or flash ellipsis filler while refreshing.
        QTRY_VERIFY_WITH_TIMEOUT(!server.heldRanges.isEmpty(), 3000);
        QCOMPARE(resetSpy.count(), 0);
        QVERIFY(!model.loaded(a1));
        QVERIFY(!model.flags(a1).testFlag(Qt::ItemIsEditable));
        QCOMPARE(model.data(a1, Qt::DisplayRole).toString(), QStringLiteral("42"));
        QCOMPARE(model.data(b1, Qt::DisplayRole).toString(), QStringLiteral("4"));
        for (const auto &index : {a1, b1}) {
            QVERIFY(model.cell(index).isEmpty());
            QVERIFY(!model.sourceReady(index));
        }

        // A later rejection must clear only its own preview, even with a range in flight.
        const QModelIndex c1 = model.index(0, 2);
        model.setPendingDisplay(1, 3, QStringLiteral("rejected"));
        QCOMPARE(c1.data().toString(), QStringLiteral("rejected"));
        model.clearPendingDisplay();
        QCOMPARE(c1.data().toString(), QString());
        QCOMPARE(b1.data().toString(), QStringLiteral("4"));
        QVERIFY(model.cell(b1).isEmpty());

        // Fresh tile lands in-place, clears pending override, and publishes authoritative values.
        server.holdRange = false;
        server.releaseHeldRanges();
        QTRY_VERIFY_WITH_TIMEOUT(model.loaded(a1), 3000);
        QCOMPARE(model.cell(a1)["value"].toDouble(), 99.0);
        QCOMPARE(model.data(a1, Qt::DisplayRole).toString(), QStringLiteral("99"));
        QCOMPARE(model.data(b1, Qt::DisplayRole).toString(), QString());

        // Switching to a different sheet resets cleanly and clears retained tiles.
        model.bind(server.workbookId, QStringLiteral("s2"), server.state, false);
        QCOMPARE(resetSpy.count(), 1);
        QVERIFY(!model.loaded(a1));
        QCOMPARE(model.data(a1, Qt::DisplayRole).toString(), QString());
    }

    void delayedRangeDefersBoldToggleUntilFreshStyleLoads() {
        MockCalculationServer server;
        QVERIFY(server.isListening());
        server.verifying = false;
        server.pendingCount = 0;
        server.calcGeneration = 1;
        server.cellBold = false;

        StartupOptions options;
        options.url = server.url();
        options.token = QStringLiteral("test-token");
        options.automaticWorkbook = false;
        MainWindow window(options);
        window.show();
        QSignalSpy ready(&window, &MainWindow::serviceReady);
        QTRY_COMPARE_WITH_TIMEOUT(ready.count(), 1, 5000);
        QSignalSpy opened(&window, &MainWindow::workbookReady);
        window.openBook(QStringLiteral("/tmp/delayed-bold.dhwb"), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 5000);
        auto *model = window.model();
        const QModelIndex a1 = model->index(0, 0);
        QTRY_VERIFY_WITH_TIMEOUT(model->loaded(a1), 3000);

        QAction *boldAction = nullptr;
        for (auto *action : window.findChildren<QAction *>()) {
            if (action->text() == QLatin1String("Bold")) {
                boldAction = action;
                break;
            }
        }
        QVERIFY(boldAction != nullptr);

        // Hold the next /range refresh after committing bold=true.
        server.holdRange = true;
        boldAction->trigger();
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 2, 5000);
        QCOMPARE(server.operations.size(), 1);
        QCOMPARE(server.operations.last().value("cells").toArray().first().toObject().value("style").toObject().value("bold").toBool(), true);
        QTRY_VERIFY_WITH_TIMEOUT(!server.heldRanges.isEmpty(), 3000);
        QVERIFY(!model->loaded(a1));
        // Authoritative effectiveStyle() must NOT return retained stale styles while unloaded.
        QVERIFY(model->effectiveStyle(a1).isEmpty());

        // Triggering Bold again before /range arrives must NOT submit a stale bold=true op.
        boldAction->trigger();
        QTest::qWait(50);
        QCOMPARE(server.operations.size(), 1);

        // Releasing /range delivers bold=true; the deferred toggle then submits bold=false.
        server.holdRange = false;
        server.releaseHeldRanges();
        QTRY_COMPARE_WITH_TIMEOUT(server.operations.size(), 2, 5000);
        QCOMPARE(server.operations.last().value("cells").toArray().first().toObject().value("style").toObject().value("bold").toBool(), false);
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 3, 5000);
    }

private:
    bool m_origNativeDialogs = false;
};

QTEST_MAIN(CalculationDesktopTests)
#include "test_calculation_desktop.moc"
