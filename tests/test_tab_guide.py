"""Drift guard + content checks for portfolio/sheets/tab_guide.py (Phase 22).

The core guarantee: TAB_GUIDE documents EXACTLY the tabs the engine writes
(WRITTEN_TABS, derived from CANONICAL_TAB_ORDER in writer.py). Adding, removing,
or renaming a written tab without updating the guide fails here — the Instructions
tab cannot silently drift from the code.
"""

from portfolio.sheets.tab_guide import KINDS, TAB_GUIDE, TabDoc
from portfolio.sheets.writer import (
    CANONICAL_TAB_ORDER,
    HIDDEN_TABS,
    WRITTEN_TABS,
    _instructions_grid,
)


def test_guide_covers_exactly_the_written_tabs():
    assert {d.tab for d in TAB_GUIDE} == set(WRITTEN_TABS)


def test_guide_order_matches_canonical_tab_order():
    assert [d.tab for d in TAB_GUIDE] == CANONICAL_TAB_ORDER


def test_guide_has_no_duplicate_tabs():
    tabs = [d.tab for d in TAB_GUIDE]
    assert len(tabs) == len(set(tabs))


def test_guide_kinds_are_valid_and_hidden_matches_writer():
    assert all(d.kind in KINDS for d in TAB_GUIDE)
    assert {d.tab for d in TAB_GUIDE if d.kind == "hidden"} == set(HIDDEN_TABS)


def test_guide_english_always_present():
    # EN is authored in-code and mandatory; ZH may be a placeholder.
    assert all(d.en.strip() for d in TAB_GUIDE)


def test_empty_zh_placeholder_renders_and_passes():
    # Spec: tests must NOT fail on empty zh — the guard is about tab coverage only.
    stripped = [TabDoc(tab=d.tab, kind=d.kind, en=d.en, zh="") for d in TAB_GUIDE]
    assert {d.tab for d in stripped} == set(WRITTEN_TABS)
    rows, bold = _instructions_grid(stripped)
    text = "\n".join(r[0] for r in rows)
    for d in stripped:
        assert d.tab in text
    assert bold
