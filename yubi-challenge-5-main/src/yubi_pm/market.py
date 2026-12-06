"""Synthetic market: 28 assets, factor model with fat tails and stress events.

The path is generated LAZILY one day at a time, so no agent can ever see the
future (look-ahead is structurally impossible). Everything is seeded.
"""
from __future__ import annotations

import math
import random
from typing import Dict, List

from .models import AC, Asset

TRADING_DAYS = 252
SIG_M = 0.16          # annual vol of the market factor
SIG_SECTOR = 0.10     # annual vol of an equity sector factor
RF_ANNUAL = 0.065
RF_DAILY = (1 + RF_ANNUAL) ** (1 / TRADING_DAYS) - 1

CRASH_DAY, MELTUP_DAY = 252, 400
VOL_CLUSTER = range(252, 266)

_CR = 10 ** 9  # 1 crore INR in paise


def build_universe() -> Dict[str, Asset]:
    rows = [
        # id, class, sector, risk, quality, mu, vol, beta, adv(cr INR), price INR
        ("GSEC-2Y", AC.SOVEREIGN, "", 1, 0, .065, .015, -.03, 4000, 1000),
        ("GSEC-5Y", AC.SOVEREIGN, "", 1, 0, .070, .035, -.05, 4000, 1000),
        ("GSEC-10Y", AC.SOVEREIGN, "", 1, 0, .072, .055, -.08, 4000, 1000),
        ("GSEC-LT", AC.SOVEREIGN, "", 1, 0, .075, .075, -.10, 3000, 1000),
        ("LIQUID-MMF", AC.MMF, "", 1, 0, .060, .002, 0.0, 5000, 1000),
        ("CORP-AAA", AC.CORP_BOND, "", 2, 1, .072, .025, .10, 600, 1000),
        ("CORP-AA", AC.CORP_BOND, "", 2, 2, .078, .035, .15, 600, 1000),
        ("CORP-A", AC.CORP_BOND, "", 2, 4, .085, .045, .20, 400, 1000),
        ("CORP-BBB1", AC.CORP_BOND, "", 3, 6, .095, .055, .25, 300, 1000),
        ("CORP-BBB2", AC.CORP_BOND, "", 3, 7, .100, .065, .30, 300, 1000),
        ("CORP-BB", AC.CORP_BOND, "", 4, 9, .120, .090, .40, 200, 1000),
        ("STP-A", AC.EQUITY, "STAPLES", 3, 0, .110, .16, .60, 800, 2400),
        ("STP-B", AC.EQUITY, "STAPLES", 3, 0, .110, .17, .65, 600, 450),
        ("HLT-A", AC.EQUITY, "HEALTH", 3, 0, .120, .18, .70, 700, 1500),
        ("HLT-B", AC.EQUITY, "HEALTH", 3, 0, .120, .19, .75, 500, 900),
        ("UTL-A", AC.EQUITY, "UTILITY", 3, 0, .100, .15, .50, 600, 300),
        ("FIN-A", AC.EQUITY, "FINANCIALS", 4, 0, .130, .24, 1.10, 1500, 1600),
        ("FIN-B", AC.EQUITY, "FINANCIALS", 4, 0, .130, .26, 1.15, 1000, 1200),
        ("IND-A", AC.EQUITY, "INDUSTRIAL", 4, 0, .130, .22, 1.00, 700, 3200),
        ("TEC-A", AC.EQUITY, "TECH", 4, 0, .150, .28, 1.20, 1200, 1700),
        ("TEC-B", AC.EQUITY, "TECH", 4, 0, .150, .29, 1.25, 900, 1100),
        ("TEC-C", AC.EQUITY, "TECH", 5, 0, .180, .38, 1.50, 400, 650),
        ("ENR-A", AC.EQUITY, "ENERGY", 4, 0, .120, .27, .90, 900, 2500),
        ("REIT-A", AC.REIT, "REIT", 4, 0, .100, .18, .70, 400, 350),
        ("REIT-B", AC.REIT, "REIT", 4, 0, .100, .19, .75, 300, 280),
        ("GOLD-ETF", AC.GOLD, "", 3, 0, .070, .15, .00, 1000, 6000),
        ("BTC-X", AC.CRYPTO, "", 5, 0, .350, .70, 1.00, 300, 100_000),
        ("ETH-X", AC.CRYPTO, "", 5, 0, .350, .75, 1.00, 200, 10_000),
    ]
    return {r[0]: Asset(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7],
                        int(r[8] * _CR), r[9] * 100) for r in rows}


class Market:
    """Day-by-day price generator. prices[a] is a list of integer paise."""

    def __init__(self, universe: Dict[str, Asset], seed: int = 7,
                 stress: bool = True):
        self.uni = universe
        self.rng = random.Random(seed)
        self.stress = stress
        self.day = 0
        self.series: Dict[str, List[int]] = {a: [x.price0] for a, x in universe.items()}
        self.sectors = sorted({a.sector for a in universe.values() if a.cls == AC.EQUITY})

    def px(self, day: int | None = None) -> Dict[str, int]:
        d = self.day if day is None else day
        return {a: s[d] for a, s in self.series.items()}

    def _t(self, df: int = 5) -> float:
        """Unit-variance Student-t draw (fat tails)."""
        g = self.rng.gauss(0, 1)
        chi = self.rng.gammavariate(df / 2, 2)
        return g / math.sqrt(chi / df) * math.sqrt((df - 2) / df)

    def advance(self) -> Dict[str, int]:
        d = self.day + 1
        vm = 2.2 if (self.stress and d in VOL_CLUSTER) else 1.0
        sq = math.sqrt(TRADING_DAYS)
        mkt = SIG_M / sq * vm * self._t()
        shock_crypto = shock_bb = 0.0
        if self.stress and d == CRASH_DAY:
            mkt += -0.09; shock_crypto, shock_bb = -0.25, -0.10
        if self.stress and d == MELTUP_DAY:
            mkt += 0.06; shock_crypto = 0.20
        sec = {s: SIG_SECTOR / sq * vm * self._t() for s in self.sectors}
        for a, A in self.uni.items():
            idio_var = max(A.vol ** 2 - (A.beta * SIG_M) ** 2 -
                           (SIG_SECTOR ** 2 if A.cls == AC.EQUITY else 0.0),
                           (0.25 * A.vol) ** 2)
            r = ((A.mu - 0.5 * A.vol ** 2) / TRADING_DAYS + A.beta * mkt
                 + (sec[A.sector] if A.cls == AC.EQUITY else 0.0)
                 + math.sqrt(idio_var) / sq * vm * self._t())
            if A.cls == AC.CRYPTO:
                r += shock_crypto
            if A.id == "CORP-BB":
                r += shock_bb
            self.series[a].append(max(100, round(self.series[a][-1] * math.exp(r))))
        self.day = d
        return self.px()
