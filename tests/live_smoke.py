# Re-run full production tests after the StockAnalysis financial fallback deployment.
# Verify the latest deployed SEC and Screener fallbacks.
# Production smoke suite: live API checks plus browser interaction checks.
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright

BASE = os.getenv("STOCKPILOT_URL", "https://stockpilot-ai-2pwy.onrender.com").rstrip("/")
checks = []
failures = []

def record(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    print(("PASS" if ok else "FAIL") + " | " + name + ((" | " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failures.append(name)

def http_json(method, path, payload=None, timeout=180):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    attempts = 4 if path.startswith(("/api/health", "/api/universe", "/api/scan")) else 1
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode()) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:700]
            if exc.code == 502 and attempt + 1 < attempts:
                time.sleep(5)
                continue
            raise RuntimeError("HTTP %s: %s" % (exc.code, body)) from exc

def api_check(name, path, predicate=lambda d: True, timeout=180, method="GET", payload=None):
    try:
        status, data = http_json(method, path, payload, timeout)
        ok = status == 200 and predicate(data)
        detail = "HTTP " + str(status)
        if not ok:
            detail += " response shape/data check failed: " + json.dumps(data, default=str)[:1000]
        record(name, ok, detail)
        return data if ok else None
    except Exception as exc:
        record(name, False, type(exc).__name__ + ": " + str(exc)[:260])
        return None

def run_live_api_tests():
    print("\n=== LIVE PRODUCTION API TESTS ===", flush=True)
    api_check("Backend health", "/api/health", lambda d: d.get("status") == "ok", 60)
    universe = api_check("India + US ticker universe", "/api/universe",
        lambda d: len(d.get("india", {}).get("NSE", [])) > 0 and len(d.get("india", {}).get("BSE", [])) > 0 and len(d.get("us", [])) > 0, 60)
    if universe:
        record("Universe contains Indian and US tickers", True,
            "NSE %s / BSE %s / US %s" % (len(universe["india"]["NSE"]), len(universe["india"]["BSE"]), len(universe["us"])))
    scan_us = api_check("Live US market scan", "/api/scan?market=us",
        lambda d: isinstance(d.get("results"), list) and len(d["results"]) > 0 and d.get("scanned", 0) > 0, 240)
    scan_in = api_check("Live India NSE market scan", "/api/scan?market=india&exchange=NSE",
        lambda d: isinstance(d.get("results"), list) and len(d["results"]) > 0 and d.get("scanned", 0) > 0, 240)
    scan_bse = api_check("Live India BSE market scan", "/api/scan?market=india&exchange=BSE",
        lambda d: isinstance(d.get("results"), list) and len(d["results"]) > 0 and d.get("scanned", 0) > 0, 240)
    api_check("Ticker search (AAPL)", "/api/search?q=AAPL&market=us",
        lambda d: isinstance(d.get("results"), list) and any(x.get("symbol") == "AAPL" for x in d["results"]), 90)
    quote = api_check("Real quote (AAPL)", "/api/quote?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("price"), (int, float)) and d["price"] > 0, 90)
    api_check("Intraday chart candles", "/api/chart?symbol=AAPL&interval=5m",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("points"), list) and len(d["points"]) > 0, 120)
    api_check("Company fundamentals", "/api/fundamentals?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("fundamentals"), dict) and d.get("available") is True, 120)
    api_check("Company news feed", "/api/news?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("news"), list) and d.get("available") is True and len(d["news"]) > 0, 120)
    api_check("Historical backtest", "/api/backtest?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and "strategy_return_pct" in d and "max_drawdown_pct" in d, 150)
    api_check("Support and resistance", "/api/levels?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("support"), list) and isinstance(d.get("resistance"), list), 120)
    api_check("Financial health review (US / SEC + StockAnalysis)", "/api/financial-review?symbol=AAPL",
        lambda d: d.get("symbol") == "AAPL" and isinstance(d.get("findings"), list) and d.get("available") is True, 120)
    api_check("Indian company fundamentals", "/api/fundamentals?symbol=RELIANCE.NS",
        lambda d: d.get("symbol") == "RELIANCE.NS" and isinstance(d.get("fundamentals"), dict) and d.get("available") is True, 120)
    api_check("Indian company news", "/api/news?symbol=RELIANCE.NS",
        lambda d: d.get("symbol") == "RELIANCE.NS" and isinstance(d.get("news"), list) and d.get("available") is True, 120)
    api_check("Indian financial health review", "/api/financial-review?symbol=RELIANCE.NS",
        lambda d: d.get("symbol") == "RELIANCE.NS" and isinstance(d.get("findings"), list) and d.get("available") is True, 120)
    api_check("US sector analysis", "/api/sectors?market=us",
        lambda d: isinstance(d.get("sectors"), list) and len(d["sectors"]) > 0, 240)
    api_check("India sector analysis", "/api/sectors?market=india&exchange=NSE",
        lambda d: isinstance(d.get("sectors"), list) and len(d["sectors"]) > 0, 240)
    api_check("US risk-adjusted portfolio review", "/api/risk-review?market=us",
        lambda d: isinstance(d.get("items"), list) and len(d["items"]) > 0, 240)
    api_check("India risk-adjusted portfolio review", "/api/risk-review?market=india&exchange=NSE",
        lambda d: isinstance(d.get("items"), list) and len(d["items"]) > 0, 240)
    status = api_check("Gemini agent configuration", "/api/agent/status",
        lambda d: d.get("configured") is True and d.get("model") == "gemini-3.5-flash-lite", 60)
    if status:
        api_check("Real Gemini AI response", "/api/agent/chat",
            lambda d: isinstance(d.get("answer"), str) and len(d["answer"].strip()) > 15 and d.get("model"),
            180, "POST", {"message":"In simple words, explain what RSI measures. Do not give a stock recommendation.",
                          "symbol":"AAPL","market":"us","history":[]})
    # Confirm the production Supabase REST endpoint and table are reachable.
    try:
        app_js = urllib.request.urlopen(BASE + "/static/app.js", timeout=60).read().decode()
        import re
        u = re.search(r'const SUPABASE_URL="([^"]+)"', app_js)
        k = re.search(r'const SUPABASE_KEY="([^"]+)"', app_js)
        if not (u and k):
            raise RuntimeError("Supabase public configuration not found in frontend")
        req = urllib.request.Request(u.group(1) + "/rest/v1/stockpilot_workspace?select=user_id&limit=0",
                                     headers={"apikey": k.group(1), "Accept":"application/json"})
        with urllib.request.urlopen(req, timeout=60) as response:
            body = response.read()
            record("Supabase workspace table REST access", response.status == 200,
                   "HTTP " + str(response.status))
    except Exception as exc:
        record("Supabase workspace table REST access", False, type(exc).__name__ + ": " + str(exc)[:260])

def run_browser_ui_tests():
    print("\n=== REAL BROWSER UI TESTS (API fixtures isolate UI wiring) ===", flush=True)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append("console error: " + msg.text) if msg.type == "error" and "503 (Service Unavailable)" not in msg.text else None)
        cloud = {"data": None, "writes": 0}
        ui_failures = {"fundamentals": False}
        def mock_api(route):
            url = route.request.url
            path = url.split("/api/", 1)[-1]
            now = datetime.now(timezone.utc).isoformat()
            stock = {"symbol":"AAPL","price":100.0,"change_1d_pct":1.2,"change_1m_pct":3.4,
                     "rsi14":55.0,"sma20":98.0,"sma50":95.0,"macd_bullish":True,
                     "volume_ratio":1.3,"volatility_annualized_pct":22.0,"score":82,
                     "signal":"Research further","research_action":"WATCH",
                     "reasons":["Price above 20-day average"],"risks":[]}
            if path.startswith("scan"):
                data={"market":"india","exchange":"NSE","scanned":1,"unavailable":0,"updated_at":now,
                      "data_note":"Fixture data","stale":False,"results":[stock]}
            elif path.startswith("universe"):
                data={"india":{"NSE":["RELIANCE.NS"],"BSE":["RELIANCE.BO"]},"us":["AAPL"]}
            elif path.startswith("search"):
                data={"results":[{"symbol":"AAPL","name":"Apple Inc."}]}
            elif path.startswith("quote"):
                data={"symbol":"AAPL","price":100.0,"change_pct":1.0,"timestamp":now,"data_note":"Fixture"}
            elif path.startswith("chart"):
                data={"symbol":"AAPL","interval":"5m","points":[{"time":now,"close":100.0,"volume":1000},{"time":now,"close":101.0,"volume":1200}],"data_note":"Fixture chart"}
            elif path.startswith("fundamentals"):
                if ui_failures["fundamentals"]:
                    route.fulfill(status=503, content_type="application/json", body=json.dumps({"detail":"Fixture fundamentals unavailable"})); return
                data={"symbol":"AAPL","fundamentals":{"sector":"Technology","industry":"Consumer Electronics","market_cap":1000000,"pe_trailing":25,"pe_forward":22,"eps":4,"revenue":100000,"revenue_growth":0.1,"profit_margin":0.2,"debt_to_equity":1,"return_on_equity":0.3,"free_cashflow":1000,"currency":"USD"}}
            elif path.startswith("news"):
                data={"symbol":"AAPL","news":[{"title":"Fixture headline","publisher":"Test source","url":"https://example.com","sentiment":"Mixed / unclear"}]}
            elif path.startswith("backtest"):
                data={"symbol":"AAPL","strategy_return_pct":8.2,"buy_hold_return_pct":10.1,"trades":3,"max_drawdown_pct":-4.2,"note":"Fixture"}
            elif path.startswith("sectors"):
                data={"market":"us","sectors":[{"sector":"Technology","stocks":1,"average_1m_pct":2.3}],"note":"Fixture"}
            elif path.startswith("levels"):
                data={"symbol":"AAPL","support":[95.0],"resistance":[105.0],"note":"Fixture"}
            elif path.startswith("financial-review"):
                data={"symbol":"AAPL","findings":["Profit margin: 20%","Return on equity: 30%"]}
            elif path.startswith("risk-review"):
                data={"market":"us","items":[{"symbol":"AAPL","weight_pct":20,"return_1m_pct":3.4,"volatility_pct":22,"risk_score":70}],"note":"Fixture"}
            elif path.startswith("agent/status"):
                data={"configured":True,"model":"fixture-model"}
            elif path.startswith("agent/chat"):
                data={"answer":"RSI measures the speed and size of recent price changes on a scale from 0 to 100.","model":"fixture-model"}
            else:
                return route.continue_()
            route.fulfill(status=200, content_type="application/json", body=json.dumps(data))
        page.route("https://stockpilot-ai-2pwy.onrender.com/api/**", mock_api)
        def mock_supabase(route):
            url = route.request.url
            method = route.request.method
            if "/auth/v1/signup" in url or "grant_type=password" in url:
                route.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "access_token":"test-access-token","refresh_token":"test-refresh-token",
                    "token_type":"bearer","expires_in":3600,
                    "user":{"id":"00000000-0000-4000-8000-000000000001","email":"smoke@example.test"}}))
            elif "/auth/v1/logout" in url:
                route.fulfill(status=204, body="")
            elif "/auth/v1/user" in url:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"id":"00000000-0000-4000-8000-000000000001","email":"smoke@example.test"}))
            elif "/rest/v1/stockpilot_workspace" in url and method == "GET":
                body=[] if cloud["data"] is None else [{"data":cloud["data"]}]
                route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            elif "/rest/v1/stockpilot_workspace" in url and method == "POST":
                payload=route.request.post_data_json
                cloud["data"]=payload.get("data"); cloud["writes"]+=1
                route.fulfill(status=201, body="")
            else:
                route.fulfill(status=200, body="{}")
        page.route("https://uypffretwxridxqjhodg.supabase.co/**", mock_supabase)
        try:
            response=page.goto(BASE, wait_until="domcontentloaded", timeout=120000)
            record("Browser opens production dashboard", response is not None and response.status == 200,
                   "HTTP " + str(response.status if response else "none"))
            page.wait_for_selector("#refresh", timeout=30000)
            page.wait_for_timeout(500)
            record("Initial market scan renders rows", page.locator("#stocks tr").count() > 0)
            page.locator('[data-market="us"]').click()
            page.wait_for_timeout(200)
            record("US market tab switches", "active" in (page.locator('[data-market="us"]').get_attribute("class") or ""))
            page.locator('[data-market="india"]').click()
            page.wait_for_timeout(200)
            page.locator("#exchange").select_option("BSE")
            page.locator("#refresh").click()
            page.wait_for_timeout(200)
            record("Refresh scan button responds", "AAPL" in page.locator("#stocks").inner_text())
            page.locator("#stock-query").fill("AAPL")
            page.locator("#search-btn").click()
            page.wait_for_selector(".result-chip", timeout=10000)
            page.locator(".result-chip").click()
            page.wait_for_timeout(300)
            record("Stock search and research panel", "AAPL research" in page.locator("#research-title").inner_text())
            page.locator('[data-interval="5m"]').click(); page.wait_for_timeout(100)
            record("5-minute chart interval button", "active" in (page.locator('[data-interval="5m"]').get_attribute("class") or ""))
            page.locator('[data-interval="15m"]').click()
            page.wait_for_timeout(200)
            record("Chart interval selector responds", "active" in (page.locator('[data-interval="15m"]').get_attribute("class") or ""))
            ui_failures["fundamentals"] = True
            page.locator("#search-btn").click(); page.wait_for_timeout(300)
            record("Research panels fail independently", "Fundamentals unavailable" in page.locator("#fundamentals").inner_text() and "Fixture chart" in page.locator("#chart-note").inner_text() and "Fixture headline" in page.locator("#news").inner_text())
            ui_failures["fundamentals"] = False
            page.locator("#p-symbol").fill("AAPL"); page.locator("#p-qty").fill("1"); page.locator("#p-cost").fill("90")
            page.locator("#p-add").click()
            record("Portfolio add button", "AAPL" in page.locator("#portfolio-list").inner_text())
            page.locator("#w-symbol").fill("AAPL"); page.locator("#w-target").fill("999")
            page.locator("#w-add").click()
            record("Watchlist add button", "AAPL" in page.locator("#watchlist").inner_text())
            page.locator("#t-symbol").fill("AAPL"); page.locator("#t-qty").fill("1")
            page.locator("#t-buy").click(); page.wait_for_timeout(250)
            record("Paper buy button", "AAPL" in page.locator("#paper-list").inner_text())
            page.locator("#t-sell").click(); page.wait_for_timeout(250)
            record("Paper sell button", "No simulated trades" in page.locator("#paper-list").inner_text())
            page.locator("#bt-symbol").fill("AAPL"); page.locator("#bt-run").click(); page.wait_for_timeout(200)
            record("Backtest button", "8.2%" in page.locator("#backtest-result").inner_text())
            page.locator("#sector-run").click(); page.wait_for_timeout(200)
            record("Sector analysis button", "Technology" in page.locator("#sector-result").inner_text())
            page.locator("#level-symbol").fill("AAPL"); page.locator("#level-run").click(); page.wait_for_timeout(200)
            record("Support/resistance button", "95" in page.locator("#level-result").inner_text())
            page.locator("#fin-symbol").fill("AAPL"); page.locator("#fin-run").click(); page.wait_for_timeout(200)
            record("Financial review button", "Profit margin" in page.locator("#fin-result").inner_text())
            page.locator("#digest-symbol").fill("AAPL"); page.locator("#digest-run").click(); page.wait_for_timeout(200)
            record("News digest button", "Fixture headline" in page.locator("#digest-result").inner_text())
            page.locator("#risk-run").click(); page.wait_for_timeout(200)
            record("Risk review button", "AAPL" in page.locator("#risk-result").inner_text())
            page.locator("#agent-question").fill("Explain RSI in one sentence")
            page.locator("#agent-send").click(); page.wait_for_timeout(300)
            record("AI chat button and response rendering", "RSI measures" in page.locator("#agent-chat").inner_text())
            page.locator("#auth-email").fill("smoke@example.test"); page.locator("#auth-password").fill("TestPassword123!")
            page.locator("#auth-signup").click(); page.wait_for_timeout(400)
            record("Account signup UI flow and cloud workspace upsert", "account created and synced" in page.locator("#auth-message").inner_text().lower() and cloud["writes"] > 0)
            page.locator("#auth-signout").click(); page.wait_for_timeout(150)
            record("Account sign-out UI flow", "Not signed in" in page.locator("#auth-state").inner_text())
            page.locator("#auth-email").fill("smoke@example.test"); page.locator("#auth-password").fill("TestPassword123!")
            page.locator("#auth-signin").click(); page.wait_for_timeout(350)
            record("Account sign-in UI flow", "Signed in" in page.locator("#auth-state").inner_text())
            record("Portfolio/watchlist/paper cloud payload", isinstance(cloud["data"], dict) and all(k in cloud["data"] for k in ("portfolio","watch","paper")))
            page.locator("[data-pdel]").click(); page.wait_for_timeout(150)
            record("Portfolio remove button", "No holdings yet" in page.locator("#portfolio-list").inner_text())
            page.locator("[data-wdel]").click(); page.wait_for_timeout(150)
            record("Watchlist remove button", "No watchlist items" in page.locator("#watchlist").inner_text())
            record("No browser JavaScript errors", len(errors) == 0, "; ".join(errors[:4]))
        except Exception as exc:
            record("Browser interaction suite completed", False, type(exc).__name__ + ": " + str(exc)[:300])
        finally:
            browser.close()

if __name__ == "__main__":
    run_live_api_tests()
    run_browser_ui_tests()
    print("\n=== SUMMARY ===", flush=True)
    print("Passed: %d / %d" % (sum(1 for _, ok, _ in checks if ok), len(checks)), flush=True)
    if failures:
        print("Failures: " + ", ".join(failures), flush=True)
        sys.exit(1)
    print("All configured smoke checks passed.", flush=True)
