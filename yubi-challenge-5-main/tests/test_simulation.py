"""End-to-end invariants over the full 2-year, 50-client horizon (and several unseen markets)."""
import pytest
from yubi_pm.auditlog import AuditLog
from yubi_pm.simulation import Simulation


@pytest.fixture(scope="module")
def full():
    return Simulation(n_clients=50, days=504, seed=7).run()


def test_zero_breaches_zero_unsuitable_trades_exact_ledger(full):
    r = full.results()
    assert r["clients"] == 50 and r["days"] == 504
    assert r["breach_client_days"] == 0 and full.breaches == []
    assert r["unsuitable_trades"] == 0
    assert r["ledger_identity_errors"] == 0
    assert r["negative_cash_clients"] == 0
    assert r["audit_chain_ok"]


def test_every_client_funded_and_all_risk_profiles_present(full):
    assert all(c.pf.nav(full.market.px()) > 0 for c in full.clients)
    assert {c.tol for c in full.clients} == {1, 2, 3, 4, 5}


def test_life_events_were_exercised(full):
    adopted = sum(1 for body, _ in full.log.records if '"IPS_ADOPTED"' in body)
    assert adopted >= 15
    assert full.stats["trade:REPAIR"] > 0 and full.stats["trade:DERISK"] > 0
    assert full.stats["trade:IPS_CHANGE"] > 0
    assert sum(c.ledger.withdrawals > 0 for c in full.clients) >= 10


def test_baselines_actually_breach_so_the_gate_is_doing_work():
    unguarded = Simulation(days=504, seed=7, policy="unguarded").run().results()
    naive = Simulation(days=504, seed=7, policy="naive").run().results()
    assert unguarded["breach_client_days"] > 0
    assert naive["breach_client_days"] > 1000 and naive["unsuitable_trades"] > 0


@pytest.mark.parametrize("seed", [1, 2, 3, 42, 2024])
def test_out_of_sample_markets_and_clients(seed):
    r = Simulation(seed=seed).run().results()
    assert r["breach_client_days"] == 0
    assert r["unsuitable_trades"] == 0 and r["ledger_identity_errors"] == 0
    assert r["negative_cash_clients"] == 0


def test_no_stress_calm_market_also_clean():
    r = Simulation(seed=5, stress=False).run().results()
    assert r["breach_client_days"] == 0


def test_runtime_budget_well_under_three_minutes(full):
    assert full.wall < 60
