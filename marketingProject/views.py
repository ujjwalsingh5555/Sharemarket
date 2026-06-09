import logging
import json

import yfinance as yf
from django.core.cache import cache
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.shortcuts import render
from django.utils import timezone

from .models import Instrument, SignalSnapshot, StockSignal
from .signals import (
    apply_interval,
    build_indicator_notes,
    build_signal,
    calculate_indicators,
    place_groww_market_order,
    normalize_ohlcv,
)

logger = logging.getLogger(__name__)


ALLOWED_INTERVALS = {
    "1": 1,
    "3": 3,
    "5": 5,
    "10": 10,
    "15": 15,
    "20": 20,
}

SCAN_SYMBOLS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "AXISBANK.NS",
    "KOTAKBANK.NS", "BAJFINANCE.NS", "HINDUNILVR.NS", "MARUTI.NS",
    "SUNPHARMA.NS", "TITAN.NS", "ULTRACEMCO.NS", "ASIANPAINT.NS",
    "NTPC.NS", "POWERGRID.NS", "TATASTEEL.NS", "JSWSTEEL.NS",
    "WIPRO.NS", "TECHM.NS", "HCLTECH.NS", "ADANIENT.NS",
    "ADANIPORTS.NS", "ONGC.NS", "COALINDIA.NS", "GRASIM.NS",
    "HINDALCO.NS", "BAJAJFINSV.NS", "M&M.NS", "TATAMOTORS.NS",
    "EICHERMOT.NS", "HEROMOTOCO.NS", "CIPLA.NS", "DRREDDY.NS",
    "DIVISLAB.NS", "NESTLEIND.NS", "BRITANNIA.NS", "APOLLOHOSP.NS",
]

FNO_SYMBOLS = [
    "^NSEI", "^NSEBANK", "^BSESN",
    "RELIANCE.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS", "TCS.NS",
    "SBIN.NS", "AXISBANK.NS", "KOTAKBANK.NS", "LT.NS", "BHARTIARTL.NS",
    "TATAMOTORS.NS", "M&M.NS", "MARUTI.NS", "BAJFINANCE.NS", "BAJAJFINSV.NS",
    "HINDUNILVR.NS", "ITC.NS", "TATASTEEL.NS", "JSWSTEEL.NS", "HINDALCO.NS",
    "ADANIENT.NS", "ADANIPORTS.NS", "ONGC.NS", "COALINDIA.NS", "POWERGRID.NS",
    "NTPC.NS", "SUNPHARMA.NS", "CIPLA.NS", "DRREDDY.NS", "TECHM.NS",
]

INDEX_DISPLAY = {
    "^NSEI": "NIFTY 50",
    "^NSEBANK": "BANKNIFTY",
    "^BSESN": "SENSEX",
}

INDEX_OPTION_PREFIX = {
    "^NSEI": "NIFTY",
    "^NSEBANK": "BANKNIFTY",
    "^BSESN": "SENSEX",
}


def get_selected_interval(request):
    selected_interval = request.GET.get("interval", "5")
    interval_minutes = ALLOWED_INTERVALS.get(selected_interval, 5)
    return str(interval_minutes), interval_minutes


def normalize_symbol(symbol):
    symbol = symbol.strip().upper()
    if symbol.startswith("^"):
        return symbol
    if "." not in symbol:
        symbol = f"{symbol}.NS"
    return symbol


def fetch_symbol_data(symbol):
    return yf.download(
        tickers=symbol,
        period="5d",
        interval="1m",
        progress=False,
        auto_adjust=False,
        threads=False,
    )


def result_to_context(result, chart_data=None):
    context = result.as_dict()
    context["chart_data"] = sync_chart_with_live_price(chart_data or [], result.price)
    context["indicator_notes"] = build_indicator_notes(result)
    context["reason_codes_text"] = ", ".join(result.reason_codes)
    return context


def sync_chart_with_live_price(chart_data, live_price):
    if not chart_data:
        return chart_data

    latest = chart_data[-1]
    latest["close"] = live_price
    latest["high"] = max(float(latest["high"]), live_price)
    latest["low"] = min(float(latest["low"]), live_price)
    return chart_data


def live_json_response(payload):
    response = JsonResponse(payload)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


@require_POST
def groww_market_order(request):
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "error": "JSON body invalid hai."}, status=400)

    trading_symbol = str(payload.get("trading_symbol") or payload.get("symbol") or "").strip().upper()
    transaction_type = str(payload.get("transaction_type") or payload.get("side") or "").strip().upper()
    quantity = payload.get("quantity", 1)
    confirm = str(payload.get("confirm") or "").strip().upper()

    if not trading_symbol:
        return JsonResponse({"ok": False, "error": "trading_symbol required hai."}, status=400)
    if transaction_type not in {"BUY", "SELL"}:
        return JsonResponse({"ok": False, "error": "transaction_type BUY ya SELL hona chahiye."}, status=400)
    if confirm != "PLACE_ORDER":
        return JsonResponse({"ok": False, "error": "confirm PLACE_ORDER hona chahiye."}, status=400)
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "quantity integer honi chahiye."}, status=400)
    if quantity <= 0:
        return JsonResponse({"ok": False, "error": "quantity zero se zyada honi chahiye."}, status=400)

    try:
        order = place_groww_market_order(
            trading_symbol=trading_symbol,
            quantity=quantity,
            transaction_type=transaction_type,
        )
    except Exception as exc:
        logger.exception("Groww order failed for %s %s", transaction_type, trading_symbol)
        return JsonResponse({"ok": False, "error": str(exc)}, status=502)

    return JsonResponse({
        "ok": True,
        "trading_symbol": trading_symbol,
        "transaction_type": transaction_type,
        "quantity": quantity,
        "order": order,
    })


def build_chart_data(data):
    chart_rows = data.tail(75)
    chart_data = []
    for timestamp, row in chart_rows.iterrows():
        chart_data.append({
            "time": timestamp.strftime("%H:%M"),
            "open": round(float(row["Open"]), 2),
            "high": round(float(row["High"]), 2),
            "low": round(float(row["Low"]), 2),
            "close": round(float(row["Close"]), 2),
            "volume": int(row["Volume"]),
            "ema9": round(float(row["EMA_9"]), 2),
            "ema21": round(float(row["EMA_21"]), 2),
            "vwap": round(float(row["VWAP"]), 2),
        })
    return chart_data


def save_signal_snapshot(result, throttle_seconds=45):
    cache_key = f"signal-save:{result.full_symbol}:{result.model_version}:{result.signal}"
    if cache.get(cache_key):
        return

    try:
        instrument, _ = Instrument.objects.get_or_create(
            broker_symbol=result.full_symbol,
            defaults={
                "tradingsymbol": result.symbol,
                "exchange": "NSE",
                "segment": "CASH",
            },
        )
        StockSignal.objects.create(
            symbol=result.full_symbol,
            price=result.price,
            signal=result.signal,
            reason=result.reason,
            stop_loss=result.stop_loss,
            target=result.target,
            entry=result.entry,
            target2=result.target2,
            confidence=result.confidence,
            prob_hit_target=result.prob_hit_target,
            expected_move_bps=result.expected_move_bps,
            reason_codes=result.reason_codes,
            model_version=result.model_version,
            data_source=result.data_source,
        )
        SignalSnapshot.objects.create(
            instrument=instrument,
            ts=timezone.now(),
            signal=result.signal,
            entry=result.entry,
            stop=result.stop_loss,
            target1=result.target,
            target2=result.target2,
            prob_hit_target=result.prob_hit_target,
            expected_move_bps=result.expected_move_bps,
            confidence=result.confidence,
            reason_codes=result.reason_codes,
            model_version=result.model_version,
            data_source=result.data_source,
        )
        cache.set(cache_key, True, throttle_seconds)
    except DatabaseError:
        logger.exception("Unable to save signal snapshot for %s", result.full_symbol)
    except Exception:
        logger.exception("Unexpected signal snapshot failure for %s", result.full_symbol)


def nearest_strike(price, symbol=None):
    if symbol == "^NSEI":
        step = 50
    elif symbol in {"^NSEBANK", "^BSESN"}:
        step = 100
    elif price >= 2000:
        step = 100
    elif price >= 500:
        step = 50
    else:
        step = 10
    return round(price / step) * step


def strike_step_for_symbol(symbol, price):
    if symbol == "^NSEI":
        return 50
    if symbol in {"^NSEBANK", "^BSESN"}:
        return 100
    if price >= 2000:
        return 100
    if price >= 500:
        return 50
    return 10


def option_chain_rows(result):
    step = strike_step_for_symbol(result.full_symbol, result.price)
    atm = nearest_strike(result.price, result.full_symbol)
    strikes = [atm + (offset * step) for offset in range(-6, 7)]
    base_time_value = max(result.atr * 0.55, result.price * 0.0025)
    rows = []

    for strike in strikes:
        distance = abs(strike - result.price)
        time_value = max(base_time_value * (1 - min(distance / (step * 9), 0.72)), step * 0.06)
        call_intrinsic = max(result.price - strike, 0)
        put_intrinsic = max(strike - result.price, 0)
        call_price = round(call_intrinsic + time_value, 2)
        put_price = round(put_intrinsic + time_value, 2)
        rows.append({
            "strike": strike,
            "call_price": call_price,
            "put_price": put_price,
            "call_change_pct": round(((call_price - base_time_value) / max(base_time_value, 1)) * 100, 2),
            "put_change_pct": round(((put_price - base_time_value) / max(base_time_value, 1)) * 100, 2),
            "is_atm": strike == atm,
            "is_suggested": strike == nearest_strike(result.entry or result.price, result.full_symbol),
        })
    return rows


def build_fno_trade(result):
    strike = nearest_strike(result.price, result.full_symbol)
    display_symbol = INDEX_DISPLAY.get(result.full_symbol, result.symbol)
    option_prefix = INDEX_OPTION_PREFIX.get(result.full_symbol, result.symbol)
    if result.signal == "BUY":
        derivative_action = "BUY FUTURE / BUY CE"
        primary_action = "BUY CE"
        alternative_action = "Future Buy"
        instruction = "Bullish setup: option trade ke liye CE buy karo; futures mein long ja sakte ho."
        option_contract = f"{option_prefix} {strike} CE"
        bias = "Bullish"
    elif result.signal == "SELL":
        derivative_action = "SELL FUTURE / BUY PE"
        primary_action = "BUY PE"
        alternative_action = "Future Sell"
        instruction = "Bearish setup: option trade ke liye PE buy karo; futures mein short/sell ja sakte ho."
        option_contract = f"{option_prefix} {strike} PE"
        bias = "Bearish"
    else:
        derivative_action = "AVOID"
        primary_action = "AVOID"
        alternative_action = "-"
        instruction = "No-trade setup: abhi fresh F&O position avoid karo."
        option_contract = f"{option_prefix} ATM option avoid"
        bias = "Neutral"

    item = result.as_dict()
    item.update({
        "display_symbol": display_symbol,
        "bias": bias,
        "derivative_action": derivative_action,
        "primary_action": primary_action,
        "alternative_action": alternative_action,
        "instruction": instruction,
        "option_contract": option_contract,
        "suggested_strike": strike,
        "risk_note": (
            "Options premium, IV, OI aur expiry decay ke bina ye underlying-based signal hai. "
            "Real option execution se pehle live option-chain confirm karo."
        ),
        "score": round(
            (result.prob_hit_target * 100)
            + max(result.volume_zscore, 0) * 2.5
            + abs(result.intraday_return) * 2
            + (25 if result.signal != "AVOID" else 0),
            2,
        ),
    })
    return item


def analyze_symbol(symbol, interval_minutes):
    full_symbol = normalize_symbol(symbol)
    raw_data = fetch_symbol_data(full_symbol)

    if raw_data.empty:
        return None, "Data nahi mila. Symbol check karke phir try karo."

    raw_1m = normalize_ohlcv(raw_data)
    if len(raw_1m) < 35:
        return None, f"'{full_symbol}' ke liye enough 1 min candles nahi mile."

    interval_data = apply_interval(raw_1m, interval_minutes)
    if len(interval_data) < 35:
        return None, f"'{full_symbol}' ke liye enough {interval_minutes} min candles nahi mile."

    result = build_signal(
        symbol=full_symbol.replace(".NS", ""),
        full_symbol=full_symbol,
        raw_1m_data=raw_1m,
        interval_data=interval_data,
        interval_minutes=interval_minutes,
    )
    indicator_data = calculate_indicators(interval_data)
    return (result, build_chart_data(indicator_data)), None


def top_stocks(request):
    selected_interval, interval_minutes = get_selected_interval(request)
    scanner_mode = request.GET.get("mode", "top")
    candidates = []
    errors = 0

    for symbol in SCAN_SYMBOLS:
        try:
            payload, error = analyze_symbol(symbol, interval_minutes)
        except Exception:
            logger.exception("Scanner failed for %s", symbol)
            payload = None
            error = "failed"

        if payload:
            result, _chart_data = payload
            item = result.as_dict()
            item["potential_return"] = round(result.expected_move_bps / 100, 2)
            item["volume_ratio"] = result.relative_volume
            item["score"] = round(
                (result.prob_hit_target * 100)
                + abs(result.intraday_return) * 2
                + max(result.volume_zscore, 0) * 3
                + (0 if result.signal == "AVOID" else 20),
                2,
            )
            candidates.append(item)
        elif error:
            errors += 1

    if scanner_mode == "return20":
        ranked = sorted(
            candidates,
            key=lambda item: (
                item["signal"] == "AVOID",
                -item["expected_move_bps"],
                -item["prob_hit_target"],
            ),
        )[:10]
        scanner_title = "Expected Move Scanner"
        scanner_description = (
            "Ye tab ATR, relative volume, trend strength aur probability ke basis par expected move rank karta hai. "
            "20% guaranteed return wala claim intentionally remove kiya gaya hai."
        )
    else:
        scanner_mode = "top"
        ranked = sorted(
            candidates,
            key=lambda item: (
                item["signal"] == "AVOID",
                -item["prob_hit_target"],
                -item["score"],
            ),
        )[:10]
        scanner_title = "Top 10 Probability Scanner"
        scanner_description = (
            "Scanner liquid NSE stocks ko EMA/VWAP/RSI/ATR/volume filters se rank karta hai aur "
            "BUY/SELL/AVOID ke saath probability, confidence aur reason codes dikhata hai."
        )

    context = {
        "top_stocks": ranked,
        "selected_interval": selected_interval,
        "interval_options": list(ALLOWED_INTERVALS.keys()),
        "scanned_count": len(candidates),
        "errors": errors,
        "scanner_mode": scanner_mode,
        "scanner_title": scanner_title,
        "scanner_description": scanner_description,
    }

    return render(request, "top_stocks.html", context)


def fno_scanner(request):
    selected_interval, interval_minutes = get_selected_interval(request)
    rows = []
    errors = 0

    for symbol in FNO_SYMBOLS:
        try:
            payload, error = analyze_symbol(symbol, interval_minutes)
        except Exception:
            logger.exception("F&O scanner failed for %s", symbol)
            payload = None
            error = "failed"

        if payload:
            result, _chart_data = payload
            if result.signal != "AVOID":
                save_signal_snapshot(result, throttle_seconds=300)
            rows.append(build_fno_trade(result))
        elif error:
            errors += 1

    ranked = sorted(
        rows,
        key=lambda item: (
            item["signal"] == "AVOID",
            -item["prob_hit_target"],
            -item["score"],
        ),
    )[:12]
    index_cards = [
        item for item in rows
        if item["full_symbol"] in INDEX_DISPLAY
    ]
    top_traded = sorted(
        rows,
        key=lambda item: (
            item["full_symbol"] not in INDEX_DISPLAY,
            item["signal"] == "AVOID",
            -item["prob_hit_target"],
            -abs(item["intraday_return"]),
        ),
    )[:18]

    return render(request, "fno.html", {
        "fno_trades": ranked,
        "index_cards": index_cards,
        "top_traded": top_traded,
        "selected_interval": selected_interval,
        "interval_options": list(ALLOWED_INTERVALS.keys()),
        "scanned_count": len(rows),
        "errors": errors,
    })


def fno_chain(request, symbol):
    selected_interval, interval_minutes = get_selected_interval(request)
    payload, error = analyze_symbol(symbol, interval_minutes)
    if error:
        return render(request, "fno_chain.html", {
            "error": error,
            "symbol": symbol,
            "selected_interval": selected_interval,
        })

    result, _chart_data = payload
    trade = build_fno_trade(result)
    chain_rows = option_chain_rows(result)
    recommended_side = "CE" if result.signal == "BUY" else "PE" if result.signal == "SELL" else "NONE"
    recommended_price = None
    for row in chain_rows:
        if row["strike"] == trade["suggested_strike"]:
            recommended_price = row["call_price"] if recommended_side == "CE" else row["put_price"] if recommended_side == "PE" else None
            row["is_suggested"] = True

    return render(request, "fno_chain.html", {
        "trade": trade,
        "chain_rows": chain_rows,
        "recommended_side": recommended_side,
        "recommended_price": recommended_price,
        "selected_interval": selected_interval,
        "interval_options": list(ALLOWED_INTERVALS.keys()),
    })


def intraday_signal(request):
    symbol = request.GET.get("symbol", "RELIANCE")
    selected_interval, interval_minutes = get_selected_interval(request)
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    try:
        payload, error = analyze_symbol(symbol, interval_minutes)
    except Exception:
        logger.exception("Unable to fetch/analyze market data for %s", symbol)
        error = "Abhi market data fetch nahi ho pa raha."
        payload = None

    if error:
        full_symbol = normalize_symbol(symbol)
        response = {
            "symbol": full_symbol.replace(".NS", ""),
            "full_symbol": full_symbol,
            "error": error,
            "selected_interval": selected_interval,
        }
        if is_ajax:
            return live_json_response(response)
        return render(request, "indax.html", response)

    result, chart_data = payload
    if result.signal != "AVOID":
        save_signal_snapshot(result, throttle_seconds=60)
    context = result_to_context(result, chart_data)
    context["selected_interval"] = selected_interval
    context["interval_options"] = list(ALLOWED_INTERVALS.keys())

    if is_ajax:
        return live_json_response(context)

    return render(request, "indax.html", context)
