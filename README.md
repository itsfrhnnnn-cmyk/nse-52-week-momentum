# NSE 52-Week High / 40-Week EMA Momentum Backtest

A reproducible Python backtest scaffold for the rules supplied by the strategy owner.

## Strategy rules

- Universe: NSE listed equities, including delisted securities; SME included by default.
- Entry: adjusted daily close exceeds the maximum adjusted close of the prior 252 trading sessions.
- Exit: completed weekly adjusted close is below its 40-week EMA.
- Execution: next available trading session open after the signal.
- Allocation: equal weight at the first trading session of each calendar year.
- Between annual rebalances: newly qualifying stocks are purchased using available cash; simultaneous signals split available cash equally. Existing positions are not resized until the annual rebalance.
- Long only; no leverage.

The annual rebalance and interim-entry treatment are explicit implementation assumptions because the original description did not specify how new entrants are funded between annual rebalances. Change these rules in `src/backtest.py` if the intended interpretation differs.

## Data source

Use [NSEDATA4ME](https://github.com/ancap97/NSEDATA4ME), which documents daily NSE EOD prices, historical/delisted securities, symbol changes and split/bonus adjustments. Its own documentation states that dividends and rights issues are not included in its price adjustment. Therefore this implementation reports **price returns, not dividend-inclusive total returns**. See upstream repository and its GPL-3.0 license before redistributing its code/data.

Clone and sync the data locally (Windows PowerShell):

```powershell
git clone https://github.com/ancap97/NSEDATA4ME.git
cd NSEDATA4ME
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python sync.py
```

The upstream project's README describes the first snapshot download as approximately 430 MB and a local disk requirement of roughly 450 MB plus incremental daily reports. The snapshot is on its `data` branch and is refreshed by its maintainer. Run its health check before using it:

```powershell
.venv\Scripts\python healthcheck.py
```

## Run this backtest

From this project's directory, install requirements and run:

```powershell
python -m pip install -r requirements.txt
python src\backtest.py --data-repo ..\NSEDATA4ME --start 2016-12-14 --end 2026-12-14 --capital 1000000 --fee-bps 10 --slippage-bps 10
```

Outputs are written to `results/`:

- `metrics.json`
- `equity_curve.csv`
- `trade_log.csv`
- `holdings_history.csv`

Defaults are ₹10 lakh starting capital, 10 bps fee and 10 bps slippage per side. These are configurable assumptions, not a claim about the user's actual brokerage or execution costs.

## Important methodology notes / limitations

1. **Price return only:** dividends are excluded. A total-return version needs a dividend cash-flow/reinvestment dataset and should be run separately.
2. **Corporate actions:** upstream prices are adjusted for splits/bonuses and certain other actions. The upstream documentation describes its adjustment methodology and warnings; inspect its health check and adjustment warnings.
3. **Universe:** historical and delisted names are included. SME securities are included by default because the request said total NSE equity market; pass `--exclude-sme` to omit SME. The strategy may be materially affected by liquidity, suspensions and price-band constraints, which are not fully modeled here.
4. **No liquidity screen:** no turnover/market-cap filter was supplied. Thinly traded names can create unrealistic fills.
5. **Execution:** next available open is modeled with a flat slippage assumption. Circuit limits, suspensions, partial fills and market impact are not modeled.
6. **Weekly timing:** weekly bars are Friday-ending bars using the last available close in that week. A weekly exit signal is executed at the next available session open.
7. **Annual rebalance:** performed on the first trading session of each calendar year. Between those dates, new entries use available cash and do not trigger a full portfolio resize.
8. **Benchmark:** no benchmark is embedded in this first engine. Add Nifty 500 TRI or a suitable broad-market total-return index once a reliable historical TRI series is sourced.
9. **No performance claim:** do not interpret a run as validated until data health checks, spot checks, trade-level review and bias checks are completed.

## Tests

```bash
python -m pytest -q
```

The included test uses synthetic data to test software execution only. It is not a strategy performance result.
