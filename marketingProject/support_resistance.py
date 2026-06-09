def calculate_support_resistance(data, signal_price, atr, previous_levels=None):
    previous_levels = previous_levels or {}
    completed = data.iloc[:-1] if len(data) > 2 else data
    recent = completed.tail(80).copy()
    if recent.empty:
        support = signal_price - atr
        resistance = signal_price + atr
    else:
        lows = recent["Low"]
        highs = recent["High"]
        swing_lows = lows[(lows.shift(1) > lows) & (lows.shift(-1) > lows)]
        swing_highs = highs[(highs.shift(1) < highs) & (highs.shift(-1) < highs)]
        support_candidates = list(swing_lows[swing_lows < signal_price].tail(6))
        resistance_candidates = list(swing_highs[swing_highs > signal_price].tail(6))
        for key in ("previous_low", "previous_close"):
            value = previous_levels.get(key)
            if value and value < signal_price:
                support_candidates.append(value)
        for key in ("previous_high", "previous_close"):
            value = previous_levels.get(key)
            if value and value > signal_price:
                resistance_candidates.append(value)
        support = max(support_candidates) if support_candidates else float(lows.tail(24).min())
        resistance = min(resistance_candidates) if resistance_candidates else float(highs.tail(24).max())

    pivot_high = previous_levels.get("previous_high") or float(data["High"].tail(80).max())
    pivot_low = previous_levels.get("previous_low") or float(data["Low"].tail(80).min())
    pivot_close = previous_levels.get("previous_close") or signal_price
    pivot = (pivot_high + pivot_low + pivot_close) / 3

    distance_to_support = signal_price - support
    distance_to_resistance = resistance - signal_price
    breakout_confirmed = resistance < signal_price
    breakdown_confirmed = support > signal_price
    near_support = 0 <= distance_to_support <= atr * 1.2
    near_resistance = 0 <= distance_to_resistance <= atr * 1.2
    room_up = breakout_confirmed or distance_to_resistance >= atr * 1.3
    room_down = breakdown_confirmed or distance_to_support >= atr * 1.3

    return {
        "support": round(float(support), 2),
        "resistance": round(float(resistance), 2),
        "swing_low": round(float(data["Low"].tail(24).min()), 2),
        "swing_high": round(float(data["High"].tail(24).max()), 2),
        "pivot": round(float(pivot), 2),
        "r1": round(float((2 * pivot) - pivot_low), 2),
        "s1": round(float((2 * pivot) - pivot_high), 2),
        "near_support": near_support,
        "near_resistance": near_resistance,
        "room_up": room_up,
        "room_down": room_down,
        "breakout_confirmed": breakout_confirmed,
        "breakdown_confirmed": breakdown_confirmed,
    }


def market_condition(data, atr):
    if len(data) < 30 or atr <= 0:
        return "Unreliable"
    recent = data.tail(24)
    recent_range = float(recent["High"].max() - recent["Low"].min())
    close = float(recent.iloc[-1]["Close"])
    range_pct = recent_range / close if close else 0
    ema_spread = abs(float(recent.iloc[-1]["EMA_9"]) - float(recent.iloc[-1]["EMA_50"])) / close if close else 0
    if range_pct > 0.035 or atr / close > 0.012:
        return "Volatile"
    if recent_range < atr * 2.2 or ema_spread < 0.0015:
        return "Sideways"
    return "Trending"
