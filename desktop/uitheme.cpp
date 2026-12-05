// SPDX-License-Identifier: GPL-3.0-only

#include "uitheme.h"

#include <QPalette>
#include <QWidget>

namespace UiTheme {

const PaletteTokens &light()
{
    static const PaletteTokens tokens{};
    return tokens;
}

QString applicationStyleSheet()
{
    // Strictly scoped to named DataHorizon widgets and dynamic dh* attributes.
    // Never uses blanket QTableView::item or unscoped widget selectors so
    // SheetModel / CellDelegate cell colors and native Qt dialogs stay intact.
    return QStringLiteral(R"QSS(
/* --- Command Band --- */
QWidget#commandBand {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E2E8F0;
}

QWidget#commandBandHeader {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                      stop:0 #FAFCFE, stop:1 #F1F5F9);
    border-bottom: 1px solid #E2E8F0;
}

QWidget#commandBandHeader QToolButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px 6px;
    color: #334155;
    font-weight: 600;
}

QWidget#commandBandHeader QToolButton:hover {
    background-color: #FFFFFF;
    border-color: #CBD5E1;
    color: #0F172A;
}

QWidget#commandBandHeader QToolButton:pressed {
    background-color: #E2E8F0;
    border-color: #CBD5E1;
}

QWidget#commandBandHeader QToolButton:checked {
    background-color: #ECFDF5;
    border-color: #5EEAD4;
    color: #0F766E;
}

QWidget#commandBandHeader QToolButton:disabled {
    color: #94A3B8;
}

QLabel#workbookTitleLabel {
    color: #0F172A;
    font-weight: 700;
}

QLabel#workbookStoragePill {
    color: #0F766E;
    background-color: #E6F7F4;
    border: 1px solid #B7EAE0;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

QLabel#workbookStoragePill[dhReadOnly="true"] {
    color: #92400E;
    background-color: #FEF3C7;
    border-color: #FCD34D;
}

QTabBar#commandBandTabs {
    background-color: transparent;
    border: none;
}

QTabBar#commandBandTabs::tab {
    background-color: transparent;
    color: #475569;
    font-weight: 600;
    padding: 4px 10px;
    margin-right: 2px;
    border: 1px solid transparent;
    border-radius: 6px;
}

QTabBar#commandBandTabs::tab:hover {
    background-color: #E2E8F0;
    color: #0F172A;
}

QTabBar#commandBandTabs::tab:selected {
    background-color: #FFFFFF;
    color: #0A3644;
    border: 1px solid #E2E8F0;
    border-bottom: 2px solid #10B981;
}

QStackedWidget#commandBandStack {
    background-color: #FFFFFF;
}

QWidget#commandBand[dhContextTone="violet"] QStackedWidget#commandBandStack {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                      stop:0 #FAF8FF, stop:1 #FFFFFF);
}

QWidget#commandBand[dhContextTone="sapphire"] QStackedWidget#commandBandStack {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                      stop:0 #F6FAFF, stop:1 #FFFFFF);
}

QWidget#commandBand[dhContextTone="amber"] QStackedWidget#commandBandStack {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                      stop:0 #FFFDF5, stop:1 #FFFFFF);
}

QStackedWidget#commandBandStack QToolButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 6px;
    color: #334155;
    font-weight: 600;
}

QStackedWidget#commandBandStack QToolButton:hover {
    background-color: #F1F5F9;
    border-color: #E2E8F0;
    color: #0F172A;
}

QStackedWidget#commandBandStack QToolButton:pressed {
    background-color: #E2E8F0;
    border-color: #CBD5E1;
}

QStackedWidget#commandBandStack QToolButton:checked {
    background-color: #ECFDF5;
    border-color: #6EE7B7;
    color: #065F46;
}

QStackedWidget#commandBandStack QToolButton:disabled {
    color: #94A3B8;
}

QToolButton#commandBandPaletteButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 2px 8px;
    color: #64748B;
    font-weight: 500;
}

QToolButton#commandBandPaletteButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
    color: #0F172A;
}

QToolButton#commandBandDensityButton {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 5px;
    color: #64748B;
}

QToolButton#commandBandDensityButton:hover {
    background-color: #E2E8F0;
    border-color: #CBD5E1;
    color: #0F172A;
}

QToolButton#workspaceModeSheetsButton,
QToolButton#workspaceModeSqlButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px 8px;
    color: #475569;
    font-weight: 600;
}

QToolButton#workspaceModeSheetsButton:hover,
QToolButton#workspaceModeSqlButton:hover {
    color: #0F172A;
    background-color: #E2E8F0;
}

QToolButton#workspaceModeSheetsButton:checked,
QToolButton#workspaceModeSqlButton:checked {
    background-color: #FFFFFF;
    color: #0A3644;
    border: 1px solid #CBD5E1;
}

/* --- Formula Bar --- */
QWidget#formulaBarContainer {
    background-color: #F8FAFC;
    border-bottom: 1px solid #E2E8F0;
}

QWidget#formulaCuesContainer {
    background-color: #F8FAFC;
    border-bottom: 1px solid #E2E8F0;
}

QLabel#formulaSyntaxCues {
    color: #475569;
}

QWidget#formulaBarContainer QLineEdit#address {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 8px;
    font-weight: 700;
}

QWidget#formulaBarContainer QLineEdit#address:focus {
    border-color: #10B981;
}

QWidget#formulaBarContainer QLineEdit#source {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 8px;
}

QWidget#formulaBarContainer QLineEdit#source:focus {
    border-color: #10B981;
}

QWidget#formulaBarContainer QToolButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 6px;
    color: #475569;
    font-weight: 600;
}

QWidget#formulaBarContainer QToolButton:hover {
    background-color: #F1F5F9;
    color: #0F172A;
}

QWidget#formulaBarContainer QToolButton:checked {
    background-color: #ECFDF5;
    border-color: #10B981;
    color: #0F766E;
}

/* --- Workbook Navigator & Docks --- */
QWidget#workbookNavigator {
    background-color: #F8FAFC;
    border-right: 1px solid #E2E8F0;
}

QWidget#commandBandHeader QToolButton:focus,
QStackedWidget#commandBandStack QToolButton:focus,
QToolButton#commandBandPaletteButton:focus,
QToolButton#commandBandDensityButton:focus,
QToolButton#workspaceModeSheetsButton:focus,
QToolButton#workspaceModeSqlButton:focus {
    border: 1.5px solid #0D9488;
}

QTreeWidget#workbookNavigatorTree {
    background-color: #F8FAFC;
    color: #334155;
    border: none;
}

QTreeWidget#workbookNavigatorTree:focus {
    border: 1px solid #0D9488;
    border-radius: 5px;
}

QTreeWidget#workbookNavigatorTree::item {
    padding: 4px 6px;
    border-radius: 5px;
}

QTreeWidget#workbookNavigatorTree::item:hover {
    background-color: #EEF2F6;
    color: #0F172A;
}

QTreeWidget#workbookNavigatorTree::item:selected {
    background-color: #E6F7F4;
    color: #0A3644;
    font-weight: 600;
}

QToolButton#workbookNavigatorCollapseButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    color: #64748B;
}

QToolButton#workbookNavigatorCollapseButton:hover {
    background-color: #E2E8F0;
    color: #0F172A;
}

QDockWidget#workbookNavigatorDock::title,
QDockWidget#chartDock::title,
QDockWidget#issuesDock::title {
    background-color: #F8FAFC;
    border-bottom: 1px solid #E2E8F0;
    padding: 6px 8px;
    color: #0A3644;
    font-weight: 700;
}

/* --- Inline Banners --- */
QFrame#inlineBanner,
QFrame[dhInlineBanner="true"] {
    background-color: #F0FDFA;
    border: none;
    border-bottom: 1px solid #99F6E4;
    color: #115E59;
}

QFrame#inlineBanner[dhBannerTone="filter"],
QFrame[dhInlineBanner="true"][dhBannerTone="filter"] {
    background-color: #EFF6FF;
    border-bottom-color: #BFDBFE;
    color: #1E40AF;
}

QFrame#inlineBanner[dhBannerTone="picking"],
QFrame[dhInlineBanner="true"][dhBannerTone="picking"] {
    background-color: #FFFBEB;
    border-bottom-color: #FDE68A;
    color: #92400E;
}

QFrame#inlineBanner[dhBannerTone="warning"],
QFrame[dhInlineBanner="true"][dhBannerTone="warning"] {
    background-color: #FFFBEB;
    border-bottom-color: #FCD34D;
    color: #92400E;
}

QFrame#inlineBanner[dhBannerTone="error"],
QFrame[dhInlineBanner="true"][dhBannerTone="error"] {
    background-color: #FFF1F2;
    border-bottom-color: #FECDD3;
    color: #9F1239;
}

QFrame#inlineBanner QLabel#bannerMessage,
QFrame[dhInlineBanner="true"] QLabel#bannerMessage {
    font-weight: 600;
}

QFrame#inlineBanner QPushButton,
QFrame[dhInlineBanner="true"] QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 2px 8px;
    color: #0F172A;
    font-weight: 600;
}

QFrame#inlineBanner QPushButton:hover,
QFrame[dhInlineBanner="true"] QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

/* --- Command Palette Dialog --- */
QDialog#commandPaletteDialog {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
}

QLineEdit#commandPaletteInput {
    background-color: #F8FAFC;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #CCFBF1;
    selection-color: #0A3644;
}

QLineEdit#commandPaletteInput:focus {
    background-color: #FFFFFF;
    border-color: #10B981;
}

QListWidget#commandPaletteList {
    background-color: #FFFFFF;
    color: #0F172A;
    border: none;
    outline: 0;
}

QListWidget#commandPaletteList::item {
    padding: 6px 10px;
    border-radius: 6px;
}

QListWidget#commandPaletteList::item:hover {
    background-color: #F1F5F9;
}

QListWidget#commandPaletteList::item:selected {
    background-color: #E6F7F4;
    color: #0A3644;
}

/* --- Sheet Tab Bar --- */
QTabBar#sheets {
    background-color: #F8FAFC;
    border-top: 1px solid #E2E8F0;
}

QTabBar#sheets::tab {
    background-color: transparent;
    color: #475569;
    font-weight: 600;
    padding: 3px 10px;
    margin: 2px 2px;
    border: 1px solid transparent;
    border-radius: 5px;
}

QTabBar#sheets::tab:hover {
    background-color: #E2E8F0;
    color: #0F172A;
}

QTabBar#sheets::tab:selected {
    background-color: #FFFFFF;
    color: #0A3644;
    border: 1px solid #E2E8F0;
    border-bottom: 2px solid #10B981;
}

/* --- Status Bar Semantic Pills --- */
QLabel[dhPillTone="neutral"] {
    background-color: #E2E8F0;
    color: #334155;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

QLabel[dhPillTone="ok"] {
    background-color: #DCFCE7;
    color: #166534;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

QLabel[dhPillTone="info"] {
    background-color: #DBEAFE;
    color: #1E40AF;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

QLabel[dhPillTone="warning"] {
    background-color: #FEF3C7;
    color: #92400E;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

QLabel[dhPillTone="error"] {
    background-color: #FFE4E6;
    color: #9F1239;
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}

/* --- Chart Inspector Panel --- */
QWidget#chartPanel {
    background-color: #F8FAFC;
    color: #0F172A;
}

QWidget#chartPanel QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 7px;
    margin-top: 8px;
    padding-top: 10px;
    font-weight: 600;
    color: #475569;
}

QWidget#chartPanel QToolButton {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 4px 6px;
    color: #334155;
    font-weight: 600;
}

QWidget#chartPanel QToolButton:hover {
    background-color: #F1F5F9;
    border-color: #CBD5E1;
}

QWidget#chartPanel QToolButton:checked {
    background-color: #F5F3FF;
    border-color: #8B5CF6;
    color: #5B21B6;
}

/* --- Relational & SQL Workbench --- */
QWidget#relationalWorkbench {
    background-color: #F8FAFC;
    color: #0F172A;
}

QWidget#queryWorkbench {
    background-color: #F8FAFC;
    color: #0F172A;
}

QWidget#queryWorkbench QPushButton#runQuery {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    border-radius: 5px;
    padding: 4px 12px;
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

/* --- Python Workspace --- */
QWidget#pythonWorkspace {
    background-color: #F8FAFC;
    color: #0F172A;
}

QWidget#pythonWorkspace QToolButton:hover {
    background-color: #FFFBEB;
    border-color: #FCD34D;
    color: #92400E;
}
)QSS");
}

void apply(QWidget *window)
{
    if (!window) {
        return;
    }

    const PaletteTokens &t = light();
    QPalette pal = window->palette();

    pal.setColor(QPalette::Window, t.bandSurface);
    pal.setColor(QPalette::WindowText, t.inkPrimary);
    pal.setColor(QPalette::Base, t.canvas);
    pal.setColor(QPalette::AlternateBase, t.bandSurface);
    pal.setColor(QPalette::Text, t.inkPrimary);
    pal.setColor(QPalette::Button, t.headerSurface);
    pal.setColor(QPalette::ButtonText, t.inkPrimary);
    pal.setColor(QPalette::BrightText, t.canvas);
    pal.setColor(QPalette::Light, t.canvas);
    pal.setColor(QPalette::Midlight, t.headerSurface);
    pal.setColor(QPalette::Mid, t.hairline);
    pal.setColor(QPalette::Dark, t.inkMuted);
    pal.setColor(QPalette::Link, t.sapphire);
    pal.setColor(QPalette::LinkVisited, t.violet);
    pal.setColor(QPalette::Highlight, QColor(0xCC, 0xFB, 0xF1));
    pal.setColor(QPalette::HighlightedText, t.petrolAnchor);
    pal.setColor(QPalette::PlaceholderText, t.inkMuted);
    pal.setColor(QPalette::ToolTipBase, t.inkPrimary);
    pal.setColor(QPalette::ToolTipText, t.canvas);

    const QColor disabledInk(0x94, 0xA3, 0xB8);
    pal.setColor(QPalette::Disabled, QPalette::WindowText, disabledInk);
    pal.setColor(QPalette::Disabled, QPalette::Text, disabledInk);
    pal.setColor(QPalette::Disabled, QPalette::ButtonText, disabledInk);

    window->setPalette(pal);
    window->setStyleSheet(applicationStyleSheet());
}

} // namespace UiTheme
