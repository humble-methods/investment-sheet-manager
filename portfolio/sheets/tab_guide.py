"""Codebase source of truth for the Instructions tab (Phase 22).

Each tab's purpose/how-to lives here as a ``TabDoc`` (EN + ZH). ``write_instructions``
renders this into the Instructions tab every run, and the drift guard test ties
``TAB_GUIDE`` to ``WRITTEN_TABS`` so a tab added/removed/renamed in code fails CI
until this guide is updated — the guide cannot silently drift from the code.

ZH strings were machine-drafted (Traditional Chinese) for the user to review; an
empty ``zh`` is allowed (renders as EN-only for that tab) and must NOT fail tests.
"""

from __future__ import annotations

from dataclasses import dataclass

from portfolio.sheets.writer import (
    TAB_CASH,
    TAB_HOLDINGS,
    TAB_INSTRUCTIONS,
    TAB_PERFORMANCE,
    TAB_PERFORMANCE_BY_YEAR,
    TAB_PERFORMANCE_COMPARE,
    TAB_RUN_LOG,
    TAB_STOCK_METRICS,
    TAB_TRANSACTIONS,
    TAB_WATCHLIST,
)

# kind: "output" = Python clear-and-rewrites it, do not edit;
#       "input"  = human-editable surface, never overwritten;
#       "hidden" = written every run but hidden (backing data / debug).
KINDS = ("output", "input", "hidden")


@dataclass(frozen=True)
class TabDoc:
    tab: str   # the real TAB_* constant from writer.py
    kind: str  # one of KINDS
    en: str
    zh: str


TITLE = "投資組合試算表使用說明 / Portfolio Spreadsheet Guide"

# First line of each intro is rendered bold (section header).
INTRO_ZH = """\
運作方式
1. 從 Merrill Edge 下載 CSV 報表(活動明細、持股、未實現損益),放進共用 Google Drive 的 upload 資料夾。
2. 打開 Colab 筆記本,執行「更新」。程式會處理所有新檔案,並把結果寫進這份試算表。
3. 回到這裡看結果。處理完的檔案會自動移到 processed 資料夾。
只有兩個地方可以編輯:Watchlist(自選追蹤清單)和 Performance Compare 第一列的下拉選單。
其他分頁每次執行都會由程式重寫,手動修改會被覆蓋。"""

INTRO_EN = """\
How this works
1. Download CSV reports from Merrill Edge (activity, holdings, unrealized) and drop them into the shared Google Drive "upload" folder.
2. Open the Colab notebook and run the update. The engine processes every new file and writes the results into this spreadsheet.
3. Come back here to read the results. Processed files are archived automatically.
Only two surfaces are editable: the Watchlist tab and the row-1 dropdowns on Performance Compare.
Every other tab is rewritten by the program each run — manual edits will be overwritten."""

TAB_GUIDE: list[TabDoc] = [
    TabDoc(
        tab=TAB_INSTRUCTIONS,
        kind="output",
        en=(
            "This page. Regenerated from the codebase on every run so it always "
            "matches what the program actually does — do not edit here."
        ),
        zh=(
            "本頁。每次執行都會依程式碼重新產生,內容永遠與程式實際行為一致 — "
            "請勿在此編輯。"
        ),
    ),
    TabDoc(
        tab=TAB_TRANSACTIONS,
        kind="output",
        en=(
            "Every normalized transaction, one row per event: bootstrap INIT_BUY "
            "lots plus all later activity (buys, sells, dividends, fees, splits, "
            "cash moves). This is the ledger everything else is computed from. "
            "Rows are appended and deduplicated automatically."
        ),
        zh=(
            "所有標準化後的交易,每筆一列:期初 INIT_BUY 持股加上之後的所有活動"
            "(買、賣、股息、費用、股票分割、現金進出)。其他所有分頁都由這份"
            "帳本重算而來。程式會自動新增並去除重複,請勿編輯。"
        ),
    ),
    TabDoc(
        tab=TAB_HOLDINGS,
        kind="output",
        en=(
            "Current positions per account, recomputed from the full Transactions "
            "history each run (FIFO lots). Current Price and Market Value are live "
            "GOOGLEFINANCE formulas."
        ),
        zh=(
            "各帳戶目前持股,每次執行都從完整交易紀錄重算(先進先出成本)。"
            "「Current Price」與「Market Value」是 GOOGLEFINANCE 即時公式,"
            "會自動更新。"
        ),
    ),
    TabDoc(
        tab=TAB_PERFORMANCE,
        kind="output",
        en=(
            "Lifetime annualized money-weighted return (XIRR) per symbol, plus a "
            "pooled PORTFOLIO row. Total = dividends included; Price = price only; "
            "Income Contribution = the difference. Returns are fractions "
            "(0.15 = 15%). Backing data for Performance Compare."
        ),
        zh=(
            "每檔股票的終身年化資金加權報酬率(XIRR),外加 PORTFOLIO 總計列。"
            "Total 含股息;Price 只看價格;Income Contribution 是兩者的差("
            "股息貢獻)。數字為小數(0.15 = 15%)。同時是 Performance Compare "
            "的資料來源。"
        ),
    ),
    TabDoc(
        tab=TAB_STOCK_METRICS,
        kind="output",
        en=(
            "One row per symbol ever recorded (held or since sold) plus the "
            "Watchlist: fundamentals from yfinance (P/E, dividend yield, ROE by "
            "year — older years fill in over time), a live GOOGLEFINANCE Current "
            "Price, and anniversary closing prices (Today, 1Y–5Y Ago)."
        ),
        zh=(
            "每檔紀錄過的股票(持有中或已賣出)加上 Watchlist 各一列:yfinance "
            "基本面(本益比、殖利率、逐年 ROE — 較舊年度會隨時間補齊)、"
            "GOOGLEFINANCE 即時現價,以及歷年同日收盤價(今天、1~5 年前)。"
        ),
    ),
    TabDoc(
        tab=TAB_PERFORMANCE_COMPARE,
        kind="input",
        en=(
            "Interactive side-by-side comparison. Pick a symbol in each row-1 "
            "dropdown; the card below fills in lifetime and per-year returns "
            "automatically. Your picks are never overwritten. Only row 1 is "
            "editable — everything below is formulas."
        ),
        zh=(
            "互動式並排比較頁。在第一列的下拉選單挑選股票,下方卡片會自動帶出"
            "終身與逐年報酬。你的選擇不會被程式覆蓋。只有第一列可以編輯,"
            "下方全部是公式。"
        ),
    ),
    TabDoc(
        tab=TAB_WATCHLIST,
        kind="input",
        en=(
            "Editable: tickers to track even if not held, one per row under "
            "Symbol (e.g. COST, PLTR). They join Stock Metrics on the next run. "
            "This tab is never overwritten."
        ),
        zh=(
            "可自由編輯:想追蹤但沒有持有的股票代號,一列一個填在 Symbol 欄"
            "(例如 COST、PLTR)。下次執行時會一併出現在 Stock Metrics。"
            "此分頁不會被程式覆蓋。"
        ),
    ),
    TabDoc(
        tab=TAB_CASH,
        kind="output",
        en=(
            "Per-account cash (CMA sweep and Roth money market): the balance "
            "reconstructed from activity vs. the latest Holdings CSV snapshot, "
            "and the drift between them. Non-zero drift means a statement should "
            "be checked."
        ),
        zh=(
            "各帳戶現金(CMA 現金帳與 Roth 貨幣市場):由交易活動重建的餘額、"
            "最近一次 Holdings CSV 的快照,以及兩者差異(Drift)。差異不為零"
            "表示需要核對對帳單。"
        ),
    ),
    TabDoc(
        tab=TAB_PERFORMANCE_BY_YEAR,
        kind="hidden",
        en=(
            "Hidden backing data for Performance Compare: one row per (symbol, "
            "year) with non-annualized calendar-year returns (Modified Dietz). "
            "Kept hidden to reduce clutter — do not delete."
        ),
        zh=(
            "Performance Compare 的後台資料(隱藏):每檔股票每個年度一列,"
            "為非年化的日曆年報酬(Modified Dietz)。為了版面整潔而隱藏 — "
            "請勿刪除。"
        ),
    ),
    TabDoc(
        tab=TAB_RUN_LOG,
        kind="hidden",
        en=(
            "Hidden debug log: one row per run (files processed, rows added, "
            "errors, cash reconciliation, notes). Check here first when "
            "something looks off."
        ),
        zh=(
            "隱藏的執行紀錄:每次執行一列(處理的檔案、新增筆數、錯誤、現金"
            "對帳、備註)。覺得數字怪怪的時候,先來這裡看。"
        ),
    ),
]
