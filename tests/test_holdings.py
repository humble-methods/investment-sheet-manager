from datetime import date

from portfolio.engine.holdings import (
    compute_holdings,
    filter_and_partition,
    positions_as_of,
    verify_against_snapshot,
)
from portfolio.models import Position, Transaction

# Both accounts bootstrapped with a 1/30/2026 init/cutoff date.
STATE = {
    "11A-00003": {"init_date": "1/30/2026", "bootstrap_source_file": "Unrealized.csv"},
    "11A-00001": {"init_date": "1/30/2026", "bootstrap_source_file": "Unrealized.csv"},
}


def make_tx(tx_type, symbol, quantity, d, *, account="11A-00003"):
    return Transaction(
        trade_date=d, settlement_date=d, status="Settled",
        account_number=account, account_registration="CMA-Edge",
        tx_type=tx_type, description="", symbol=symbol,
        quantity=quantity, price=100.0, amount=0.0, source_file="t.csv",
    )


def test_activity_on_or_before_init_date_is_dropped():
    txns = [
        make_tx("BUY", "X", 5, date(2026, 1, 30)),   # == init_date -> dropped
        make_tx("BUY", "X", 5, date(2026, 1, 15)),   # < init_date  -> dropped
    ]
    kept, skipped = filter_and_partition(txns, STATE)
    assert kept == []
    assert skipped == []


def test_activity_after_init_date_is_kept():
    txns = [make_tx("BUY", "X", 5, date(2026, 2, 1))]
    kept, _ = filter_and_partition(txns, STATE)
    assert len(kept) == 1


def test_init_buy_exempt_from_cutoff():
    # INIT_BUY acquisition dates predate the cutoff but must survive.
    txns = [make_tx("INIT_BUY", "AXP", 5, date(2021, 11, 26))]
    kept, _ = filter_and_partition(txns, STATE)
    assert len(kept) == 1


def test_unbootstrapped_account_all_rows_dropped_and_flagged():
    txns = [
        make_tx("BUY", "X", 5, date(2026, 2, 1), account="99Z-99999"),
        make_tx("INIT_BUY", "X", 5, date(2021, 1, 1), account="99Z-99999"),
    ]
    kept, skipped = filter_and_partition(txns, STATE)
    assert kept == []
    assert skipped == ["99Z-99999"]


def test_mixed_run_bootstrapped_processes_unbootstrapped_skipped():
    txns = [
        make_tx("INIT_BUY", "X", 10, date(2022, 1, 1), account="11A-00003"),
        make_tx("BUY", "Y", 7, date(2026, 2, 1), account="99Z-99999"),
    ]
    positions, skipped = compute_holdings(txns, STATE)
    assert skipped == ["99Z-99999"]
    assert {p.symbol for p in positions} == {"X"}
    assert positions[0].quantity == 10


def test_compute_holdings_replays_init_plus_activity():
    txns = [
        make_tx("INIT_BUY", "X", 10, date(2022, 1, 1)),
        make_tx("BUY", "X", 5, date(2026, 2, 1)),
        make_tx("SELL", "X", -3, date(2026, 3, 1)),
    ]
    positions, _ = compute_holdings(txns, STATE)
    assert len(positions) == 1
    assert positions[0].quantity == 12


def test_positions_as_of_year_boundary_with_midyear_buy_and_sell():
    txns = [
        make_tx("INIT_BUY", "X", 10, date(2022, 1, 1)),
        make_tx("BUY", "X", 5, date(2026, 2, 1)),
        make_tx("SELL", "X", -3, date(2026, 3, 1)),
    ]
    # End of 2025: only the INIT lot exists; 2026 activity is in the future.
    assert {p.symbol: p.quantity for p in positions_as_of(txns, STATE, date(2025, 12, 31))} == {"X": 10}
    # Mid-Feb 2026: INIT 10 + BUY 5, sell not yet.
    assert {p.symbol: p.quantity for p in positions_as_of(txns, STATE, date(2026, 2, 15))} == {"X": 15}
    # Mid-Mar 2026: 10 + 5 - 3.
    assert {p.symbol: p.quantity for p in positions_as_of(txns, STATE, date(2026, 3, 15))} == {"X": 12}


def test_positions_as_of_excludes_unbootstrapped_accounts():
    txns = [make_tx("BUY", "Y", 7, date(2026, 2, 1), account="99Z-99999")]
    assert positions_as_of(txns, STATE, date(2026, 12, 31)) == []


def test_verify_against_snapshot_ok_and_mismatch():
    positions = [
        Position("11A-00003", "CMA-Edge", "X", 10.0),
        Position("11A-00003", "CMA-Edge", "Y", 5.0),
    ]
    snapshot = {
        ("11A-00003", "X"): 10.0,     # OK
        ("11A-00003", "Y"): 8.0,      # MISMATCH (5 vs 8)
        ("11A-00003", "Z"): 3.0,      # MISMATCH (held nothing computed)
    }
    lines = verify_against_snapshot(positions, snapshot)
    joined = "\n".join(lines)
    assert "OK 11A-00003 X" in joined
    assert "MISMATCH 11A-00003 Y" in joined
    assert "MISMATCH 11A-00003 Z" in joined


def test_verify_tolerance_absorbs_fractional_rounding():
    positions = [Position("11A-00003", "CMA-Edge", "COF", 81.0000004)]
    lines = verify_against_snapshot(positions, {("11A-00003", "COF"): 81.0})
    assert lines == ["OK 11A-00003 COF: 81"]


# ---------------------------------------------------------------------------
# Split-adjusted year-boundary share counts (Phase 23)
# ---------------------------------------------------------------------------
# yfinance closes are retroactively split-adjusted, so an as-of share count
# valued against them must be converted to today's basis or pre-split year
# boundaries understate values by the split ratio (VGT 8:1 was the live case).

from portfolio.engine.holdings import collect_split_events, present_basis_factor


def _split_tx(symbol, quantity, d, *, account="11A-00003", description=""):
    tx = make_tx("SPLIT", symbol, quantity, d, account=account)
    return Transaction(**{**tx.__dict__, "description": description})


def _vgt_history():
    # Bootstrap lot 2025-07-07, VGT 8:1 split legs April 2026 (net +70 on 10 sh).
    return [
        make_tx("INIT_BUY", "VGT", 10, date(2025, 7, 7)),
        _split_tx("VGT", 70, date(2026, 4, 21), description="HOLDING 10.0000"),
        _split_tx("VGT", -70, date(2026, 4, 22)),
        _split_tx("VGT", 70, date(2026, 4, 22)),
    ]


def test_collect_split_events_from_full_history():
    events = collect_split_events(_vgt_history(), STATE)
    assert len(events) == 1
    e = events[0]
    assert (e.account_number, e.symbol) == ("11A-00003", "VGT")
    assert e.date == date(2026, 4, 21)  # first leg
    assert abs(e.ratio - 8.0) < 1e-9


def test_present_basis_factor_pre_split_boundary():
    # At 12/31/2025 the split hasn't happened: positions_as_of sees 10 raw
    # shares; the factor converts them to 80 in today's adjusted basis.
    txns = _vgt_history()
    events = collect_split_events(txns, STATE)
    boundary = date(2025, 12, 31)
    positions = positions_as_of(txns, STATE, boundary)
    assert len(positions) == 1 and positions[0].quantity == 10
    f = present_basis_factor(events, "11A-00003", "VGT", boundary)
    assert positions[0].quantity * f == 80.0


def test_present_basis_factor_post_split_boundary_is_one():
    events = collect_split_events(_vgt_history(), STATE)
    assert present_basis_factor(events, "11A-00003", "VGT", date(2026, 12, 31)) == 1.0


def test_present_basis_factor_no_split_symbol_is_one():
    events = collect_split_events(_vgt_history(), STATE)
    assert present_basis_factor(events, "11A-00003", "NVDA", date(2025, 12, 31)) == 1.0
    # other account, same symbol: also untouched
    assert present_basis_factor(events, "11A-00001", "VGT", date(2025, 12, 31)) == 1.0


def test_same_symbol_splits_merge_into_one_event_at_first_leg():
    # #27's net-delta design nets ALL of a key's SPLIT legs and applies once at
    # the first leg — so x2 then x3 in the same year surfaces as a single x6
    # event. Year-end factors stay correct so long as same-symbol splits don't
    # straddle a year boundary (accepted coarseness of the netting design).
    txns = [
        make_tx("INIT_BUY", "Z", 10, date(2024, 6, 1)),
        _split_tx("Z", 10, date(2026, 5, 1)),   # 10 -> 20, x2
        _split_tx("Z", 40, date(2026, 8, 1)),   # 20 -> 60, x3
    ]
    events = collect_split_events(txns, STATE)
    assert len(events) == 1
    assert events[0].date == date(2026, 5, 1)
    assert abs(events[0].ratio - 6.0) < 1e-9
    assert present_basis_factor(events, "11A-00003", "Z", date(2025, 12, 31)) == 6.0
    assert present_basis_factor(events, "11A-00003", "Z", date(2026, 12, 31)) == 1.0


def test_pre_cutoff_split_rows_record_no_event():
    # A split BEFORE the account's init_date is already baked into the
    # bootstrap lot counts (Unrealized snapshot): filter_and_partition drops
    # its legs, so no event is recorded and no double-scaling can occur.
    txns = [
        make_tx("INIT_BUY", "Y", 80, date(2025, 7, 7)),  # already post-split
        _split_tx("Y", 70, date(2026, 1, 15)),           # <= 1/30/2026 cutoff
    ]
    assert collect_split_events(txns, STATE) == []
