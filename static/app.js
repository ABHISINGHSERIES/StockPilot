let market = "india";
let rows = [];

const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString(undefined, {maximumFractionDigits: 2});
const pct = (n) => (n > 0 ? "+" : "") + Number(n).toFixed(2) + "%";

function setStatus(message, error = false) {
  $("status").textContent = message;
  $("status").className = "status" + (error ? " error" : "");
}

async function loadMarket() {
  $("refresh").disabled = true;
  setStatus("Scanning symbols and calculating indicators…");
  $("stocks").innerHTML = "";
  try {
    const exchange = $("exchange").value;
    const url = "/api/scan?market=" + market + "&exchange=" + exchange;
    const response = await fetch(url);
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || "Market data is temporarily unavailable.");
    }
    const data = await response.json();
    rows = data.results || [];
    $("scanned").textContent = data.scanned;
    $("best").textContent = rows.length ? rows[0].score + "/100" : "—";
    $("updated").textContent = new Date(data.updated_at).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"});
    $("provider").textContent = "Yahoo Finance · may be delayed";
    $("count-label").textContent = rows.length + " results";
    if (!rows.length) {
      setStatus("No usable price history was returned. Try again later.", true);
    } else {
      setStatus(data.unavailable ? data.unavailable + " symbols did not return enough data." : "All available symbols scanned.");
      renderRows();
      showDetail(rows[0]);
    }
  } catch (error) {
    setStatus(error.message + " Please retry in a moment.", true);
    $("scanned").textContent = "—";
    $("best").textContent = "—";
    $("updated").textContent = "—";
  } finally {
    $("refresh").disabled = false;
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
      '<td>' + s.rsi14.toFixed(1) + '</td>' +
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
  $("detail-sub").textContent = s.signal + " · Last price " + fmt(s.price);
  $("detail-score").textContent = s.score;
  $("score-ring").style.setProperty("--score", s.score * 3.6 + "deg");
  $("d-sma20").textContent = fmt(s.sma20);
  $("d-sma50").textContent = fmt(s.sma50);
  $("d-macd").textContent = s.macd_bullish ? "Positive" : "Negative";
  $("d-volume").textContent = s.volume_ratio.toFixed(2) + "×";
  $("d-vol").textContent = s.volatility_annualized_pct.toFixed(1) + "%";
  $("reasons").innerHTML = s.reasons.length ? s.reasons.map(x => "<li>" + x + "</li>").join("") : "<li>No strong positive signal.</li>";
  $("risks").innerHTML = s.risks.length ? s.risks.map(x => "<li>" + x + "</li>").join("") : "<li>No major technical flags from these checks.</li>";
}

document.querySelectorAll(".tab").forEach(button => {
  button.addEventListener("click", () => {
    market = button.dataset.market;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b === button));
    $("exchange").style.display = market === "india" ? "" : "none";
    loadMarket();
  });
});
$("refresh").addEventListener("click", loadMarket);
$("exchange").addEventListener("change", loadMarket);
loadMarket();
