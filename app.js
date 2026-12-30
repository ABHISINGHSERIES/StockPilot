let market = "india";
let rows = [];
const API_BASE = "https://stockpilot-ai-2pwy.onrender.com";
const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString(undefined, {maximumFractionDigits: 2});
const pct = (n) => (n > 0 ? "+" : "") + Number(n).toFixed(2) + "%";

function setStatus(message, error = false) {
  $("status").textContent = message;
  $("status").className = "status" + (error ? " error" : "");
}

async function loadMarket(force = false) {
  $("refresh").disabled = true;
  $("refresh").textContent = "Scanning…";
  setStatus("Loading daily price history. The first scan can take up to a minute…");
  try {
    const exchange = $("exchange").value;
    const url = API_BASE + "/api/scan?market=" + market + "&exchange=" + exchange + (force ? "&refresh=true" : "");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 120000);
    let response;
    try {
      response = await fetch(url, {signal: controller.signal, cache: "no-store"});
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || "Market data is temporarily unavailable (HTTP " + response.status + ").");
    }
    const data = await response.json();
    rows = data.results || [];
    $("scanned").textContent = data.scanned;
    $("best").textContent = rows.length ? rows[0].score + "/100" : "—";
    $("updated").textContent = new Date(data.updated_at).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"});
    $("provider").textContent = "Yahoo Finance · daily candles";
    $("count-label").textContent = rows.length + " results";
    renderRows();
    showDetail(rows[0]);
    setStatus(data.partial
      ? "Partial scan: " + data.scanned + " of " + (data.scanned + data.unavailable) + " symbols returned usable data."
      : "Scan complete. " + data.scanned + " symbols analysed.");
  } catch (error) {
    const message = error.name === "AbortError"
      ? "The scan took too long. Try again; the free data provider may be slow."
      : error.message;
    setStatus(message, true);
    if (!rows.length) {
      $("scanned").textContent = "—";
      $("best").textContent = "—";
      $("updated").textContent = "—";
      $("stocks").innerHTML = '<tr><td colspan="7" class="empty">No market data loaded. Use Scan market to retry.</td></tr>';
    }
  } finally {
    $("refresh").disabled = false;
    $("refresh").textContent = "↻ Scan market";
  }
}

function renderRows() {
  $("stocks").innerHTML = rows.map((s, i) => {
    const cls = s.change_1d_pct >= 0 ? "positive" : "negative";
    const scoreClass = s.score >= 70 ? "high" : s.score >= 50 ? "mid" : "low";
    return '<tr data-index="' + i + '">' +
      '<td><b>' + s.symbol.replace(".NS","").replace(".BO","") + '</b><small>' + (s.symbol.endsWith(".NS") ? "NSE" : s.symbol.endsWith(".BO") ? "BSE" : "US") + '</small></td>' +
      '<td class="number">' + fmt(s.price) + '</td>' +
      '<td class="' + cls + '">' + pct(s.change_1d_pct) + '</td>' +
      '<td class="' + (s.change_1m_pct >= 0 ? "positive" : "negative") + '">' + pct(s.change_1m_pct) + '</td>' +
      '<td>' + Number(s.rsi14).toFixed(1) + '</td>' +
      '<td><span class="score-pill ' + scoreClass + '">' + s.score + '</span></td>' +
      '<td><button class="view-btn" aria-label="View ' + s.symbol + '">Details ↗</button></td></tr>';
  }).join("");
  document.querySelectorAll("#stocks tr").forEach(row => {
    row.addEventListener("click", () => showDetail(rows[Number(row.dataset.index)]));
  });
}

function showDetail(s) {
  if (!s) return;
  $("detail-title").textContent = s.symbol;
  $("detail-sub").textContent = s.signal + " · Last available daily close " + fmt(s.price);
  $("detail-score").textContent = s.score;
  $("score-ring").style.setProperty("--score", s.score * 3.6 + "deg");
  $("d-sma20").textContent = fmt(s.sma20);
  $("d-sma50").textContent = fmt(s.sma50);
  $("d-macd").textContent = s.macd_bullish ? "Positive" : "Negative";
  $("d-volume").textContent = Number(s.volume_ratio).toFixed(2) + "×";
  $("d-vol").textContent = Number(s.volatility_annualized_pct).toFixed(1) + "%";
  $("reasons").innerHTML = s.reasons.length ? s.reasons.map(x => "<li>" + x + "</li>").join("") : "<li>No strong positive signal.</li>";
  $("risks").innerHTML = s.risks.length ? s.risks.map(x => "<li>" + x + "</li>").join("") : "<li>No major technical flags from these checks.</li>";
}

document.querySelectorAll(".tab").forEach(button => {
  button.addEventListener("click", () => {
    market = button.dataset.market;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b === button));
    $("exchange").style.display = market === "india" ? "" : "none";
    rows = [];
    loadMarket();
  });
});
$("refresh").addEventListener("click", () => loadMarket(true));
$("exchange").addEventListener("change", () => { rows = []; loadMarket(); });
loadMarket();
