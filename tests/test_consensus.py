import unittest

import pandas as pd

from tradevidy.consensus import compute_votes, decide, format_votes, score_votes


def bullish_rows():
    last = pd.Series(
        {
            "rsi": 62.0,
            "stochrsi_k": 0.55,
            "stochrsi_d": 0.45,
            "macd": 1.2,
            "macd_signal": 0.8,
            "macd_hist": 0.4,
            "close": 110.0,
            "bb_mid": 105.0,
            "bb_upper": 115.0,
            "bb_lower": 95.0,
            "bb_bandwidth": 0.10,
            "obv": 100.0,
            "obv_ma20": 90.0,
        }
    )
    prev = pd.Series(
        {
            "rsi": 58.0,
            "stochrsi_k": 0.40,
            "stochrsi_d": 0.45,
            "macd": 1.0,
            "macd_signal": 0.8,
            "macd_hist": 0.2,
            "close": 108.0,
            "bb_mid": 104.0,
            "bb_upper": 114.0,
            "bb_lower": 94.0,
            "bb_bandwidth": 0.08,
            "obv": 95.0,
            "obv_ma20": 89.0,
        }
    )
    return last, prev


def bearish_rows():
    last = pd.Series(
        {
            "rsi": 38.0,
            "stochrsi_k": 0.40,
            "stochrsi_d": 0.50,
            "macd": -1.2,
            "macd_signal": -0.8,
            "macd_hist": -0.4,
            "close": 100.0,
            "bb_mid": 105.0,
            "bb_upper": 115.0,
            "bb_lower": 95.0,
            "bb_bandwidth": 0.10,
            "obv": 80.0,
            "obv_ma20": 90.0,
        }
    )
    prev = pd.Series(
        {
            "rsi": 45.0,
            "stochrsi_k": 0.55,
            "stochrsi_d": 0.50,
            "macd": -1.0,
            "macd_signal": -0.8,
            "macd_hist": -0.2,
            "close": 102.0,
            "bb_mid": 104.0,
            "bb_upper": 114.0,
            "bb_lower": 94.0,
            "bb_bandwidth": 0.08,
            "obv": 85.0,
            "obv_ma20": 89.0,
        }
    )
    return last, prev


class ConsensusTests(unittest.TestCase):
    def test_all_bullish_votes_and_long(self) -> None:
        last, prev = bullish_rows()
        votes = compute_votes(last, prev)
        self.assertEqual(score_votes(votes), 5)
        self.assertEqual(decide(votes, "four_of_five"), "LONG")
        self.assertEqual(decide(votes, "five_of_five"), "LONG")

    def test_all_bearish_votes_and_short(self) -> None:
        last, prev = bearish_rows()
        votes = compute_votes(last, prev)
        self.assertEqual(score_votes(votes), -5)
        self.assertEqual(decide(votes, "four_of_five"), "SHORT")
        self.assertEqual(decide(votes, "five_of_five"), "SHORT")

    def test_four_of_five_threshold(self) -> None:
        votes = {"rsi": 1, "stochrsi": 1, "macd": 1, "bollinger": 1, "obv": 0}
        self.assertEqual(score_votes(votes), 4)
        self.assertEqual(decide(votes, "four_of_five"), "LONG")

        votes["bollinger"] = 0
        self.assertEqual(score_votes(votes), 3)
        self.assertEqual(decide(votes, "four_of_five"), "NONE")

    def test_five_of_five_threshold(self) -> None:
        votes = {"rsi": 1, "stochrsi": 1, "macd": 1, "bollinger": 1, "obv": 0}
        self.assertEqual(decide(votes, "five_of_five"), "NONE")
        votes["obv"] = 1
        self.assertEqual(decide(votes, "five_of_five"), "LONG")

    def test_pairwise_or(self) -> None:
        votes = {"rsi": 1, "stochrsi": -1, "macd": 1, "bollinger": 0, "obv": 0}
        self.assertEqual(decide(votes, "pairwise_or"), "LONG")

        votes = {"rsi": 1, "stochrsi": 0, "macd": 1, "bollinger": -1, "obv": -1}
        self.assertEqual(decide(votes, "pairwise_or"), "NONE")

    def test_format_votes(self) -> None:
        text = format_votes({"rsi": 1, "stochrsi": -1, "macd": 0, "bollinger": 1, "obv": 0})
        self.assertIn("rsi=+1", text)
        self.assertIn("stochrsi=-1", text)


if __name__ == "__main__":
    unittest.main()
