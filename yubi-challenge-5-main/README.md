# Yubi Challenge – Problem 5: Autonomous Portfolio Management System

A multi-agent portfolio management system managing **50 client accounts over a simulated 2-year horizon (504 trading days)** with **zero compliance breaches and zero unsuitable trades**.

The system is validated through exact integer auditing, a fuzzed compliance gate, and a tamper-evident audit log.

Built using **pure Python standard library** (only `pytest` for tests).

## Run (one command, ~15 seconds)

```bash
make run
```

Equivalent without `make` (works in Windows PowerShell and Bash):

```bash
docker build -t yubi-p5 . ; docker run --rm yubi-p5
```

Without Docker (PowerShell):

```powershell
$env:PYTHONPATH = "src"
python -m yubi_pm
```

Bash:

```bash
PYTHONPATH=src python3 -m yubi_pm
```

The run prints the benchmark tables, asserts every invariant (exit code 1 if any fails), and writes:

- `out/audit.jsonl` — hash-chained audit trail
- `out/results.json` — simulation results

## Tests (unit, edge-case, invariant, stress; 42 tests, ~25 seconds)

```bash
python -m pytest
```

In Docker:

```bash
docker run --rm yubi-p5 python -m pytest
```

## Architectural Execution Flow

```text
Market (lazy, seeded, no look-ahead)
        |
        v
  AnalystAgent
        |
        v
  Scores, market volatility
        |
        v
Client IPS (hard limits)
        |
        v
construct(): Feasible target weights
(Water-filling + capped allocation)
        |
        v
  RiskAgent
(Drawdown / volatility hysteresis)
        |
        v
Defensive anchor
        |
        v
  ExecutionAgent
(Integer-lot atomic Basket)
(Sells fund buys, ADV-capped)
        |
        v
  Compliance Gate (Veto)
        |
        +-- Suitability
        +-- Participation
        +-- Turnover
        +-- Cash >= 0 / No short
        +-- No new or worse violation
        +-- Liquidity buffer
        |
        v
  Approval Token
        |
        v
Commit (Ledger + Audit Log)
        |
        v
End-of-day Exact Integer Audit
(Independent implementation)
```

### Daily Execution Per Client

1. Mark-to-market + interest.
2. Apply pending IPS changes.
3. Perform same-close **repair** if drift entered the trigger tier.
4. Process withdrawals/contributions (full → partial → declined).
5. Execute de-risk transition or monthly rebalance.
6. Perform EOD exact audit + NAV identity check.

## Project Structure

```text
README.md            Project documentation
SUBMISSION.md        Technical write-up (<= 800 words)
Dockerfile           Pinned base image + pinned requirements
requirements.txt     Fully pinned (test runner only)
Makefile             Run / local / test

src/yubi_pm/
  models.py          Asset, IPS, Portfolio, Order, Basket
                     (money = integer paise)
  market.py          28-asset factor market, stress events,
                     lazy generation
  clients.py         50 client IPSs, funding,
                     scheduled life events
  construct.py       Constraint-feasible target construction
  agents.py          Analyst, Risk, Execution
  compliance.py      Rule engine, exact integer auditor,
                     Gate (sole minter of Approval)
  ledger.py          Cost model, atomic basket application,
                     NAV identity
  simulation.py      Orchestrator + policies
                     (managed / unguarded / naive baselines)
  auditlog.py        Hash-chained audit trail
  __main__.py        End-to-end runner

tests/
  construct, rules, gate fuzz, ledger, simulation,
  stress, audit/determinism
```

## Hard Rules Enforced Per Client (IPS)

- Risk suitability
- Asset, sector, and asset-class exclusions
- Credit-quality floor
- Single-name cap (sovereign/MMF/cash exempt)
- Equity sector cap
- Asset-class minimum/maximum bands (including minimum cash)
- Liquidity buffer
- No short selling
- No leverage
- ADV participation cap
- Monthly turnover cap (discretionary trades)
- Minimum account size

## Notes

- Market data is synthetic and seeded (`seed=7` sample; other seeds are out-of-sample).
- Same seed ⇒ bit-identical audit-log head hash.
