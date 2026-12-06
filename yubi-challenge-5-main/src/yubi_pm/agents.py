"""Specialised agents. Each is a small deterministic component with one job:

AnalystAgent    market data -> per-asset scores (momentum z-score, EWMA vol)
RiskAgent       per-client drawdown / market-vol state machine -> de-risk flag
ExecutionAgent  target weights -> integer-unit atomic basket (sells fund buys)
(The constructor in construct.py is the allocation agent; compliance.Gate is the
compliance agent and holds veto power over every basket.)
"""
from __future__ import annotations

import math
from typing import Dict, List

from .clients import Client
from .ledger import CostModel
from .market import Market, SIG_M
from .models import AC, Asset, Basket, Order, Portfolio

LAM = 0.94
DD_LIMIT = {1: .03, 2: .05, 3: .08, 4: .12, 5: .18}
MKT_VOL_ON, MKT_VOL_OFF = 0.30, 0.22


class Signals:
    def __init__(self, score: Dict[str, float], mkt_vol: float, mom: Dict[str, float]):
        self.score, self.mkt_vol, self.mom = score, mkt_vol, mom


class AnalystAgent:
    def __init__(self, uni: Dict[str, Asset]):
        self.uni = uni
        self.var = {a: A.vol ** 2 / 252 for a, A in uni.items()}
        self.mkt_var = SIG_M ** 2 / 252
        self.eq = [a for a, A in uni.items() if A.cls == AC.EQUITY]

    def update(self, m: Market) -> None:
        if m.day == 0:
            return
        rets = {}
        for a, s in m.series.items():
            r = math.log(s[-1] / s[-2])
            rets[a] = r
            self.var[a] = LAM * self.var[a] + (1 - LAM) * r * r
        rm = sum(rets[a] for a in self.eq) / len(self.eq)
        self.mkt_var = LAM * self.mkt_var + (1 - LAM) * rm * rm

    def signals(self, m: Market) -> Signals:
        d = m.day
        L = min(126, d)
        mom = {a: (s[d] / s[d - L] - 1.0) if L > 0 else 0.0 for a, s in m.series.items()}
        z: Dict[str, float] = {}
        by_cls: Dict[AC, List[str]] = {}
        for a, A in self.uni.items():
            by_cls.setdefault(A.cls, []).append(a)
        for ids in by_cls.values():
            if len(ids) < 3:
                z.update({a: 0.0 for a in ids})
                continue
            mu = sum(mom[a] for a in ids) / len(ids)
            sd = math.sqrt(sum((mom[a] - mu) ** 2 for a in ids) / len(ids))
            for a in ids:
                z[a] = 0.0 if sd < 1e-9 else (mom[a] - mu) / sd
        score = {}
        for a in self.uni:
            vol = max(math.sqrt(self.var[a] * 252), 0.005)
            score[a] = (1 + 0.25 * max(-2.0, min(2.0, z[a]))) / math.sqrt(vol)
        return Signals(score, math.sqrt(self.mkt_var * 252), mom)


class RiskAgent:
    """Hysteresis state machine: enter de-risk on drawdown or market-vol spike."""

    @staticmethod
    def update(c: Client, day_ret: float, mkt_vol: float, day: int) -> bool:
        s = c.risk
        s.idx *= 1 + day_ret
        s.peak = max(s.peak, s.idx)
        dd = 1 - s.idx / s.peak
        if not s.derisk:
            if dd > DD_LIMIT[c.tol] or mkt_vol > MKT_VOL_ON:
                s.derisk, s.entered = True, day
        elif day - s.entered >= 10 and mkt_vol < MKT_VOL_OFF and dd < DD_LIMIT[c.tol]:
            s.derisk = False
            s.peak = s.idx            # re-base the drawdown clock
        return s.derisk


class ExecutionAgent:
    def __init__(self, uni: Dict[str, Asset], costs: CostModel, participation: float):
        self.uni, self.costs, self.part = uni, costs, participation

    def plan(self, pf: Portfolio, weights: Dict[str, float], px: Dict[str, int],
             flow: int, purpose: str, min_trade_frac: float = 0.0) -> Basket:
        nav = pf.nav(px)
        nav_post = nav + flow
        base = nav_post - math.ceil(0.002 * max(nav_post, 0))   # fee reserve
        desired = {a: int(w * base // px[a]) for a, w in weights.items()
                   if a != "CASH" and w > 0 and base > 0}
        orders: Dict[str, int] = {}
        for a in set(desired) | set(pf.holdings):
            cur, want = pf.holdings.get(a, 0), desired.get(a, 0)
            d = want - cur
            if d == 0:
                continue
            maxq = int(self.part * 0.999 * self.uni[a].adv // px[a])
            d = max(-maxq, min(maxq, d))
            if (min_trade_frac and want > 0 and cur > 0
                    and abs(d) * px[a] < min_trade_frac * nav):
                continue
            if d:
                orders[a] = d
        fee = lambda a, q: self.costs.fee(self.uni[a], abs(q) * px[a])
        proceeds = sum(-q * px[a] - 0 for a, q in orders.items() if q < 0)
        fee_s = sum(fee(a, q) for a, q in orders.items() if q < 0)
        avail = pf.cash + flow + proceeds - fee_s
        buys = {a: q for a, q in orders.items() if q > 0}
        cost = sum(q * px[a] + fee(a, q) for a, q in buys.items())
        if cost > avail:
            k = max(avail, 0) / cost * 0.999
            buys = {a: int(q * k) for a, q in buys.items()}
            buys = {a: q for a, q in buys.items() if q > 0}
        final = {a: q for a, q in orders.items() if q < 0}
        final.update(buys)
        return Basket(pf.client_id, tuple(Order(a, q) for a, q in sorted(final.items())),
                      flow, purpose)
