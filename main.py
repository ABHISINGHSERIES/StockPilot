from datetime import datetime, timezone
import json
import os
import re
import urllib.error
import urllib.request
from time import monotonic, sleep
from typing import Any
from collections import defaultdict, deque
from threading import Lock

import numpy as np
import pandas as pd
import yfinance as yf
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="StockPilot AI", version="1.1.0",
              description="Educational daily stock research for Indian and US markets.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Best-effort per-client API throttling. Limits are per running instance and reset on restart.
_RATE_WINDOW_SECONDS = 60.0
_RATE_LIMITS = {"default": 60, "agent_chat": 5}
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_rate_lock = Lock()


@app.middleware("http")
async def api_rate_limit(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)

    client_ip = request.client.host if request.client else "unknown"
    scope = "agent_chat" if path == "/api/agent/chat" else "default"
    limit = _RATE_LIMITS[scope]
    key = f"{client_ip}:{scope}"
    now = monotonic()

    with _rate_lock:
        bucket = _rate_buckets[key]
        while bucket and now - bucket[0] >= _RATE_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(_RATE_WINDOW_SECONDS - (now - bucket[0])))
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please wait before trying again."},
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)

        # Keep the in-memory limiter bounded during long-running deployments.
        if len(_rate_buckets) > 10000:
            expired_before = now - _RATE_WINDOW_SECONDS
            for bucket_key in list(_rate_buckets):
                entries = _rate_buckets[bucket_key]
                while entries and entries[0] < expired_before:
                    entries.popleft()
                if not entries:
                    _rate_buckets.pop(bucket_key, None)

    return await call_next(request)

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
_last_good: dict[str, Any] = {}
_company_info_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_company_news_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_sec_financial_cache: dict[str, tuple[float, dict[str, float]]] = {}
_sec_error_cache: dict[str, str] = {}
_screener_cache: dict[str, tuple[float, dict[str, float]]] = {}
_stockanalysis_cache: dict[str, tuple[float, dict[str, float]]] = {}
_company_info_error_cache: dict[str, str | None] = {}
CACHE_SECONDS = 900
COMPANY_CACHE_SECONDS = 1800
SEC_CACHE_SECONDS = 86400

SEC_CIK_BY_TICKER = {
    "AAPL":"0000320193", "MSFT":"0000789019", "NVDA":"0001045810", "AMZN":"0001018724",
    "GOOGL":"0001652044", "META":"0001326801", "AVGO":"0001730168", "TSLA":"0001318605",
    "BRK-B":"0001067983", "LLY":"0000059478", "JPM":"0000019617", "V":"0001403161",
    "WMT":"0000104169", "XOM":"0000034088", "MA":"0001141391", "COST":"0000909832",
    "NFLX":"0001065280", "ORCL":"0001341439", "JNJ":"0000200406", "PLTR":"0001321655",
    "AMD":"0000002488", "BAC":"0000070858", "CRM":"0001108524", "CVX":"0000093410",
    "KO":"0000021344", "PEP":"0000077476", "CSCO":"0000858877", "ABBV":"0001551152",
    "INTC":"0000050863", "DIS":"0001744489"
}


def sec_financial_metrics(symbol: str) -> dict[str, float]:
    base = ticker_base(symbol)
    cik = SEC_CIK_BY_TICKER.get(base)
    if not cik:
        return {}
    cached = _sec_financial_cache.get(base)
    if cached and monotonic() - cached[0] < SEC_CACHE_SECONDS:
        return cached[1]
    metrics: dict[str, float] = {}
    try:
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        req = urllib.request.Request(url, headers={
            "User-Agent": "StockPilot/1.0 (https://github.com/ABHISINGHSERIES/StockPilot)",
            "Accept": "application/json"
        })
        with urllib.request.urlopen(req, timeout=18) as response:
            payload = json.loads(response.read().decode("utf-8"))
        gaap = payload.get("facts", {}).get("us-gaap", {})

        def annual_values(tags: list[str]) -> list[float]:
            for tag in tags:
                fact = gaap.get(tag) or {}
                units = fact.get("units", {})
                values = units.get("USD", [])
                selected = []
                for item in values:
                    if item.get("form") not in ("10-K", "10-K/A"):
                        continue
                    if item.get("fp") not in (None, "FY"):
                        continue
                    start, end = item.get("start"), item.get("end")
                    if start and end:
                        try:
                            duration = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
                            if not 300 <= duration <= 400:
                                continue
                        except Exception:
                            continue
                    selected.append(item)
                by_end: dict[str, dict[str, Any]] = {}
                for item in sorted(selected, key=lambda x: (x.get("end", ""), x.get("filed", ""))):
                    by_end[item.get("end", "")] = item
                ordered = sorted(by_end.values(), key=lambda x: x.get("end", ""), reverse=True)
                if ordered:
                    return [float(item["val"]) for item in ordered[:3] if item.get("val") is not None]
            return []

        revenue = annual_values(["RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "Revenues"])
        net_income = annual_values(["NetIncomeLoss", "ProfitLoss"])
        equity = annual_values(["StockholdersEquity"])
        debt_current = annual_values(["LongTermDebtCurrent", "ShortTermBorrowings"])
        debt_noncurrent = annual_values(["LongTermDebtNoncurrent", "LongTermDebt"])
        operating_cash = annual_values(["NetCashProvidedByUsedInOperatingActivities"])
        capex = annual_values(["PaymentsToAcquirePropertyPlantAndEquipment"])

        if revenue:
            metrics["totalRevenue"] = revenue[0]
            if len(revenue) > 1 and revenue[1]:
                metrics["revenueGrowth"] = (revenue[0] / revenue[1]) - 1
        if net_income and revenue and revenue[0]:
            metrics["profitMargins"] = net_income[0] / revenue[0]
        if net_income and equity and equity[0]:
            denominator = (equity[0] + equity[1]) / 2 if len(equity) > 1 else equity[0]
            if denominator:
                metrics["returnOnEquity"] = net_income[0] / denominator
        if equity:
            total_debt = (debt_current[0] if debt_current else 0) + (debt_noncurrent[0] if debt_noncurrent else 0)
            if total_debt:
                metrics["debtToEquity"] = (total_debt / equity[0]) * 100
        if operating_cash and capex:
            metrics["freeCashflow"] = operating_cash[0] - capex[0]
    except Exception as exc:
        metrics = {}
        _sec_error_cache[base] = type(exc).__name__ + ": " + str(exc)[:180]
    if not metrics and base not in _sec_error_cache:
        _sec_error_cache[base] = "SEC response contained no recognized annual XBRL metrics"
    _sec_financial_cache[base] = (monotonic(), metrics)
    return metrics


def parse_financial_number(value: str) -> float | None:
    cleaned = value.replace(",", "").replace("%", "").replace("₹", "").strip()
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    return float(match.group(0)) if match else None


def stockanalysis_financial_metrics(symbol: str) -> dict[str, float]:
    base = ticker_base(symbol).lower()
    if symbol.upper().endswith((".NS", ".BO")):
        return {}
    cached = _stockanalysis_cache.get(base)
    if cached and monotonic() - cached[0] < SEC_CACHE_SECONDS:
        return cached[1]
    metrics: dict[str, float] = {}
    try:
        url = f"https://stockanalysis.com/stocks/{base}/financials/"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 StockPilot/1.0",
            "Accept": "text/html,application/xhtml+xml"
        })
        with urllib.request.urlopen(req, timeout=18) as response:
            page = response.read().decode("utf-8", errors="replace")
        soup = BeautifulSoup(page, "html.parser")
        for table in soup.find_all("table"):
            for row in table.find_all("tr"):
                cells = row.find_all(["th", "td"])
                if len(cells) < 2:
                    continue
                label = re.sub(r"\s+", " ", cells[0].get_text(" ", strip=True)).lower()
                values = [parse_financial_number(cell.get_text(" ", strip=True)) for cell in cells[1:]]
                values = [value for value in values if value is not None]
                if not values:
                    continue
                value = values[0]
                if label.startswith("revenue revenue") or (label.startswith("revenue") and "growth" not in label):
                    metrics["totalRevenue"] = value * 1_000_000
                elif label.startswith("revenue growth"):
                    metrics["revenueGrowth"] = value / 100
                elif "profit margin" in label:
                    metrics["profitMargins"] = value / 100
                elif label.startswith("free cash flow free cash flow") or (label.startswith("free cash flow") and "growth" not in label):
                    metrics["freeCashflow"] = value * 1_000_000
                elif label.startswith("return on equity") or label == "roe":
                    metrics["returnOnEquity"] = value / 100
                elif "debt/equity" in label or "debt to equity" in label:
                    metrics["debtToEquity"] = value
        metrics["currency"] = "USD"
    except Exception:
        metrics = {}
    _stockanalysis_cache[base] = (monotonic(), metrics)
    return metrics


def screener_financial_metrics(symbol: str) -> dict[str, float]:
    base = ticker_base(symbol)
    if not symbol.upper().endswith((".NS", ".BO")):
        return {}
    cached = _screener_cache.get(base)
    if cached and monotonic() - cached[0] < SEC_CACHE_SECONDS:
        return cached[1]
    metrics: dict[str, float] = {}
    try:
        url = f"https://www.screener.in/company/{base}/consolidated/"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 StockPilot/1.0",
            "Accept": "text/html,application/xhtml+xml"
        })
        with urllib.request.urlopen(req, timeout=18) as response:
            page = response.read().decode("utf-8", errors="replace")
        soup = BeautifulSoup(page, "html.parser")
        ratios: dict[str, float] = {}
        for item in soup.select("#top-ratios li"):
            name = item.select_one(".name")
            number = item.select_one(".number")
            if name and number:
                value = parse_financial_number(number.get_text(" ", strip=True))
                if value is not None:
                    ratios[name.get_text(" ", strip=True).lower()] = value

        def table_row(section_id: str, label: str) -> list[float]:
            section = soup.select_one("#" + section_id)
            if not section:
                return []
            for row in section.select("tr"):
                cells = row.find_all(["th", "td"])
                if not cells:
                    continue
                row_label = cells[0].get_text(" ", strip=True).lower().replace("+", "").strip()
                if row_label == label.lower():
                    values = [parse_financial_number(cell.get_text(" ", strip=True)) for cell in cells[1:]]
                    return [v for v in values if v is not None]
            return []

        market_cap = ratios.get("market cap")
        pe = ratios.get("stock p/e")
        book = ratios.get("book value")
        dividend = ratios.get("dividend yield")
        roe = ratios.get("roe")
        roce = ratios.get("roce")
        if market_cap is not None: metrics["marketCap"] = market_cap * 10_000_000
        if pe is not None: metrics["trailingPE"] = pe
        if book is not None: metrics["bookValue"] = book
        if dividend is not None: metrics["dividendYield"] = dividend / 100
        if roe is not None: metrics["returnOnEquity"] = roe / 100
        if roce is not None: metrics["returnOnCapitalEmployed"] = roce / 100

        sales = table_row("profit-loss", "sales")
        profit = table_row("profit-loss", "net profit")
        if sales:
            metrics["totalRevenue"] = sales[-1] * 10_000_000
            if len(sales) > 1 and sales[-2]:
                metrics["revenueGrowth"] = sales[-1] / sales[-2] - 1
        if sales and profit and sales[-1]:
            metrics["profitMargins"] = profit[-1] / sales[-1]
        borrowings = table_row("balance-sheet", "borrowings")
        equity_capital = table_row("balance-sheet", "equity capital")
        reserves = table_row("balance-sheet", "reserves")
        if borrowings and equity_capital and reserves:
            total_equity = equity_capital[-1] + reserves[-1]
            if total_equity:
                metrics["debtToEquity"] = borrowings[-1] / total_equity * 100
        free_cash_flow = table_row("cash-flow", "free cash flow")
        if free_cash_flow:
            metrics["freeCashflow"] = free_cash_flow[-1] * 10_000_000
        metrics["currency"] = "INR"
    except Exception:
        metrics = {}
    _screener_cache[base] = (monotonic(), metrics)
    return metrics

SECTOR_BY_TICKER = {
    "RELIANCE":"Energy", "ONGC":"Energy", "COALINDIA":"Energy", "NTPC":"Utilities", "POWERGRID":"Utilities",
    "TCS":"Technology", "INFY":"Technology", "WIPRO":"Technology",
    "HDFCBANK":"Financials", "ICICIBANK":"Financials", "SBIN":"Financials", "AXISBANK":"Financials",
    "KOTAKBANK":"Financials", "BAJFINANCE":"Financials",
    "ITC":"Consumer Staples", "HINDUNILVR":"Consumer Staples",
    "BHARTIARTL":"Communication Services", "LT":"Industrials", "ADANIPORTS":"Industrials",
    "MARUTI":"Consumer Discretionary", "TATAMOTORS":"Consumer Discretionary",
    "SUNPHARMA":"Healthcare", "TATASTEEL":"Materials", "ULTRACEMCO":"Materials", "ASIANPAINT":"Materials",
    "AAPL":"Technology", "MSFT":"Technology", "NVDA":"Technology", "GOOGL":"Communication Services",
    "META":"Communication Services", "AVGO":"Technology", "ORCL":"Technology", "CRM":"Technology",
    "CSCO":"Technology", "AMD":"Technology", "PLTR":"Technology", "INTC":"Technology",
    "AMZN":"Consumer Discretionary", "TSLA":"Consumer Discretionary", "NFLX":"Communication Services",
    "DIS":"Communication Services", "BRK-B":"Financials", "JPM":"Financials", "V":"Financials",
    "MA":"Financials", "BAC":"Financials", "LLY":"Healthcare", "JNJ":"Healthcare", "ABBV":"Healthcare",
    "WMT":"Consumer Staples", "COST":"Consumer Staples", "KO":"Consumer Staples", "PEP":"Consumer Staples",
    "XOM":"Energy", "CVX":"Energy"
}


def ticker_base(symbol: str) -> str:
    return symbol.upper().replace(".NS", "").replace(".BO", "")


def company_info(symbol: str) -> tuple[dict[str, Any], str | None]:
    key = symbol.upper().strip()
    cached = _company_info_cache.get(key)
    if cached and monotonic() - cached[0] < COMPANY_CACHE_SECONDS:
        return cached[1], _company_info_error_cache.get(key)
    errors = []
    info: dict[str, Any] = {}
    try:
        info = yf.Ticker(key).get_info() or {}
    except Exception as exc:
        errors.append(type(exc).__name__)
    if not info:
        queries = [key, ticker_base(key)]
        for query in dict.fromkeys(queries):
            try:
                found = yf.Search(query, max_results=10)
                quotes = getattr(found, "quotes", []) or []
                exact = next((q for q in quotes if str(q.get("symbol", "")).upper() == key), None)
                if exact is None:
                    exact = next((q for q in quotes if ticker_base(str(q.get("symbol", ""))) == ticker_base(key)), None)
                if exact:
                    info = exact
                    break
            except Exception as exc:
                errors.append(type(exc).__name__)

    if key.endswith((".NS", ".BO")):
        fallback = screener_financial_metrics(key)
        for field, value in fallback.items():
            if info.get(field) is None:
                info[field] = value
        if not fallback:
            errors.append("Screener fallback unavailable")
    else:
        sec = sec_financial_metrics(key)
        for field in ("totalRevenue", "revenueGrowth", "profitMargins", "returnOnEquity", "debtToEquity", "freeCashflow"):
            if info.get(field) is None and field in sec:
                info[field] = sec[field]
        stockanalysis = stockanalysis_financial_metrics(key)
        for field, value in stockanalysis.items():
            if info.get(field) is None:
                info[field] = value
        if not sec and not stockanalysis and ticker_base(key) in SEC_CIK_BY_TICKER:
            errors.append("SEC fallback: " + _sec_error_cache.get(ticker_base(key), "no recognized metrics") + "; StockAnalysis fallback unavailable")

    error_text = ", ".join(dict.fromkeys(errors)) if errors else None
    _company_info_cache[key] = (monotonic(), info)
    _company_info_error_cache[key] = error_text
    return info, error_text


def company_news_items(symbol: str) -> tuple[list[dict[str, Any]], str | None]:
    key = symbol.upper().strip()
    cached = _company_news_cache.get(key)
    if cached and monotonic() - cached[0] < COMPANY_CACHE_SECONDS:
        return cached[1], None
    errors = []
    items: list[dict[str, Any]] = []
    try:
        items = yf.Ticker(key).news or []
    except Exception as exc:
        errors.append(type(exc).__name__)
    if not items:
        for query in dict.fromkeys([key, ticker_base(key)]):
            try:
                found = yf.Search(query, max_results=12)
                items = getattr(found, "news", []) or []
                if items:
                    break
            except Exception as exc:
                errors.append(type(exc).__name__)
    _company_news_cache[key] = (monotonic(), items)
    return items, (", ".join(dict.fromkeys(errors)) if errors else None)


def rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / period, adjust=False).mean()
    value = 100 - (100 / (1 + gain / loss.replace(0, np.nan)))
    return float(value.iloc[-1]) if pd.notna(value.iloc[-1]) else 50.0


def analyse_symbol(symbol: str, frame: pd.DataFrame) -> dict[str, Any] | None:
    if frame is None or frame.empty or "Close" not in frame:
        return None
    close = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    volume = pd.to_numeric(frame["Volume"], errors="coerce").dropna() if "Volume" in frame else pd.Series(dtype=float)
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
    change1m = float((close.iloc[-1] / close.iloc[-22] - 1) * 100)
    returns = close.pct_change().dropna().tail(20)
    volatility = float(returns.std() * np.sqrt(252) * 100) if len(returns) else 0.0
    avg_vol = float(volume.tail(20).mean()) if len(volume) >= 20 else 0.0
    last_vol = float(volume.iloc[-1]) if len(volume) else 0.0
    vol_ratio = last_vol / avg_vol if avg_vol > 0 else 1.0

    score, reasons, risks = 0, [], []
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
    return {
        "symbol": symbol, "price": round(price, 2), "change_1d_pct": round(change1d, 2),
        "change_1m_pct": round(change1m, 2), "rsi14": round(r, 1),
        "sma20": round(sma20, 2), "sma50": round(sma50, 2),
        "macd_bullish": macd_bull, "volume_ratio": round(vol_ratio, 2),
        "volatility_annualized_pct": round(volatility, 1), "score": score,
        "signal": "Research further" if score >= 70 else ("Watch" if score >= 50 else "Caution"),
        "research_action": "BUY candidate — verify fundamentals" if score >= 70 and not risks else ("WATCH" if score >= 50 else "AVOID / high risk"),
        "reasons": reasons, "risks": risks
    }


def ticker_frame(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        for level in range(raw.columns.nlevels):
            values = raw.columns.get_level_values(level)
            if symbol in values:
                return raw.xs(symbol, axis=1, level=level, drop_level=True)
        return pd.DataFrame()
    return raw


def download_batch(symbols: list[str]) -> pd.DataFrame:
    # yfinance downloads ticker histories internally. Use a bounded worker pool
    # rather than threads=False, which serialises the ticker requests and can
    # exceed the browser timeout for a full universe scan.
    return yf.download(
        tickers=symbols, period="1y", interval="1d", auto_adjust=True,
        group_by="ticker", threads=5, progress=False, timeout=12
    )


def scan(market: str, exchange: str | None = None, force: bool = False) -> dict[str, Any]:
    key = market + (":" + exchange if exchange else "")
    if not force and key in _cache and monotonic() - _cache_at.get(key, 0) < CACHE_SECONDS:
        return _cache[key]
    symbols = INDIA.get(exchange or "NSE", []) if market == "india" else US
    if not symbols:
        raise HTTPException(status_code=400, detail="Unknown market or exchange")

    try:
        raw = download_batch(symbols)
    except Exception as exc:
        # Keep the last verified snapshot visible during a temporary provider outage.
        if key in _last_good:
            stale = dict(_last_good[key])
            stale["stale"] = True
            stale["warning"] = "Yahoo Finance is temporarily unavailable. Showing the last successful scan; check its timestamp before using it."
            return stale
        raise HTTPException(
            status_code=503,
            detail="Yahoo Finance did not return market data. It may be rate-limiting this server; please retry later."
        ) from exc

    rows: list[dict[str, Any]] = []
    if raw is not None and not raw.empty:
        for symbol in symbols:
            try:
                item = analyse_symbol(symbol, ticker_frame(raw, symbol))
                if item:
                    rows.append(item)
            except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError):
                continue

    if not rows:
        if key in _last_good:
            stale = dict(_last_good[key])
            stale["stale"] = True
            stale["warning"] = "Yahoo Finance returned no usable prices. Showing the last successful scan; check its timestamp before using it."
            return stale
        raise HTTPException(
            status_code=503,
            detail="Yahoo Finance returned no usable daily prices for this scan. The provider may be rate-limiting the free server. No prices have been fabricated."
        )

    rows.sort(key=lambda item: item["score"], reverse=True)
    result = {
        "market": market, "exchange": exchange or ("NSE" if market == "india" else "US"),
        "scanned": len(rows), "unavailable": len(symbols) - len(rows),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_note": "Yahoo Finance daily candles via yfinance. Prices may be delayed and some symbols may be unavailable. Not exchange-grade real-time data.",
        "partial": len(rows) < len(symbols),
        "stale": False,
        "results": rows
    }
    _cache[key] = result
    _cache_at[key] = monotonic()
    _last_good[key] = result
    return result


@app.get("/")
def home():
    return FileResponse("static/index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "StockPilot AI", "version": "1.1.0"}


@app.get("/api/scan")
def scan_market(
    market: str = Query("india", pattern="^(india|us)$"),
    exchange: str = Query("NSE", pattern="^(NSE|BSE)$"),
    refresh: bool = Query(False)
):
    return scan(market, exchange if market == "india" else None, force=refresh)


@app.get("/api/universe")
def universe():
    return {"india": {"NSE": INDIA["NSE"], "BSE": INDIA["BSE"]}, "us": US}



def normalize_symbol(raw: str, market: str = "india", exchange: str = "NSE") -> str:
    symbol = raw.strip().upper().replace(" ", "")
    if not symbol or len(symbol) > 30:
        raise HTTPException(status_code=400, detail="Enter a valid ticker symbol.")
    if market == "india" and not symbol.endswith((".NS", ".BO")):
        symbol += ".BO" if exchange == "BSE" else ".NS"
    return symbol


@app.get("/api/search")
def search_stocks(q: str = Query(..., min_length=1, max_length=50),
                  market: str = Query("india", pattern="^(india|us)$"),
                  exchange: str = Query("NSE", pattern="^(NSE|BSE)$")):
    try:
        query = q.strip()
        if market == "india":
            symbol = normalize_symbol(query, market, exchange)
            candidates = [symbol]
            # Also try the other Indian suffix for common symbol lookups.
            other = query.upper() + (".BO" if exchange == "NSE" else ".NS")
            if other not in candidates:
                candidates.append(other)
            found = []
            for candidate in candidates:
                try:
                    t = yf.Ticker(candidate)
                    hist = t.history(period="5d", interval="1d")
                    if not hist.empty:
                        found.append({"symbol": candidate, "name": candidate.replace(".NS", "").replace(".BO", "")})
                except Exception:
                    continue
            return {"results": found}
        result = yf.Search(query, max_results=12)
        quotes = getattr(result, "quotes", []) or []
        found = [{"symbol": x.get("symbol"), "name": x.get("shortname") or x.get("longname") or x.get("symbol")}
                 for x in quotes if x.get("symbol") and x.get("quoteType") == "EQUITY"]
        return {"results": found[:12]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Symbol search is temporarily unavailable. Try a ticker such as RELIANCE or AAPL.") from exc


@app.get("/api/quote")
def quote(symbol: str = Query(..., min_length=1, max_length=30)):
    try:
        t = yf.Ticker(symbol.upper().strip())
        hist = t.history(period="5d", interval="1d")
        if hist.empty:
            raise HTTPException(status_code=404, detail="No recent quote found for this symbol.")
        close = float(hist["Close"].dropna().iloc[-1])
        previous = float(hist["Close"].dropna().iloc[-2]) if len(hist["Close"].dropna()) > 1 else close
        return {"symbol": symbol.upper(), "price": round(close, 4),
                "change_pct": round((close / previous - 1) * 100, 2),
                "timestamp": hist.index[-1].isoformat(),
                "data_note": "Latest available Yahoo Finance candle; may be delayed and is not guaranteed real-time."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Quote provider temporarily unavailable.") from exc


@app.get("/api/chart")
def chart(symbol: str = Query(..., min_length=1, max_length=30),
          interval: str = Query("5m", pattern="^(5m|15m)$")):
    try:
        t = yf.Ticker(symbol.upper().strip())
        hist = t.history(period="5d", interval=interval, auto_adjust=True)
        if hist.empty:
            raise HTTPException(status_code=404, detail="Intraday candles are not available for this symbol.")
        points = [{"time": idx.isoformat(), "close": round(float(row["Close"]), 4),
                   "volume": int(row.get("Volume", 0) or 0)} for idx, row in hist.tail(250).iterrows()
                  if pd.notna(row["Close"])]
        return {"symbol": symbol.upper(), "interval": interval, "points": points,
                "data_note": "Intraday Yahoo Finance candles may be delayed, limited or unavailable."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Intraday chart provider temporarily unavailable.") from exc


@app.get("/api/fundamentals")
def fundamentals(symbol: str = Query(..., min_length=1, max_length=30)):
    key = symbol.upper().strip()
    try:
        info, provider_error = company_info(key)
        keys = {
            "company": info.get("longName") or info.get("shortName") or info.get("longname") or info.get("shortname"),
            "sector": info.get("sector") or info.get("sectorDisp"),
            "industry": info.get("industry") or info.get("industryDisp"),
            "market_cap": info.get("marketCap"), "pe_trailing": info.get("trailingPE"),
            "pe_forward": info.get("forwardPE"), "eps": info.get("trailingEps") or info.get("epsTrailingTwelveMonths"),
            "revenue": info.get("totalRevenue"), "revenue_growth": info.get("revenueGrowth"),
            "profit_margin": info.get("profitMargins"), "debt_to_equity": info.get("debtToEquity"),
            "return_on_equity": info.get("returnOnEquity"), "free_cashflow": info.get("freeCashflow"),
            "currency": info.get("currency") or info.get("financialCurrency")
        }
        available = any(value is not None for value in keys.values())
        note = ("Provider-reported company metrics with SEC, StockAnalysis or Screener fallbacks where available; fields may be missing or delayed and are not audited by StockPilot."
                if available else
                "Yahoo Finance temporarily withheld company fundamentals. No figures have been invented; retry later.")
        return {"symbol": key, "fundamentals": keys, "available": available,
                "provider_error": provider_error, "data_note": note}
    except Exception as exc:
        return {"symbol": key, "fundamentals": {}, "available": False,
                "provider_error": type(exc).__name__,
                "data_note": "Fundamental provider unavailable. No figures have been invented."}


@app.get("/api/news")
def stock_news(symbol: str = Query(..., min_length=1, max_length=30)):
    key = symbol.upper().strip()
    try:
        items, provider_error = company_news_items(key)
        output = []
        positive = {"beat", "growth", "profit", "upgrade", "surge", "record", "gain", "strong", "wins"}
        negative = {"loss", "fall", "drop", "downgrade", "probe", "fraud", "debt", "weak", "miss", "cuts"}
        for item in items[:12]:
            content = item.get("content", item)
            title = content.get("title") or item.get("title") or ""
            provider = content.get("provider", {}) or {}
            publisher = provider.get("displayName") or item.get("publisher") or "News source"
            canonical = content.get("canonicalUrl", {}) or {}
            link = canonical.get("url") or item.get("link")
            words = set(title.lower().replace(",", " ").replace(".", " ").split())
            sentiment = "Positive" if words & positive and not words & negative else ("Negative" if words & negative and not words & positive else "Mixed / unclear")
            if title:
                output.append({"title": title, "publisher": publisher, "url": link, "sentiment": sentiment})
        return {"symbol": key, "news": output, "available": bool(output),
                "provider_error": provider_error,
                "sentiment_note": "Headline keyword tagging only; not an AI opinion or verified investment signal."}
    except Exception as exc:
        return {"symbol": key, "news": [], "available": False, "provider_error": type(exc).__name__,
                "sentiment_note": "News provider unavailable. No headlines have been invented."}


@app.get("/api/backtest")
def backtest(symbol: str = Query(..., min_length=1, max_length=30)):
    """Educational SMA20/SMA50 crossover backtest on adjusted daily candles."""
    try:
        hist = yf.Ticker(symbol.upper().strip()).history(period="5y", interval="1d", auto_adjust=True)
        close = pd.to_numeric(hist.get("Close"), errors="coerce").dropna()
        if len(close) < 80:
            raise HTTPException(status_code=404, detail="Not enough daily history for a backtest.")
        fast = close.rolling(20).mean()
        slow = close.rolling(50).mean()
        signal = (fast > slow).astype(float).shift(1).fillna(0)
        daily = close.pct_change().fillna(0)
        strategy = signal * daily
        curve = (1 + strategy).cumprod()
        market = (1 + daily).cumprod()
        peak = curve.cummax()
        drawdown = (curve / peak - 1) * 100
        entries = ((signal.diff() == 1)).sum()
        return {"symbol": symbol.upper(), "strategy_return_pct": round((curve.iloc[-1]-1)*100,2),
                "buy_hold_return_pct": round((market.iloc[-1]-1)*100,2), "trades": int(entries),
                "max_drawdown_pct": round(float(drawdown.min()),2),
                "note": "Simplified daily SMA crossover simulation; excludes fees, taxes, slippage and dividends. Past results do not predict future returns."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Backtest data temporarily unavailable.") from exc


@app.get("/api/levels")
def levels(symbol: str = Query(..., min_length=1, max_length=30)):
    try:
        hist = yf.Ticker(symbol.upper().strip()).history(period="6mo", interval="1d", auto_adjust=True)
        if len(hist) < 20:
            raise HTTPException(status_code=404, detail="Not enough daily candles to estimate levels.")
        recent = hist.tail(60)
        lows = pd.to_numeric(recent["Low"], errors="coerce").dropna()
        highs = pd.to_numeric(recent["High"], errors="coerce").dropna()
        price = float(recent["Close"].iloc[-1])
        supports = sorted([float(x) for x in lows if x < price], key=lambda x: abs(price-x))[:3]
        resistances = sorted([float(x) for x in highs if x > price])[:3]
        return {"symbol": symbol.upper(), "support": [round(x,2) for x in supports],
                "resistance": [round(x,2) for x in resistances],
                "note": "Approximate recent 60-session low/high levels, not validated pivot zones."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Price level data temporarily unavailable.") from exc


@app.get("/api/financial-review")
def financial_review(symbol: str = Query(..., min_length=1, max_length=30)):
    key = symbol.upper().strip()
    info, provider_error = company_info(key)
    findings = []
    margin = info.get("profitMargins")
    roe = info.get("returnOnEquity")
    debt = info.get("debtToEquity")
    growth = info.get("revenueGrowth")
    fcf = info.get("freeCashflow")
    findings.append("Profit margin: " + (f"{margin*100:.1f}%" if margin is not None else "not reported"))
    findings.append("Return on equity: " + (f"{roe*100:.1f}%" if roe is not None else "not reported"))
    findings.append("Revenue growth: " + (f"{growth*100:.1f}%" if growth is not None else "not reported"))
    findings.append("Debt/equity: " + (f"{debt:.1f}" if debt is not None else "not reported"))
    findings.append("Free cash flow: " + (str(fcf) if fcf is not None else "not reported"))
    flags = []
    if margin is not None and margin < 0: flags.append("Negative reported profit margin")
    if roe is not None and roe < 0: flags.append("Negative reported return on equity")
    if debt is not None and debt > 200: flags.append("Elevated debt/equity ratio (above 200)")
    if growth is not None and growth < 0: flags.append("Negative reported revenue growth")
    if fcf is not None and fcf < 0: flags.append("Negative reported free cash flow")
    findings.append("Flags: " + ("; ".join(flags) if flags else "No basic red flags from available fields"))
    available = any(x is not None for x in (margin, roe, debt, growth, fcf))
    if not available:
        findings.append("Data status: provider did not supply these financial metrics; no values were estimated.")
    return {"symbol": key, "findings": findings, "available": available,
            "provider_error": provider_error,
            "note": "Rule-based snapshot of Yahoo Finance, SEC, StockAnalysis or Screener fields; not AI analysis, audited statements or accounting advice."}


@app.get("/api/sectors")
def sector_overview(market: str = Query("india", pattern="^(india|us)$"),
                    exchange: str = Query("NSE", pattern="^(NSE|BSE)$")):
    # Reuse the market scan snapshot so sector analysis does not make dozens of extra Yahoo requests.
    snapshot = scan(market, exchange if market == "india" else None)
    grouped: dict[str, list[float]] = {}
    for item in snapshot.get("results", []):
        sector = SECTOR_BY_TICKER.get(ticker_base(item["symbol"]), "Other")
        grouped.setdefault(sector, []).append(float(item.get("change_1m_pct", 0.0)))
    result = [{"sector": key, "stocks": len(values),
               "average_1m_pct": round(sum(values)/len(values), 2)}
              for key, values in grouped.items() if values]
    result.sort(key=lambda x: x["average_1m_pct"], reverse=True)
    if not result:
        raise HTTPException(status_code=503, detail="Sector analysis needs a successful market scan first.")
    return {"market": market, "sectors": result, "stale": bool(snapshot.get("stale", False)),
            "note": "Sector labels are a maintained classification; performance is calculated from the available scan snapshot and may be stale or partial."}


@app.get("/api/risk-review")
def risk_review(market: str = Query("india", pattern="^(india|us)$"), exchange: str = Query("NSE", pattern="^(NSE|BSE)$")):
    """Indicative inverse-volatility research weights from the available universe."""
    symbols = INDIA.get(exchange, []) if market == "india" else US
    candidates = []
    for symbol in symbols:
        try:
            hist = yf.Ticker(symbol).history(period="6mo", interval="1d", auto_adjust=True)
            close = pd.to_numeric(hist.get("Close"), errors="coerce").dropna()
            returns = close.pct_change().dropna().tail(60)
            if len(returns) < 30: continue
            vol = float(returns.std() * np.sqrt(252) * 100)
            momentum = float((close.iloc[-1] / close.iloc[-22] - 1) * 100) if len(close) >= 22 else 0.0
            drawdown = float(((close / close.cummax()) - 1).tail(60).min() * 100)
            if vol <= 0 or not np.isfinite(vol): continue
            score = max(0.0, min(100.0, 55 + momentum * 0.7 + drawdown * 0.35 - vol * 0.25))
            candidates.append({"symbol": symbol, "vol": vol, "momentum": momentum, "score": score})
        except Exception:
            continue
    if not candidates: raise HTTPException(status_code=503, detail="Risk review data unavailable.")
    ranked = sorted(candidates, key=lambda x: x["score"], reverse=True)[:10]
    active = ranked[:]
    weights = {}
    remaining = 1.0
    while active and remaining > 1e-8:
        inv = {x["symbol"]: 1 / x["vol"] for x in active}
        total = sum(inv.values())
        capped = [x for x in active if remaining * inv[x["symbol"]] / total > 0.20]
        if not capped:
            for x in active:
                weights[x["symbol"]] = remaining * inv[x["symbol"]] / total
            break
        for x in capped:
            weights[x["symbol"]] = 0.20
            remaining -= 0.20
            active.remove(x)
    items = [{"symbol": x["symbol"], "weight_pct": round(weights.get(x["symbol"], 0) * 100, 2), "return_1m_pct": round(x["momentum"], 2), "volatility_pct": round(x["vol"], 2), "risk_score": round(x["score"], 1)} for x in ranked]
    return {"market": market, "items": items, "note": "Illustrative inverse-volatility weights capped at 20%, based on a limited ticker universe and historical prices. Not personalised advice; ignores correlations, taxes, fees, liquidity, goals and drawdown tolerance."}

app.mount("/static", StaticFiles(directory="static"), name="static")


class AgentMessage(BaseModel):
    message: str = Field(min_length=2, max_length=6000)
    symbol: str | None = Field(default=None, max_length=30)
    market: str = Field(default="india", pattern="^(india|us|global)$")
    history: list[dict[str, str]] = Field(default_factory=list, max_length=12)


def agent_market_context(question: str, symbol: str | None, market: str) -> dict[str, Any]:
    """Collect verifiable provider data; never fabricate missing values."""
    context: dict[str, Any] = {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Yahoo Finance via yfinance",
        "data_quality": "May be delayed, incomplete or unavailable; verify against exchange and issuer sources."
    }
    chosen = (symbol or "").strip().upper()
    if not chosen:
        match = re.search(r"(?<![A-Z0-9])([A-Z]{1,10}(?:\.[A-Z]{1,3})?|\^[A-Z0-9]{2,10}|[A-Z]{2,8}=[A-Z])(?=\W|$)", question.upper())
        if match:
            candidate = match.group(1)
            if candidate in set(US) or candidate in {x.replace(".NS", "").replace(".BO", "") for x in INDIA["NSE"] + INDIA["BSE"]} or candidate in set(INDIA["NSE"] + INDIA["BSE"]) or candidate.startswith("^") or "=" in candidate or "." in candidate:
                chosen = candidate
    if chosen:
        if market == "india" and chosen not in US and not chosen.endswith((".NS", ".BO")) and not chosen.startswith("^"):
            chosen += ".NS"
        try:
            ticker = yf.Ticker(chosen)
            hist = ticker.history(period="1y", interval="1d", auto_adjust=True)
            close = pd.to_numeric(hist.get("Close"), errors="coerce").dropna()
            if len(close):
                context["instrument"] = {
                    "symbol": chosen,
                    "last_available_close": round(float(close.iloc[-1]), 4),
                    "candle_timestamp": hist.index[-1].isoformat(),
                    "change_1d_pct": round(float((close.iloc[-1] / close.iloc[-2] - 1) * 100), 3) if len(close) > 1 else None,
                    "change_1m_pct": round(float((close.iloc[-1] / close.iloc[-22] - 1) * 100), 3) if len(close) > 22 else None,
                    "change_1y_pct": round(float((close.iloc[-1] / close.iloc[0] - 1) * 100), 3) if len(close) > 1 else None,
                    "rsi14": round(rsi(close), 2) if len(close) >= 20 else None,
                    "sma20": round(float(close.rolling(20).mean().iloc[-1]), 4) if len(close) >= 20 else None,
                    "sma50": round(float(close.rolling(50).mean().iloc[-1]), 4) if len(close) >= 50 else None
                }
            info = ticker.get_info() or {}
            context["fundamentals"] = {
                key: info.get(key) for key in (
                    "longName", "sector", "industry", "marketCap", "trailingPE", "forwardPE",
                    "trailingEps", "totalRevenue", "revenueGrowth", "profitMargins",
                    "debtToEquity", "returnOnEquity", "freeCashflow", "currency"
                ) if info.get(key) is not None
            }
            news = []
            for item in (ticker.news or [])[:8]:
                content = item.get("content", item)
                provider = content.get("provider", {}) or {}
                link = (content.get("canonicalUrl", {}) or {}).get("url") or item.get("link")
                news.append({
                    "title": content.get("title") or item.get("title"),
                    "publisher": provider.get("displayName") or item.get("publisher"),
                    "url": link,
                    "published": content.get("pubDate") or item.get("providerPublishTime")
                })
            context["recent_headlines"] = news
        except Exception as exc:
            context["instrument_data_error"] = type(exc).__name__
    if market == "global" or not chosen:
        benchmarks = ["^GSPC", "^IXIC", "^DJI", "^VIX", "^NSEI", "^BSESN", "GC=F", "CL=F", "USDINR=X", "BTC-USD"]
        snapshot = []
        for ticker_symbol in benchmarks:
            try:
                h = yf.Ticker(ticker_symbol).history(period="5d", interval="1d")
                c = pd.to_numeric(h.get("Close"), errors="coerce").dropna()
                if len(c):
                    snapshot.append({"symbol": ticker_symbol, "last_available_close": round(float(c.iloc[-1]), 4),
                                     "candle_timestamp": h.index[-1].isoformat(),
                                     "change_pct": round(float((c.iloc[-1] / c.iloc[-2] - 1) * 100), 3) if len(c) > 1 else None})
            except Exception:
                continue
        context["benchmark_snapshot"] = snapshot
    try:
        search = yf.Search(question[:180], max_results=8)
        news_items = getattr(search, "news", []) or []
        if news_items:
            context["market_headlines"] = [
                {"title": (x.get("content", x).get("title") or x.get("title")),
                 "publisher": ((x.get("content", x).get("provider", {}) or {}).get("displayName") or x.get("publisher")),
                 "url": ((x.get("content", x).get("canonicalUrl", {}) or {}).get("url") or x.get("link"))}
                for x in news_items[:8]
            ]
    except Exception:
        context["market_headlines"] = []
    return context


@app.get("/api/agent/status")
def agent_status():
    return {
        "agent": "StockPilot Market Intelligence Agent",
        "configured": bool(os.getenv("GEMINI_API_KEY")),
        "model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "market_data": "Yahoo Finance via yfinance; delayed/unofficial",
        "coverage": "User-requested tickers plus a small global benchmark snapshot; not full exchange coverage."
    }


@app.post("/api/agent/chat")
def agent_chat(payload: AgentMessage):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=503, detail="AI agent is implemented but not activated: add GEMINI_API_KEY in Render Environment. Google AI Studio offers a free-tier key in supported regions.")
    context = agent_market_context(payload.message, payload.symbol, payload.market)
    system_prompt = (
        "You are StockPilot, a careful market-intelligence research agent covering Indian and US markets and global macro assets. "
        "Answer the user's actual question directly. Use only the supplied market context for current numerical claims. "
        "Never invent prices, dates, filings, headlines, events, or citations. If context lacks data, say it is unavailable and explain what source is needed. "
        "Separate observed facts, interpretation, scenarios, and uncertainty. Explain technical and fundamental metrics in plain language. "
        "For any buy/sell/hold question, do not issue personalised instructions or promise returns; give a balanced research framework, risks, time horizon considerations, and what could invalidate a thesis. "
        "Mention the data provider and timestamp where relevant. Flag that Yahoo Finance data can be delayed or incomplete. "
        "Do not claim to monitor markets continuously or have executed trades. Do not provide fabricated URLs. "
        "Use concise headings and bullets. This is educational research, not financial advice."
    )
    turns = []
    for item in payload.history[-10:]:
        role = "model" if item.get("role") == "assistant" else "user"
        content = str(item.get("content", ""))[:3000]
        if content:
            turns.append({"role": role, "parts": [{"text": content}]})
    turns.append({"role": "user", "parts": [{"text": "Question: " + payload.message + "\n\nVerified market context JSON:\n" + json.dumps(context, ensure_ascii=False, default=str)}]})
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    request_body = json.dumps({"systemInstruction": {"parts": [{"text": system_prompt}]}, "contents": turns, "generationConfig": {"temperature": 0.25, "maxOutputTokens": 1600}}).encode("utf-8")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=request_body, headers={"Content-Type": "application/json", "x-goog-api-key": api_key}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
        parts = result.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        answer = "\n".join(part.get("text", "") for part in parts if part.get("text"))
        if not answer:
            raise ValueError("Empty AI response")
        return {"answer": answer, "context": context, "model": model, "agent": "StockPilot Market Intelligence Agent"}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise HTTPException(status_code=502, detail="AI provider error: " + detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="AI agent could not complete this request. Try again later.") from exc
