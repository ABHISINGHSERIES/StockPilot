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
    // The backend now makes one bounded provider request instead of many
    // sequential batches. Fail visibly rather than leaving the screen spinning.
    const timer = setTimeout(() => controller.abort(), 30000);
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
    $("provider").textContent = data.stale ? "Yahoo Finance · cached snapshot" : "Yahoo Finance · daily candles";
    $("count-label").textContent = rows.length + " results";
    renderRows();
    showDetail(rows[0]);
    setStatus(data.stale
      ? (data.warning || "Showing a cached snapshot. Check the update time before using it.")
      : data.partial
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

  // Load each panel independently: a Yahoo Finance failure in one panel must not
  // hide a successful chart or another available research section.
  const results = await Promise.allSettled([
    api("/api/chart?symbol="+encodeURIComponent(symbol)+"&interval="+chartInterval),
    api("/api/fundamentals?symbol="+encodeURIComponent(symbol)),
    api("/api/news?symbol="+encodeURIComponent(symbol))
  ]);

  const [chartResult, fundamentalsResult, newsResult] = results;
  if (chartResult.status === "fulfilled") {
    const chart = chartResult.value;
    drawChart(chart.points || []);
    $("chart-note").textContent = chart.data_note || "Latest available chart data.";
  } else {
    $("chart-note").textContent = "Chart unavailable: " + chartResult.reason.message;
  }

  if (fundamentalsResult.status === "fulfilled") {
    const data = fundamentalsResult.value;
    const f = data.fundamentals || {};
    const money = v => v == null ? "N/A" : Number(v).toLocaleString(undefined,{maximumFractionDigits:2});
    $("fundamentals").innerHTML = Object.entries({
      Company:f.company || "N/A", Sector:f.sector || "N/A", Industry:f.industry || "N/A",
      "Market cap":money(f.market_cap), "P/E (TTM)":money(f.pe_trailing),
      "Forward P/E":money(f.pe_forward), EPS:money(f.eps), Revenue:money(f.revenue),
      "Revenue growth":f.revenue_growth==null?"N/A":(f.revenue_growth*100).toFixed(1)+"%",
      "Profit margin":f.profit_margin==null?"N/A":(f.profit_margin*100).toFixed(1)+"%",
      "Debt / equity":money(f.debt_to_equity),
      "Return on equity":f.return_on_equity==null?"N/A":(f.return_on_equity*100).toFixed(1)+"%"
    }).map(([k,v])=>'<div><span>'+safe(k)+'</span><b>'+safe(v)+'</b></div>').join("")
      + '<small>'+safe(data.data_note || (data.available ? "Provider metrics." : "Fundamental metrics are temporarily unavailable."))+'</small>';
  } else {
    $("fundamentals").textContent = "Fundamentals unavailable: " + fundamentalsResult.reason.message;
  }

  if (newsResult.status === "fulfilled") {
    const data = newsResult.value;
    const headlines = data.news || [];
    $("news").innerHTML = headlines.length ? headlines.map(n => {
      const url = typeof n.url === "string" && /^https?:\/\//i.test(n.url) ? n.url : "";
      return '<article><b>'+safe(n.title || "Untitled headline")+'</b><small>'
        +safe(n.publisher || "News source")+' · '+safe(n.sentiment || "Unclassified")
        +'</small>'+(url?'<a href="'+safe(url)+'" target="_blank" rel="noopener">Read story ↗</a>':'')+'</article>';
    }).join("") : safe(data.sentiment_note || "No headlines are currently available from the provider.");
  } else {
    $("news").textContent = "News unavailable: " + newsResult.reason.message;
  }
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

const STORE = {portfolio:"sp_portfolio_v1",watch:"sp_watch_v1",paper:"sp_paper_v1"};
const readStore=(k,d)=>{try{return JSON.parse(localStorage.getItem(k))||d}catch{return d}};
const writeStore=(k,v)=>{localStorage.setItem(k,JSON.stringify(v));saveCloudWorkspace();};
let portfolio=readStore(STORE.portfolio,[]), watch=readStore(STORE.watch,[]), paper=readStore(STORE.paper,{cash:100000,positions:[],trades:[]});
const safe=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function currentPrice(symbol){const q=await api("/api/quote?symbol="+encodeURIComponent(symbol));return q.price}
function renderTools(){
 updatePortfolioPL();
 $("portfolio-list").innerHTML=portfolio.length?portfolio.map((p,i)=>'<div><span>'+safe(p.symbol)+' · '+p.qty+' shares · cost '+fmt(p.cost)+'</span><button data-pdel="'+i+'">Remove</button></div>').join(""):"No holdings yet.";
 $("portfolio-total").textContent="Cost basis: "+fmt(portfolio.reduce((a,p)=>a+p.qty*p.cost,0));
 $("watchlist").innerHTML=watch.length?watch.map((w,i)=>'<div><span>'+safe(w.symbol)+' · alert '+(w.target?fmt(w.target):"none")+'</span><button data-wdel="'+i+'">Remove</button></div>').join(""):"No watchlist items.";
 $("paper-list").innerHTML=paper.positions.length?paper.positions.map(p=>'<div>'+safe(p.symbol)+' · '+p.qty+' units · entry '+fmt(p.price)+'</div>').join(""):"No simulated trades.";
 $("paper-cash").textContent="Virtual cash: ₹"+fmt(paper.cash);
 document.querySelectorAll("[data-pdel]").forEach(b=>b.onclick=()=>{portfolio.splice(+b.dataset.pdel,1);writeStore(STORE.portfolio,portfolio);renderTools()});
 document.querySelectorAll("[data-wdel]").forEach(b=>b.onclick=()=>{watch.splice(+b.dataset.wdel,1);writeStore(STORE.watch,watch);renderTools()});
}
$("p-add").onclick=()=>{const symbol=$("p-symbol").value.trim().toUpperCase(),qty=Number($("p-qty").value),cost=Number($("p-cost").value);if(symbol&&qty>0&&cost>0){portfolio.push({symbol,qty,cost});writeStore(STORE.portfolio,portfolio);renderTools()}};
$("w-add").onclick=()=>{const symbol=$("w-symbol").value.trim().toUpperCase(),target=Number($("w-target").value)||null;if(symbol&&!watch.some(x=>x.symbol===symbol)){watch.push({symbol,target});writeStore(STORE.watch,watch);renderTools()}};
async function paperTrade(side){const symbol=$("t-symbol").value.trim().toUpperCase(),qty=Number($("t-qty").value);if(!symbol||qty<=0)return;try{const price=await currentPrice(symbol),pos=paper.positions.find(p=>p.symbol===symbol);if(side==="buy"){if(price*qty>paper.cash)throw Error("Not enough virtual cash.");paper.cash-=price*qty;if(pos){pos.price=(pos.price*pos.qty+price*qty)/(pos.qty+qty);pos.qty+=qty}else paper.positions.push({symbol,qty,price})}else{if(!pos||pos.qty<qty)throw Error("Not enough virtual shares.");paper.cash+=price*qty;pos.qty-=qty;if(!pos.qty)paper.positions=paper.positions.filter(p=>p!==pos)}paper.trades.unshift({symbol,side,qty,price,date:new Date().toISOString()});writeStore(STORE.paper,paper);renderTools()}catch(e){$("paper-list").textContent=e.message}}
$("t-buy").onclick=()=>paperTrade("buy");$("t-sell").onclick=()=>paperTrade("sell");
$("bt-run").onclick=async()=>{const el=$("backtest-result");el.textContent="Running…";try{const d=await api("/api/backtest?symbol="+encodeURIComponent($("bt-symbol").value.trim()));el.textContent="SMA20/SMA50 crossover · total return "+d.strategy_return_pct+"% · buy-and-hold "+d.buy_hold_return_pct+"% · trades "+d.trades+" · max drawdown "+d.max_drawdown_pct+"%. "+d.note}catch(e){el.textContent=e.message}};
$("sector-run").onclick=async()=>{const el=$("sector-result");el.textContent="Analysing…";try{const d=await api("/api/sectors?market="+market+"&exchange="+$("exchange").value);el.innerHTML=d.sectors.map(s=>'<div>'+safe(s.sector)+' · avg 1M '+s.average_1m_pct+'% · '+s.stocks+' stocks</div>').join("")||"Sector data unavailable."}catch(e){el.textContent=e.message}};
$("level-run").onclick=async()=>{const el=$("level-result");el.textContent="Loading…";try{const d=await api("/api/levels?symbol="+encodeURIComponent($("level-symbol").value.trim()));el.innerHTML="Support: "+d.support.map(fmt).join(", ")+"<br>Resistance: "+d.resistance.map(fmt).join(", ")}catch(e){el.textContent=e.message}};
$("fin-run").onclick=async()=>{const el=$("fin-result");el.textContent="Reviewing…";try{const d=await api("/api/financial-review?symbol="+encodeURIComponent($("fin-symbol").value.trim()));el.innerHTML=d.findings.map(s=>'<div>'+safe(s)+'</div>').join("")}catch(e){el.textContent=e.message}};
$("digest-run").onclick=async()=>{const el=$("digest-result");el.textContent="Summarising…";try{const d=await api("/api/news?symbol="+encodeURIComponent($("digest-symbol").value.trim()));el.innerHTML=d.news.slice(0,8).map(n=>'<article><b>'+safe(n.title)+'</b><small>'+safe(n.publisher)+' · '+safe(n.sentiment)+'</small></article>').join("")||"No headlines available."}catch(e){el.textContent=e.message}};
async function checkAlerts(){for(const w of watch){if(!w.target)continue;try{const p=await currentPrice(w.symbol);if((p>=w.target)&&!w.alerted){w.alerted=true;if("Notification"in window&&Notification.permission==="granted")new Notification("StockPilot alert",{body:w.symbol+" reached "+p});else alert(w.symbol+" reached alert price "+w.target)}if(p<w.target)w.alerted=false}catch{}}writeStore(STORE.watch,watch)}
if("Notification"in window&&Notification.permission==="default")Notification.requestPermission().catch(()=>{});
setInterval(checkAlerts,60000);renderTools();


const SUPABASE_URL="https://uypffretwxridxqjhodg.supabase.co";
const SUPABASE_KEY="sb_publishable_0yFdi9BSH135I4OWD0h79w_uCPD-Bxy";
let authSession=readStore("sp_session_v1",null);
async function saveCloudWorkspace(){
 if(!authSession?.access_token||!authSession?.user?.id)return;
 try{
  const response=await fetch(SUPABASE_URL+"/rest/v1/stockpilot_workspace?on_conflict=user_id",{method:"POST",headers:{apikey:SUPABASE_KEY,Authorization:"Bearer "+authSession.access_token,"Content-Type":"application/json",Prefer:"resolution=merge-duplicates,return=minimal"},body:JSON.stringify({user_id:authSession.user.id,data:{portfolio,watch,paper},updated_at:new Date().toISOString()})});
  if(!response.ok)throw Error(await response.text());
  $("storage-mode").textContent="Cloud sync enabled";
 }catch(e){$("auth-message").textContent="Cloud sync error: "+e.message;}
}
async function loadCloudWorkspace(){
 const response=await fetch(SUPABASE_URL+"/rest/v1/stockpilot_workspace?user_id=eq."+encodeURIComponent(authSession.user.id)+"&select=data",{headers:{apikey:SUPABASE_KEY,Authorization:"Bearer "+authSession.access_token}});
 if(!response.ok)throw Error("Could not load cloud workspace");
 const data=await response.json();
 if(data.length&&data[0].data){portfolio=data[0].data.portfolio||[];watch=data[0].data.watch||[];paper=data[0].data.paper||{cash:100000,positions:[],trades:[]};}
 else await saveCloudWorkspace();
 localStorage.setItem(STORE.portfolio,JSON.stringify(portfolio));localStorage.setItem(STORE.watch,JSON.stringify(watch));localStorage.setItem(STORE.paper,JSON.stringify(paper));renderTools();
}
function updateAuthUI(){const yes=!!authSession?.access_token;$("auth-state").textContent=yes?"Signed in · cloud sync":"Not signed in";$("storage-mode").textContent=yes?"Cloud sync enabled":"Saved in this browser";$("auth-signin").hidden=yes;$("auth-signup").hidden=yes;$("auth-signout").hidden=!yes;}
async function authPost(path,body){const r=await fetch(SUPABASE_URL+path,{method:"POST",headers:{"Content-Type":"application/json",apikey:SUPABASE_KEY},body:JSON.stringify(body)});const d=await r.json().catch(()=>({}));if(!r.ok)throw Error(d.msg||d.message||d.error_description||"Authentication failed");return d;}
async function signIn(){try{authSession=await authPost("/auth/v1/token?grant_type=password",{email:$("auth-email").value.trim(),password:$("auth-password").value});localStorage.setItem("sp_session_v1",JSON.stringify(authSession));updateAuthUI();await loadCloudWorkspace();$("auth-message").textContent="Signed in. Cloud workspace is active.";}catch(e){$("auth-message").textContent=e.message;}}
async function signUp(){try{const d=await authPost("/auth/v1/signup",{email:$("auth-email").value.trim(),password:$("auth-password").value});if(d.access_token){authSession=d;localStorage.setItem("sp_session_v1",JSON.stringify(d));updateAuthUI();await loadCloudWorkspace();}$("auth-message").textContent=d.access_token?"Account created and synced.":"Account created. Confirm your email, then sign in.";}catch(e){$("auth-message").textContent=e.message;}}
async function signOut(){try{await fetch(SUPABASE_URL+"/auth/v1/logout",{method:"POST",headers:{apikey:SUPABASE_KEY,Authorization:"Bearer "+authSession.access_token}});}catch{}authSession=null;localStorage.removeItem("sp_session_v1");updateAuthUI();$("auth-message").textContent="Signed out.";}
async function restoreAuth(){if(!authSession?.access_token){updateAuthUI();return;}try{const r=await fetch(SUPABASE_URL+"/auth/v1/user",{headers:{apikey:SUPABASE_KEY,Authorization:"Bearer "+authSession.access_token}});if(!r.ok)throw Error();authSession.user=await r.json();localStorage.setItem("sp_session_v1",JSON.stringify(authSession));updateAuthUI();await loadCloudWorkspace();}catch{authSession=null;localStorage.removeItem("sp_session_v1");updateAuthUI();}}
async function updatePortfolioPL(){
 const el=$("portfolio-pl");if(!el||!portfolio.length)return;
 const values=await Promise.all(portfolio.map(async p=>{try{return {p,price:await currentPrice(p.symbol)}}catch{return {p,price:null}}}));
 let total=0,cost=0,valid=0;
 const lines=values.map(({p,price})=>{cost+=p.qty*p.cost;if(price===null)return "<div>"+safe(p.symbol)+" · quote unavailable</div>";valid++;const value=price*p.qty,pl=value-p.qty*p.cost;total+=value;return "<div>"+safe(p.symbol)+" · price "+fmt(price)+" · value "+fmt(value)+" · P/L "+(pl>=0?"+":"")+fmt(pl)+"</div>";});
 el.innerHTML=lines.join("")+"<b>Market value: "+fmt(total)+" · Unrealised P/L: "+(total-cost>=0?"+":"")+fmt(total-cost)+"</b>"+(valid<portfolio.length?" · Some quotes unavailable":"");
}
$("auth-signin").addEventListener("click",signIn);$("auth-signup").addEventListener("click",signUp);$("auth-signout").addEventListener("click",signOut);
$("risk-run").addEventListener("click",async()=>{const el=$("risk-result");el.textContent="Calculating…";try{const d=await api("/api/risk-review?market="+market+"&exchange="+$("exchange").value);el.innerHTML=d.items.map(x=>"<div><b>"+safe(x.symbol)+"</b> · weight "+x.weight_pct+"% · 1M "+x.return_1m_pct+"% · volatility "+x.volatility_pct+"% · risk score "+x.risk_score+"</div>").join("")+"<small>"+safe(d.note)+"</small>";}catch(e){el.textContent=e.message;}});

const agentHistory=[];
async function checkAgentStatus(){
 try{
  const d=await api("/api/agent/status");
  $("agent-status").textContent=d.configured?"AI model connected · "+d.model:"AI model needs configuration";
  $("agent-status").className=d.configured?"positive":"muted";
  if(!d.configured) appendAgentMessage("assistant","The chat interface is ready, but the AI model is not activated yet. Add GEMINI_API_KEY in Render → Environment, then redeploy. Market-data-only features continue to work independently.");
 }catch(e){$("agent-status").textContent="Agent status unavailable";}
}
function appendAgentMessage(role,content){
 const box=$("agent-chat"),node=document.createElement("div");
 node.className="agent-message "+role;
 const label=document.createElement("b");label.textContent=role==="assistant"?"StockPilot AI":"You";
 const body=document.createElement("p");body.textContent=content;
 node.append(label,body);box.appendChild(node);box.scrollTop=box.scrollHeight;
}
async function askAgent(){
 const question=$("agent-question").value.trim();if(question.length<2)return;
 const btn=$("agent-send");btn.disabled=true;btn.textContent="Analysing…";
 appendAgentMessage("user",question);
 $("agent-question").value="";
 const symbol=$("agent-symbol").value.trim().toUpperCase();
 try{
  const response=await fetch(API_BASE+"/api/agent/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({message:question,symbol:symbol||null,market:$("agent-market").value,history:agentHistory.slice(-10)})});
  const data=await response.json().catch(()=>({}));
  if(!response.ok)throw Error(data.detail||"AI agent request failed.");
  appendAgentMessage("assistant",data.answer);
  agentHistory.push({role:"user",content:question},{role:"assistant",content:data.answer});
 }catch(e){appendAgentMessage("assistant",e.message);}
 finally{btn.disabled=false;btn.textContent="Ask AI Agent";}
}
$("agent-send").addEventListener("click",askAgent);
$("agent-question").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();askAgent();}});
checkAgentStatus();
restoreAuth();

