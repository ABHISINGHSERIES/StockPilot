let market = "india";
let rows = [];
const API_BASE = "https://stockpilot-ai-2pwy.onrender.com";
let selectedSymbol = "";
let chartInterval = "5m";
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
  $("detail-sub").textContent = (s.research_action || s.signal) + " · Last available daily close " + fmt(s.price);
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

async function api(path) {
  const response = await fetch(API_BASE + path, {cache:"no-store"});
  const data = await response.json().catch(()=>({}));
  if (!response.ok) throw new Error(data.detail || "Request failed");
  return data;
}
async function searchStock() {
  const q = $("stock-query").value.trim();
  if (!q) return;
  $("search-btn").disabled = true;
  $("search-results").textContent = "Searching…";
  try {
    const data = await api("/api/search?q=" + encodeURIComponent(q) + "&market=" + market + "&exchange=" + $("exchange").value);
    if (!data.results.length) { $("search-results").textContent = "No matching ticker found. Try a ticker symbol."; return; }
    $("search-results").innerHTML = data.results.map(x => '<button class="result-chip" data-symbol="' + x.symbol + '">' + x.name + ' · ' + x.symbol + '</button>').join("");
    document.querySelectorAll(".result-chip").forEach(b=>b.addEventListener("click",()=>loadResearch(b.dataset.symbol)));
    if (data.results.length === 1) loadResearch(data.results[0].symbol);
  } catch(e) { $("search-results").textContent = e.message; }
  finally { $("search-btn").disabled = false; }
}
async function loadResearch(symbol) {
  selectedSymbol = symbol;
  $("research-title").textContent = symbol + " research";
  $("chart-note").textContent = "Loading " + chartInterval + " candles…";
  $("fundamentals").textContent = "Loading fundamentals…";
  $("news").textContent = "Loading news…";
  try {
    const [chart, fundamentals, news] = await Promise.all([
      api("/api/chart?symbol="+encodeURIComponent(symbol)+"&interval="+chartInterval),
      api("/api/fundamentals?symbol="+encodeURIComponent(symbol)),
      api("/api/news?symbol="+encodeURIComponent(symbol))
    ]);
    drawChart(chart.points);
    $("chart-note").textContent = chart.data_note;
    const f=fundamentals.fundamentals;
    const money=v=>v==null?"N/A":Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
    $("fundamentals").innerHTML = Object.entries({
      Sector:f.sector, Industry:f.industry, "Market cap":money(f.market_cap), "P/E (TTM)":money(f.pe_trailing),
      "Forward P/E":money(f.pe_forward), EPS:money(f.eps), Revenue:money(f.revenue),
      "Revenue growth":f.revenue_growth==null?"N/A":(f.revenue_growth*100).toFixed(1)+"%",
      "Profit margin":f.profit_margin==null?"N/A":(f.profit_margin*100).toFixed(1)+"%",
      "Debt / equity":money(f.debt_to_equity), "Return on equity":f.return_on_equity==null?"N/A":(f.return_on_equity*100).toFixed(1)+"%"
    }).map(([k,v])=>'<div><span>'+k+'</span><b>'+v+'</b></div>').join("") + '<small>'+fundamentals.data_note+'</small>';
    $("news").innerHTML = news.news.length ? news.news.map(n=>'<article><b>'+n.title+'</b><small>'+n.publisher+' · '+n.sentiment+'</small>'+(n.url?'<a href="'+n.url+'" target="_blank" rel="noopener">Read story ↗</a>':'')+'</article>').join("") : "No headlines returned.";
  } catch(e) { $("chart-note").textContent=e.message; $("fundamentals").textContent=e.message; $("news").textContent=e.message; }
}
function drawChart(points) {
  const c=$("price-chart"), ctx=c.getContext("2d"), w=c.clientWidth||600, h=180, dpr=window.devicePixelRatio||1;
  c.width=w*dpr; c.height=h*dpr; ctx.scale(dpr,dpr); ctx.clearRect(0,0,w,h);
  if(!points.length){ctx.fillText("No intraday candles returned",12,25);return;}
  const vals=points.map(p=>p.close), min=Math.min(...vals), max=Math.max(...vals), span=max-min||1;
  ctx.strokeStyle="#61e0d0";ctx.lineWidth=2;ctx.beginPath();
  vals.forEach((v,i)=>{const x=10+i*(w-20)/Math.max(1,vals.length-1),y=h-12-(v-min)/span*(h-28);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();
  ctx.fillStyle="#8fa0b8";ctx.font="11px sans-serif";ctx.fillText("High "+max.toFixed(2),10,13);ctx.fillText("Low "+min.toFixed(2),10,h-2);
}
$("search-btn").addEventListener("click",searchStock);
$("stock-query").addEventListener("keydown",e=>{if(e.key==="Enter")searchStock();});
document.querySelectorAll(".chart-tab").forEach(b=>b.addEventListener("click",()=>{chartInterval=b.dataset.interval;document.querySelectorAll(".chart-tab").forEach(x=>x.classList.toggle("active",x===b));if(selectedSymbol)loadResearch(selectedSymbol);}));
setInterval(()=>{if(document.visibilityState==="visible")loadMarket(true);},5*60*1000);
