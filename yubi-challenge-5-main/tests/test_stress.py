"""Adversarial scenarios: crash day, melt-up, ADV starvation, IPS tightening, rogue requests."""
import json
from dataclasses import replace
from yubi_pm.market import CRASH_DAY, MELTUP_DAY, build_universe
from yubi_pm.models import DERISK, REPAIR
from yubi_pm.simulation import Simulation


def events_on(sim, day):
    out = []
    for body, _ in sim.log.records:
        e = json.loads(body)
        if e.get("day") == day:
            out.append(e)
    return out


def test_crash_and_meltup_days_are_repaired_same_close():
    sim = Simulation(seed=7).run()
    for d in (CRASH_DAY, MELTUP_DAY):
        eod = [e for e in events_on(sim, d) if e["ev"] == "EOD"][0]
        assert eod["clients_in_breach"] == 0
    crash_reacts = [e for e in events_on(sim, CRASH_DAY) if e["ev"] == "TRADE"
                    and e["purpose"] in (REPAIR, DERISK)]
    assert crash_reacts, "agents must actively respond to the crash"


def test_ips_tightening_is_atomic_never_leaves_account_in_breach():
    sim = Simulation(seed=7).run()
    adopted = [json.loads(b) for b, _ in sim.log.records if '"IPS_ADOPTED"' in b]
    assert adopted and sim.breaches == []


def test_adv_starvation_fails_closed_not_open():
    """With ~zero market capacity trades are impossible: system must decline, never breach or go negative."""
    uni = build_universe()
    starved = {a: replace(A, adv=max(1, A.adv // 5000)) for a, A in uni.items()}
    r = Simulation(days=60, seed=7, universe=starved).run().results()
    assert r["unsuitable_trades"] == 0 and r["negative_cash_clients"] == 0
    assert r["ledger_identity_errors"] == 0
    assert r["breach_client_days"] == 0
    assert r["flows_declined"] > 0


def test_reduced_liquidity_still_clean_with_partial_flows():
    uni = build_universe()
    thin = {a: replace(A, adv=A.adv // 40) for a, A in uni.items()}
    r = Simulation(days=252, seed=11, universe=thin).run().results()
    assert r["unsuitable_trades"] == 0 and r["negative_cash_clients"] == 0
    assert r["ledger_identity_errors"] == 0


def test_withdrawal_requests_cannot_cause_a_breach():
    sim = Simulation(n_clients=20, days=120, seed=4, events=False)
    sim.initialise()
    # rogue: every client asks for a 60% withdrawal on day 10
    sim.events = {10: [(c.id, "WITHDRAW", 0.60) for c in sim.clients]}
    for _ in range(120):
        sim.step()
    assert sim.breaches == [] and sim.identity_errors == 0
    assert all(c.pf.cash >= 0 for c in sim.clients)
