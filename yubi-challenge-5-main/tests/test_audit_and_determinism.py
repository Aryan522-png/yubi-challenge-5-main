"""Tamper-evident log, determinism, and structural absence of look-ahead."""
from yubi_pm.auditlog import AuditLog
from yubi_pm.market import Market, build_universe
from yubi_pm.simulation import Simulation


def test_audit_chain_detects_edit_delete_reorder():
    log = AuditLog()
    for i in range(10):
        log.append(ev="X", i=i)
    recs = list(log.records)
    assert AuditLog.verify(recs)
    edited = list(recs); edited[4] = (edited[4][0].replace('"i":4', '"i":5'), edited[4][1])
    assert not AuditLog.verify(edited)
    assert not AuditLog.verify(recs[:3] + recs[4:])
    assert not AuditLog.verify(recs[:3] + [recs[4], recs[3]] + recs[5:])


def test_same_seed_is_bit_identical_different_seed_differs():
    a = Simulation(n_clients=12, days=90, seed=3).run()
    b = Simulation(n_clients=12, days=90, seed=3).run()
    c = Simulation(n_clients=12, days=90, seed=4).run()
    assert a.log.head == b.log.head
    assert a.log.head != c.log.head


def test_prices_only_exist_up_to_today():
    m = Market(build_universe(), seed=1)
    for d in range(1, 40):
        m.advance()
        assert all(len(s) == d + 1 for s in m.series.values())
