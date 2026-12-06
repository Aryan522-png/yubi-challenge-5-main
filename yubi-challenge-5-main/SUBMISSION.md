# Problem 5 – Autonomous Portfolio Management System

**Candidate Name:** Aryan Warekar 

**Institution:** Vellore Institute of Technology

**Roll/Registration No.:** 23BSA10030

**Repository Link :**https://github.com/Aryan522-png/yubi-challenge-5-main/tree/main/yubi-challenge-5-main


## 1. Problem Definition
Manage 50 client accounts for a simulated two years (504 trading days) with zero compliance breaches and zero unsuitable trades. Each client has a hard Investment Policy Statement (IPS): risk tolerance, exclusions, credit floor, position/sector caps, asset-class bands, liquidity buffer. Breaches also arise passively (price moves), from client events and from stress, so the goal needs prevention, repair and proof.

## 2. Solution Approach with use case
1. Funding: IPS → feasible target weights → atomic basket → compliance gate → commit.
2. Daily: signals → risk state → trigger check; drift is repaired at the same close, before the audit.
3. Withdrawals/contributions are honoured fully, partially, or declined if they would breach. An IPS change is adopted only if the account can be made compliant atomically; otherwise deferred.
4. End-of-day exact audit; hash-chained trail.

Trade-offs: deterministic agents, not an LLM in the loop (reproducible, provable). Baskets are approved atomically because per-order checks wrongly reject sells-before-buys. Fail closed: a declined flow beats a breach.

## 3. User Interface Design
Not applicable (CLI report).

## 4. System Architecture & Technical Approach
**Formulation.** Weights w satisfy a polytope: Σw=1, w≥0, w_i≤cap (sovereign/MMF/cash exempt), equity sector ≤ s, lo_c ≤ Σ_c w ≤ hi_c, liquid ≥ L, ineligible = 0.

**Construction (closed form, no solver).** Class budgets by water-filling w_c = clip(a_c+λ, lo_c, hi_c), λ by bisection, solved separately for liquid and risk groups so group totals are feasible first. Within a class: score-proportional allocation with saturating caps. Targets use limits tightened by a 1% margin; an infeasible IPS raises instead of returning a violating target.

**Agents.** Analyst (EWMA vol, momentum z); Risk (drawdown/vol hysteresis → defensive anchor); Execution (integer lots, ADV-limited); Compliance Gate (veto).

## 5. Invariants, Concurrency & Edge Conditions
- I1: no state change without a Gate-minted `Approval`.
- I2: an approved basket never creates or worsens a violation.
- I3: cash ≥ 0 at every step (sells → inflow → buys → fees → outflow); no shorts.
- I4: exact integer identity NAV = contributions − withdrawals − fees + interest + price P&L, daily.
- I5: no unsuitable buy; counted independently at commit.
- I6: end-of-day audit is a separate integer (ppm) implementation.
- I7: hash-chained log; tampering detected.

Runs are deterministic (same seed → same log hash); client state is isolated, so sharding is safe.

Tests (42): fuzzed rogue proposer (4,000 baskets); 1-paisa cap boundary; −9% crash day in a vol cluster; 60% withdrawals by every client; ADV starvation; mid-run IPS tightening; float-vs-exact auditor differential; log tampering; no look-ahead.

## 6. Empirical Benchmarks & Performance Metrics
**Environment:** Python 3.12, one core. Synthetic 28-asset factor market (Student-t₅, crash day 252, melt-up day 400), rf 6.5%, costs 4 bps + slippage + impact, 5% ADV cap. Not real markets.

| Policy | Breach client-days | Unsuitable trades | Return | Sharpe | Max DD |
|---|---|---|---|---|---|
| **Managed** | **0** | **0** | 5.4% | −0.21 | 10.5% |
| Unguarded (no compliance) | 147 | 0 | 5.5% | −0.20 | 10.5% |
| Naive momentum | 25,085 | 2,830 | 14.8% | 0.63 | 15.2% |

Compliance costs about 5 bps/yr. Across 7 independent markets: 0 breaches; mean Sharpe 0.21 (−0.21 to 0.73). No alpha claim.

Performance: 25,200 client-days in 2.2 s; 33,226 orders; gate latency p50 71 µs, p99 150 µs; 127 repairs; 49 protective trades on the crash day, 0 clients in breach at close.

## 7. Trade-Off Analysis & Scalability Limits
Trade-offs: margins cost cash drag for resilience; a ₹10 lakh minimum account trades inclusivity for repairability; two rule implementations trade duplication for assurance.

At 10× (500 clients): 19.9 s, 0 breaches, linear. Bottlenecks:
1. Participation is capped per client, not firm-wide. Add firm-level netting and pro-rata allocation before the gate.
2. Single-threaded Python: shard by client id (only read-only signals are shared).
3. One global hash chain: per-shard chains plus a Merkle root.
4. Repairs assume closing liquidity: add intraday risk events.

## 8. AI Assistance Audit Log
Tools: Claude (Anthropic) wrote the code and tests; pytest, a fuzzer and exact audits verified them.

1. **Flawed gate logic.** The first gate only required "no new or worse violation". The ADV-starvation test funded a ₹2 lakh account with 1-unit lots at 14.9% cash (cap 15%); one price move later it breached and could not be repaired. Fix: admission buffer (non-repair trades may not end within 0.125% of a limit), ₹10 lakh minimum account, regression test.
2. **Unit bug.** Asset ADV was 10× too small (crore-to-paise); caught in review.
3. **Weak tests.** Vacuous `or True` assertions and an "infeasible" IPS that was actually feasible; both replaced.
