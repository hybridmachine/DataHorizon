// SPDX-License-Identifier: GPL-3.0-only
// Screenshots of the user guide "Join Sheets & Build Live Views". The driver goes through the workflows of that page in the
// real application, in the same order and with the same workbook, so a step that no longer works stops the capture.
#include "../tests/view_bench.h"
#include "viewwizard.h"
#include "wizardsteps.h"
#include <QListWidget>
#include <QPainter>
#include <QRadioButton>
#include <functional>
#include <iostream>
#include <stdexcept>

namespace {
void need(bool ok, const QString &what) {
    if (!ok) throw std::runtime_error(what.toStdString());
}

class Guide {
public:
    explicit Guide(const QString &outDir) : m_out(outDir) {}

    void run() {
        createWorkbook();
        nameTheData();
        joinInTheWizard();
        keepUpToDate();
        findRowsWithoutAMatch();
        workWithSql();
        chartTheView();
        changeAColumn();
    }

private:
    Bench bench;
    QDir m_out;
    ViewWizard *m_wizard = nullptr;

    // ---- Pictures ----
    void save(const QPixmap &picture, const QString &name) {
        const auto path = m_out.filePath(name);
        need(!picture.isNull() && picture.save(path), "Failed saving " + path);
        std::cout << "Captured " << path.toStdString() << " (" << picture.width() << "x" << picture.height() << ")\n";
    }
    static QPixmap grab(QWidget *widget) {
        QTest::qWait(250);
        widget->repaint();
        return widget->grab();
    }
    void shoot(QWidget *widget, const QString &name) { save(grab(widget), name); }
    /// A dialog in front of the dimmed main window.
    void shootOver(QWidget *dialog, const QString &name) {
        auto base = grab(bench.window.get());
        const auto front = grab(dialog);
        const auto size = [](const QPixmap &of) { return QSizeF(of.size()) / of.devicePixelRatio(); };
        QPainter painter(&base);
        painter.setRenderHint(QPainter::Antialiasing);
        painter.fillRect(QRectF(QPointF(), size(base)), QColor(15, 23, 42, 70));
        const QPointF at((size(base).width() - size(front).width()) / 2, (size(base).height() - size(front).height()) / 2.5);
        painter.setPen(Qt::NoPen);
        painter.setBrush(QColor(15, 23, 42, 42));
        painter.drawRoundedRect(QRectF(at + QPointF(0, 8), size(front)), 10, 10);
        painter.drawPixmap(at, front);
        painter.end();
        save(base, name);
    }

    // ---- The main window ----
    void ok(const QString &what) { need(bench.failure.isEmpty(), what + ": " + bench.failure + " " + bench.issues()); }
    void wait(const std::function<bool()> &done, const QString &what) { need(QTest::qWaitFor(done, 10000), what + ". " + bench.status() + " " + bench.issues()); }
    void showSheet(const QString &name) {
        auto *tabs = bench.window->findChild<QTabBar *>("sheets");
        int found = -1;
        for (int i = 0; i < tabs->count(); ++i) if (tabs->tabText(i) == name) found = i;
        need(found >= 0, "No sheet " + name);
        QTest::mouseClick(tabs, Qt::LeftButton, {}, tabs->tabRect(found).center());
        wait([&] { return !bench.busy() && !bench.shown() && tabs->currentIndex() == found; }, "The sheet " + name + " was not shown");
        need(bench.settle(), bench.failure);
        QTest::qWait(300);
    }
    void hideDocks(const QStringList &titles) {
        for (auto *dock : bench.window->findChildren<QDockWidget *>())
            for (const auto &title : titles) if (dock->windowTitle().contains(title, Qt::CaseInsensitive)) dock->hide();
    }

    // ---- The wizard ----
    void wizardOpened() {
        m_wizard = nullptr;
        wait([&] {
            for (auto *found : bench.window->findChildren<ViewWizard *>()) if (found->isVisible()) m_wizard = found;
            return m_wizard != nullptr;
        }, "The wizard did not open");
    }
    QString said(const QString &name) const {
        QStringList found;
        for (auto *label : m_wizard->findChildren<QLabel *>(name))
            if (label->isVisibleTo(m_wizard)) found.append(label->accessibleName().isEmpty() ? label->text() : label->accessibleName());
        return found.join('\n');
    }
    void settled() {
        wait([&] {
            auto *rows = static_cast<ViewRows *>(m_wizard->findChild<QTableView *>("wizardPreview")->model());
            return m_wizard->current() && !(said("wizardJoinWarning") + said("wizardRepeats")).contains("Checking")
                && (!rows->rowCount() || rows->loaded(rows->rowCount() - 1));
        }, "The wizard did not settle: " + m_wizard->sql());
    }
    void step(int index) { m_wizard->findChild<QListWidget *>("wizardSteps")->setCurrentRow(index); }
    QWidget *page() const {
        for (auto *found : m_wizard->findChildren<WizardPage *>()) if (found->isVisibleTo(m_wizard)) return found;
        return m_wizard;
    }
    template <class T> T *at(const QString &name, int index = 0) const {
        QList<T *> found;
        for (auto *widget : page()->findChildren<T *>(name)) if (widget->isVisibleTo(page())) found.append(widget);
        need(index < found.size(), "The page has no " + name);
        return found[index];
    }
    void press(const QString &name, int index = 0) {
        auto *button = at<QPushButton>(name, index);
        need(button->isEnabled(), name + " is off");
        button->click();
    }
    static void pick(QComboBox *box, const QString &text) {
        const int index = box->findText(text);
        need(index >= 0, "No choice " + text);
        box->setFocus();
        box->setCurrentIndex(index);
        emit box->activated(index);
    }
    void value(const QString &field, const QString &text, int index = 0) { pick(at<WizardValue>(field, index)->findChild<QComboBox *>("valueSource"), text); }
    static void type(QLineEdit *line, const QString &text) {
        line->setFocus();
        line->selectAll();
        QTest::keyClicks(line, text);
    }
    void addData(const QString &name) {
        auto *list = at<QTreeWidget>("wizardAvailable");
        const auto found = list->findItems(name + " (", Qt::MatchStartsWith);
        need(!found.isEmpty(), "No data " + name);
        list->setCurrentItem(found.first());
        press("wizardAddData");
    }
    void saveView(const QString &name, const QString &picture = {}) {
        const auto before = bench.ready->count();
        Steps steps({[&](QWidget *modal) {
            auto *line = modal->findChild<QLineEdit *>("viewName");
            if (!line) return false;
            if (line->text() != name) line->setText(name);
            auto *confirm = modal->findChild<QPushButton *>("confirmSaveView");
            if (!confirm->isEnabled()) return false;
            if (!picture.isEmpty()) shoot(modal, picture);
            confirm->click();
            return true;
        }});
        m_wizard->findChild<QPushButton *>("wizardSave")->click();
        wait([&] { return steps.finished(); }, "The view was not saved");
        need(bench.committed(before), bench.failure);
        wait([&] { return bench.shown() && bench.shown()->name() == name; }, "The view did not open");
        need(bench.rows(bench.shown()), bench.failure);
    }
    void check(const Rows &expected) {
        const auto rows = bench.cells(bench.shown());
        QStringList found;
        for (const auto &row : rows) found.append(row.join(','));
        need(rows == expected, "The guide shows other rows than " + found.join(" | "));
    }

    // ---- The workflows ----
    void createWorkbook() {
        const auto path = bench.temp.filePath("Sales report.dhwb");
        QProcess python;
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert("PYTHONPATH", QStringLiteral(DATAHORIZON_SERVICE_DIR));
        python.setProcessEnvironment(environment);
        python.start(QStringLiteral(DATAHORIZON_PYTHON), {QDir(QStringLiteral(DATAHORIZON_SERVICE_DIR)).filePath("../examples/sales_report.py"), path});
        need(python.waitForFinished(Wait) && python.exitCode() == 0, "sales_report.py failed: " + QString::fromUtf8(python.readAllStandardError()));
        bench.open("Sales report.dhwb");
        ok("The workbook did not open");
        bench.window->resize(1360, 780);
        hideDocks({"Issues", "Chart"});
    }

    void nameTheData() {
        // The sheet table first. Its wizard is closed again without a view.
        showSheet("Customers");
        bench.select(2, 1, 2, 1);
        query("Customers");
        settled();
        closeWizard();
        // The range, with its row of column names
        showSheet("Orders");
        bench.select(1, 1, 13, 7);
        query("Orders", "view-query-range.png");
        settled();
        shoot(m_wizard, "view-wizard-data.png");
    }
    void query(const QString &name, const QString &picture = {}) {
        bench.trigger("querySelectionAction", {[&](QWidget *modal) {
            if (modal->objectName() != "querySelectionOptions") return false;
            need(modal->findChild<QLineEdit *>("sourceName")->text() == name, "The proposed name is not " + name);
            if (!picture.isEmpty()) {
                modal->resize(440, 170);  // The offscreen platform gives the wrapped text too little room.
                shootOver(modal, picture);
            }
            static_cast<QDialog *>(modal)->accept();
            return true;
        }});
        ok("Query this range");
        wizardOpened();
    }
    void closeWizard() {
        const QPointer<ViewWizard> gone(m_wizard);
        m_wizard->findChild<QPushButton *>("wizardCancel")->click();
        wait([&] { return !gone; }, "The wizard did not close");
        need(bench.settle(), bench.failure);
    }

    void joinInTheWizard() {
        addData("Customers");
        wait([&] { return said("wizardSuggestion").startsWith("Guess: Orders.CustomerId = Customers.Id"); }, "The join was not suggested");
        shoot(m_wizard, "view-wizard-join-guess.png");
        press("useSuggestion");
        settled();

        step(3);
        press("addCondition");
        value("conditionValue", "OrderDate (Orders)");
        pick(at<QComboBox>("conditionTest"), "is at least");
        type(at<QLineEdit>("valueText"), "2026-11-01");
        settled();
        shoot(m_wizard, "view-wizard-filter.png");

        step(4);
        press("wizardAddGroup");
        value("wizardGroup", "Region (Customers)");
        press("wizardAddTotal");
        value("wizardTotal", "Total (Orders)", 1);
        settled();
        shoot(m_wizard, "view-wizard-summarize.png");

        step(5);
        press("wizardAddSort");
        pick(at<QComboBox>("wizardSortBy"), "Sum of Total");
        pick(at<QComboBox>("wizardSortDirection"), "Z to A, 9 to 1");
        settled();
        std::cout << m_wizard->sql().toStdString() << "\n";
        saveView("SalesByRegion", "view-save.png");
        check({{"East", "4", "486.5"}, {"West", "4", "442"}, {"Central", "2", "249"}});
        shoot(bench.window.get(), "view-tab.png");
    }

    void keepUpToDate() {
        showSheet("Orders");
        const auto before = bench.ready->count();
        bench.type(9, 5, "6");
        need(bench.committed(before), bench.failure);
        // Its tab keeps the earlier rows. The dock would read the view again.
        auto *tabs = bench.window->findChild<QTabBar *>("viewTabs");
        QTest::mouseClick(tabs, Qt::LeftButton, {}, tabs->tabRect(0).center());
        auto *tab = bench.shown();
        need(tab && tab->name() == "SalesByRegion", "The tab of the view was not shown");
        wait([&] { return bench.old(tab)->isVisible(); }, "The view is not out of date");
        shoot(bench.window.get(), "view-out-of-date.png");
        bench.old(tab)->findChild<QAbstractButton *>("refreshViewButton")->click();
        wait([&] { return !bench.old(tab)->isVisible(); }, "The view was not refreshed");
        need(bench.rows(tab), bench.failure);
        check({{"West", "4", "556"}, {"East", "4", "486.5"}, {"Central", "2", "249"}});
    }

    void findRowsWithoutAMatch() {
        showSheet("Orders");
        bench.trigger("newViewAction");
        ok("New view");
        wizardOpened();
        addData("Customers");
        settled();
        addData("Orders");
        wait([&] { return said("wizardSuggestion").contains("CustomerId"); }, "The join was not suggested");
        press("useSuggestion");
        at<QRadioButton>("joinKeep_all_left")->click();
        settled();
        shoot(m_wizard, "view-wizard-keep-all.png");
        step(3);
        press("addCondition");
        value("conditionValue", "OrderId (Orders)");
        pick(at<QComboBox>("conditionTest"), "is empty");
        settled();
        std::cout << m_wizard->sql().toStdString() << "\n";
        // The columns of the orders are all empty.
        step(2);
        const auto untick = [&] {
            auto *list = at<QTreeWidget>("wizardColumns");
            for (int i = 0; i < list->topLevelItemCount(); ++i)
                if (auto *item = list->topLevelItem(i); item->checkState(0) == Qt::Checked && item->text(1).endsWith("(Orders)")) {
                    item->setCheckState(0, Qt::Unchecked);  // This fills the list again.
                    QTest::qWait(20);
                    return true;
                }
            return false;
        };
        while (untick()) {}
        settled();
        shoot(m_wizard, "view-wizard-columns.png");
        saveView("CustomersWithoutOrders");
        check({{"106", "Prairie Goods", "Central"}});
    }

    void workWithSql() {
        auto *tab = bench.openTab("SalesByRegion");
        need(tab, bench.failure);
        tab->findChild<QAction *>("editViewAction")->trigger();
        wizardOpened();
        settled();
        m_wizard->findChild<QPushButton *>("sqlMode")->click();
        settled();
        shoot(m_wizard, "view-wizard-sql.png");
        closeWizard();
        // The SQL editor of the workbench
        need(bench.sqlPage(), bench.failure);
        bench.window->findChild<QPlainTextEdit *>("querySql")->setPlainText(
            "SELECT Customers.Name, Orders.Item, Orders.Total,\n"
            "       rank() OVER (PARTITION BY Customers.Name ORDER BY Orders.Total DESC) AS Place\n"
            "FROM Orders\nJOIN Customers ON Orders.CustomerId = Customers.Id");
        bench.window->findChild<QPushButton *>("runQuery")->click();
        wait([&] { return bench.window->findChild<QPushButton *>("saveView")->isEnabled(); }, "The query did not run");
        QTest::qWait(1500);
        shoot(bench.window.get(), "view-sql-editor.png");
        bench.queries()->discardDefinition();
        need(bench.sheets(), bench.failure);
    }

    void chartTheView() {
        auto *tab = bench.openTab("SalesByRegion");
        need(tab, bench.failure);
        Steps steps({[&](QWidget *modal) {
            auto *create = modal->findChild<QPushButton *>("createViewChart");
            if (modal->objectName() != "viewChartDialog" || !create->isEnabled() || bench.busy()) return false;
            pick(modal->findChild<QComboBox *>("viewChartSheet"), "Report");
            create->click();
            return true;
        }});
        tab->findChild<QAction *>("chartViewAction")->trigger();
        wait([&] { return steps.finished() && !bench.shown() && !bench.busy(); }, "The chart was not created");
        auto *layer = bench.window->findChild<ChartLayer *>("chartLayer");
        wait([&] { return !layer->overlays().isEmpty(); }, "The chart was not shown");
        // The number of orders is tiny beside the sales.
        const auto before = bench.ready->count();
        bench.window->findChild<QPushButton *>("removeSeries1")->click();
        need(bench.committed(before), bench.failure);
        QTest::qWait(2000);
        shoot(bench.window.get(), "view-chart.png");
        hideDocks({"Chart", "Issues"});
    }

    void changeAColumn() {
        showSheet("Customers");
        bench.columns(3, 1);
        bench.trigger("deleteColumnsAction", {yes()});
        auto *dialog = bench.prompt();
        need(dialog, bench.failure);
        shoot(dialog, "view-fix-affected.png");
        need(bench.cancelled(dialog), bench.failure);
    }
};
}

/// Called by doc_screenshots. Throws when a step of the guide does not work.
void captureViewGuide(const QString &outDir) { Guide(outDir).run(); }
