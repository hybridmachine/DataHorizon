// SPDX-License-Identifier: GPL-3.0-only
// Explicit measurement executable: timings are evidence, not CI pass thresholds.
#include "mainwindow.h"
#include "frozen_row_probe.h"
#include "peak_rss.h"
#include <QAction>
#include <QApplication>
#include <QDateTime>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLineEdit>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QPlainTextEdit>
#include <QSignalSpy>
#include <QSysInfo>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <algorithm>
#include <cmath>
#include <stdexcept>

static void require(bool ok, const char *message) {
    if (!ok) throw std::runtime_error(message);
}
template<class Predicate> static void waitFor(Predicate ready, const char *phase) {
    QElapsedTimer deadline; deadline.start();
    while (!ready() && deadline.elapsed()<15000) QTest::qWait(1);
    require(ready(),phase);
}
static QJsonObject distribution(QList<double> values) {
    require(!values.isEmpty(),"No timing samples");
    std::sort(values.begin(),values.end());
    const int n=int(values.size());
    return {{"samples",n},{"median_ms",n%2?values[n/2]:(values[n/2-1]+values[n/2])/2},
            {"p95_ms",values[int(std::ceil(n*.95))-1]},{"max_ms",values.last()}};
}

static void writeReport(const QString &path, const QJsonObject &report) {
    QFile output(path);
    require(output.open(QIODevice::WriteOnly),"Cannot write benchmark report");
    const auto bytes=QJsonDocument(report).toJson(QJsonDocument::Indented);
    require(output.write(bytes)==bytes.size() && output.flush(),"Cannot finish benchmark report");
}

// Exercise the shipping four views separately from the historical read-only overlay.
static QJsonObject measurePanes(MainWindow &window, QSignalSpy &opened, const int &requests) {
    auto *grid=window.findChild<QTableView *>("grid");
    auto *model=window.model();
    auto *address=window.findChild<QLineEdit *>("address");
    auto rowAt=[](int sample){return 60+93*sample;};
    auto colAt=[](int sample){return 10+34*(sample%5);};
    QJsonArray cells;
    for (int col=1;col<=160;++col)
        cells.append(QJsonObject{{"row",1},{"col",col},{"source",QString("Header %1").arg(col)},{"kind","text"}});
    for (int i=0;i<100;++i) {
        const int r=rowAt(i)+1, c=colAt(i)+1;
        cells.append(QJsonObject{{"row",r},{"col",2},{"source",QString("=$A%1*2").arg(r)}});
        cells.append(QJsonObject{{"row",r},{"col",c},{"source",QString("=$B%1+%2").arg(r).arg(c)}});
    }
    int before=opened.count();
    window.submit({{"action","edit"},{"cells",cells}});
    waitFor([&]{return opened.count()==before+1;},"Pane fixture edit timed out");
    grid->setCurrentIndex(model->index(2,2));
    auto *freeze=window.findChild<QAction *>("freezePanesAction");
    require(freeze && freeze->isEnabled(),"Freeze panes unavailable");
    before=opened.count();
    freeze->trigger();
    waitFor([&]{return opened.count()==before+1;},"Freeze save timed out");
    auto *top=window.findChild<QTableView *>("frozenTopRow");
    auto *left=window.findChild<QTableView *>("frozenFirstColumn");
    auto *corner=window.findChild<QTableView *>("frozenCorner");
    require(top && left && corner && corner->model()->rowCount()==2 && corner->model()->columnCount()==2,
            "Expected two frozen rows and columns");
    auto ready=[&] {
        bool complete=true;
        for (auto *view : {grid,top,left,corner}) {
            if (!view->isVisible()) return false;
            const int r0=view->rowAt(0), c0=view->columnAt(0);
            const int r1=view->rowAt(view->viewport()->height()-1), c1=view->columnAt(view->viewport()->width()-1);
            if (r0<0 || c0<0 || r1<r0 || c1<c0) return false;
            for (int r=r0;r<=r1;++r) for (int c=c0;c<=c1;++c) {
                view->model()->index(r,c).data();
                if (!model->loaded(model->index(r,c))) complete=false;
            }
        }
        return complete;
    };
    auto calculated=[&](int row,int col,int input) {
        auto current=[&](int column,int expected) {
            const auto cell=model->cell(model->index(row,column));
            return cell["calculation"]=="current" && cell["value"].toDouble()==expected;
        };
        return current(1,2*input) && current(col,2*input+col+1);
    };
    auto bounds=[](QTableView *view,int row,int col) {
        const QRect rect=view->visualRect(view->model()->index(row,col));
        require(view->viewport()->rect().intersects(rect),"Sample outside pane viewport");
        return QRect(view->viewport()->mapToGlobal(rect.topLeft()),rect.size());
    };
    QSignalSpy edits(model,&SheetModel::editRequested);
    QList<double> samples,keys,gaps;
    int peakTiles=0,peakCharge=0,peakSource=0;
    bool retained=true;
    const int firstRequest=requests;
    QElapsedTimer clock;
    clock.start();
    qint64 previous=0;
    QTimer heartbeat;
    heartbeat.setTimerType(Qt::PreciseTimer);
    QObject::connect(&heartbeat,&QTimer::timeout,&heartbeat,[&] {
        const auto now=clock.nsecsElapsed();
        gaps.append(static_cast<double>(now-previous)/1e6);
        previous=now;
    });
    heartbeat.start(1);
    for (int i=0;i<100;++i) {
        if (i==50) window.resize(820,620);
        const int row=rowAt(i), col=colAt(i);
        QElapsedTimer elapsed; elapsed.start();
        grid->scrollTo(model->index(row,col),QAbstractItemView::PositionAtCenter);
        QCoreApplication::processEvents();
        QElapsedTimer input; input.start();
        address->setFocus(); address->selectAll(); QTest::keyClicks(address,"D42");
        keys.append(static_cast<double>(input.nsecsElapsed())/1e6);
        require(address->text()=="D42","Pane navigation dropped address input");
        const bool focused=address->hasFocus();
        waitFor([&]{return ready() && calculated(row,col,row+1);},"Pane tiles or calculations timed out");
        for (auto *view : {grid,top,left,corner}) view->viewport()->repaint();
        samples.append(static_cast<double>(elapsed.nsecsElapsed())/1e6);
        retained=retained && focused && address->hasFocus();
        if (focused && address->hasFocus()) require(address->text()=="D42","Pane reply overwrote address draft");
        const auto body=bounds(grid,row,col), header=bounds(top,0,col), side=bounds(left,row,1);
        const auto origin=bounds(corner,0,1);
        require(body.left()==header.left() && body.width()==header.width() &&
                body.top()==side.top() && body.height()==side.height() &&
                header.top()==origin.top() && side.left()==origin.left(),"Frozen pane geometry drifted");
        require(top->model()->index(0,col).data().toString()==QString("Header %1").arg(col+1) &&
                corner->model()->index(0,1).data().toString()=="Header 2","Frozen header value changed");
        require(left->model()->index(row,1).data().toString()==QString::number(2*(row+1)) &&
                model->index(row,col).data().toString()==QString::number(2*(row+1)+col+1),
                "Visible frozen and body formulas differ from their expected values");
        const auto cache=model->cacheMetrics();
        peakTiles=qMax(peakTiles,cache["tiles"].toInt());
        peakCharge=qMax(peakCharge,cache["tile_charge_bytes"].toInt());
        peakSource=qMax(peakSource,cache["source_charge_bytes"].toInt());
        require(peakTiles<=16 && peakCharge<=cache["tile_budget_bytes"].toInt() &&
                peakSource<=cache["source_budget_bytes"].toInt(),"Pane cache exceeded budget");
    }
    QTest::qWait(5);
    heartbeat.stop();
    const int rangeCount=requests-firstRequest;
    require(edits.isEmpty(),"Pane navigation emitted an edit");
    if (QApplication::platformName()=="offscreen") require(retained,"Pane input probe lacked address focus");
    const int row=rowAt(99),col=colAt(99);
    left->setCurrentIndex(left->model()->index(row,0));
    left->setFocus();
    waitFor([&]{return model->sourceReady(model->index(row,0));},"Frozen source unavailable");
    left->edit(left->currentIndex());
    auto *editor=left->findChild<QLineEdit *>();
    require(editor,"Frozen input editor unavailable");
    editor->selectAll(); QTest::keyClicks(editor,"42");
    before=opened.count();
    QElapsedTimer edit; edit.start();
    QTest::keyClick(editor,Qt::Key_Return);
    waitFor([&]{return opened.count()==before+1 && calculated(row,col,42);},"Frozen edit failed to update both formulas");
    const double editMs=static_cast<double>(edit.nsecsElapsed())/1e6;
    require(edits.count()==1,"Frozen editor submitted the wrong number of edits");
    for (const QString &action : {QStringLiteral("undo"),QStringLiteral("redo")}) {
        before=opened.count();
        window.submit({{"action",action}});
        waitFor([&]{return opened.count()==before+1 && calculated(row,col,action=="undo"?row+1:42);},
                "Pane history failed to recalculate both formulas");
    }
    return {{"recorded_at_utc",QDateTime::currentDateTimeUtc().toString(Qt::ISODate)},
            {"os",QSysInfo::prettyProductName()},{"architecture",QSysInfo::currentCpuArchitecture()},
            {"qt",qVersion()},{"platform_plugin",QApplication::platformName()},
            {"device_pixel_ratio",window.devicePixelRatioF()},{"event_loop_gap",distribution(gaps)},
            {"targets",QJsonObject{{"viewport_p95_ms",150},{"input_stall_ms",50}}},
            {"dataset","10,000 rows, 160 headers, 100 pairs of dependent formulas, two frozen rows and columns"},
            {"scroll_to_current_panes",distribution(samples)},{"synthetic_address_key_dispatch",distribution(keys)},
            {"focused_address_retention_checked_all_samples",retained},{"scroll_range_responses",rangeCount},
            {"sampled_peak_tiles",peakTiles},{"sampled_peak_tile_bytes",peakCharge},{"sampled_peak_source_bytes",peakSource},
            {"gui_peak_rss_bytes",double(processPeakRssBytes())},{"edit_to_current_formulas_ms",editMs},
            {"managed_editor_requests",edits.count()},{"undo_redo_checked",true},
            {"limitations","Synthetic input and Qt paints exclude physical interaction, screen readers and compositor delay."}};
}

int main(int argc, char **argv) {
    QApplication app(argc,argv);
    try {
        const bool panes=argc==3 && QByteArray(argv[2])=="--panes";
        require(argc==2 || panes,"Usage: desktop_benchmark output.json [--panes]");
        QTemporaryDir temp; require(temp.isValid(),"Cannot create benchmark directory");
        StartupOptions options; options.automaticWorkbook=false;
        options.viewStatePath=temp.filePath("views.ini");
        MainWindow window(options);
        QSignalSpy service(&window,&MainWindow::serviceReady), opened(&window,&MainWindow::workbookReady);
        window.show(); waitFor([&]{return service.count()==1;},"Service startup timed out");
        if(QApplication::platformName()!="offscreen") {
            window.raise(); window.activateWindow();
            QCoreApplication::processEvents();
        }
        QElapsedTimer first; first.start();
        window.openBook(temp.filePath("benchmark.dhwb"),true);
        waitFor([&]{return opened.count()==1;},"Workbook open timed out");
        auto *grid=window.findChild<QTableView *>("grid");
        auto *address=window.findChild<QLineEdit *>("address");
        auto *model=window.model();
        auto visibleReady=[&] {
            const int top=qMax(0,grid->rowAt(0)), left=qMax(0,grid->columnAt(0));
            const int bottom=grid->rowAt(grid->viewport()->height()-1), right=grid->columnAt(grid->viewport()->width()-1);
            bool ready=bottom>=top && right>=left;
            for (int row=top;row<=bottom;++row) for (int col=left;col<=right;++col) {
                const auto index=model->index(row,col); model->data(index,Qt::DisplayRole);
                ready=ready && model->loaded(index);
            }
            return ready;
        };
        waitFor(visibleReady,"First viewport timed out"); grid->viewport()->repaint();
        const double firstMs=static_cast<double>(first.nsecsElapsed())/1e6;
        QJsonArray cells;
        for (int row=1;row<=10000;++row) cells.append(QJsonObject{{"row",row},{"col",1},{"source",QString::number(row)}});
        window.submit({{"action","edit"},{"cells",cells}});
        waitFor([&]{return opened.count()==2;},"Dataset edit timed out"); waitFor(visibleReady,"Dataset viewport timed out");
        int requests=0;
        auto *network=window.findChild<QNetworkAccessManager *>(); require(network,"Missing REST transport");
        QObject::connect(network,&QNetworkAccessManager::finished,&app,[&](QNetworkReply *reply) {
            if (reply->url().path().endsWith("/range")) ++requests;
        });
        if (panes) {
            writeReport(QString::fromLocal8Bit(argv[1]),measurePanes(window,opened,requests));
            return 0;
        }
        QElapsedTimer clock; clock.start();
        qint64 previous=clock.nsecsElapsed();
        QList<double> gaps, scroll, jumps, input;
        QTimer heartbeat; heartbeat.setTimerType(Qt::PreciseTimer); heartbeat.setInterval(1);
        QObject::connect(&heartbeat,&QTimer::timeout,&app,[&] {
            const auto now=clock.nsecsElapsed(); gaps.append(static_cast<double>(now-previous)/1e6); previous=now;
        });
        heartbeat.start();
        auto navigate=[&](int row, QList<double> &samples) {
            QElapsedTimer elapsed; elapsed.start();
            grid->scrollTo(model->index(row,0),QAbstractItemView::PositionAtCenter);
            // Dispatch input while uncached viewport requests are in flight.
            QCoreApplication::processEvents();
            QElapsedTimer keys; keys.start();
            address->setFocus(); address->selectAll(); QTest::keyClicks(address,"A12345");
            require(address->text()=="A12345","Address input was lost during scrolling");
            input.append(static_cast<double>(keys.nsecsElapsed())/1e6);
            try { waitFor(visibleReady,"Scroll viewport timed out"); }
            catch (...) { qCritical()<<"Row"<<row<<"issues:"<<window.findChild<QPlainTextEdit *>("operationIssues")->toPlainText(); throw; }
            grid->viewport()->repaint();
            samples.append(static_cast<double>(elapsed.nsecsElapsed())/1e6);
        };
        for (int sample=0;sample<100;++sample) navigate(40+sample*64,scroll);
        const int scrollRequests=requests;
        for (int sample=0;sample<100;++sample) navigate(sample%2?900000+sample*64:10000+sample*64,jumps);
        const int jumpRequests=requests-scrollRequests;
        heartbeat.stop();
        QJsonArray headers;
        for(int col=1;col<=256;++col) headers.append(QJsonObject{{"row",1},{"col",col},{"source",QString("Header %1").arg(col)},{"kind","text"}});
        window.submit({{"action","edit"},{"cells",headers}});
        waitFor([&]{return opened.count()==3;},"Header fixture edit timed out");
        FrozenRowProbe frozen(grid);
        grid->setColumnWidth(0,150);
        grid->setRowHeight(0,30);
        int edits=0;
        QObject::connect(model,&SheetModel::editRequested,&frozen.view,[&]{++edits;});
        auto frozenReady=[&] {
            const int left=qMax(0,frozen.view.columnAt(0));
            const int right=frozen.view.columnAt(frozen.view.viewport()->width()-1);
            bool ready=right>=left;
            for(int col=left;col<=right;++col) {
                frozen.model.data(frozen.model.index(0,col));
                ready=ready && model->loaded(model->index(0,col));
            }
            return ready;
        };
        QList<double> frozenTimes, frozenInput;
        bool focusedRetention=true;
        const int frozenStart=requests;
        previous=clock.nsecsElapsed(); heartbeat.start();
        for(int sample=0;sample<100;++sample) {
            if(sample==50) { window.resize(820,620); QCoreApplication::processEvents(); }
            QElapsedTimer elapsed; elapsed.start();
            grid->scrollTo(model->index(20000+sample*64,(sample%4)*32),QAbstractItemView::PositionAtTop);
            QCoreApplication::processEvents();
            QElapsedTimer keys; keys.start();
            address->setFocus(); address->selectAll(); QTest::keyClicks(address,"B42");
            require(address->text()=="B42","Input was lost during frozen-row scrolling");
            const bool focusedBefore=address->hasFocus();
            frozenInput.append(static_cast<double>(keys.nsecsElapsed())/1e6);
            waitFor([&]{return visibleReady() && frozenReady();},"Frozen/body viewport timed out");
            const bool retainedFocus=focusedBefore && address->hasFocus();
            focusedRetention=focusedRetention && retainedFocus;
            if(retainedFocus) require(address->text()=="B42","Viewport reply overwrote the address draft");
            const int col=qMax(0,frozen.view.columnAt(0));
            const QRect top=frozen.view.visualRect(frozen.model.index(0,col));
            const QRect body=grid->visualRect(model->index(grid->rowAt(0),col));
            require(frozen.view.pos()==grid->viewport()->pos() && frozen.view.isVisible(),"Frozen overlay moved out of its viewport");
            require(top.left()==body.left() && top.width()==body.width() && top.top()==0,"Frozen column geometry drifted");
            require(frozen.model.data(frozen.model.index(0,col)).toString()==QString("Header %1").arg(col+1),"Frozen header changed with vertical scrolling");
            frozen.view.viewport()->repaint();
            frozenTimes.append(static_cast<double>(elapsed.nsecsElapsed())/1e6);
        }
        require(edits==0,"Frozen navigation generated a managed edit");
        if(QApplication::platformName()=="offscreen") require(focusedRetention,"Offscreen input probe lacked address focus");
        const auto cache=model->cacheMetrics();
        require(cache["tiles"].toInt()<=16 && cache["tile_charge_bytes"].toInt()<=cache["tile_budget_bytes"].toInt(),"Frozen view exceeded shared tile cache");
        require(cache["source_charge_bytes"].toInt()<=cache["source_budget_bytes"].toInt(),"Source cache exceeded budget");
        const QFileInfo reportPath(QString::fromLocal8Bit(argv[1]));
        const auto screenshot=reportPath.dir().filePath(reportPath.completeBaseName()+"-frozen-row.png");
        require(window.grab().save(screenshot),"Cannot save frozen-row screenshot");
        QTest::qWait(5); heartbeat.stop();
        QJsonObject report{{"recorded_at_utc",QDateTime::currentDateTimeUtc().toString(Qt::ISODate)},
            {"os",QSysInfo::prettyProductName()},{"architecture",QSysInfo::currentCpuArchitecture()},
            {"qt",qVersion()},{"platform_plugin",QApplication::platformName()},
            {"gui_peak_rss_bytes",double(processPeakRssBytes())},
            {"dataset","10,000 numeric cells in column A; distant jumps include empty sparse regions"},
            {"first_blank_usable_viewport_ms",firstMs},{"scroll_to_usable_viewport",distribution(scroll)},
            {"distant_jump_to_usable_viewport",distribution(jumps)},{"synthetic_address_key_dispatch",distribution(input)},
            {"event_loop_gap",distribution(gaps)},{"scroll_range_responses",scrollRequests},
            {"distant_jump_range_responses",jumpRequests},
            {"frozen_row",QJsonObject{{"scroll_to_usable_viewport",distribution(frozenTimes)},
                {"synthetic_address_key_dispatch",distribution(frozenInput)},
                {"focused_address_retention_checked_all_samples",focusedRetention},
                {"range_responses",requests-frozenStart},{"managed_edit_requests",edits},{"cache",cache},
                {"screenshot",QFileInfo(screenshot).fileName()},{"scope","Read-only display probe; not installed or persisted"}}},
            {"targets",QJsonObject{{"viewport_p95_ms",150},{"input_stall_ms",50}}},
            {"limitations",QJsonArray{"One process launch; first viewport is not a cold OS-cache measurement.",
                "Synthetic Qt input and synchronous Qt paints exclude physical input/compositor latency.",
                "Offscreen runs do not qualify native interaction, accessibility, high DPI or another platform.",
                "Focused address retention is only checked when widget focus is available; inspect its explicit flag in native runs.",
                "RSS applies to this 10,000-cell GUI workload; frozen-row editing/focus/selection, persistence, hidden columns and multiple frozen edges remain unqualified."}}};
        writeReport(QString::fromLocal8Bit(argv[1]),report);
        return 0;
    } catch (const std::exception &error) {
        qCritical("%s",error.what()); return 1;
    }
}
