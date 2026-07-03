"""Per-account cash: reconstruct a running balance, reconcile vs snapshot."""

from datetime import date

from portfolio.config import CASH_MMKT_SYMBOL, CASH_SWEEP_CUSIP
from portfolio.engine.holdings import filter_and_partition
from portfolio.models import CashBalance, Transaction

_DEFAULT_TOLERANCE = 0.01

# Symbol-less rows that are NOT real cash movements. A Current Year Contribution
# is booked only for the record — the same dollars already arrive as an IIAXX
# Deposit, so replaying both double-counts (Phase 20, amending Locked Decision 19
# to admit explicit external inflows like Funds Received wires).
_CASH_EXCLUDED_TYPES = {"CONTRIBUTION_INFO"}

# Symbol-less rows whose Amount is signed from the INVESTOR's perspective
# (positive = money IN), the OPPOSITE of the sweep Deposit/Withdrawal ledger rows
# (Merrill's parens-for-inflow convention). Real exports store Bank Interest and
# Funds Received wires as positive credits, so they must be ADDED, not subtracted
# — otherwise a $30,000 wire lands as −$30,000 (an inflow read as an outflow).
_CREDIT_CONVENTION_TYPES = {"INTEREST", "CASH_TRANSFER_IN"}


def cash_account_for(account_registration: str) -> str:
    """Roth accounts settle cash in IIAXX; everything else uses the ML sweep."""
    return CASH_MMKT_SYMBOL if "Roth" in account_registration else CASH_SWEEP_CUSIP


def freeze_bootstrap_cash(
    account_state: dict[str, dict],
    holdings_by_cob: list[tuple[str, dict[str, float]]],
) -> list[str]:
    """Freeze each account's init-date cash balance into ``account_state``, ONCE.

    Phase 21: ``reconstruct_cash`` replays from a persisted starting balance rather
    than a fed Holdings. That start is set here from the Holdings whose COB date
    equals the account's ``init_date`` (the bootstrap-date snapshot). For each fed
    Holdings as ``(COB date, {account: cash balance})``, record
    ``account_state[acct]["bootstrap_cash"]`` only when the COB matches the account's
    ``init_date`` AND nothing is frozen yet.

    Set ONCE, never overwritten (mirrors the ``init_date`` rule) — a later current-
    dated Holdings feeds the reconcile snapshot, not the frozen start. Accounts with
    no equity bootstrap (no ``init_date`` entry) are skipped: cash follows equity
    onboarding. Mutates ``account_state`` in place; returns the newly frozen accounts.
    """
    frozen: list[str] = []
    for cob, cash in holdings_by_cob:
        if not cob:
            continue
        for account, balance in cash.items():
            state = account_state.get(account)
            if state is None:
                continue  # equity bootstrap (init_date) must land first
            if state.get("bootstrap_cash") is None and cob == state.get("init_date"):
                state["bootstrap_cash"] = balance
                frozen.append(account)
    return frozen


def reconstruct_cash(
    transactions: list[Transaction],
    account_state: dict[str, dict],
) -> dict[str, float]:
    """
    Running cash per account = frozen bootstrap balance + replayed post-cutoff deltas.

    Phase 21: the starting balance is the account's **persisted** init-date cash
    balance (``account_state[acct]["bootstrap_cash"]``), NOT a fed Holdings snapshot.
    Freezing the start once decouples it from the reconcile target (a current-dated
    Holdings feeds ``snapshot`` only), so replaying a period-end Holdings can no
    longer re-add flow onto a balance that already contains it. Only accounts whose
    cash was bootstrapped (``bootstrap_cash`` present) are reconstructed; an account
    with equity lots but no frozen cash balance is skipped until a bootstrap-date
    Holdings supplies it (never guessed — see the migration path in runner.py).

    DEFAULT (safe) model: drive cash ONLY from the cash-account rows themselves
    (symbol is None — the 990156937 sweep and IIAXX). Those rows already net the
    economic effect of trades/dividends/fees as they settle into the sweep (see
    Locked Decision 19), so the BUY/SELL/DIVIDEND/ADR_FEE rows — which all carry
    a symbol — are intentionally skipped to avoid double-counting.

        delta = -amount   (Merrill parens convention on the sweep: a Deposit of
                           (19.00) → +19; a Withdrawal of 9,125.00 → -9,125)

    Cutoff + un-bootstrapped skipping reuse filter_and_partition, so only
    post-cutoff rows of bootstrapped accounts contribute.

    SIGN CAVEAT: two opposite conventions coexist. Sweep Deposit/Withdrawal rows
    are parens-for-inflow, so delta = -amount. But Bank Interest (INTEREST) and
    Funds Received wires (CASH_TRANSFER_IN) store a positive amount FOR an inflow,
    so they credit +amount instead (_CREDIT_CONVENTION_TYPES). A wire is the sole
    record of that external cash — no sweep Deposit mirrors it. A "Current Year
    Contribution" (CONTRIBUTION_INFO) is excluded entirely: the same money already
    arrives as an IIAXX Deposit, so counting both double-counts.

    NOTE: pending empirical validation against a real multi-month set. If sweep
    rows turn out NOT to capture every dividend, switch to the economic model
    (sum trade/dividend/fee amounts; treat sweep Deposit/Withdrawal as internal).
    """
    kept, _skipped = filter_and_partition(transactions, account_state)
    balances = {
        account: float(state["bootstrap_cash"])
        for account, state in account_state.items()
        if state.get("bootstrap_cash") is not None
    }

    for tx in kept:
        if tx.symbol is not None:
            continue  # equity/dividend/fee row — already netted into the sweep
        if tx.tx_type in _CASH_EXCLUDED_TYPES:
            continue  # recorded-only row (e.g. Roth contribution double of IIAXX)
        if tx.account_number not in balances:
            continue  # cash not bootstrapped for this account — skip until frozen
        prior = balances[tx.account_number]
        if tx.tx_type in _CREDIT_CONVENTION_TYPES:
            balances[tx.account_number] = prior + tx.amount  # positive = inflow
        else:
            balances[tx.account_number] = prior - tx.amount  # parens = inflow

    return {account: round(balance, 2) for account, balance in balances.items()}


def reconcile_cash(
    reconstructed: dict[str, float],
    snapshot_cash: dict[str, float] | None,
    as_of_date: date,
    account_registrations: dict[str, str],
    tolerance: float = _DEFAULT_TOLERANCE,
) -> list[CashBalance]:
    """
    Pair reconstructed vs snapshot per account into CashBalance rows (one per
    account, sorted). CashBalance.drift surfaces mismatches beyond `tolerance`
    for the Run Log; snapshot is None when no Holdings CSV arrived this run.

    `account_registrations` (account_number -> registration) is required to fill
    each row's registration and to pick its cash_account (IIAXX vs sweep).
    """
    snapshot_cash = snapshot_cash or {}
    balances: list[CashBalance] = []

    for account in sorted(reconstructed.keys() | snapshot_cash.keys()):
        registration = account_registrations.get(account, "")
        balances.append(CashBalance(
            account_number=account,
            account_registration=registration,
            cash_account=cash_account_for(registration),
            reconstructed=round(reconstructed.get(account, 0.0), 2),
            snapshot=snapshot_cash.get(account),
            as_of_date=as_of_date,
        ))

    return balances
