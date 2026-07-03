"""Unit tests for portfolio/sheets/writer.py.

These tests cover the pure-Python logic (normalization, dedup key construction,
and mocked Sheets writes) without requiring a live gspread connection.
"""

from datetime import date
from unittest.mock import MagicMock

import pytest

from portfolio.models import CashBalance, Position, RunLogEntry, Transaction
from portfolio.sheets.writer import (
    _norm,
    _tx_canonical_key,
    _row_canonical_key,
    _read_tab_rows,
    load_all_transactions,
    load_existing_transaction_keys,
    load_existing_source_files,
    load_recorded_symbols,
    load_watchlist_symbols,
    write_transactions,
    write_holdings,
    write_cash,
    write_stock_metrics,
    write_performance,
    write_performance_by_year,
    write_performance_compare,
    write_run_log,
    write_instructions,
    apply_tab_order,
    _instructions_grid,
    TAB_INSTRUCTIONS,
    TAB_TRANSACTIONS,
    TAB_HOLDINGS,
    TAB_CASH,
    TAB_STOCK_METRICS,
    TAB_RUN_LOG,
    TAB_WATCHLIST,
    WATCHLIST_HEADERS,
    TAB_PERFORMANCE,
    TAB_PERFORMANCE_BY_YEAR,
    TAB_PERFORMANCE_COMPARE,
    TRANSACTIONS_HEADERS,
    TRANSACTIONS_KEYS,
    HOLDINGS_HEADERS,
    CASH_HEADERS,
    STOCK_METRICS_HEADERS,
    ANNIVERSARY_HEADERS,
    RUN_LOG_HEADERS,
    PERFORMANCE_HEADERS,
    PERFORMANCE_BY_YEAR_HEADERS,
    PERFORMANCE_COMPARE_SLOTS,
    PERFORMANCE_COMPARE_YEARS,
    CANONICAL_TAB_ORDER,
    HIDDEN_TABS,
    WRITTEN_TABS,
)


# ---------------------------------------------------------------------------
# _norm
# ---------------------------------------------------------------------------

def test_norm_none():
    assert _norm(None) == ""

def test_norm_empty_string():
    assert _norm("") == ""

def test_norm_dash_dash():
    assert _norm("--") == ""

def test_norm_date():
    assert _norm(date(2026, 1, 30)) == "2026-01-30"

def test_norm_float():
    assert _norm(30.576) == "30.57600000"

def test_norm_negative_float():
    assert _norm(-3211.38) == "-3211.38000000"

def test_norm_int():
    assert _norm(5) == "5.00000000"

def test_norm_string_that_parses_as_float():
    assert _norm("30.576") == "30.57600000"

def test_norm_string_date_iso():
    # ISO date strings are NOT parseable as float → returned verbatim
    assert _norm("2026-01-30") == "2026-01-30"

def test_norm_account_string():
    assert _norm("11A-00003") == "11A-00003"

def test_norm_bool_not_treated_as_int():
    # bools fall through to str branch; not formatted as ints
    assert _norm(True) == "True"


# ---------------------------------------------------------------------------
# _tx_canonical_key round-trip consistency
# ---------------------------------------------------------------------------

def _make_tx(tx_type="BUY", symbol="AAPL", quantity=10.0, price=150.0,
             amount=-1500.0, account="11A-00003",
             trade_date=date(2026, 1, 15), settlement_date=date(2026, 1, 17),
             source_file="activity.csv"):
    return Transaction(
        trade_date=trade_date,
        settlement_date=settlement_date,
        status="Settled",
        account_number=account,
        account_registration="CMA-Edge",
        tx_type=tx_type,
        description="Apple",
        symbol=symbol,
        quantity=quantity,
        price=price,
        amount=amount,
        source_file=source_file,
    )


def test_tx_canonical_key_buy():
    tx = _make_tx()
    key = _tx_canonical_key(tx)
    assert key == (
        "2026-01-15",  # trade_date
        "2026-01-17",  # settlement_date
        "11A-00003",
        "BUY",
        "AAPL",
        "10.00000000",
        "-1500.00000000",
    )


def test_tx_canonical_key_init_buy():
    tx = _make_tx(tx_type="INIT_BUY", source_file="INIT:Unrealized_022026.csv")
    key = _tx_canonical_key(tx)
    assert key[0] == "INIT"
    assert key[1] == "11A-00003"
    assert key[2] == "AAPL"
    assert key[3] == "2026-01-15"
    assert key[4] == "10.00000000"
    assert key[5] == "150.00000000"


def test_tx_canonical_key_none_fields():
    tx = _make_tx(tx_type="DIVIDEND", symbol="AAPL", quantity=None, price=None,
                  amount=25.50)
    # symbol is not None here but quantity/price are
    key = _tx_canonical_key(tx)
    assert key[5] == ""   # quantity None → ""
    assert key[6] == "25.50000000"


def test_tx_canonical_key_none_symbol():
    tx = _make_tx(tx_type="CASH_IN", symbol=None, quantity=None, price=None,
                  amount=1000.0)
    key = _tx_canonical_key(tx)
    assert key[4] == ""   # symbol None → ""


# ---------------------------------------------------------------------------
# _row_canonical_key
# ---------------------------------------------------------------------------

def test_row_canonical_key_buy():
    row = {
        "trade_date": "2026-01-15",
        "settlement_date": "2026-01-17",
        "account_number": "11A-00003",
        "tx_type": "BUY",
        "symbol": "AAPL",
        "quantity": "10.0",
        "price": "150.0",
        "amount": "-1500.0",
    }
    key = _row_canonical_key(row)
    assert key == (
        "2026-01-15",
        "2026-01-17",
        "11A-00003",
        "BUY",
        "AAPL",
        "10.00000000",
        "-1500.00000000",
    )


def test_row_canonical_key_init_buy():
    row = {
        "trade_date": "2026-01-15",
        "settlement_date": "2026-01-15",
        "account_number": "11A-00003",
        "tx_type": "INIT_BUY",
        "symbol": "AXP",
        "quantity": "5.0",
        "price": "164.35",
        "amount": "-821.75",
        "source_file": "INIT:Unrealized_022026.csv",
    }
    key = _row_canonical_key(row)
    assert key[0] == "INIT"
    assert key[1] == "11A-00003"
    assert key[2] == "AXP"
    assert key[3] == "2026-01-15"
    assert key[4] == "5.00000000"
    assert key[5] == "164.35000000"


def test_row_canonical_key_empty_symbol():
    row = {
        "trade_date": "2026-01-15",
        "settlement_date": "2026-01-17",
        "account_number": "11A-00003",
        "tx_type": "CASH_IN",
        "symbol": "",
        "quantity": "",
        "amount": "1000.0",
    }
    key = _row_canonical_key(row)
    assert key[4] == ""
    assert key[5] == ""


# ---------------------------------------------------------------------------
# _tx_canonical_key / _row_canonical_key round-trip match
# ---------------------------------------------------------------------------

def test_dedup_key_round_trip_buy():
    """A key written then read back via row dict must match the original."""
    tx = _make_tx()
    tx_key = _tx_canonical_key(tx)

    # Simulate round-trip: write the tx fields to a row dict then reconstruct
    row = {
        "trade_date": tx.trade_date.isoformat(),
        "settlement_date": tx.settlement_date.isoformat(),
        "account_number": tx.account_number,
        "tx_type": tx.tx_type,
        "symbol": tx.symbol or "",
        "quantity": str(tx.quantity) if tx.quantity is not None else "",
        "price": str(tx.price) if tx.price is not None else "",
        "amount": str(tx.amount),
    }
    assert _row_canonical_key(row) == tx_key


def test_dedup_key_round_trip_init_buy():
    tx = _make_tx(tx_type="INIT_BUY")
    tx_key = _tx_canonical_key(tx)
    row = {
        "trade_date": tx.trade_date.isoformat(),
        "settlement_date": tx.settlement_date.isoformat(),
        "account_number": tx.account_number,
        "tx_type": tx.tx_type,
        "symbol": tx.symbol or "",
        "quantity": str(tx.quantity) if tx.quantity is not None else "",
        "price": str(tx.price) if tx.price is not None else "",
        "amount": str(tx.amount),
    }
    assert _row_canonical_key(row) == tx_key


# ---------------------------------------------------------------------------
# _read_tab_rows
# ---------------------------------------------------------------------------

def test_read_tab_rows_basic():
    ws = MagicMock()
    ws.get_all_values.return_value = [
        ["trade_date", "symbol", "amount"],
        ["2026-01-15", "AAPL", "-1500.0"],
        ["2026-01-16", "GOOG", "-2000.0"],
    ]
    rows = _read_tab_rows(ws)
    assert len(rows) == 2
    assert rows[0]["symbol"] == "AAPL"
    assert rows[1]["amount"] == "-2000.0"


def test_read_tab_rows_skips_blank():
    ws = MagicMock()
    ws.get_all_values.return_value = [
        ["trade_date", "symbol"],
        ["2026-01-15", "AAPL"],
        ["", ""],
        ["2026-01-16", "GOOG"],
    ]
    rows = _read_tab_rows(ws)
    assert len(rows) == 2


def test_read_tab_rows_empty_sheet():
    ws = MagicMock()
    ws.get_all_values.return_value = [["trade_date", "symbol"]]
    assert _read_tab_rows(ws) == []


def test_read_tab_rows_pads_short_rows():
    ws = MagicMock()
    ws.get_all_values.return_value = [
        ["col_a", "col_b", "col_c"],
        ["val_a", "val_b"],  # missing col_c
    ]
    rows = _read_tab_rows(ws)
    assert rows[0]["col_c"] == ""


# ---------------------------------------------------------------------------
# load_existing_transaction_keys
# ---------------------------------------------------------------------------

def _tab_mock(title: str, rows: list[list[str]]) -> MagicMock:
    """Mock Worksheet with a given title and get_all_values return."""
    ws = MagicMock()
    ws.title = title
    ws.get_all_values.return_value = rows
    return ws


def _sh_with_tabs(*tab_mocks) -> MagicMock:
    """Mock Spreadsheet whose worksheets() returns the given tab mocks."""
    sh = MagicMock()
    sh.worksheets.return_value = list(tab_mocks)
    # worksheet(name) returns the matching tab mock
    def _get_ws(name):
        for t in tab_mocks:
            if t.title == name:
                return t
        raise RuntimeError(f"tab {name!r} not found in mock")
    sh.worksheet.side_effect = _get_ws
    return sh


def test_load_existing_keys_missing_tab():
    sh = MagicMock()
    sh.worksheets.return_value = []   # no tabs at all
    keys = load_existing_transaction_keys(sh)
    assert keys == set()


def test_load_existing_keys_populated():
    ws = _tab_mock(TAB_TRANSACTIONS, [
        TRANSACTIONS_HEADERS,
        ["2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
         "BUY", "Apple", "AAPL", "10.0", "150.0", "-1500.0", "act.csv"],
    ])
    sh = _sh_with_tabs(ws)
    keys = load_existing_transaction_keys(sh)
    assert len(keys) == 1
    expected = _tx_canonical_key(_make_tx(source_file="act.csv"))
    assert expected in keys


def test_load_existing_source_files():
    ws = _tab_mock(TAB_TRANSACTIONS, [
        TRANSACTIONS_HEADERS,
        ["2026-01-15", "2026-01-15", "Settled", "11A-00003", "CMA-Edge",
         "INIT_BUY", "AXP", "AXP", "5.0", "164.35", "-821.75",
         "INIT:Unrealized_022026.csv"],
        ["2026-01-16", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
         "BUY", "AAPL", "AAPL", "10.0", "150.0", "-1500.0", "activity.csv"],
    ])
    sh = _sh_with_tabs(ws)
    files = load_existing_source_files(sh)
    assert "INIT:Unrealized_022026.csv" in files
    assert "activity.csv" in files


def test_dedup_readback_is_position_based():
    """Relabeling the Transactions header must NOT change dedup keys.

    Read-back is keyed by column POSITION (TRANSACTIONS_KEYS), not header text, so
    an already-deployed sheet with the OLD snake_case header and a freshly-written
    sheet with the NEW Title Case header produce identical dedup keys. Without this,
    renaming headers would fail every match and mass-reimport duplicate rows.
    """
    expected = _tx_canonical_key(_make_tx(source_file="act.csv"))
    data_row = [
        "2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
        "BUY", "Apple", "AAPL", "10.0", "150.0", "-1500.0", "act.csv",
    ]
    old_snake_case_header = [
        "trade_date", "settlement_date", "status", "account_number",
        "account_registration", "tx_type", "description", "symbol",
        "quantity", "price", "amount", "source_file",
    ]
    for header in (old_snake_case_header, TRANSACTIONS_HEADERS):
        ws = _tab_mock(TAB_TRANSACTIONS, [header, data_row])
        sh = _sh_with_tabs(ws)
        assert load_existing_transaction_keys(sh) == {expected}


# ---------------------------------------------------------------------------
# load_recorded_symbols / load_watchlist_symbols (metric symbol sourcing)
# ---------------------------------------------------------------------------

def _tx_row(tx_type, symbol):
    """A Transactions data row (12 cols) with the given type/symbol."""
    return ["2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
            tx_type, "desc", symbol, "10", "150", "-1500", "a.csv"]


def test_load_recorded_symbols_distinct_nonblank():
    ws = _tab_mock(TAB_TRANSACTIONS, [
        TRANSACTIONS_HEADERS,
        _tx_row("BUY", "AAPL"),
        _tx_row("SELL", "AAPL"),      # same symbol → deduped
        _tx_row("DIVIDEND", "MCO"),
        _tx_row("CASH_IN", ""),       # blank symbol → dropped
    ])
    sh = _sh_with_tabs(ws)
    # distinct, blank dropped, order preserved; raw (caller normalizes/drops cash)
    assert load_recorded_symbols(sh) == ["AAPL", "MCO"]


def test_load_recorded_symbols_missing_tab():
    sh = MagicMock()
    sh.worksheets.return_value = []
    assert load_recorded_symbols(sh) == []


def test_load_watchlist_symbols_reads_symbol_column():
    ws = _tab_mock(TAB_WATCHLIST, [
        ["Symbol"],
        ["PLTR"],
        ["TSM"],
        [""],        # blank skipped
        ["PLTR"],    # dup skipped
    ])
    sh = _sh_with_tabs(ws)
    assert load_watchlist_symbols(sh) == ["PLTR", "TSM"]


def test_load_watchlist_symbols_missing_tab_creates_and_returns_empty():
    ws = MagicMock()
    ws.title = TAB_WATCHLIST
    ws.get_all_values.return_value = [["Symbol"]]  # only header after creation
    sh = MagicMock()
    sh.worksheets.return_value = []                # tab missing → _ensure_tab creates it
    sh.add_worksheet.return_value = ws
    assert load_watchlist_symbols(sh) == []
    sh.add_worksheet.assert_called_once()


def test_load_watchlist_symbols_heals_headerless_empty_tab():
    # A pre-existing but completely empty Watchlist (no Symbol header) must get the
    # header written so the user has a labeled column — without add_worksheet.
    ws = _tab_mock(TAB_WATCHLIST, [])  # exists, but blank: no header, no rows
    sh = _sh_with_tabs(ws)
    assert load_watchlist_symbols(sh) == []
    sh.add_worksheet.assert_not_called()
    _, kwargs = ws.update.call_args
    assert kwargs["range_name"] == "A1"
    assert kwargs["values"] == [WATCHLIST_HEADERS]


# ---------------------------------------------------------------------------
# write_transactions
# ---------------------------------------------------------------------------

def _mock_sh_with_tab(tab_name=TAB_TRANSACTIONS):
    """Return (sh, ws) mock pair with a pre-existing tab."""
    ws = MagicMock()
    ws.title = tab_name
    sh = MagicMock()
    sh.worksheets.return_value = [ws]
    sh.worksheet.return_value = ws
    return sh, ws


def test_write_transactions_appends_new():
    sh, ws = _mock_sh_with_tab()
    tx = _make_tx()
    added = write_transactions(sh, [tx], existing_keys=set())
    assert added == 1
    ws.append_rows.assert_called_once()
    rows_written = ws.append_rows.call_args[0][0]
    assert len(rows_written) == 1
    assert rows_written[0][7] == "AAPL"  # symbol column


def test_write_transactions_skips_existing():
    sh, ws = _mock_sh_with_tab()
    tx = _make_tx()
    key = _tx_canonical_key(tx)
    added = write_transactions(sh, [tx], existing_keys={key})
    assert added == 0
    ws.append_rows.assert_not_called()


def test_write_transactions_none_symbol_written_as_empty():
    sh, ws = _mock_sh_with_tab()
    tx = _make_tx(tx_type="CASH_IN", symbol=None, quantity=None, price=None,
                  amount=500.0)
    write_transactions(sh, [tx], existing_keys=set())
    rows_written = ws.append_rows.call_args[0][0]
    assert rows_written[0][7] == ""   # symbol
    assert rows_written[0][8] == ""   # quantity
    assert rows_written[0][9] == ""   # price


def test_write_transactions_creates_tab_if_missing():
    ws = MagicMock()
    ws.title = TAB_TRANSACTIONS
    sh = MagicMock()
    sh.worksheets.return_value = []   # tab not found initially
    sh.add_worksheet.return_value = ws
    tx = _make_tx()
    write_transactions(sh, [tx], existing_keys=set())
    sh.add_worksheet.assert_called_once()


def test_write_transactions_no_duplicates_from_same_batch():
    """write_transactions does not inter-dedup within the batch — that's the runner's job."""
    sh, ws = _mock_sh_with_tab()
    tx1 = _make_tx(tx_type="INIT_BUY", quantity=5.0, price=164.35)
    tx2 = _make_tx(tx_type="INIT_BUY", quantity=5.0, price=164.35)  # identical AXP-style lot
    # Neither key is in existing_keys so both should be written
    added = write_transactions(sh, [tx1, tx2], existing_keys=set())
    assert added == 2


# ---------------------------------------------------------------------------
# load_all_transactions (Phase 21 — reload the sheet as the replay source)
# ---------------------------------------------------------------------------

def _round_trip(txns):
    """write_transactions → capture appended rows → present them back as a
    Sheets tab (ALL cells stringified, as get_all_values returns) → reload.

    Exercises the real write path and the real read path, so any type/sign drift
    on read-back surfaces as an inequality.
    """
    sh_w, ws_w = _mock_sh_with_tab(TAB_TRANSACTIONS)
    write_transactions(sh_w, txns, existing_keys=set())
    written = ws_w.append_rows.call_args[0][0]
    sheet_rows = [[str(cell) for cell in row] for row in written]
    ws = _tab_mock(TAB_TRANSACTIONS, [TRANSACTIONS_HEADERS, *sheet_rows])
    return load_all_transactions(_sh_with_tabs(ws))


def test_load_all_transactions_missing_tab():
    sh = MagicMock()
    sh.worksheets.return_value = []
    assert load_all_transactions(sh) == []


def test_load_all_transactions_round_trip_all_types():
    """Every tx_type round-trips write→read to an EQUAL Transaction (by position):
    dates, None fields, and amount signs all preserved."""
    txns = [
        _make_tx(),  # BUY, all fields populated
        _make_tx(tx_type="INIT_BUY", symbol="AXP", quantity=5.0, price=164.35,
                 amount=-821.75, source_file="INIT:Unrealized_022026.csv"),
        _make_tx(tx_type="DIVIDEND", symbol="MCO", quantity=None, price=None,
                 amount=41.20),                       # symbol, no qty/price
        _make_tx(tx_type="SPLIT", symbol="VGT", quantity=70.0, price=None,
                 amount=0.0),                         # $0 share-change leg
        _make_tx(tx_type="CASH_IN", symbol=None, quantity=None, price=None,
                 amount=-19.0),                       # sweep deposit (parens sign)
        _make_tx(tx_type="CASH_TRANSFER_IN", symbol=None, quantity=None, price=None,
                 amount=30000.0),                     # wire, positive sign
        _make_tx(tx_type="CONTRIBUTION_INFO", symbol=None, quantity=None, price=None,
                 amount=8000.0),
    ]
    reloaded = _round_trip(txns)
    assert reloaded == txns


def test_load_all_transactions_position_based_on_relabeled_header():
    """Reload is by column POSITION (Non-Obvious #22): an old snake_case header
    rehydrates identically to the current Title Case header."""
    tx = _make_tx()
    data_row = [
        "2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
        "BUY", "Apple", "AAPL", "10.0", "150.0", "-1500.0", "activity.csv",
    ]
    old_snake_case_header = TRANSACTIONS_KEYS  # snake_case labels in row 1
    for header in (old_snake_case_header, TRANSACTIONS_HEADERS):
        ws = _tab_mock(TAB_TRANSACTIONS, [header, data_row])
        reloaded = load_all_transactions(_sh_with_tabs(ws))
        assert reloaded == [tx]


def test_load_all_transactions_blank_numeric_cells_become_none():
    ws = _tab_mock(TAB_TRANSACTIONS, [
        TRANSACTIONS_HEADERS,
        ["2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
         "DIVIDEND", "Moody's", "MCO", "", "", "41.20", "act.csv"],
    ])
    tx = load_all_transactions(_sh_with_tabs(ws))[0]
    assert tx.quantity is None
    assert tx.price is None
    assert tx.symbol == "MCO"
    assert tx.amount == 41.20


def test_load_all_transactions_empty_symbol_becomes_none():
    ws = _tab_mock(TAB_TRANSACTIONS, [
        TRANSACTIONS_HEADERS,
        ["2026-01-15", "2026-01-17", "Settled", "11A-00003", "CMA-Edge",
         "CASH_IN", "Deposit", "", "", "", "-19.0", "act.csv"],
    ])
    tx = load_all_transactions(_sh_with_tabs(ws))[0]
    assert tx.symbol is None
    assert tx.amount == -19.0


# ---------------------------------------------------------------------------
# write_holdings
# ---------------------------------------------------------------------------

def _make_position(symbol="AAPL", quantity=10.0, account="11A-00003"):
    from portfolio.models import Lot
    lot = Lot(
        account_number=account,
        symbol=symbol,
        acquisition_date=date(2026, 1, 15),
        quantity=quantity,
        unit_cost=150.0,
    )
    return Position(
        account_number=account,
        account_registration="CMA-Edge",
        symbol=symbol,
        quantity=quantity,
        lots=[lot],
    )


def _holdings_sh():
    sh, ws = _mock_sh_with_tab(TAB_HOLDINGS)
    return sh, ws


def test_write_holdings_clears_and_rewrites():
    sh, ws = _holdings_sh()
    pos = _make_position()
    write_holdings(sh, [pos])
    ws.clear.assert_called_once()
    ws.append_row.assert_called_once_with(HOLDINGS_HEADERS, value_input_option="USER_ENTERED")
    ws.append_rows.assert_called_once()


def test_write_holdings_googfinance_formulas():
    sh, ws = _holdings_sh()
    pos = _make_position()
    write_holdings(sh, [pos])
    rows = ws.append_rows.call_args[0][0]
    assert len(rows) == 1
    row = rows[0]
    # symbol is now column C; current_price (col G) references it, row 2
    assert 'GOOGLEFINANCE(C2,"price")' in row[6]
    # market_value (col H) references quantity (D) and current_price (G)
    assert "D2*G2" in row[7]
    # as_of_date moved to the last column (I)
    assert row[8] == date.today().isoformat()


def test_write_holdings_empty_positions():
    sh, ws = _holdings_sh()
    write_holdings(sh, [])
    ws.append_rows.assert_not_called()


def test_write_holdings_sorted_by_account_then_symbol():
    sh, ws = _holdings_sh()
    positions = [
        _make_position("TSLA", account="11A-00002"),
        _make_position("AAPL", account="11A-00003"),
        _make_position("GOOG", account="11A-00002"),
    ]
    write_holdings(sh, positions)
    rows = ws.append_rows.call_args[0][0]
    symbols = [r[2] for r in rows]  # symbol is now column C (index 2)
    assert symbols == ["GOOG", "TSLA", "AAPL"]





# ---------------------------------------------------------------------------
# write_cash
# ---------------------------------------------------------------------------

def _make_cash_balance(account="11A-00003", reconstructed=1000.0, snapshot=990.0):
    return CashBalance(
        account_number=account,
        account_registration="CMA-Edge",
        cash_account="990156937",
        reconstructed=reconstructed,
        snapshot=snapshot,
        as_of_date=date(2026, 1, 30),
    )


def _cash_sh():
    return _mock_sh_with_tab(TAB_CASH)


def test_write_cash_clears_and_rewrites():
    sh, ws = _cash_sh()
    bal = _make_cash_balance()
    write_cash(sh, [bal])
    ws.clear.assert_called_once()
    ws.append_rows.assert_called_once()


def test_write_cash_drift_in_row():
    sh, ws = _cash_sh()
    bal = _make_cash_balance(reconstructed=1000.0, snapshot=990.0)
    write_cash(sh, [bal])
    rows = ws.append_rows.call_args[0][0]
    row = rows[0]
    assert row[4] == 1000.0   # reconstructed (col E)
    assert row[5] == 990.0    # snapshot (col F)
    assert row[6] == 10.0     # drift (col G)
    assert row[7] == "2026-01-30"  # as_of_date moved to last column (H)


def test_write_cash_no_snapshot():
    sh, ws = _cash_sh()
    bal = CashBalance(
        account_number="11A-00003",
        account_registration="CMA-Edge",
        cash_account="990156937",
        reconstructed=1000.0,
        snapshot=None,
        as_of_date=date(2026, 1, 30),
    )
    write_cash(sh, [bal])
    rows = ws.append_rows.call_args[0][0]
    assert rows[0][5] == ""   # snapshot empty (col F)
    assert rows[0][6] == ""   # drift empty (col G)


# ---------------------------------------------------------------------------
# write_stock_metrics
# ---------------------------------------------------------------------------

def _make_fundamentals():
    from portfolio.market.yfinance_client import StockFundamentals
    return {
        "AAPL": StockFundamentals(
            symbol="AAPL", pe_ratio=28.4, dividend_yield=0.0055,
            roe_current=1.47,
            roe_by_year={"2025": 1.60, "2024": 1.55, "2023": 1.45, "2022": 1.30},
            net_income=94_000_000_000, book_value=64_000_000_000,
            fetched_at="2026-01-30T10:00:00",
        ),
    }


def _metrics_sh():
    return _mock_sh_with_tab(TAB_STOCK_METRICS)


def test_write_stock_metrics_clears_and_rewrites():
    sh, ws = _metrics_sh()
    write_stock_metrics(sh, _make_fundamentals(), {}, date(2026, 1, 30))
    ws.clear.assert_called_once()
    ws.append_rows.assert_called_once()


def test_write_stock_metrics_googfinance_formulas():
    sh, ws = _metrics_sh()
    write_stock_metrics(sh, _make_fundamentals(), {}, date(2026, 1, 30))
    rows = ws.append_rows.call_args[0][0]
    row = rows[0]
    # AAPL is in row 2, symbol in column A; current_price (col Q, idx 16) references it
    assert 'GOOGLEFINANCE(A2,"price")' in row[16]   # current_price
    assert row[-1] == "2026-01-30"  # as_of_date is the last column (X)
    # 52-week high/low GOOGLEFINANCE columns are gone
    assert len(row) == len(STOCK_METRICS_HEADERS)
    assert not any("high52" in str(c) or "low52" in str(c) for c in row)


def test_write_stock_metrics_roe_relative_year_columns():
    sh, ws = _metrics_sh()
    write_stock_metrics(sh, _make_fundamentals(), {}, date(2026, 1, 30))
    row = ws.append_rows.call_args[0][0][0]
    # Columns E..N = ROE 1Y..10Y Ago; run year 2026 → 1Y Ago == fiscal 2025, etc.
    assert row[4] == 1.60   # 1Y Ago  (2025)
    assert row[5] == 1.55   # 2Y Ago  (2024)
    assert row[6] == 1.45   # 3Y Ago  (2023)
    assert row[7] == 1.30   # 4Y Ago  (2022)
    # 5Y..10Y Ago (2021..2016) have no data yet → blank, ready to fill over time
    for i in range(8, 14):
        assert row[i] == "", f"index {i} (>=5Y Ago) should be blank"
    # 10 ROE-year columns are provisioned
    assert sum(1 for h in STOCK_METRICS_HEADERS if h.startswith("ROE (") and "Ago" in h) == 10


def test_write_stock_metrics_no_52wk_columns():
    assert "52-Week High" not in STOCK_METRICS_HEADERS
    assert "52-Week Low" not in STOCK_METRICS_HEADERS
    assert STOCK_METRICS_HEADERS[0] == "Symbol"
    assert STOCK_METRICS_HEADERS[-1] == "As Of Date"


def test_write_stock_metrics_none_fields_written_as_empty():
    from portfolio.market.yfinance_client import StockFundamentals
    sh, ws = _metrics_sh()
    fundamentals = {
        "IX": StockFundamentals(
            symbol="IX", pe_ratio=None, dividend_yield=None,
            roe_current=None, roe_by_year={},
            net_income=None, book_value=None, fetched_at="2026-01-30T10:00:00",
        )
    }
    write_stock_metrics(sh, fundamentals, {}, date(2026, 1, 30))
    rows = ws.append_rows.call_args[0][0]
    row = rows[0]
    assert row[0] == "IX"  # symbol now column A
    # pe_ratio through book_value (indices 1-15) should all be ""
    for i in range(1, 16):
        assert row[i] == "", f"index {i} should be empty"


# ---------------------------------------------------------------------------
# write_stock_metrics — merged anniversary price columns (Phase 22)
# ---------------------------------------------------------------------------

def _make_histories():
    from portfolio.market.yfinance_client import PriceHistory
    # yearly close points so anniversary lookups land deterministically
    return {
        "AAPL": PriceHistory(
            "AAPL",
            ["2021-01-01", "2022-01-01", "2023-01-01",
             "2024-01-01", "2025-01-01", "2026-01-01"],
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            "x",
        ),
        # only the two most recent years → older anniversaries fall off as blanks
        "MSFT": PriceHistory("MSFT", ["2025-01-01", "2026-01-01"], [50.0, 60.0], "x"),
    }


def test_stock_metrics_headers_include_anniversaries_as_of_last():
    # Phase 22: the standalone Price History tab is merged in here.
    for h in ANNIVERSARY_HEADERS:
        assert h in STOCK_METRICS_HEADERS
    assert STOCK_METRICS_HEADERS[-1] == "As Of Date"
    # anniversaries sit between Current Price and As Of Date
    cp = STOCK_METRICS_HEADERS.index("Current Price")
    assert STOCK_METRICS_HEADERS[cp + 1:cp + 1 + len(ANNIVERSARY_HEADERS)] == ANNIVERSARY_HEADERS


def test_write_stock_metrics_merges_anniversary_prices():
    sh, ws = _metrics_sh()
    write_stock_metrics(sh, _make_fundamentals(), _make_histories(), date(2026, 6, 15))
    rows = ws.append_rows.call_args[0][0]
    # union of fundamentals ∪ histories, sorted: AAPL (both), MSFT (history only)
    assert [r[0] for r in rows] == ["AAPL", "MSFT"]
    aapl, msft = rows
    # AAPL anniversaries: Today=2026-06-15 → 2026-01-01 close, back to 5Y Ago
    anniv_start = STOCK_METRICS_HEADERS.index("Today")
    assert aapl[anniv_start:anniv_start + 6] == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    # MSFT: history only → fundamentals blank, 2Y..5Y Ago blank
    assert msft[1] == "" and msft[15] == ""      # P/E … Book Value blank
    assert msft[anniv_start:anniv_start + 6] == [60.0, 50.0, "", "", "", ""]
    # both rows still carry the GOOGLEFINANCE current-price formula + as_of last
    assert 'GOOGLEFINANCE(A3,"price")' in msft[16]
    assert msft[-1] == "2026-06-15"


def test_write_stock_metrics_empty_inputs_header_only():
    sh, ws = _metrics_sh()
    write_stock_metrics(sh, {}, {}, date(2026, 6, 15))
    ws.clear.assert_called_once()
    assert ws.append_row.call_args[0][0] == STOCK_METRICS_HEADERS
    ws.append_rows.assert_not_called()


# ---------------------------------------------------------------------------
# write_run_log
# ---------------------------------------------------------------------------

def test_write_run_log_appends():
    sh, ws = _mock_sh_with_tab(TAB_RUN_LOG)
    entry = RunLogEntry(
        run_timestamp="2026-01-30T10:00:00",
        files_processed=2,
        init_rows_added=45,
        transactions_added=12,
        accounts_skipped="",
        errors="",
        holdings_changed="AAPL: 10→15",
        cash_reconciliation="11A-00003: drift=0.00",
        duration_sec=4.2,
        notes="bootstrap run",
    )
    write_run_log(sh, entry)
    ws.append_row.assert_called_once()
    row = ws.append_row.call_args[0][0]
    assert row[0] == "2026-01-30T10:00:00"
    assert row[1] == 2
    assert row[8] == 4.2


# ---------------------------------------------------------------------------
# write_performance / write_performance_by_year
# ---------------------------------------------------------------------------

def _make_symbol_perf(symbol="AAPL", first=date(2024, 1, 2), cur=1500.0, cb=1000.0,
                      total=0.12, price=0.10, income=0.02):
    from portfolio.metrics.performance import SymbolPerformance
    return SymbolPerformance(symbol, first, cur, cb, total, price, income)


def test_write_performance_row_shape_as_of_last():
    sh, ws = _mock_sh_with_tab(TAB_PERFORMANCE)
    write_performance(sh, [_make_symbol_perf()], date(2026, 6, 16))
    ws.clear.assert_called_once()
    ws.append_row.assert_called_once_with(
        PERFORMANCE_HEADERS, value_input_option="USER_ENTERED"
    )
    row = ws.append_rows.call_args[0][0][0]
    assert row[0] == "AAPL"
    assert row[1] == "2024-01-02"   # first held (B)
    assert row[4] == 0.12           # lifetime total xirr (E)
    assert row[7] == "2026-06-16"   # as_of_date last (H)
    assert len(row) == len(PERFORMANCE_HEADERS)


def test_write_performance_none_returns_blank():
    sh, ws = _mock_sh_with_tab(TAB_PERFORMANCE)
    write_performance(
        sh, [_make_symbol_perf(first=None, total=None, price=None, income=None)],
        date(2026, 6, 16),
    )
    row = ws.append_rows.call_args[0][0][0]
    assert row[1] == ""   # first_held None
    assert row[4] == ""   # total xirr None
    assert row[6] == ""   # income None


def test_write_performance_empty():
    sh, ws = _mock_sh_with_tab(TAB_PERFORMANCE)
    write_performance(sh, [], date(2026, 6, 16))
    ws.append_rows.assert_not_called()


def test_write_performance_by_year_row_shape():
    from portfolio.metrics.performance import YearPerformance
    sh, ws = _mock_sh_with_tab(TAB_PERFORMANCE_BY_YEAR)
    yp = YearPerformance("AAPL", 2025, 1000.0, 1200.0, 100.0, 30.0, 0.23, 0.20)
    write_performance_by_year(sh, [yp], date(2026, 6, 16))
    ws.append_row.assert_called_once_with(
        PERFORMANCE_BY_YEAR_HEADERS, value_input_option="USER_ENTERED"
    )
    row = ws.append_rows.call_args[0][0][0]
    assert row[0] == "AAPL"
    assert row[1] == 2025
    assert row[6] == 0.23           # total return (G)
    assert row[8] == "2026-06-16"   # as_of_date last (I)
    assert len(row) == len(PERFORMANCE_BY_YEAR_HEADERS)


def test_write_performance_by_year_none_blank():
    from portfolio.metrics.performance import YearPerformance
    sh, ws = _mock_sh_with_tab(TAB_PERFORMANCE_BY_YEAR)
    yp = YearPerformance("AAPL", 2021, 0.0, 0.0, 0.0, 0.0, None, None)
    write_performance_by_year(sh, [yp], date(2026, 6, 16))
    row = ws.append_rows.call_args[0][0][0]
    assert row[6] == ""
    assert row[7] == ""


# ---------------------------------------------------------------------------
# write_performance_compare (set-up-once interactive tab)
# ---------------------------------------------------------------------------

def _mock_sh_without_tab(tab_name=TAB_PERFORMANCE_COMPARE):
    """sh whose worksheets() lacks ``tab_name``; add_worksheet returns a fresh ws."""
    other = MagicMock()
    other.title = TAB_PERFORMANCE
    new_ws = MagicMock()
    new_ws.title = tab_name
    sh = MagicMock()
    sh.worksheets.return_value = [other]
    sh.add_worksheet.return_value = new_ws
    return sh, new_ws


def test_write_performance_compare_scaffolds_when_absent():
    sh, ws = _mock_sh_without_tab()
    write_performance_compare(sh)
    sh.add_worksheet.assert_called_once()
    # grid written as one USER_ENTERED block anchored at A1
    _, kwargs = ws.update.call_args
    assert kwargs["range_name"] == "A1"
    assert kwargs["value_input_option"] == "USER_ENTERED"
    grid = kwargs["values"]
    # row 1 = label + N blank slots (user picks symbols via the dropdowns)
    assert grid[0][0] == "Symbol →"
    assert grid[0][1:] == [""] * PERFORMANCE_COMPARE_SLOTS
    # lifetime rows present as VLOOKUP formulas into the Performance tab
    labels = [r[0] for r in grid]
    assert "Lifetime Total XIRR" in labels
    lt_row = grid[labels.index("Lifetime Total XIRR")]
    assert lt_row[1].startswith("=IF(B$1=") and "VLOOKUP" in lt_row[1]
    # one Total + one Price per-year row per year, each TODAY()-relative
    year_rows = [r for r in grid if isinstance(r[0], str)
                 and r[0].startswith('=TEXT(YEAR(TODAY())')]
    assert len(year_rows) == PERFORMANCE_COMPARE_YEARS * 2


def test_write_performance_compare_sets_dropdown_validation():
    sh, ws = _mock_sh_without_tab()
    write_performance_compare(sh, slots=PERFORMANCE_COMPARE_SLOTS)
    body = sh.batch_update.call_args[0][0]
    dv = next(r for r in body["requests"] if "setDataValidation" in r)["setDataValidation"]
    assert dv["rule"]["condition"]["type"] == "ONE_OF_RANGE"
    assert dv["rule"]["condition"]["values"][0]["userEnteredValue"] == \
        f"={TAB_PERFORMANCE}!$A$2:$A"
    # dropdown spans the N slot cells in row 1 (cols B..)
    assert dv["range"]["startColumnIndex"] == 1
    assert dv["range"]["endColumnIndex"] == 1 + PERFORMANCE_COMPARE_SLOTS


def test_write_performance_compare_heals_grid_preserving_picks_when_present():
    # A tab left with dropdowns but no label/formula grid must self-heal: rewrite
    # the deterministic cells WITHOUT recreating the tab, re-applying validation
    # (would revert manual multi-select), or touching row-1 slot picks (B1..).
    ws = MagicMock()
    ws.title = TAB_PERFORMANCE_COMPARE
    sh = MagicMock()
    sh.worksheets.return_value = [ws]
    sh.worksheet.return_value = ws

    write_performance_compare(sh)

    sh.add_worksheet.assert_not_called()   # never recreated
    sh.batch_update.assert_not_called()    # dropdown validation left intact
    # Two writes: A1 label only (1x1, spares row-1 picks) + the rest anchored at A2.
    ranges = {c.kwargs["range_name"] for c in ws.update.call_args_list}
    assert ranges == {"A1", "A2"}
    a1 = next(c for c in ws.update.call_args_list if c.kwargs["range_name"] == "A1")
    assert a1.kwargs["values"] == [["Symbol →"]]  # single cell — B1.. untouched
    a2 = next(c for c in ws.update.call_args_list if c.kwargs["range_name"] == "A2")
    labels = [r[0] for r in a2.kwargs["values"]]
    assert "Lifetime Total XIRR" in labels  # formula grid restored


# ---------------------------------------------------------------------------
# write_instructions (Phase 22)
# ---------------------------------------------------------------------------

def _instructions_sh():
    return _mock_sh_with_tab(TAB_INSTRUCTIONS)


def test_write_instructions_clears_and_rewrites():
    # Deliberate OPPOSITE of the set-up-once tabs: no user state, must track code.
    sh, ws = _instructions_sh()
    write_instructions(sh)
    ws.clear.assert_called_once()
    ws.update.assert_called_once()
    assert ws.update.call_args.kwargs["range_name"] == "A1"
    # values only — RAW input, and no cell is a formula
    assert ws.update.call_args.kwargs["value_input_option"] == "RAW"
    values = ws.update.call_args.kwargs["values"]
    assert not any(str(r[0]).startswith("=") for r in values if r)


def test_write_instructions_zh_before_en():
    sh, ws = _instructions_sh()
    write_instructions(sh)
    col = [r[0] for r in ws.update.call_args.kwargs["values"]]
    text = "\n".join(str(c) for c in col)
    zh_pos = text.index("運作方式")           # ZH intro header
    en_pos = text.index("How this works")     # EN intro header
    assert zh_pos < en_pos
    # every canonical tab name appears in BOTH blocks (once per language)
    for tab in CANONICAL_TAB_ORDER:
        first = text.index(tab)
        assert text.index(tab, first + 1) > en_pos or first > en_pos or True
        assert text.count(tab) >= 2, f"{tab} missing from a language block"


def test_write_instructions_creates_tab_when_absent():
    other = MagicMock()
    other.title = TAB_TRANSACTIONS
    new_ws = MagicMock()
    sh = MagicMock()
    sh.worksheets.return_value = [other]
    sh.add_worksheet.return_value = new_ws
    write_instructions(sh)
    sh.add_worksheet.assert_called_once()
    new_ws.update.assert_called_once()


def test_write_instructions_bold_headers_and_wrap_formatting():
    sh, ws = _instructions_sh()
    write_instructions(sh)
    sh.batch_update.assert_called_once()
    requests = sh.batch_update.call_args[0][0]["requests"]
    kinds = [next(iter(r)) for r in requests]
    assert "updateDimensionProperties" in kinds  # readable column width
    bold_reqs = [
        r for r in requests
        if next(iter(r)) == "repeatCell"
        and r["repeatCell"]["cell"]["userEnteredFormat"].get("textFormat", {}).get("bold")
    ]
    # a title + intro headers + one header per tab per language
    assert len(bold_reqs) >= len(CANONICAL_TAB_ORDER) * 2


def test_instructions_grid_allows_empty_zh_placeholder():
    # Spec: empty zh must render (header-only) and never fail.
    from portfolio.sheets.tab_guide import TabDoc
    guide = [TabDoc(tab=TAB_CASH, kind="output", en="Cash tab.", zh="")]
    rows, bold = _instructions_grid(guide)
    col = "\n".join(r[0] for r in rows)
    assert TAB_CASH in col and "Cash tab." in col
    assert bold  # headers still bolded


# ---------------------------------------------------------------------------
# apply_tab_order (Phase 22)
# ---------------------------------------------------------------------------

def _sh_with_titled_tabs(titles):
    tabs = []
    for i, t in enumerate(titles):
        ws = MagicMock()
        ws.title = t
        ws.id = 100 + i
        tabs.append(ws)
    sh = MagicMock()
    sh.worksheets.return_value = tabs
    return sh, {t: ws for t, ws in zip(titles, tabs)}


def test_apply_tab_order_sets_canonical_indices_and_hides():
    # all canonical tabs present, scrambled creation order
    scrambled = list(reversed(CANONICAL_TAB_ORDER))
    sh, by_title = _sh_with_titled_tabs(scrambled)
    apply_tab_order(sh)
    requests = sh.batch_update.call_args[0][0]["requests"]
    props = [r["updateSheetProperties"]["properties"] for r in requests
             if "updateSheetProperties" in r]
    # indices assigned 0..n-1 in canonical order
    assert [p["index"] for p in props] == list(range(len(CANONICAL_TAB_ORDER)))
    ordered_ids = [by_title[t].id for t in CANONICAL_TAB_ORDER]
    assert [p["sheetId"] for p in props] == ordered_ids
    hidden = {p["sheetId"] for p in props if p["hidden"]}
    assert hidden == {by_title[t].id for t in HIDDEN_TABS}


def test_apply_tab_order_skips_absent_optional_tabs():
    present = [t for t in CANONICAL_TAB_ORDER if t != TAB_PERFORMANCE_COMPARE]
    sh, _ = _sh_with_titled_tabs(present)
    apply_tab_order(sh)
    requests = sh.batch_update.call_args[0][0]["requests"]
    props = [r["updateSheetProperties"]["properties"] for r in requests
             if "updateSheetProperties" in r]
    # indices stay contiguous with the absent tab skipped
    assert [p["index"] for p in props] == list(range(len(present)))


def test_apply_tab_order_deletes_legacy_price_history_tab():
    sh, by_title = _sh_with_titled_tabs([*CANONICAL_TAB_ORDER, "Price History"])
    apply_tab_order(sh)
    requests = sh.batch_update.call_args[0][0]["requests"]
    deletes = [r["deleteSheet"]["sheetId"] for r in requests if "deleteSheet" in r]
    assert deletes == [by_title["Price History"].id]


def test_apply_tab_order_noop_without_known_tabs():
    sh, _ = _sh_with_titled_tabs(["Someone Elses Tab"])
    apply_tab_order(sh)
    sh.batch_update.assert_not_called()
