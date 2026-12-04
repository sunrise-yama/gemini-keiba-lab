/**
 * GEMINI KEIBA LAB — フロントエンドアプリケーション
 * - ./data/keiba_data.json を自動読込（フォールバック: ../data/keiba_data.json）
 * - 勝負レースクイック抽出（自信度S・A / 期待値1.20以上）
 * - 開催日 × 開催場 × 1R〜12R 1タップ＆キーボード左右キー高速切替
 * - AI戦績ダッシュボード（累積収支・自信度別・開催場別・条件別回収率）
 */

const state = {
  activeTab: 'predictions',
  day: 'sun',
  venue: '東京',
  raceNum: 12,
  raceFilter: 'all',
  spotlightScope: 'day', // 'day' | 'all'
  statsPeriod: 'all',
  statsBetType: 'all',
  historySearch: '',
  historyVenue: 'all',
  historyResult: 'all',
  historyConf: 'all',
  pinnedIds: new Set(['sun-東京-12', 'sun-京都-12']),
  userBets: [], // [{ id, raceKey, date, venue, raceNum, raceName, type, combo, amount, payout, hit, note }]
  data: null,
  races: {},
  history: [],
  weekend: { days: [], venues: [] },
  loadedFrom: ''
};

try {
  const savedPins = localStorage.getItem('keiba_lab_pins_v1');
  if (savedPins) state.pinnedIds = new Set(JSON.parse(savedPins));
} catch (_) {}

function savePins() {
  try {
    localStorage.setItem('keiba_lab_pins_v1', JSON.stringify([...state.pinnedIds]));
  } catch (_) {}
}

function loadUserBetsFromStorage(defaultBets = []) {
  try {
    const raw = localStorage.getItem('keiba_lab_user_bets_v1');
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        state.userBets = parsed;
        return;
      }
    }
  } catch (_) {}
  state.userBets = Array.isArray(defaultBets) ? defaultBets.map(b => ({ ...b })) : [];
  saveUserBets();
}

function saveUserBets() {
  try {
    localStorage.setItem('keiba_lab_user_bets_v1', JSON.stringify(state.userBets));
  } catch (_) {}
}

function makeRaceKey(dateStr, venue, raceNum) {
  return `${dateStr}-${venue}-${Number(raceNum)}`;
}

function getUserBetsForRace(dateStr, venue, raceNum) {
  const key = makeRaceKey(dateStr, venue, raceNum);
  return state.userBets.filter(b => b.raceKey === key);
}

function getUserHitForRace(dateStr, venue, raceNum) {
  const bets = getUserBetsForRace(dateStr, venue, raceNum);
  if (bets.length === 0) return null; // 未購入
  return bets.some(b => Boolean(b.hit) || Number(b.payout) > 0);
}

function getAiHistoryForRace(dateStr, venue, raceNum) {
  return state.history.find(
    h => String(h.date) === String(dateStr) && String(h.venue) === String(venue) && Number(h.raceNum) === Number(raceNum)
  ) || null;
}

function getAiHitForRace(race) {
  if (!race) return null;
  if (typeof race.aiHit === 'boolean') return race.aiHit;
  const h = getAiHistoryForRace(race.date, race.venue, race.raceNum);
  return h ? Boolean(h.hit) : null;
}

function computeUserStats() {
  const byRace = new Map();
  for (const b of state.userBets) {
    const k = b.raceKey || makeRaceKey(b.date, b.venue, b.raceNum);
    if (!byRace.has(k)) {
      byRace.set(k, { stake: 0, payout: 0, hit: false, count: 0 });
    }
    const g = byRace.get(k);
    g.stake += Number(b.amount) || 0;
    g.payout += Number(b.payout) || 0;
    if (b.hit || Number(b.payout) > 0) g.hit = true;
    g.count += 1;
  }
  const races = byRace.size;
  let hits = 0;
  let stake = 0;
  let payout = 0;
  for (const g of byRace.values()) {
    if (g.hit) hits += 1;
    stake += g.stake;
    payout += g.payout;
  }
  const roi = stake > 0 ? (payout / stake) * 100 : 0;
  const hitRate = races > 0 ? (hits / races) * 100 : 0;
  return {
    races,
    tickets: state.userBets.length,
    hits,
    stake,
    payout,
    profit: payout - stake,
    roi,
    hitRate
  };
}

function renderHitBadges(aiHit, userHit, compact = false) {
  const parts = [];
  if (aiHit === true) {
    parts.push(
      compact
        ? `<span class="px-1 py-0.2 rounded text-[9px] font-extrabold badge-ai-hit">AI◎</span>`
        : `<span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-extrabold badge-ai-hit">AI的中</span>`
    );
  }
  if (userHit === true) {
    parts.push(
      compact
        ? `<span class="px-1 py-0.2 rounded text-[9px] font-extrabold badge-user-hit">俺◎</span>`
        : `<span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-extrabold badge-user-hit">オレ的中</span>`
    );
  }
  return parts.join(' ');
}

// Chart.js インスタンス管理
let profitChartInstance = null;
let confidenceChartInstance = null;
let venueChartInstance = null;
let conditionChartInstance = null;

// =========================================================================
// 1. HELPERS
// =========================================================================
function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add('hidden'), 2400);
}

function copyText(text, successMsg) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => showToast(successMsg))
      .catch(() => fallbackCopy(text, successMsg));
  } else {
    fallbackCopy(text, successMsg);
  }
}

function fallbackCopy(text, successMsg) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand('copy');
    showToast(successMsg);
  } catch (_) {
    showToast('コピーに失敗しました');
  }
  document.body.removeChild(ta);
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function markClass(mark) {
  if (mark === '◎') return 'mark-honmei';
  if (mark === '○') return 'mark-taikou';
  if (mark === '▲') return 'mark-tanana';
  if (mark === '☆') return 'mark-ana';
  return 'mark-renshita';
}

function confBadge(conf, compact = false) {
  const map = {
    S: 'bg-rose-100 text-rose-800 border-rose-200',
    A: 'bg-amber-100 text-amber-800 border-amber-200',
    B: 'bg-sky-100 text-sky-800 border-sky-200',
    C: 'bg-slate-100 text-slate-600 border-slate-200'
  };
  const label = compact ? conf : `自信度 ${conf}`;
  return `<span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-extrabold border ${map[conf] || map.C}">${label}</span>`;
}

function gradeBadge(grade) {
  if (grade === 'G1') return `<span class="px-1.5 py-0.5 rounded text-[11px] font-extrabold bg-blue-700 text-white">G1</span>`;
  if (grade === 'G2') return `<span class="px-1.5 py-0.5 rounded text-[11px] font-extrabold bg-rose-600 text-white">G2</span>`;
  if (grade === 'G3') return `<span class="px-1.5 py-0.5 rounded text-[11px] font-extrabold bg-emerald-600 text-white">G3</span>`;
  if (grade === 'L' || grade === 'OP') return `<span class="px-1.5 py-0.5 rounded text-[11px] font-extrabold bg-amber-600 text-white">${grade}</span>`;
  if (grade === '特別') return `<span class="px-1.5 py-0.5 rounded text-[11px] font-bold bg-slate-700 text-white">特別</span>`;
  return `<span class="px-1.5 py-0.5 rounded text-[11px] font-semibold bg-slate-200 text-slate-700">平場</span>`;
}

function getMaxEv(race) {
  if (!race || !Array.isArray(race.horses) || race.horses.length === 0) return 0;
  return Math.max(...race.horses.map(h => Number(h.ev) || 0));
}

function isSpotlightRace(race) {
  if (!race) return false;
  return race.confidence === 'S' || race.confidence === 'A' || getMaxEv(race) >= 1.25;
}

function formatDateTimeJst(iso) {
  if (!iso) return '--';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${y}/${m}/${day} ${hh}:${mm}`;
}

function monthsDiffFromReference(dateStr, refIso) {
  const d = new Date(dateStr);
  const ref = refIso ? new Date(refIso) : new Date();
  if (Number.isNaN(d.getTime()) || Number.isNaN(ref.getTime())) return 0;
  return Math.max(0, (ref.getTime() - d.getTime()) / (1000 * 60 * 60 * 24 * 30.4375));
}

function getVenueMeta(venueName) {
  return state.weekend.venues.find(v => v.name === venueName) || {
    name: venueName,
    turfCondition: '良',
    dirtCondition: '良',
    cushion: '--'
  };
}

function scoreBarColor(val) {
  if (val >= 88) return 'bg-emerald-600';
  if (val >= 80) return 'bg-teal-500';
  if (val >= 72) return 'bg-amber-500';
  return 'bg-slate-400';
}

// =========================================================================
// 2. DATA LOADING (./data/keiba_data.json)
// =========================================================================
async function loadKeibaData() {
  const candidates = ['./data/keiba_data.json', '../data/keiba_data.json'];
  let lastErr = null;
  for (const url of candidates) {
    try {
      const res = await fetch(`${url}?t=${Date.now()}`, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      applyDataset(json, url);
      return true;
    } catch (err) {
      lastErr = err;
    }
  }
  const banner = document.getElementById('load-error-banner');
  banner.classList.remove('hidden');
  banner.innerHTML = `
    <strong>JSONデータの自動読込に失敗しました。</strong>
    ローカルファイルを直接開いている場合は簡易HTTPサーバー経由で開くか、「データ連携・仕様」タブから <code>keiba_data.json</code> を選択してください。
    <span class="block mt-1 text-xs opacity-80">詳細: ${escapeHtml(lastErr?.message || 'Unknown error')}</span>
  `;
  document.getElementById('data-mode-badge').textContent = 'データ未読込';
  return false;
}

function applyDataset(parsed, sourceLabel) {
  state.data = parsed;
  state.races = parsed.races && typeof parsed.races === 'object' ? parsed.races : {};
  state.history = Array.isArray(parsed.history) ? parsed.history : [];
  state.weekend = parsed.weekend || {
    days: [
      { key: 'sat', label: '土曜', date: '' },
      { key: 'sun', label: '日曜', date: '' }
    ],
    venues: ['東京', '京都', '新潟'].map(name => ({
      name, turfCondition: '良', dirtCondition: '良', cushion: '--'
    }))
  };
  state.loadedFrom = sourceLabel;
  loadUserBetsFromStorage(parsed.defaultUserBets || []);

  // デフォルト選択がデータに存在しない場合は先頭レースにフォールバック
  if (!state.races[`${state.day}-${state.venue}-${state.raceNum}`]) {
    const preferred = state.races['sun-東京-12'] || state.races['sun-東京-11'] || Object.values(state.races)[0];
    if (preferred) {
      state.day = preferred.day;
      state.venue = preferred.venue;
      state.raceNum = preferred.raceNum;
    }
  }

  document.getElementById('load-error-banner').classList.add('hidden');
  renderTopStatus();
  renderHeroKpis();
  renderCurrentTab();
}

function renderTopStatus() {
  const modeBadge = document.getElementById('data-mode-badge');
  const isLive = state.data?.mode === 'live';
  if (isLive) {
    modeBadge.textContent = 'LIVE予想データ';
    modeBadge.className = 'inline-flex items-center px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-bold border border-emerald-400/30 shrink-0';
  } else {
    modeBadge.textContent = 'サンプルデータ表示中';
    modeBadge.className = 'inline-flex items-center px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 font-bold border border-amber-400/30 shrink-0';
  }

  document.getElementById('data-updated-at').textContent = `更新: ${formatDateTimeJst(state.data?.updatedAt)}`;
  const modelTag = document.getElementById('hero-model-tag');
  if (state.data?.modelInfo?.version) {
    modelTag.textContent = `v${state.data.modelInfo.version}`;
  }
}

// =========================================================================
// 3. HERO KPIs
// =========================================================================
function renderHeroKpis() {
  const total = state.history.length;
  const invested = state.history.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
  const returned = state.history.reduce((s, r) => s + (Number(r.payout) || 0), 0);
  const hits = state.history.filter(r => r.hit).length;
  const roi = invested > 0 ? (returned / invested) * 100 : 0;
  const hitRate = total > 0 ? (hits / total) * 100 : 0;
  const profit = returned - invested;

  document.getElementById('hero-roi').textContent = `${roi.toFixed(1)}%`;
  document.getElementById('hero-roi-sub').textContent = `的中 ${hits} / ${total} R`;
  document.getElementById('hero-hit').textContent = `的中率 ${hitRate.toFixed(1)}%`;

  const profitEl = document.getElementById('hero-profit');
  profitEl.textContent = `${profit >= 0 ? '+' : ''}${profit.toLocaleString()}円`;
  profitEl.className = `mt-0.5 text-lg sm:text-xl font-extrabold tabular-nums whitespace-nowrap leading-tight ${profit >= 0 ? 'text-emerald-300' : 'text-rose-300'}`;

  // オレ（マイ戦績）KPI
  const u = computeUserStats();
  document.getElementById('hero-user-roi').textContent = u.stake > 0 ? `${u.roi.toFixed(1)}%` : '--%';
  document.getElementById('hero-user-sub').textContent = `的中 ${u.hits} / ${u.races} R`;
  const uProfitEl = document.getElementById('hero-user-profit');
  uProfitEl.textContent = u.stake > 0 ? `${u.profit >= 0 ? '+' : ''}${u.profit.toLocaleString()}円` : '未入力';
  uProfitEl.className = `mt-0.5 text-lg sm:text-xl font-extrabold tabular-nums whitespace-nowrap leading-tight ${u.stake === 0 ? 'text-slate-300' : u.profit >= 0 ? 'text-sky-300' : 'text-rose-300'}`;

  const allRaces = Object.values(state.races);
  const strongCount = allRaces.filter(r => r.confidence === 'S' || r.confidence === 'A').length;
  document.getElementById('hero-weekly-sub').textContent = `今週 ${allRaces.length}R (勝負${strongCount}R)`;
  document.getElementById('pin-count-badge').textContent = `${state.pinnedIds.size}件`;
}

// =========================================================================
// 4. TAB 1: PREDICTIONS
// =========================================================================
function renderSpotlightBar() {
  document.querySelectorAll('.spot-scope-btn').forEach(btn => {
    const active = btn.dataset.spotScope === state.spotlightScope;
    btn.className = `spot-scope-btn px-2.5 py-1 rounded-md font-bold transition ${active ? 'bg-emerald-600 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'}`;
  });

  const bar = document.getElementById('spotlight-bar');
  const candidates = Object.values(state.races)
    .filter(r => state.spotlightScope === 'all' || r.day === state.day)
    .filter(r => r.confidence === 'S' || r.confidence === 'A' || getMaxEv(r) >= 1.20)
    .sort((a, b) => {
      const rank = { S: 3, A: 2, B: 1, C: 0 };
      if (rank[b.confidence] !== rank[a.confidence]) return rank[b.confidence] - rank[a.confidence];
      return getMaxEv(b) - getMaxEv(a);
    })
    .slice(0, 14);

  if (candidates.length === 0) {
    bar.innerHTML = `<div class="text-xs text-slate-400 py-1">該当する勝負候補レースはありません。</div>`;
    return;
  }

  bar.innerHTML = candidates.map(r => {
    const isCurrent = r.day === state.day && r.venue === state.venue && r.raceNum === state.raceNum;
    const top = r.horses[0];
    const maxEv = getMaxEv(r);
    const dayTag = r.day === 'sat' ? '土' : '日';
    const confCls = r.confidence === 'S'
      ? 'bg-rose-500 text-white'
      : r.confidence === 'A'
        ? 'bg-amber-400 text-slate-950'
        : 'bg-emerald-500/20 text-emerald-300';

    return `
      <button
        data-jump-day="${r.day}"
        data-jump-venue="${r.venue}"
        data-jump-rnum="${r.raceNum}"
        class="spotlight-jump-btn shrink-0 text-left rounded-lg px-2.5 py-2 border transition min-w-[168px] ${isCurrent ? 'bg-emerald-800/90 border-emerald-400 ring-1 ring-emerald-400' : 'bg-slate-800/80 border-slate-700 hover:border-emerald-500 hover:bg-slate-800'}"
      >
        <div class="flex items-center justify-between gap-1.5">
          <span class="text-[11px] font-extrabold text-white tabular-nums">${dayTag} ${r.venue}${r.raceNum}R</span>
          <span class="px-1.5 py-0.2 rounded text-[10px] font-extrabold ${confCls}">${r.confidence}</span>
        </div>
        <div class="text-[11px] text-slate-200 font-bold truncate mt-0.5">${escapeHtml(r.name)}</div>
        <div class="flex items-center justify-between gap-2 mt-1 text-[10px] tabular-nums">
          <span class="text-slate-300 truncate">◎${top ? `${top.num} ${escapeHtml(top.name)}` : '--'}</span>
          <span class="font-extrabold text-amber-300 shrink-0">EV ${maxEv.toFixed(2)}</span>
        </div>
      </button>
    `;
  }).join('');

  bar.querySelectorAll('.spotlight-jump-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.day = btn.dataset.jumpDay;
      state.venue = btn.dataset.jumpVenue;
      state.raceNum = Number(btn.dataset.jumpRnum);
      state.raceFilter = 'all';
      renderPredictions();
    });
  });
}

function renderControlButtons() {
  const dayBox = document.getElementById('day-buttons');
  dayBox.innerHTML = `<span class="text-[11px] font-bold text-slate-500 mr-1">開催日</span>` +
    state.weekend.days.map(d => {
      const active = d.key === state.day;
      return `<button data-day="${d.key}" class="day-btn px-3 py-1.5 rounded-lg text-xs font-bold border transition tabular-nums ${active ? 'bg-emerald-800 text-white border-emerald-800' : 'bg-slate-100 text-slate-700 border-slate-200 hover:bg-slate-200'}">${escapeHtml(d.label)}</button>`;
    }).join('');

  const venueBox = document.getElementById('venue-buttons');
  venueBox.innerHTML = `<span class="text-[11px] font-bold text-slate-500 mr-1">開催場</span>` +
    state.weekend.venues.map(v => {
      const active = v.name === state.venue;
      return `<button data-venue="${v.name}" class="venue-btn px-3 py-1.5 rounded-lg text-xs font-bold border transition ${active ? 'bg-emerald-800 text-white border-emerald-800' : 'bg-slate-100 text-slate-700 border-slate-200 hover:bg-slate-200'}">${escapeHtml(v.name)} <span class="font-normal opacity-80">芝:${escapeHtml(v.turfCondition)}/ダ:${escapeHtml(v.dirtCondition)}</span></button>`;
    }).join('');

  dayBox.querySelectorAll('.day-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.day = btn.dataset.day;
      renderPredictions();
    });
  });
  venueBox.querySelectorAll('.venue-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.venue = btn.dataset.venue;
      renderPredictions();
    });
  });

  document.querySelectorAll('.rfilter-btn').forEach(btn => {
    const active = btn.dataset.rfilter === state.raceFilter;
    btn.className = `rfilter-btn px-2.5 py-1 rounded-md text-xs font-bold transition ${active ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`;
  });
}

function getVenueRacesWithMatch() {
  const list = [];
  for (let r = 1; r <= 12; r++) {
    const race = state.races[`${state.day}-${state.venue}-${r}`];
    if (!race) continue;
    let matches = true;
    if (state.raceFilter === 'high') matches = (race.confidence === 'S' || race.confidence === 'A');
    if (state.raceFilter === 'value') matches = getMaxEv(race) >= 1.20;
    if (state.raceFilter === 'main') matches = ['G1', 'G2', 'G3', 'L', 'OP', '特別'].includes(race.grade);
    if (state.raceFilter === 'pinned') matches = state.pinnedIds.has(race.id);
    list.push({ race, matches });
  }
  return list;
}

function moveRaceBy(delta) {
  const matching = getVenueRacesWithMatch().filter(x => x.matches).map(x => x.race.raceNum);
  if (matching.length === 0) return;
  const idx = matching.indexOf(state.raceNum);
  const nextIdx = idx === -1 ? 0 : (idx + delta + matching.length) % matching.length;
  state.raceNum = matching[nextIdx];
  renderPredictions();
}

function renderPredictions() {
  renderSpotlightBar();
  renderControlButtons();

  const venueRaces = getVenueRacesWithMatch();
  const matchingRaces = venueRaces.filter(x => x.matches);
  if (matchingRaces.length > 0 && !matchingRaces.some(x => x.race.raceNum === state.raceNum)) {
    state.raceNum = matchingRaces[0].race.raceNum;
  }

  const grid = document.getElementById('race-grid');
  grid.innerHTML = venueRaces.map(({ race, matches }) => {
    const isSelected = race.raceNum === state.raceNum && matches;
    const isPinned = state.pinnedIds.has(race.id);
    const dimClass = matches ? '' : 'opacity-30 pointer-events-none';
    const pillClass = isSelected
      ? 'race-pill-active'
      : 'bg-slate-50 hover:bg-emerald-50 text-slate-800 border-slate-200';
    const confColor = race.confidence === 'S' ? 'text-rose-600' : race.confidence === 'A' ? 'text-amber-600' : 'text-slate-400';
    const aiHit = getAiHitForRace(race);
    const userHit = getUserHitForRace(race.date, race.venue, race.raceNum);
    const hitMini = renderHitBadges(aiHit, userHit, true);

    return `
      <button data-rnum="${race.raceNum}" class="race-pill-btn ${pillClass} ${dimClass} border rounded-lg px-2 py-1.5 text-left transition flex flex-col justify-between">
        <div class="flex items-center justify-between w-full tabular-nums">
          <span class="font-extrabold text-xs sm:text-sm">${race.raceNum}R</span>
          <span class="text-[10px] font-extrabold ${isSelected ? 'text-amber-300' : confColor}">${isPinned ? '★' : ''}${race.confidence}</span>
        </div>
        <div class="text-[10px] truncate mt-0.5 tabular-nums ${isSelected ? 'text-emerald-100' : 'text-slate-500'}">
          ${race.grade !== '平場' ? `${race.grade} ` : ''}${race.surface}${race.distance}
        </div>
        ${hitMini ? `<div class="flex items-center gap-1 mt-1">${hitMini}</div>` : ''}
      </button>
    `;
  }).join('');

  grid.querySelectorAll('.race-pill-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.raceNum = Number(btn.dataset.rnum);
      renderPredictions();
    });
  });

  const container = document.getElementById('race-detail-container');
  if (matchingRaces.length === 0) {
    container.innerHTML = `
      <div class="bg-white rounded-xl border border-slate-200 p-8 text-center text-slate-500 text-sm">
        この条件に一致するレースはありません。フィルタを「全12R」に戻すか、別の開催場を選んでください。
      </div>`;
    return;
  }

  const race = state.races[`${state.day}-${state.venue}-${state.raceNum}`];
  const isPinned = state.pinnedIds.has(race.id);
  const venueMeta = getVenueMeta(race.venue);
  const maxEv = getMaxEv(race);
  const aiHit = getAiHitForRace(race);
  const userHit = getUserHitForRace(race.date, race.venue, race.raceNum);
  const headerHitBadges = renderHitBadges(aiHit, userHit, false);
  const raceUserBets = getUserBetsForRace(race.date, race.venue, race.raceNum);
  const userStakeTotal = raceUserBets.reduce((s, b) => s + (Number(b.amount) || 0), 0);
  const userPayoutTotal = raceUserBets.reduce((s, b) => s + (Number(b.payout) || 0), 0);
  const userDiffTotal = userPayoutTotal - userStakeTotal;
  const raceResultBanner = race.resultSummary
    ? `<div class="mt-2 inline-flex flex-wrap items-center gap-2 px-2.5 py-1 rounded-md bg-white/10 border border-white/15 text-[11px] text-amber-200 tabular-nums">
         <span class="font-extrabold text-white">確定結果:</span>
         <span>${escapeHtml(race.resultSummary)}</span>
       </div>`
    : '';

  container.innerHTML = `
    <!-- Race Detail Header + Horse Table Card -->
    <div class="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
      <div class="bg-slate-900 text-white px-4 sm:px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="text-xs font-extrabold px-2 py-0.5 rounded bg-emerald-700 text-white tabular-nums">${escapeHtml(race.venue)} ${race.raceNum}R</span>
            ${gradeBadge(race.grade)}
            ${confBadge(race.confidence)}
            ${headerHitBadges}
            <span class="text-xs text-slate-300 tabular-nums">${escapeHtml(race.time)} 発走</span>
            ${maxEv >= 1.20 ? `<span class="px-2 py-0.5 rounded text-[11px] font-extrabold bg-amber-400/20 text-amber-300 border border-amber-400/30 tabular-nums">最高EV ${maxEv.toFixed(2)}</span>` : ''}
          </div>
          <h2 class="text-lg sm:text-xl font-extrabold tracking-tight truncate">${escapeHtml(race.name)}</h2>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] sm:text-xs text-slate-300 tabular-nums">
            <span>コース: <strong class="text-white">${escapeHtml(race.surface)} ${race.distance}m</strong></span>
            <span>馬場: <strong class="text-amber-300">${escapeHtml(race.condition)}</strong></span>
            <span>クッション値: <strong class="text-white">${escapeHtml(venueMeta.cushion)}</strong></span>
            <span class="px-2 py-0.5 rounded bg-white/10 text-emerald-200">${escapeHtml(race.analysisMode)}</span>
          </div>
          ${raceResultBanner}
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <button id="pin-race-btn" class="px-3 py-1.5 rounded-lg text-xs font-bold border transition ${isPinned ? 'bg-amber-400 text-slate-950 border-amber-400' : 'bg-white/10 text-white border-white/20 hover:bg-white/20'}">
            ${isPinned ? '★ ピン留め済み' : '☆ 注目に追加'}
          </button>
        </div>
      </div>

      <!-- High-Density Picks Table -->
      <div class="p-3.5 sm:p-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2.5">
          <h3 class="text-xs sm:text-sm font-extrabold text-slate-900">AI評価・予想印（4軸スコア可視化）</h3>
          <span class="text-[11px] text-slate-500 tabular-nums">期待値 1.20以上＝妙味ハイライト ／ 予想生成: ${formatDateTimeJst(race.predictedAt)}</span>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse text-xs sm:text-sm">
            <thead>
              <tr class="bg-slate-50 border-y border-slate-200 text-slate-600 text-[11px]">
                <th class="py-2 px-2 font-bold text-center w-10">印</th>
                <th class="py-2 px-2 font-bold text-center w-12">枠/番</th>
                <th class="py-2 px-2.5 font-bold">馬名 / 騎手</th>
                <th class="py-2 px-2.5 font-bold text-right">AI勝率</th>
                <th class="py-2 px-2.5 font-bold text-right">想定オッズ</th>
                <th class="py-2 px-2.5 font-bold text-right">期待値</th>
                <th class="py-2 px-2.5 font-bold hidden md:table-cell w-[280px]">4軸スコア（過去・場・馬場・調教）</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              ${race.horses.map(h => {
                const evHighlight = h.ev >= 1.20
                  ? 'bg-emerald-100 text-emerald-900 ring-1 ring-emerald-300'
                  : h.ev >= 1.10
                    ? 'bg-amber-100 text-amber-900'
                    : 'bg-slate-100 text-slate-600';
                const axes = [
                  { k: '過', v: h.scores.past },
                  { k: '場', v: h.scores.course },
                  { k: '馬', v: h.scores.track },
                  { k: '調', v: h.scores.training }
                ];
                return `
                  <tr class="hover:bg-emerald-50/40 transition">
                    <td class="py-2.5 px-2 text-center">
                      <span class="inline-flex items-center justify-center w-6 h-6 rounded-full text-xs font-extrabold ${markClass(h.mark)}">${escapeHtml(h.mark)}</span>
                    </td>
                    <td class="py-2.5 px-2 text-center">
                      <span class="inline-flex items-center justify-center w-7 h-6 rounded text-xs font-extrabold tabular-nums waku-${h.waku}">${h.num}</span>
                    </td>
                    <td class="py-2.5 px-2.5">
                      <div class="font-extrabold text-slate-900 leading-tight">${escapeHtml(h.name)}</div>
                      <div class="text-[11px] text-slate-500 mt-0.5">${escapeHtml(h.jockey)}${h.trainer ? ` <span class="text-slate-400">/ ${escapeHtml(h.trainer)}</span>` : ''}</div>
                    </td>
                    <td class="py-2.5 px-2.5 text-right font-bold text-slate-800 tabular-nums">${Number(h.winProb).toFixed(1)}%</td>
                    <td class="py-2.5 px-2.5 text-right font-semibold text-slate-600 tabular-nums">${Number(h.odds).toFixed(1)}倍</td>
                    <td class="py-2.5 px-2.5 text-right tabular-nums">
                      <span class="inline-block px-2 py-0.5 rounded text-xs font-extrabold ${evHighlight}">${Number(h.ev).toFixed(2)}</span>
                    </td>
                    <td class="py-2.5 px-2.5 hidden md:table-cell">
                      <div class="grid grid-cols-4 gap-2">
                        ${axes.map(ax => `
                          <div>
                            <div class="flex items-center justify-between text-[10px] tabular-nums mb-0.5">
                              <span class="text-slate-400 font-semibold">${ax.k}</span>
                              <span class="font-bold text-slate-700">${ax.v}</span>
                            </div>
                            <div class="mini-bar-track">
                              <div class="mini-bar-fill ${scoreBarColor(ax.v)}" style="width: ${Math.min(100, Math.max(0, ax.v))}%"></div>
                            </div>
                          </div>
                        `).join('')}
                      </div>
                    </td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Bottom Grid: 5-Axis Rationale + Virtual 1,000 JPY Ticket -->
    <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
      <div class="lg:col-span-2 bg-white rounded-xl border border-slate-200 shadow-xs p-4 space-y-3">
        <h3 class="text-xs sm:text-sm font-extrabold text-slate-900">AI予想の根拠（5軸チェック）</h3>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
          <div class="bg-slate-50 rounded-lg p-3 border border-slate-100">
            <div class="font-bold text-emerald-900 mb-1">1. 過去レース・タイム指数</div>
            <p class="text-slate-700 leading-relaxed">${escapeHtml(race.rationale.past)}</p>
          </div>
          <div class="bg-slate-50 rounded-lg p-3 border border-slate-100">
            <div class="font-bold text-emerald-900 mb-1">2. 競馬場・コース適性</div>
            <p class="text-slate-700 leading-relaxed">${escapeHtml(race.rationale.course)}</p>
          </div>
          <div class="bg-slate-50 rounded-lg p-3 border border-slate-100">
            <div class="font-bold text-emerald-900 mb-1">3. 馬場状態別成績</div>
            <p class="text-slate-700 leading-relaxed">${escapeHtml(race.rationale.track)}</p>
          </div>
          <div class="bg-slate-50 rounded-lg p-3 border border-slate-100">
            <div class="font-bold text-emerald-900 mb-1">4. 血統・騎手データ</div>
            <p class="text-slate-700 leading-relaxed">${escapeHtml(race.rationale.pedigree)}</p>
          </div>
        </div>
        <div class="bg-amber-50/80 rounded-lg p-3 border border-amber-200/80 text-xs">
          <div class="font-bold text-amber-950 mb-1">5. 調教・公開記事メモ（定性拡張枠）</div>
          <p class="text-amber-950/90 leading-relaxed">${escapeHtml(race.rationale.news)}</p>
        </div>
      </div>

      <!-- Virtual Bets Card -->
      <div class="bg-white rounded-xl border border-slate-200 shadow-xs p-4 flex flex-col justify-between gap-3">
        <div class="space-y-2.5">
          <div class="flex items-center justify-between">
            <h3 class="text-xs sm:text-sm font-extrabold text-slate-900 tabular-nums">推奨買い目（計 ${(race.bets || []).reduce((s, b) => s + (Number(b.amount) || 0), 0).toLocaleString()}円）</h3>
            <span class="text-[10px] font-bold text-slate-500 bg-slate-100 px-2 py-0.5 rounded">閲覧専用</span>
          </div>
          <p class="text-[11px] text-slate-500 leading-snug">戦績検証用の均等配分です。実購入はJRAアプリで手動入力してください。</p>
          <div class="space-y-2">
            ${race.bets.map(b => {
              const isTrifecta = String(b.type || '').includes('3連単') || String(b.type || '').includes('三連単');
              const cardCls = isTrifecta
                ? 'bg-rose-50/80 border-rose-200'
                : 'bg-emerald-50/70 border-emerald-200/70';
              const tagCls = isTrifecta
                ? 'text-white bg-rose-600'
                : 'text-emerald-950 bg-emerald-200/80';
              const retCls = isTrifecta ? 'text-rose-700' : 'text-emerald-800';
              return `
                <div class="flex items-center justify-between p-2.5 rounded-lg border ${cardCls}">
                  <div>
                    <span class="text-[10px] font-extrabold px-1.5 py-0.5 rounded ${tagCls}">${escapeHtml(b.type)}</span>
                    <div class="font-extrabold text-sm text-slate-900 mt-1 tabular-nums">${escapeHtml(b.combo)}</div>
                  </div>
                  <div class="text-right tabular-nums">
                    <div class="text-sm font-extrabold text-slate-900">${Number(b.amount).toLocaleString()}円</div>
                    <div class="text-[11px] ${retCls} font-semibold">想定 ${escapeHtml(b.expectedReturn)}</div>
                  </div>
                </div>
              `;
            }).join('')}
          </div>
        </div>

        <button id="copy-bet-btn" class="w-full py-2.5 px-4 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-bold transition">
          買い目メモをコピー（JRAアプリ入力用）
        </button>
      </div>
    </div>

    <!-- マイ馬券（自分の購入記録＆戦績入力） -->
    <div class="bg-white rounded-xl border-2 border-sky-600/30 shadow-xs p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-extrabold badge-user-hit">マイ馬券</span>
          <h3 class="text-xs sm:text-sm font-extrabold text-slate-900">自分が買った馬券を記録（このレース）</h3>
          ${userHit === true ? '<span class="px-2 py-0.5 rounded text-[11px] font-extrabold badge-user-hit">オレ的中</span>' : ''}
        </div>
        <div class="text-xs font-bold tabular-nums ${userStakeTotal === 0 ? 'text-slate-400' : userDiffTotal >= 0 ? 'text-sky-700' : 'text-rose-600'}">
          ${userStakeTotal > 0
            ? `投資 ${userStakeTotal.toLocaleString()}円 ／ 払戻 ${userPayoutTotal.toLocaleString()}円（収支 ${userDiffTotal >= 0 ? '+' : ''}${userDiffTotal.toLocaleString()}円）`
            : 'このレースの購入記録なし'}
        </div>
      </div>

      ${raceUserBets.length > 0 ? `
        <div class="space-y-1.5">
          ${raceUserBets.map(b => {
            const bHit = Boolean(b.hit) || Number(b.payout) > 0;
            return `
              <div class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-lg border ${bHit ? 'bg-sky-50 border-sky-300' : 'bg-slate-50 border-slate-200'} text-xs">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="px-1.5 py-0.5 rounded font-extrabold bg-slate-800 text-white text-[10px]">${escapeHtml(b.type)}</span>
                  <span class="font-extrabold text-slate-900 tabular-nums">${escapeHtml(b.combo)}</span>
                  ${bHit ? '<span class="px-1.5 py-0.5 rounded text-[10px] font-extrabold badge-user-hit">的中</span>' : ''}
                  ${b.note ? `<span class="text-slate-500">${escapeHtml(b.note)}</span>` : ''}
                </div>
                <div class="flex items-center gap-3 tabular-nums">
                  <span class="text-slate-700">購入 <strong>${Number(b.amount).toLocaleString()}円</strong></span>
                  <span class="${Number(b.payout) > 0 ? 'text-sky-700 font-extrabold' : 'text-slate-400'}">払戻 ${Number(b.payout).toLocaleString()}円</span>
                  <button data-del-bet="${escapeHtml(b.id)}" class="del-user-bet-btn text-slate-400 hover:text-rose-600 font-bold px-1" title="削除">&times;</button>
                </div>
              </div>
            `;
          }).join('')}
        </div>
      ` : ''}

      <form id="user-bet-form" class="grid grid-cols-2 sm:grid-cols-6 gap-2 pt-2 border-t border-slate-100 text-xs">
        <select id="ub-type" class="px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white font-semibold">
          <option value="三連複">三連複</option>
          <option value="単勝">単勝</option>
          <option value="複勝">複勝</option>
          <option value="馬連">馬連</option>
          <option value="ワイド">ワイド</option>
          <option value="馬単">馬単</option>
          <option value="三連単">三連単</option>
          <option value="その他">その他</option>
        </select>
        <input id="ub-combo" type="text" required placeholder="買い目 (例: 8-9-16)" class="px-2.5 py-1.5 border border-slate-300 rounded-lg tabular-nums" />
        <input id="ub-amount" type="number" min="100" step="100" required value="300" placeholder="購入額(円)" class="px-2.5 py-1.5 border border-slate-300 rounded-lg tabular-nums" />
        <input id="ub-payout" type="number" min="0" step="10" value="0" placeholder="払戻額(円)" class="px-2.5 py-1.5 border border-slate-300 rounded-lg tabular-nums" />
        <input id="ub-note" type="text" placeholder="メモ (任意)" class="px-2.5 py-1.5 border border-slate-300 rounded-lg" />
        <button type="submit" class="px-3 py-1.5 rounded-lg bg-sky-700 hover:bg-sky-800 text-white font-bold transition">
          + 馬券を記録
        </button>
      </form>
    </div>

    ${Array.isArray(race.fullResults) && race.fullResults.length > 0 ? (() => {
      const markByNum = new Map((race.horses || []).map(h => [Number(h.num), h.mark]));
      const rankBadge = (rk) => {
        if (rk === 1) return '<span class="inline-flex items-center justify-center w-6 h-6 rounded-full bg-amber-400 text-slate-950 font-extrabold text-xs">1</span>';
        if (rk === 2) return '<span class="inline-flex items-center justify-center w-6 h-6 rounded-full bg-slate-300 text-slate-900 font-extrabold text-xs">2</span>';
        if (rk === 3) return '<span class="inline-flex items-center justify-center w-6 h-6 rounded-full bg-amber-700 text-white font-extrabold text-xs">3</span>';
        return `<span class="font-bold text-slate-600 text-xs">${escapeHtml(rk)}</span>`;
      };
      return `
        <!-- 確定 払戻金＆全着順テーブル -->
        <div class="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <div class="px-4 py-3 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span class="px-2 py-0.5 rounded bg-slate-900 text-white text-[10px] font-extrabold">確定</span>
              <h3 class="text-xs sm:text-sm font-extrabold text-slate-900">払戻金＆全着順（全${race.fullResults.length}頭）</h3>
            </div>
            <span class="text-[11px] text-slate-500 tabular-nums">${escapeHtml(race.resultSummary || '')}</span>
          </div>
          ${Array.isArray(race.payouts) && race.payouts.length > 0 ? `
            <div class="p-3.5 sm:p-4 bg-emerald-50/40 border-b border-slate-200">
              <div class="text-[11px] font-extrabold text-emerald-950 mb-2">確定 払戻金（100円あたり）</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs tabular-nums">
                ${race.payouts.map(p => `
                  <div class="bg-white rounded-lg border border-slate-200 p-2.5 flex flex-col gap-1">
                    <div class="text-[10px] font-extrabold text-emerald-900 bg-emerald-100/80 px-1.5 py-0.5 rounded self-start">${escapeHtml(p.type)}</div>
                    ${(p.entries || []).map(e => `
                      <div class="flex items-center justify-between gap-2">
                        <span class="font-extrabold text-slate-900">${escapeHtml(e.combo)}</span>
                        <span class="text-right">
                          <strong class="text-emerald-800">${Number(e.payout).toLocaleString()}円</strong>
                          ${e.popularity ? `<span class="text-[10px] text-slate-400 ml-0.5">${escapeHtml(e.popularity)}</span>` : ''}
                        </span>
                      </div>
                    `).join('')}
                  </div>
                `).join('')}
              </div>
            </div>
          ` : ''}
          <div class="overflow-x-auto">
            <table class="w-full text-left border-collapse text-xs">
              <thead>
                <tr class="bg-slate-50/70 border-b border-slate-200 text-slate-600 text-[11px]">
                  <th class="py-2 px-2.5 text-center font-bold w-12">着順</th>
                  <th class="py-2 px-2 text-center font-bold w-12">枠/番</th>
                  <th class="py-2 px-2.5 font-bold">馬名 / 性齢・調教師</th>
                  <th class="py-2 px-2 text-center font-bold">印</th>
                  <th class="py-2 px-2.5 font-bold">騎手 / 斤量</th>
                  <th class="py-2 px-2.5 text-right font-bold">タイム / 着差</th>
                  <th class="py-2 px-2.5 text-right font-bold hidden sm:table-cell">上がり3F</th>
                  <th class="py-2 px-2.5 text-right font-bold">オッズ (人気)</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100 tabular-nums">
                ${race.fullResults.map(fr => {
                  const m = markByNum.get(Number(fr.num)) || '';
                  const rowTint = fr.rank === 1 ? 'bg-amber-50/50' : fr.rank === 2 ? 'bg-slate-50/70' : fr.rank === 3 ? 'bg-orange-50/30' : '';
                  return `
                    <tr class="${rowTint} hover:bg-emerald-50/30 transition">
                      <td class="py-2 px-2.5 text-center">${rankBadge(fr.rank)}</td>
                      <td class="py-2 px-2 text-center">
                        <span class="inline-flex items-center justify-center w-6 h-5 rounded text-[11px] font-extrabold waku-${fr.waku}">${fr.num}</span>
                      </td>
                      <td class="py-2 px-2.5">
                        <div class="font-bold text-slate-900">${escapeHtml(fr.name)}</div>
                        <div class="text-[10px] text-slate-500">${escapeHtml(fr.sexAge)}${fr.trainer ? ` / ${escapeHtml(fr.trainer)}` : ''}${fr.horseWeight ? ` (${escapeHtml(fr.horseWeight)})` : ''}</div>
                      </td>
                      <td class="py-2 px-2 text-center">
                        ${m ? `<span class="inline-flex items-center justify-center w-5 h-5 rounded-full text-[10px] font-extrabold ${markClass(m)}">${escapeHtml(m)}</span>` : '<span class="text-slate-300">-</span>'}
                      </td>
                      <td class="py-2 px-2.5">
                        <div class="font-semibold text-slate-800">${escapeHtml(fr.jockey)}</div>
                        <div class="text-[10px] text-slate-500">${escapeHtml(fr.weight)}kg</div>
                      </td>
                      <td class="py-2 px-2.5 text-right">
                        <div class="font-bold text-slate-900">${escapeHtml(fr.time || '-')}</div>
                        <div class="text-[10px] text-slate-500">${escapeHtml(fr.margin || (fr.rank === 1 ? '1着' : '-'))}</div>
                      </td>
                      <td class="py-2 px-2.5 text-right hidden sm:table-cell font-semibold text-slate-700">${escapeHtml(fr.last3f || '-')}</td>
                      <td class="py-2 px-2.5 text-right">
                        <span class="font-bold text-slate-800">${fr.odds != null ? Number(fr.odds).toFixed(1) + '倍' : '-'}</span>
                        <span class="text-[10px] text-slate-500">${fr.popularity != null ? `(${fr.popularity}人)` : ''}</span>
                      </td>
                    </tr>
                  `;
                }).join('')}
              </tbody>
            </table>
          </div>
        </div>
      `;
    })() : ''}
  `;

  document.getElementById('user-bet-form').addEventListener('submit', e => {
    e.preventDefault();
    const type = document.getElementById('ub-type').value;
    const combo = document.getElementById('ub-combo').value.trim();
    const amount = Math.max(100, Number(document.getElementById('ub-amount').value) || 0);
    const payout = Math.max(0, Number(document.getElementById('ub-payout').value) || 0);
    const note = document.getElementById('ub-note').value.trim();
    if (!combo) return;

    state.userBets.push({
      id: `ub-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      raceKey: makeRaceKey(race.date, race.venue, race.raceNum),
      date: race.date,
      venue: race.venue,
      raceNum: race.raceNum,
      raceName: race.name,
      type,
      combo,
      amount,
      payout,
      hit: payout > 0,
      note
    });
    saveUserBets();
    renderHeroKpis();
    renderPredictions();
    showToast(`${race.venue}${race.raceNum}R のマイ馬券を記録しました`);
  });

  container.querySelectorAll('.del-user-bet-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const targetId = btn.dataset.delBet;
      state.userBets = state.userBets.filter(b => b.id !== targetId);
      saveUserBets();
      renderHeroKpis();
      renderPredictions();
      showToast('マイ馬券の記録を削除しました');
    });
  });

  document.getElementById('pin-race-btn').addEventListener('click', () => {
    if (state.pinnedIds.has(race.id)) {
      state.pinnedIds.delete(race.id);
      showToast(`${race.venue}${race.raceNum}R のピン留めを解除しました`);
    } else {
      state.pinnedIds.add(race.id);
      showToast(`${race.venue}${race.raceNum}R を注目レースにピン留めしました`);
    }
    savePins();
    renderHeroKpis();
    renderPredictions();
  });

  document.getElementById('copy-bet-btn').addEventListener('click', () => {
    const top = race.horses[0];
    const lines = [
      `【${race.venue}${race.raceNum}R ${race.name}】自信度${race.confidence}`,
      top ? `◎ ${top.num} ${top.name} (AI勝率${top.winProb}% / EV ${top.ev})` : '',
      ...race.bets.map(b => `${b.type}: ${b.combo} (${b.amount}円)`)
    ].filter(Boolean).join('\n');
    copyText(lines, 'JRAアプリ入力用の買い目メモをコピーしました');
  });
}

// =========================================================================
// 5. TAB 2: STATS DASHBOARD
// =========================================================================
function getFilteredHistoryForStats() {
  const refIso = state.data?.updatedAt;
  return state.history.filter(r => {
    const mDiff = typeof r.monthsAgo === 'number' ? r.monthsAgo : monthsDiffFromReference(r.date, refIso);
    if (state.statsPeriod === '1m' && mDiff > 1.05) return false;
    if (state.statsPeriod === '3m' && mDiff > 3.1) return false;
    if (state.statsBetType !== 'all' && r.betType !== state.statsBetType) return false;
    return true;
  });
}

function renderStats() {
  document.querySelectorAll('.period-btn').forEach(btn => {
    const active = btn.dataset.period === state.statsPeriod;
    btn.className = `period-btn px-3 py-1.5 rounded-lg text-xs font-bold transition ${active ? 'bg-emerald-800 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`;
  });
  document.querySelectorAll('.bettype-btn').forEach(btn => {
    const active = btn.dataset.bettype === state.statsBetType;
    btn.className = `bettype-btn px-3 py-1.5 rounded-lg text-xs font-bold transition ${active ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`;
  });

  const list = getFilteredHistoryForStats();
  const count = list.length;
  const invested = list.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
  const returned = list.reduce((s, r) => s + (Number(r.payout) || 0), 0);
  const hits = list.filter(r => r.hit).length;
  const roi = invested > 0 ? (returned / invested) * 100 : 0;
  const hitRate = count > 0 ? (hits / count) * 100 : 0;
  const profit = returned - invested;

  document.getElementById('stat-roi').textContent = `${roi.toFixed(1)}%`;
  document.getElementById('stat-hit').textContent = `${hitRate.toFixed(1)}%`;
  document.getElementById('stat-count').textContent = `${count}R`;

  // AI vs オレ 比較パネル更新
  document.getElementById('cmp-ai-count').textContent = `${count}R`;
  document.getElementById('cmp-ai-roi').textContent = `${roi.toFixed(1)}%`;
  document.getElementById('cmp-ai-hit').textContent = `${hitRate.toFixed(1)}%`;
  const cmpAiProfit = document.getElementById('cmp-ai-profit');
  cmpAiProfit.textContent = `${profit >= 0 ? '+' : ''}${profit.toLocaleString()}円`;
  cmpAiProfit.className = `text-lg font-extrabold ${profit >= 0 ? 'text-emerald-700' : 'text-rose-600'}`;

  const u = computeUserStats();
  document.getElementById('cmp-user-count').textContent = `${u.races}R / ${u.tickets}点`;
  document.getElementById('cmp-user-roi').textContent = u.stake > 0 ? `${u.roi.toFixed(1)}%` : '--%';
  document.getElementById('cmp-user-hit').textContent = u.races > 0 ? `${u.hitRate.toFixed(1)}%` : '--%';
  const cmpUserProfit = document.getElementById('cmp-user-profit');
  cmpUserProfit.textContent = u.stake > 0 ? `${u.profit >= 0 ? '+' : ''}${u.profit.toLocaleString()}円` : '未入力';
  cmpUserProfit.className = `text-lg font-extrabold ${u.stake === 0 ? 'text-slate-400' : u.profit >= 0 ? 'text-sky-700' : 'text-rose-600'}`;
  document.getElementById('cmp-user-totals').textContent = `投資 ${u.stake.toLocaleString()}円 ／ 払戻 ${u.payout.toLocaleString()}円`;

  const vTitle = document.getElementById('verdict-title');
  const vDesc = document.getElementById('verdict-desc');
  if (count === 0) {
    vTitle.textContent = '該当データなし';
    vDesc.textContent = '別の期間または券種を選択してください。';
  } else if (roi >= 110) {
    vTitle.textContent = '◎ プラス収支圏内（勝負候補として実用レベル）';
    vDesc.textContent = `回収率 ${roi.toFixed(1)}%（収支 ${profit >= 0 ? '+' : ''}${profit.toLocaleString()}円）。自信度S・Aおよび得意条件に絞るとさらに安定します。`;
  } else if (roi >= 95) {
    vTitle.textContent = '○ 均衡ライン（条件厳選でプラス狙い）';
    vDesc.textContent = `回収率 ${roi.toFixed(1)}%。得意な開催場・自信度上位のレースに絞って活用するのが有効です。`;
  } else {
    vTitle.textContent = '△ 調整中（モデル改善・しきい値見直し推奨）';
    vDesc.textContent = `回収率 ${roi.toFixed(1)}%。特徴量または期待値しきい値の再検証が必要な水準です。`;
  }

  const badge = document.getElementById('chart-profit-badge');
  badge.textContent = `期間収支: ${profit >= 0 ? '+' : ''}${profit.toLocaleString()}円`;
  badge.className = `px-2.5 py-1 rounded-md text-xs font-bold tabular-nums ${profit >= 0 ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}`;

  // Chart 1: Cumulative Profit
  const chrono = [...list].sort((a, b) => a.date.localeCompare(b.date) || (a.raceNum - b.raceNum) || a.id.localeCompare(b.id));
  let cum = 0;
  const labels = chrono.map(r => `${r.date.slice(5)} ${r.venue}`);
  const values = chrono.map(r => {
    cum += ((Number(r.payout) || 0) - (Number(r.stake) || 1000));
    return cum;
  });

  if (profitChartInstance) profitChartInstance.destroy();
  profitChartInstance = new Chart(document.getElementById('profitChart'), {
    type: 'line',
    data: {
      labels,
      datasets: [{
        label: '累積収支（円）',
        data: values,
        borderColor: '#047857',
        backgroundColor: 'rgba(5, 150, 105, 0.12)',
        borderWidth: 2,
        pointRadius: 3,
        pointBackgroundColor: '#065f46',
        fill: true,
        tension: 0.2
      }]
    },
    options: {
      animation: { duration: 150 },
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        y: {
          grid: { color: '#e2e8f0' },
          ticks: { callback: v => `${v >= 0 ? '+' : ''}${Number(v).toLocaleString()}円` }
        },
        x: { grid: { display: false }, ticks: { maxRotation: 45, font: { size: 10 } } }
      }
    }
  });

  // Chart 2: Confidence ROI (S / A / B / C)
  const confLabels = ['S', 'A', 'B', 'C'];
  const confRois = confLabels.map(c => {
    const sub = list.filter(r => r.confidence === c);
    if (sub.length === 0) return 0;
    const inv = sub.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
    const ret = sub.reduce((s, r) => s + (Number(r.payout) || 0), 0);
    return Number(((ret / inv) * 100).toFixed(1));
  });

  if (confidenceChartInstance) confidenceChartInstance.destroy();
  confidenceChartInstance = new Chart(document.getElementById('confidenceChart'), {
    type: 'bar',
    data: {
      labels: confLabels.map(c => `自信度 ${c}`),
      datasets: [{
        label: '回収率 (%)',
        data: confRois,
        backgroundColor: confRois.map(v => v >= 100 ? '#059669' : '#94a3b8'),
        borderRadius: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        y: { beginAtZero: true, ticks: { callback: v => `${v}%` }, grid: { color: '#e2e8f0' } },
        x: { grid: { display: false } }
      }
    }
  });

  // Chart 3: Venue ROI
  const baseVenues = ['東京', '中山', '京都', '阪神', '中京', '新潟'];
  const extraVenues = [...new Set(list.map(r => r.venue))].filter(v => !baseVenues.includes(v));
  const venueNames = [...baseVenues, ...extraVenues];
  const venueRois = venueNames.map(v => {
    const sub = list.filter(r => r.venue === v);
    if (sub.length === 0) return 0;
    const inv = sub.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
    const ret = sub.reduce((s, r) => s + (Number(r.payout) || 0), 0);
    return Number(((ret / inv) * 100).toFixed(1));
  });

  if (venueChartInstance) venueChartInstance.destroy();
  venueChartInstance = new Chart(document.getElementById('venueChart'), {
    type: 'bar',
    data: {
      labels: venueNames,
      datasets: [{
        label: '回収率 (%)',
        data: venueRois,
        backgroundColor: venueRois.map(v => v >= 100 ? '#065f46' : '#94a3b8'),
        borderRadius: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        y: { beginAtZero: true, ticks: { callback: v => `${v}%` }, grid: { color: '#e2e8f0' } },
        x: { grid: { display: false } }
      }
    }
  });

  // Chart 4: Condition ROI
  const condDefs = [
    { label: '芝', fn: r => r.surface === '芝' },
    { label: 'ダート', fn: r => r.surface === 'ダート' },
    { label: '良馬場', fn: r => r.condition === '良' },
    { label: '道悪(稍〜重)', fn: r => r.condition !== '良' },
    { label: '重賞', fn: r => r.cls === '重賞' },
    { label: '特別・平場', fn: r => r.cls !== '重賞' }
  ];
  const condRois = condDefs.map(c => {
    const sub = list.filter(c.fn);
    if (sub.length === 0) return 0;
    const inv = sub.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
    const ret = sub.reduce((s, r) => s + (Number(r.payout) || 0), 0);
    return Number(((ret / inv) * 100).toFixed(1));
  });

  if (conditionChartInstance) conditionChartInstance.destroy();
  conditionChartInstance = new Chart(document.getElementById('conditionChart'), {
    type: 'bar',
    data: {
      labels: condDefs.map(c => c.label),
      datasets: [{
        label: '回収率 (%)',
        data: condRois,
        backgroundColor: condRois.map(v => v >= 100 ? '#d97706' : '#cbd5e1'),
        borderRadius: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        y: { beginAtZero: true, ticks: { callback: v => `${v}%` }, grid: { color: '#e2e8f0' } },
        x: { grid: { display: false } }
      }
    }
  });
}

// =========================================================================
// 6. TAB 3: HISTORY LOG
// =========================================================================
function renderHistory() {
  const q = state.historySearch.trim().toLowerCase();
  const filtered = state.history.filter(r => {
    if (state.historyVenue !== 'all' && r.venue !== state.historyVenue) return false;
    if (state.historyResult === 'hit' && !r.hit) return false;
    if (state.historyResult === 'miss' && r.hit) return false;
    if (state.historyConf !== 'all' && r.confidence !== state.historyConf) return false;
    if (q && !(r.name.toLowerCase().includes(q) || r.honmei.toLowerCase().includes(q) || r.venue.includes(q))) return false;
    return true;
  });

  const inv = filtered.reduce((s, r) => s + (Number(r.stake) || 1000), 0);
  const ret = filtered.reduce((s, r) => s + (Number(r.payout) || 0), 0);
  const roi = inv > 0 ? ((ret / inv) * 100).toFixed(1) : '0.0';
  document.getElementById('history-summary-text').textContent = `表示: ${filtered.length}件 ／ 回収率 ${roi}%`;

  const tbody = document.getElementById('history-tbody');
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="8" class="py-8 text-center text-slate-400">該当する戦績ログがありません</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered.map(r => {
    const stake = Number(r.stake) || 1000;
    const payout = Number(r.payout) || 0;
    const diff = payout - stake;
    const userHit = getUserHitForRace(r.date, r.venue, r.raceNum);
    const hitBadges = renderHitBadges(Boolean(r.hit), userHit, false);
    return `
      <tr data-hid="${escapeHtml(r.id)}" class="history-row cursor-pointer hover:bg-emerald-50/50 transition">
        <td class="py-2.5 px-3.5 text-slate-600 whitespace-nowrap tabular-nums">${escapeHtml(r.date)}</td>
        <td class="py-2.5 px-3 font-bold whitespace-nowrap tabular-nums">${escapeHtml(r.venue)}${r.raceNum}R</td>
        <td class="py-2.5 px-3 font-bold text-slate-900">${escapeHtml(r.name)}</td>
        <td class="py-2.5 px-3">${confBadge(r.confidence, true)}</td>
        <td class="py-2.5 px-3 font-semibold text-slate-800">${escapeHtml(r.honmei)}</td>
        <td class="py-2.5 px-3 text-slate-600 tabular-nums">${escapeHtml(r.bet)}</td>
        <td class="py-2.5 px-3 text-center whitespace-nowrap">
          ${hitBadges || '<span class="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-100 text-slate-500">不的中</span>'}
        </td>
        <td class="py-2.5 px-3.5 text-right whitespace-nowrap tabular-nums">
          <div class="font-extrabold ${diff >= 0 ? 'text-emerald-700' : 'text-rose-600'}">${diff >= 0 ? '+' : ''}${diff.toLocaleString()}円</div>
          <div class="text-[11px] text-slate-400">払戻 ${payout.toLocaleString()}円</div>
        </td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.history-row').forEach(row => {
    row.addEventListener('click', () => {
      const item = state.history.find(h => h.id === row.dataset.hid);
      if (!item) return;
      const stake = Number(item.stake) || 1000;
      const payout = Number(item.payout) || 0;
      const diff = payout - stake;
      document.getElementById('modal-title').textContent = `${item.date} ${item.venue}${item.raceNum}R ${item.name}`;
      document.getElementById('modal-body').innerHTML = `
        <div class="flex flex-wrap gap-1.5">
          ${confBadge(item.confidence)}
          <span class="px-2 py-0.5 rounded text-xs font-bold bg-slate-100 text-slate-700">${escapeHtml(item.surface)} / ${escapeHtml(item.condition)}</span>
          <span class="px-2 py-0.5 rounded text-xs font-bold ${item.hit ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-700'}">${item.hit ? '的中' : '不的中'}</span>
        </div>
        <div class="grid grid-cols-2 gap-3 bg-slate-50 rounded-lg p-3 border border-slate-100 tabular-nums">
          <div><div class="text-[11px] text-slate-500">本命</div><div class="font-bold text-slate-900">${escapeHtml(item.honmei)}</div></div>
          <div><div class="text-[11px] text-slate-500">推奨買い目</div><div class="font-bold text-slate-900">${escapeHtml(item.bet)}</div></div>
          <div><div class="text-[11px] text-slate-500">払戻金</div><div class="font-bold text-emerald-700">${payout.toLocaleString()}円</div></div>
          <div><div class="text-[11px] text-slate-500">収支</div><div class="font-bold ${diff >= 0 ? 'text-emerald-700' : 'text-rose-600'}">${diff >= 0 ? '+' : ''}${diff.toLocaleString()}円</div></div>
        </div>
        <div class="text-[11px] text-slate-500 tabular-nums">
          予想保存: ${formatDateTimeJst(item.predictedAt)} ／ 確定照合: ${formatDateTimeJst(item.settledAt)}
        </div>
        <div>
          <div class="text-xs font-bold text-slate-500 mb-1">AI検証メモ（振り返り）</div>
          <p class="text-slate-800 leading-relaxed bg-amber-50/70 p-3 rounded-lg border border-amber-200/70 text-xs sm:text-sm">${escapeHtml(item.note)}</p>
        </div>
      `;
      const modal = document.getElementById('detail-modal');
      modal.classList.remove('hidden');
      modal.classList.add('flex');
    });
  });
}

// =========================================================================
// 7. TAB 4: INTEGRATION
// =========================================================================
function renderIntegration() {
  const metaBox = document.getElementById('meta-info-box');
  metaBox.innerHTML = `
    <div>読込元: <strong class="text-slate-900">${escapeHtml(state.loadedFrom || '--')}</strong></div>
    <div>スキーマ: <strong class="text-slate-900">${escapeHtml(state.data?.schemaVersion || '--')}</strong></div>
    <div>モード: <strong class="text-slate-900">${escapeHtml(state.data?.mode || '--')}</strong></div>
    <div>モデル: <strong class="text-slate-900">${escapeHtml(state.data?.modelInfo?.name || '--')}</strong></div>
    <div>レース数 / 戦績件数: <strong class="text-slate-900">${Object.keys(state.races).length}R / ${state.history.length}件</strong></div>
  `;

  const schemaSummary = {
    schemaVersion: '1.0.0',
    updatedAt: '2026-11-29T08:15:00+09:00',
    mode: 'sample | live',
    modelInfo: { name: 'LightGBM WinProb', version: '0.1.0', trainedUntil: '2026-11-22', featuresCount: 42 },
    weekend: {
      days: [{ key: 'sat', label: '土曜 11/28', date: '2026-11-28' }],
      venues: [{ name: '東京', turfCondition: '良', dirtCondition: '良', cushion: '9.4（標準）' }]
    },
    races: {
      'sun-東京-11': {
        id: 'sun-東京-11', day: 'sun', date: '2026-11-29', venue: '東京', raceNum: 11,
        name: 'ジャパンカップ', grade: 'G1', surface: '芝', distance: 2400, condition: '良',
        time: '15:40', confidence: 'S', analysisMode: '定量モデル + 重賞定性メモ',
        predictedAt: '2026-11-29T08:15:00+09:00',
        horses: [{ waku: 3, num: 5, name: '...', jockey: '...', mark: '◎', winProb: 28.4, odds: 4.2, ev: 1.19, scores: { past: 92, course: 95, track: 88, training: 94 } }],
        rationale: { past: '...', course: '...', track: '...', pedigree: '...', news: '重賞定性メモ' },
        bets: [{ type: '単勝', combo: '5', amount: 400, expectedReturn: '1,680円' }]
      }
    },
    history: [
      { id: 'h1', date: '2026-11-22', venue: '京都', raceNum: 11, name: 'マイルCS', surface: '芝', condition: '良', cls: '重賞', betType: 'quinella', confidence: 'S', honmei: '◎...', bet: '馬連...', stake: 1000, hit: true, payout: 3420, note: '...' }
    ]
  };
  document.getElementById('schema-preview').textContent = JSON.stringify(schemaSummary, null, 2);
}

// =========================================================================
// 8. NAVIGATION & EVENT BINDINGS
// =========================================================================
function renderCurrentTab() {
  if (state.activeTab === 'predictions') renderPredictions();
  if (state.activeTab === 'stats') renderStats();
  if (state.activeTab === 'history') renderHistory();
  if (state.activeTab === 'integration') renderIntegration();
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll('.tab-btn').forEach(btn => {
    const active = btn.dataset.tab === tabName;
    btn.className = `tab-btn px-3 py-1.5 rounded-lg text-xs sm:text-sm font-bold whitespace-nowrap transition ${active ? 'tab-active' : 'text-slate-600 hover:bg-slate-100'}`;
  });
  document.querySelectorAll('.tab-panel').forEach(panel => {
    panel.classList.toggle('hidden', panel.id !== `tab-${tabName}`);
  });
  renderCurrentTab();
}

function init() {
  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll('.spot-scope-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.spotlightScope = btn.dataset.spotScope;
      renderSpotlightBar();
    });
  });
  document.querySelectorAll('.rfilter-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.raceFilter = btn.dataset.rfilter;
      renderPredictions();
    });
  });
  document.getElementById('prev-race-btn').addEventListener('click', () => moveRaceBy(-1));
  document.getElementById('next-race-btn').addEventListener('click', () => moveRaceBy(1));

  // キーボード左右キーで高速レース切替（入力欄フォーカス時やモーダル表示中は無効）
  document.addEventListener('keydown', e => {
    if (state.activeTab !== 'predictions') return;
    const tag = document.activeElement?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (!document.getElementById('detail-modal').classList.contains('hidden')) return;
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      moveRaceBy(-1);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      moveRaceBy(1);
    }
  });

  document.querySelectorAll('.period-btn').forEach(btn => {
    btn.addEventListener('click', () => { state.statsPeriod = btn.dataset.period; renderStats(); });
  });
  document.querySelectorAll('.bettype-btn').forEach(btn => {
    btn.addEventListener('click', () => { state.statsBetType = btn.dataset.bettype; renderStats(); });
  });

  document.getElementById('history-search').addEventListener('input', e => { state.historySearch = e.target.value; renderHistory(); });
  document.getElementById('history-venue-filter').addEventListener('change', e => { state.historyVenue = e.target.value; renderHistory(); });
  document.getElementById('history-result-filter').addEventListener('change', e => { state.historyResult = e.target.value; renderHistory(); });
  document.getElementById('history-conf-filter').addEventListener('change', e => { state.historyConf = e.target.value; renderHistory(); });

  const closeModal = () => {
    const modal = document.getElementById('detail-modal');
    modal.classList.add('hidden');
    modal.classList.remove('flex');
  };
  document.getElementById('modal-close').addEventListener('click', closeModal);
  document.getElementById('detail-modal').addEventListener('click', e => {
    if (e.target.id === 'detail-modal') closeModal();
  });

  document.getElementById('reload-json-btn').addEventListener('click', async () => {
    const ok = await loadKeibaData();
    if (ok) showToast('keiba_data.json を再読み込みしました');
  });

  document.getElementById('json-upload-input').addEventListener('change', e => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(reader.result);
        applyDataset(parsed, `ローカルファイル: ${file.name}`);
        switchTab('predictions');
        showToast(`「${file.name}」を読み込みました`);
      } catch (_) {
        showToast('JSONの形式が正しくありません');
      }
    };
    reader.readAsText(file);
  });

  document.getElementById('download-current-json').addEventListener('click', () => {
    if (!state.data) return;
    const blob = new Blob([JSON.stringify(state.data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'keiba_data.json';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast('keiba_data.json を保存しました');
  });

  loadKeibaData();
}

window.addEventListener('DOMContentLoaded', init);
