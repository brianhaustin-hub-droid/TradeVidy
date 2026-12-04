import unittest

import numpy as np
import pandas as pd

from tradevidy.indicators import INDICATOR_COLUMNS, add_indicators, indicator_ready


def sample_candles(n: int = 180) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, n))
    close = np.maximum(close, 1.0)
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    high = np.maximum(open_, close) + rng.uniform(0.1, 1.0, n)
    low = np.minimum(open_, close) - rng.uniform(0.1, 1.0, n)
    low = np.maximum(low, 0.5)
    volume = rng.uniform(100.0, 1000.0, n)
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC").asi8
            // 1_000_000,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


class IndicatorTests(unittest.TestCase):
    def test_all_indicator_columns_are_present(self) -> None:
        out = add_indicators(sample_candles())
        for column in INDICATOR_COLUMNS:
            self.assertIn(column, out.columns)

    def test_latest_values_are_finite(self) -> None:
        out = add_indicators(sample_candles())
        self.assertTrue(indicator_ready(out))
        last = out.iloc[-1]
        for column in INDICATOR_COLUMNS:
            self.assertTrue(np.isfinite(float(last[column])), column)

    def test_rsi_and_stochrsi_ranges(self) -> None:
        out = add_indicators(sample_candles())
        tail = out.dropna(subset=list(INDICATOR_COLUMNS))
        self.assertFalse(tail.empty)
        self.assertTrue(((tail["rsi"] >= 0.0) & (tail["rsi"] <= 100.0)).all())
        self.assertTrue(((tail["stochrsi"] >= 0.0) & (tail["stochrsi"] <= 1.0)).all())

    def test_bollinger_band_order(self) -> None:
        out = add_indicators(sample_candles())
        tail = out.dropna(subset=["bb_lower", "bb_mid", "bb_upper"])
        self.assertTrue((tail["bb_lower"] <= tail["bb_mid"]).all())
        self.assertTrue((tail["bb_mid"] <= tail["bb_upper"]).all())


if __name__ == "__main__":
    unittest.main()
