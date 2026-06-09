from datetime import timedelta
import logging

import pandas as pd
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

DATA_SOURCE = "Yahoo Finance"
DATA_SOURCE_WARNING = (
    "Yahoo Finance data sirf prototype analysis ke liye theek hai. Production intraday trading ke liye "
    "official broker feed jaise Groww API/Kite/Upstox ya NSE-authorized vendor use karo."
)


class GrowwConfigurationError(Exception):
    pass


def get_groww_client():
    api_key = getattr(settings, "GROWW_API_KEY", "")
    api_secret = getattr(settings, "GROWW_API_SECRET", "")
    if not api_key or not api_secret:
        raise GrowwConfigurationError(
            "Order place karne se pehle GROWW_API_KEY aur GROWW_API_SECRET environment variables set karo."
        )

    try:
        from growwapi import GrowwAPI
    except ImportError as exc:
        raise GrowwConfigurationError("Pehle growwapi install karo: pip install growwapi") from exc

    access_token = GrowwAPI.get_access_token(api_key=api_key, secret=api_secret)
    return GrowwAPI(access_token)


def place_groww_market_order(trading_symbol, quantity, transaction_type):
    groww = get_groww_client()
    normalized_side = transaction_type.strip().upper()
    if normalized_side == "BUY":
        side = groww.TRANSACTION_TYPE_BUY
    elif normalized_side == "SELL":
        side = groww.TRANSACTION_TYPE_SELL
    else:
        raise ValueError("transaction_type BUY ya SELL hona chahiye.")

    return groww.place_order(
        trading_symbol=trading_symbol.strip().upper(),
        quantity=int(quantity),
        validity=groww.VALIDITY_DAY,
        exchange=groww.EXCHANGE_NSE,
        segment=groww.SEGMENT_CASH,
        product=groww.PRODUCT_MIS,
        order_type=groww.ORDER_TYPE_MARKET,
        transaction_type=side,
    )


def get_price_column(data, column_name):
    if column_name in data.columns:
        column = data[column_name]
    else:
        matches = [column for column in data.columns if column_name in column]
        if not matches:
            raise ValueError(f"Required OHLCV column missing hai: {column_name}")
        column = data.loc[:, matches[0]]

    if isinstance(column, pd.DataFrame):
        column = column.iloc[:, 0]

    return pd.to_numeric(column.squeeze(), errors="coerce")


def normalize_ohlcv(data):
    frame = pd.DataFrame({
        "Open": get_price_column(data, "Open"),
        "Close": get_price_column(data, "Close"),
        "High": get_price_column(data, "High"),
        "Low": get_price_column(data, "Low"),
        "Volume": get_price_column(data, "Volume"),
    }).dropna().sort_index()
    return frame[~frame.index.duplicated(keep="last")]


def apply_interval(data, interval_minutes):
    if interval_minutes == 1:
        return data.copy()

    return data.resample(f"{interval_minutes}min").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }).dropna()


def _as_aware_timestamp(ts):
    if hasattr(ts, "to_pydatetime"):
        ts = ts.to_pydatetime()
    if timezone.is_naive(ts):
        return timezone.make_aware(ts, timezone.get_current_timezone())
    return ts


def is_feed_stale(data_timestamp, interval_minutes):
    last_ts = _as_aware_timestamp(data_timestamp)
    max_age = timedelta(minutes=max(8, interval_minutes * 3))
    return timezone.now() - last_ts > max_age


def validate_market_data(data, interval_minutes, min_candles=35):
    issues = []
    if data is None or data.empty:
        return False, ["DATA_EMPTY"]
    if len(data) < min_candles:
        issues.append("INSUFFICIENT_CANDLES")
    if data[["Open", "High", "Low", "Close"]].isna().any().any():
        issues.append("MISSING_PRICE_DATA")
    if (data["High"] < data["Low"]).any():
        issues.append("INVALID_HIGH_LOW")
    if (data[["Open", "High", "Low", "Close"]] <= 0).any().any():
        issues.append("NON_POSITIVE_PRICE")
    if data.index[-1] <= data.index[0]:
        issues.append("BAD_TIMESTAMP_ORDER")
    if is_feed_stale(data.index[-1], interval_minutes):
        issues.append("STALE_FEED")
    return not issues, issues


def previous_day_levels(data):
    if data.empty:
        return {"previous_high": None, "previous_low": None, "previous_close": None}

    latest_date = data.index[-1].date()
    previous_rows = data[data.index.date < latest_date]
    if previous_rows.empty:
        previous_rows = data.iloc[:-1]
    if previous_rows.empty:
        return {"previous_high": None, "previous_low": None, "previous_close": None}

    previous_date = previous_rows.index[-1].date()
    session = previous_rows[previous_rows.index.date == previous_date]
    return {
        "previous_high": round(float(session["High"].max()), 2),
        "previous_low": round(float(session["Low"].min()), 2),
        "previous_close": round(float(session.iloc[-1]["Close"]), 2),
    }
