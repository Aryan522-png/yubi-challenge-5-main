"""The gate is fail-closed: a rogue proposer can never get an unsafe basket executed."""
import random
from yubi_pm.clients import make_ips
from yubi_pm.compliance import Approval, Gate, Rejection, evaluate, exact_audit
from yubi_pm.construct import InfeasibleIPS, construct
from yubi_pm.ledger import CostModel, apply_basket
from yubi_pm.models import AC, FUNDING, REBALANCE, REPAIR, Basket, Order, Portfolio
from yubi_pm.market import Market
from helpers import UNI, random_extras, random_scores

COSTS = CostModel()
MKT = Market(UNI, seed=3)
for _ in range(30):
    MKT.advance()
PX = MKT.px()


def compliant_portfolio(ips, rng):
    w, _ = construct(ips, UNI, random_scores(rng), False)
    nav = 5 * 10 ** 10
    h = {a: int(x * nav // PX[a]) for a, x in w.items() if a != "CASH" and x > 0}
    pf = Portfolio("T", 0, h)
    pf.cash = nav - sum(q * PX[a] for a, q in h.items())
    return pf


def rogue_basket(pf, rng):
    ids = list(UNI)
    orders = []
    for a in rng.sample(ids, rng.randint(1, 6)):
        scale = rng.choice([0.001, 0.01, 0.05, 0.3])
        q = int(scale * pf.nav(PX) / PX[a]) or 1
        if rng.random() < .5:
            q = -min(q, pf.holdings.get(a, 0) + rng.choice([0, 0, 3]))   # sometimes oversell (short)
        if q:
            orders.append(Order(a, q))
    flow = rng.choice([0, 0, 0, int(.03 * pf.nav(PX)), -int(.03 * pf.nav(PX))])
    return Basket("T", tuple(orders), flow, rng.choice([REBALANCE, REPAIR, FUNDING]))


def test_fuzz_rogue_proposer_never_gets_unsafe_state_executed():
    rng = random.Random(99)
    gate = Gate(UNI, COSTS)
    approved = rejected = 0
    for _ in range(4000):
        tol = rng.randint(1, 5)
        ips = make_ips(tol, random_extras(rng, tol))
        try:
            pf = compliant_portfolio(ips, rng)
        except InfeasibleIPS:
            continue
        b = rogue_basket(pf, rng)
        res = gate.review(pf, b, PX, ips, 0)
        if isinstance(res, Approval):
            approved += 1
            # starting compliant => ANY approved basket leaves the account compliant (exact check)
            assert exact_audit(res.new_pf, PX, ips, UNI) == []
            assert res.new_pf.cash >= 0 and all(q >= 0 for q in res.new_pf.holdings.values())
            assert all(UNI[o.asset_id] and ips.eligible(UNI[o.asset_id]) for o in b.orders if o.qty > 0)
            # approved state is exactly what execution would produce
            assert apply_basket(pf, b, PX, UNI, COSTS)[0] == res.new_pf
        else:
            rejected += 1
            assert isinstance(res, Rejection) and res.reasons
    assert approved > 100 and rejected > 1000     # fuzzer exercises both paths


def test_specific_rejections():
    ips2 = make_ips(2, {})
    pf = Portfolio("T", 5 * 10 ** 10, {})
    g = Gate(UNI, COSTS)
    unsuitable = Basket("T", (Order("BTC-X", 1),), 0, REBALANCE)
    assert g.review(pf, unsuitable, PX, ips2, 0).reasons == ("UNSUITABLE_BUY",)
    oversell = Basket("T", (Order("GSEC-5Y", -1),), 0, REBALANCE)
    assert g.review(pf, oversell, PX, ips2, 0).reasons == ("CASH_OR_SHORT",)
    broke = Basket("T", (Order("GSEC-5Y", 10 ** 9),), 0, REBALANCE)
    assert isinstance(g.review(pf, broke, PX, ips2, 0), Rejection)
    huge = Basket("T", (Order("CORP-BB", 1),), 0, REBALANCE)       # ineligible for tol2 too
    assert isinstance(g.review(pf, huge, PX, ips2, 0), Rejection)
    dup = Basket("T", (Order("GSEC-5Y", 1), Order("GSEC-5Y", 2)), 0, REBALANCE)
    assert g.review(pf, dup, PX, ips2, 0).reasons == ("DUPLICATE_ORDER",)
    unknown = Basket("T", (Order("NOPE", 1),), 0, REBALANCE)
    assert g.review(pf, unknown, PX, ips2, 0).reasons == ("MALFORMED_ORDER",)


def test_participation_and_turnover_caps():
    ips = make_ips(1, {})
    pf = Portfolio("T", 10 ** 13, {})
    g = Gate(UNI, COSTS, participation=0.05)
    too_big = int(0.06 * UNI["GSEC-5Y"].adv / PX["GSEC-5Y"])
    assert g.review(pf, Basket("T", (Order("GSEC-5Y", too_big),), 0, FUNDING), PX, ips, 0).reasons == ("PARTICIPATION",)
    pf2 = Portfolio("T", 10 ** 10, {"GSEC-5Y": 10 ** 10 // PX["GSEC-5Y"]})
    sell = Basket("T", (Order("GSEC-5Y", -(pf2.holdings["GSEC-5Y"] // 2)),), 0, REBALANCE)
    nav = pf2.nav(PX)
    assert "TURNOVER_CAP" in getattr(g.review(pf2, sell, PX, ips, int(.34 * nav)), "reasons", ())
    # same sell is exempt from the cap when it is a REPAIR
    rep = Basket("T", sell.orders, 0, REPAIR)
    assert "TURNOVER_CAP" not in getattr(g.review(pf2, rep, PX, ips, int(.34 * nav)), "reasons", ())


def test_violated_account_may_only_improve():
    """After an IPS tightening the account is in breach: sells that reduce it pass, buys that add to it fail."""
    ips5, ips3 = make_ips(5, {}), make_ips(3, {})
    rng = random.Random(1)
    pf = compliant_portfolio(ips5, rng)
    held_risky = [a for a in pf.holdings if UNI[a].risk > 3]
    assert held_risky
    assert evaluate(pf, PX, ips3, UNI)               # in breach under the new policy
    a = held_risky[0]
    g = Gate(UNI, COSTS)
    worse = Basket("T", (Order(a, 1),), 0, REPAIR)
    assert isinstance(g.review(pf, worse, PX, ips3, 0), Rejection)       # unsuitable buy


def test_admission_buffer_and_minimum_account():
    """Regression for a bug found by the ADV-starvation test: micro accounts with 1-unit lots
    were funded to within 0.1% of a hard cap, then breached after one price move and could not
    be repaired (indivisible lots). Fix = min account size + 'never end a trade inside the buffer'."""
    ips = make_ips(5, {})
    g = Gate(UNI, COSTS)
    tiny = Basket("T", (Order("GSEC-5Y", 100),), 20_000_000, FUNDING)      # INR 2 lakh account
    assert g.review(Portfolio("T", 0, {}), tiny, PX, ips, 0).reasons == ("BELOW_MIN_ACCOUNT",)
    nav = 10 ** 10
    w = {"GSEC-5Y": .25, "CORP-A": .12, "STP-A": .12, "HLT-A": .12, "FIN-A": .12, "IND-A": .12, "TEC-A": .05}
    pf = Portfolio("T", 0, {a: int(x * nav // PX[a]) for a, x in w.items()})
    pf.cash = nav - sum(q * PX[a] for a, q in pf.holdings.items())
    assert evaluate(pf, PX, ips, UNI) == []
    q = int(.0495 * nav // PX["IND-A"])                  # pushes cash to ~14.94%: legal, but inside the buffer
    sell = (Order("IND-A", -q),)
    r = g.review(pf, Basket("T", sell, 0, REBALANCE), PX, ips, 0)
    assert isinstance(r, Rejection) and r.reasons == ("BUFFER_CLASS_BAND_MAX",)
    ok = g.review(pf, Basket("T", sell, 0, REPAIR), PX, ips, 0)       # repairs may land anywhere legal
    assert isinstance(ok, Approval) and exact_audit(ok.new_pf, PX, ips, UNI) == []
