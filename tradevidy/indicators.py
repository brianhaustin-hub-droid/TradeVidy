"""Indicator calculations for the TradeVidy RBA engine.

Pure pandas/NumPy fallback. This keeps the 4 GB Windows PC dependency-light:
no compiled TA-Lib wheel is required for the MVP.

Indicators:
- RSI(14)
- StochRSI(14, 14, 3, 3)
- MACD(12, 26, 9)
- Bollinger Bands(20, 2)
- OBV + OBV moving average(20)
"""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np
import pandas as pd

INDICATOR_COLUMNS: Tuple[str, ...] = (
    "rsi",
    "stochrsi",
    "stochrsi_k",
    "stochrsi_d",
    "macd",
    "macd_signal",
    "macd_hist",
    "bb_mid",
    "bb_upper",
    "bb_lower",
    "bb_bandwidth",
    "obv",
    "obv_ma20",
)


def _wilder_rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))

    # RSI edge cases: only gains, only losses, or completely flat.
    rsi = rsi.mask((avg_loss == 0.0) & (avg_gain > 0.0), 100.0)
    rsi = rsi.mask((avg_loss > 0.0) & (avg_gain == 0.0), 0.0)
    rsi = rsi.mask((avg_loss == 0.0) & (avg_gain == 0.0), 50.0)
    return rsi


def add_indicators(
    df: pd.DataFrame,
    rsi_period: int = 14,
    stoch_period: int = 14,
    stoch_k_period: int = 3,
    stoch_d_period: int = 3,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    bb_period: int = 20,
    bb_std: float = 2.0,
    obv_ma_period: int = 20,
) -> pd.DataFrame:
    """Return a copy of the candle frame with all indicator columns."""
    required = {"open", "high", "low", "close", "volume"}
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(f"Cannot calculate indicators; missing columns: {sorted(missing)}")
    if len(df) < 2:
        raise ValueError("At least two candles are required")

    out = df.copy()
    close = out["close"].astype(float)
    volume = out["volume"].astype(float)

    # RSI
    out["rsi"] = _wilder_rsi(close, rsi_period)

    # StochRSI
    rsi_min = out["rsi"].rolling(stoch_period, min_periods=stoch_period).min()
    rsi_max = out["rsi"].rolling(stoch_period, min_periods=stoch_period).max()
    denominator = rsi_max - rsi_min
    stoch = (out["rsi"] - rsi_min) / denominator.replace(0.0, np.nan)
    stoch = stoch.mask(denominator == 0.0, 0.5)
    out["stochrsi"] = stoch
    out["stochrsi_k"] = stoch.rolling(
        stoch_k_period, min_periods=stoch_k_period
    ).mean()
    out["stochrsi_d"] = out["stochrsi_k"].rolling(
        stoch_d_period, min_periods=stoch_d_period
    ).mean()

    # MACD
    ema_fast = close.ewm(span=macd_fast, adjust=False, min_periods=macd_fast).mean()
    ema_slow = close.ewm(span=macd_slow, adjust=False, min_periods=macd_slow).mean()
    out["macd"] = ema_fast - ema_slow
    out["macd_signal"] = out["macd"].ewm(
        span=macd_signal, adjust=False, min_periods=macd_signal
    ).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    # Bollinger Bands
    out["bb_mid"] = close.rolling(bb_period, min_periods=bb_period).mean()
    std = close.rolling(bb_period, min_periods=bb_period).std(ddof=0)
    out["bb_upper"] = out["bb_mid"] + (bb_std * std)
    out["bb_lower"] = out["bb_mid"] - (bb_std * std)
    out["bb_bandwidth"] = (out["bb_upper"] - out["bb_lower"]) / out["bb_mid"].replace(
        0.0, np.nan
    )

    # On-Balance Volume
    direction = np.sign(close.diff()).fillna(0.0)
    out["obv"] = (direction * volume).cumsum()
    out["obv_ma20"] = out["obv"].rolling(
        obv_ma_period, min_periods=obv_ma_period
    ).mean()

    return out


def indicator_ready(df: pd.DataFrame) -> bool:
    """True when the latest two rows have every indicator value."""
    if len(df) < 2:
        return False
    tail = df.iloc[-2:]
    return not tail[list(INDICATOR_COLUMNS)].isna().any().any()


def last_two_rows(df: pd.DataFrame) -> Tuple[pd.Series, pd.Series]:
    if not indicator_ready(df):
        raise ValueError("Indicators are not ready for the latest closed candles")
    return df.iloc[-1], df.iloc[-2]


def indicator_snapshot(df: pd.DataFrame) -> Dict[str, float]:
    """Small JSON-friendly snapshot for logs or Supabase storage."""
    if len(df) == 0:
        return {}
    last = df.iloc[-1]
    return {column: float(last[column]) for column in INDICATOR_COLUMNS}
