// SPDX-License-Identifier: GPL-3.0-only
#include "cellattachments.h"
#include "cellpaint.h"
#include "mainwindow.h"
#include "sheetmodel.h"

#include <QAbstractTableModel>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDockWidget>
#include <QImage>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QMessageBox>
#include <QPainter>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QScopeGuard>
#include <QSignalSpy>
#include <QStyleOptionViewItem>
#include <QTabBar>
#include <QTableView>
#include <QTemporaryDir>
#include <QTimer>
#include <QTreeWidget>
#include <QUrl>
#include <QtTest>

namespace {

class SyntheticCellModel : public QAbstractTableModel {
public:
    QJsonObject cellObj;
    QString displayText;

    int rowCount(const QModelIndex &parent = {}) const override { return parent.isValid() ? 0 : 1; }
    int columnCount(const QModelIndex &parent = {}) const override { return parent.isValid() ? 0 : 1; }
    QVariant data(const QModelIndex &index, int role = Qt::DisplayRole) const override {
        if (!index.isValid()) return {};
        if (role == Qt::DisplayRole) return displayText;
        if (role == SheetModel::CellRole) return QVariant::fromValue(cellObj);
        return {};
    }
};

bool waitForCellLoaded(SheetModel *model, int row0, int col0, int timeoutMs = 8000) {
    return QTest::qWaitFor([&] {
        const auto idx = model->index(row0, col0);
        if (!model->loaded(idx)) {
            (void)model->cell(idx);
            return false;
        }
        return true;
    }, timeoutMs);
}

bool waitForCellPredicate(SheetModel *model, int row0, int col0, const std::function<bool(const QJsonObject &)> &pred, int timeoutMs = 8000) {
    return QTest::qWaitFor([&] {
        const auto idx = model->index(row0, col0);
        if (!model->loaded(idx)) {
            (void)model->cell(idx);
            return false;
        }
        return pred(model->cell(idx));
    }, timeoutMs);
}

bool submitAndWait(MainWindow &window, const QJsonObject &op, int timeoutMs = 8000) {
    QSignalSpy done(&window, &MainWindow::operationFinished);
    QSignalSpy ready(&window, &MainWindow::workbookReady);
    const QString id = window.submit(op);
    if (id.isEmpty()) return false;
    if (done.isEmpty() && !done.wait(timeoutMs)) return false;
    if (!done.last().at(0).toBool()) return false;
    if (ready.isEmpty() && !ready.wait(timeoutMs)) return false;
    return true;
}

} // namespace

class AttachmentsDesktopTests : public QObject {
    Q_OBJECT

private slots:
    void offscreenCellPaintRichTextHyperlinkAndComments() {
        // 1. Rich-text runs (red bold left run, blue italic right run) + out-of-range run tolerance
        {
            SyntheticCellModel sm;
            sm.displayText = QStringLiteral("Hello World");
            sm.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("text")},
                {QStringLiteral("display"), sm.displayText},
                {QStringLiteral("rich_text"), QJsonObject{
                    {QStringLiteral("runs"), QJsonArray{
                        QJsonObject{{QStringLiteral("start"), 0}, {QStringLiteral("end"), 5},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("bold"), true}, {QStringLiteral("text_color"), QStringLiteral("#DC2626")}}}},
                        QJsonObject{{QStringLiteral("start"), 6}, {QStringLiteral("end"), 999},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("italic"), true}, {QStringLiteral("text_color"), QStringLiteral("#1D4ED8")}}}},
                    }}
                }},
            };
            QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{}, sm.cellObj));

            QImage img(160, 32, QImage::Format_ARGB32_Premultiplied);
            img.fill(Qt::white);
            QPainter painter(&img);
            QStyleOptionViewItem opt;
            opt.rect = QRect(0, 0, 160, 32);
            opt.palette = QApplication::palette();
            opt.palette.setColor(QPalette::Base, Qt::white);
            opt.palette.setColor(QPalette::Text, Qt::black);
            opt.font = QFont(QStringLiteral("Sans Serif"), 11);
            CellPaint::paintCellContent(&painter, opt, sm.index(0, 0), nullptr, QJsonObject{}, nullptr);
            painter.end();

            bool sawRed = false;
            bool sawBlue = false;
            for (int y = 0; y < img.height(); ++y) {
                for (int x = 0; x < img.width(); ++x) {
                    const QColor c = img.pixelColor(x, y);
                    if (c.red() > c.blue() + 60 && c.red() > c.green() + 60) sawRed = true;
                    if (c.blue() > c.red() + 60 && c.blue() > c.green() + 40) sawBlue = true;
                }
            }
            QVERIFY2(sawRed, "Expected red-colored rich-text run pixels");
            QVERIFY2(sawBlue, "Expected blue-colored rich-text run pixels");

            // Rotated rich text renders cleanly without crashing
            QImage rotImg(120, 60, QImage::Format_ARGB32_Premultiplied);
            rotImg.fill(Qt::white);
            QPainter rotPainter(&rotImg);
            opt.rect = QRect(0, 0, 120, 60);
            CellPaint::paintCellContent(&rotPainter, opt, sm.index(0, 0), nullptr,
                                        QJsonObject{{QStringLiteral("rotation"), 45}}, nullptr);
            rotPainter.end();
        }

        // 2. Hyperlink default accessible link blue + underline when style does not override
        {
            SyntheticCellModel sm;
            sm.displayText = QStringLiteral("Visit Site");
            sm.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("text")},
                {QStringLiteral("display"), sm.displayText},
                {QStringLiteral("hyperlink"), QJsonObject{
                    {QStringLiteral("target"), QStringLiteral("https://example.com/")},
                    {QStringLiteral("target_kind"), QStringLiteral("url")},
                }},
            };
            QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{}, sm.cellObj));

            QImage img(140, 28, QImage::Format_ARGB32_Premultiplied);
            img.fill(Qt::white);
            QPainter painter(&img);
            QStyleOptionViewItem opt;
            opt.rect = QRect(0, 0, 140, 28);
            opt.palette = QApplication::palette();
            opt.palette.setColor(QPalette::Base, Qt::white);
            opt.palette.setColor(QPalette::Text, Qt::black);
            opt.font = QFont(QStringLiteral("Sans Serif"), 10);
            CellPaint::paintCellContent(&painter, opt, sm.index(0, 0), nullptr, QJsonObject{}, nullptr);
            painter.end();

            bool sawLinkBlue = false;
            for (int y = 0; y < img.height(); ++y) {
                for (int x = 0; x < img.width(); ++x) {
                    const QColor c = img.pixelColor(x, y);
                    if (c.blue() > c.red() + 60) sawLinkBlue = true;
                }
            }
            QVERIFY2(sawLinkBlue, "Expected default hyperlink blue pixels");
        }

        // 3. Comment top-right 6px corner triangle (unresolved vs resolved, including blank cell)
        {
            SyntheticCellModel openModel;
            openModel.displayText = QString();
            openModel.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("blank")},
                {QStringLiteral("comment"), QJsonObject{
                    {QStringLiteral("resolved"), false},
                    {QStringLiteral("entry_count"), 1},
                    {QStringLiteral("author"), QStringLiteral("Alice")},
                    {QStringLiteral("preview"), QStringLiteral("Check")},
                }},
            };
            QVERIFY(CellPaint::needsCustomCellPaint(QJsonObject{}, openModel.cellObj));

            QImage openImg(100, 28, QImage::Format_ARGB32_Premultiplied);
            openImg.fill(Qt::white);
            QPainter p1(&openImg);
            QStyleOptionViewItem opt;
            opt.rect = QRect(0, 0, 100, 28);
            opt.palette = QApplication::palette();
            opt.palette.setColor(QPalette::Base, Qt::white);
            CellPaint::paintCellContent(&p1, opt, openModel.index(0, 0), nullptr, QJsonObject{}, nullptr);
            p1.end();

            const QColor openCorner = openImg.pixelColor(98, 1);
            QCOMPARE(openCorner, QColor(QStringLiteral("#6D28D9")));
            QCOMPARE(openImg.pixelColor(10, 10), QColor(Qt::white));

            SyntheticCellModel resolvedModel;
            resolvedModel.displayText = QString();
            resolvedModel.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("blank")},
                {QStringLiteral("comment"), QJsonObject{
                    {QStringLiteral("resolved"), true},
                    {QStringLiteral("entry_count"), 1},
                    {QStringLiteral("author"), QStringLiteral("Alice")},
                    {QStringLiteral("preview"), QStringLiteral("Done")},
                }},
            };
            QImage resolvedImg(100, 28, QImage::Format_ARGB32_Premultiplied);
            resolvedImg.fill(Qt::white);
            QPainter p2(&resolvedImg);
            CellPaint::paintCellContent(&p2, opt, resolvedModel.index(0, 0), nullptr, QJsonObject{}, nullptr);
            p2.end();

            const QColor resolvedCorner = resolvedImg.pixelColor(98, 1);
            QCOMPARE(resolvedCorner, QColor(QStringLiteral("#2E7D32")));
            QVERIFY(resolvedCorner != openCorner);

            // Light theme with dark selection highlight switches comment corner triangle to high-contrast light violet
            QImage selImg(100, 28, QImage::Format_ARGB32_Premultiplied);
            selImg.fill(Qt::white);
            QPainter pSel(&selImg);
            QStyleOptionViewItem selOpt = opt;
            selOpt.state |= QStyle::State_Selected;
            selOpt.palette.setColor(QPalette::Base, Qt::white);
            selOpt.palette.setColor(QPalette::Highlight, QColor(QStringLiteral("#1E3A8A")));
            selOpt.palette.setColor(QPalette::HighlightedText, Qt::white);
            CellPaint::paintCellContent(&pSel, selOpt, openModel.index(0, 0), nullptr, QJsonObject{}, nullptr);
            pSel.end();
            QCOMPARE(selImg.pixelColor(98, 1), QColor(QStringLiteral("#A78BFA")));

            // mailto: link with spaces in query parameter opens cleanly after confirmation
            QList<QUrl> mailtoOpened;
            CellAttachments::setExternalUrlOpener([&](const QUrl &u) {
                mailtoOpened.append(u);
                return true;
            });
            QTimer::singleShot(0, this, [&] {
                auto *poll = new QTimer(this);
                QObject::connect(poll, &QTimer::timeout, this, [poll] {
                    if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                        box && box->objectName() == QLatin1String("hyperlinkConfirmDialog")) {
                        box->findChild<QPushButton *>(QStringLiteral("openLinkConfirmButton"))->click();
                        poll->stop();
                        poll->deleteLater();
                    }
                });
                poll->start(10);
            });
            QVERIFY(CellAttachments::confirmAndOpenExternalLink(
                nullptr, QStringLiteral("mailto"), QStringLiteral("mailto:team@example.com?subject=Q1 Budget")));
            QCOMPARE(mailtoOpened.size(), 1);
            QCOMPARE(mailtoOpened.first().scheme(), QStringLiteral("mailto"));
            CellAttachments::setExternalUrlOpener({});
        }

        // 4. UTF-16 surrogate pair (emoji + styled run), unwrapped right/center alignment,
        //    superscript/subscript, and double underline strokes
        {
            // Surrogate pair: U+1F600 (1 codepoint = 2 UTF-16 units), followed by "OK" at codepoints [1, 3)
            SyntheticCellModel emojiModel;
            emojiModel.displayText = QString::fromUtf8("\xF0\x9F\x98\x80OK");
            emojiModel.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("text")},
                {QStringLiteral("display"), emojiModel.displayText},
                {QStringLiteral("rich_text"), QJsonObject{
                    {QStringLiteral("runs"), QJsonArray{
                        QJsonObject{{QStringLiteral("start"), 1}, {QStringLiteral("end"), 3},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("bold"), true}, {QStringLiteral("text_color"), QStringLiteral("#DC2626")}}}},
                    }}
                }},
            };
            QImage emojiImg(120, 32, QImage::Format_ARGB32_Premultiplied);
            emojiImg.fill(Qt::white);
            QPainter pEmoji(&emojiImg);
            QStyleOptionViewItem opt;
            opt.rect = QRect(0, 0, 120, 32);
            opt.palette = QApplication::palette();
            opt.palette.setColor(QPalette::Base, Qt::white);
            opt.palette.setColor(QPalette::Text, Qt::black);
            opt.font = QFont(QStringLiteral("Helvetica"), 11);
            CellPaint::paintCellContent(&pEmoji, opt, emojiModel.index(0, 0), nullptr, QJsonObject{}, nullptr);
            pEmoji.end();
            bool sawRedAfterEmoji = false;
            for (int y = 0; y < emojiImg.height(); ++y) {
                for (int x = 0; x < emojiImg.width(); ++x) {
                    const QColor c = emojiImg.pixelColor(x, y);
                    if (c.red() > c.blue() + 60 && c.red() > c.green() + 60) sawRedAfterEmoji = true;
                }
            }
            QVERIFY2(sawRedAfterEmoji, "Expected red pixels for codepoint run following surrogate-pair emoji");

            // Unwrapped right-aligned & center-aligned rich text (no double-offset)
            SyntheticCellModel alignModel;
            alignModel.displayText = QStringLiteral("Hi");
            alignModel.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("text")},
                {QStringLiteral("display"), alignModel.displayText},
                {QStringLiteral("rich_text"), QJsonObject{
                    {QStringLiteral("runs"), QJsonArray{
                        QJsonObject{{QStringLiteral("start"), 0}, {QStringLiteral("end"), 2},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("text_color"), QStringLiteral("#DC2626")}}}},
                    }}
                }},
            };
            opt.rect = QRect(0, 0, 240, 32);

            QImage rightImg(240, 32, QImage::Format_ARGB32_Premultiplied);
            rightImg.fill(Qt::white);
            QPainter pRight(&rightImg);
            CellPaint::paintCellContent(&pRight, opt, alignModel.index(0, 0), nullptr,
                                        QJsonObject{{QStringLiteral("align"), QStringLiteral("right")}, {QStringLiteral("wrap"), false}}, nullptr);
            pRight.end();
            int rightMinX = 240, rightMaxX = -1;
            for (int y = 0; y < rightImg.height(); ++y) {
                for (int x = 0; x < rightImg.width(); ++x) {
                    if (rightImg.pixelColor(x, y).red() > rightImg.pixelColor(x, y).blue() + 50) {
                        rightMinX = qMin(rightMinX, x);
                        rightMaxX = qMax(rightMaxX, x);
                    }
                }
            }
            QVERIFY2(rightMaxX > 180 && rightMinX > 140, qPrintable(QStringLiteral("Right-aligned rich text bounds [%1, %2]").arg(rightMinX).arg(rightMaxX)));

            QImage centerImg(240, 32, QImage::Format_ARGB32_Premultiplied);
            centerImg.fill(Qt::white);
            QPainter pCenter(&centerImg);
            CellPaint::paintCellContent(&pCenter, opt, alignModel.index(0, 0), nullptr,
                                        QJsonObject{{QStringLiteral("align"), QStringLiteral("center")}, {QStringLiteral("wrap"), false}}, nullptr);
            pCenter.end();
            int centerMinX = 240, centerMaxX = -1;
            for (int y = 0; y < centerImg.height(); ++y) {
                for (int x = 0; x < centerImg.width(); ++x) {
                    if (centerImg.pixelColor(x, y).red() > centerImg.pixelColor(x, y).blue() + 50) {
                        centerMinX = qMin(centerMinX, x);
                        centerMaxX = qMax(centerMaxX, x);
                    }
                }
            }
            QVERIFY2(centerMinX > 70 && centerMaxX < 170, qPrintable(QStringLiteral("Center-aligned rich text bounds [%1, %2]").arg(centerMinX).arg(centerMaxX)));

            // Superscript/subscript + double underline run
            SyntheticCellModel scriptModel;
            scriptModel.displayText = QStringLiteral("H2O Double");
            scriptModel.cellObj = QJsonObject{
                {QStringLiteral("kind"), QStringLiteral("text")},
                {QStringLiteral("display"), scriptModel.displayText},
                {QStringLiteral("rich_text"), QJsonObject{
                    {QStringLiteral("runs"), QJsonArray{
                        QJsonObject{{QStringLiteral("start"), 1}, {QStringLiteral("end"), 2},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("vert_align"), QStringLiteral("subscript")}}}},
                        QJsonObject{{QStringLiteral("start"), 4}, {QStringLiteral("end"), 10},
                                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("underline"), QStringLiteral("double")}, {QStringLiteral("text_color"), QStringLiteral("#1D4ED8")}}}},
                    }}
                }},
            };
            QImage scriptImg(180, 36, QImage::Format_ARGB32_Premultiplied);
            scriptImg.fill(Qt::white);
            QPainter pScript(&scriptImg);
            opt.rect = QRect(0, 0, 180, 36);
            CellPaint::paintCellContent(&pScript, opt, scriptModel.index(0, 0), nullptr, QJsonObject{}, nullptr);
            pScript.end();
            bool sawDoubleUlBlue = false;
            for (int y = 0; y < scriptImg.height(); ++y) {
                for (int x = 0; x < scriptImg.width(); ++x) {
                    const QColor c = scriptImg.pixelColor(x, y);
                    if (c.blue() > c.red() + 60) sawDoubleUlBlue = true;
                }
            }
            QVERIFY2(sawDoubleUlBlue, "Expected blue double-underlined rich-text run pixels");
        }
    }

    void hyperlinkDialogValidationAndPayloads() {
        // Blank cell creation dialog
        HyperlinkDialog dlg(QStringLiteral("B2"), QJsonObject{}, true);
        auto *kindCombo = dlg.findChild<QComboBox *>(QStringLiteral("hyperlinkKindCombo"));
        auto *targetEdit = dlg.findChild<QLineEdit *>(QStringLiteral("hyperlinkTargetEdit"));
        auto *tooltipEdit = dlg.findChild<QLineEdit *>(QStringLiteral("hyperlinkTooltipEdit"));
        auto *displayEdit = dlg.findChild<QLineEdit *>(QStringLiteral("hyperlinkDisplayEdit"));
        auto *writeCheck = dlg.findChild<QCheckBox *>(QStringLiteral("hyperlinkWriteDisplayCheck"));
        auto *okBtn = dlg.findChild<QPushButton *>(QStringLiteral("hyperlinkOkButton"));
        auto *valLabel = dlg.findChild<QLabel *>(QStringLiteral("hyperlinkValidationLabel"));
        QVERIFY(kindCombo && targetEdit && tooltipEdit && displayEdit && writeCheck && okBtn && valLabel);
        QVERIFY(dlg.findChild<QPushButton *>(QStringLiteral("hyperlinkRemoveButton")) == nullptr);
        QVERIFY(writeCheck->isEnabled());
        QVERIFY(!okBtn->isEnabled());

        // Unsafe schemes rejected live across every target_kind (including scheme!A1 bypass attempts)
        for (const QString &unsafe : {QStringLiteral("javascript:alert(1)"),
                                      QStringLiteral("javascript:alert(1)!A1"),
                                      QStringLiteral("vbscript:msgbox(1)"),
                                      QStringLiteral("data:text/html,<b>hi</b>")}) {
            QVERIFY2(CellAttachments::inferHyperlinkKind(unsafe).isEmpty(),
                     qPrintable(QStringLiteral("inferHyperlinkKind should reject %1").arg(unsafe)));
            targetEdit->setText(unsafe);
            QVERIFY2(!okBtn->isEnabled(), qPrintable(QStringLiteral("Unsafe target should be rejected: %1").arg(unsafe)));
            QVERIFY(!valLabel->text().isEmpty());
        }
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("location")));
        targetEdit->setText(QStringLiteral("javascript:alert(1)!A1"));
        QVERIFY2(!okBtn->isEnabled(), "javascript:alert(1)!A1 must be rejected even under location kind");

        // Hashbang URL ending in !A1 must be accepted as a valid Web URL (not misclassified as location)
        QCOMPARE(CellAttachments::inferHyperlinkKind(QStringLiteral("https://example.com/app#!A1")), QStringLiteral("url"));
        QVERIFY(CellAttachments::validateHyperlink(QStringLiteral("url"), QStringLiteral("https://example.com/app#!A1")).valid);
        QVERIFY(!CellAttachments::parseInternalLocation(QStringLiteral("https://example.com/app#!A1")).isRange);
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("url")));
        targetEdit->setText(QStringLiteral("https://example.com/app#!A1"));
        QVERIFY(okBtn->isEnabled());

        // Valid Web URL
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("url")));
        targetEdit->setText(QStringLiteral("https://example.com/report"));
        tooltipEdit->setText(QStringLiteral("Quarterly report"));
        displayEdit->setText(QStringLiteral("Report"));
        writeCheck->setChecked(true);
        QVERIFY(okBtn->isEnabled());
        const QJsonObject urlPayload = dlg.savePayload(QStringLiteral("sheet-1"), 2, 2);
        QCOMPARE(urlPayload.value(QStringLiteral("action")).toString(), QStringLiteral("hyperlink_set"));
        QCOMPARE(urlPayload.value(QStringLiteral("target_kind")).toString(), QStringLiteral("url"));
        QCOMPARE(urlPayload.value(QStringLiteral("target")).toString(), QStringLiteral("https://example.com/report"));
        QCOMPARE(urlPayload.value(QStringLiteral("tooltip")).toString(), QStringLiteral("Quarterly report"));
        QCOMPARE(urlPayload.value(QStringLiteral("display")).toString(), QStringLiteral("Report"));
        QCOMPARE(urlPayload.value(QStringLiteral("write_display_if_blank")).toBool(), true);

        // Email validation
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("mailto")));
        targetEdit->setText(QStringLiteral("mailto:"));
        QVERIFY(!okBtn->isEnabled());
        targetEdit->setText(QStringLiteral("mailto:team@example.com"));
        QVERIFY(okBtn->isEnabled());

        // Internal location validation & parser
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("location")));
        targetEdit->setText(QStringLiteral("'Q1 Sales'!$B$2:$D$5"));
        QVERIFY(okBtn->isEnabled());
        const auto loc = CellAttachments::parseInternalLocation(QStringLiteral("'Q1 ''East'''!$B$2:$D$5"));
        QVERIFY(loc.isRange);
        QCOMPARE(loc.sheetName, QStringLiteral("Q1 'East'"));
        QCOMPARE(loc.r1, 2);
        QCOMPARE(loc.c1, 2);
        QCOMPARE(loc.r2, 5);
        QCOMPARE(loc.c2, 4);
        const auto namedLoc = CellAttachments::parseInternalLocation(QStringLiteral("TaxRate"));
        QVERIFY(!namedLoc.isRange);
        QCOMPARE(namedLoc.definedName, QStringLiteral("TaxRate"));

        // File / UNC path validation
        kindCombo->setCurrentIndex(kindCombo->findData(QStringLiteral("file")));
        targetEdit->setText(QStringLiteral("\\\\fileserver\\finance\\q1.xlsx"));
        QVERIFY(okBtn->isEnabled());
        QVERIFY(valLabel->text().contains(QStringLiteral("never opened automatically")));

        // Editing existing link on non-blank cell exposes Remove Link and disables write-if-blank
        HyperlinkDialog editDlg(
            QStringLiteral("A1"),
            QJsonObject{
                {QStringLiteral("target_kind"), QStringLiteral("url")},
                {QStringLiteral("target"), QStringLiteral("https://example.com/")},
                {QStringLiteral("tooltip"), QStringLiteral("Home")},
            },
            false);
        QVERIFY(!editDlg.findChild<QCheckBox *>(QStringLiteral("hyperlinkWriteDisplayCheck"))->isEnabled());
        auto *removeBtn = editDlg.findChild<QPushButton *>(QStringLiteral("hyperlinkRemoveButton"));
        QVERIFY(removeBtn != nullptr);
        removeBtn->click();
        QVERIFY(editDlg.removeRequested());
        const QJsonObject delPayload = editDlg.savePayload(QStringLiteral("sheet-1"), 1, 1);
        QCOMPARE(delPayload.value(QStringLiteral("action")).toString(), QStringLiteral("hyperlink_delete"));
        QCOMPARE(delPayload.value(QStringLiteral("row")).toInt(), 1);
        QCOMPARE(delPayload.value(QStringLiteral("col")).toInt(), 1);
    }

    void hyperlinkSafetyAndNavigationEndToEnd() {
        QList<QUrl> openedUrls;
        CellAttachments::setExternalUrlOpener([&](const QUrl &url) {
            openedUrls.append(url);
            return true;
        });
        auto restoreOpener = qScopeGuard([] { CellAttachments::setExternalUrlOpener({}); });

        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath(QStringLiteral("views-links.ini"));
        MainWindow window(opts);
        QSignalSpy svcReady(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(svcReady.count() > 0 || svcReady.wait(15000));

        QSignalSpy bookReady(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath(QStringLiteral("links.dhwb")), true);
        QVERIFY(bookReady.count() > 0 || bookReady.wait(15000));

        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
        auto *tabs = window.findChild<QTabBar *>(QStringLiteral("sheets"));
        QVERIFY(model && grid && tabs);

        // Add Sheet2 for internal location jump
        QVERIFY(submitAndWait(window, QJsonObject{{QStringLiteral("action"), QStringLiteral("sheet_add")}, {QStringLiteral("name"), QStringLiteral("Sheet2")}}));
        QCOMPARE(tabs->count(), 2);
        tabs->setCurrentIndex(0);
        QVERIFY(waitForCellLoaded(model, 0, 0));

        // Create external URL link on A1 via Insert -> Link... dialog
        grid->setCurrentIndex(model->index(0, 0));
        QSignalSpy linkDone(&window, &MainWindow::operationFinished);
        QSignalSpy linkReady(&window, &MainWindow::workbookReady);
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *modal = QApplication::activeModalWidget(); modal && modal->objectName() == QLatin1String("hyperlinkDialog")) {
                    modal->findChild<QLineEdit *>(QStringLiteral("hyperlinkTargetEdit"))->setText(QStringLiteral("https://example.com/docs"));
                    modal->findChild<QLineEdit *>(QStringLiteral("hyperlinkTooltipEdit"))->setText(QStringLiteral("Project Docs"));
                    modal->findChild<QLineEdit *>(QStringLiteral("hyperlinkDisplayEdit"))->setText(QStringLiteral("Docs"));
                    modal->findChild<QCheckBox *>(QStringLiteral("hyperlinkWriteDisplayCheck"))->setChecked(true);
                    qobject_cast<QDialog *>(modal)->accept();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        window.findChild<QAction *>(QStringLiteral("insertLinkAction"))->trigger();
        QVERIFY(linkDone.count() > 0 || linkDone.wait(8000));
        QCOMPARE(linkDone.last().at(0).toBool(), true);
        QVERIFY(linkReady.count() > 0 || linkReady.wait(8000));
        QVERIFY(waitForCellPredicate(model, 0, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("hyperlink")).toObject().value(QStringLiteral("target")).toString()
                   == QLatin1String("https://example.com/docs");
        }));

        // Verify tooltip and accessible description carry hyperlink info
        const QString a1Tip = model->data(model->index(0, 0), Qt::ToolTipRole).toString();
        QVERIFY(a1Tip.contains(QStringLiteral("Project Docs")));
        QVERIFY(a1Tip.contains(QStringLiteral("https://example.com/docs")));
        const QString a1Acc = model->data(model->index(0, 0), Qt::AccessibleDescriptionRole).toString();
        QVERIFY(a1Acc.contains(QStringLiteral("https://example.com/docs")));

        // Add internal location link on A2 -> Sheet2!C4 and file/UNC link on A3
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 2}, {QStringLiteral("col"), 1},
            {QStringLiteral("target_kind"), QStringLiteral("location")},
            {QStringLiteral("target"), QStringLiteral("Sheet2!C4")},
            {QStringLiteral("display"), QStringLiteral("Go to C4")},
            {QStringLiteral("write_display_if_blank"), true},
        }));
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 3}, {QStringLiteral("col"), 1},
            {QStringLiteral("target_kind"), QStringLiteral("file")},
            {QStringLiteral("target"), QStringLiteral("\\\\fileserver\\share\\budget.xlsx")},
            {QStringLiteral("display"), QStringLiteral("Budget File")},
            {QStringLiteral("write_display_if_blank"), true},
        }));
        QVERIFY(waitForCellPredicate(model, 2, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("hyperlink")).toObject().value(QStringLiteral("target_kind")).toString()
                   == QLatin1String("file");
        }));

        // 1. Plain click on A1 only selects without opening confirmation or launching URL
        grid->setCurrentIndex(model->index(0, 3));
        const QPoint a1Pos = grid->visualRect(model->index(0, 0)).center();
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::NoModifier, a1Pos);
        QCOMPARE(grid->currentIndex(), model->index(0, 0));
        QVERIFY(openedUrls.isEmpty());

        // 2. Ctrl/Cmd+Click on A1 (url) -> Cancel does NOT launch URL
        QString dialogText;
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &dialogText] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("hyperlinkConfirmDialog")) {
                    dialogText = box->text();
                    box->findChild<QPushButton *>(QStringLiteral("cancelLinkConfirmButton"))->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, a1Pos);
        QVERIFY(dialogText.contains(QStringLiteral("https://example.com/docs")));
        QVERIFY(openedUrls.isEmpty());

        // 3. Ctrl/Cmd+Click on A1 (url) -> Accept launches injected opener with exact URL
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("hyperlinkConfirmDialog")) {
                    box->findChild<QPushButton *>(QStringLiteral("openLinkConfirmButton"))->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, a1Pos);
        QCOMPARE(openedUrls.size(), 1);
        QCOMPARE(openedUrls.first(), QUrl(QStringLiteral("https://example.com/docs")));

        // 4. Ctrl/Cmd+Click on A3 (file/UNC) shows safety notice and NEVER launches opener
        QString fileNoticeText;
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &fileNoticeText] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("hyperlinkFileNoticeDialog")) {
                    fileNoticeText = box->text();
                    box->accept();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        const QPoint a3Pos = grid->visualRect(model->index(2, 0)).center();
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, a3Pos);
        QVERIFY(fileNoticeText.contains(QStringLiteral("\\\\fileserver\\share\\budget.xlsx")));
        QCOMPARE(openedUrls.size(), 1);

        // 5. Ctrl/Cmd+Click on A2 (location -> Sheet2!C4) switches to Sheet2 and selects C4
        const QPoint a2Pos = grid->visualRect(model->index(1, 0)).center();
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, a2Pos);
        QCOMPARE(tabs->currentIndex(), 1);
        QCOMPARE(tabs->tabText(tabs->currentIndex()), QStringLiteral("Sheet2"));
        QCOMPARE(grid->currentIndex(), model->index(3, 2));

        // 6. Ctrl/Cmd+Click inside FrozenPanes (frozen top row) on A1 also opens confirmation dialog
        tabs->setCurrentIndex(0);
        QVERIFY(waitForCellLoaded(model, 0, 0));
        window.findChild<QAction *>(QStringLiteral("freezeTopRowAction"))->trigger();
        auto *frozenTop = window.findChild<QTableView *>(QStringLiteral("frozenTopRow"));
        QVERIFY(frozenTop && frozenTop->isVisible());
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("hyperlinkConfirmDialog")) {
                    box->findChild<QPushButton *>(QStringLiteral("openLinkConfirmButton"))->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        const QPoint frozenA1 = frozenTop->visualRect(frozenTop->model()->index(0, 0)).center();
        QTest::mouseClick(frozenTop->viewport(), Qt::LeftButton, Qt::ControlModifier, frozenA1);
        QCOMPARE(openedUrls.size(), 2);

        // 7. Cell context menu hit-testing on viewport coords targets exact cell B2 (not shifted by headers)
        window.findChild<QAction *>(QStringLiteral("unfreezePanesAction"))->trigger();
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 2}, {QStringLiteral("col"), 2},
            {QStringLiteral("target_kind"), QStringLiteral("url")},
            {QStringLiteral("target"), QStringLiteral("https://example.com/b2")},
            {QStringLiteral("display"), QStringLiteral("B2 Link")},
            {QStringLiteral("write_display_if_blank"), true},
        }));
        QVERIFY(waitForCellPredicate(model, 1, 1, [](const QJsonObject &c) {
            return c.value(QStringLiteral("hyperlink")).toObject().value(QStringLiteral("target")).toString()
                   == QLatin1String("https://example.com/b2");
        }));
        grid->setCurrentIndex(model->index(0, 0));
        const QPoint b2ViewportPos = grid->visualRect(model->index(1, 1)).center();
        bool sawOpenLinkOnB2 = false;
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &sawOpenLinkOnB2] {
                if (auto *menu = qobject_cast<QMenu *>(QApplication::activePopupWidget());
                    menu && menu->objectName() == QLatin1String("cellContextMenu")) {
                    sawOpenLinkOnB2 = (menu->findChild<QAction *>(QStringLiteral("contextOpenLinkAction")) != nullptr);
                    menu->close();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        emit grid->viewport()->customContextMenuRequested(b2ViewportPos);
        QCOMPARE(grid->currentIndex(), model->index(1, 1));
        QVERIFY2(sawOpenLinkOnB2, "Right-clicking B2 viewport coordinates must select B2 and show Open Link...");
    }

    void commentsPanelFullWorkflowAndReadOnly() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        const QString bookPath = temp.filePath(QStringLiteral("comments.dhwb"));

        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath(QStringLiteral("views-comments.ini"));
        MainWindow window(opts);
        QSignalSpy svcReady(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(svcReady.count() > 0 || svcReady.wait(15000));

        QSignalSpy bookReady(&window, &MainWindow::workbookReady);
        window.openBook(bookPath, true);
        QVERIFY(bookReady.count() > 0 || bookReady.wait(15000));

        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
        auto *panel = window.findChild<CommentsPanel *>(QStringLiteral("commentsDock"));
        QVERIFY(model && grid && panel);

        // Select B2 and trigger Insert -> Comment
        grid->setCurrentIndex(model->index(1, 1));
        QVERIFY(waitForCellLoaded(model, 1, 1));
        {
            QSignalSpy initialLoaded(panel, &CommentsPanel::commentsLoaded);
            window.findChild<QAction *>(QStringLiteral("insertCommentAction"))->trigger();
            QVERIFY(panel->isVisible());
            QVERIFY(initialLoaded.count() > 0 || initialLoaded.wait(8000));
        }

        auto runCommentAction = [&](const std::function<void()> &trigger) {
            QSignalSpy opDone(&window, &MainWindow::operationFinished);
            QSignalSpy ready(&window, &MainWindow::workbookReady);
            QSignalSpy loaded(panel, &CommentsPanel::commentsLoaded);
            trigger();
            QVERIFY(opDone.count() > 0 || opDone.wait(8000));
            QCOMPARE(opDone.last().at(0).toBool(), true);
            QVERIFY(ready.count() > 0 || ready.wait(8000));
            QVERIFY(loaded.count() > 0 || loaded.wait(8000));
        };

        auto *tree = panel->findChild<QTreeWidget *>(QStringLiteral("commentsTree"));
        auto *authorEdit = panel->findChild<QLineEdit *>(QStringLiteral("commentAuthorEdit"));
        auto *composer = panel->findChild<QPlainTextEdit *>(QStringLiteral("commentComposerEdit"));
        auto *submitBtn = panel->findChild<QPushButton *>(QStringLiteral("commentSubmitButton"));
        auto *resolveBtn = panel->findChild<QPushButton *>(QStringLiteral("commentResolveButton"));
        auto *delThreadBtn = panel->findChild<QPushButton *>(QStringLiteral("commentDeleteThreadButton"));
        auto *showResolved = panel->findChild<QCheckBox *>(QStringLiteral("commentsShowResolvedCheck"));
        QVERIFY(tree && authorEdit && composer && submitBtn && resolveBtn && delThreadBtn && showResolved);

        // 1. Add initial comment on B2
        authorEdit->setText(QStringLiteral("Alice"));
        composer->setPlainText(QStringLiteral("Check Q1 total"));
        QVERIFY(submitBtn->isEnabled());
        runCommentAction([&] { submitBtn->click(); });
        QCOMPARE(tree->topLevelItemCount(), 1);
        QCOMPARE(tree->topLevelItem(0)->text(0), QStringLiteral("B2"));
        QCOMPARE(tree->topLevelItem(0)->text(1), QStringLiteral("Alice"));
        QCOMPARE(tree->topLevelItem(0)->text(3), QStringLiteral("Open"));
        QVERIFY(composer->toPlainText().isEmpty());

        QVERIFY(waitForCellPredicate(model, 1, 1, [](const QJsonObject &c) {
            return c.contains(QStringLiteral("comment"));
        }));
        QVERIFY(model->data(model->index(1, 1), Qt::ToolTipRole).toString().contains(QStringLiteral("Alice: Check Q1 total")));

        // 2. Reply via Ctrl+Enter / Cmd+Enter in composer
        authorEdit->setText(QStringLiteral("Bob"));
        composer->setPlainText(QStringLiteral("Verified against ledger"));
        runCommentAction([&] { QTest::keyClick(composer, Qt::Key_Return, Qt::ControlModifier); });
        QCOMPARE(panel->activeThread().value(QStringLiteral("entries")).toArray().size(), 2);

        // 3. Edit second entry
        const QString entry2Id = panel->activeThread().value(QStringLiteral("entries")).toArray().at(1).toObject().value(QStringLiteral("id")).toString();
        QVERIFY(!entry2Id.isEmpty());
        auto *editBtn = panel->findChild<QPushButton *>(QStringLiteral("commentEntryEdit_") + entry2Id);
        QVERIFY(editBtn && editBtn->isEnabled());
        editBtn->click();
        auto *editText = panel->findChild<QPlainTextEdit *>(QStringLiteral("commentEditText_") + entry2Id);
        auto *saveEditBtn = panel->findChild<QPushButton *>(QStringLiteral("commentEditSave_") + entry2Id);
        QVERIFY(editText && saveEditBtn);
        editText->setPlainText(QStringLiteral("Verified and approved"));
        runCommentAction([&] { saveEditBtn->click(); });
        QCOMPARE(panel->activeThread().value(QStringLiteral("entries")).toArray().at(1).toObject().value(QStringLiteral("text")).toString(),
                 QStringLiteral("Verified and approved"));

        // 4. Resolve -> Filter out resolved -> Show resolved -> Reopen
        runCommentAction([&] { resolveBtn->click(); });
        QCOMPARE(panel->activeThread().value(QStringLiteral("resolved")).toBool(), true);
        QCOMPARE(tree->topLevelItem(0)->text(3), QStringLiteral("Resolved"));
        QCOMPARE(resolveBtn->text(), QStringLiteral("Reopen"));

        showResolved->setChecked(false);
        QCOMPARE(tree->topLevelItemCount(), 0);
        showResolved->setChecked(true);
        QCOMPARE(tree->topLevelItemCount(), 1);

        runCommentAction([&] { resolveBtn->click(); });
        QCOMPARE(panel->activeThread().value(QStringLiteral("resolved")).toBool(), false);

        // 5. Add a second comment on D5 (with HTML-like text to verify tooltip escaping), then click B2 in tree to jump selection to B2
        grid->setCurrentIndex(model->index(4, 3));
        composer->setPlainText(QStringLiteral("Audit <b>note</b> on D5"));
        runCommentAction([&] { submitBtn->click(); });
        QCOMPARE(tree->topLevelItemCount(), 2);
        QCOMPARE(grid->currentIndex(), model->index(4, 3));
        QVERIFY(waitForCellPredicate(model, 4, 3, [](const QJsonObject &c) {
            return c.contains(QStringLiteral("comment"));
        }));
        const QString d5Tip = model->data(model->index(4, 3), Qt::ToolTipRole).toString();
        QVERIFY2(d5Tip.contains(QStringLiteral("&lt;b&gt;note&lt;/b&gt;")),
                 qPrintable(QStringLiteral("Expected escaped HTML in tooltip, got: %1").arg(d5Tip)));

        QTreeWidgetItem *b2Item = nullptr;
        for (int i = 0; i < tree->topLevelItemCount(); ++i) {
            if (tree->topLevelItem(i)->text(0) == QLatin1String("B2")) {
                b2Item = tree->topLevelItem(i);
                break;
            }
        }
        QVERIFY(b2Item != nullptr);
        const QPoint b2ClickPos = tree->visualItemRect(b2Item).center();
        QTest::mouseClick(tree->viewport(), Qt::LeftButton, Qt::NoModifier, b2ClickPos);
        QCOMPARE(grid->currentIndex(), model->index(1, 1));

        // 6. Delete single entry, then delete whole thread on B2
        const QString entry1Id = panel->activeThread().value(QStringLiteral("entries")).toArray().at(0).toObject().value(QStringLiteral("id")).toString();
        auto *delEntryBtn = panel->findChild<QPushButton *>(QStringLiteral("commentEntryDelete_") + entry1Id);
        QVERIFY(delEntryBtn);
        runCommentAction([&] { delEntryBtn->click(); });
        QCOMPARE(panel->activeThread().value(QStringLiteral("entries")).toArray().size(), 1);

        runCommentAction([&] { delThreadBtn->click(); });
        QVERIFY(panel->activeThread().isEmpty());
        QCOMPARE(tree->topLevelItemCount(), 1);
        QCOMPARE(tree->topLevelItem(0)->text(0), QStringLiteral("D5"));

        // 7. Reopen read-only: D5 comment loads, all write controls disabled
        QSignalSpy roReady(&window, &MainWindow::workbookReady);
        QSignalSpy roComments(panel, &CommentsPanel::commentsLoaded);
        window.openBook(bookPath, false, true);
        QVERIFY(roReady.count() > 0 || roReady.wait(15000));
        QVERIFY(roComments.count() > 0 || roComments.wait(8000));
        QCOMPARE(tree->topLevelItemCount(), 1);
        grid->setCurrentIndex(model->index(4, 3));
        QVERIFY(!composer->isEnabled());
        QVERIFY(!submitBtn->isEnabled());
        QVERIFY(!resolveBtn->isEnabled());
        QVERIFY(!delThreadBtn->isEnabled());
        QVERIFY(!window.findChild<QAction *>(QStringLiteral("insertLinkAction"))->isEnabled());
        QVERIFY(!window.findChild<QAction *>(QStringLiteral("insertCommentAction"))->isEnabled());
    }

    void richTextEditGuardAndUndo() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath(QStringLiteral("views-richtext.ini"));
        MainWindow window(opts);
        QSignalSpy svcReady(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(svcReady.count() > 0 || svcReady.wait(15000));

        QSignalSpy bookReady(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath(QStringLiteral("richtext.dhwb")), true);
        QVERIFY(bookReady.count() > 0 || bookReady.wait(15000));

        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
        auto *sourceBar = window.findChild<QLineEdit *>(QStringLiteral("source"));
        QVERIFY(model && grid && sourceBar);

        // Populate A1 with text + rich_text runs
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("edit")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("cells"), QJsonArray{QJsonObject{{QStringLiteral("row"), 1}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Bold Normal")}}}},
        }));
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("rich_text_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 1}, {QStringLiteral("col"), 1},
            {QStringLiteral("runs"), QJsonArray{
                QJsonObject{
                    {QStringLiteral("start"), 0}, {QStringLiteral("end"), 4},
                    {QStringLiteral("style"), QJsonObject{{QStringLiteral("bold"), true}, {QStringLiteral("text_color"), QStringLiteral("#DC2626")}}},
                },
            }},
        }));
        QVERIFY(waitForCellPredicate(model, 0, 0, [](const QJsonObject &c) {
            return !c.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty();
        }));
        grid->setCurrentIndex(model->index(0, 0));

        // 0. No-op edit on rich-text cell (same text) must NOT trigger confirmation dialog
        QSignalSpy noopAdmitted(&window, &MainWindow::operationAdmitted);
        bool sawUnexpectedDialog = false;
        QTimer noopWatch;
        QObject::connect(&noopWatch, &QTimer::timeout, &window, [&] {
            if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                box && box->objectName() == QLatin1String("richTextEditConfirmDialog")) {
                sawUnexpectedDialog = true;
                box->button(QMessageBox::Cancel)->click();
            }
        });
        noopWatch.start(15);
        QSignalSpy noopDone(&window, &MainWindow::operationFinished);
        QSignalSpy noopReady(&window, &MainWindow::workbookReady);
        QVERIFY(model->setData(model->index(0, 0), QStringLiteral("Bold Normal"), Qt::EditRole));
        QVERIFY(noopDone.count() > 0 || noopDone.wait(8000));
        QVERIFY(noopReady.count() > 0 || noopReady.wait(8000));
        noopWatch.stop();
        QVERIFY(!sawUnexpectedDialog);
        QVERIFY(waitForCellPredicate(model, 0, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("source")).toString() == QLatin1String("Bold Normal")
                   && !c.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty();
        }));
        grid->setCurrentIndex(model->index(0, 0));

        // 1. Cancel confirmation on in-cell edit -> original text & rich_text runs stay intact
        QSignalSpy editSpy(&window, &MainWindow::operationAdmitted);
        bool sawCancelDialog = false;
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &sawCancelDialog] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("richTextEditConfirmDialog")) {
                    sawCancelDialog = true;
                    box->button(QMessageBox::Cancel)->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        QVERIFY(model->setData(model->index(0, 0), QStringLiteral("Aborted text"), Qt::EditRole));
        QVERIFY(sawCancelDialog);
        QCOMPARE(editSpy.count(), 0);
        QCOMPARE(model->cell(model->index(0, 0)).value(QStringLiteral("source")).toString(), QStringLiteral("Bold Normal"));
        QVERIFY(!model->cell(model->index(0, 0)).value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty());

        // 1b. Cancel confirmation on formula-bar edit -> source bar reverts cleanly, 0 operations submitted
        bool sawFormulaCancelDialog = false;
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll, &sawFormulaCancelDialog] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("richTextEditConfirmDialog")) {
                    sawFormulaCancelDialog = true;
                    box->button(QMessageBox::Cancel)->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        sourceBar->setFocus();
        sourceBar->setText(QStringLiteral("Cancelled formula edit"));
        sourceBar->setModified(true);
        QTest::keyClick(sourceBar, Qt::Key_Return);
        QVERIFY(sawFormulaCancelDialog);
        QCOMPARE(editSpy.count(), 0);
        QCOMPARE(sourceBar->text(), QStringLiteral("Bold Normal"));
        QVERIFY(!sourceBar->isModified());
        QVERIFY(!model->cell(model->index(0, 0)).value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().isEmpty());

        // 2. Confirm on formula-bar edit -> commits new text and drops rich_text runs
        QSignalSpy commitDone(&window, &MainWindow::operationFinished);
        QSignalSpy commitReady(&window, &MainWindow::workbookReady);
        QTimer::singleShot(0, this, [&] {
            auto *poll = new QTimer(&window);
            QObject::connect(poll, &QTimer::timeout, &window, [poll] {
                if (auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                    box && box->objectName() == QLatin1String("richTextEditConfirmDialog")) {
                    box->button(QMessageBox::Yes)->click();
                    poll->stop();
                    poll->deleteLater();
                }
            });
            poll->start(20);
        });
        sourceBar->setFocus();
        sourceBar->setText(QStringLiteral("Plain replacement"));
        sourceBar->setModified(true);
        QTest::keyClick(sourceBar, Qt::Key_Return);
        QVERIFY(commitDone.count() > 0 || commitDone.wait(8000));
        QCOMPARE(commitDone.last().at(0).toBool(), true);
        QVERIFY(commitReady.count() > 0 || commitReady.wait(8000));
        QVERIFY(waitForCellPredicate(model, 0, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("source")).toString() == QLatin1String("Plain replacement")
                   && !c.contains(QStringLiteral("rich_text"));
        }));

        // 3. Undo restores BOTH original text AND rich_text runs
        auto *undoAction = window.findChild<QAction *>(QStringLiteral("undoAction"));
        QVERIFY(undoAction && undoAction->isEnabled());
        QSignalSpy undoDone(&window, &MainWindow::operationFinished);
        QSignalSpy undoReady(&window, &MainWindow::workbookReady);
        undoAction->trigger();
        QVERIFY(undoDone.count() > 0 || undoDone.wait(8000));
        QCOMPARE(undoDone.last().at(0).toBool(), true);
        QVERIFY(undoReady.count() > 0 || undoReady.wait(8000));
        QVERIFY(waitForCellPredicate(model, 0, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("source")).toString() == QLatin1String("Bold Normal")
                   && c.value(QStringLiteral("rich_text")).toObject().value(QStringLiteral("runs")).toArray().size() == 1;
        }));
    }

    void projectedListNavigationAndCommentsSync() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        StartupOptions opts;
        opts.automaticWorkbook = false;
        opts.viewStatePath = temp.filePath(QStringLiteral("views-projected.ini"));
        MainWindow window(opts);
        QSignalSpy svcReady(&window, &MainWindow::serviceReady);
        window.show();
        QVERIFY(svcReady.count() > 0 || svcReady.wait(15000));

        QSignalSpy bookReady(&window, &MainWindow::workbookReady);
        window.openBook(temp.filePath(QStringLiteral("projected.dhwb")), true);
        QVERIFY(bookReady.count() > 0 || bookReady.wait(15000));

        auto *model = window.model();
        auto *grid = window.findChild<QTableView *>(QStringLiteral("grid"));
        auto *panel = window.findChild<CommentsPanel *>(QStringLiteral("commentsDock"));
        QVERIFY(model && grid && panel);

        // Populate A1:B4 table (rows 1..4)
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("edit")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("cells"), QJsonArray{
                QJsonObject{{QStringLiteral("row"), 1}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Name")}},
                QJsonObject{{QStringLiteral("row"), 1}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("Score")}},
                QJsonObject{{QStringLiteral("row"), 2}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Alpha")}},
                QJsonObject{{QStringLiteral("row"), 2}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("10")}},
                QJsonObject{{QStringLiteral("row"), 3}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Beta")}},
                QJsonObject{{QStringLiteral("row"), 3}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("30")}},
                QJsonObject{{QStringLiteral("row"), 4}, {QStringLiteral("col"), 1}, {QStringLiteral("source"), QStringLiteral("Gamma")}},
                QJsonObject{{QStringLiteral("row"), 4}, {QStringLiteral("col"), 2}, {QStringLiteral("source"), QStringLiteral("20")}},
            }},
        }));

        // Add comment on A4 (Gamma), link on A3 (Beta -> A4, visible after filter), link on B3 (30 -> A2, hidden by filter)
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("comment_add")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 4}, {QStringLiteral("col"), 1},
            {QStringLiteral("author"), QStringLiteral("Reviewer")},
            {QStringLiteral("text"), QStringLiteral("Check Gamma")},
        }));
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 3}, {QStringLiteral("col"), 1},
            {QStringLiteral("target_kind"), QStringLiteral("location")},
            {QStringLiteral("target"), QStringLiteral("A4")},
        }));
        QVERIFY(submitAndWait(window, QJsonObject{
            {QStringLiteral("action"), QStringLiteral("hyperlink_set")},
            {QStringLiteral("sheet"), model->sheet()},
            {QStringLiteral("row"), 3}, {QStringLiteral("col"), 2},
            {QStringLiteral("target_kind"), QStringLiteral("location")},
            {QStringLiteral("target"), QStringLiteral("A2")},
        }));

        // Open CommentsPanel while on A2 (source row 2 — will be filtered out!)
        grid->setCurrentIndex(model->index(1, 0));
        {
            QSignalSpy loaded(panel, &CommentsPanel::commentsLoaded);
            window.findChild<QAction *>(QStringLiteral("insertCommentAction"))->trigger();
            QVERIFY(loaded.count() > 0 || loaded.wait(8000));
        }
        QCOMPARE(panel->activeRow(), 2);

        // Apply filtered list view: Score >= 20 -> keeps header (row 1) + Beta (row 3) + Gamma (row 4), hiding Alpha (row 2)
        QSignalSpy listReady(&window, &MainWindow::workbookReady);
        window.showList(QJsonObject{
            {QStringLiteral("r1"), 1}, {QStringLiteral("c1"), 1},
            {QStringLiteral("r2"), 4}, {QStringLiteral("c2"), 2},
            {QStringLiteral("header"), true},
            {QStringLiteral("filters"), QJsonArray{
                QJsonObject{{QStringLiteral("col"), 2}, {QStringLiteral("op"), QStringLiteral(">=")}, {QStringLiteral("value"), 20}},
            }},
        });
        QVERIFY(listReady.count() > 0 || listReady.wait(8000));
        QVERIFY(model->projected());

        // CommentsPanel active cell MUST sync after applyList() to the current projected cell's real source row!
        const int curSourceRow1 = model->sourceRow(grid->currentIndex().row()) + 1;
        QCOMPARE(panel->activeRow(), curSourceRow1);

        // Wait for Beta row (source row 3 -> view row for index 2) to load
        const int betaViewRow = model->viewRow(2);
        const int gammaViewRow = model->viewRow(3);
        QVERIFY(betaViewRow >= 0 && gammaViewRow >= 0);
        QVERIFY(model->viewRow(1) < 0); // Alpha (source row 2) is hidden by filter
        QVERIFY(waitForCellPredicate(model, betaViewRow, 0, [](const QJsonObject &c) {
            return c.value(QStringLiteral("hyperlink")).toObject().value(QStringLiteral("target")).toString()
                   == QLatin1String("A4");
        }));

        // Ctrl/Cmd+Click on Beta A3 -> A4 navigates to Gamma's projected view row (NOT raw source row 3!)
        const QPoint betaPos = grid->visualRect(model->index(betaViewRow, 0)).center();
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, betaPos);
        QCOMPARE(grid->currentIndex(), model->index(gammaViewRow, 0));
        QCOMPARE(panel->activeRow(), 4);

        // Ctrl/Cmd+Click on Beta B3 -> A2 (hidden by filter) shows warning status/banner and stays on valid projected row
        const QPoint betaScorePos = grid->visualRect(model->index(betaViewRow, 1)).center();
        QTest::mouseClick(grid->viewport(), Qt::LeftButton, Qt::ControlModifier, betaScorePos);
        auto *statusLbl = window.findChild<QLabel *>(QStringLiteral("storageStatus"));
        QVERIFY(statusLbl && statusLbl->text().contains(QStringLiteral("hidden by the active filter")));
    }
};

QTEST_MAIN(AttachmentsDesktopTests)
#include "test_attachments_desktop.moc"
