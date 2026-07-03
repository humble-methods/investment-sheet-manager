"""Holdings replay: apply cutoff/skip rules, build lots, verify vs snapshot."""

from datetime import date

from portfolio.engine.fifo import SplitEvent, build_lots, compute_positions
from portfolio.models import Position, Transaction
from portfolio.parsers.utils import parse_date

# Tolerance for fractional-share comparison against Merrill's snapshot.
_DEFAULT_TOLERANCE = 0.01


def filter_and_partition(
    transactions: list[Transaction],
    account_state: dict[str, dict],
) -> tuple[list[Transaction], list[str]]:
    """
    Apply cutoff + skip-and-flag BEFORE lot building.

    - Bootstrapped accounts: drop activity rows with trade_date <= init_date
      (already baked into the snapshot). INIT_BUY rows are exempt — they ARE the
      bootstrap (their acquisition dates predate init_date by design).
    - Un-bootstrapped accounts (no account_state entry): drop ALL their rows and
      return the account_number in the skipped list for the Run Log.

    Returns (kept_transactions, sorted_skipped_account_numbers).
    """
    kept: list[Transaction] = []
    skipped: set[str] = set()

    for tx in transactions:
        state = account_state.get(tx.account_number)
        if state is None:
            skipped.add(tx.account_number)
            continue
        if tx.tx_type == "INIT_BUY":
            kept.append(tx)
            continue
        if tx.trade_date <= parse_date(state["init_date"]):
            continue
        kept.append(tx)

    return kept, sorted(skipped)


def compute_holdings(
    transactions: list[Transaction],
    account_state: dict[str, dict],
) -> tuple[list[Position], list[str]]:
    """
    Full pipeline: filter_and_partition -> build_lots -> compute_positions.
    build_lots handles trade_date sorting (INIT_BUY before same-date BUY).
    Returns (positions, skipped_accounts).
    """
    kept, skipped = filter_and_partition(transactions, account_state)
    registrations = {tx.account_number: tx.account_registration for tx in kept}
    positions = compute_positions(build_lots(kept), registrations)
    return positions, skipped


def positions_as_of(
    transactions: list[Transaction],
    account_state: dict[str, dict],
    as_of: date,
) -> list[Position]:
    """Positions held at end-of-day ``as_of``.

    Same filtered set as compute_holdings (per-account cutoff + un-bootstrapped
    skip), additionally dropping any transaction with trade_date > as_of, then
    FIFO-replayed. Used for year-boundary share snapshots in the Performance tab.

    NOTE: for as_of dates BEFORE an account's init_date this reflects only the
    surviving bootstrap lots (acquired on/before as_of); intra-history round trips
    closed before the bootstrap are not visible. Reliable from init_date forward.
    """
    kept, _ = filter_and_partition(transactions, account_state)
    as_of_txns = [tx for tx in kept if tx.trade_date <= as_of]
    registrations = {tx.account_number: tx.account_registration for tx in as_of_txns}
    return compute_positions(build_lots(as_of_txns), registrations)


def collect_split_events(
    transactions: list[Transaction],
    account_state: dict[str, dict],
) -> list[SplitEvent]:
    """Every split build_lots applies over the FULL filtered history.

    Collected from the full set (not an as-of subset) because positions_as_of
    for a date BEFORE a split never sees the split rows at all — yet its share
    counts must still be convertible into today's split-adjusted basis.
    """
    kept, _ = filter_and_partition(transactions, account_state)
    events: list[SplitEvent] = []
    build_lots(kept, split_events=events)
    return events


def present_basis_factor(
    split_events: list[SplitEvent],
    account_number: str,
    symbol: str,
    as_of: date,
) -> float:
    """Multiplier converting a share count held at end-of-day ``as_of`` into
    TODAY's split-adjusted basis: the product of ratios of this key's splits
    dated AFTER ``as_of`` (1.0 when none).

    Needed wherever an as-of count is valued with yfinance closes, which are
    retroactively adjusted for splits through today (Phase 23): 10 pre-split
    VGT shares at a 2025 year-end must be valued as 80 post-split shares x the
    adjusted close, or the year's begin/end values understate by the ratio.
    Actual dollar flows (BUY/SELL amounts) are historical facts — never scale
    those.
    """
    factor = 1.0
    for e in split_events:
        if (
            e.account_number == account_number
            and e.symbol == symbol
            and e.date > as_of
        ):
            factor *= e.ratio
    return factor


def verify_against_snapshot(
    positions: list[Position],
    snapshot: dict[tuple[str, str], float],
    tolerance: float = _DEFAULT_TOLERANCE,
) -> list[str]:
    """
    Compare computed quantities against Merrill's Holdings snapshot. Returns one
    "OK ..." or "MISMATCH ..." line per (account, symbol), sorted. Tolerance
    absorbs fractional-share float rounding.
    """
    computed = {(p.account_number, p.symbol): p.quantity for p in positions}
    results: list[str] = []

    for key in sorted(computed.keys() | snapshot.keys()):
        account, symbol = key
        c = computed.get(key, 0.0)
        s = snapshot.get(key, 0.0)
        if abs(c - s) <= tolerance:
            results.append(f"OK {account} {symbol}: {c:g}")
        else:
            results.append(
                f"MISMATCH {account} {symbol}: computed {c:g} vs snapshot {s:g}"
            )

    return results
