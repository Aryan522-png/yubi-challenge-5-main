"""Each hard rule fires, boundaries are exact, and the two auditors agree."""
import random
from yubi_pm.clients import make_ips
from yubi_pm.compliance import evaluate, exact_audit
from yubi_pm.models import AC, Portfolio
from helpers import NAV, UNI, UNIT_PX, pf_from_weights, random_extras


def rules(pf, ips):
    return {v.rule for v in evaluate(pf, UNIT_PX, ips, UNI)}


def test_each_rule_fires():
    ips = make_ips(3, {"sectors": ["ENERGY"]})
    base = {"CASH": .05, "LIQUID-MMF": .10, "GSEC-5Y": .30, "GSEC-2Y": .10, "STP-A": .10,
            "HLT-A": .10, "UTL-A": .10, "CORP-AA": .10, "GOLD-ETF": .05}
    assert rules(pf_from_weights(base), ips) == set()
    assert "SUITABILITY_RISK" in rules(pf_from_weights({**base, "GOLD-ETF": 0, "BTC-X": .05}), ips)
    assert "EXCLUSION" in rules(pf_from_weights({**base, "UTL-A": 0, "ENR-A": .10}), ips)
    assert "POSITION_CAP" in rules(pf_from_weights(
        {"LIQUID-MMF": .10, "GSEC-5Y": .30, "STP-A": .20, "HLT-A": .10, "UTL-A": .10,
         "CORP-AA": .10, "GOLD-ETF": .05}), ips)
    ips5 = make_ips(5, {})
    assert "SECTOR_CAP" in rules(pf_from_weights(
        {"TEC-A": .15, "TEC-B": .15, "TEC-C": .15, "GSEC-5Y": .30, "LIQUID-MMF": .10}), ips5)
    assert "CLASS_BAND_MAX" in rules(pf_from_weights(
        {"GSEC-5Y": .40, "STP-A": .10, "HLT-A": .10, "UTL-A": .10}), ips)      # cash 30% > 20%
    assert "CLASS_BAND_MIN" in rules(pf_from_weights({"GSEC-5Y": .90}), ips)    # equity floor 15%
    assert "CREDIT_QUALITY" in rules(pf_from_weights(
        {"CORP-BB": .10, "STP-A": .10, "HLT-A": .10, "UTL-A": .10, "GSEC-5Y": .55}), ips)
    assert "NO_SHORT" in rules(Portfolio("T", NAV, {"GSEC-5Y": -5}), ips)
    assert "NO_LEVERAGE" in rules(Portfolio("T", -1, {"GSEC-5Y": NAV}), ips)
    names = ["STP-A", "HLT-A", "FIN-A", "IND-A", "TEC-A", "ENR-A", "REIT-A", "CORP-A"]
    assert "LIQUIDITY_BUFFER" in rules(pf_from_weights({a: .1225 for a in names}), ips5)


def test_exact_boundary_cap_is_allowed_one_paisa_over_is_not():
    ips = make_ips(3, {})
    cap = int(ips.max_position * NAV)                       # exactly 12.0000000%
    for extra, breach in ((0, False), (1, True)):
        h = {"STP-A": cap + extra, "GSEC-5Y": 5 * 10 ** 11}
        pf = Portfolio("T", NAV - sum(h.values()), h)
        assert ("POSITION_CAP" in exact_audit(pf, UNIT_PX, ips, UNI)) is breach


def test_sovereign_and_cash_exempt_from_single_name_cap():
    ips = make_ips(1, {})
    assert rules(pf_from_weights({"CASH": .05, "GSEC-5Y": .95}), ips) == set()


def test_fast_and_exact_auditors_agree_on_random_portfolios():
    rng = random.Random(5)
    ids = list(UNI)
    disagree = 0
    for _ in range(3000):
        tol = rng.randint(1, 5)
        ips = make_ips(tol, random_extras(rng, tol))
        k = rng.randint(1, 8)
        picks = rng.sample(ids, k)
        raw = [rng.random() for _ in picks]
        s = sum(raw) / rng.uniform(.7, 1.0)
        w = {a: r / s for a, r in zip(picks, raw)}
        w["CASH"] = max(0.0, 1 - sum(w.values()))
        pf = pf_from_weights(w)
        a = bool(evaluate(pf, UNIT_PX, ips, UNI))
        b = bool(exact_audit(pf, UNIT_PX, ips, UNI))
        disagree += a != b
    assert disagree == 0
