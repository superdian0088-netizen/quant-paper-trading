# quant-paper-trading

**PAPER ONLY.** Public-data research: Polymarket daily-max-temperature paper trading (Leaderboard A) and Binance USDT-M perpetual paper strategies (B, C).
No exchange or Polymarket account, no API keys, no orders — only public market data and simulated fills.

Forward window: 2026-12-08 00:00 → 2027-01-08 00:00 Asia/Taipei (2026-12-07T16:00Z → 2027-01-07T16:00Z).

## How it runs (GitHub Actions, 24/7)
| Workflow | Schedule (UTC) | Runs |
|---|---|---|
| `wx-scan` | `*/10 * * * *` | `python src/wx_collector.py --once` (frozen wx_v1) |
| `crypto-run` | `3 * * * *` | `python src/crypto_paper.py --once` then `python src/crypto_aggr.py --once` (frozen crypto_v1, crypto_aggr_v1) |
| `verify-freeze` | daily + on push | re-hashes every frozen file against `config/FREEZE_*.json` |

* **Code/config** live on `main`. Frozen files (listed in `config/FREEZE_*.json`) must never change; engines refuse to trade if a hash differs.
* **Ledgers & state** live on the `data` branch (`ledgers/`, `logs/`, `status/`), committed after every run.
* **Raw order-book snapshots + forecast inputs** (large parquet) are attached per scan to daily Releases `wxdata-YYYY-MM-DD` as `wx_<stamp>.tar.gz` (extract at repo root).
* GitHub may delay scheduled runs by minutes under load; a missed scan simply shows up as a gap in `report.py`.

## Read the results
```
git clone https://github.com/superdian0088-netizen/quant-paper-trading && cd quant-paper-trading
git worktree add state origin/data   # or: git checkout data
cp -r state/ledgers ledgers && pip install -r requirements.txt && python report.py
```
Full methodology: [docs/LAB_README.md](docs/LAB_README.md).

## Branches
* `main` — code, frozen config, workflows.
* `data` — ledgers / status written after every Actions run (and, currently, a copy of the workflow files).

> This repo's **default branch is `data`** because that branch was pushed first to an empty repo, and a fine-grained PAT cannot change the default (needs the Administration permission). GitHub only registers `schedule` and `workflow_dispatch` from the default branch, so the workflow YAML is also kept on `data`. The jobs themselves always `checkout` `main` for code. If you can, switch Settings → General → Default branch to `main`; after that the YAML on `data` is only a fallback.

