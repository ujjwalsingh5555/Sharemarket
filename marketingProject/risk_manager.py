def build_trade_plan(signal, price, atr, ema21, levels, capital=100000, risk_pct=0.01):
    if signal not in {"BUY", "SELL"} or atr <= 0:
        return {
            "accepted": False,
            "entry": None,
            "stop_loss": None,
            "target": None,
            "target2": None,
            "target3": None,
            "risk_reward": 0.0,
            "invalid_level": None,
            "position_size": 0,
            "max_loss": 0.0,
            "trailing_stop": None,
            "reason": "Abhi actionable signal nahi hai.",
        }

    support = float(levels["support"])
    resistance = float(levels["resistance"])
    if signal == "BUY":
        stop = min(price - (atr * 1.35), support - (atr * 0.25), ema21 - (atr * 0.45))
        stop_candidates = [
            price - (atr * 1.35),
            support - (atr * 0.25),
            ema21 - (atr * 0.45),
        ]
        stop = max(candidate for candidate in stop_candidates if candidate < price)
        risk = price - stop
        target = min(resistance, price + (atr * 2.4)) if resistance > price else price + (atr * 2.0)
        target = max(target, price + (risk * 1.6))
        target2 = max(target + atr, price + (risk * 2.2))
        target3 = max(target2 + atr, price + (risk * 3.0))
        invalid_level = support
        trailing_stop = "T1 ke baad EMA21 ya last 2-candle swing low ke niche trail karo."
    else:
        stop_candidates = [
            price + (atr * 1.35),
            resistance + (atr * 0.25),
            ema21 + (atr * 0.45),
        ]
        stop = min(candidate for candidate in stop_candidates if candidate > price)
        risk = stop - price
        target = max(support, price - (atr * 2.4)) if support < price else price - (atr * 2.0)
        target = min(target, price - (risk * 1.6))
        target2 = min(target - atr, price - (risk * 2.2))
        target3 = min(target2 - atr, price - (risk * 3.0))
        invalid_level = resistance
        trailing_stop = "T1 ke baad EMA21 ya last 2-candle swing high ke upar trail karo."

    risk = abs(price - stop)
    reward = abs(target - price)
    risk_reward = reward / risk if risk else 0
    too_tight = risk < atr * 0.75
    too_wide = risk > atr * 3.2
    accepted = risk_reward >= 1.5 and not too_tight and not too_wide
    max_loss = capital * risk_pct
    position_size = int(max_loss / risk) if risk > 0 else 0

    reason = "Risk plan accept hai."
    if risk_reward < 1.5:
        reason = "Reject: risk-reward 1:1.5 se kam hai."
    elif too_tight:
        reason = "Reject: stop loss ATR ke comparison mein bahut tight hai."
    elif too_wide:
        reason = "Reject: stop loss ATR ke comparison mein bahut wide hai."

    return {
        "accepted": accepted,
        "entry": round(float(price), 2) if accepted else None,
        "stop_loss": round(float(stop), 2) if accepted else None,
        "target": round(float(target), 2) if accepted else None,
        "target2": round(float(target2), 2) if accepted else None,
        "target3": round(float(target3), 2) if accepted else None,
        "risk_reward": round(float(risk_reward), 2),
        "invalid_level": round(float(invalid_level), 2),
        "position_size": max(position_size, 0),
        "max_loss": round(float(max_loss), 2),
        "trailing_stop": trailing_stop,
        "reason": reason,
    }
