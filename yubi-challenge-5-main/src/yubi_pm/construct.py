"""Target construction: weights that satisfy every IPS constraint BY CONSTRUCTION.

Two-level scheme
  1. class budgets  : water-filling  w_c = clip(anchor_c + lambda, lo_c, hi_c),
                      solved separately for the liquid group (sum >= min_liquid)
                      and the risk group, so group totals are feasible first.
  2. within class   : score-proportional allocation with per-name and per-sector
                      caps (iterative saturation; terminates in <= N+S rounds).
Raises InfeasibleIPS rather than ever returning a violating target.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Sequence, Tuple

from .models import AC, IPS, LIQUID_CLASSES, POSITION_CAP_EXEMPT, Asset

RISK_CLASSES = tuple(c for c in AC if c not in LIQUID_CLASSES)

_ANCHOR = {   # strategic class weights by risk tolerance (growth profile)
    1: {AC.CASH: .05, AC.MMF: .30, AC.SOVEREIGN: .65},
    2: {AC.CASH: .04, AC.MMF: .20, AC.SOVEREIGN: .45, AC.CORP_BOND: .31},
    3: {AC.CASH: .03, AC.MMF: .10, AC.SOVEREIGN: .27, AC.CORP_BOND: .20,
        AC.EQUITY: .33, AC.GOLD: .07},
    4: {AC.CASH: .02, AC.MMF: .05, AC.SOVEREIGN: .15, AC.CORP_BOND: .18,
        AC.EQUITY: .45, AC.REIT: .07, AC.GOLD: .06, AC.CRYPTO: .02},
    5: {AC.CASH: .02, AC.MMF: .03, AC.SOVEREIGN: .08, AC.CORP_BOND: .12,
        AC.EQUITY: .60, AC.REIT: .06, AC.GOLD: .06, AC.CRYPTO: .05},
}
_DEFENSIVE = {AC.CASH: .05, AC.MMF: .25, AC.SOVEREIGN: .55, AC.CORP_BOND: .15}


class InfeasibleIPS(Exception):
    pass


def anchor_for(tol: int, derisk: bool) -> Dict[AC, float]:
    return dict(_DEFENSIVE if derisk else _ANCHOR[tol])


def _waterfill(anchor, lo, hi, total) -> Dict[AC, float]:
    cls = list(lo)
    if sum(lo.values()) > total + 1e-12 or sum(hi.values()) < total - 1e-12:
        raise InfeasibleIPS("group total outside band sums")
    a, b = -2.0, 2.0
    for _ in range(80):
        lam = (a + b) / 2
        s = sum(min(hi[c], max(lo[c], anchor.get(c, 0.0) + lam)) for c in cls)
        a, b = (lam, b) if s < total else (a, lam)
    w = {c: min(hi[c], max(lo[c], anchor.get(c, 0.0) + b)) for c in cls}
    # exact residual fix on classes with slack
    resid = total - sum(w.values())
    for c in sorted(cls, key=lambda k: -(hi[k] - w[k] if resid > 0 else w[k] - lo[k])):
        room = (hi[c] - w[c]) if resid > 0 else (w[c] - lo[c])
        step = min(abs(resid), room) * (1 if resid > 0 else -1)
        w[c] += step
        resid -= step
        if abs(resid) < 1e-15:
            break
    return w


def allocate(total: float, assets: Sequence[Asset], score: Dict[str, float],
             pos_cap: float, sector_cap: float | None = None) -> Dict[str, float]:
    w = {a.id: 0.0 for a in assets}
    sec_used: Dict[str, float] = defaultdict(float)
    active = list(assets)
    remaining = total
    for _ in range(2 * len(assets) + 5):
        if remaining <= 1e-15:
            break
        act = []
        for a in active:
            room = pos_cap - w[a.id]
            if sector_cap is not None:
                room = min(room, sector_cap - sec_used[a.sector])
            if room > 1e-15:
                act.append(a)
        active = act
        if not active:
            break
        S = sum(score[a.id] for a in active)
        prop = {a.id: remaining * score[a.id] / S for a in active}
        alpha = 1.0
        for a in active:
            if prop[a.id] > 0:
                alpha = min(alpha, (pos_cap - w[a.id]) / prop[a.id])
        if sector_cap is not None:
            sp: Dict[str, float] = defaultdict(float)
            for a in active:
                sp[a.sector] += prop[a.id]
            for s, p in sp.items():
                if p > 0:
                    alpha = min(alpha, (sector_cap - sec_used[s]) / p)
        alpha = max(alpha, 0.0)
        for a in active:
            d = alpha * prop[a.id]
            w[a.id] += d
            sec_used[a.sector] += d
        remaining -= alpha * remaining
    if remaining > 1e-9:
        raise InfeasibleIPS("cannot place %.6f within caps" % remaining)
    return w


def _construct_once(ips: IPS, uni: Dict[str, Asset], score: Dict[str, float],
                    derisk: bool) -> Dict[str, float]:
    elig: Dict[AC, List[Asset]] = defaultdict(list)
    for a in uni.values():
        if ips.eligible(a):
            elig[a.cls].append(a)
    lo: Dict[AC, float] = {}
    hi: Dict[AC, float] = {}
    for c in AC:
        blo, bhi = ips.bands.get(c, (0.0, 0.0))
        assets = elig.get(c, [])
        if c == AC.CASH:
            cap = 1.0
        elif not assets:
            cap = 0.0
        elif c in POSITION_CAP_EXEMPT:
            cap = 1.0
        elif c == AC.EQUITY:
            n_sec: Dict[str, int] = defaultdict(int)
            for a in assets:
                n_sec[a.sector] += 1
            cap = sum(min(ips.max_sector, n * ips.max_position) for n in n_sec.values())
        else:
            cap = len(assets) * ips.max_position
        lo[c], hi[c] = blo, min(bhi, cap)
        if lo[c] > hi[c] + 1e-12:
            raise InfeasibleIPS("class %s: min %.4f > capacity %.4f" % (c.value, blo, hi[c]))
    liq_lo, liq_hi = sum(lo[c] for c in LIQUID_CLASSES), sum(hi[c] for c in LIQUID_CLASSES)
    rk_lo, rk_hi = sum(lo[c] for c in RISK_CLASSES), sum(hi[c] for c in RISK_CLASSES)
    t_lo = max(ips.min_liquid, liq_lo, 1 - rk_hi)
    t_hi = min(liq_hi, 1 - rk_lo)
    if t_lo > t_hi + 1e-12:
        raise InfeasibleIPS("liquidity/risk group totals infeasible")
    anchor = anchor_for(ips.risk_tolerance, derisk)
    t_liq = min(t_hi, max(t_lo, sum(anchor.get(c, 0.0) for c in LIQUID_CLASSES)))
    cw = _waterfill(anchor, {c: lo[c] for c in LIQUID_CLASSES},
                    {c: hi[c] for c in LIQUID_CLASSES}, t_liq)
    cw.update(_waterfill(anchor, {c: lo[c] for c in RISK_CLASSES},
                         {c: hi[c] for c in RISK_CLASSES}, 1 - t_liq))
    out: Dict[str, float] = {}
    for c in AC:
        if c == AC.CASH:
            continue
        if cw[c] <= 0:
            continue
        pc = 1.0 if c in POSITION_CAP_EXEMPT else ips.max_position
        out.update(allocate(cw[c], elig[c], score, pc,
                            ips.max_sector if c == AC.EQUITY else None))
    out["CASH"] = 1.0 - sum(out.values())
    return out


def construct(ips: IPS, uni: Dict[str, Asset], score: Dict[str, float],
              derisk: bool = False, margins: Sequence[float] = (0.01, 0.005, 0.0)
              ) -> Tuple[Dict[str, float], float]:
    """Try progressively smaller safety margins; never return an infeasible target.
    Returns (weights incl. 'CASH', margin_used)."""
    last = None
    for m in margins:
        try:
            return _construct_once(ips.tightened(m) if m else ips, uni, score, derisk), m
        except InfeasibleIPS as e:   # noqa: PERF203
            last = e
    raise InfeasibleIPS(str(last))
