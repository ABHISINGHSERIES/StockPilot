from datetime import datetime, timezone
from time import monotonic
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="StockPilot AI", version="1.0.0",
              description="Educational daily stock research for Indian and US markets.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

INDIA = {
    "NSE": ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
            "ITC.NS", "SBIN.NS", "BHARTIARTL.NS", "LT.NS", "AXISBANK.NS",
            "KOTAKBANK.NS", "HINDUNILVR.NS", "BAJFINANCE.NS", "MARUTI.NS",
            "SUNPHARMA.NS", "TATAMOTORS.NS", "NTPC.NS", "POWERGRID.NS",
            "TATASTEEL.NS", "WIPRO.NS", "ADANIPORTS.NS", "ONGC.NS",
            "COALINDIA.NS", "ULTRACEMCO.NS", "ASIANPAINT.NS"],
    "BSE": ["RELIANCE.BO", "TCS.BO", "HDFCBANK.BO", "ICICIBANK.BO", "INFY.BO",
            "ITC.BO", "SBIN.BO", "BHARTIARTL.BO", "LT.BO", "AXISBANK.BO"]
}
US = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA",
      "BRK-B", "LLY", "JPM", "V", "WMT", "XOM", "MA", "COST", "NFLX",
      "ORCL", "JNJ", "PLTR", "AMD", "BAC", "CRM", "CVX", "KO", "PEP",
      "CSCO", "ABBV", "INTC", "DIS"]

_cache: dict[str, Any] = {}
_cache_at: dict[str, float] = {}
CACHE_SECONDS = 900


def rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / period, adjust=False).mean()
    value = 100 - (100 / (1 + gain / loss.replace(0, np.nan)))
    return float(value.iloc[-1]) if pd.notna(value.iloc[-1]) else 50.0


def analyse_symbol(symbol: str, frame: pd.DataFrame) -> dict[str, Any] | None:
    if frame is None or frame.empty or "Close" not in frame:
        return None
    close = frame["Close"].dropna()
    volume = frame["Volume"].dropna() if "Volume" in frame else pd.Series(dtype=float)
    if len(close) < 55:
        return None

    price = float(close.iloc[-1])
    sma20 = float(close.rolling(20).mean().iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    r = rsi(close)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    macd_bull = bool(macd.iloc[-1] > signal.iloc[-1])
    change1d = float((close.iloc[-1] / close.iloc[-2] - 1) * 100)
    change1m = float((close.iloc[-1] / close.iloc[-22] - 1) * 100) if len(close) >= 22 else 0.0
    returns = close.pct_change().dropna().tail(20)
    volatility = float(returns.std() * np.sqrt(252) * 100) if len(returns) else 0.0
    avg_vol = float(volume.tail(20).mean()) if len(volume) >= 20 else 0.0
    last_vol = float(volume.iloc[-1]) if len(volume) else 0.0
    vol_ratio = last_vol / avg_vol if avg_vol > 0 else 1.0

    score = 0
    reasons = []
    risks = []
    if price > sma20:
        score += 15
        reasons.append("Price above 20-day average")
    else:
        risks.append("Price below 20-day average")
    if sma20 > sma50:
        score += 20
        reasons.append("20-day trend above 50-day trend")
    else:
        risks.append("Short-term trend below 50-day trend")
    if macd_bull:
        score += 15
        reasons.append("MACD momentum positive")
    else:
        risks.append("MACD momentum is negative")
    if 45 <= r <= 65:
        score += 15
        reasons.append("RSI in a balanced momentum zone")
    elif 35 <= r < 45:
        score += 8
        reasons.append("RSI recovering from a weak zone")
    elif r > 75:
        risks.append("RSI indicates potentially overbought conditions")
    elif r < 30:
        risks.append("RSI indicates potentially oversold conditions")
    if change1m > 3:
        score += 15
        reasons.append("Positive 1-month price momentum")
    elif change1m > 0:
        score += 8
    else:
        risks.append("Negative 1-month price momentum")
    if vol_ratio > 1.2 and change1d > 0:
        score += 10
        reasons.append("Above-average volume on an up day")
    if volatility > 55:
        score -= 10
        risks.append("High recent price volatility")
    score = max(0, min(100, score))
    signal_text = "Research further" if score >= 70 else ("Watch" if score >= 50 else "Caution")
    return {
        "symbol": symbol, "price": round(price, 2), "change_1d_pct": round(change1d, 2),
        "change_1m_pct": round(change1m, 2), "rsi14": round(r, 1),
        "sma20": round(sma20, 2), "sma50": round(sma50, 2),
        "macd_bullish": macd_bull, "volume_ratio": round(vol_ratio, 2),
        "volatility_annualized_pct": round(volatility, 1), "score": score,
        "signal": signal_text, "reasons": reasons, "risks": risks
    }


def scan(market: str, exchange: str | None = None) -> dict[str, Any]:
    key = market + (":" + exchange if exchange else "")
    if key in _cache and monotonic() - _cache_at.get(key, 0) < CACHE_SECONDS:
        return _cache[key]
    symbols = (INDIA.get(exchange or "NSE", []) if market == "india" else US)
    if not symbols:
        raise HTTPException(status_code=400, detail="Unknown market or exchange")
    try:
        raw = yf.download(symbols, period="6mo", interval="1d", auto_adjust=True,
                          group_by="ticker", threads=False, progress=False, timeout=30)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Yahoo Finance did not respond with market data. It may be temporarily rate-limiting this server. Please retry in 1–2 minutes, or try NSE instead of BSE.") from exc
    if raw is None or raw.empty:
        raise HTTPException(status_code=503, detail="Yahoo Finance returned no price data. It may be temporarily rate-limiting requests. Please retry in 1–2 minutes.")
    rows = []
    for symbol in symbols:
        try:
            frame = raw[symbol] if isinstance(raw.columns, pd.MultiIndex) else raw
            item = analyse_symbol(symbol, frame)
            if item:
                rows.append(item)
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    rows.sort(key=lambda item: item["score"], reverse=True)
    result = {
        "market": market, "exchange": exchange or ("NSE" if market == "india" else "US"),
        "scanned": len(rows), "unavailable": len(symbols) - len(rows),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_note": "Yahoo Finance data via yfinance; may be delayed, incomplete or rate-limited. Not exchange-grade real-time data.",
        "results": rows
    }
    _cache[key] = result
    _cache_at[key] = monotonic()
    return result


@app.get("/")
def home():
    return FileResponse("static/index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "StockPilot AI"}


@app.get("/api/scan")
def scan_market(market: str = Query("india", pattern="^(india|us)$"),
                exchange: str = Query("NSE", pattern="^(NSE|BSE)$")):
    return scan(market, exchange if market == "india" else None)


@app.get("/api/universe")
def universe():
    return {"india": {"NSE": INDIA["NSE"], "BSE": INDIA["BSE"]}, "us": US}


app.mount("/static", StaticFiles(directory="static"), name="static")
