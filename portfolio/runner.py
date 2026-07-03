"""Main orchestrator — run_update() is the single entry point called from Colab or CLI."""

from __future__ import annotations

import csv
import logging
import os
import tempfile
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from portfolio.drive.archiver import (
    build_drive_service,
    download_csv,
    list_pending_csvs,
    load_account_state,
    load_price_history_cache,
    load_yfinance_cache,
    move_to_failed,
    move_to_processed,
    save_account_state,
    save_price_history_cache,
    save_yfinance_cache,
)
from portfolio.engine.cash import freeze_bootstrap_cash, reconcile_cash, reconstruct_cash
from portfolio.engine.holdings import (
    collect_split_events,
    compute_holdings,
    filter_and_partition,
    positions_as_of,
    present_basis_factor,
    verify_against_snapshot,
)
from portfolio.config import EXPECTED_MISSING_SYMBOLS
from portfolio.market.symbol_overrides import normalize_all
from portfolio.market.yfinance_client import (
    fetch_fundamentals,
    fetch_price_history,
    is_empty_fundamentals,
)
from portfolio.metrics.performance import build_performance
from portfolio.models import RunLogEntry, Transaction
from portfolio.parsers.activity_parser import parse_activity_csv
from portfolio.parsers.holdings_parser import parse_holdings_csv
from portfolio.parsers.unrealized_parser import parse_unrealized_csv
from portfolio.parsers.utils import detect_csv_type
from portfolio.sheets.writer import (
    get_gspread_client,
    load_all_transactions,
    load_existing_source_files,
    load_existing_transaction_keys,
    load_recorded_symbols,
    apply_tab_order,
    load_watchlist_symbols,
    write_cash,
    write_holdings,
    write_instructions,
    write_performance,
    write_performance_by_year,
    write_performance_compare,
    write_run_log,
    write_stock_metrics,
    write_transactions,
)

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

_REQUIRED_ENV = [
    "DRIVE_UPLOAD_FOLDER_ID",
    "DRIVE_PROCESSED_FOLDER_ID",
    "DRIVE_FAILED_FOLDER_ID",
    "DRIVE_CACHE_FOLDER_ID",
    "SPREADSHEET_ID",
]


def run_update(credentials=None) -> None:
    """Full end-to-end portfolio update. Call from Colab (pass credentials) or CLI."""
    start_time = time.time()
    errors: list[str] = []
    notes: list[str] = []

    # Read config from env at call time — safe for Colab where env vars are set
    # in a cell before this function is called (import time would miss them).
    env = {k: os.environ.get(k, "") for k in _REQUIRED_ENV}
    missing = [k for k, v in env.items() if not v]
    if missing:
        raise EnvironmentError(
            f"Set these env vars before running: {', '.join(missing)}"
        )
    upload_id    = env["DRIVE_UPLOAD_FOLDER_ID"]
    processed_id = env["DRIVE_PROCESSED_FOLDER_ID"]
    failed_id    = env["DRIVE_FAILED_FOLDER_ID"]
    cache_id     = env["DRIVE_CACHE_FOLDER_ID"]
    sheet_id     = env["SPREADSHEET_ID"]

    # --- 1. Drive service ---
    service = build_drive_service(credentials)

    # --- 2. Load account state (per-account init dates + bootstrap source files) ---
    account_state: dict[str, dict] = load_account_state(service, cache_id)
    print(f"Account state: {len(account_state)} bootstrapped account(s)")

    # --- 3. List + download CSVs from upload folder ---
    pending = list_pending_csvs(service, upload_id)
    if not pending:
        print("No CSV files found in upload folder — nothing to do.")
        return
    print(f"Found {len(pending)} CSV file(s) in upload folder")

    tmpdir = Path(tempfile.mkdtemp(prefix="portfolio_"))
    downloaded: list[dict] = []  # {id, name, path, type, failed}

    for f in pending:
        dest = tmpdir / f["name"]
        try:
            download_csv(service, f["id"], dest)
            downloaded.append({
                **f,
                "path": dest,
                "type": detect_csv_type(f["name"], dest),
                "failed": False,
            })
        except Exception as exc:
            msg = f"Download failed — {f['name']}: {exc}"
            logger.error(msg)
            errors.append(msg)
            downloaded.append({**f, "path": None, "type": "unknown", "failed": True})

    # --- 4. Partition by CSV type ---
    unrealized_files = [d for d in downloaded if not d["failed"] and d["type"] == "unrealized"]
    holdings_files   = [d for d in downloaded if not d["failed"] and d["type"] == "holdings"]
    activity_files   = [d for d in downloaded if not d["failed"] and d["type"] == "activity"]
    unknown_files    = [d for d in downloaded if not d["failed"] and d["type"] not in
                        {"unrealized", "holdings", "activity"}]

    for d in unknown_files:
        notes.append(f"Skipped unrecognized file: {d['name']} (type={d['type']})")

    # --- 5. Parse unrealized → INIT_BUY; bootstrap new accounts in account_state ---
    all_transactions: list[Transaction] = []

    for d in unrealized_files:
        try:
            txns = parse_unrealized_csv(d["path"])
            cob = _cob_date_from_unrealized(d["path"])
            for tx in txns:
                acc = tx.account_number
                if acc not in account_state and cob:
                    account_state[acc] = {
                        "init_date": cob,
                        "bootstrap_source_file": d["name"],
                    }
                    print(f"  Bootstrapped new account: {acc} (init_date={cob})")
            all_transactions.extend(txns)
        except Exception as exc:
            msg = f"Parse failed — {d['name']}: {exc}"
            logger.error(msg)
            errors.append(msg)
            d["failed"] = True

    # --- 6. Parse holdings → equity verification + SNAPSHOT cash + registrations ---
    # Phase 21: a fed Holdings is snapshot-only (reconcile target + equity verify);
    # it no longer seeds the cash replay. The replay start balance is frozen once in
    # account_state["bootstrap_cash"] from the Holdings dated at the account's init.
    equity_snapshot: dict[tuple[str, str], float] = {}
    snapshot_cash: dict[str, float] = {}
    account_registrations: dict[str, str] = {}
    holdings_by_cob: list[tuple[str, dict[str, float]]] = []  # (COB date, {acct: cash})

    for d in holdings_files:
        try:
            equity, cash, regs = parse_holdings_csv(d["path"])
            equity_snapshot.update(equity)
            snapshot_cash.update(cash)
            account_registrations.update(regs)
            holdings_by_cob.append((_cob_date_from_holdings(d["path"]), cash))
        except Exception as exc:
            msg = f"Parse failed — {d['name']}: {exc}"
            logger.error(msg)
            errors.append(msg)
            d["failed"] = True

    # Freeze each account's init-date cash balance in account_state, set ONCE and
    # never overwritten. This is the persisted start for reconstruct_cash. Seeds only
    # from the Holdings whose COB == the account's init_date — both onboarding
    # (Unrealized + same-COB Holdings) and migrating an already-bootstrapped account
    # when its bootstrap-date Holdings is re-fed.
    for acc in freeze_bootstrap_cash(account_state, holdings_by_cob):
        print(f"  Froze bootstrap cash for {acc}: {account_state[acc]['bootstrap_cash']}")

    # --- 7. Parse activity files (settled only); detect within-file collisions ---
    for d in activity_files:
        try:
            txns = parse_activity_csv(d["path"])
            for warning in _detect_collisions(txns):
                notes.append(f"[{d['name']}] {warning}")
            all_transactions.extend(txns)
        except Exception as exc:
            msg = f"Parse failed — {d['name']}: {exc}"
            logger.error(msg)
            errors.append(msg)
            d["failed"] = True

    # Supplement account_registrations from transaction data (for accounts with no
    # Holdings CSV this run — transactions carry the registration string too).
    for tx in all_transactions:
        if tx.account_number not in account_registrations and tx.account_registration:
            account_registrations[tx.account_number] = tx.account_registration

    # --- 8. Connect to Sheets; load existing dedup state ---
    gc = get_gspread_client(credentials)
    sh = gc.open_by_key(sheet_id)
    existing_keys = load_existing_transaction_keys(sh)
    existing_source_files = load_existing_source_files(sh)
    print(f"Sheets: {len(existing_keys)} existing transaction key(s)")

    # --- 9. Filter INIT_BUY by source_file; activity by per-row dedup key ---
    # INIT_BUY: the entire Unrealized file is the atomic unit — skip if already imported.
    # Do NOT key-dedup INIT rows: identical lots (e.g. AXP: two 5 sh @ same price) are real.
    init_buy_txns = [
        tx for tx in all_transactions
        if tx.tx_type == "INIT_BUY" and tx.source_file not in existing_source_files
    ]
    activity_txns = [tx for tx in all_transactions if tx.tx_type != "INIT_BUY"]

    # --- 10. Write transactions ---
    # Pass empty set for INIT_BUY so identical lots are both persisted.
    init_rows_added = write_transactions(sh, init_buy_txns, set())
    activity_rows_added = write_transactions(sh, activity_txns, existing_keys)
    print(f"Wrote {init_rows_added} INIT_BUY row(s) and {activity_rows_added} activity row(s)")

    # --- 10b. Reload the FULL Transactions tab — the replay source of truth (Phase 21).
    # Write-then-reload means holdings/cash/performance compute from the complete
    # history in the sheet, not just this run's parsed files. So an activity-only run
    # still sees every bootstrap INIT_BUY lot (no vanishing positions / latent oversell),
    # and this-run rows aren't double-counted (they were just deduped into the sheet).
    all_transactions = load_all_transactions(sh)
    print(f"Reloaded {len(all_transactions)} transaction(s) from the sheet for replay")

    # --- 11. Compute holdings (replay full transaction set) ---
    positions, skipped_accounts = compute_holdings(all_transactions, account_state)
    if skipped_accounts:
        for acc in skipped_accounts:
            notes.append(f"Skipped un-bootstrapped account: {acc}")
        print(f"Skipped accounts (no bootstrap): {', '.join(skipped_accounts)}")
    print(f"Holdings: {len(positions)} position(s)")

    # --- 12. Verify vs Holdings snapshot ---
    diffs = verify_against_snapshot(positions, equity_snapshot)
    mismatches = [line for line in diffs if line.startswith("MISMATCH")]
    for m in mismatches:
        logger.warning(m)
    holdings_changed = (
        f"{len(positions)} positions; {len(mismatches)} snapshot mismatch(es)"
        if equity_snapshot else f"{len(positions)} positions; no Holdings CSV this run"
    )

    # --- 13. Write Holdings ---
    write_holdings(sh, positions)

    # --- 14. Reconstruct + reconcile cash ---
    # Start balance is the frozen account_state["bootstrap_cash"]; a fed Holdings is
    # the SNAPSHOT (reconcile target) only — decoupled so a period-end Holdings can't
    # double-add this period's flow onto a balance that already contains it.
    reconstructed = reconstruct_cash(all_transactions, account_state)
    snapshot = snapshot_cash if holdings_files else None
    cash_balances = reconcile_cash(
        reconstructed, snapshot, date.today(), account_registrations
    )
    # Flag bootstrapped-equity accounts whose cash isn't frozen yet (migration): no
    # bootstrap-date Holdings seen, so cash reconciliation is deferred, never guessed.
    cash_deferred = [
        acc for acc, state in account_state.items()
        if acc not in reconstructed and state.get("bootstrap_cash") is None
    ]
    for acc in cash_deferred:
        notes.append(f"Cash not reconciled (no bootstrap balance frozen): {acc}")
    drifting = [b for b in cash_balances if b.drift is not None and abs(b.drift) > 0.01]
    cash_reconciliation = (
        "; ".join(f"{b.account_number} drift={b.drift:+.2f}" for b in drifting) or "OK"
    )

    # --- 15. Write Cash ---
    write_cash(sh, cash_balances)

    # --- 16. Collect metric symbols: all recorded (held OR sold) ∪ watchlist ---
    # Read from the Transactions tab AFTER writing this run's rows, so newly added
    # symbols are included. normalize_all dedups, drops cash/blank, maps BRKB→BRK-B.
    recorded = load_recorded_symbols(sh)
    watchlist = load_watchlist_symbols(sh)
    symbols = normalize_all([*recorded, *watchlist])

    # --- 17. Load cache, fetch yfinance fundamentals, save cache ---
    yf_cache = load_yfinance_cache(service, cache_id)
    fundamentals = fetch_fundamentals(symbols, yf_cache)
    save_yfinance_cache(service, cache_id, yf_cache)
    print(f"Fetched fundamentals for {len(fundamentals)} symbol(s)")

    # Surface symbols yfinance returned nothing for, so they don't silently become
    # blank Stock Metrics rows. Split expected (config) from unexpected for the log.
    blank_fund = sorted(s for s, f in fundamentals.items() if is_empty_fundamentals(f))
    unexpected_blank = [s for s in blank_fund if s not in EXPECTED_MISSING_SYMBOLS]
    expected_blank = [s for s in blank_fund if s in EXPECTED_MISSING_SYMBOLS]
    if unexpected_blank:
        notes.append(f"No yfinance fundamentals: {', '.join(unexpected_blank)}")
    if expected_blank:
        notes.append(f"No yfinance fundamentals (expected): {', '.join(expected_blank)}")

    # --- 17b. Load cache, fetch 5-yr weekly closing prices, save cache ---
    ph_cache = load_price_history_cache(service, cache_id)
    histories = fetch_price_history(symbols, ph_cache)
    save_price_history_cache(service, cache_id, ph_cache)
    print(f"Fetched price history for {len(histories)} symbol(s)")

    blank_hist = sorted(s for s, h in histories.items() if not h.closes)
    if blank_hist:
        notes.append(f"No price history: {', '.join(blank_hist)}")

    # --- 18. Write Stock Metrics (fundamentals + anniversary prices, merged) ---
    write_stock_metrics(sh, fundamentals, histories, date.today())

    # --- 18b. Performance (lifetime XIRR + per-year Modified Dietz, total & price) ---
    today = date.today()
    latest_close = {sym: h.closes[-1] for sym, h in histories.items() if h.closes}
    kept_txns, _ = filter_and_partition(all_transactions, account_state)
    txns_by_symbol: dict[str, list[Transaction]] = defaultdict(list)
    for tx in kept_txns:
        if tx.symbol:
            txns_by_symbol[tx.symbol].append(tx)
    perf_current_value: dict[str, float] = defaultdict(float)
    perf_cost_basis: dict[str, float] = defaultdict(float)
    for p in positions:
        perf_current_value[p.symbol] += p.quantity * (latest_close.get(p.symbol) or 0.0)
        perf_cost_basis[p.symbol] += p.total_cost_basis
    # Year-end share snapshots over the price-history window (+1 year back for opening
    # values); positions_as_of replays the same filtered set as holdings. Counts are
    # converted to TODAY's split-adjusted basis (present_basis_factor) because the
    # weekly closes they're valued against are retroactively split-adjusted — raw
    # pre-split counts would understate boundary values by the split ratio (Phase 23).
    split_events = collect_split_events(all_transactions, account_state)
    shares_by_yearend: dict[int, dict[str, float]] = {}
    for y in range(today.year - 6, today.year):
        boundary = date(y, 12, 31)
        agg: dict[str, float] = defaultdict(float)
        for p in positions_as_of(all_transactions, account_state, boundary):
            factor = present_basis_factor(
                split_events, p.account_number, p.symbol, boundary
            )
            agg[p.symbol] += p.quantity * factor
        shares_by_yearend[y] = dict(agg)
    perf_summaries, perf_yearly = build_performance(
        sorted(perf_cost_basis), dict(txns_by_symbol), dict(perf_current_value),
        dict(perf_cost_basis), shares_by_yearend, histories, today,
    )
    write_performance(sh, perf_summaries, today)
    write_performance_by_year(sh, perf_yearly, today)
    write_performance_compare(sh)  # set-up-once interactive comparison tab
    print(f"Performance: {len(perf_summaries)} symbol row(s), {len(perf_yearly)} year row(s)")

    # --- 19. Save updated account_state ---
    save_account_state(service, cache_id, account_state)

    # --- 20. Archive CSVs ---
    for d in downloaded:
        try:
            if d["failed"]:
                move_to_failed(service, d["id"], d["name"], upload_id, failed_id)
            else:
                move_to_processed(service, d["id"], d["name"], upload_id, processed_id)
        except Exception as exc:
            msg = f"Archive failed — {d['name']}: {exc}"
            logger.error(msg)
            errors.append(msg)

    # --- 21. Write Run Log entry ---
    duration = round(time.time() - start_time, 1)
    entry = RunLogEntry(
        run_timestamp=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        files_processed=len(downloaded),
        init_rows_added=init_rows_added,
        transactions_added=activity_rows_added,
        accounts_skipped=", ".join(skipped_accounts),
        errors="; ".join(errors),
        holdings_changed=holdings_changed,
        cash_reconciliation=cash_reconciliation,
        duration_sec=duration,
        notes="; ".join(notes),
    )
    write_run_log(sh, entry)

    # --- 22. Instructions + presentation pass (order, hide, drop legacy tabs) ---
    # Instructions is clear-and-rewrite every run (tracks the code, no user state);
    # apply_tab_order is the FINAL Sheets step so every tab written above exists.
    write_instructions(sh)
    apply_tab_order(sh)

    # --- 23. Summary ---
    print("\n=== Run complete ===")
    print(f"  Files processed : {len(downloaded)}")
    print(f"  INIT_BUY rows   : {init_rows_added}")
    print(f"  Activity rows   : {activity_rows_added}")
    print(f"  Positions       : {len(positions)}")
    print(f"  Symbols fetched : {len(fundamentals)}")
    print(f"  Accounts skipped: {', '.join(skipped_accounts) or 'none'}")
    print(f"  Cash drift      : {cash_reconciliation}")
    if errors:
        print(f"  Errors ({len(errors)}):")
        for e in errors:
            print(f"    - {e}")
    print(f"  Duration        : {duration}s")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _cob_date_from_unrealized(filepath: Path) -> str:
    """Return the COB Date from the first data row of an Unrealized CSV, or ''."""
    with open(filepath, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            return row.get("COB Date", "").strip()
    return ""


def _cob_date_from_holdings(filepath: Path) -> str:
    """Return the COB Date from the first data row of a Holdings CSV, or ''.

    Used to freeze an account's bootstrap cash from the Holdings dated at its
    init_date (COB matches the init_date string — both are Merrill's M/D/YYYY).
    """
    with open(filepath, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            return row.get("COB Date", "").strip()
    return ""


def _detect_collisions(txns: list[Transaction]) -> list[str]:
    """Return a warning string for each dedup_key that appears more than once
    within a single file's batch (platform-split fills need human review)."""
    seen: defaultdict[tuple, int] = defaultdict(int)
    for tx in txns:
        seen[tx.dedup_key] += 1
    return [
        f"IDENTICAL_FILL ({count}x) key={key} — flagged for human review"
        for key, count in seen.items()
        if count > 1
    ]
