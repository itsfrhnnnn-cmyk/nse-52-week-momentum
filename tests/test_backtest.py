import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd
from backtest import run_backtest


def test_engine_runs_and_returns_nav():
    dates = pd.bdate_range("2014-01-01", periods=3000)
    # A smooth rising series generates 252-session highs; one symbol is sufficient
    # to test execution and portfolio accounting, not economic performance.
    close = np.linspace(100, 500, len(dates))
    data = pd.DataFrame({"date": dates, "symbol": "TEST", "open": close * 0.999,
                         "close": close, "series": "EQ"})
    out = run_backtest(data, start=str(dates[260].date()), end=str(dates[-1].date()),
                       initial_capital=100000, fee_bps=0, slippage_bps=0)
    assert len(out["equity"]) > 0
    assert out["equity"].nav.notna().all()
    assert out["metrics"]["ending_nav_inr"] > 0
