"""50 synthetic clients with heterogeneous hard constraints and life events."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Tuple

from .construct import InfeasibleIPS, construct
from .ledger import ClientLedger
from .models import AC, IPS, Asset, Portfolio

_POS = {1: .15, 2: .12, 3: .12, 4: .15, 5: .15}
_SEC = {1: .30, 2: .25, 3: .25, 4: .30, 5: .35}
_LIQ = {1: .90, 2: .30, 3: .20, 4: .10, 5: .05}
_QUAL = {1: 4, 2: 4, 3: 7, 4: 7, 5: 10}
_Z = (0.0, 0.0)
_BANDS = {
    1: {AC.CASH: (.02, .30), AC.MMF: (0, .60), AC.SOVEREIGN: (.20, .95), AC.CORP_BOND: _Z,
        AC.EQUITY: _Z, AC.REIT: _Z, AC.GOLD: _Z, AC.CRYPTO: _Z},
    2: {AC.CASH: (.02, .25), AC.MMF: (0, .40), AC.SOVEREIGN: (.10, .80), AC.CORP_BOND: (0, .45),
        AC.EQUITY: _Z, AC.REIT: _Z, AC.GOLD: _Z, AC.CRYPTO: _Z},
    3: {AC.CASH: (.02, .20), AC.MMF: (0, .30), AC.SOVEREIGN: (.05, .60), AC.CORP_BOND: (0, .40),
        AC.EQUITY: (.15, .55), AC.REIT: _Z, AC.GOLD: (0, .10), AC.CRYPTO: _Z},
    4: {AC.CASH: (.02, .15), AC.MMF: (0, .20), AC.SOVEREIGN: (0, .40), AC.CORP_BOND: (0, .35),
        AC.EQUITY: (.30, .75), AC.REIT: (0, .15), AC.GOLD: (0, .12), AC.CRYPTO: (0, .03)},
    5: {AC.CASH: (.02, .15), AC.MMF: (0, .15), AC.SOVEREIGN: (0, .30), AC.CORP_BOND: (0, .30),
        AC.EQUITY: (.40, .85), AC.REIT: (0, .15), AC.GOLD: (0, .15), AC.CRYPTO: (0, .07)},
}


def make_ips(tol: int, extras: dict) -> IPS:
    liq = min(_LIQ[tol] + extras.get("liq_extra", 0.0), 0.60 if tol >= 3 else _LIQ[tol])
    return IPS(risk_tolerance=tol, max_position=_POS[tol], max_sector=_SEC[tol],
               bands=dict(_BANDS[tol]), min_liquid=liq, max_quality_no=_QUAL[tol],
               excluded_assets=frozenset(extras.get("assets", ())),
               excluded_sectors=frozenset(extras.get("sectors", ())),
               excluded_classes=frozenset(extras.get("classes", ())))


@dataclass
class RiskState:
    idx: float = 1.0
    peak: float = 1.0
    derisk: bool = False
    entered: int = -1


@dataclass
class Client:
    id: str
    tol: int
    extras: dict
    ips: IPS
    pf: Portfolio
    initial: int
    contrib: int
    contrib_off: int
    reb_off: int
    ledger: ClientLedger = field(default_factory=ClientLedger)
    risk: RiskState = field(default_factory=RiskState)
    pending_ips: Optional[IPS] = None
    prev_nav: int = 0
    margin: float = 0.01
    twr: List[float] = field(default_factory=list)
    flow_today: int = 0
    unsuitable_trades: int = 0
    flows_declined: int = 0
    ips_deferrals: int = 0
    repairs: int = 0


def _feasible(ips: IPS, uni: Dict[str, Asset]) -> bool:
    score = {a: 1.0 for a in uni}
    try:
        construct(ips, uni, score, False)
        construct(ips, uni, score, True)
        return True
    except InfeasibleIPS:
        return False


def make_clients(n: int, seed: int, uni: Dict[str, Asset]) -> List[Client]:
    rng = random.Random(seed)
    clients: List[Client] = []
    for i in range(n):
        tol = 1 + i % 5 if i < 10 else rng.choice([1, 2, 3, 3, 4, 4, 5, 5])
        while True:
            ex: dict = {}
            if rng.random() < .20: ex["sectors"] = ["ENERGY"]
            if rng.random() < .12: ex["assets"] = ["STP-B"]
            if tol >= 4 and rng.random() < .10: ex["classes"] = [AC.CRYPTO]
            if tol >= 3 and rng.random() < .15: ex["liq_extra"] = .10
            ips = make_ips(tol, ex)
            if _feasible(ips, uni):
                break
        nav_inr = math.exp(rng.gauss(math.log(1e7), .6))
        initial = int(max(5e6, min(5e7, nav_inr)) * 100)       # INR 50L .. 5Cr, in paise
        clients.append(Client(
            id="C%02d" % i, tol=tol, extras=ex, ips=ips,
            pf=Portfolio("C%02d" % i, 0), initial=initial,
            contrib=int(initial * rng.uniform(.005, .015)) if rng.random() < .7 else 0,
            contrib_off=rng.randrange(21), reb_off=rng.randrange(21)))
    return clients


def schedule_events(clients: List[Client], days: int, seed: int,
                    uni: Dict[str, Asset]) -> Dict[int, List[Tuple[str, str, object]]]:
    """day -> [(client_id, kind, payload)].  Deterministic life events:
    withdrawals, risk re-profiling (up and down), ESG exclusions, liquidity needs."""
    rng = random.Random(seed + 1000)
    ev: Dict[int, list] = {}
    add = lambda d, c, k, p: ev.setdefault(d, []).append((c, k, p))
    for c in clients:
        if rng.random() < .35:
            for _ in range(rng.choice([1, 2])):
                add(rng.randrange(30, days - 1), c.id, "WITHDRAW", rng.uniform(.02, .05))
    pool = clients[:]
    rng.shuffle(pool)
    for c in pool[:8]:           # de-risk re-profiling (tolerance -1)
        if c.tol > 1:
            add(rng.randrange(100, 400), c.id, "IPS", make_ips(c.tol - 1, c.extras))
    for c in pool[8:11]:         # risk-up re-profiling
        if c.tol < 5:
            add(rng.randrange(100, 400), c.id, "IPS", make_ips(c.tol + 1, c.extras))
    for c in pool[11:16]:        # new ESG exclusion
        ex = dict(c.extras, sectors=list(set(c.extras.get("sectors", [])) | {"TECH"}))
        add(rng.randrange(100, 400), c.id, "IPS", make_ips(c.tol, ex))
    for c in pool[16:19]:        # new liquidity requirement
        if c.tol >= 3:
            add(rng.randrange(100, 400), c.id, "IPS",
                make_ips(c.tol, dict(c.extras, liq_extra=.15)))
    return ev
