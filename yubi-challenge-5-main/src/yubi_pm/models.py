"""Core domain types.

Money is ALWAYS integer paise (1 INR = 100 paise) and quantities are integer
units, so ledger arithmetic is exact. Floats are only used for weights/signals.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Dict, FrozenSet, Tuple


class AC(str, Enum):
    """Asset class."""
    CASH = "CASH"
    MMF = "MMF"
    SOVEREIGN = "SOVEREIGN"
    CORP_BOND = "CORP_BOND"
    EQUITY = "EQUITY"
    REIT = "REIT"
    GOLD = "GOLD"
    CRYPTO = "CRYPTO"


LIQUID_CLASSES: Tuple[AC, ...] = (AC.CASH, AC.MMF, AC.SOVEREIGN)
# Sovereigns / money-market funds / cash are exempt from the single-issuer cap
# (standard practice in suitability policies); they are still bounded by bands.
POSITION_CAP_EXEMPT = frozenset(LIQUID_CLASSES)

# Purposes of a trade basket. Only REBALANCE is "discretionary" (turnover-capped).
REBALANCE, REPAIR, DERISK, FUNDING, IPS_CHANGE = (
    "REBALANCE", "REPAIR", "DERISK", "FUNDING", "IPS_CHANGE")


@dataclass(frozen=True)
class Asset:
    id: str
    cls: AC
    sector: str          # "" when not applicable
    risk: int            # 1 (safest) .. 5 (most speculative)
    quality: int         # credit quality number, 1=AAA .. 10=BB-; 0 = n/a
    mu: float            # annual drift (simulation only)
    vol: float           # annual vol (simulation only)
    beta: float          # loading on the market factor (simulation only)
    adv: int             # average daily traded value, paise
    price0: int          # initial price, paise


@dataclass(frozen=True)
class IPS:
    """Investment Policy Statement: the client's HARD constraints."""
    risk_tolerance: int
    max_position: float
    max_sector: float
    bands: Dict[AC, Tuple[float, float]]
    min_liquid: float                       # CASH + MMF + SOVEREIGN
    max_quality_no: int                     # worst allowed corp-bond quality number
    excluded_assets: FrozenSet[str] = frozenset()
    excluded_sectors: FrozenSet[str] = frozenset()
    excluded_classes: FrozenSet[AC] = frozenset()
    turnover_cap: float = 0.35              # discretionary sells per rolling month / NAV

    def eligible(self, a: Asset) -> bool:
        """Suitability + exclusions + credit floor (order-level and holding-level)."""
        if a.risk > self.risk_tolerance:
            return False
        if a.id in self.excluded_assets or a.cls in self.excluded_classes:
            return False
        if a.sector and a.sector in self.excluded_sectors:
            return False
        if a.cls == AC.CORP_BOND and a.quality > self.max_quality_no:
            return False
        return True

    def tightened(self, m: float) -> "IPS":
        """Internal (stricter) limits used for targets / repair triggers."""
        bands = {}
        for c, (lo, hi) in self.bands.items():
            lo2 = lo + m if lo > 0 else lo
            hi2 = max(lo2, hi - m) if hi > 0 else hi
            bands[c] = (lo2, hi2)
        return replace(
            self, max_position=max(0.0, self.max_position - m),
            max_sector=max(0.0, self.max_sector - m), bands=bands,
            min_liquid=min(1.0, self.min_liquid + m))


@dataclass
class Portfolio:
    client_id: str
    cash: int
    holdings: Dict[str, int] = field(default_factory=dict)

    def clone(self) -> "Portfolio":
        return Portfolio(self.client_id, self.cash, dict(self.holdings))

    def nav(self, px: Dict[str, int]) -> int:
        return self.cash + sum(q * px[a] for a, q in self.holdings.items())


@dataclass(frozen=True)
class Order:
    asset_id: str
    qty: int             # +buy / -sell, whole units


@dataclass(frozen=True)
class Basket:
    """Atomic set of orders (+ optional external cash flow) executed at one close."""
    client_id: str
    orders: Tuple[Order, ...]
    flow: int            # +contribution / -withdrawal, paise
    purpose: str
