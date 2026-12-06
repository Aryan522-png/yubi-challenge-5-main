"""Targets satisfy every hard IPS constraint by construction."""
import random
import pytest
from yubi_pm.clients import make_ips
from yubi_pm.compliance import evaluate, exact_audit
from yubi_pm.construct import InfeasibleIPS, construct
from yubi_pm.models import AC, IPS
from helpers import UNI, UNIT_PX, pf_from_weights, random_extras, random_scores


@pytest.mark.parametrize("tol", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("derisk", [False, True])
def test_targets_are_compliant_for_random_policies_and_scores(tol, derisk):
    rng = random.Random(tol * 10 + derisk)
    n_ok = 0
    for _ in range(150):
        ips = make_ips(tol, random_extras(rng, tol))
        try:
            w, m = construct(ips, UNI, random_scores(rng), derisk)
        except InfeasibleIPS:
            continue
        n_ok += 1
        assert abs(sum(w.values()) - 1.0) < 1e-9
        assert all(x >= -1e-12 for x in w.values())
        pf = pf_from_weights(w)
        assert evaluate(pf, UNIT_PX, ips, UNI) == []
        assert exact_audit(pf, UNIT_PX, ips, UNI) == []
        # nothing ineligible is ever targeted
        assert all(UNI[a].id and ips.eligible(UNI[a]) for a in w if a != "CASH" and w[a] > 0)
    assert n_ok > 100


def test_margin_is_used_when_feasible():
    ips = make_ips(5, {})
    w, m = construct(ips, UNI, {a: 1.0 for a in UNI})
    assert m == 0.01
    assert max(w[a] for a in w if a in UNI and UNI[a].cls == AC.EQUITY) <= ips.max_position - 0.01 + 1e-9


def test_infeasible_policy_raises_instead_of_returning_bad_target():
    base = make_ips(5, {})
    bands = dict(base.bands); bands[AC.EQUITY] = (0.97, 0.99)    # leaves < min_liquid for the rest
    bad = IPS(**{**base.__dict__, "bands": bands})
    with pytest.raises(InfeasibleIPS):
        construct(bad, UNI, {a: 1.0 for a in UNI})
    tight = IPS(**{**base.__dict__, "min_liquid": 0.99})
    with pytest.raises(InfeasibleIPS):
        construct(tight, UNI, {a: 1.0 for a in UNI})
