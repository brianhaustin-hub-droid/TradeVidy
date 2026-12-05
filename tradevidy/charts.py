"""Signal chart rendering for TradeVidy alerts.

Renders a dark-themed PNG with the price panel (Bollinger Bands + EMAs),
volume, RSI and MACD, using the same indicator math as the engine.
Returns raw PNG bytes so the alert can be sent without touching disk.
"""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Optional, Sequence

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from .indicators import add_indicators  # noqa: E402

logger = logging.getLogger(__name__)

BG = "#0d1117"
PANEL = "#0d1117"
GRID = "#21262d"
TEXT = "#c9d1d9"
MUTED = "#8b949e"
GREEN = "#3fb950"
RED = "#f85149"
BLUE = "#58a6ff"
PURPLE = "#bc8cff"
AMBER = "#d29922"


def _last_positive(series: pd.Series) -> float:
    values = series.dropna()
    return float(values.iloc[-1]) if len(values) else 0.0


def render_signal_chart(
    candles: Sequence[dict],
    symbol: str,
    timeframe: str,
    signal: str,
    score: int,
) -> Optional[bytes]:
    """Render one PNG for a signal. Returns None when there is too little data."""
    if len(candles) < 30:
        return None

    frame = pd.DataFrame(candles)
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = frame[column].astype(float)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True)

    try:
        frame = add_indicators(frame)
    except Exception:  # noqa: BLE001 - a chart must never stop an alert
        logger.exception("Indicator math failed while rendering chart")
        return None

    frame = frame.tail(140).reset_index(drop=True)
    x = np.arange(len(frame))

    fig = plt.figure(figsize=(10, 7.4), dpi=110, facecolor=BG)
    grid = fig.add_gridspec(
        4, 1, height_ratios=[4.4, 0.9, 1.1, 1.1], hspace=0.08,
        left=0.07, right=0.97, top=0.9, bottom=0.06,
    )
    ax_price = fig.add_subplot(grid[0])
    ax_vol = fig.add_subplot(grid[1], sharex=ax_price)
    ax_rsi = fig.add_subplot(grid[2], sharex=ax_price)
    ax_macd = fig.add_subplot(grid[3], sharex=ax_price)

    for ax in (ax_price, ax_vol, ax_rsi, ax_macd):
        ax.set_facecolor(PANEL)
        ax.grid(True, color=GRID, linewidth=0.6, alpha=0.7)
        ax.tick_params(colors=MUTED, labelsize=8)
        for spine in ax.spines.values():
            spine.set_color(GRID)

    # Price + Bollinger + EMAs
    close = frame["close"]
    ax_price.plot(x, close, color=TEXT, linewidth=1.2, label="Close")
    ax_price.fill_between(
        x, frame["bb_lower"], frame["bb_upper"], color=BLUE, alpha=0.08
    )
    ax_price.plot(x, frame["bb_upper"], color=BLUE, linewidth=0.7, alpha=0.7)
    ax_price.plot(x, frame["bb_lower"], color=BLUE, linewidth=0.7, alpha=0.7)
    ax_price.plot(
        x, close.ewm(span=21, adjust=False).mean(), color=AMBER, linewidth=0.9, label="EMA21"
    )
    ax_price.plot(
        x, close.ewm(span=50, adjust=False).mean(), color=PURPLE, linewidth=0.9, label="EMA50"
    )

    color = GREEN if signal == "LONG" else RED if signal == "SHORT" else MUTED
    ax_price.scatter(
        [x[-1]], [close.iloc[-1]], color=color, s=60, zorder=5,
        edgecolors="white", linewidths=0.8,
    )
    marker = "▲ LONG" if signal == "LONG" else "▼ SHORT" if signal == "SHORT" else "● NONE"
    ax_price.set_title(
        f"{symbol} · {timeframe} · {marker} · score {score:+d}/5",
        color=TEXT, fontsize=12, loc="left", pad=10,
    )
    ax_price.legend(
        loc="upper left", fontsize=7, facecolor=PANEL, edgecolor=GRID, labelcolor=MUTED
    )
    ax_price.tick_params(labelbottom=False)

    # Volume
    up = frame["close"] >= frame["open"]
    ax_vol.bar(x, frame["volume"], color=np.where(up, GREEN, RED), width=0.7, alpha=0.6)
    ax_vol.tick_params(labelbottom=False)
    ax_vol.set_ylabel("Vol", color=MUTED, fontsize=7)

    # RSI
    ax_rsi.plot(x, frame["rsi"], color=AMBER, linewidth=0.9)
    ax_rsi.axhline(70, color=RED, linewidth=0.5, alpha=0.6)
    ax_rsi.axhline(30, color=GREEN, linewidth=0.5, alpha=0.6)
    ax_rsi.fill_between(x, frame["rsi"], 70, where=frame["rsi"] >= 70, color=RED, alpha=0.2)
    ax_rsi.fill_between(x, frame["rsi"], 30, where=frame["rsi"] <= 30, color=GREEN, alpha=0.2)
    ax_rsi.set_ylim(0, 100)
    ax_rsi.set_ylabel("RSI", color=MUTED, fontsize=7)
    ax_rsi.tick_params(labelbottom=False)

    # MACD
    hist = frame["macd_hist"]
    ax_macd.bar(x, hist, color=np.where(hist >= 0, GREEN, RED), width=0.7, alpha=0.7)
    ax_macd.plot(x, frame["macd"], color=BLUE, linewidth=0.8)
    ax_macd.plot(x, frame["macd_signal"], color=AMBER, linewidth=0.8)
    ax_macd.set_ylabel("MACD", color=MUTED, fontsize=7)

    labels = [
        frame["timestamp"].iloc[i].strftime("%m-%d %H:%M")
        if i in {0, len(frame) - 1}
        else (frame["timestamp"].iloc[i].strftime("%H:%M") if i % 20 == 0 else "")
        for i in range(len(frame))
    ]
    ax_macd.set_xticks(x[::1])
    ax_macd.set_xticklabels(labels, rotation=0)

    fig.text(
        0.97, 0.955, "TradeVidy", color=MUTED, fontsize=9, ha="right", style="italic"
    )
    fig.text(
        0.07, 0.955, frame["timestamp"].iloc[-1].strftime("%Y-%m-%d %H:%M UTC"),
        color=MUTED, fontsize=8, ha="left",
    )

    buffer = BytesIO()
    fig.savefig(buffer, format="png", facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()
