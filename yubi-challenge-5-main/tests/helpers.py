"""Shared test helpers."""
import random
from yubi_pm.clients import make_ips
from yubi_pm.market import build_universe
from yubi_pm.models import AC, Portfolio

UNI = build_universe()
UNIT_PX = {a: 1 for a in UNI}          # price 1 paise -> qty == value, exact weights
NAV = 10 ** 12


def pf_from_weights(w, cid="T"):
    """Portfolio whose weights equal `w` (incl. 'CASH') to 1e-12."""
    h = {a: int(x * NAV) for a, x in w.items() if a != "CASH" and x > 0}
    return Portfolio(cid, NAV - sum(h.values()), h)


def random_extras(rng, tol):
    ex = {}
    if rng.random() < .3: ex["sectors"] = ["ENERGY"]
    if rng.random() < .2: ex["assets"] = ["STP-B"]
    if tol >= 4 and rng.random() < .2: ex["classes"] = [AC.CRYPTO]
    if tol >= 3 and rng.random() < .3: ex["liq_extra"] = .10
    return ex


def random_scores(rng):
    return {a: rng.uniform(0.2, 12.0) for a in UNI}
