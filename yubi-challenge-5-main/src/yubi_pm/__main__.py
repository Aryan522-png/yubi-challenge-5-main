"""One-command end-to-end run:  python -m yubi_pm

Runs the managed system + two un-guarded baselines on the sample market, then three
unseen markets, prints the benchmark tables and asserts the invariants (exit code 1
if any is violated).  Artifacts are written to ./out.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time

from .market import CRASH_DAY, MELTUP_DAY
from .simulation import Simulation, perf_metrics

OUT = os.environ.get("YUBI_OUT", "out")
SEED = 7
OOS_SEEDS = (11, 42, 2024)


def pct(x): return "%6.2f%%" % (100 * x)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    t0 = time.perf_counter()
    sims = {p: Simulation(policy=p, seed=SEED).run() for p in ("managed", "unguarded", "naive")}
    res = {p: s.results() for p, s in sims.items()}
    m = sims["managed"]
    print("=" * 78)
    print("Problem 5 - Autonomous Portfolio Management System")
    print("50 client accounts | 504 trading days (2y) | 28-asset synthetic market | seed %d" % SEED)
    print("=" * 78)
    print("\n%-11s %9s %9s %9s %9s | %8s %8s %8s" % (
        "policy", "return", "vol", "Sharpe", "maxDD", "breach", "unsuit.", "idErr"))
    for p, r in res.items():
        a = r["mean_metrics"]
        print("%-11s %9s %9s %9.2f %9s | %8d %8d %8d" % (
            p, pct(a["ann_return"]), pct(a["ann_vol"]), a["sharpe"], pct(a["max_dd"]),
            r["breach_client_days"], r["unsuitable_trades"], r["ledger_identity_errors"]))
    print("  (breach = client-days failing the exact end-of-day audit; mean of 50 clients; rf = 6.5%)")

    print("\nManaged system, by risk tolerance (1 = conservative .. 5 = aggressive):")
    print("%-5s %7s %9s %9s %9s" % ("tol", "clients", "return", "vol", "maxDD"))
    for tol in range(1, 6):
        cs = [c for c in m.clients if c.tol == tol and c.twr]
        ms = [perf_metrics(c.twr) for c in cs]
        print("%-5d %7d %9s %9s %9s" % (tol, len(cs), pct(statistics.mean(x["ann_return"] for x in ms)),
              pct(statistics.mean(x["ann_vol"] for x in ms)), pct(statistics.mean(x["max_dd"] for x in ms))))

    r = res["managed"]
    print("\nActivity:", r["trades"], "orders=%d" % r["orders"])
    print("Gate: approved=%d rejected=%d  latency p50=%.0fus p99=%.0fus" % (
        r["gate"]["approved"], r["gate"]["rejected"], r["gate"]["p50_us"], r["gate"]["p99_us"]))
    print("Throughput: %.0f client-days/s (%.2fs for %d client-days)" % (
        r["client_days_per_sec"], r["wall_seconds"], r["client_days"]))
    print("Repairs triggered=%d  flows declined=%d  IPS deferrals=%d  audit events=%d chain_ok=%s" % (
        r["repairs_triggered"], r["flows_declined"], r["ips_deferrals"], r["audit_events"], r["audit_chain_ok"]))
    for d, name in ((CRASH_DAY, "crash"), (MELTUP_DAY, "melt-up")):
        tr = [json.loads(b) for b, _ in m.log.records if '"day":%d,' % d in b and '"TRADE"' in b]
        print("Stress day %d (%s): %d protective trades (REPAIR/DERISK), clients in breach at close: %d" % (
            d, name, sum(t["purpose"] in ("REPAIR", "DERISK") for t in tr),
            sum(1 for b in m.breaches if b[0] == d)))

    print("\nOut-of-sample (unseen markets + unseen client books), managed policy:")
    oos_ok = True
    for sd in OOS_SEEDS:
        o = Simulation(seed=sd).run().results()
        ok = (o["breach_client_days"] == 0 and o["unsuitable_trades"] == 0
              and o["ledger_identity_errors"] == 0 and o["negative_cash_clients"] == 0)
        oos_ok &= ok
        print("  seed %-5d breaches=%d unsuitable=%d idErr=%d  %s" % (
            sd, o["breach_client_days"], o["unsuitable_trades"], o["ledger_identity_errors"],
            "PASS" if ok else "FAIL"))

    m.log.dump(os.path.join(OUT, "audit.jsonl"))
    with open(os.path.join(OUT, "results.json"), "w") as f:
        json.dump(res, f, indent=2, default=str)
    ok = (r["breach_client_days"] == 0 and r["unsuitable_trades"] == 0 and
          r["ledger_identity_errors"] == 0 and r["negative_cash_clients"] == 0 and
          r["audit_chain_ok"] and oos_ok)
    print("\nINVARIANTS: %s   (total wall %.1fs)  artifacts -> %s/" % (
        "ALL HOLD" if ok else "VIOLATED", time.perf_counter() - t0, OUT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
