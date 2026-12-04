"use strict";

const BEIJING = "Asia/Shanghai";
const EASTERN = "America/New_York";
const SNAPSHOT = "data/snapshot.json";
const FORMATTERS = Object.fromEntries([BEIJING, EASTERN].map(zone => [zone,
  new Intl.DateTimeFormat("sv-SE", {
    timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }),
]));

const SECTIONS = {
  metals: ["xau", "xag", "au9999", "ag9999"],
  fed: ["rate", "fomc"],
  macro: ["nfp", "nfp_next", "cpi", "cpi_next"],
};
const SPEC = {
  xau: ["国际现货黄金", "XAU/USD", "美元 / 金衡盎司", "https://api.gold-api.com/price/XAU", "Gold API"],
  xag: ["国际现货白银", "XAG/USD", "美元 / 金衡盎司", "https://api.gold-api.com/price/XAG", "Gold API"],
  au9999: ["中国现货黄金", "SGE · 上海金基准价查询", "人民币 / 克", "https://www.sge.com.cn/sjzx/jzj", "上金所官方查询"],
  ag9999: ["中国现货白银", "SGE · 上海银基准价查询", "人民币 / 千克", "https://www.sge.com.cn/sjzx/shyjzj", "上金所官方查询"],
  rate: ["联邦基金目标利率", "FED FUNDS TARGET RANGE", "%", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARL,DFEDTARU", "FRED"],
  fomc: ["下次 FOMC 议息会议", "FOMC MEETING", "", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "美联储"],
  nfp: ["最新非农就业", "NFP · SEASONALLY ADJUSTED", "万人", "https://www.bls.gov/news.release/empsit.nr0.htm", "BLS"],
  nfp_next: ["下次非农公布", "EMPLOYMENT SITUATION", "", "https://www.bls.gov/schedule/news_release/empsit.htm", "BLS 公布日历"],
  cpi: ["最新消费者价格指数", "CPI-U · ALL ITEMS", "%", "https://www.bls.gov/news.release/cpi.nr0.htm", "BLS"],
  cpi_next: ["下次 CPI 公布", "CONSUMER PRICE INDEX", "", "https://www.bls.gov/schedule/news_release/cpi.htm", "BLS 公布日历"],
};
const STATUS = {
  delayed: "延迟行情", unlicensed: "来源受限", closed: "休市", stale: "可能过期", partial: "部分缺报",
  error: "更新异常", unavailable: "暂无数据", waiting: "等待更新", estimated: "时间预计", official: "官方发布",
};
const EXTERNAL = new Set([
  "www.federalreserve.gov", "fred.stlouisfed.org", "www.bls.gov", "www.sge.com.cn",
  "api.gold-api.com", "xaus.com", "standardbullion.com",
]);

const esc = (text) => String(text ?? "").replace(/[&<>"']/g,
  character => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character]));
const isNumber = (value) => typeof value === "number" && Number.isFinite(value);
const numeric = (value, places = 2) => isNumber(value)
  ? value.toLocaleString("en-US", { minimumFractionDigits: places, maximumFractionDigits: places })
  : "—";
const signed = (value, places = 1) => isNumber(value)
  ? `${value > 0 ? "+" : ""}${numeric(value, places)}` : "—";
const percent = (value) => isNumber(value) ? `${numeric(value, 1)}%` : "—";
const period = (value) => /^\d{4}-\d\d$/.test(value ?? "")
  ? `${value.slice(0, 4)} 年 ${Number(value.slice(5))} 月` : "—";

function stamp(value, timezone = BEIJING) {
  const date = new Date(value ?? NaN);
  return Number.isFinite(date.getTime()) ? FORMATTERS[timezone].format(date) : "—";
}

function sourceLink(url, name) {
  try {
    const address = new URL(url);
    if (address.protocol === "https:" && EXTERNAL.has(address.hostname)) {
      return `<a href="${esc(address.href)}" target="_blank" rel="noopener noreferrer">${esc(name)} ↗</a>`;
    }
  } catch {
    // A missing source link leaves the source attribution as plain text.
  }
  return `<span>${esc(name)}</span>`;
}

function metric(value, unit = "", style = "") {
  const missing = ["—", "缺报", "暂无有效报价"].includes(value);
  return `<div class="metric"><span class="figure ${missing ? "missing" : style}">${esc(value)}</span>`
    + (unit ? `<span class="unit">${esc(unit)}</span>` : "") + "</div>";
}

const footnote = (label, time) => `${label} ${stamp(time)}`;
const countdown = (when) => when
  ? `<strong data-countdown="${esc(when)}">—</strong>` : "—";

function metalCard(record, unit) {
  if (record.status === "unlicensed") {
    return {
      main: metric("暂无有效报价", unit),
      details: "<p>早盘及午盘基准价</p><p>免费展示授权待核实</p>",
      timing: "仅供官方查询",
    };
  }
  const { value, change, change_pct: changePct, note, source_updated_at: updated } = record;
  const polarity = change > 0 ? "rise" : change < 0 ? "fall" : "";
  const changeLine = isNumber(change) && isNumber(changePct)
    ? `<strong class="${polarity}">${signed(change, 2)} / ${signed(changePct, 2)}%</strong>`
    : "— / —";
  const sub = isNumber(record.previous_close)
    ? `前收 ${numeric(record.previous_close)} · ${record.close_date} UTC`
    : note || (record.status === "closed" ? "保留最近一次有效报价" : "暂无同源前收基准");
  const timeLabel = record.sample_minutes ? "报价采样" : "供应商更新";
  const check = record.fetched_at ? `<p>${footnote("系统最近核验", record.fetched_at)}</p>` : "";
  return {
    main: metric(isNumber(value) ? numeric(value) : "暂无有效报价", unit),
    details: `<p>当日涨跌 ${changeLine}</p><p>${esc(sub)}</p>` + check,
    timing: updated ? footnote(timeLabel, updated)
      : record.fetched_at ? `源更新时间未知 · ${footnote("系统获取", record.fetched_at)}`
        : "源更新时间未知",
  };
}

function rateCard(record) {
  const [low, high] = Array.isArray(record.value) ? record.value : [null, null];
  const [lowDelta, highDelta] = record.adjustment ?? [null, null];
  const delta = isNumber(lowDelta)
    ? (lowDelta === highDelta
      ? `${signed(lowDelta * 100, 0)} bp`
      : `下限 ${signed(lowDelta * 100, 0)} bp / 上限 ${signed(highDelta * 100, 0)} bp`) : "—";
  const previousRange = record.prior?.every(isNumber)
    ? ` · ${numeric(record.prior[0])}%–${numeric(record.prior[1])}% → ${numeric(low)}%–${numeric(high)}%` : "";
  const announced = record.announced_change;
  const pending = announced?.target?.every(isNumber)
    ? `<p>已公布目标 ${numeric(announced.target[0])}%–${numeric(announced.target[1])}% · 美东 ${esc(announced.effective_date)} 生效</p>`
    : "";
  return {
    main: metric(isNumber(low) && isNumber(high) ? `${numeric(low)} – ${numeric(high)}` : "—", "%"),
    details: `<p>最近调整 <strong>${esc(delta)}</strong>${esc(previousRange)}</p><p>美东生效日 ${esc(record.effective_date ?? "—")}</p>` + pending,
    timing: record.source_updated_at ? footnote("源更新", record.source_updated_at)
      : record.fetched_at ? `源更新时间未知 · ${footnote("系统获取", record.fetched_at)}` : "源更新时间未知",
  };
}

function meetingCard(record) {
  const when = record.scheduled_at;
  const range = record.value && record.end_date
    ? `${record.value} – ${record.end_date.slice(0, 4) === record.value.slice(0, 4) ? record.end_date.slice(5) : record.end_date}` : "—";
  return {
    main: metric(range, record.value ? "会议日期 · 美东" : "", "date"),
    details: `<p>${record.estimated ? "预计决议" : "利率决议"} ${stamp(when)} 北京 / ${stamp(when, EASTERN)} 美东</p>`
      + `<p>距离决议 ${countdown(when)}</p>`,
    timing: footnote("最近核验", record.fetched_at),
  };
}

function actualMacro(record, type) {
  const published = record.published_at;
  const received = record.source_updated_at || record.fetched_at;
  const timingLabel = record.source_updated_at ? "源更新" : "系统获取";
  const timing = received ? `${record.source_updated_at ? "" : "源更新时间未知 · "}${footnote(timingLabel, received)}` : "源更新时间未知";
  const dateLine = published
    ? `<p>公布 ${stamp(published)} 北京</p><p>公布 ${stamp(published, EASTERN)} 美东</p>`
    : "<p>官方公布时间待核验</p>";
  if (type === "nfp") {
    return {
      main: metric(signed(record.value), "万人"),
      details: `<p>${period(record.period)} · 上期${record.prior_revised ? "修订后" : ""} ${signed(record.prior)} 万</p>`
        + dateLine,
      timing,
    };
  }
  const missingReason = !isNumber(record.value) && record.period
    ? (record.period === "2026-10" ? "2025 年 10 月基期指数缺失" : record.note) : null;
  return {
    main: metric(record.period && !isNumber(record.value) ? "缺报" : numeric(record.value, 1), "% · 整体同比"),
    details: `<p>${period(record.period)} · 季调环比 ${percent(record.mom)}</p>`
      + `<p>上期同比 ${percent(record.prior)} · 环比 ${percent(record.prior_mom)}</p>`
      + (missingReason ? `<p>${esc(missingReason)}</p>` : "") + dateLine,
    timing,
  };
}

function upcomingMacro(record) {
  const when = record.scheduled_at;
  const waiting = when && Date.parse(when) <= Date.now();
  return {
    main: metric(when ? stamp(when).slice(0, 10) : "—", "", "date"),
    details: `<p>${record.period ? period(record.period) : "参考月待核验"} · 北京 ${stamp(when).slice(-5)}</p>`
      + `<p>美东 ${stamp(when, EASTERN)}</p>`
      + `<p>${waiting ? '<strong class="waiting">等待数据公布或更新</strong>' : "距离公布 " + countdown(when)}</p>`,
    timing: record.cached_bls_date ? footnote("BLS 缓存核验", record.bls_calendar_fetched_at)
      : footnote("最近核验", record.fetched_at),
  };
}

function card(id, record) {
  const [name, code, unit, fallbackUrl, fallbackName] = SPEC[id];
  let state = record.status || "unavailable";
  let content;
  if (SECTIONS.metals.includes(id)) content = metalCard(record, unit);
  else if (id === "rate") content = rateCard(record);
  else if (id === "fomc") content = meetingCard(record);
  else if (id.endsWith("_next")) content = upcomingMacro(record);
  else content = actualMacro(record, id);
  const waiting = id.endsWith("_next") && Date.parse(record.scheduled_at) <= Date.now();
  if (waiting && state !== "error") state = "waiting";
  if (id === "fomc" && record.estimated && state === "official") state = "estimated";
  if (id.endsWith("_next") && !record.scheduled_at && state === "official") state = "unavailable";
  if (state === "delayed" && Date.now() - Date.parse(record.source_updated_at) > 35 * 60_000) state = "stale";
  const notes = [record.source_updated_at ? footnote("源更新时间", record.source_updated_at) : "源更新时间未知",
    record.fetched_at ? footnote("系统成功获取", record.fetched_at) : "",
    record.checked_at ? footnote("系统最近检查", record.checked_at) : "",
    record.note ?? "", record.error ?? ""].filter(Boolean).join(" · ");
  return `<article class="card" data-id="${id}" aria-labelledby="title-${id}">
    <header class="card-heading">
      <div><h3 id="title-${id}">${esc(name)}</h3><span class="code">${esc(code)}</span></div>
      <span class="badge" data-state="${state}" title="${esc(notes)}">${STATUS[state] ?? STATUS.unavailable}</span>
    </header>
    ${content.main}<div class="detail">${content.details}</div>
    <footer class="card-foot" title="${esc(notes)}"><span>${esc(content.timing)}</span>
      ${record.status === "unlicensed" ? sourceLink(fallbackUrl, fallbackName)
        : record.cached_bls_date ? sourceLink(fallbackUrl, "BLS · 已核验日历")
        : sourceLink(record.source_url || fallbackUrl, record.source_name || fallbackName)}
    </footer>
  </article>`;
}

let snapshot = null;
let loading = false;
let fetchError = false;
let viewSignature;
const refresh = document.getElementById("refresh");

function syncStatus() {
  const terminal = document.getElementById("terminal-status");
  const records = Object.values(snapshot?.indicators ?? {});
  const lastRun = snapshot?.automation_finished_at ?? snapshot?.generated_at;
  const allowedMinutes = snapshot?.automation_finished_at ? 40 : 70;
  const expired = snapshot && Date.now() - Date.parse(lastRun) > allowedMinutes * 60_000;
  const sourceErrors = records.filter(record => record.status === "error").length;
  const state = fetchError || expired ? "error" : sourceErrors ? "warning" : snapshot ? "ok" : "loading";
  const label = fetchError ? (snapshot ? "读取异常 · 已缓存" : "快照不可用")
    : expired ? "采集快照可能过期" : sourceErrors ? `${sourceErrors} 项更新异常` : snapshot ? "采集正常" : "读取数据";
  terminal.dataset.state = state;
  if (terminal.lastElementChild.textContent !== label) terminal.lastElementChild.textContent = label;
}

function viewState(now = Date.now()) {
  const records = snapshot?.indicators ?? {};
  return [snapshot?.generated_at, snapshot?.automation_finished_at, ...["nfp_next", "cpi_next", "fomc"].map(id =>
    Date.parse(records[id]?.scheduled_at) <= now
  ), ...["xau", "xag"].map(id => now - Date.parse(records[id]?.source_updated_at) > 35 * 60_000)].join("|");
}

function render() {
  const signature = viewState();
  if (signature === viewSignature) return;
  viewSignature = signature;
  for (const [section, ids] of Object.entries(SECTIONS)) {
    document.getElementById(`${section}-cards`).innerHTML = ids.map(id => card(id, snapshot?.indicators[id] ?? {})).join("");
  }
  const systemLabel = snapshot?.automation_finished_at ? "系统运行" : "系统快照";
  document.getElementById("snapshot-time").textContent = `${systemLabel} · ${stamp(snapshot?.automation_finished_at ?? snapshot?.generated_at)}`;
}

function tick() {
  const now = Date.now();
  document.getElementById("clock").textContent = stamp(now);
  render();
  syncStatus();
  for (const node of document.querySelectorAll("[data-countdown]")) {
    const seconds = Math.ceil((Date.parse(node.dataset.countdown) - now) / 1000);
    if (seconds <= 0) {
      node.textContent = "已到计划时间";
      continue;
    }
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor(seconds / 3600) % 24;
    const minutes = Math.floor(seconds / 60) % 60;
    const remainder = seconds % 60;
    node.textContent = days ? `${days} 天 ${hours} 小时 ${minutes} 分`
      : `${hours} 小时 ${minutes} 分 ${String(remainder).padStart(2, "0")} 秒`;
  }
}

async function load() {
  if (loading) return;
  loading = true;
  refresh.disabled = true;
  try {
    const response = await fetch(SNAPSHOT, { cache: "no-cache", signal: AbortSignal.timeout(10_000) });
    if (!response.ok) throw new Error("snapshot unavailable");
    const result = await response.json();
    if (result.schema_version !== 1 || !Number.isFinite(Date.parse(result.generated_at))
        || !Object.keys(SPEC).every(id => result.indicators?.[id]?.id === id)) {
      throw new Error("snapshot schema mismatch");
    }
    if (!snapshot || Date.parse(result.generated_at) >= Date.parse(snapshot.generated_at)) snapshot = result;
    fetchError = false;
  } catch {
    fetchError = true;
  } finally {
    loading = false;
    refresh.disabled = false;
    tick();
  }
}

for (const link of document.querySelectorAll("[data-tab]")) {
  link.addEventListener("click", () => {
    document.querySelector("nav [aria-current]")?.removeAttribute("aria-current");
    link.setAttribute("aria-current", "location");
  });
}
refresh.addEventListener("click", load);
tick();
load();
setInterval(tick, 1000);
setInterval(() => { if (!document.hidden) load(); }, 60_000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
