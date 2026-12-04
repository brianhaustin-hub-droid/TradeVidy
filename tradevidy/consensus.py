"""5-indicator consensus rules.

Default strategy mode: trend-following.

Each indicator emits one vote on the latest closed candle:
    +1 = LONG, -1 = SHORT, 0 = neutral.

Consensus modes:
    four_of_five  : score >= +4 / <= -4
    five_of_five  : score == +5 / -5
    pairwise_or   : (RSI AND MACD) OR (Bollinger AND OBV)

The score is still stored for transparency, even when pairwise_or is selected.
"""

from __future__ import annotations

from typing import Dict, Mapping

import pandas as pd

VOTE_KEYS = ("rsi", "stochrsi", "macd", "bollinger", "obv")
CONSENSUS_MODES = ("four_of_five", "five_of_five", "pairwise_or")


def compute_votes(last: pd.Series, prev: pd.Series) -> Dict[str, int]:
    """Compute one vote per indicator from the latest two closed candles."""
    votes: Dict[str, int] = {}

    # RSI(14): momentum above/below 50 and rising/falling.
    rsi = float(last["rsi"])
    prev_rsi = float(prev["rsi"])
    if rsi > 50.0 and rsi > prev_rsi:
        votes["rsi"] = 1
    elif rsi < 50.0 and rsi < prev_rsi:
        votes["rsi"] = -1
    else:
        votes["rsi"] = 0

    # StochRSI: K/D direction, avoiding extreme overbought/oversold entries.
    k = float(last["stochrsi_k"])
    d = float(last["stochrsi_d"])
    if k > d and k < 0.80:
        votes["stochrsi"] = 1
    elif k < d and k > 0.20:
        votes["stochrsi"] = -1
    else:
        votes["stochrsi"] = 0

    # MACD: line above/below signal and histogram confirming.
    macd = float(last["macd"])
    macd_signal = float(last["macd_signal"])
    macd_hist = float(last["macd_hist"])
    if macd > macd_signal and macd_hist > 0.0:
        votes["macd"] = 1
    elif macd < macd_signal and macd_hist < 0.0:
        votes["macd"] = -1
    else:
        votes["macd"] = 0

    # Bollinger Bands: trend side of middle band + breakout/expansion confirmation.
    close = float(last["close"])
    bb_mid = float(last["bb_mid"])
    bb_upper = float(last["bb_upper"])
    bb_lower = float(last["bb_lower"])
    bb_bandwidth = float(last["bb_bandwidth"])
    prev_bandwidth = float(prev["bb_bandwidth"])
    expanding = bb_bandwidth > prev_bandwidth

    if close > bb_mid and (close > bb_upper or expanding):
        votes["bollinger"] = 1
    elif close < bb_mid and (close < bb_lower or expanding):
        votes["bollinger"] = -1
    else:
        votes["bollinger"] = 0

    # OBV: volume accumulation/distribution versus its moving average and prior value.
    obv = float(last["obv"])
    obv_ma = float(last["obv_ma20"])
    prev_obv = float(prev["obv"])
    if obv > obv_ma and obv > prev_obv:
        votes["obv"] = 1
    elif obv < obv_ma and obv < prev_obv:
        votes["obv"] = -1
    else:
        votes["obv"] = 0

    return votes


def score_votes(votes: Mapping[str, int]) -> int:
    return sum(int(votes.get(key, 0)) for key in VOTE_KEYS)


def decide(votes: Mapping[str, int], mode: str = "four_of_five") -> str:
    """Return LONG, SHORT, or NONE for the configured consensus mode."""
    normalized_mode = mode.strip().lower()
    if normalized_mode not in CONSENSUS_MODES:
        raise ValueError(
            f"Unknown consensus mode {mode!r}; choose one of {CONSENSUS_MODES}"
        )

    score = score_votes(votes)

    if normalized_mode == "four_of_five":
        is_long = score >= 4
        is_short = score <= -4
    elif normalized_mode == "five_of_five":
        is_long = score == 5
        is_short = score == -5
    else:
        is_long = (
            int(votes.get("rsi", 0)) > 0 and int(votes.get("macd", 0)) > 0
        ) or (
            int(votes.get("bollinger", 0)) > 0 and int(votes.get("obv", 0)) > 0
        )
        is_short = (
            int(votes.get("rsi", 0)) < 0 and int(votes.get("macd", 0)) < 0
        ) or (
            int(votes.get("bollinger", 0)) < 0 and int(votes.get("obv", 0)) < 0
        )

    # If the two sides conflict, stand aside rather than guess.
    if is_long and is_short:
        return "NONE"
    if is_long:
        return "LONG"
    if is_short:
        return "SHORT"
    return "NONE"


def confidence_label(signal: str) -> str:
    return "HIGH" if signal in {"LONG", "SHORT"} else "NEUTRAL"


def format_votes(votes: Mapping[str, int]) -> str:
    return ", ".join(f"{key}={int(votes.get(key, 0)):+d}" for key in VOTE_KEYS)
