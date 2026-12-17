/* Digital Collapse Clock — Ominous Minimalist Countdown + Expandable Research Drawer */
const SUPPORTED_LANGS = ["en", "ru", "es", "zh", "hi", "fr"];

const SECTOR_NAMES_EN = {
  cloud_infra: "Cloud & Data Centers",
  cdn_dns_network: "CDN, DNS, BGP & Telecom",
  software_supply_chain: "Software Supply Chain & KEV",
  finance: "Finance & Payments",
  energy_utilities: "Energy & Utilities",
  healthcare: "Healthcare",
  transport_logistics: "Transport & Logistics",
  government: "Government & Registries",
  manufacturing_industrial: "Manufacturing & OT/ICS",
  comms_media_ai: "Comms, AI Platforms & Media",
};

const state = {
  lang: "en",
  labScenario: "base", // Lab scenario (canonical top clock ALWAYS stays locked on consensus 'base')
  chartMode: "race",
  bundle: null,
  siteConfig: { discussion_url: "", repository_url: "", default_lang: "en" },
  detailsOpen: false,
  shockFeedOpen: false,
  charts: {},
  activeTab: "recovery",
  targetDateMs: null,
  timerHandle: null,
};

function t() {
  return (window.DCO_I18N && window.DCO_I18N[state.lang]) || window.DCO_I18N.en;
}

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function pad2(n) {
  return String(Math.max(0, Math.floor(n))).padStart(2, "0");
}

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

function fmtNum(v, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Number(v).toLocaleString(state.lang === "ru" ? "ru-RU" : "en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtYm(ym, full = false) {
  if (!ym || ym.length < 7) return "—";
  const y = ym.slice(0, 4);
  const m = parseInt(ym.slice(5, 7), 10) - 1;
  const dict = t();
  const names = full ? dict.monthsFull : dict.monthsShort;
  const mStr = names[m] || ym.slice(5, 7);
  return state.lang === "zh" ? `${y}年${mStr}` : `${mStr} ${y}`;
}

function sectorLabel(sid, fallback) {
  if (state.lang === "ru" && fallback) return fallback;
  return SECTOR_NAMES_EN[sid] || fallback || sid;
}

function getChart(id) {
  const el = document.getElementById(id);
  if (!el || typeof echarts === "undefined") return null;
  if (!state.charts[id]) state.charts[id] = echarts.init(el);
  return state.charts[id];
}

function resizeVisibleCharts() {
  Object.values(state.charts).forEach((ch) => {
    try { ch.resize(); } catch (_) {}
  });
}

function detectInitialLang() {
  const q = new URLSearchParams(window.location.search).get("lang");
  if (q && SUPPORTED_LANGS.includes(q)) return q;
  try {
    const saved = localStorage.getItem("dco_lang");
    if (saved && SUPPORTED_LANGS.includes(saved)) return saved;
  } catch (_) {}
  return "en";
}

function setLang(lang) {
  if (!SUPPORTED_LANGS.includes(lang)) lang = "en";
  state.lang = lang;
  document.documentElement.lang = lang;
  try { localStorage.setItem("dco_lang", lang); } catch (_) {}
  document.querySelectorAll("#langSwitcher button").forEach((b) => {
    b.classList.toggle("active", b.dataset.lang === lang);
  });
  applyStaticTranslations();
  if (state.bundle) renderAll();
}

function applyStaticTranslations() {
  const d = t();
  document.title = d.title;
  const set = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
  set("brandTitle", d.title);
  set("clockLabel", d.clockLabel);
  set("clockEstimatePrefix", d.clockEstimatePrefix);
  set("shockTickerTag", d.shockTickerTag);
  set("shockTickerText", d.shockTickerText);
  const shockCount = (state.bundle && state.bundle.scenarios && state.bundle.scenarios.base && state.bundle.scenarios.base.structural_shocks)
    ? state.bundle.scenarios.base.structural_shocks.length
    : 7;
  set("shockFeedBtnLabel", state.shockFeedOpen ? d.shockFeedHide : d.shockFeedOpen(shockCount));
  set("shockFeedArrow", state.shockFeedOpen ? "▴" : "▾");
  set("shockFeedNote", d.shockFeedNote);
  set("shockFeedCloseBtn", `${d.shockFeedHide} ▴`);
  set("shocksHeading", d.shocksHeading);
  set("rigorTitle", d.rigorTitle);
  set("rigorP1", d.rigorP1);
  set("rigorP2", d.rigorP2);
  set("rigorP3", d.rigorP3);
  set("rigorP4", d.rigorP4);
  set("clockTagline", d.clockTagline);
  set("uYears", d.uYears); set("uMonths", d.uMonths); set("uDays", d.uDays);
  set("uHours", d.uHours); set("uMin", d.uMin); set("uSec", d.uSec);
  set("toggleDetailsText", state.detailsOpen ? d.btnHideDown : d.btnExploreDown);
  set("toggleDetailsArrow", state.detailsOpen ? "▴" : "▾");

  set("legendTitle", d.legendTitle);
  set("legendP1", d.legendP1); set("legendP2", d.legendP2); set("legendP3", d.legendP3);
  set("critiqueTitle", d.critiqueTitle); set("critiqueLead", d.critiqueLead);
  set("q1Title", d.q1Title); set("q1Body", d.q1Body);
  set("q2Title", d.q2Title); set("q2Body", d.q2Body);
  set("q3Title", d.q3Title); set("q3Body", d.q3Body);
  set("q4Title", d.q4Title); set("q4Body", d.q4Body);
  set("btnDownloadJson", d.btnDownloadJson);
  set("btnDiscuss", d.btnDiscuss);
  set("discussHint", d.discussHint);

  set("blindSpotTitle", d.blindSpotTitle);
  set("blindSpotBody", d.blindSpotBody);
  set("btnModeRace", d.modeRace);
  set("btnModeTte", d.modeTte);
  set("lblStatLoad", d.statLoad);
  set("lblStatAttack", d.statAttackRate);
  set("lblStatDef", d.statDefRate);
  set("btnScenStagnant", d.scenStagnant);
  set("btnScenBase", d.scenBase);
  set("btnScenAdaptive", d.scenAdaptive);
  const lblScen = document.getElementById("lblScenario");
  if (lblScen) lblScen.innerHTML = `<strong>${escHtml(d.scenarioLabel)}</strong>`;

  set("advKpiHawkes", d.advKpiHawkes);
  set("advKpiRho", d.advKpiRho);
  set("advKpiCascade", d.advKpiCascade);
  set("advKpiRisk", d.advKpiRisk);
  set("tabLblRecovery", d.tabRecovery);
  set("tabLblCascade", d.tabCascade);
  set("tabLblForecast", d.tabForecast);
  set("tabLblBacktest", d.tabBacktest);
  set("tabLblSources", d.tabSources);
  set("simTitle", d.simTitle);
  set("lblSimDmg", d.simDmg); set("lblSimCap", d.simCap);
  set("lblSimMult", d.simMult); set("lblSimDays", d.simDays);
  set("runCascadeSimBtn", d.simBtnRun);
  set("thSector", d.colSector); set("thStatus", d.colStatus);
  set("thHorizon", d.colHorizon); set("thL1", d.colL1); set("thL2", d.colL2); set("thL3", d.colL3);
  set("thDate", d.colDate); set("thSource", d.colSource); set("thEvent", d.colEvent); set("thSeverity", d.colSeverity);
  set("footerText", d.footerText);
}

/* ==================== LIVE COUNTDOWN TIMER ==================== */

function startCountdown(isoUtc) {
  if (state.timerHandle) {
    clearInterval(state.timerHandle);
    state.timerHandle = null;
  }
  if (!isoUtc) {
    ["cdYears", "cdMonths", "cdDays", "cdHours", "cdMin", "cdSec"].forEach((id) => {
      document.getElementById(id).textContent = "--";
    });
    return;
  }
  state.targetDateMs = Date.parse(isoUtc);
  const tick = () => {
    const now = Date.now();
    let diffSec = Math.max(0, Math.floor((state.targetDateMs - now) / 1000));
    const secInYear = 365.2425 * 86400;
    const secInMonth = 30.436875 * 86400;
    const years = Math.floor(diffSec / secInYear);
    diffSec -= Math.floor(years * secInYear);
    const months = Math.floor(diffSec / secInMonth);
    diffSec -= Math.floor(months * secInMonth);
    const days = Math.floor(diffSec / 86400);
    diffSec -= days * 86400;
    const hours = Math.floor(diffSec / 3600);
    diffSec -= hours * 3600;
    const mins = Math.floor(diffSec / 60);
    const secs = diffSec % 60;

    document.getElementById("cdYears").textContent = pad2(years);
    document.getElementById("cdMonths").textContent = pad2(months);
    document.getElementById("cdDays").textContent = pad2(days);
    document.getElementById("cdHours").textContent = pad2(hours);
    document.getElementById("cdMin").textContent = pad2(mins);
    document.getElementById("cdSec").textContent = pad2(secs);
  };
  tick();
  state.timerHandle = setInterval(tick, 1000);
}

/* ==================== DATA LOADING ==================== */

async function loadSiteConfig() {
  for (const path of ["./site_config.json", "./static/site_config.json"]) {
    try {
      const res = await fetch(path);
      if (res.ok) {
        state.siteConfig = await res.json();
        break;
      }
    } catch (_) {}
  }
  const btn = document.getElementById("btnDiscuss");
  const hint = document.getElementById("discussHint");
  const url = state.siteConfig.discussion_url || state.siteConfig.repository_url || "";
  if (url) {
    btn.href = url;
    hint.style.display = "none";
  } else {
    btn.href = "#critique";
    btn.removeAttribute("target");
    btn.onclick = (e) => {
      e.preventDefault();
      hint.style.display = "block";
    };
  }
}

async function loadBundle() {
  const bucket = Math.floor(Date.now() / 60000);
  const endpoints = [`./data/snapshot.json?t=${bucket}`, "/api/snapshot"];
  for (const url of endpoints) {
    try {
      const res = await fetch(url, { cache: "no-cache" });
      if (res.ok) {
        state.bundle = await res.json();
        renderAll();
        return;
      }
    } catch (_) {}
  }
  document.getElementById("clockTargetDate").textContent = "Snapshot unavailable";
}

/* ==================== RENDERING ==================== */

function renderAll() {
  const b = state.bundle;
  if (!b || !b.scenarios) return;

  // Canonical top stage ALWAYS renders the calibrated consensus baseline ('base')
  const canonical = b.scenarios.base;
  renderClockStage(canonical);

  if (state.detailsOpen) {
    const labSc = b.scenarios[state.labScenario] || canonical;
    renderDetailsDrawer(labSc, b.observatory, b.events || []);
    setTimeout(resizeVisibleCharts, 40);
  }
}

function renderClockStage(sc) {
  const d = t();
  startCountdown(sc.target_iso_utc);
  document.getElementById("clockTargetDate").textContent = sc.target_ym ? fmtYm(sc.target_ym, true) : d.clockSafe;
  const rng = sc.sensitivity_range || {};
  const rngEl = document.getElementById("clockRangeSub");
  if (rngEl && rng.earliest_ym && rng.latest_ym) {
    rngEl.textContent = `(${d.clockRangePrefix} ${fmtYm(rng.earliest_ym, false)} – ${fmtYm(rng.latest_ym, false)})`;
  }
  renderStructuralShocks(sc.structural_shocks || [], "heroShocksList");
  const shockCount = (sc.structural_shocks || []).length;
  const lblEl = document.getElementById("shockFeedBtnLabel");
  if (lblEl) lblEl.textContent = state.shockFeedOpen ? d.shockFeedHide : d.shockFeedOpen(shockCount);

  // Minimal ominous trajectory chart: NO clutter, NO noisy numbers, just actual -> red trajectory -> collision dot
  const ch = getChart("chartMinimal");
  if (!ch) return;

  const labels = sc.months.map((m) => fmtYm(m, false));
  const hitPoints = [];
  if (sc.target_ym && sc.months.includes(sc.target_ym)) {
    const idx = sc.months.indexOf(sc.target_ym);
    const val = sc.crossing_exp && sc.crossing_exp.value_at_cross ? sc.crossing_exp.value_at_cross : sc.defense_capacity[idx];
    hitPoints.push({
      coord: [labels[idx], val],
      symbol: "circle",
      symbolSize: 15,
      itemStyle: { color: "#ef4444", borderColor: "#07080a", borderWidth: 3 },
      label: {
        show: true,
        position: "top",
        distance: 10,
        formatter: () => fmtYm(sc.target_ym, false).toUpperCase(),
        color: "#ffffff",
        backgroundColor: "#dc2626",
        fontWeight: 700,
        fontSize: 11.5,
        padding: [4, 8],
        borderRadius: 4,
      },
    });
  }

  const maxDef = Math.max(...sc.defense_capacity, 300);
  const yMax = Math.ceil((maxDef * 1.28) / 50) * 50;

  const isNarrow = window.innerWidth < 540;
  ch.setOption({
    animationDuration: 450,
    tooltip: { show: false },
    grid: { left: isNarrow ? 26 : 42, right: isNarrow ? 20 : 34, top: 38, bottom: 28, containLabel: false },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: labels,
      axisLine: { lineStyle: { color: "#1f2430" } },
      axisTick: { show: false },
      axisLabel: {
        color: "#6b7280",
        fontSize: isNarrow ? 10 : 11,
        hideOverlap: true,
        interval: Math.max(4, Math.floor(labels.length / (isNarrow ? 3 : 6))),
      },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: yMax,
      show: false,
    },
    series: [
      {
        name: "Defense limit",
        type: "line",
        symbol: "none",
        lineStyle: { width: 1.5, color: "#4b5563" },
        markPoint: {
          silent: true,
          symbol: "circle",
          symbolSize: 0,
          data: [{
            coord: [labels[0], sc.defense_capacity[0]],
            label: {
              show: true,
              position: "top",
              align: "left",
              distance: 8,
              formatter: d.chartMinimalLimit,
              color: "#9ca3af",
              fontSize: 11,
            },
          }],
        },
        data: sc.defense_capacity,
      },
      {
        name: "Actual",
        type: "line",
        smooth: 0.25,
        symbol: "none",
        lineStyle: { width: 2.8, color: "#f3f4f6" },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "rgba(243, 244, 246, 0.10)" },
            { offset: 1, color: "rgba(243, 244, 246, 0.00)" },
          ]),
        },
        markLine: {
          silent: true,
          symbol: ["none", "none"],
          data: [{
            xAxis: labels[sc.today_index],
            lineStyle: { color: "#374151", width: 1, type: "dashed" },
            label: {
              show: true,
              position: "insideEndTop",
              formatter: d.chartMinimalNow,
              color: "#9ca3af",
              fontSize: 11,
            },
          }],
        },
        data: sc.actual_smooth || sc.actual,
      },
      {
        name: "Trajectory",
        type: "line",
        smooth: 0.2,
        symbol: "none",
        lineStyle: { width: 2.6, type: "dashed", color: "#ef4444" },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "rgba(239, 68, 68, 0.14)" },
            { offset: 1, color: "rgba(239, 68, 68, 0.00)" },
          ]),
        },
        data: sc.exponential,
        markPoint: { data: hitPoints },
      },
    ],
  }, true);
}

/* ==================== EXPANDED LAB & SCIENTIFIC DRAWER ==================== */

function renderDetailsDrawer(sc, obs, events) {
  const d = t();
  // 3 Physical Sensors
  const sm = sc.sensor_metrics || {};
  const tteVal = sm.median_tte_days;
  const s1Danger = tteVal !== null && tteVal !== undefined && tteVal < 14;
  document.getElementById("s1Title").textContent = d.s1Title;
  const s1v = document.getElementById("s1Val");
  s1v.textContent = `${tteVal ?? "—"}${d.unitDays}`;
  s1v.className = `sensor-val ${s1Danger ? "status-danger" : "status-warn"}`;
  const s1b = document.getElementById("s1Badge");
  s1b.textContent = s1Danger ? d.s1BadgeDanger : d.s1BadgeWarn;
  s1b.className = `tag ${s1Danger ? "tag-danger" : "tag-warn"}`;
  document.getElementById("s1Detail").textContent = d.s1Detail(
    sm.share_fast14_pct ?? 0,
    Math.round(sm.fast14_now_per_mo ?? 0),
    Math.round(sm.fast14_2024_per_mo ?? 0)
  );

  const mttrStatus = (sm.mttr_now_h > sm.mttr_2024_h * 1.4) ? "danger" : (sm.ioda_freq_change_pct > 25 ? "warn" : "ok");
  document.getElementById("s2Title").textContent = d.s2Title;
  const s2v = document.getElementById("s2Val");
  s2v.textContent = `${Number(sm.mttr_now_h ?? 0).toFixed(1)}${d.unitHours}`;
  s2v.className = `sensor-val ${mttrStatus === "danger" ? "status-danger" : mttrStatus === "warn" ? "status-warn" : "status-ok"}`;
  const s2b = document.getElementById("s2Badge");
  s2b.textContent = mttrStatus === "danger" ? d.s2BadgeDanger : (mttrStatus === "warn" ? d.s2BadgeWarn : d.s2BadgeOk);
  s2b.className = `tag ${mttrStatus === "danger" ? "tag-danger" : mttrStatus === "warn" ? "tag-warn" : "tag-ok"}`;
  document.getElementById("s2Detail").textContent = d.s2Detail(
    Number(sm.mttr_2024_h ?? 0).toFixed(1),
    Number(sm.cloud_mttr_45d_h ?? 0).toFixed(1),
    sm.ioda_freq_change_pct ?? 0
  );

  const spofDanger = (sm.spof_ratio ?? 1) >= 2.0;
  document.getElementById("s3Title").textContent = d.s3Title;
  const s3v = document.getElementById("s3Val");
  s3v.textContent = `${sm.spof_now_per_mo ?? "—"} ${d.unitPerMo}`;
  s3v.className = `sensor-val ${spofDanger ? "status-danger" : "status-warn"}`;
  const s3b = document.getElementById("s3Badge");
  s3b.textContent = d.s3Badge(Number(sm.spof_ratio ?? 1).toFixed(1));
  s3b.className = `tag ${spofDanger ? "tag-danger" : "tag-warn"}`;
  document.getElementById("s3Detail").textContent = d.s3Detail(sm.spof_2024_per_mo ?? 0);

  // Lab Summary
  const exp = sc.crossing_exp || {};
  const lin = sc.crossing_linear || {};
  const expLbl = exp.ym ? fmtYm(exp.ym, true) : null;
  const linLbl = lin.ym ? fmtYm(lin.ym, true) : null;
  let hDate = d.headlineSafe;
  let hSub = d.subSafe(Math.round(sc.defense_growth_yr_pct));
  let sev = "ok";
  if (exp.reaches && lin.reaches) {
    hDate = d.headlineBoth(expLbl, linLbl);
    hSub = d.subBoth(Math.round(sc.exp_attack_growth_yr_pct), Math.round(sc.defense_growth_yr_pct), exp.months_from_now, lin.months_from_now);
    sev = exp.months_from_now <= 24 ? "danger" : "warn";
  } else if (exp.reaches) {
    hDate = d.headlineExpOnly(expLbl);
    hSub = d.subExpOnly(Math.round(sc.exp_attack_growth_yr_pct), Math.round(sc.defense_growth_yr_pct), exp.months_from_now);
    sev = exp.months_from_now <= 48 ? "warn" : "ok";
  }
  const ld = document.getElementById("labDate");
  ld.textContent = hDate;
  ld.className = `lab-date ${sev === "ok" ? "ok" : sev === "warn" ? "warn" : ""}`;
  document.getElementById("labSub").textContent = hSub;
  document.getElementById("statLoad").textContent = `${Math.round(sc.current_load_pct)}%`;
  document.getElementById("statAttackRate").textContent = `+${Math.round(sc.exp_attack_growth_yr_pct)}% ${d.perYear}`;
  document.getElementById("statDefRate").textContent = `+${Math.round(sc.defense_growth_yr_pct)}% ${d.perYear}`;

  if (obs && obs.completeness) {
    const c = obs.completeness;
    const pct = Math.round((c.completeness_ratio || 0) * 100);
    const pill = document.getElementById("completenessPill");
    pill.textContent = d.snapshotPill(c.snapshot_date || "—", fmtNum(c.total_events_in_db, 0), pct);
    pill.className = `completeness-pill ${pct >= 90 ? "ok" : ""}`;
  }

  renderDetailChart(sc);
  renderStructuralShocks(sc.structural_shocks || []);
  if (obs) renderScientificTabs(obs, events);
  document.getElementById("footerTimestamp").textContent = `UTC ${state.bundle.generated_at_utc || "—"}`;
}

function renderStructuralShocks(shocks, targetId = "shocksList") {
  const box = document.getElementById(targetId);
  if (!box) return;
  box.innerHTML = shocks.map((sh) => {
    const links = (sh.sources || [])
      .map((s) => `<a class="source-link" href="${escHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escHtml(s.label)}</a>`)
      .join(" · ");
    const tagCls = sh.severity === "critical" ? "tag-danger" : "tag-warn";
    return `<div class="shock-item">
      <div class="shock-item-head">
        <span class="mono" style="color:#9ca3af">${escHtml(sh.date)}</span>
        <span class="tag ${tagCls}">${escHtml(sh.category)}</span>
        <span class="shock-item-title">${escHtml(sh.title)}</span>
      </div>
      <div class="shock-item-body">${escHtml(sh.detail)}</div>
      <div class="shock-item-rel">${escHtml(sh.model_relevance)} ${links ? `— ${links}` : ""}</div>
    </div>`;
  }).join("");
}

function renderDetailChart(sc) {
  const d = t();
  const scenBar = document.getElementById("scenarioBar");
  if (state.chartMode === "tte") {
    scenBar.style.display = "none";
    document.getElementById("basisNote").textContent = d.basisTte;
    renderTteChart(sc);
  } else {
    scenBar.style.display = "flex";
    document.getElementById("basisNote").textContent = d.basisRace(fmtYm(sc.last_complete_month, false));
    renderDetailedRaceChart(sc);
  }
}

function renderDetailedRaceChart(sc) {
  const ch = getChart("chartDetail");
  if (!ch) return;
  const d = t();
  const labels = sc.months.map((m) => fmtYm(m, false));
  const markPoints = [];
  let idxE = -999;

  if (sc.crossing_exp && sc.crossing_exp.reaches && sc.crossing_exp.ym && sc.months.includes(sc.crossing_exp.ym)) {
    idxE = sc.months.indexOf(sc.crossing_exp.ym);
    markPoints.push({
      coord: [labels[idxE], sc.crossing_exp.value_at_cross],
      symbol: "circle", symbolSize: 14,
      itemStyle: { color: "#ef4444", borderColor: "#0e1015", borderWidth: 2.5 },
      label: { show: true, position: "top", distance: 9, formatter: () => d.chCrossExp(fmtYm(sc.crossing_exp.ym, false)), backgroundColor: "#dc2626", color: "#fff", fontWeight: 700, fontSize: 11.5, padding: [4, 8], borderRadius: 4 },
    });
  }
  if (sc.crossing_linear && sc.crossing_linear.reaches && sc.crossing_linear.ym && sc.months.includes(sc.crossing_linear.ym)) {
    const idxL = sc.months.indexOf(sc.crossing_linear.ym);
    const tooClose = idxE >= 0 && Math.abs(idxL - idxE) <= 12;
    markPoints.push({
      coord: [labels[idxL], sc.crossing_linear.value_at_cross],
      symbol: "circle", symbolSize: 13,
      itemStyle: { color: "#60a5fa", borderColor: "#0e1015", borderWidth: 2.5 },
      label: { show: true, position: tooClose ? "bottom" : "top", distance: 9, formatter: () => d.chCrossLin(fmtYm(sc.crossing_linear.ym, false)), backgroundColor: "#1d4ed8", color: "#fff", fontWeight: 700, fontSize: 11.5, padding: [4, 8], borderRadius: 4 },
    });
  }

  const bandSpan = sc.band_low.map((lo, i) => lo === null || sc.band_high[i] === null ? null : Math.max(0, Number((sc.band_high[i] - lo).toFixed(1))));
  const yMax = Math.ceil((Math.max(...sc.defense_capacity, 300) * 1.32) / 50) * 50;

  ch.setOption({
    animationDuration: 280,
    tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6", fontSize: 12 } },
    legend: { top: 0, type: "scroll", data: [d.chActual, d.chDefense, d.chExp, d.chLin], textStyle: { fontSize: 12, color: "#9ca3af" } },
    grid: { left: 54, right: 24, top: 46, bottom: 30, containLabel: true },
    xAxis: { type: "category", boundaryGap: false, data: labels, axisLabel: { color: "#9ca3af", fontSize: 11 }, axisLine: { lineStyle: { color: "#202531" } } },
    yAxis: { type: "value", min: 0, max: yMax, name: d.chYIndex, nameTextStyle: { color: "#6b7280", fontSize: 11 }, axisLabel: { color: "#9ca3af", fontSize: 11 }, splitLine: { lineStyle: { color: "#1c212c" } } },
    series: [
      { name: "_base", type: "line", stack: "ci", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 }, silent: true, data: sc.band_low },
      { name: "_span", type: "line", stack: "ci", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: "rgba(96, 165, 250, 0.12)" }, silent: true, data: bandSpan },
      { name: d.chDefense, type: "line", symbol: "none", lineStyle: { width: 2.2, color: "#10b981" }, itemStyle: { color: "#10b981" }, data: sc.defense_capacity },
      {
        name: d.chActual, type: "line", smooth: 0.2, symbol: "none",
        lineStyle: { width: 2.8, color: "#f3f4f6" }, itemStyle: { color: "#f3f4f6" },
        markLine: { silent: true, symbol: ["none", "none"], data: [{ xAxis: labels[sc.today_index], lineStyle: { color: "#4b5563", width: 1.2, type: "dashed" }, label: { show: true, position: "insideEndTop", formatter: d.chNow(fmtYm(sc.last_complete_month, false)), color: "#9ca3af", fontSize: 11 } }] },
        data: sc.actual_smooth || sc.actual,
      },
      {
        name: "_raw_dots", type: "scatter", symbolSize: 5, silent: true,
        itemStyle: { color: "rgba(243, 244, 246, 0.35)" },
        data: sc.actual,
      },
      { name: d.chExp, type: "line", smooth: 0.2, symbol: "none", lineStyle: { width: 2.4, type: "dashed", color: "#ef4444" }, itemStyle: { color: "#ef4444" }, data: sc.exponential, markPoint: { data: markPoints } },
      { name: d.chLin, type: "line", smooth: false, symbol: "none", lineStyle: { width: 2, type: "dotted", color: "#60a5fa" }, itemStyle: { color: "#60a5fa" }, data: sc.linear },
    ],
  }, true);
}

function renderTteChart(sc) {
  const ch = getChart("chartDetail");
  if (!ch) return;
  const d = t();
  const qs = sc.tte_quarters || [];
  ch.setOption({
    animationDuration: 280,
    tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6", fontSize: 12 } },
    legend: { top: 0, type: "scroll", textStyle: { fontSize: 12, color: "#9ca3af" } },
    grid: { left: 54, right: 60, top: 46, bottom: 30, containLabel: true },
    xAxis: { type: "category", data: qs.map((q) => q.quarter + (q.partial ? "*" : "")), axisLabel: { color: "#9ca3af", fontSize: 11 }, axisLine: { lineStyle: { color: "#202531" } } },
    yAxis: [
      { type: "value", name: d.chTteYLeft, nameTextStyle: { color: "#9ca3af", fontSize: 11 }, axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
      { type: "value", name: d.chTteYRight, nameTextStyle: { color: "#ef4444", fontSize: 11 }, axisLabel: { color: "#ef4444" }, splitLine: { show: false } },
    ],
    series: [
      { name: d.chTteBars, type: "bar", yAxisIndex: 1, barMaxWidth: 26, itemStyle: { color: "rgba(239, 68, 68, 0.26)", borderColor: "#ef4444", borderWidth: 1 }, data: qs.map((q) => q.fast14_monthly_pace) },
      {
        name: d.chTteLine, type: "line", smooth: 0.15, symbol: "circle", symbolSize: 7,
        lineStyle: { width: 2.8, color: "#f3f4f6" }, itemStyle: { color: "#f3f4f6" },
        markLine: { silent: true, symbol: ["none", "none"], data: [{ yAxis: 14, lineStyle: { color: "#ef4444", width: 2, type: "solid" }, label: { show: true, position: "insideEndTop", formatter: d.chTteMark, color: "#fca5a5", fontWeight: 700, fontSize: 11, backgroundColor: "rgba(127, 29, 29, 0.65)", padding: [3, 8], borderRadius: 4 } }] },
        data: qs.map((q) => q.median_tte_days),
      },
    ],
  }, true);
}

function renderScientificTabs(obs, events) {
  const k = obs.kpis;
  document.getElementById("kpiVelocity").textContent = `n = ${k.incident_velocity.hawkes_branching}`;
  document.getElementById("kpiVelocitySub").textContent = `λ/μ = ${k.incident_velocity.hawkes_excitation_ratio}×`;
  const rho = k.recovery_pressure.system_rho;
  const rhoEl = document.getElementById("kpiRho");
  rhoEl.textContent = fmtNum(rho, 3);
  rhoEl.className = `kpi-value ${rho >= 1 ? "status-danger" : rho >= 0.85 ? "status-warn" : "status-ok"}`;
  document.getElementById("kpiRhoSub").textContent = `max: ${fmtNum(k.recovery_pressure.max_critical_rho, 2)} · B(t): ${fmtNum(k.recovery_pressure.backlog_hours, 0)} h`;
  const rVal = k.cascade_factor.r_cascade;
  const casEl = document.getElementById("kpiCascade");
  casEl.textContent = fmtNum(rVal, 3);
  casEl.className = `kpi-value ${rVal >= 1 ? "status-danger" : rVal >= 0.85 ? "status-warn" : "status-ok"}`;
  document.getElementById("kpiCascadeSub").textContent = `prior: ${fmtNum(k.cascade_factor.prior_r_cascade, 3)}`;
  document.getElementById("kpiRisk").textContent = `${fmtPct(k.systemic_risk.level2_30d.mean)} / ${fmtPct(k.systemic_risk.level2_90d.mean)}`;
  document.getElementById("kpiRiskSub").textContent = `L3 (90d): ${fmtPct(k.systemic_risk.level3_90d_scenario.low)}–${fmtPct(k.systemic_risk.level3_90d_scenario.stress)}`;

  const s = obs.recovery.series;
  const chRec = getChart("chartRecoveryHistory");
  if (chRec) {
    chRec.setOption({
      tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
      legend: { top: 0, type: "scroll", textStyle: { fontSize: 12, color: "#9ca3af" } },
      grid: { left: 52, right: 60, top: 44, bottom: 28, containLabel: true },
      xAxis: { type: "category", data: s.map((x) => x.date), axisLabel: { color: "#9ca3af", fontSize: 11 } },
      yAxis: [
        { type: "value", name: "ρ(t)", min: 0, axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
        { type: "value", name: "B(t) h", min: 0, axisLabel: { color: "#9ca3af" }, splitLine: { show: false } },
      ],
      series: [
        { name: "ρ(t)", type: "line", symbol: "none", lineStyle: { width: 2, color: "#60a5fa" }, markLine: { silent: true, symbol: "none", lineStyle: { color: "#ef4444", type: "dashed" }, data: [{ yAxis: 1.0 }] }, data: s.map((x) => x.system_rho) },
        { name: "B(t) h", type: "line", yAxisIndex: 1, symbol: "none", areaStyle: { color: "rgba(239,68,68,0.14)" }, lineStyle: { width: 1.5, color: "#ef4444" }, data: s.map((x) => x.backlog_hours) },
      ],
    }, true);
  }

  document.getElementById("sectorRecoveryBody").innerHTML = obs.recovery.sectors
    .map((sec) => `<tr>
      <td><strong>${escHtml(sectorLabel(sec.sector_id, sec.label))}</strong></td>
      <td><span class="tag ${sec.status === "overload" ? "tag-danger" : sec.status === "strained" ? "tag-warn" : "tag-ok"}">${escHtml(sec.status)}</span></td>
      <td class="num"><strong>${fmtNum(sec.rho, 3)}</strong></td>
      <td class="num">${sec.rho_30d_delta >= 0 ? "+" : ""}${fmtNum(sec.rho_30d_delta, 3)}</td>
      <td class="num">${fmtNum(sec.daily_arrival_hours, 1)}</td>
      <td class="num">${fmtNum(sec.daily_capacity_hours, 1)}</td>
      <td class="num">${fmtNum(sec.backlog_hours, 1)}</td>
    </tr>`).join("");
  runLocalRecoverySim();

  const c = obs.cascade;
  document.getElementById("cascadeMetaNote").textContent = `R = ρ(K) = ${fmtNum(c.r_cascade, 3)} (prior ${fmtNum(c.prior_r_cascade, 3)})`;
  const originSel = document.getElementById("cascadeOrigin");
  const prevOrigin = originSel.value || "cloud_infra";
  originSel.innerHTML = c.nodes.map((n) => `<option value="${n.id}">${escHtml(sectorLabel(n.id, n.label))}</option>`).join("");
  originSel.value = prevOrigin;
  const chCas = getChart("chartCascadeGraph");
  if (chCas) {
    chCas.setOption({
      tooltip: { backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
      series: [{
        type: "graph", layout: "circular", roam: true, edgeSymbol: ["none", "arrow"], edgeSymbolSize: 7, emphasis: { focus: "adjacency" },
        data: c.nodes.map((n) => ({
          id: n.id, name: n.short, symbolSize: Math.max(24, Math.min(48, 22 + n.downstream_amplification * 18)),
          itemStyle: { color: n.rho >= 1 ? "#ef4444" : n.rho >= 0.85 ? "#f59e0b" : "#60a5fa", borderColor: "#0e1015", borderWidth: 2 },
          label: { show: true, position: "bottom", fontSize: 11, color: "#d1d5db" },
        })),
        links: c.edges.map((e) => ({ source: e.source, target: e.target, lineStyle: { width: Math.max(1, e.effective_weight * 6), curveness: 0.18, opacity: 0.55, color: e.effective_weight >= 0.32 ? "#ef4444" : "#6b7280" } })),
      }],
    }, true);
  }
  runLocalCascadeSim();

  document.getElementById("forecastTableBody").innerHTML = ["7", "30", "90", "365"].map((h) => {
    const row = obs.bayesian.horizons[h];
    if (!row) return "";
    const l1 = row.level1_major, l2 = row.level2_cross_sector, l3 = row.level3_systemic_scenario;
    return `<tr>
      <td><strong>${h}d</strong></td>
      <td class="num"><strong>${fmtPct(l1.mean)}</strong> <span class="mono" style="color:#6b7280">(${fmtPct(l1.ci_low)}–${fmtPct(l1.ci_high)})</span></td>
      <td class="num"><strong>${fmtPct(l2.mean)}</strong> <span class="mono" style="color:#6b7280">(${fmtPct(l2.ci_low)}–${fmtPct(l2.ci_high)})</span></td>
      <td class="num"><span class="mono">${fmtPct(l3.low)}</span> / <strong>${fmtPct(l3.base)}</strong> / <span class="status-danger mono">${fmtPct(l3.stress)}</span></td>
    </tr>`;
  }).join("");

  const streams = obs.hawkes.streams;
  document.getElementById("hawkesTableBody").innerHTML = streams.map((st) => `<tr>
    <td><strong>${escHtml(st.stream)}</strong></td><td class="num">${st.n_events}</td>
    <td class="num"><strong>${st.branching_ratio}</strong></td><td class="num">${st.tau_days}</td>
    <td class="num">${st.excitation_ratio}×</td>
    <td>${st.self_exciting_confirmed ? '<span class="tag tag-warn">Yes</span>' : '<span class="tag">No</span>'}</td>
  </tr>`).join("");

  const chH = getChart("chartHawkes");
  if (chH) {
    const cols = ["#60a5fa", "#10b981", "#f59e0b"];
    chH.setOption({
      tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
      legend: { top: 0, type: "scroll", textStyle: { fontSize: 11, color: "#9ca3af" } },
      grid: { left: 48, right: 16, top: 42, bottom: 26, containLabel: true },
      xAxis: { type: "value", min: -120, max: 0, axisLabel: { color: "#9ca3af", fontSize: 11, formatter: (v) => `${v}d` } },
      yAxis: { type: "value", name: "λ(t)/d", axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
      series: streams.filter((st) => st.intensity_series && st.intensity_series.length).map((st, idx) => ({
        name: st.stream, type: "line", symbol: "none", lineStyle: { width: 2, color: cols[idx % cols.length] },
        data: st.intensity_series.map((p) => [p.day_offset, p.lambda]),
      })),
    }, true);
  }

  const bt = obs.backtest_30d;
  if (bt && bt.status === "ok") {
    document.getElementById("backtestRangeNote").textContent = `${bt.origins_evaluated} weekly origins (${bt.start_origin} — ${bt.end_origin})`;
    document.getElementById("backtestMetricsBody").innerHTML = [["Level 1 · Major Outage", bt.level1], ["Level 2 · Cross-Sector Crisis", bt.level2]]
      .map(([name, m]) => `<tr>
        <td><strong>${name}</strong></td><td class="num">${fmtPct(m.actual_positive_rate)}</td>
        <td class="num">${m.brier_model}</td><td class="num">${m.brier_baseline}</td>
        <td class="num"><strong>${m.brier_skill_score}</strong></td><td class="num">${m.roc_auc_model ?? "—"}</td>
        <td>${m.beats_baseline ? '<span class="tag tag-ok">Beats baseline</span>' : '<span class="tag tag-danger">Below</span>'}</td>
      </tr>`).join("");
    const chBt = getChart("chartBacktest");
    if (chBt) {
      chBt.setOption({
        tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
        legend: { top: 0, type: "scroll", textStyle: { fontSize: 12, color: "#9ca3af" } },
        grid: { left: 64, right: 20, top: 46, bottom: 26, containLabel: true },
        xAxis: { type: "category", data: bt.points.map((p) => p.origin_date), axisLabel: { color: "#9ca3af", fontSize: 11 } },
        yAxis: { type: "value", min: 0, max: 1, name: "P(L2, 30d)", axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
        series: [
          { name: "Actual L2 (0/1)", type: "bar", barMaxWidth: 8, itemStyle: { color: "rgba(239,68,68,0.28)" }, data: bt.points.map((p) => p.l2_actual) },
          { name: "Model", type: "line", symbol: "none", lineStyle: { width: 2.2, color: "#60a5fa" }, data: bt.points.map((p) => p.l2_pred) },
          { name: "Seasonal Baseline", type: "line", symbol: "none", lineStyle: { width: 1.5, type: "dashed", color: "#6b7280" }, data: bt.points.map((p) => p.l2_baseline) },
        ],
      }, true);
    }
  }

  const sel = document.getElementById("eventSectorFilter");
  if (sel.options.length <= 1) {
    obs.recovery.sectors.forEach((sec) => {
      const opt = document.createElement("option");
      opt.value = sec.sector_id;
      opt.textContent = sectorLabel(sec.sector_id, sec.label);
      sel.appendChild(opt);
    });
  }
  renderFilteredEvents(events);
  document.getElementById("snapshotSourcesBody").innerHTML = obs.completeness.sources.map((src) => `<tr>
    <td class="mono">${escHtml(src.source_id)}</td>
    <td>${src.status === "ok" ? '<span class="tag tag-ok">OK</span>' : '<span class="tag tag-danger">Error</span>'}</td>
    <td class="num">${fmtNum(src.record_count, 0)}</td>
    <td class="mono">${src.sha256 ? src.sha256.slice(0, 14) + "…" : "—"}</td>
    <td class="mono">${escHtml(src.fetched_at)}</td>
  </tr>`).join("");
}

function renderFilteredEvents(events) {
  const sec = document.getElementById("eventSectorFilter").value;
  const q = document.getElementById("eventSearch").value.trim().toLowerCase();
  const filtered = events.filter((ev) => {
    if (sec && ev.sector !== sec) return false;
    if (q && !`${ev.title} ${ev.confirmed_cause} ${ev.source_id}`.toLowerCase().includes(q)) return false;
    return true;
  }).slice(0, 60);
  document.getElementById("eventsFeedBody").innerHTML = filtered.map((ev) => {
    const link = ev.source_url
      ? `<a class="source-link" href="${escHtml(ev.source_url)}" target="_blank" rel="noopener noreferrer">${escHtml(ev.title)}</a>`
      : escHtml(ev.title);
    return `<tr>
      <td class="mono" style="white-space:nowrap">${escHtml(ev.event_date)}</td>
      <td class="mono">${escHtml(ev.source_id)}</td>
      <td>${link}<div style="font-size:11.5px;color:#6b7280">${escHtml(ev.confirmed_cause || "")}</div></td>
      <td class="num"><strong>${fmtNum(ev.severity_score, 1)}</strong></td>
    </tr>`;
  }).join("");
}

function runLocalRecoverySim() {
  const dmg = Number(document.getElementById("simDmg").value);
  const cap = Math.max(1, Number(document.getElementById("simCap").value));
  const sm = Number(document.getElementById("simShockMult").value);
  const sd = Number(document.getElementById("simShockDays").value);
  document.getElementById("simDmgVal").textContent = `${dmg} h/d`;
  document.getElementById("simCapVal").textContent = `${cap} h/d`;
  document.getElementById("simShockMultVal").textContent = `${sm.toFixed(1)}×`;
  document.getElementById("simShockDaysVal").textContent = `${sd} d`;
  let backlog = 0;
  const traj = [];
  for (let day = 1; day <= 60; day++) {
    backlog = Math.max(0, backlog + dmg * (day <= sd ? sm : 1.0) - cap);
    traj.push(Math.round(backlog));
  }
  const rho = dmg / cap;
  document.getElementById("simSummary").innerHTML = `
    <div>ρ = <strong class="${rho >= 1 ? "status-danger" : rho >= 0.85 ? "status-warn" : "status-ok"}">${rho.toFixed(2)}</strong></div>
    <div>B(60d) = <strong>${fmtNum(backlog, 0)} h</strong></div>
  `;
  const ch = getChart("chartRecoverySim");
  if (ch) {
    ch.setOption({
      tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
      grid: { left: 46, right: 14, top: 16, bottom: 24, containLabel: true },
      xAxis: { type: "category", data: traj.map((_, i) => `D${i + 1}`), axisLabel: { color: "#9ca3af", fontSize: 10.5 } },
      yAxis: { type: "value", axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
      series: [{ type: "line", symbol: "none", areaStyle: { color: rho >= 1 ? "rgba(239,68,68,0.18)" : "rgba(96,165,250,0.16)" }, lineStyle: { width: 2, color: rho >= 1 ? "#ef4444" : "#60a5fa" }, data: traj }],
    }, true);
  }
}

function runLocalCascadeSim() {
  if (!state.bundle || !state.bundle.observatory) return;
  const c = state.bundle.observatory.cascade;
  const K = c.matrix, order = c.sector_order;
  const origin = document.getElementById("cascadeOrigin").value || order[0];
  const mag = Number(document.getElementById("cascadeMag").value || 1.0);
  const n = order.length, idx = Math.max(0, order.indexOf(origin));
  let v = new Array(n).fill(0);
  v[idx] = mag;
  let cumTotal = 0;
  const waves = [];
  for (let gen = 0; gen <= 5; gen++) {
    const sum = v.reduce((a, b) => a + b, 0);
    waves.push(Number(sum.toFixed(3)));
    cumTotal += sum;
    const next = new Array(n).fill(0);
    for (let i = 0; i < n; i++) {
      let acc = 0;
      for (let j = 0; j < n; j++) acc += K[i][j] * v[j];
      next[i] = acc;
    }
    v = next;
  }
  document.getElementById("cascadeSimSummary").innerHTML = `
    <div>Origin: <strong>${escHtml(sectorLabel(origin))}</strong></div>
    <div>Multiplier: <strong>${(cumTotal / Math.max(0.01, mag)).toFixed(2)}×</strong></div>
  `;
  const ch = getChart("chartCascadeWave");
  if (ch) {
    ch.setOption({
      tooltip: { trigger: "axis", backgroundColor: "#141821", borderColor: "#2f3747", textStyle: { color: "#f3f4f6" } },
      grid: { left: 46, right: 14, top: 16, bottom: 24, containLabel: true },
      xAxis: { type: "category", data: waves.map((_, i) => `k=${i}`), axisLabel: { color: "#9ca3af" } },
      yAxis: { type: "value", axisLabel: { color: "#9ca3af" }, splitLine: { lineStyle: { color: "#1c212c" } } },
      series: [{ type: "bar", barMaxWidth: 32, itemStyle: { color: "#ef4444" }, data: waves }],
    }, true);
  }
}

function downloadSnapshotJson() {
  if (!state.bundle) return;
  const blob = new Blob([JSON.stringify(state.bundle, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `digital-collapse-snapshot-${state.bundle.snapshot_date || "latest"}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function bindUi() {
  document.querySelectorAll("#langSwitcher button").forEach((btn) => {
    btn.addEventListener("click", () => setLang(btn.dataset.lang));
  });

  const setShockFeed = (open) => {
    state.shockFeedOpen = open;
    const btn = document.getElementById("shockFeedToggle");
    const panel = document.getElementById("shockFeedPanel");
    if (btn) btn.setAttribute("aria-expanded", String(open));
    if (panel) panel.hidden = !open;
    applyStaticTranslations();
  };
  const shockBtn = document.getElementById("shockFeedToggle");
  if (shockBtn) shockBtn.addEventListener("click", () => setShockFeed(!state.shockFeedOpen));
  const shockClose = document.getElementById("shockFeedCloseBtn");
  if (shockClose) shockClose.addEventListener("click", () => setShockFeed(false));

  document.getElementById("toggleDetailsBtn").addEventListener("click", () => {
    state.detailsOpen = !state.detailsOpen;
    const drawer = document.getElementById("detailsDrawer");
    drawer.classList.toggle("open", state.detailsOpen);
    applyStaticTranslations();
    if (state.detailsOpen && state.bundle) {
      const labSc = state.bundle.scenarios[state.labScenario] || state.bundle.scenarios.base;
      renderDetailsDrawer(labSc, state.bundle.observatory, state.bundle.events || []);
      setTimeout(() => {
        resizeVisibleCharts();
        drawer.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    }
  });

  document.querySelectorAll("#chartModeSelector button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#chartModeSelector button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.chartMode = btn.dataset.mode;
      if (state.bundle && state.detailsOpen) renderDetailChart(state.bundle.scenarios[state.labScenario]);
    });
  });

  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.labScenario = btn.dataset.scenario;
      if (state.bundle && state.detailsOpen) {
        renderDetailsDrawer(state.bundle.scenarios[state.labScenario], state.bundle.observatory, state.bundle.events || []);
      }
    });
  });

  document.getElementById("btnDownloadJson").addEventListener("click", downloadSnapshotJson);

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      state.activeTab = btn.dataset.tab;
      document.getElementById(`tab-${state.activeTab}`).classList.add("active");
      setTimeout(resizeVisibleCharts, 30);
    });
  });

  ["simDmg", "simCap", "simShockMult", "simShockDays"].forEach((id) => {
    document.getElementById(id).addEventListener("input", runLocalRecoverySim);
  });
  document.getElementById("runCascadeSimBtn").addEventListener("click", runLocalCascadeSim);
  document.getElementById("eventSectorFilter").addEventListener("change", () => {
    if (state.bundle) renderFilteredEvents(state.bundle.events || []);
  });
  document.getElementById("eventSearch").addEventListener("input", () => {
    if (state.bundle) renderFilteredEvents(state.bundle.events || []);
  });

  window.addEventListener("resize", resizeVisibleCharts);
}

document.addEventListener("DOMContentLoaded", async () => {
  bindUi();
  setLang(detectInitialLang());
  await loadSiteConfig();
  await loadBundle();
});
