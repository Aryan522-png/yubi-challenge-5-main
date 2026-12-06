"""Exact integer accounting: costs, atomic basket application, NAV identity."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Tuple

from .models import AC, Asset, Basket, Portfolio

_BASE_SLIP_BPS = {AC.CASH: 0, AC.MMF: 0.2, AC.SOVEREIGN: 1.0, AC.CORP_BOND: 5.0,
                  AC.EQUITY: 3.0, AC.REIT: 8.0, AC.GOLD: 3.0, AC.CRYPTO: 15.0}


@dataclass(frozen=True)
class CostModel:
    commission_bps: float = 4.0
    impact_bps: float = 30.0        # x sqrt(participation of ADV)

    def fee(self, a: Asset, notional: int) -> int:
        part = notional / a.adv
        bps = self.commission_bps + _BASE_SLIP_BPS[a.cls] + self.impact_bps * math.sqrt(part)
        return math.ceil(notional * bps / 10_000)


def apply_basket(pf: Portfolio, basket: Basket, px: Dict[str, int],
                 uni: Dict[str, Asset], costs: CostModel) -> Tuple[Portfolio, int, int]:
    """Return (new_portfolio, fees, sold_notional). Pure function.

    Sequence: sells -> +flow -> buys -> fees -> -flow. After the peak, cash is
    monotonically non-increasing, so final cash >= 0  <=>  cash >= 0 at EVERY step.
    """
    new = pf.clone()
    fees = sold = 0
    for o in basket.orders:
        if o.qty < 0:
            n = -o.qty * px[o.asset_id]
            new.cash += n
            sold += n
            new.holdings[o.asset_id] = new.holdings.get(o.asset_id, 0) + o.qty
            fees += costs.fee(uni[o.asset_id], n)
    if basket.flow > 0:
        new.cash += basket.flow
    for o in basket.orders:
        if o.qty > 0:
            n = o.qty * px[o.asset_id]
            new.cash -= n
            new.holdings[o.asset_id] = new.holdings.get(o.asset_id, 0) + o.qty
            fees += costs.fee(uni[o.asset_id], n)
    new.cash -= fees
    if basket.flow < 0:
        new.cash += basket.flow
    new.holdings = {a: q for a, q in new.holdings.items() if q != 0}
    return new, fees, sold


@dataclass
class ClientLedger:
    """NAV(t) == contributions - withdrawals - fees + interest + price_pnl  (exact ints)."""
    contributions: int = 0
    withdrawals: int = 0
    fees: int = 0
    interest: int = 0
    price_pnl: int = 0
    turnover_log: list = field(default_factory=list)   # (day, sold_notional)

    def expected_nav(self) -> int:
        return (self.contributions - self.withdrawals - self.fees
                + self.interest + self.price_pnl)

    def rolling_sold(self, day: int, window: int = 21) -> int:
        return sum(n for d, n in self.turnover_log if day - d < window)
