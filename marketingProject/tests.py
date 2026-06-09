from datetime import timedelta

import pandas as pd
from django.core.cache import cache
from django.test import SimpleTestCase
from django.utils import timezone

from .data_fetcher import apply_interval
from .indicators import calculate_indicators
from .risk_manager import build_trade_plan
from .scoring_engine import score_setup
from .signal_engine import build_signal
from .support_resistance import calculate_support_resistance


def make_ohlcv(rows=140, trend=0.02, oscillate=False, volume_spike=False):
    start = timezone.now() - timedelta(minutes=rows)
    index = pd.date_range(start=start, periods=rows, freq="min")
    price = 100.0
    records = []
    for i in range(rows):
        if oscillate:
            price += 0.18 if i % 2 == 0 else -0.18
        else:
            price += trend
        open_price = price - (trend / 2 if not oscillate else 0.04)
        close_price = price
        high = max(open_price, close_price) + 0.16
        low = min(open_price, close_price) - 0.16
        volume = 10000 + (i % 8) * 1500
        if volume_spike and i > rows - 6:
            volume += 90000
        records.append([open_price, high, low, close_price, volume])
    return pd.DataFrame(records, columns=["Open", "High", "Low", "Close", "Volume"], index=index)


class ScoringEngineTests(SimpleTestCase):
    def test_conflicting_timeframes_force_wait(self):
        data = calculate_indicators(make_ohlcv())
        latest = data.iloc[-1].copy()
        levels = calculate_support_resistance(data, float(latest["Close"]), float(latest["ATR"]))
        risk_plan = build_trade_plan("BUY", float(latest["Close"]), float(latest["ATR"]), float(latest["EMA_21"]), levels)

        result = score_setup(
            tf_states={1: "bullish", 5: "bullish", 15: "bearish"},
            latest=latest,
            levels=levels,
            candle={"score": 8, "volume_confirmed": True, "patterns": ["bullish engulfing"]},
            news={"score": 0, "risk": "unknown"},
            market_condition_value="Trending",
            risk_plan=risk_plan,
        )

        self.assertEqual(result.direction, "WAIT")
        self.assertIn("MTF_CONFLICT", result.blocks)

    def test_soft_warnings_do_not_block_strong_buy(self):
        data = calculate_indicators(make_ohlcv(volume_spike=True))
        latest = data.iloc[-1].copy()
        price = float(latest["Close"])
        atr = float(latest["ATR"])
        levels = {
            "support": round(price - (atr * 3), 2),
            "resistance": round(price + (atr * 4), 2),
            "near_support": False,
            "near_resistance": False,
            "room_up": True,
            "room_down": True,
        }
        risk_plan = build_trade_plan("BUY", price, atr, float(latest["EMA_21"]), levels)

        result = score_setup(
            tf_states={1: "bearish", 5: "bullish", 15: "bullish"},
            latest=latest,
            levels=levels,
            candle={"score": 8, "volume_confirmed": True, "patterns": ["bullish engulfing"]},
            news={"score": 0, "risk": "unknown"},
            market_condition_value="Sideways",
            risk_plan=risk_plan,
        )

        self.assertEqual(result.direction, "BUY")
        self.assertGreaterEqual(result.confidence, 65)
        self.assertIn("LOWER_TF_CONFLICT", result.blocks)
        self.assertIn("MARKET_SIDEWAYS", result.blocks)


class SignalEngineTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_choppy_data_returns_avoid_wait(self):
        raw = make_ohlcv(420, oscillate=True)
        interval_data = apply_interval(raw, 5)

        result = build_signal(
            symbol="TEST",
            full_symbol="TEST.NS",
            raw_1m_data=raw,
            interval_data=interval_data,
            interval_minutes=5,
        )

        self.assertEqual(result.final_signal, "WAIT")
        self.assertEqual(result.signal, "AVOID")
        self.assertIn("WAIT_FIRST_RULE", result.reason_codes)

    def test_confirmed_high_volume_trend_can_return_buy(self):
        raw = make_ohlcv(1200, trend=0.035, volume_spike=True)
        interval_data = apply_interval(raw, 5)

        result = build_signal(
            symbol="TEST",
            full_symbol="TEST.NS",
            raw_1m_data=raw,
            interval_data=interval_data,
            interval_minutes=5,
        )

        self.assertEqual(result.final_signal, "BUY")
        self.assertEqual(result.signal, "BUY")
        self.assertGreaterEqual(result.score, 70)
