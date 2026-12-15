"""Daily NSE 52-week closing-high / weekly 40-week EMA momentum backtest.

Price-return engine. Dividends are not included in the upstream NSEDATA4ME
adjusted prices; see README before interpreting results.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd

START = "2016-12-14"
END = "2026-12-14"


def load_nsedata(repo: str, start: str = START, end: str = END, include_sme: bool = True) -> pd.DataFrame:
    """Load survivorship-aware NSE EOD data from a local NSEDATA4ME clone."""
    repo_path = str(Path(repo).resolve())
    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)
    from loader import load_data
    # Warm-up data is required for 252-session highs and 40-week EMA.
    data = load_data(
        start_date=(pd.Timestamp(start) - pd.Timedelta(days=800)).strftime("%Y-%m-%d"),
        end_date=end,
        include_delisted=True,
        include_sme=include_sme,
        adjusted=True,
        columns=["date", "symbol", "series", "open", "high", "low", "close", "volume", "turnover"],
    )
    data["date"] = pd.to_datetime(data["date"])
    return data


def _make_signals(panel: dict[str, pd.DataFrame]) -> tuple[dict, dict]:
    entries, exits = {}, {}
    for sym, df in panel.items():
        close = df["close"].astype(float)
        # Current close must exceed the highest close of the PRIOR 252 sessions.
        prior_high = close.shift(1).rolling(252, min_periods=252).max()
        raw_entry = (close > prior_high).fillna(False)
        # Signals are known only after the close: execute at the NEXT available open.
        entry_exec = pd.Series(False, index=df.index)
        signal_dates = np.flatnonzero(raw_entry.to_numpy())
        for signal_pos in signal_dates:
            if signal_pos + 1 < len(df.index):
                entry_exec.iloc[signal_pos + 1] = True
        entries[sym] = entry_exec

        # Weekly close is the final available daily close in each Friday-ending week.
        weekly = close.resample("W-FRI").last().dropna()
        ema40 = weekly.ewm(span=40, adjust=False, min_periods=40).mean()
        weekly_exit = (weekly < ema40).fillna(False)
        # A weekly signal is actionable only on the next available market session.
        ex = pd.Series(False, index=df.index)
        for week_end, flag in weekly_exit.items():
            if not flag:
                continue
            next_sessions = df.index[df.index > week_end]
            if len(next_sessions):
                ex.loc[next_sessions[0]] = True
        exits[sym] = ex
    return entries, exits


def run_backtest(data: pd.DataFrame, start: str = START, end: str = END,
                 initial_capital: float = 1_000_000.0,
                 fee_bps: float = 10.0, slippage_bps: float = 10.0,
                 include_sme: bool = True) -> dict[str, pd.DataFrame | dict]:
    required = {"date", "symbol", "open", "close"}
    missing = required - set(data.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")
    d = data.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d[(d.date <= pd.Timestamp(end))].copy()
    d = d.dropna(subset=["date", "symbol", "open", "close"])
    d = d[(d.open > 0) & (d.close > 0)]
    if not include_sme and "series" in d:
        d = d[~d.series.astype(str).isin(["SM", "ST"])]
    d = d.sort_values(["symbol", "date"]).drop_duplicates(["symbol", "date"], keep="last")

    # Use common trading calendar. Forward-fill close solely for NAV marking;
    # do not forward-fill open prices or generate signals on missing observations.
    symbols = sorted(d.symbol.unique())
    panel = {s: x.set_index("date").sort_index()[["open", "close"]]
             for s, x in d.groupby("symbol", sort=False)}
    entries, exits = _make_signals(panel)
    calendar = pd.DatetimeIndex(sorted(set().union(*(set(x.index) for x in panel.values()))))
    calendar = calendar[(calendar >= pd.Timestamp(start)) & (calendar <= pd.Timestamp(end))]
    if len(calendar) == 0:
        raise ValueError("No rows in requested backtest window")

    fee = fee_bps / 10_000.0
    slip = slippage_bps / 10_000.0
    cash = float(initial_capital)
    positions: dict[str, float] = {}  # shares, priced on adjusted price series
    last_close: dict[str, float] = {}
    trades, equity_rows, holding_rows = [], [], []
    previous_year = None

    for i, date in enumerate(calendar):
        # Update marks from today's observed closes.
        for s, p in panel.items():
            if date in p.index:
                last_close[s] = float(p.at[date, "close"])

        # Execute queued exit signals at today's open. Exit before new entries.
        todays_exits = []
        for s in list(positions):
            if s in panel and date in exits[s].index and bool(exits[s].at[date]):
                if date in panel[s].index and pd.notna(panel[s].at[date, "open"]):
                    todays_exits.append(s)
        for s in todays_exits:
            op = float(panel[s].at[date, "open"])
            qty = positions.pop(s)
            px = op * (1 - slip)
            gross = qty * px
            cost = gross * fee
            cash += gross - cost
            trades.append({"date": date, "symbol": s, "side": "SELL", "shares": qty,
                           "price": px, "gross_value": gross, "fees": cost,
                           "reason": "weekly_close_below_40w_ema"})

        # Annual rebalance: first trading session of each calendar year.
        if previous_year is None or date.year != previous_year:
            held = [s for s in positions if date in panel[s].index]
            if held:
                nav_pre = cash + sum(positions[s] * float(panel[s].at[date, "open"])
                                     for s in held)
                target_value = nav_pre / len(held)
                for s in held:
                    op = float(panel[s].at[date, "open"])
                    old_qty = positions[s]
                    target_qty = max(0.0, target_value / op)
                    delta = target_qty - old_qty
                    if abs(delta) < 1e-10:
                        continue
                    if delta > 0:
                        px = op * (1 + slip)
                        spend = delta * px
                        fee_cost = spend * fee
                        if spend + fee_cost > cash:
                            delta = max(0.0, cash / (px * (1 + fee)))
                            spend = delta * px
                            fee_cost = spend * fee
                        cash -= spend + fee_cost
                        positions[s] += delta
                        side = "BUY"
                    else:
                        qty = -delta
                        px = op * (1 - slip)
                        proceeds = qty * px
                        fee_cost = proceeds * fee
                        cash += proceeds - fee_cost
                        positions[s] -= qty
                        side = "SELL"
                    trades.append({"date": date, "symbol": s, "side": side,
                                   "shares": abs(delta), "price": px,
                                   "gross_value": abs(delta) * px, "fees": fee_cost,
                                   "reason": "annual_equal_weight_rebalance"})
            previous_year = date.year

        # Entry signal from prior close, executed at next available open.
        # If several names trigger on the same date, deploy available cash equally.
        todays_entries = [s for s in symbols if s not in positions and
                          date in entries[s].index and bool(entries[s].at[date]) and
                          date in panel[s].index]
        todays_entries = [s for s in todays_entries if float(panel[s].at[date, "open"]) > 0]
        if todays_entries and cash > 0:
            budget_each = cash / len(todays_entries)
            for s in todays_entries:
                op = float(panel[s].at[date, "open"])
                px = op * (1 + slip)
                qty = budget_each / (px * (1 + fee))
                gross = qty * px
                fee_cost = gross * fee
                if qty > 0:
                    positions[s] = qty
                    cash -= gross + fee_cost
                    trades.append({"date": date, "symbol": s, "side": "BUY", "shares": qty,
                                   "price": px, "gross_value": gross, "fees": fee_cost,
                                   "reason": "new_252_session_closing_high"})

        # Mark portfolio at close. If a security has no print today, carry its last close.
        holdings_value = sum(qty * last_close[s] for s, qty in positions.items() if s in last_close)
        nav = cash + holdings_value
        equity_rows.append({"date": date, "cash": cash, "holdings_value": holdings_value,
                            "nav": nav, "n_positions": len(positions)})
        for s, qty in positions.items():
            if s in last_close:
                holding_rows.append({"date": date, "symbol": s, "shares": qty,
                                     "close": last_close[s], "market_value": qty * last_close[s],
                                     "weight": (qty * last_close[s] / nav) if nav else np.nan})

    equity = pd.DataFrame(equity_rows).set_index("date")
    equity["daily_return"] = equity.nav.pct_change().fillna(0.0)
    trades_df = pd.DataFrame(trades)
    holdings = pd.DataFrame(holding_rows)
    metrics = calculate_metrics(equity, trades_df, initial_capital)
    return {"equity": equity, "trades": trades_df, "holdings": holdings, "metrics": metrics}


def calculate_metrics(equity: pd.DataFrame, trades: pd.DataFrame, initial_capital: float) -> dict:
    nav = equity.nav.astype(float)
    daily = nav.pct_change().dropna()
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    cagr = (nav.iloc[-1] / initial_capital) ** (1 / years) - 1 if years > 0 and nav.iloc[-1] > 0 else np.nan
    dd = nav / nav.cummax() - 1
    vol = daily.std(ddof=1) * np.sqrt(252) if len(daily) > 1 else np.nan
    sharpe = (daily.mean() * 252) / vol if vol and vol > 0 else np.nan
    downside = daily[daily < 0].std(ddof=1) * np.sqrt(252) if (daily < 0).sum() > 1 else np.nan
    sortino = (daily.mean() * 252) / downside if downside and downside > 0 else np.nan
    sells = trades[trades.side == "SELL"] if not trades.empty else pd.DataFrame()
    buys = trades[trades.side == "BUY"] if not trades.empty else pd.DataFrame()
    return {
        "start": str(nav.index[0].date()), "end": str(nav.index[-1].date()),
        "initial_capital_inr": float(initial_capital), "ending_nav_inr": float(nav.iloc[-1]),
        "total_return": float(nav.iloc[-1] / initial_capital - 1), "cagr": float(cagr),
        "max_drawdown": float(dd.min()), "annualized_volatility": float(vol),
        "sharpe_rf0": float(sharpe), "sortino_rf0": float(sortino),
        "trading_days": int(len(equity)), "trade_events": int(len(trades)),
        "buy_events": int(len(buys)), "sell_events": int(len(sells)),
        "ending_positions": int(equity.n_positions.iloc[-1]),
        "total_fees_inr": float(trades.fees.sum()) if not trades.empty else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-repo", required=True, help="Path to local NSEDATA4ME clone")
    ap.add_argument("--start", default=START)
    ap.add_argument("--end", default=END)
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--fee-bps", type=float, default=10)
    ap.add_argument("--slippage-bps", type=float, default=10)
    ap.add_argument("--exclude-sme", action="store_true")
    ap.add_argument("--out", default="results")
    args = ap.parse_args()
    data = load_nsedata(args.data_repo, args.start, args.end, not args.exclude_sme)
    result = run_backtest(data, args.start, args.end, args.capital,
                          args.fee_bps, args.slippage_bps, not args.exclude_sme)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    result["equity"].to_csv(out / "equity_curve.csv")
    result["trades"].to_csv(out / "trade_log.csv", index=False)
    result["holdings"].to_csv(out / "holdings_history.csv", index=False)
    (out / "metrics.json").write_text(json.dumps(result["metrics"], indent=2))
    print(json.dumps(result["metrics"], indent=2))

if __name__ == "__main__":
    main()
