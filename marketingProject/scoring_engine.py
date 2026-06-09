from dataclasses import dataclass, field

ACTION_THRESHOLD = 65
HARD_DATA_ISSUES = {
    "DATA_EMPTY",
    "INSUFFICIENT_CANDLES",
    "MISSING_PRICE_DATA",
    "INVALID_HIGH_LOW",
    "NON_POSITIVE_PRICE",
    "BAD_TIMESTAMP_ORDER",
    "STALE_FEED",
}


@dataclass
class ScoreResult:
    score: int
    confidence: int
    direction: str
    reasons: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    components: dict = field(default_factory=dict)


def score_setup(tf_states, latest, levels, candle, news, market_condition_value, risk_plan, data_issues=None):
    data_issues = data_issues or []
    bullish = 0
    bearish = 0
    components = {}
    hard_blocks = [issue for issue in data_issues if issue in HARD_DATA_ISSUES]
    soft_warnings = []
    reasons = []

    tf5 = tf_states.get(5)
    tf15 = tf_states.get(15)
    higher_bull = tf5 == "bullish" and tf15 in {"bullish", "neutral"}
    higher_bear = tf5 == "bearish" and tf15 in {"bearish", "neutral"}
    hard_mtf_conflict = (tf5 == "bullish" and tf15 == "bearish") or (tf5 == "bearish" and tf15 == "bullish")
    lower_conflict = tf_states.get(1) not in {tf_states.get(5), "neutral"} if tf_states.get(5) != "neutral" else False
    if hard_mtf_conflict:
        hard_blocks.append("MTF_CONFLICT")
    elif higher_bull:
        points = 25 if tf15 == "bullish" else 16
        bullish += points
        reasons.append("HIGHER_TF_BULLISH" if tf15 == "bullish" else "TF5_BULLISH_TF15_NEUTRAL")
    elif higher_bear:
        points = 25 if tf15 == "bearish" else 16
        bearish += points
        reasons.append("HIGHER_TF_BEARISH" if tf15 == "bearish" else "TF5_BEARISH_TF15_NEUTRAL")
    else:
        soft_warnings.append("NO_HIGHER_TF_BIAS")
    components["higher_timeframe"] = bullish if higher_bull else -bearish if higher_bear else 0

    close = float(latest["Close"])
    vwap = float(latest["VWAP"])
    if close > vwap:
        bullish += 15
        reasons.append("ABOVE_VWAP")
        components["vwap"] = 15
    elif close < vwap:
        bearish += 15
        reasons.append("BELOW_VWAP")
        components["vwap"] = -15
    else:
        soft_warnings.append("AT_VWAP")
        components["vwap"] = 0

    ema9 = float(latest["EMA_9"])
    ema21 = float(latest["EMA_21"])
    ema50 = float(latest["EMA_50"])
    if ema9 > ema21 > ema50:
        bullish += 15
        reasons.append("EMA_BULLISH_STACK")
        components["ema"] = 15
    elif ema9 < ema21 < ema50:
        bearish += 15
        reasons.append("EMA_BEARISH_STACK")
        components["ema"] = -15
    else:
        soft_warnings.append("EMA_NOT_ALIGNED")
        components["ema"] = 0

    sr_component = 0
    candle_is_bullish = close >= float(latest["Open"])
    candle_is_bearish = close < float(latest["Open"])
    bullish_context = tf5 == "bullish" or candle_is_bullish
    bearish_context = tf5 == "bearish" or candle_is_bearish
    if levels["near_support"] and levels["room_up"] and bullish_context:
        bullish += 20
        sr_component = 20
        reasons.append("SUPPORT_OR_BREAKOUT_ROOM")
    if levels["near_resistance"] and levels["room_down"] and bearish_context:
        bearish += 20
        sr_component = -20
        reasons.append("RESISTANCE_OR_BREAKDOWN_ROOM")
    if close > levels["resistance"] and candle.get("volume_confirmed"):
        bullish += 20
        sr_component = 20
        reasons.append("CONFIRMED_BREAKOUT")
    if close < levels["support"] and candle.get("volume_confirmed"):
        bearish += 20
        sr_component = -20
        reasons.append("CONFIRMED_BREAKDOWN")
    if sr_component == 0:
        soft_warnings.append("NO_STRUCTURE_CONFIRMATION")
    components["support_resistance"] = sr_component

    rel_volume = float(latest["Relative_Volume"])
    volume_z = float(latest["Volume_Z"])
    if rel_volume >= 1.15 or volume_z >= 0.25:
        bullish += 15 if close >= float(latest["Open"]) else 0
        bearish += 15 if close < float(latest["Open"]) else 0
        reasons.append("VOLUME_CONFIRMED")
        components["volume"] = 15 if close >= float(latest["Open"]) else -15
    else:
        soft_warnings.append("VOLUME_NOT_CONFIRMED")
        components["volume"] = 0

    candle_score = int(candle.get("score", 0))
    if candle_score > 0:
        bullish += min(10, candle_score)
    elif candle_score < 0:
        bearish += min(10, abs(candle_score))
    components["candle"] = candle_score

    news_score = int(news.get("score", 0))
    if news_score > 0:
        bullish += min(10, news_score)
    elif news_score < 0:
        bearish += min(10, abs(news_score))
    components["news"] = news_score
    if news.get("risk") == "major":
        hard_blocks.append("MAJOR_NEWS_RISK")

    if risk_plan.get("accepted"):
        if bullish >= bearish:
            bullish += 20
            components["risk_reward"] = 20
        else:
            bearish += 20
            components["risk_reward"] = -20
        reasons.append("RISK_REWARD_ACCEPTED")
    else:
        soft_warnings.append("RISK_REWARD_REJECTED")
        components["risk_reward"] = 0

    if market_condition_value == "Unreliable":
        hard_blocks.append("MARKET_UNRELIABLE")
    elif market_condition_value == "Sideways":
        soft_warnings.append("MARKET_SIDEWAYS")
    if lower_conflict:
        soft_warnings.append("LOWER_TF_CONFLICT")

    net_score = bullish - bearish
    if "RISK_REWARD_REJECTED" in soft_warnings:
        if net_score > 0:
            net_score = max(0, net_score - 15)
        elif net_score < 0:
            net_score = min(0, net_score + 15)
    if "VOLUME_NOT_CONFIRMED" in soft_warnings:
        if net_score > 0:
            net_score = max(0, net_score - 8)
        elif net_score < 0:
            net_score = min(0, net_score + 8)
    if "NO_STRUCTURE_CONFIRMATION" in soft_warnings:
        if net_score > 0:
            net_score = max(0, net_score - 10)
        elif net_score < 0:
            net_score = min(0, net_score + 10)

    direction = "BUY" if net_score >= ACTION_THRESHOLD else "SELL" if net_score <= -ACTION_THRESHOLD else "WAIT"
    confidence = min(95, max(0, int(abs(net_score))))
    if hard_blocks or confidence < ACTION_THRESHOLD:
        direction = "WAIT"

    return ScoreResult(
        score=int(net_score),
        confidence=confidence,
        direction=direction,
        reasons=sorted(set(reasons)),
        blocks=sorted(set(hard_blocks + soft_warnings)),
        components=components,
    )
