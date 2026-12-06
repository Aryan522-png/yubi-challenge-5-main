"""Exact accounting: integer money, atomic baskets, cash never negative at ANY step."""
import random
from yubi_pm.ledger import CostModel, apply_basket
from yubi_pm.market import Market
from yubi_pm.models import FUNDING, Basket, Order, Portfolio
from helpers import UNI

COSTS = CostModel()
M = Market(UNI, seed=1)
for _ in range(5):
    M.advance()
PX = M.px()


def stepwise_min_cash(pf, b):
    """Replay the documented sequence and return the minimum cash seen."""
    cash, lo = pf.cash, pf.cash
    fees = 0
    for o in b.orders:
        if o.qty < 0:
            n = -o.qty * PX[o.asset_id]; cash += n; fees += COSTS.fee(UNI[o.asset_id], n); lo = min(lo, cash)
    if b.flow > 0: cash += b.flow
    for o in b.orders:
        if o.qty > 0:
            n = o.qty * PX[o.asset_id]; cash -= n; fees += COSTS.fee(UNI[o.asset_id], n); lo = min(lo, cash)
    cash -= fees; lo = min(lo, cash)
    if b.flow < 0: cash += b.flow; lo = min(lo, cash)
    return cash, lo


def test_final_cash_nonnegative_implies_every_intermediate_nonnegative():
    rng = random.Random(8)
    for _ in range(3000):
        held = {a: rng.randint(0, 5000) for a in rng.sample(list(UNI), 6)}
        pf = Portfolio("T", rng.randint(0, 10 ** 9), held)
        orders = tuple(Order(a, rng.randint(-held.get(a, 0), 3000) or 1)
                       for a in rng.sample(list(UNI), 4))
        b = Basket("T", orders, rng.choice([0, 10 ** 6, -10 ** 6]), FUNDING)
        new, fees, _ = apply_basket(pf, b, PX, UNI, COSTS)
        final, lo = stepwise_min_cash(pf, b)
        assert final == new.cash
        if final >= 0:
            assert lo >= 0 or pf.cash < 0


def test_money_is_integer_and_conserved_across_a_trade():
    pf = Portfolio("T", 10 ** 10, {})
    b = Basket("T", (Order("GSEC-5Y", 1000), Order("STP-A", 500)), 0, FUNDING)
    new, fees, sold = apply_basket(pf, b, PX, UNI, COSTS)
    spent = 1000 * PX["GSEC-5Y"] + 500 * PX["STP-A"]
    assert isinstance(new.cash, int) and isinstance(fees, int)
    assert new.cash == pf.cash - spent - fees           # nothing created or lost
    assert pf.cash == 10 ** 10 and pf.holdings == {}    # input never mutated
