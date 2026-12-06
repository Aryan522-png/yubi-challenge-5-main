"""Compliance layer. Three independent lines of defence:

1. `evaluate`     - fast float rule engine (used by the Gate and repair triggers)
2. `Gate`         - the ONLY component able to mint an `Approval`; ledger commits
                    refuse anything without one (fail-closed)
3. `exact_audit`  - separate integer (parts-per-million) re-implementation used for
                    the end-of-day audit; no floats, no shared code with (1).
"""
from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .ledger import CostModel, apply_basket
from .models import (AC, IPS, LIQUID_CLASSES, POSITION_CAP_EXEMPT, REBALANCE, REPAIR,
                     Asset, Basket, Portfolio)

EPS = 1e-9
PPM = 1_000_000


@dataclass(frozen=True)
class Violation:
    rule: str
    subject: str
    value: float
    limit: float
    excess: float          # >0, magnitude of the breach

    @property
    def key(self) -> Tuple[str, str]:
        return (self.rule, self.subject)


def _v(rule, subject, value, limit, excess=None):
    return Violation(rule, subject, value, limit,
                     abs(value - limit) if excess is None else excess)


def evaluate(pf: Portfolio, px: Dict[str, int], ips: IPS,
             uni: Dict[str, Asset]) -> List[Violation]:
    out: List[Violation] = []
    if pf.cash < 0:
        out.append(_v("NO_LEVERAGE", "CASH", pf.cash, 0))
    nav = pf.cash
    vals: Dict[str, int] = {}
    for a, q in pf.holdings.items():
        if q < 0:
            out.append(_v("NO_SHORT", a, q, 0))
        elif q > 0:
            vals[a] = q * px[a]
            nav += vals[a]
    if not vals and pf.cash == 0:      # unfunded account: trivially compliant
        return out
    if nav <= 0:
        return out + [_v("NAV_NONPOSITIVE", "PORTFOLIO", nav, 1)]
    cls_w: Dict[AC, float] = defaultdict(float)
    sec_w: Dict[str, float] = defaultdict(float)
    cls_w[AC.CASH] = max(pf.cash, 0) / nav
    for a, val in vals.items():
        A, w = uni[a], val / nav
        if A.risk > ips.risk_tolerance:
            out.append(_v("SUITABILITY_RISK", a, A.risk, ips.risk_tolerance))
        if (a in ips.excluded_assets or A.cls in ips.excluded_classes
                or (A.sector and A.sector in ips.excluded_sectors)):
            out.append(_v("EXCLUSION", a, 1, 0, 1.0))
        if A.cls == AC.CORP_BOND and A.quality > ips.max_quality_no:
            out.append(_v("CREDIT_QUALITY", a, A.quality, ips.max_quality_no))
        if A.cls not in POSITION_CAP_EXEMPT and w > ips.max_position + EPS:
            out.append(_v("POSITION_CAP", a, w, ips.max_position))
        cls_w[A.cls] += w
        if A.cls == AC.EQUITY:
            sec_w[A.sector] += w
    for s, w in sec_w.items():
        if w > ips.max_sector + EPS:
            out.append(_v("SECTOR_CAP", s, w, ips.max_sector))
    for c, (lo, hi) in ips.bands.items():
        w = cls_w.get(c, 0.0)
        if w > hi + EPS:
            out.append(_v("CLASS_BAND_MAX", c.value, w, hi))
        elif w < lo - EPS:
            out.append(_v("CLASS_BAND_MIN", c.value, w, lo))
    liq = sum(cls_w.get(c, 0.0) for c in LIQUID_CLASSES)
    if liq < ips.min_liquid - EPS:
        out.append(_v("LIQUIDITY_BUFFER", "PORTFOLIO", liq, ips.min_liquid))
    return out


# ----------------------------------------------------------------------------
# Independent exact auditor (integers only)
# ----------------------------------------------------------------------------
def _ppm(x: float) -> int:
    return round(x * PPM)


def exact_audit(pf: Portfolio, px: Dict[str, int], ips: IPS,
                uni: Dict[str, Asset]) -> List[str]:
    """Return rule names breached, using exact integer cross-multiplication.

    A weight w = val/nav breaches a cap c iff val*1e6 > ppm(c)*nav. No rounding.
    """
    bad: List[str] = []
    if pf.cash < 0:
        bad.append("NO_LEVERAGE")
    held = {a: q for a, q in pf.holdings.items() if q != 0}
    if any(q < 0 for q in held.values()):
        bad.append("NO_SHORT")
    nav = pf.cash + sum(q * px[a] for a, q in held.items())
    if not held and pf.cash == 0:      # unfunded account: trivially compliant
        return bad
    if nav <= 0:
        return bad + ["NAV_NONPOSITIVE"]
    cls_val: Dict[AC, int] = defaultdict(int)
    sec_val: Dict[str, int] = defaultdict(int)
    cls_val[AC.CASH] += pf.cash
    for a, q in held.items():
        A, val = uni[a], q * px[a]
        if not ips.eligible(A):
            bad.append("UNSUITABLE_HOLDING")
        if A.cls not in POSITION_CAP_EXEMPT and val * PPM > _ppm(ips.max_position) * nav:
            bad.append("POSITION_CAP")
        cls_val[A.cls] += val
        if A.cls == AC.EQUITY:
            sec_val[A.sector] += val
    if any(v * PPM > _ppm(ips.max_sector) * nav for v in sec_val.values()):
        bad.append("SECTOR_CAP")
    for c, (lo, hi) in ips.bands.items():
        v = cls_val.get(c, 0)
        if v * PPM > _ppm(hi) * nav or v * PPM < _ppm(lo) * nav:
            bad.append("CLASS_BAND")
    if sum(cls_val.get(c, 0) for c in LIQUID_CLASSES) * PPM < _ppm(ips.min_liquid) * nav:
        bad.append("LIQUIDITY_BUFFER")
    return bad


# ----------------------------------------------------------------------------
# Gate
# ----------------------------------------------------------------------------
_TOKEN = object()


@dataclass(frozen=True)
class Approval:
    basket: Basket
    new_pf: Portfolio
    fees: int
    sold: int
    _tok: object = field(repr=False, default=None)


@dataclass(frozen=True)
class Rejection:
    reasons: Tuple[str, ...]


class Gate:
    """Pre-trade compliance. Fail-closed: anything not provably safe is rejected."""

    MIN_ACCOUNT = 10 ** 8          # INR 10 lakh: below this integer lots make repair impossible
    BUFFER = 0.00125               # admission buffer inside every hard limit (non-repair trades)

    def __init__(self, uni: Dict[str, Asset], costs: CostModel,
                 participation: float = 0.05):
        self.uni, self.costs, self.participation = uni, costs, participation
        self.stats = defaultdict(int)
        self.latency_us: List[float] = []

    def review(self, pf: Portfolio, basket: Basket, px: Dict[str, int], ips: IPS,
               recent_sold: int = 0):
        t0 = time.perf_counter()
        res = self._review(pf, basket, px, ips, recent_sold)
        self.latency_us.append((time.perf_counter() - t0) * 1e6)
        if isinstance(res, Rejection):
            self.stats["rejected"] += 1
            for r in res.reasons:
                self.stats["rej:" + r] += 1
        else:
            self.stats["approved"] += 1
        return res

    def _review(self, pf, basket, px, ips, recent_sold):
        nav = pf.nav(px)
        seen = set()
        for o in basket.orders:
            A = self.uni.get(o.asset_id)
            if A is None or o.qty == 0 or not isinstance(o.qty, int):
                return Rejection(("MALFORMED_ORDER",))
            if o.asset_id in seen:
                return Rejection(("DUPLICATE_ORDER",))
            seen.add(o.asset_id)
            if o.qty > 0 and not ips.eligible(A):
                return Rejection(("UNSUITABLE_BUY",))
            if abs(o.qty) * px[o.asset_id] > self.participation * A.adv:
                return Rejection(("PARTICIPATION",))
        new, fees, sold = apply_basket(pf, basket, px, self.uni, self.costs)
        if new.cash < 0 or any(q < 0 for q in new.holdings.values()):
            return Rejection(("CASH_OR_SHORT",))
        if basket.flow != 0 and new.nav(px) < self.MIN_ACCOUNT:
            return Rejection(("BELOW_MIN_ACCOUNT",))
        if basket.purpose == REBALANCE and nav > 0 and \
                recent_sold + sold > ips.turnover_cap * nav:
            return Rejection(("TURNOVER_CAP",))
        before = {v.key: v for v in evaluate(pf, px, ips, self.uni)}
        worse = [v for v in evaluate(new, px, ips, self.uni)
                 if v.key not in before or v.excess > before[v.key].excess + 1e-12]
        if worse:
            return Rejection(tuple(sorted({v.rule for v in worse})))
        if basket.purpose != REPAIR:
            # admission control: never END a discretionary trade inside the buffer zone
            tight = ips.tightened(self.BUFFER)
            bt = {v.key: v for v in evaluate(pf, px, tight, self.uni)}
            wt = [v for v in evaluate(new, px, tight, self.uni)
                  if v.key not in bt or v.excess > bt[v.key].excess + 1e-12]
            if wt:
                return Rejection(("BUFFER_" + wt[0].rule,))
        return Approval(basket, new, fees, sold, _TOKEN)


def is_valid_approval(ap) -> bool:
    return isinstance(ap, Approval) and ap._tok is _TOKEN
