from dataclasses import dataclass
import logging

import pandas as pd
from django.core.cache import cache

from .candle_patterns import detect_candle_patterns
from .data_fetcher import DATA_SOURCE, DATA_SOURCE_WARNING, apply_interval, is_feed_stale, previous_day_levels, validate_market_data
from .indicators import calculate_indicators, indicator_snapshot, trend_state
from .news_sentiment import stock_news_sentiment
from .risk_manager import build_trade_plan
from .scoring_engine import score_setup
from .support_resistance import calculate_support_resistance, market_condition

logger = logging.getLogger(__name__)

MODEL_VERSION = "rules_v4_soft_warning_actionable"


@dataclass(frozen=True)
class SignalResult:
    symbol: str
    full_symbol: str
    price: float
    signal_price: float
    prev_price: float
    price_change: float
    price_change_pct: float
    signal: str
    signal_class: str
    reason: str
    reason_codes: list[str]
    entry: float | None
    stop_loss: float | None
    target: float | None
    target2: float | None
    prob_hit_target: float
    expected_move_bps: float
    confidence: str
    support_level: float | None
    resistance_level: float | None
    structure_note: str
    rsi: float
    ema9: float
    ema21: float
    vwap: float
    atr: float
    volume: int
    volume_zscore: float
    relative_volume: float
    intraday_return: float
    candle_return: float
    high: float
    low: float
    is_stale: bool
    data_timestamp: str
    model_version: str = MODEL_VERSION
    data_source: str = DATA_SOURCE
    data_source_warning: str = DATA_SOURCE_WARNING
    market_snapshot: dict | None = None
    final_signal: str = "WAIT"
    confidence_pct: int = 0
    score: int = 0
    market_condition: str = "Unreliable"
    risk_reward: float = 0.0
    invalid_level: float | None = None
    trailing_stop: str | None = None
    position_size: int = 0
    max_loss: float = 0.0
    target3: float | None = None
    analysis_summary: dict | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def confidence_label(confidence_pct):
    if confidence_pct >= 80:
        return "high"
    if confidence_pct >= 70:
        return "medium"
    return "low"


def probability_from_score(score_result, final_signal):
    if final_signal == "WAIT":
        return 0.0
    return round(min(0.88, max(0.70, score_result.confidence / 100)), 2)


def _safe_indicator_data(data):
    try:
        indicators = calculate_indicators(data)
    except Exception:
        logger.exception("Indicator calculation failed")
        return pd.DataFrame()
    return indicators


def _timeframe_states(raw_1m_data):
    states = {}
    frames = {}
    for interval in (1, 5, 15):
        frame = _safe_indicator_data(apply_interval(raw_1m_data, interval))
        frames[interval] = frame
        states[interval] = trend_state(frame.iloc[-1]) if not frame.empty else "neutral"
    return states, frames


def _stable_signal(symbol, proposed_signal, score_result, price, current_ts):
    if proposed_signal == "WAIT":
        return "WAIT", ["WAIT_FIRST_RULE"]

    cache_key = f"signal-lock:{symbol}"
    previous = cache.get(cache_key) or {}
    previous_signal = previous.get("signal")
    previous_ts = previous.get("ts")
    previous_price = previous.get("price")
    codes = []

    if previous_signal in {"BUY", "SELL"} and previous_signal != proposed_signal and previous_ts:
        minutes_since = (current_ts - previous_ts).total_seconds() / 60
        price_move = abs(price - float(previous_price or price)) / price if price else 0
        if minutes_since < 7 and (score_result.confidence < 88 or price_move < 0.004):
            return "WAIT", ["REVERSAL_COOLDOWN_ACTIVE", "REVERSAL_NEEDS_STRONG_CONFIRMATION"]

    if previous_signal == proposed_signal and previous_ts:
        minutes_since = (current_ts - previous_ts).total_seconds() / 60
        if minutes_since < 5:
            return "WAIT", ["DIRECTION_COOLDOWN_ACTIVE"]

    cache.set(cache_key, {"signal": proposed_signal, "ts": current_ts, "price": price}, 600)
    codes.append("SIGNAL_LOCKED")
    return proposed_signal, codes


def build_signal(symbol, full_symbol, raw_1m_data, interval_data, interval_minutes):
    latest_raw = raw_1m_data.iloc[-1]
    previous_raw = raw_1m_data.iloc[-2] if len(raw_1m_data) > 1 else latest_raw
    ltp_price = round(float(latest_raw["Close"]), 2)
    ltp_prev_price = round(float(previous_raw["Close"]), 2)
    ltp_change = round(ltp_price - ltp_prev_price, 2)
    ltp_change_pct = round((ltp_change / ltp_prev_price) * 100, 2) if ltp_prev_price else 0

    valid, data_issues = validate_market_data(raw_1m_data, 1, min_candles=60)
    selected_data = _safe_indicator_data(interval_data)
    tf_states, tf_frames = _timeframe_states(raw_1m_data)
    primary_data = tf_frames.get(5) if interval_minutes == 1 else selected_data
    if primary_data is None or primary_data.empty:
        primary_data = selected_data if not selected_data.empty else tf_frames.get(5)
    if primary_data is None or primary_data.empty:
        raise ValueError("Validation ke baad indicator data available nahi hai.")

    latest = primary_data.iloc[-1]
    previous = primary_data.iloc[-2] if len(primary_data) > 1 else latest
    snapshot = indicator_snapshot(latest)
    current_day = primary_data.index[-1].date()
    today_rows = primary_data[primary_data.index.date == current_day]
    if today_rows.empty:
        today_rows = primary_data.tail(20)
    raw_today_rows = raw_1m_data[raw_1m_data.index.date == raw_1m_data.index[-1].date()]
    if raw_today_rows.empty:
        raw_today_rows = raw_1m_data.tail(80)

    signal_price = round(float(latest["Close"]), 2)
    prev_price = round(float(previous["Close"]), 2)
    day_open = float(today_rows.iloc[0]["Open"])
    atr = snapshot["atr"]
    stale = is_feed_stale(raw_1m_data.index[-1], interval_minutes)
    if stale and "STALE_FEED" not in data_issues:
        data_issues.append("STALE_FEED")

    previous_levels = previous_day_levels(raw_1m_data)
    levels = calculate_support_resistance(primary_data, signal_price, atr, previous_levels)
    candle = detect_candle_patterns(primary_data, levels)
    condition = market_condition(primary_data, atr)
    news = stock_news_sentiment(full_symbol)
    draft_signal = "BUY" if tf_states.get(5) == "bullish" else "SELL" if tf_states.get(5) == "bearish" else "WAIT"
    draft_plan = build_trade_plan(draft_signal, signal_price, atr, snapshot["ema21"], levels)
    score_result = score_setup(
        tf_states=tf_states,
        latest=latest,
        levels=levels,
        candle=candle,
        news=news,
        market_condition_value=condition,
        risk_plan=draft_plan,
        data_issues=data_issues if not valid else [],
    )
    final_signal, stability_codes = _stable_signal(
        full_symbol,
        score_result.direction,
        score_result,
        signal_price,
        raw_1m_data.index[-1].to_pydatetime(),
    )
    trade_plan = build_trade_plan(final_signal, signal_price, atr, snapshot["ema21"], levels)
    if not trade_plan["accepted"]:
        final_signal = "WAIT"

    external_signal = final_signal if final_signal != "WAIT" else "AVOID"
    signal_class = external_signal.lower()
    probability = probability_from_score(score_result, final_signal)
    confidence = confidence_label(score_result.confidence if final_signal != "WAIT" else 0)
    expected_move_bps = round(
        min(250.0, (atr / signal_price) * 10000 * max(probability, 0.5)),
        1,
    ) if signal_price else 0.0

    intraday_return = round(((signal_price - day_open) / day_open) * 100, 2) if day_open else 0
    candle_return = round(((signal_price - prev_price) / prev_price) * 100, 2) if prev_price else 0
    reason_codes = sorted(set(
        score_result.reasons
        + score_result.blocks
        + stability_codes
        + ([] if trade_plan["accepted"] or final_signal == "WAIT" else ["TRADE_PLAN_REJECTED"])
    ))

    if final_signal == "BUY":
        reason = (
            f"BUY sirf confirmation ke baad: 5m/15m trend agree hai, price VWAP ke upar hai, "
            f"volume/risk checks pass hue. Structure warning ho to reason codes mein dikh raha hai. "
            f"Score {score_result.score}, confidence {score_result.confidence}%."
        )
    elif final_signal == "SELL":
        reason = (
            f"SELL sirf confirmation ke baad: 5m/15m trend agree hai, price VWAP ke niche hai, "
            f"volume/risk checks pass hue. Structure warning ho to reason codes mein dikh raha hai. "
            f"Score {score_result.score}, confidence {score_result.confidence}%."
        )
    else:
        reason = (
            "WAIT: confirmation weak/conflicting hai, market sideways/stale/low-volume ho sakta hai, "
            "ya risk-reward acceptable nahi hai. System intentionally overtrading block kar raha hai."
        )

    day_low = round(float(raw_today_rows["Low"].min()), 2)
    day_high = round(float(raw_today_rows["High"].max()), 2)
    day_open_snapshot = round(float(raw_today_rows.iloc[0]["Open"]), 2)
    raw_typical_price = (raw_today_rows["High"] + raw_today_rows["Low"] + raw_today_rows["Close"]) / 3
    avg_traded_price = round(
        float((raw_typical_price * raw_today_rows["Volume"]).sum() / raw_today_rows["Volume"].sum()),
        2,
    ) if raw_today_rows["Volume"].sum() else snapshot["vwap"]
    day_range = max(day_high - day_low, 0.01)
    day_position_pct = round(max(0, min(100, ((ltp_price - day_low) / day_range) * 100)), 1)
    snapshot_flags = []
    if condition == "Sideways":
        snapshot_flags.append("SIDEWAYS_MARKET")
    if levels["near_resistance"] and final_signal == "BUY":
        snapshot_flags.append("NEAR_RESISTANCE")
    if levels["near_support"] and final_signal == "SELL":
        snapshot_flags.append("NEAR_SUPPORT")

    analysis_summary = {
        "higher_timeframe_trend": f"1m={tf_states.get(1)}, 5m={tf_states.get(5)}, 15m={tf_states.get(15)}",
        "vwap_status": "upar" if signal_price > snapshot["vwap"] else "niche" if signal_price < snapshot["vwap"] else "par",
        "ema_status": f"EMA9 {snapshot['ema9']}, EMA21 {snapshot['ema21']}, EMA50 {snapshot['ema50']}",
        "rsi_status": snapshot["rsi"],
        "macd_status": f"MACD {snapshot['macd']} vs signal {snapshot['macd_signal']}",
        "volume_status": f"RelVol {snapshot['relative_volume']}x, Z {snapshot['volume_zscore']}",
        "support": levels["support"],
        "resistance": levels["resistance"],
        "candle_pattern": ", ".join(candle["patterns"]),
        "news_sentiment": news["summary"],
        "market_index_trend": "Index trend feed connected nahi hai; abhi local stock/index data ke basis par hi block/allow hota hai.",
    }

    return SignalResult(
        symbol=symbol,
        full_symbol=full_symbol,
        price=ltp_price,
        signal_price=signal_price,
        prev_price=prev_price,
        price_change=ltp_change,
        price_change_pct=ltp_change_pct,
        signal=external_signal,
        signal_class=signal_class,
        reason=reason,
        reason_codes=reason_codes,
        entry=trade_plan["entry"],
        stop_loss=trade_plan["stop_loss"],
        target=trade_plan["target"],
        target2=trade_plan["target2"],
        prob_hit_target=probability,
        expected_move_bps=expected_move_bps,
        confidence=confidence,
        support_level=levels["support"],
        resistance_level=levels["resistance"],
        structure_note=trade_plan["reason"],
        rsi=snapshot["rsi"],
        ema9=snapshot["ema9"],
        ema21=snapshot["ema21"],
        vwap=snapshot["vwap"],
        atr=atr,
        volume=int(latest["Volume"]),
        volume_zscore=snapshot["volume_zscore"],
        relative_volume=snapshot["relative_volume"],
        intraday_return=intraday_return,
        candle_return=candle_return,
        high=round(float(latest["High"]), 2),
        low=round(float(latest["Low"]), 2),
        is_stale=stale,
        data_timestamp=raw_1m_data.index[-1].strftime("%d %b %Y %H:%M"),
        market_snapshot={
            "day_low": day_low,
            "day_high": day_high,
            "open": day_open_snapshot,
            "previous_close": previous_levels.get("previous_close") or round(float(previous_raw["Close"]), 2),
            "average_traded_price": avg_traded_price,
            "volume_lakhs": round(float(raw_today_rows["Volume"].sum()) / 100000, 2),
            "day_position_pct": day_position_pct,
            "snapshot_flags": snapshot_flags,
        },
        final_signal=final_signal,
        confidence_pct=score_result.confidence if final_signal != "WAIT" else 0,
        score=score_result.score,
        market_condition=condition,
        risk_reward=trade_plan["risk_reward"],
        invalid_level=trade_plan["invalid_level"],
        trailing_stop=trade_plan["trailing_stop"],
        position_size=trade_plan["position_size"],
        max_loss=trade_plan["max_loss"],
        target3=trade_plan["target3"],
        analysis_summary=analysis_summary,
    )


def build_indicator_notes(result):
    summary = result.analysis_summary or {}
    return [
        {
            "name": "Decision Summary",
            "meaning": "Signal probability-based hai aur WAIT-first hai. BUY/SELL ke liye multi-layer confirmation chahiye.",
            "state": f"{result.final_signal} | Score: {result.score} | Confidence: {result.confidence_pct}%.",
            "impact": "Weak confirmation, low volume, sideways condition, stale data, ya poor risk-reward ho to WAIT milega.",
        },
        {
            "name": "Multi Timeframe",
            "meaning": "1-minute candle sirf entry timing ke liye hai; bias 5-minute aur 15-minute trend decide karta hai.",
            "state": summary.get("higher_timeframe_trend", "-"),
            "impact": "Lower/higher timeframe conflict ho to BUY/SELL block hota hai.",
        },
        {
            "name": "VWAP/EMA/MACD",
            "meaning": "Trend ko VWAP aur EMA stack ke saath align hona chahiye; MACD support context deta hai.",
            "state": f"{summary.get('vwap_status', '-')} VWAP | {summary.get('ema_status', '-')}",
            "impact": f"MACD: {summary.get('macd_status', '-')}.",
        },
        {
            "name": "Structure & Risk",
            "meaning": "Stop aur target ATR plus support/resistance se bante hain. Risk-reward 1:1.5 se kam ho to reject.",
            "state": f"Support {result.support_level}, Resistance {result.resistance_level}, RR {result.risk_reward}.",
            "impact": result.structure_note,
        },
    ]
