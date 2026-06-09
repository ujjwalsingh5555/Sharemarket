import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import EMAIndicator, MACD
from ta.volatility import AverageTrueRange


def calculate_indicators(data):
    data = data.copy()
    data["EMA_9"] = EMAIndicator(close=data["Close"], window=9).ema_indicator()
    data["EMA_21"] = EMAIndicator(close=data["Close"], window=21).ema_indicator()
    data["EMA_50"] = EMAIndicator(close=data["Close"], window=50).ema_indicator()
    data["RSI"] = RSIIndicator(close=data["Close"], window=14).rsi()
    macd = MACD(close=data["Close"], window_slow=26, window_fast=12, window_sign=9)
    data["MACD"] = macd.macd()
    data["MACD_SIGNAL"] = macd.macd_signal()
    data["MACD_HIST"] = macd.macd_diff()
    data["ATR"] = AverageTrueRange(
        high=data["High"],
        low=data["Low"],
        close=data["Close"],
        window=14,
    ).average_true_range()
    data["Typical_Price"] = (data["High"] + data["Low"] + data["Close"]) / 3
    session_key = pd.Series(data.index.date, index=data.index)
    session_volume = data["Volume"].groupby(session_key).cumsum()
    session_vwap_value = (data["Typical_Price"] * data["Volume"]).groupby(session_key).cumsum()
    session_typical_mean = data["Typical_Price"].groupby(session_key).transform(
        lambda series: series.expanding().mean()
    )
    data["VWAP"] = session_vwap_value / session_volume.replace(0, pd.NA)
    data["VWAP"] = data["VWAP"].fillna(session_typical_mean)
    nonzero_volume = data["Volume"].where(data["Volume"] > 0)
    data["Volume_Mean_20"] = nonzero_volume.rolling(20, min_periods=5).mean()
    data["Volume_Std_20"] = nonzero_volume.rolling(20, min_periods=5).std()
    data["Volume_Z"] = (
        (data["Volume"] - data["Volume_Mean_20"])
        / data["Volume_Std_20"].replace(0, pd.NA)
    )
    data["Relative_Volume"] = data["Volume"] / data["Volume_Mean_20"].replace(0, pd.NA)
    data["Volume_Z"] = data["Volume_Z"].fillna(0.0)
    data["Relative_Volume"] = data["Relative_Volume"].fillna(1.0)
    return data.dropna(subset=["EMA_9", "EMA_21", "EMA_50", "RSI", "ATR", "VWAP"])


def trend_state(row):
    close = float(row["Close"])
    ema9 = float(row["EMA_9"])
    ema21 = float(row["EMA_21"])
    ema50 = float(row["EMA_50"])
    vwap = float(row["VWAP"])
    if ema9 > ema21 > ema50 and close > vwap:
        return "bullish"
    if ema9 < ema21 < ema50 and close < vwap:
        return "bearish"
    return "neutral"


def indicator_snapshot(row):
    return {
        "ema9": round(float(row["EMA_9"]), 2),
        "ema21": round(float(row["EMA_21"]), 2),
        "ema50": round(float(row["EMA_50"]), 2),
        "vwap": round(float(row["VWAP"]), 2),
        "rsi": round(float(row["RSI"]), 2),
        "macd": round(float(row["MACD"]), 4),
        "macd_signal": round(float(row["MACD_SIGNAL"]), 4),
        "macd_hist": round(float(row["MACD_HIST"]), 4),
        "atr": round(float(row["ATR"]), 2),
        "volume_zscore": round(float(row["Volume_Z"]), 2),
        "relative_volume": round(float(row["Relative_Volume"]), 2),
    }
