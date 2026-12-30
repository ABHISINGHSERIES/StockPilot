# StockPilot AI

A responsive educational stock research dashboard for selected NSE, BSE and US-listed symbols.

## Features
- Daily price-history scan for a curated list of Indian and US stocks.
- Technical indicators: RSI(14), SMA(20), SMA(50), MACD direction, 1-month momentum, volume ratio and recent annualized volatility.
- Transparent 0–100 technical research score with positive signals and risk flags.
- Mobile-friendly dashboard and manual refresh.
- No API key required for the initial prototype.

## Data and limitations
Prices and history are retrieved from Yahoo Finance through the unofficial yfinance Python package. Data may be delayed, incomplete, rate-limited or unavailable. This is not an exchange-grade real-time feed. The initial universe is a curated sample, not every NSE/BSE/NASDAQ/NYSE listing. The score is a simple technical screen, not a valuation model, prediction or personalized recommendation. Verify all information with your broker and official company filings before making decisions.

## Run locally
Requires Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Open http://127.0.0.1:8000.

## Deploy on Render free tier
1. Sign in to Render and choose **New → Blueprint**.
2. Connect this GitHub repository: `ABHISINGHSERIES/StockPilot`.
3. Render reads `render.yaml` and creates the web service.
4. Wait for the build to finish, then open the Render URL.

The free service may sleep when idle and take time to wake up. Free hosting and data-provider limits can change. No paid data feed or API key is configured.

## API
- `GET /api/health` — health check.
- `GET /api/scan?market=india&exchange=NSE` — Indian NSE scan.
- `GET /api/scan?market=india&exchange=BSE` — Indian BSE scan.
- `GET /api/scan?market=us` — US scan.
- `GET /api/universe` — current symbol universe.

Scans are cached in process for 15 minutes to reduce provider requests.
