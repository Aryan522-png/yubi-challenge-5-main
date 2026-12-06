"""Orchestrator: two-year, 50-client managed-account simulation.

policy="managed"    full system (constructor + risk + gate + same-close repair)
policy="unguarded"  same alpha/risk agents but NO compliance layer (baseline)
policy="naive"      IPS-blind momentum chaser, no compliance layer (baseline)
"""
from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import replace
from typing import Dict, List, Optional

from .agents import AnalystAgent, ExecutionAgent, RiskAgent, Signals
from .auditlog import AuditLog
from .clients import Client, make_clients, schedule_events
from .compliance import Gate, Rejection, evaluate, exact_audit, is_valid_approval
from .construct import InfeasibleIPS, construct
from .ledger import CostModel, apply_basket
from .market import RF_DAILY, Market, build_universe
from .models import (DERISK, FUNDING, IPS_CHANGE, REBALANCE, REPAIR, Asset, Basket)

PARTICIPATION = 0.05


def perf_metrics(r: List[float]) -> dict:
    n = len(r)
    mu = sum(r) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in r) / (n - 1)) if n > 1 else 0.0
    cum = peak = 1.0
    mdd = 0.0
    for x in r:
        cum *= 1 + x
        peak = max(peak, cum)
        mdd = max(mdd, 1 - cum / peak)
    return {"ann_return": cum ** (252 / n) - 1, "ann_vol": sd * math.sqrt(252),
            "sharpe": (mu - RF_DAILY) / sd * math.sqrt(252) if sd else 0.0,
            "max_dd": mdd}


class Simulation:
    def __init__(self, n_clients: int = 50, days: int = 504, seed: int = 7,
                 policy: str = "managed", universe: Optional[Dict[str, Asset]] = None,
                 stress: bool = True, events: bool = True):
        assert policy in ("managed", "unguarded", "naive")
        self.policy, self.days = policy, days
        self.uni = universe or build_universe()
        self.market = Market(self.uni, seed, stress)
        self.costs = CostModel()
        self.analyst = AnalystAgent(self.uni)
        self.exec = ExecutionAgent(self.uni, self.costs, PARTICIPATION)
        self.gate = Gate(self.uni, self.costs, PARTICIPATION)
        self.clients: List[Client] = make_clients(n_clients, seed, self.uni)
        self.events = schedule_events(self.clients, days, seed, self.uni) if events else {}
        self.by_id = {c.id: c for c in self.clients}
        self.log = AuditLog()
        self.breaches: list = []
        self.identity_errors = 0
        self.stats: Counter = Counter()
        self.nav_series: List[int] = []
        self.wall = 0.0

    # ------------------------------------------------------------------ targets
    def _target(self, c: Client, sig: Signals, ips):
        if self.policy == "naive":
            top = sorted(sig.mom, key=lambda a: -sig.mom[a])[:8]
            w = {a: 0.98 / 8 for a in top}
            w["CASH"] = 0.02
            return w, 0.0
        return construct(ips, self.uni, sig.score, c.risk.derisk)

    # -------------------------------------------------------------------- trade
    def _trade(self, c: Client, purpose: str, flow: int, px, day: int, sig: Signals,
               ips=None, require_clean: bool = False):
        ips = ips or c.ips
        try:
            w, m = self._target(c, sig, ips)
        except InfeasibleIPS:
            self.log.append(ev="INFEASIBLE", client=c.id, day=day, purpose=purpose)
            self.stats["infeasible"] += 1
            return None
        if self.policy == "managed" and ips is c.ips:
            c.margin = m
        for mt in ((0.0025, 0.0) if purpose == REBALANCE else (0.0,)):
            basket = self.exec.plan(c.pf, w, px, flow, purpose, mt)
            if not basket.orders and flow == 0:
                continue
            if self.policy == "managed":
                res = self.gate.review(c.pf, basket, px, ips, c.ledger.rolling_sold(day))
                if isinstance(res, Rejection):
                    self.log.append(ev="REJECTED", client=c.id, day=day, purpose=purpose,
                                    reasons=res.reasons)
                    self.stats["rejected:" + purpose] += 1
                    continue
                assert is_valid_approval(res)
                new_pf, fees, sold = res.new_pf, res.fees, res.sold
            else:
                new_pf, fees, sold = apply_basket(c.pf, basket, px, self.uni, self.costs)
                if new_pf.cash < 0 or any(q < 0 for q in new_pf.holdings.values()):
                    continue
            if require_clean and evaluate(new_pf, px, ips, self.uni):
                self.stats["rejected:" + purpose] += 1
                continue
            self._commit(c, basket, new_pf, fees, sold, day, ips)
            return basket
        return None

    def _commit(self, c: Client, basket: Basket, new_pf, fees: int, sold: int,
                day: int, ips) -> None:
        for o in basket.orders:               # independent suitability measurement
            if o.qty > 0 and not ips.eligible(self.uni[o.asset_id]):
                c.unsuitable_trades += 1
        c.pf = new_pf
        L = c.ledger
        L.fees += fees
        if basket.flow > 0:
            L.contributions += basket.flow
        elif basket.flow < 0:
            L.withdrawals += -basket.flow
        c.flow_today += basket.flow
        if sold and basket.purpose == REBALANCE:
            L.turnover_log.append((day, sold))
        self.stats["trade:" + basket.purpose] += 1
        self.stats["orders"] += len(basket.orders)
        self.log.append(ev="TRADE", client=c.id, day=day, purpose=basket.purpose,
                        orders=[(o.asset_id, o.qty) for o in basket.orders],
                        flow=basket.flow, fees=fees)

    # ------------------------------------------------------------------- events
    def _handle_flow(self, c: Client, amount: int, px, day: int, sig: Signals) -> None:
        for k in (1, 2, 4):
            flow = int(amount / k)
            if flow and self._trade(c, FUNDING, flow, px, day, sig):
                if k > 1:
                    self.log.append(ev="FLOW_PARTIAL", client=c.id, day=day, asked=amount, done=flow)
                return
        c.flows_declined += 1
        self.log.append(ev="FLOW_DECLINED", client=c.id, day=day, amount=amount)

    def _try_ips(self, c: Client, px, day: int, sig: Signals) -> None:
        new = c.pending_ips
        if self.policy != "managed":                    # baselines adopt blindly
            c.ips, c.pending_ips = new, None
            return
        if not evaluate(c.pf, px, new, self.uni):       # already compliant: adopt
            c.ips, c.pending_ips = new, None
            self.log.append(ev="IPS_ADOPTED", client=c.id, day=day, trades=0)
            return
        if self._trade(c, IPS_CHANGE, 0, px, day, sig, ips=new, require_clean=True):
            c.ips, c.pending_ips = new, None
            self.log.append(ev="IPS_ADOPTED", client=c.id, day=day, trades=1)
        else:
            c.ips_deferrals += 1
            self.log.append(ev="IPS_DEFERRED", client=c.id, day=day)

    # --------------------------------------------------------------------- days
    def initialise(self) -> None:
        px = self.market.px()
        self.analyst.update(self.market)
        sig = self.analyst.signals(self.market)
        for c in self.clients:
            c.flow_today = 0
            self._handle_flow(c, c.initial, px, 0, sig)
            c.prev_nav = c.pf.nav(px)
        self._eod(0, px, record_returns=False)

    def step(self) -> None:
        px_prev = self.market.px()
        px = self.market.advance()
        day = self.market.day
        self.analyst.update(self.market)
        sig = self.analyst.signals(self.market)
        for c in self.clients:
            self._client_day(c, day, px_prev, px, sig)
        self._eod(day, px)

    def _client_day(self, c: Client, day: int, px_prev, px, sig: Signals) -> None:
        pf, L = c.pf, c.ledger
        L.price_pnl += sum(q * (px[a] - px_prev[a]) for a, q in pf.holdings.items())
        interest = round(pf.cash * RF_DAILY)
        pf.cash += interest
        L.interest += interest
        nav_pre = pf.nav(px)
        c.flow_today = 0
        before = c.risk.derisk
        RiskAgent.update(c, nav_pre / c.prev_nav - 1 if c.prev_nav > 0 else 0.0,
                         sig.mkt_vol, day)
        amounts: List[int] = []
        if c.contrib and day % 21 == c.contrib_off:
            amounts.append(c.contrib)
        for cid, kind, payload in self.events.get(day, ()):
            if cid != c.id:
                continue
            if kind == "WITHDRAW":
                amounts.append(-int(payload * nav_pre))
            else:
                c.pending_ips = payload
        if c.pending_ips is not None:
            self._try_ips(c, px, day, sig)
        traded = False
        if self.policy == "managed":
            if evaluate(c.pf, px, c.ips.tightened(c.margin / 2), self.uni):
                c.repairs += 1
                if self._trade(c, REPAIR, 0, px, day, sig):
                    traded = True
                else:
                    self.log.append(ev="REPAIR_FAILED", client=c.id, day=day)
        for a in amounts:
            self._handle_flow(c, a, px, day, sig)
        if not traded:
            if c.risk.derisk != before:
                self._trade(c, DERISK, 0, px, day, sig)
            elif day % 21 == c.reb_off:
                self._trade(c, REBALANCE, 0, px, day, sig)

    def _eod(self, day: int, px, record_returns: bool = True) -> None:
        nbad, total = 0, 0
        for c in self.clients:
            bad = exact_audit(c.pf, px, c.ips, self.uni)
            if bad:
                nbad += 1
                self.breaches.append((day, c.id, tuple(sorted(set(bad)))))
            nav = c.pf.nav(px)
            if c.ledger.expected_nav() != nav:
                self.identity_errors += 1
            if record_returns and c.prev_nav > 0:
                c.twr.append((nav - c.flow_today) / c.prev_nav - 1)
            c.prev_nav = nav
            total += nav
        self.nav_series.append(total)
        self.log.append(ev="EOD", day=day, clients_in_breach=nbad, total_nav=total)

    def run(self) -> "Simulation":
        t0 = time.perf_counter()
        self.initialise()
        for _ in range(self.days):
            self.step()
        self.wall = time.perf_counter() - t0
        return self

    # ------------------------------------------------------------------ results
    def results(self) -> dict:
        per = [perf_metrics(c.twr) for c in self.clients if c.twr]
        agg = {k: sum(p[k] for p in per) / len(per) for k in per[0]}
        lat = sorted(self.gate.latency_us)
        pct = lambda p: lat[min(len(lat) - 1, int(p * len(lat)))] if lat else 0.0
        return {
            "policy": self.policy, "clients": len(self.clients), "days": self.days,
            "mean_metrics": agg,
            "client_days": len(self.clients) * self.days,
            "breach_client_days": len(self.breaches),
            "clients_ever_in_breach": len({b[1] for b in self.breaches}),
            "unsuitable_trades": sum(c.unsuitable_trades for c in self.clients),
            "ledger_identity_errors": self.identity_errors,
            "negative_cash_clients": sum(1 for c in self.clients if c.pf.cash < 0),
            "trades": {k: v for k, v in self.stats.items() if k.startswith("trade:")},
            "orders": self.stats["orders"],
            "gate": {"approved": self.gate.stats["approved"],
                     "rejected": self.gate.stats["rejected"],
                     "p50_us": pct(.5), "p99_us": pct(.99)},
            "repairs_triggered": sum(c.repairs for c in self.clients),
            "flows_declined": sum(c.flows_declined for c in self.clients),
            "ips_deferrals": sum(c.ips_deferrals for c in self.clients),
            "wall_seconds": self.wall,
            "client_days_per_sec": len(self.clients) * self.days / self.wall if self.wall else 0,
            "audit_chain_ok": AuditLog.verify(self.log.records),
            "audit_events": len(self.log.records),
        }
