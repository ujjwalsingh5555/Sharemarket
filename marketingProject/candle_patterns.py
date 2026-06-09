def _body(row):
    return abs(float(row["Close"]) - float(row["Open"]))


def _range(row):
    return max(float(row["High"]) - float(row["Low"]), 0.01)


def detect_candle_patterns(data, levels=None):
    levels = levels or {}
    if len(data) < 3:
        return {"patterns": ["weak candle"], "bias": "neutral", "score": 0, "notes": ["Pattern confirmation ke liye enough candles nahi hain."]}

    prev = data.iloc[-2]
    row = data.iloc[-1]
    body = _body(row)
    candle_range = _range(row)
    upper_wick = float(row["High"]) - max(float(row["Open"]), float(row["Close"]))
    lower_wick = min(float(row["Open"]), float(row["Close"])) - float(row["Low"])
    body_pct = body / candle_range
    bullish = float(row["Close"]) > float(row["Open"])
    bearish = float(row["Close"]) < float(row["Open"])
    volume_ok = float(row.get("Relative_Volume", 1.0)) >= 1.15 or float(row.get("Volume_Z", 0.0)) >= 0.25
    patterns = []
    score = 0
    bias = "neutral"

    if bullish and float(prev["Close"]) < float(prev["Open"]) and float(row["Close"]) > float(prev["Open"]) and float(row["Open"]) < float(prev["Close"]):
        patterns.append("bullish engulfing")
        score += 4 if volume_ok else 1
        bias = "bullish"
    if bearish and float(prev["Close"]) > float(prev["Open"]) and float(row["Close"]) < float(prev["Open"]) and float(row["Open"]) > float(prev["Close"]):
        patterns.append("bearish engulfing")
        score -= 4 if volume_ok else 1
        bias = "bearish"
    if lower_wick >= body * 2 and upper_wick <= body * 0.8:
        patterns.append("hammer")
        score += 2 if volume_ok else 1
        bias = "bullish" if bias == "neutral" else bias
    if upper_wick >= body * 2 and lower_wick <= body * 0.8:
        patterns.append("shooting star")
        score -= 2 if volume_ok else 1
        bias = "bearish" if bias == "neutral" else bias
    if body_pct <= 0.16:
        patterns.append("doji")
        score = int(score * 0.5)
        bias = "neutral"
    if body_pct >= 0.62:
        patterns.append("strong body candle")
        score += 2 if bullish else -2
        bias = "bullish" if bullish else "bearish"
    if body_pct < 0.28:
        patterns.append("weak candle")
    if float(row["High"]) < float(prev["High"]) and float(row["Low"]) > float(prev["Low"]):
        patterns.append("inside bar")
        score = int(score * 0.5)
        bias = "neutral"

    resistance = levels.get("resistance")
    support = levels.get("support")
    if resistance and float(row["High"]) > resistance and float(row["Close"]) < resistance:
        patterns.append("fake breakout / trap candle")
        score -= 4
        bias = "bearish"
    elif support and float(row["Low"]) < support and float(row["Close"]) > support:
        patterns.append("fake breakdown / trap candle")
        score += 4
        bias = "bullish"
    elif resistance and float(row["Close"]) > resistance and body_pct >= 0.5:
        patterns.append("breakout candle")
        score += 3 if volume_ok else 0
        bias = "bullish" if volume_ok else "neutral"
    elif support and float(row["Close"]) < support and body_pct >= 0.5:
        patterns.append("breakdown candle")
        score -= 3 if volume_ok else 0
        bias = "bearish" if volume_ok else "neutral"

    if not patterns:
        patterns.append("no reliable pattern")

    return {
        "patterns": patterns,
        "bias": bias,
        "score": max(-10, min(10, score)),
        "volume_confirmed": volume_ok,
        "notes": [],
    }
