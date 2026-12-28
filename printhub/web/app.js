// REVER 3D — интерфейс (без сборки, чистый JS-модуль)
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const STATE_RU = {
  offline: 'нет связи', idle: 'готов', preparing: 'подготовка', printing: 'печать', paused: 'пауза',
  finished: 'готово', cancelled: 'отменено', error: 'ошибка', busy: 'занят', unknown: 'неизвестно',
};
const KIND_RU = { gcode: 'G-code', '3mf': '3MF (нарезан)', mesh: '3D-модель', resin: 'Фотополимер', other: 'Другое' };
const TEMP_RU = { nozzle: 'Сопло', nozzle1: 'Сопло 2', bed: 'Стол', chamber: 'Камера', uvled: 'УФ-LED', vat: 'Ванна', box: 'Корпус' };

const S = {
  moreOpen: new Set(),    // карточки принтеров с раскрытым «Подробнее»
  noteOpen: new Set(),    // карточки с раскрытой подсказкой («Только просмотр»)
  menuOpen: null,         // у какой карточки открыто меню «Ещё»
  tab: localStorageGet('tab') || 'printers',
  sub: 'list',            // вкладка «Модели»: list | prepare | calc | mold
  discSubnet: '',         // «искать в другой сети» в окне добавления принтера
  printers: {},          // id -> snapshot
  order: [],
  drivers: [],
  materials: [],
  settings: {},
  info: {},
  transfers: {},
  cameraOn: new Set(),
  prepare: { id: localStorageGet('prepare_id') || '', viewer: null, printer: localStorageGet('prepare_printer') || '' },
};

function localStorageGet(k) { try { return localStorage.getItem('ph_' + k); } catch { return null; } }
function localStorageSet(k, v) { try { localStorage.setItem('ph_' + k, v); } catch { /* приватный режим */ } }

// ------------------------------------------------------------------ утилиты
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { ...(o.headers || {}), 'Content-Type': 'application/json' };
    delete o.json;
  }
  const r = await fetch('api' + path, o);
  if (r.status === 401) showLock();
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.detail) || data || r.statusText);
  return data;
}

// ------------------------------------------------------------------ вход по ПИН-коду
let lockShown = null;
/** Экран ПИН-кода поверх программы. После входа страница открывается заново. */
function showLock() {
  lockShown = lockShown || drawLock().catch((e) => { lockShown = null; toast('Сервер недоступен: ' + e.message, 'error'); });
  return lockShown;
}
async function drawLock() {
  const a = await (await fetch('api/auth')).json();
  if (a.state === 'ok') { lockShown = null; return; }
  const box = document.createElement('div');
  box.className = 'lock';
  box.innerHTML = a.state === 'setup_elsewhere' ? `<div class="panel lock-box"><div class="lock-ico">🔒</div><h2>Нужен ПИН-код</h2>
      <p class="muted">Его ещё не задали. Откройте REVER 3D на компьютере, где стоит программа, или в REVER CRM:
        «Настройки → Сеть и доступ» → «Задать ПИН-код». После этого программа откроется и здесь.</p><button class="btn primary" type="button" id="lock-again">Проверить ещё раз</button></div>`
    : `<form class="panel lock-box"><div class="lock-ico">🔒</div>
      <h2>REVER 3D</h2>
      <p class="muted">${a.digits ? 'Введите ПИН-код' : 'Введите пароль'}</p>
      <label class="field">${a.digits ? 'ПИН-код' : 'Пароль'}<input name="pin" type="password" required autocomplete="current-password"
        ${a.digits ? 'inputmode="numeric" pattern="[0-9]*" maxlength="12"' : ''}></label>
      <div class="msg err hidden" role="alert"></div>
      <button class="btn primary">Войти</button></form>`;
  document.body.appendChild(box);
  $('.app').inert = true;
  if (a.state === 'setup_elsewhere') { $('#lock-again', box).onclick = () => location.reload(); return; }
  const f = $('form', box), msg = $('.msg', box);
  f.pin.focus();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const fail = (t) => { msg.textContent = t; msg.classList.remove('hidden'); f.pin.select(); };
    const btn = $('button', f);
    btn.disabled = true;
    try {
      const r = await fetch('api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: f.pin.value }) });
      if (r.ok) { location.reload(); return; }
      fail((await r.json()).detail || r.statusText);
    } catch (err) { fail('Нет связи с программой'); }
    btn.disabled = false;
  };
}
/** has — код уже задан: сменить его можно, зная прежний. */
function changePin(has) {
  const f = (n, l, a) => `<label class="field">${l}<input name="${n}" type="password" autocomplete="${a}" maxlength="64"></label>`;
  const m = modal(has ? 'Сменить ПИН-код' : 'Задать ПИН-код', `<div class="form" style="grid-template-columns:1fr">${has ? f('current', 'Текущий код', 'current-password') : ''}
    ${f('new', 'Новый код (от 4 до 12 цифр)', 'new-password')}${f('again', 'Новый код ещё раз', 'new-password')}</div>
    <p class="small muted">С этим кодом программу откроют телефоны и компьютеры в сети офиса.</p>
    <div class="row"><span class="spacer"></span><button class="btn primary" id="ok">${has ? 'Сменить' : 'Сохранить'}</button></div>`);
  const v = (n) => $(`[name=${n}]`, m.el)?.value || '';
  $('#ok', m.el).onclick = async () => {
    if (v('new') !== v('again')) { toast('Новые коды не совпадают', 'error'); return; }
    if (await guard(() => api('/auth/pin', { method: 'POST', json: { current: v('current'), new: v('new') } }), has ? 'ПИН-код изменён' : 'ПИН-код задан')) { m.close(); renderPinPanel(); }
  };
}

async function renderPinPanel() {
  const a = await fetch('api/auth').then((r) => r.json()).catch(() => null), box = $('#pin-panel');
  if (!a || !box) return;
  box.innerHTML = `<div class="row" style="margin-top:12px"><button class="btn" type="button" id="pin-change">🔒 ${a.pin ? 'Сменить' : 'Задать'} ПИН-код</button>
      ${a.trusted ? '' : '<button class="btn" type="button" id="pin-out">Выйти на этом устройстве</button>'}</div>
    <p class="small muted">${a.pin ? 'Телефоны и компьютеры в сети офиса вводят его раз в 30 дней.' : 'Пока кода нет, с других устройств сети программа не открывается.'}
      В REVER CRM и на компьютере с программой ПИН-код не нужен.</p>`;
  $('#pin-change').onclick = () => changePin(a.pin);
  if (!a.trusted) $('#pin-out').onclick = async () => { if (await guard(() => api('/auth/logout', { method: 'POST' }))) location.reload(); };
}

function toast(text, level = 'info', ms = 5000) {
  const el = document.createElement('div');
  el.className = 'toast ' + level;
  el.textContent = text;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), ms);
}

async function guard(fn, okText) {
  try {
    const r = await fn();
    if (okText) toast(okText, 'ok');
    return r;
  } catch (e) {
    toast(e.message || String(e), 'error', 8000);
    return undefined;
  }
}

function fmtDur(s) {
  if (s === null || s === undefined || isNaN(s)) return '—';
  s = Math.round(s);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  const parts = [];
  if (d) parts.push(d + ' д');
  if (h) parts.push(h + ' ч');
  if (m || (!d && !h)) parts.push(m + ' мин');
  return parts.join(' ');
}
function fmtEta(remaining) {
  if (!remaining) return '';
  const t = new Date(Date.now() + remaining * 1000);
  const today = new Date();
  const sameDay = t.toDateString() === today.toDateString();
  return (sameDay ? '' : t.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }) + ' ') +
    t.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
}
const fmtNum = (v, d = 1) => (v === null || v === undefined || isNaN(v) ? '—' : Number(v).toLocaleString('ru-RU', { maximumFractionDigits: d }));
const fmtSize = (b) => (b == null ? '—' : b > 1048576 ? fmtNum(b / 1048576, 1) + ' МБ' : fmtNum(b / 1024, 0) + ' КБ');
const fmtDate = (ts) => (ts ? new Date(ts * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—');
const money = (v) => fmtNum(v, 2) + ' ' + (S.settings.currency || '₸');

function modal(title, bodyHtml, { wide = false, onClose = null } = {}) {
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true" style="${wide ? 'width:min(1000px,100%)' : ''}"><h3><span class="modal-title">${esc(title)}</span><button class="x" aria-label="Закрыть">×</button></h3><div class="mbody">${bodyHtml}</div></div>`;
  const before = document.activeElement;
  const onKey = (e) => { if (e.key === 'Escape' && $$('.modal-bg').pop() === bg) { e.stopPropagation(); close(); } };
  const close = () => {
    if (!bg.isConnected) return;
    bg.remove();
    document.removeEventListener('keydown', onKey);
    if (onClose) onClose();
    if (before && before.isConnected) before.focus({ preventScroll: true });
  };
  document.addEventListener('keydown', onKey);
  // закрывать, только если и нажали, и отпустили на фоне: выделение текста мышью за край окна его не закроет
  let down = null;
  bg.addEventListener('pointerdown', (e) => { down = e.target; });
  bg.addEventListener('click', (e) => { if (e.target === bg && down === bg) close(); });
  $('.x', bg).onclick = close;
  document.body.appendChild(bg);
  return { el: $('.mbody', bg), root: bg, close };
}

function confirmBox(text) { return window.confirm(text); }

// ------------------------------------------------------------------ WebSocket
let ws;
function connectWs() {
  // относительный адрес: работает и напрямую, и через CRM по https://crm.rever.kz/r3d/
  ws = new WebSocket(new URL('api/ws', location.href).href.replace(/^http/, 'ws'));
  ws.onopen = () => { $('#conn').className = 'conn ok'; $('#conn').textContent = 'онлайн'; };
  ws.onclose = async (ev) => {
    $('#conn').className = 'conn bad'; $('#conn').textContent = 'нет связи';
    if (ev.code === 4401) {        // нужен ПИН-код; если он только что сменён здесь же — просто подключиться снова
      const a = await fetch('api/auth').then((r) => r.json()).catch(() => ({}));
      if (a.state && a.state !== 'ok') { showLock(); return; }
    }
    setTimeout(connectWs, 3000);
  };
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === 'hello') {
      setPrinters(m.printers);
      if (S.tab === 'printers') renderPrinters();
    } else if (m.type === 'status') {
      const p = S.printers[m.printer_id];
      if (p) {
        p.status = m.status;
        p.capabilities = m.capabilities;
        if (S.tab === 'printers') updatePrinterCard(m.printer_id);
      }
    } else if (m.type === 'printers_changed') {
      refreshPrinters();
    } else if (m.type === 'transfer') {
      S.transfers[m.transfer.id] = m.transfer;
      onTransfer(m.transfer);
    } else if (m.type === 'update') {
      S.update = m.update;
      renderUpdateBar();
      if (S.tab === 'settings') renderUpdatePanel();
    } else if (m.type === 'toast') {
      toast(m.text, m.level === 'error' ? 'error' : 'info', 10000);
    } else if (m.type === 'library_changed' && S.tab === 'models' && S.sub === 'list') {
      renderLibrary();
    } else if (m.type === 'queue_changed') {
      if (S.tab === 'jobs') renderQueue(); else refreshPrinters();
    } else if (m.type === 'jobs_changed' && S.tab === 'jobs') {
      renderHistory();
    }
  };
}

function setPrinters(list) {
  S.printers = {};
  S.order = [];
  for (const p of list) { S.printers[p.config.id] = p; S.order.push(p.config.id); }
}
async function refreshPrinters() {
  setPrinters(await api('/printers'));
  if (S.tab === 'printers') renderPrinters();
}

function onTransfer(t) {
  const pct = t.total ? Math.round((t.sent / t.total) * 100) : 0;
  const el = $(`#transfer-${t.printer_id}`);
  const text = t.status === 'slicing' ? `✂ ${t.filename}: готовлю под этот принтер, до нескольких минут…` : t.status === 'error' ? `❌ ${t.filename}: ${t.error}` :
    t.status === 'done' ? `✅ ${t.filename}: ${t.start ? 'печать запущена' : 'загружено'}` :
      t.status === 'starting' ? `▶ ${t.filename}: запуск печати…` : `⬆ ${t.filename}: ${pct}%`;
  if (el) { el.textContent = text; el.classList.toggle('hidden', false); }
  if (t.status === 'error') toast(`${t.printer_name}: ${t.error}`, 'error', 10000);
  if (t.status === 'done') toast(`${t.printer_name}: ${t.start ? 'печать запущена' : 'файл загружен'} — ${t.filename}`, 'ok');
}

// ------------------------------------------------------------------ навигация
// Четыре вкладки: Принтеры, Модели, Печать, Настройки. Старые разделы — части этих страниц
// (их имена оставлены псевдонимами: работают внутренние переходы и сохранённая вкладка).
const TAB_ALIAS = { discover: ['printers'], library: ['models', 'list'], prepare: ['models', 'prepare'], calc: ['models', 'calc'],
  mold: ['models', 'mold'],
  queue: ['jobs'], history: ['jobs'], materials: ['settings'] };
function setTab(tab, sub) {
  if (tab === 'discover') setTimeout(addPrinterWizard);
  if (TAB_ALIAS[tab]) [tab, sub] = [TAB_ALIAS[tab][0], sub || TAB_ALIAS[tab][1]];
  if (!['printers', 'models', 'jobs', 'production', 'settings'].includes(tab)) tab = 'printers';
  if (tab === 'models') S.sub = sub || 'list';
  if (S.prepare.viewer && !(tab === 'models' && S.sub === 'prepare')) { S.prepare.viewer.dispose(); S.prepare.viewer = null; }
  if (S.mold && S.mold.viewer && !(tab === 'models' && S.sub === 'mold')) { S.mold.viewer.dispose(); S.mold.viewer = null; }
  S.tab = tab;
  localStorageSet('tab', tab);
  // пункт меню с data-sub горит на своей подстранице, без него — на остальных подстраницах вкладки
  const navSubs = $$('#nav button[data-sub]').map((b) => `${b.dataset.tab}/${b.dataset.sub}`);
  $$('#nav button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab &&
    (b.dataset.sub ? b.dataset.sub === S.sub : !navSubs.includes(`${tab}/${S.sub}`))));
  const main = $('#main');
  main.classList.remove('page-anim'); void main.offsetWidth; main.classList.add('page-anim');
  main.scrollTop = 0;
  ({ printers: renderPrinters, models: renderModels, jobs: renderJobs, production: renderProduction,
    settings: renderSettingsPage })[tab]();
}
/** Блок страницы-сборки; если пользователь уже ушёл с этой страницы — отрисовка уходит «в никуда», а не поверх другой вкладки. */
function view(id) { return $('#' + id) || document.createElement('div'); }

function renderModels() {
  $('#main').innerHTML = '<div id="models-body"></div>';
  ({ list: renderLibrary, prepare: renderPrepare, calc: renderCalc, mold: renderMold })[S.sub]();
}
/** Заголовок страниц вкладки «Модели»: «← Все модели» слева от заголовка, «Калькулятор» — справа в той же строке. */
function modelsTitle(title, right = '') {
  const back = S.sub === 'list' ? '' : '<button class="btn small" data-mnav="list">← Все модели</button>';
  const calc = S.sub === 'calc' ? '' : '<button class="btn small" data-mnav="calc">₸ Калькулятор</button>';
  return `<div class="row" style="margin-bottom:12px;gap:12px;align-items:center">${back}<h2 style="margin:0">${title}</h2>
    <span class="spacer"></span>${right}${calc}</div>`;
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-mnav]');
  if (b) setTab('models', b.dataset.mnav);
});
function renderJobs() {
  $('#main').innerHTML = '<div id="jobs-q"></div><div id="jobs-h" style="margin-top:28px"></div>';
  renderQueue(); renderHistory();
}
function renderSettingsPage() {
  $('#main').innerHTML = `<div class="panel row" id="ui-zoom-panel" style="margin-bottom:16px;gap:12px"><b>Масштаб интерфейса</b>
      <select id="ui-zoom">${[['auto', 'авто (по размеру экрана)'], ['1', '100%'], ['1.25', '125%'], ['1.5', '150%'], ['1.75', '175%'], ['2', '200%']]
        .map(([v, t]) => `<option value="${v}" ${v === zoomSetting() ? 'selected' : ''}>${t}</option>`).join('')}</select>
      <span class="muted small">сейчас ${Math.round(currentZoom() * 100)}% · также Ctrl + колесо мыши</span></div>
    <div id="set-main"></div><div id="set-mat" style="margin-top:28px"></div>
    <div class="panel" style="margin-top:28px"><h3>Поддержка</h3>
      <p class="small muted" style="margin:0 0 10px">Что-то не работает — соберите отчёт и пришлите файл. В нём журнал программы, версии,
        список принтеров и проверка тех, что не на связи. Пароли и коды доступа в отчёт не попадают.</p>
      <button class="btn" id="support-report">📦 Собрать отчёт для поддержки</button> <span class="small muted" id="support-msg"></span></div>`;
  $('#ui-zoom').onchange = (e) => { localStorageSet('zoom', e.target.value); applyZoom(); renderSettingsPage(); };
  const panel = $('#ui-zoom-panel');
  // блок масштаба — сразу под заголовком «Настройки»
  Promise.resolve(renderSettings()).then(() => { const h = $('#set-main h2'); if (h && panel) h.insertAdjacentElement('afterend', panel); });
  renderMaterials();
  $('#support-report').onclick = async (e) => {
    const b = e.currentTarget;
    b.disabled = true; $('#support-msg').textContent = 'собираю… (до минуты: проверяю принтеры не на связи)';
    try {
      const r = await fetch('api/support/report');
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      const name = (r.headers.get('content-disposition') || '').match(/filename="([^"]+)"/);
      const a = document.createElement('a');
      a.href = URL.createObjectURL(await r.blob()); a.download = name ? name[1] : 'printhub-otchet.zip';
      document.body.appendChild(a); a.click(); a.remove();
      $('#support-msg').textContent = `готово: ${a.download} — в папке загрузок`;
    } catch (err) { $('#support-msg').textContent = `не получилось: ${err.message || err}`; }
    b.disabled = false;
  };
}

// ------------------------------------------------------------------ масштаб интерфейса
// На больших мониторах (ультраширокие, 4K при масштабе Windows 100%) всё выглядит мелко — увеличиваем сами.
function zoomSetting() { return localStorageGet('zoom') || 'auto'; }
// внутри REVER CRM (см. index.html): своей оболочки нет, тема и масштаб - как в CRM
const EMBED = document.documentElement.classList.contains('embedded');

function currentZoom() {
  const v = zoomSetting();
  if (v !== 'auto') return +v || 1;
  if (EMBED) return 1;
  const w = window.innerWidth;
  return w >= 3200 ? 1.5 : w >= 2400 ? 1.25 : 1;
}
function applyZoom() { document.documentElement.style.zoom = String(currentZoom()); }
applyZoom();
let zoomTimer;
window.addEventListener('resize', () => {
  if (zoomSetting() !== 'auto') return;
  clearTimeout(zoomTimer);
  zoomTimer = setTimeout(() => { const z = String(currentZoom()); if (document.documentElement.style.zoom !== z) applyZoom(); }, 200);
});
$('#nav').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) setTab(b.dataset.tab, b.dataset.sub); });

// ------------------------------------------------------------------ тема: как в системе / светлая / тёмная
function applyTheme(t) {
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  else document.documentElement.removeAttribute('data-theme');
  $$('#theme-switch button').forEach((b) => b.classList.toggle('active', b.dataset.themeSet === (t || 'auto')));
}
if (EMBED) {
  // тема CRM: сразу и при каждом переключении в CRM (вкладка открыта с того же адреса)
  const forced = (location.search.match(/[?&]theme=(light|dark)/) || [])[1];
  const fromCrm = () => { try { return parent.document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'; } catch { return null; } };
  applyTheme(forced || fromCrm() || 'auto');
  if (!forced) {
    try {
      new MutationObserver(() => {
        applyTheme(fromCrm() || 'auto');
        try { document.documentElement.style.colorScheme = getComputedStyle(parent.document.documentElement).colorScheme || 'normal'; } catch { /* */ }
      })
        .observe(parent.document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    } catch { /* CRM на другом адресе (окно программы REVER CRM) - тема как в системе */ }
  }
} else {
  applyTheme(localStorageGet('theme') || 'auto');
}
$('#theme-switch').addEventListener('click', (e) => {
  const b = e.target.closest('[data-theme-set]');
  if (!b) return;
  localStorageSet('theme', b.dataset.themeSet);
  applyTheme(b.dataset.themeSet);
});

// ------------------------------------------------------------------ принтеры
function renderPrinters() {
  const main = $('#main');
  main.innerHTML = `<div class="row" style="margin-bottom:12px"><h2 style="margin:0">Принтеры</h2>
    <span class="muted small" id="summary"></span><span class="spacer"></span>
    ${S.order.length ? '<button class="btn primary" data-add-printer>＋ Добавить принтер</button>' : ''}</div>
    ${S.order.length ? '' : `<div class="panel hero"><div class="hero-art">${['enclosed', 'a1mini', 'bedslinger', 'resin'].map((x) => `<img src="printers/${x}.svg" alt="">`).join('')}</div>
      <h2>Подключите первый принтер</h2>
      <p class="muted">Программа сама найдёт Bambu Lab, Elegoo, Anycubic и Klipper в вашей сети. Принтер должен быть включён.</p>
      <button class="btn primary big" data-add-printer>🔍 Найти принтеры</button></div>`}
    <div class="grid pc-grid" id="cards"></div>`;
  $$('[data-add-printer]', main).forEach((x) => { x.onclick = () => addPrinterWizard(); });
  const cards = $('#cards');
  for (const id of S.order) {
    const card = document.createElement('div');
    card.className = 'panel pc';
    card.id = 'card-' + id;
    // части карточки обновляются по отдельности: раскрытые «Подробнее» и меню «Ещё» не схлопываются
    // от каждого нового статуса, а кнопки не пересоздаются под курсором
    card.innerHTML = `<div class="pc-top"></div><div class="pc-live"></div>
      <details class="pc-more"><summary><span>Подробнее</span><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></summary><div class="pc-kv"></div></details>
      <div class="pc-actions"></div><div class="transfer muted hidden" id="transfer-${id}"></div><div class="cam-holder"></div>`;
    const det = $('.pc-more', card);
    det.open = S.moreOpen.has(id);
    det.addEventListener('toggle', () => { if (det.open) S.moreOpen.add(id); else S.moreOpen.delete(id); });
    cards.appendChild(card);
    updatePrinterCard(id);
    const tr = Object.values(S.transfers).filter((x) => x.printer_id === id && ['slicing', 'uploading', 'starting'].includes(x.status)).pop();
    if (tr) onTransfer(tr);
    if (S.cameraOn.has(id)) showCamera(id, true);
  }
}

/** Картинка принтера по модели: свои рисунки по типу устройства (не фото производителя). */
function printerArt(cfg) {
  const t = `${cfg.model || ''} ${cfg.name || ''}`.toLowerCase();
  if (cfg.technology === 'resin' || /photon|saturn|mars|sonic|halot/.test(t)) return 'resin';
  if (/a1 ?mini/.test(t)) return 'a1mini';
  if (/p1p/.test(t)) return 'corexy-open';
  if (/x1|x2d|p1s|p2s|h2d|h2s|h2c|h3c|centauri|kobra s1|k1|enclosed|qidi|voron/.test(t)) return 'enclosed';
  return 'bedslinger';
}

/** Подсказка принтера (например, «включите LAN Only…»): короткая метка рядом со статусом, полный текст
 * по нажатию — чтобы длинная плашка не сдвигала данные и кнопки относительно соседних карточек. */
function noteHtml(id, m) {
  if (!m) return '';
  if (m.length <= 34) return `<span class="pc-note-s">${esc(m)}</span>`;
  const short = /LAN|разработчик|developer/i.test(m) ? 'Только просмотр' : 'Подсказка';
  return `<details class="pc-note" ${S.noteOpen.has(id) ? 'open' : ''}><summary>⚠ ${short}</summary><div class="pc-note-pop">${esc(m)}</div></details>`;
}

/** «Как напечаталось?» — после печати, пока не ответили. По ответам программа поправит настройки в следующий раз. */
function rateHtml(p, active) {
  const j = p.last_job;
  if (!j || active || j.result || j.status === 'cancelled') return '';
  return `<div class="rate"><span class="small">${j.status === 'error' ? 'Что случилось с печатью?' : 'Как напечаталось?'}</span>
    <button class="btn small" data-rate="good" data-job="${j.id}">👍 Хорошо</button><button class="btn small" data-rate="bad" data-job="${j.id}">👎 Брак</button></div>`;
}
async function rateJob(id, result, done) {
  const save = async (reason = '') => {
    if (!await guard(() => api(`/jobs/${id}/result`, { method: 'POST', json: { result, reason } }), result === 'bad' ? 'Записал. Учту в следующий раз' : result ? 'Отлично!' : 'Оценка снята')) return false;
    if (done) done(); else refreshPrinters();
    return true;
  };
  if (result !== 'bad') { save(); return; }
  const list = await guard(() => api('/reasons'));
  if (!list) return;
  const m = modal('Что пошло не так?', `<div class="aw-list">${list.map((x) => `<button class="aw-card reason" data-r="${x.id}"><span class="aw-txt"><b>${esc(x.text[0].toUpperCase() + x.text.slice(1))}</b>
    ${x.tip ? `<span class="small muted">В следующий раз ${esc(x.tip)}</span>` : ''}</span></button>`).join('')}</div>`);
  $$('[data-r]', m.el).forEach((b) => { b.onclick = async () => { if (await save(b.dataset.r)) m.close(); }; });
}

/** Заменить разметку, только если она изменилась — DOM под курсором остаётся на месте. */
function setHtml(el, html) { if (el && el.__html !== html) { el.innerHTML = html; el.__html = html; } }

function updatePrinterCard(id) {
  const p = S.printers[id];
  const card = $('#card-' + id);
  if (!p || !card) return;
  const st = p.status || {};
  const caps = p.capabilities || {};
  const cfg = p.config;
  const state = st.state || 'offline';
  const active = ['printing', 'paused', 'preparing'].includes(state);
  const progress = st.progress != null ? st.progress : null;
  const queueCount = (p.queue || []).filter((q) => q.status === 'queued').length;
  const t = st.temps || {};
  const tchip = (k, icon) => t[k] ? `<span class="pc-chip" title="${esc(TEMP_RU[k] || k)}">${icon} ${fmtNum(t[k].current, 0)}°${t[k].target ? `<span class="muted">/${fmtNum(t[k].target, 0)}°</span>` : ''}</span>` : '';
  const mats = (st.materials || []);
  const activeMat = mats.find((m) => m.active) || (mats.length === 1 ? mats[0] : null);

  setHtml($('.pc-top', card), `
    <div class="pc-art pc-art-${state}"><img src="printers/${printerArt(cfg)}.svg" alt=""></div>
    <div class="pc-head">
      <div class="pc-name">${esc(cfg.name)}</div>
      <div class="pc-sub">${esc(cfg.model || p.driver_title || cfg.kind)}${cfg.technology === 'resin' ? ' · фотополимер' : ''}</div>
      <div class="pc-tags"><span class="badge ${state}">${STATE_RU[state] || state}</span>${noteHtml(id, st.message)}</div>
    </div>`);
  const note = $('.pc-note', card);
  card.classList.toggle('note-open', !!(note && note.open));
  if (note) note.ontoggle = () => { if (note.open) S.noteOpen.add(id); else S.noteOpen.delete(id); card.classList.toggle('note-open', note.open); };

  const file = (st.filename || '').replace(/\.(gcode\.3mf|3mf|gcode|gco|g)$/i, '');
  setHtml($('.pc-live', card), `
    ${active || state === 'finished' ? `<div class="pc-prog">
        <div class="pc-pct">${progress != null ? fmtNum(progress, 0) + '%' : '—'}</div>
        <div class="pc-eta">${active && st.remaining_s ? `осталось <b>${fmtDur(st.remaining_s)}</b><br>готово в ${fmtEta(st.remaining_s)}`
          : state === 'finished' ? 'печать завершена' : ''}</div></div>
      <div class="progress"><div style="width:${progress ?? 0}%"></div></div>
      ${file ? `<div class="pc-file" title="${esc(st.filename)}">${esc(file)}</div>` : ''}`
      : state === 'offline' ? '' : `<div class="pc-idle muted">${state === 'idle' ? 'Свободен, можно печатать' : esc(STATE_RU[state] || state)}</div>`}
    ${rateHtml(p, active)}
    <div class="pc-chips">${tchip('nozzle', '🔥')}${tchip('bed', '▭')}${tchip('chamber', '◫')}
      ${activeMat ? `<span class="pc-chip"><span class="swatch" style="background:${esc(activeMat.color || '#888')}"></span>${esc(activeMat.type || activeMat.name || '')}</span>` : ''}
      ${queueCount ? `<span class="pc-chip">в очереди: ${queueCount}</span>` : ''}</div>
    ${st.error ? `<div class="msg err">⚠ ${esc(st.error)}</div>` : ''}
    ${state === 'offline' && p.last_error ? `<div class="msg err small">${esc(p.last_error.replace(/^\w+(Error|Exception): /, ''))}</div>
      ${SECRET[cfg.kind] && /код доступа|401|ключ/i.test(p.last_error) ? '<button class="btn small primary pc-code" data-newcode>🔑 Вписать новый код</button>' : ''}` : ''}`);
  $$('[data-rate]', card).forEach((b) => { b.onclick = () => rateJob(+b.dataset.job, b.dataset.rate); });
  if ($('[data-newcode]', card)) $('[data-newcode]', card).onclick = () => newCode(id);

  const kv = [];
  if (st.filename) kv.push(['Файл', `<span style="overflow-wrap:anywhere">${esc(st.filename)}</span>`]);
  if (st.layer != null) kv.push(['Слой', `${st.layer}${st.total_layers ? ' / ' + st.total_layers : ''}`]);
  if (active && st.remaining_s) kv.push(['Осталось', `${fmtDur(st.remaining_s)} · будет готово в ${fmtEta(st.remaining_s)}`]);
  if (st.elapsed_s) kv.push(['Прошло', fmtDur(st.elapsed_s)]);
  if (st.speed_level || st.speed_pct) kv.push(['Скорость', `${esc(st.speed_level || '')}${st.speed_pct ? ' ' + st.speed_pct + '%' : ''}`]);
  for (const [k, v] of Object.entries(t)) kv.push([esc(TEMP_RU[k] || k), `${fmtNum(v.current, 0)}°${v.target ? ` / ${fmtNum(v.target, 0)}°` : ''}`]);
  for (const [k, v] of Object.entries(st.fans || {})) kv.push([`Вентилятор ${esc(k)}`, `${fmtNum(v, 0)}%`]);
  if (mats.length) kv.push(['Материалы', `<span class="slots">${mats.map((m) => `<span class="slot ${m.active ? 'active' : ''}" title="${esc(m.name)}">
      <span class="swatch" style="background:${esc(m.color || '#888')}"></span>${esc(m.type || m.name || m.id)}${m.remain_pct != null && m.remain_pct >= 0 ? ` ${fmtNum(m.remain_pct, 0)}%` : ''}</span>`).join('')}</span>`]);
  kv.push(['Адрес', esc(cfg.host)]);
  if (st.firmware) kv.push(['Прошивка', esc(st.firmware)]);
  if (st.wifi_signal) kv.push(['Wi-Fi', esc(st.wifi_signal)]);
  setHtml($('.pc-kv', card), `<div class="kv">${kv.map(([a, b]) => `<span>${a}</span><span>${b}</span>`).join('')}</div>`);

  // главные действия на виду, остальное — в меню «Ещё»
  const main = [];
  if (state === 'printing' || state === 'preparing') main.push(`<button class="btn small" data-a="pause" ${caps.pause ? '' : 'disabled'}>⏸ Пауза</button>`);
  if (state === 'paused') main.push(`<button class="btn small primary" data-a="resume" ${caps.resume ? '' : 'disabled'}>▶ Продолжить</button>`);
  if (active) main.push(`<button class="btn small danger" data-a="stop" ${caps.stop ? '' : 'disabled'}>⏹ Стоп</button>`);
  if (['finished', 'cancelled', 'idle'].includes(state) && queueCount) main.push(`<button class="btn small ${p.ready_for_next ? '' : 'primary'}" data-a="ready">${p.ready_for_next ? '✓ Стол свободен' : 'Стол очищен → следующее'}</button>`);
  if (!active && caps.files && state !== 'offline') main.push('<button class="btn small" data-a="files">📁 Файлы</button>');
  const more = [];
  if (caps.camera) more.push(['camera', '📷', S.cameraOn.has(id) ? 'Скрыть камеру' : 'Камера']);
  if (active && caps.files) more.push(['files', '📁', 'Файлы на принтере']);
  if (caps.light) more.push(['light', '💡', st.light ? 'Выключить свет' : 'Включить свет']);
  if (caps.speed && active) more.push(['speed', '⚡', 'Скорость печати']);
  if (caps.gcode) more.push(['gcode', '⌨', 'Команда G-code']);
  more.push(['edit', '⚙', 'Настройки принтера']);
  const menuOpen = S.menuOpen === id;
  card.classList.toggle('menu-open', menuOpen);         // карточка с открытым меню — поверх соседних
  setHtml($('.pc-actions', card), `${main.join('')}<span class="spacer"></span>
    <div class="dd ${menuOpen ? 'open' : ''}"><button class="btn small" data-a="menu" aria-expanded="${menuOpen}">Ещё <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="dd-menu">${more.map(([a, ic, label]) => `<button data-a="${a}"><span class="dd-ic">${ic}</span>${label}</button>`).join('')}</div></div>`);
  $$('.pc-actions [data-a]', card).forEach((b) => { b.onclick = (e) => { e.stopPropagation(); printerAction(id, b.dataset.a); }; });
}
// меню «Ещё»: закрывается кликом мимо и клавишей Esc
document.addEventListener('click', () => { if (S.menuOpen) { const id = S.menuOpen; S.menuOpen = null; updatePrinterCard(id); } });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && S.menuOpen) { const id = S.menuOpen; S.menuOpen = null; updatePrinterCard(id); } });

async function printerAction(id, a) {
  const p = S.printers[id];
  if (a === 'menu') { const prev = S.menuOpen; S.menuOpen = prev === id ? null : id; if (prev && prev !== id) updatePrinterCard(prev); updatePrinterCard(id); return; }
  if (S.menuOpen === id) { S.menuOpen = null; updatePrinterCard(id); }
  if (a === 'pause') return guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'pause' } }), 'Пауза отправлена');
  if (a === 'resume') return guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'resume' } }), 'Продолжаем');
  if (a === 'stop') {
    if (!confirmBox(`Остановить печать на «${p.config.name}»? Это нельзя отменить.`)) return;
    return guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'stop' } }), 'Печать остановлена');
  }
  if (a === 'light') return guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'light', value: !p.status.light } }));
  if (a === 'camera') { showCamera(id, !S.cameraOn.has(id)); updatePrinterCard(id); return; }
  if (a === 'files') return showPrinterFiles(id);
  if (a === 'edit') return editPrinter(p.config);
  if (a === 'ready') {
    await guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'ready', value: true } }), 'Отмечено: стол свободен');
    return refreshPrinters();
  }
  if (a === 'speed') {
    const now = p.status || {};
    const opts = p.config.kind === 'bambu' ? [['1', 'Тихий', '50%'], ['2', 'Стандарт', '100%'], ['3', 'Спорт', '124%'], ['4', 'Турбо', '166%']]
      : [['50', '50%', 'медленно'], ['75', '75%', ''], ['100', '100%', 'обычная'], ['125', '125%', ''], ['150', '150%', 'быстро']];
    const cur = (o) => (p.config.kind === 'bambu' ? o[1].toLowerCase() === now.speed_level : +o[0] === Math.round(now.speed_pct || 0));
    const m = modal('Скорость печати', `<div class="seg">${opts.map((o) => `<button class="${cur(o) ? 'active' : ''}" data-v="${o[0]}"><b>${o[1]}</b><span class="small">${o[2]}</span></button>`).join('')}</div>`);
    $$('[data-v]', m.el).forEach((b) => { b.onclick = () => { m.close();
      guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'speed', value: b.dataset.v } }), 'Скорость изменена'); }; });
    return undefined;
  }
  if (a === 'gcode') {
    const v = window.prompt('G-code команда (например G28 или M104 S200):');
    if (v) return guard(() => api(`/printers/${id}/action`, { method: 'POST', json: { action: 'gcode', value: v } }), 'Отправлено');
  }
}

function showCamera(id, on) {
  const holder = $(`#card-${id} .cam-holder`);
  if (!holder) return;
  if (on) {
    S.cameraOn.add(id);
    holder.innerHTML = `<div class="camera"><img alt="Камера принтера" src="api/printers/${id}/camera.mjpg?t=${Date.now()}"></div>`;
    $('img', holder).onerror = () => { holder.innerHTML = '<div class="msg err">Камера недоступна</div>'; };
  } else {
    S.cameraOn.delete(id);
    holder.innerHTML = '';
  }
}

async function showPrinterFiles(id) {
  const p = S.printers[id];
  const m = modal(`Файлы на принтере — ${p.config.name}`, '<p class="muted">Загрузка…</p>', { wide: true });
  let files;
  try {
    files = await api(`/printers/${id}/files`);
  } catch (e) {
    m.el.innerHTML = `<p class="msg err">Не удалось получить список файлов.<br>${esc(e.message || e)}</p>`;
    return;
  }
  if (!files.length) { m.el.innerHTML = '<p class="muted">Файлов нет</p>'; return; }
  const caps = p.capabilities;
  const short = (f) => f.name.replace(/\.(gcode\.3mf|3mf|gcode|gco|g)$/i, '');
  const folder = (f) => { const p = f.path.replace(/^\//, ''); return p.includes('/') ? p.replace(/\/[^/]*$/, '') : ''; };
  m.el.innerHTML = `
    <div class="row" style="gap:8px;margin-bottom:10px;flex-wrap:wrap">
      <input id="pf-q" type="search" placeholder="Поиск по имени" style="flex:1;min-width:180px">
      <span class="muted small" id="pf-status">${files.length} ${files.length % 10 === 1 && files.length % 100 !== 11 ? 'файл' : 'файлов'}</span>
    </div>
    <div class="pf-grid">${files.map((f, i) => `
      <div class="pf-card" data-i="${i}">
        <div class="pf-img">${caps.previews ? '<span class="pf-wait">⏳</span>' : '<span class="pf-icon">📄</span>'}
          ${folder(f) ? `<span class="pf-tag">${esc(folder(f))}</span>` : ''}</div>
        <div class="pf-body">
          <div class="pf-name" title="${esc(f.path)}">${esc(short(f))}</div>
          <div class="pf-meta"><span class="pf-time"></span><span class="pf-g"></span></div>
          <div class="pf-meta muted">${fmtDate(f.modified)} · ${fmtSize(f.size)}</div>
          <div class="pf-err small hidden"></div>
          <div class="pf-actions">
            <button class="btn small primary pf-go" data-print="${i}">▶ Печать</button>
            ${caps.download ? `<button class="btn small" data-dl="${i}" title="Скачать на компьютер">⬇</button>
              <button class="btn small" data-imp="${i}" title="Скопировать с принтера в каталог PrintHub">📥</button>` : ''}
            ${caps.delete ? `<button class="btn small danger" data-del="${i}" title="Удалить с принтера">🗑</button>` : ''}
          </div>
        </div>
      </div>`).join('')}</div>
    ${caps.download ? '<p class="muted small" style="margin:10px 0 0">⬇ — скачать на компьютер, 📥 — забрать в «Модели»: оттуда файл можно открыть, напечатать на другом принтере или скачать позже.</p>' : ''}`;
  const card = (i) => $(`.pf-card[data-i="${i}"]`, m.el);
  $('#pf-q', m.el).oninput = (e) => {
    const q = e.target.value.trim().toLowerCase();
    files.forEach((f, i) => card(i).classList.toggle('hidden', !!q && !f.path.toLowerCase().includes(q)));
  };
  m.el.querySelectorAll('[data-print]').forEach((b) => {
    b.onclick = async () => {
      const f = files[+b.dataset.print];
      if (!confirmBox(`Запустить печать «${f.name}»? Убедитесь, что стол свободен.`)) return;
      await guard(() => api(`/printers/${id}/print`, { method: 'POST', json: { path: f.path, options: {} } }), 'Печать запущена');
      m.close();
    };
  });
  m.el.querySelectorAll('[data-dl]').forEach((b) => {
    b.onclick = () => downloadFromPrinter(id, files[+b.dataset.dl], b);
  });
  m.el.querySelectorAll('[data-imp]').forEach((b) => {
    b.onclick = async () => {
      const f = files[+b.dataset.imp];
      b.disabled = true; b.textContent = '⏳';
      const it = await guard(() => api(`/printers/${id}/files/import?path=${encodeURIComponent(f.path)}`, { method: 'POST' }),
        `«${f.name}» — в каталоге`);
      b.textContent = it ? '✓' : '📥';
      b.disabled = !!it;
    };
  });
  m.el.querySelectorAll('[data-del]').forEach((b) => {
    b.onclick = async () => {
      const f = files[+b.dataset.del];
      if (!confirmBox(`Удалить «${f.name}» с принтера?`)) return;
      await guard(() => api(`/printers/${id}/files?path=${encodeURIComponent(f.path)}`, { method: 'DELETE' }), 'Удалено');
      m.close(); showPrinterFiles(id);
    };
  });
  if (caps.previews) loadFilePreviews(id, files, card, m.el);
}

/** Скачать файл с принтера: сервер забирает его с карты (по FTP — до минуты), потом браузер сохраняет. */
async function downloadFromPrinter(id, f, btn) {
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = '⏳';
  toast(`Забираю «${f.name}» с принтера (${fmtSize(f.size)})…`, 'info', 4000);
  try {
    const r = await fetch(`api/printers/${id}/files/download?path=${encodeURIComponent(f.path)}`);
    if (!r.ok) {
      let msg = `${r.status} ${r.statusText}`;
      try { msg = (await r.json()).detail || msg; } catch (e) { /* не JSON */ }
      throw new Error(msg);
    }
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = f.name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    toast(`«${f.name}» — в папке загрузок`, 'ok');
  } catch (e) {
    toast(`Не скачалось: ${e.message || e}`, 'error', 12000);
  }
  btn.disabled = false; btn.textContent = old;
}

/** Картинки, время и граммы — пачками по 6 файлов, по порядку: сначала верхние карточки. */
async function loadFilePreviews(id, files, card, root) {
  const fill = (i, pv) => {
    const c = card(i);
    if (!c) return;
    const img = $('.pf-img', c);
    const wait = $('.pf-wait', img);
    if (pv && pv.thumb) {
      const el = document.createElement('img');
      el.alt = ''; el.loading = 'lazy'; el.src = `api/previews/${pv.key}.png`;
      if (wait) wait.replaceWith(el); else img.prepend(el);
    } else if (wait) wait.outerHTML = `<span class="pf-icon" title="${esc((pv && pv.error) || 'В файле нет картинки')}">📄</span>`;
    if (pv && pv.error) { const er = $('.pf-err', c); er.textContent = `⚠ ${pv.error}`; er.classList.remove('hidden'); }
    if (pv && pv.time_s) $('.pf-time', c).textContent = `⏱ ${fmtDur(pv.time_s)}`;
    if (pv && pv.weight_g) $('.pf-g', c).textContent = `⚖ ${fmtNum(pv.weight_g, pv.weight_g < 10 ? 1 : 0)} г`;
  };
  const status = $('#pf-status', root);
  const total = files.length;
  for (let k = 0; k < total; k += 6) {
    if (!root.isConnected) return;                                    // окно закрыли
    const batch = files.slice(k, k + 6).map((f, j) => ({ ...f, i: k + j }));
    if (status) status.textContent = `${total} файлов · картинки ${Math.min(k + 6, total)}/${total}…`;
    let r;
    try {
      r = await api(`/printers/${id}/files/previews`, { method: 'POST',
        json: { files: batch.map((f) => ({ path: f.path, name: f.name, size: f.size, modified: f.modified })) } });
    } catch (e) {
      batch.forEach((f) => fill(f.i, { error: e.message || String(e) }));
      if (status) status.textContent = `${total} файлов · картинки не загрузились: ${e.message || e}`;
      return;
    }
    if (!r.supported) { batch.forEach((f) => fill(f.i, null)); return; }
    batch.forEach((f) => fill(f.i, r.previews[f.path]));
    const errs = batch.map((f) => (r.previews[f.path] || {}).error).filter(Boolean);
    if (errs.length === batch.length && errs[0].startsWith('Карточки отложены')) {
      batch.forEach((f, j) => j && fill(f.i, null));
      files.slice(k + 6).forEach((f, j) => fill(k + 6 + j, { error: errs[0] }));
      if (status) status.textContent = `${total} файлов · картинки не читаются: ${errs[0]}`;
      return;
    }
  }
  if (status && root.isConnected) status.textContent = `${total} файлов`;
}

// ------------------------------------------------------------------ поиск и добавление
const PRESETS = {
  'Bambu Lab X1 Carbon': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 200 },
  'Bambu Lab X1E': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 220 },
  'Bambu Lab P1S': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 150 },
  'Bambu Lab P1P': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 140 },
  'Bambu Lab P2S': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 160 },
  'Bambu Lab A1': { kind: 'bambu', build_volume: [256, 256, 256], power_w: 110 },
  'Bambu Lab A1 mini': { kind: 'bambu', build_volume: [180, 180, 180], power_w: 80 },
  'Bambu Lab A2L': { kind: 'bambu', build_volume: [330, 320, 325], power_w: 150 },
  'Bambu Lab X2D': { kind: 'bambu', build_volume: [256, 256, 260], power_w: 220 },
  'Bambu Lab H2D': { kind: 'bambu', build_volume: [325, 320, 325], power_w: 250 },
  'Bambu Lab H2D Pro': { kind: 'bambu', build_volume: [325, 320, 325], power_w: 250 },
  'Bambu Lab H2S': { kind: 'bambu', build_volume: [340, 320, 340], power_w: 230 },
  'Bambu Lab H2C': { kind: 'bambu', build_volume: [330, 320, 325], power_w: 250 },
  'Elegoo Centauri Carbon': { kind: 'elegoo_sdcp', build_volume: [256, 256, 256], power_w: 150 },
  'Elegoo Centauri Carbon 2': { kind: 'elegoo_cc2', build_volume: [256, 256, 256], power_w: 160 },
  'Elegoo Centauri 2': { kind: 'elegoo_cc2', build_volume: [256, 256, 256], power_w: 150 },
  'Elegoo Saturn 4 Ultra': { kind: 'elegoo_sdcp', technology: 'resin', build_volume: [218, 123, 220], power_w: 70 },
  'Elegoo Saturn 4 Ultra 16K': { kind: 'elegoo_sdcp', technology: 'resin', build_volume: [211, 118, 220], power_w: 70 },
  'Elegoo Mars 5 Ultra': { kind: 'elegoo_sdcp', technology: 'resin', build_volume: [153, 77, 165], power_w: 50 },
  'Elegoo Neptune 4 / 4 Pro': { kind: 'moonraker', build_volume: [225, 225, 265], power_w: 140 },
  'Elegoo Neptune 4 Plus': { kind: 'moonraker', build_volume: [320, 320, 385], power_w: 180 },
  'Elegoo Neptune 4 Max': { kind: 'moonraker', build_volume: [420, 420, 480], power_w: 250 },
  'Anycubic Kobra 3 / 3 V2': { kind: 'anycubic_lan', build_volume: [250, 250, 260], power_w: 140 },
  'Anycubic Kobra 3 Max': { kind: 'anycubic_lan', build_volume: [420, 420, 500], power_w: 250 },
  'Anycubic Kobra S1': { kind: 'anycubic_lan', build_volume: [250, 250, 250], power_w: 160 },
  'Anycubic Kobra S1 Max': { kind: 'anycubic_lan', build_volume: [340, 340, 340], power_w: 200 },
  'Anycubic Kobra 4': { kind: 'anycubic_lan', build_volume: [250, 250, 260], power_w: 150 },
  'Anycubic Kobra X': { kind: 'anycubic_lan', build_volume: [260, 260, 260], power_w: 150 },
  'Anycubic Kobra с Rinkhals (Klipper)': { kind: 'moonraker', build_volume: [250, 250, 260], power_w: 150 },
  'Anycubic Photon P1': { kind: 'anycubic_lan', technology: 'resin', build_volume: [223, 126, 230], power_w: 60 },
  'Anycubic Photon Mono X / X 6K / SE': { kind: 'anycubic_photon', technology: 'resin', build_volume: [192, 120, 245], power_w: 60 },
  'Anycubic Kobra 2 / Kobra (через OctoPrint)': { kind: 'octoprint', build_volume: [220, 220, 250], power_w: 130 },
};

const BRANDS = [
  ['Bambu Lab', 'enclosed', 'X1, P1, P2S, A1, H2'], ['Elegoo', 'bedslinger', 'Centauri, Neptune, Saturn, Mars'],
  ['Anycubic', 'a1mini', 'Kobra, Photon'], ['', 'corexy-open', 'Klipper, OctoPrint, другие'],
];
/** Что сделать на самом принтере, чтобы он подключился: коротко, по шагам. */
const CONNECT_STEPS = {
  bambu: ['На экране принтера откройте <b>Настройки → Сеть (WLAN)</b>', 'Перепишите сюда <b>код доступа</b> (Access Code), 8 символов',
    'Чтобы запускать и останавливать печать отсюда, там же включите <b>LAN Only</b> и <b>Режим разработчика</b>. После этого код меняется — впишите новый'],
  elegoo_cc2: ['На экране принтера включите режим <b>LAN Only</b>', 'Если на принтере задан код доступа — впишите его, если нет — оставьте поле пустым'],
  elegoo_sdcp: ['Принтер должен быть включён и подключён к той же сети. Пароль не нужен'],
  anycubic_lan: ['На экране принтера откройте <b>Настройки → Сеть</b> и включите <b>LAN-режим</b>', 'Облако и приложение Anycubic в этом режиме не работают'],
  anycubic_photon: ['Достаточно адреса. Печатать можно файлы, которые уже лежат на флешке принтера'],
  moonraker: ['Достаточно адреса. API-ключ нужен, только если в Moonraker включена авторизация'],
  octoprint: ['В OctoPrint откройте <b>Настройки → Application Keys</b> и создайте ключ', 'Вставьте его сюда'],
};
/** Какой секрет нужен этому типу подключения: [поле, подпись, обязателен ли, подсказка в поле]. */
const SECRET = {
  bambu: ['access_code', 'Код доступа', true, '8 символов с экрана'], elegoo_cc2: ['access_code', 'Код доступа', false, 'если задан на принтере'],
  octoprint: ['api_key', 'API-ключ', true, ''], moonraker: ['api_key', 'API-ключ', false, 'если включена авторизация'],
};
const presetOf = (model) => PRESETS[Object.keys(PRESETS).find((k) => k.toLowerCase() === String(model || '').toLowerCase())];
const isAdded = (d) => d.already_added || Object.values(S.printers).some(({ config: c }) => c.host === d.host && c.kind === d.kind && (!c.port || !d.port || c.port === d.port));
const artImg = (d) => `<span class="aw-art"><img src="printers/${printerArt(d)}.svg" alt=""></span>`;

/** Окно «Добавить принтер»: поиск → (код доступа) → готово; или вручную: марка → модель → адрес. */
async function addPrinterWizard() {
  if ($('.aw')) return;
  let ctl = null;                                   // идущий поиск
  const m = modal('Добавить принтер', '<div class="aw"></div>', { onClose: () => { if (ctl) ctl.abort(); } });
  const box = $('.aw', m.el);
  const title = (s) => { $('.modal-title', m.root).textContent = s; };
  const found = new Map();
  let last = null;
  if (!S.drivers.length) S.drivers = await guard(() => api('/drivers')) || [];

  function back(fn, text = 'Назад') {
    const b = document.createElement('button');
    b.className = 'btn small aw-back'; b.textContent = `← ${text}`; b.onclick = fn;
    box.prepend(b);
  }

  // ------------------------------------------------ шаг 1: поиск
  function showSearch() {
    title('Добавить принтер');
    box.innerHTML = `<div class="aw-status" role="status"></div><div class="aw-list"></div>
      <div class="aw-foot"><button class="btn" data-manual>Нет в списке? Добавить вручную</button><span class="spacer"></span>
        <details class="aw-net"><summary>Искать в другой сети</summary><form class="row"><input name="net" aria-label="Адрес сети"
          value="${esc(S.discSubnet)}" placeholder="${esc(S.info.subnet || '192.168.1.0/24')}"><button class="btn">Искать</button></form></details></div>`;
    $('[data-manual]', box).onclick = showBrands;
    $('form', box).onsubmit = (e) => { e.preventDefault(); S.discSubnet = e.target.net.value.trim(); search(); };
    drawStatus(); drawList();
  }
  function drawStatus() {
    const el = $('.aw-status', box);
    if (!el) return;
    const n = found.size;
    const count = `${n} ${plural(n, 'принтер', 'принтера', 'принтеров')}`;
    if (ctl) {
      el.innerHTML = `<span class="radar" aria-hidden="true"><i></i><i></i><i></i></span><div><b>${n ? `Нашёл ${count}, ищу дальше…` : 'Ищу принтеры в сети…'}</b>
        <div class="small muted">Обычно до 15 секунд</div></div>`;
    } else if (last && last.error) {
      el.innerHTML = `<span class="aw-ico">⚠️</span><div><b>Поиск не получился</b><div class="small muted">${esc(last.error)}</div></div>
        <span class="spacer"></span><button class="btn small" data-again>↻ Ещё раз</button>`;
    } else if (n) {
      el.innerHTML = `<span class="aw-ico">✅</span><div><b>${plural(n, 'Найден', 'Найдено', 'Найдено')} ${count}</b>
        <div class="small muted">Выберите, какой подключить</div></div><span class="spacer"></span><button class="btn small" data-again>↻ Ещё раз</button>`;
    } else {
      el.innerHTML = `<span class="aw-ico">🔍</span><div><b>Пока никого не нашёл</b><div class="small muted">Сеть ${esc((last && last.subnet) || '')}</div></div>
        <span class="spacer"></span><button class="btn small primary" data-again>↻ Искать ещё раз</button>`;
    }
    if ($('[data-again]', el)) $('[data-again]', el).onclick = search;
  }
  function drawList() {
    const el = $('.aw-list', box);
    if (!el) return;
    if (!found.size) {
      el.innerHTML = ctl ? '<div class="aw-card aw-skel"></div><div class="aw-card aw-skel"></div>'
        : `<div class="aw-tips"><b>Что проверить</b><ul><li>Принтер включён и подключён к Wi-Fi или кабелю</li>
          <li>Компьютер с программой в той же сети: не гостевой Wi-Fi и без VPN</li>
          <li>Anycubic и Centauri 2: на принтере включён режим LAN</li></ul></div>`;
      return;
    }
    const seen = new Set($$('.aw-card', el).map((c) => c.dataset.k));
    el.innerHTML = [...found].map(([k, d]) => {
      const name = d.name || d.model || d.host;
      const sub = [d.model && d.model !== name ? d.model : '', d.host].filter(Boolean).join(' · ');
      return `<button class="aw-card ${seen.has(k) ? '' : 'aw-new'}" data-k="${esc(k)}" ${isAdded(d) ? 'disabled' : ''}>${artImg(d)}
        <span class="aw-txt"><b>${esc(name)}</b><span class="small muted">${esc(sub)}</span></span>
        ${isAdded(d) ? '<span class="badge idle">✓ Уже добавлен</span>' : '<span class="aw-go">Подключить ›</span>'}</button>`;
    }).join('');
    $$('.aw-card', el).forEach((c) => { c.onclick = () => pick(found.get(c.dataset.k)); });
  }
  async function search() {
    if (ctl) ctl.abort();
    const my = ctl = new AbortController();
    found.clear(); last = null;
    drawStatus(); drawList();
    try {
      const resp = await fetch('api/discover/stream?' + new URLSearchParams({ subnet: S.discSubnet }), { signal: my.signal });
      if (resp.status === 401) showLock();
      if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail || resp.statusText);
      const rd = resp.body.getReader(), dec = new TextDecoder();
      let buf = '';
      const put = (d) => { const k = `${d.kind}:${d.host}`, was = found.get(k) || {};
        found.set(k, { ...was, ...Object.fromEntries(Object.entries(d).filter(([, v]) => v !== '' && v != null)) }); };
      for (;;) {
        const { done, value } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop();
        for (const ln of lines.filter(Boolean)) {
          const x = JSON.parse(ln);
          if (x.printer) put(x.printer);
          if (x.done) { x.done.printers.forEach(put); last = x.done; }
          if (x.error) last = { error: x.error };
        }
        if (ctl === my) { drawStatus(); drawList(); }
      }
      if (!last) last = { error: 'Связь с программой прервалась' };
    } catch (e) { if (my.signal.aborted) return; last = { error: e.message || String(e) }; }
    if (ctl !== my) return;
    ctl = null;
    drawStatus(); drawList();
  }

  // ------------------------------------------------ найденный принтер
  function pick(d) {
    const pr = presetOf(d.model) || {};
    showConnect({ code_saved: d.code_saved, kind: d.kind, host: d.host, name: d.saved_name || d.name || d.model || d.host, model: d.model || '', serial: d.serial || '',
      technology: d.technology || pr.technology || 'fdm', port: d.port || 0, build_volume: pr.build_volume, power_w: pr.power_w }, showSearch, true);
  }

  // ------------------------------------------------ вручную: марка → модель
  function showBrands() {
    title('Какой у вас принтер?');
    box.innerHTML = `<div class="aw-grid">${BRANDS.map(([b, art, sub], i) => `<button class="aw-tile" data-i="${i}"><img src="printers/${art}.svg" alt="">
      <b>${esc(b || 'Другой')}</b><span class="small muted">${esc(sub)}</span></button>`).join('')}</div>`;
    back(showSearch, 'К поиску');
    $$('.aw-tile', box).forEach((x) => { x.onclick = () => (BRANDS[+x.dataset.i][0] ? showModels(BRANDS[+x.dataset.i][0]) : showOther()); });
  }
  function showModels(brand) {
    title(brand);
    const list = Object.entries(PRESETS).filter(([k]) => k.startsWith(brand));
    box.innerHTML = `<div class="aw-grid aw-models">${list.map(([k, p]) => `<button class="aw-tile" data-m="${esc(k)}">
      <img src="printers/${printerArt({ ...p, model: k })}.svg" alt=""><b>${esc(k.slice(brand.length + 1))}</b></button>`).join('')}</div>`;
    back(showBrands);
    $$('.aw-tile', box).forEach((x) => { x.onclick = () => { const k = x.dataset.m;
      showConnect({ technology: 'fdm', ...PRESETS[k], name: k, model: k, host: '' }, () => showModels(brand)); }; });
  }
  function showOther() {
    title('Другой принтер');
    box.innerHTML = `<div class="aw-list">${[['moonraker', 'Принтер на Klipper', 'Creality K1 и K2 с root, Voron, самосборные. Подключение через Moonraker'],
      ['octoprint', 'Принтер через OctoPrint', 'Старые принтеры без сети: к ним по USB подключён OctoPrint']]
      .map(([k, n, s]) => `<button class="aw-card" data-kind="${k}">${artImg({})}<span class="aw-txt"><b>${n}</b><span class="small muted">${s}</span></span><span class="aw-go">›</span></button>`).join('')}</div>`;
    back(showBrands);
    $$('.aw-card', box).forEach((x) => { x.onclick = () => showConnect({ kind: x.dataset.kind, technology: 'fdm', name: '', model: '', host: '' }, showOther); });
  }

  // ------------------------------------------------ шаг 2: код доступа и подключение
  function showConnect(cfg, goBack, wasFound = false) {
    title('Подключение');
    let sec = SECRET[cfg.kind];
    if (sec && cfg.code_saved) sec = [sec[0], sec[1], false, 'сохранён с прошлого раза'];
    box.innerHTML = `<form class="aw-form" novalidate><div class="aw-head">${artImg(cfg)}<div class="aw-txt"><b>${esc(cfg.model || cfg.name || 'Принтер')}</b>
        <span class="small muted">${wasFound ? esc(cfg.host) : 'Нужен его адрес в сети'}</span></div></div>
      <ol class="aw-steps">${(cfg.code_saved ? ['Этот принтер уже был в списке, <b>код помню</b>. Просто нажмите «Подключить»'] : CONNECT_STEPS[cfg.kind] || []).map((s) => `<li>${s}</li>`).join('')}</ol>
      <div class="form form-2">
        ${wasFound ? '' : '<label class="field">IP-адрес принтера<input name="host" inputmode="decimal" placeholder="192.168.1.50" autocomplete="off"></label>'}
        ${sec ? `<label class="field">${sec[1]}${sec[2] ? '' : ' (необязательно)'}<input name="secret" class="aw-code" placeholder="${esc(sec[3])}" autocomplete="off" autocapitalize="off" spellcheck="false"></label>` : ''}
        <label class="field">Как назвать<input name="name" value="${esc(cfg.name)}" placeholder="Например: Bambu №1"></label></div>
      <div class="aw-res" role="status"></div>
      <div class="row"><span class="spacer"></span><button class="btn primary big" data-go>Подключить</button></div></form>`;
    back(goBack);
    const f = $('form', box), out = $('.aw-res', box), go = $('[data-go]', box);
    (f.host || f.secret || f.elements.name).focus();
    const body = () => ({ ...cfg, host: f.host ? f.host.value.trim() : cfg.host, name: f.elements.name.value.trim() || cfg.name || cfg.model || (f.host ? f.host.value.trim() : cfg.host),
      ...(sec ? { [sec[0]]: f.secret.value.trim() } : {}) });
    const need = (inp, text) => { inp.focus(); inp.setAttribute('aria-invalid', 'true'); out.innerHTML = `<div class="aw-bad">${esc(text)}</div>`; };
    f.oninput = (e) => e.target.removeAttribute('aria-invalid');
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (f.host && !f.host.value.trim()) return need(f.host, 'Впишите IP-адрес: он есть на экране принтера, в настройках сети');
      if (sec && sec[2] && !f.secret.value.trim()) return need(f.secret, `Впишите: ${sec[1].toLowerCase()}`);
      const b = body();
      if (isAdded(b)) return need(f.host || f.elements.name, 'Этот принтер уже добавлен');
      go.disabled = true; go.textContent = 'Подключаю…';
      out.innerHTML = '<div class="aw-wait"><span class="spin"></span> Проверяю связь с принтером, до 20 секунд</div>';
      const res = await api('/printers/test', { method: 'POST', json: b }).catch((x) => ({ ok: false, error: x.message }));
      if (!f.isConnected) return undefined;
      go.disabled = false; go.textContent = 'Подключить';
      if (res.ok) return add({ ...b, host: res.moved_to || b.host, serial: b.serial || res.serial || '', model: b.model || res.model || '' }, res.warning);
      out.innerHTML = `<div class="aw-bad"><b>Не подключился</b><br>${esc(res.error || 'Принтер не ответил')}</div>
        <div class="row"><button class="btn small" type="button" data-diag>🩺 Найти причину</button>
          <button class="btn small" type="button" data-anyway>Добавить без проверки</button></div>`;
      $('[data-diag]', out).onclick = () => diagnose(body(), (host) => { if (f.host) f.host.value = host; cfg.host = host; f.requestSubmit(); });
      $('[data-anyway]', out).onclick = () => add(body());
      return undefined;
    };
  }
  async function add(b, warning) {
    const pr = presetOf(b.model);
    if (pr && !b.build_volume) b = { ...b, build_volume: pr.build_volume, power_w: pr.power_w, technology: pr.technology || b.technology };
    const res = await guard(() => api('/printers', { method: 'POST', json: b }));
    if (!res) return;
    await refreshPrinters();
    found.forEach((d) => { if (d.host === b.host && d.kind === b.kind) d.already_added = true; });
    title('Готово');
    const left = [...found.values()].filter((d) => !isAdded(d)).length;
    box.innerHTML = `<div class="aw-done"><div class="aw-ok">✓</div>${artImg(b)}<h2>${esc(b.name)}</h2><p class="muted">Принтер подключён</p>
      ${warning ? `<div class="aw-warn small">${esc(warning)}</div>` : ''}
      ${b.build_volume && b.build_volume[0] ? '' : '<p class="small muted">Размер стола неизвестен — его можно указать в настройках принтера.</p>'}
      <div class="row" style="justify-content:center"><button class="btn" data-more>${left ? `Подключить ещё (${left})` : 'Добавить ещё один'}</button>
        <button class="btn primary" data-close>Готово</button></div></div>`;
    $('[data-more]', box).onclick = showSearch;
    $('[data-close]', box).onclick = m.close;
    $('[data-close]', box).focus();
  }

  showSearch();
  search();
}

/** Код на принтере сменился: одно поле, проверка и сохранение. Остальные настройки не трогаем. */
function newCode(id) {
  const cfg = S.printers[id].config, sec = SECRET[cfg.kind];
  const m = modal('Новый код', `<form class="aw-form"><div class="aw-head">${artImg(cfg)}<div class="aw-txt"><b>${esc(cfg.name)}</b><span class="small muted">${esc(cfg.host)}</span></div></div>
    <ol class="aw-steps">${CONNECT_STEPS[cfg.kind].map((s) => `<li>${s}</li>`).join('')}</ol>
    <label class="field">${sec[1]}<input name="secret" class="aw-code" placeholder="${esc(sec[3])}" autocomplete="off" autocapitalize="off" spellcheck="false" required></label>
    <div class="aw-res" role="status"></div><div class="row"><span class="spacer"></span><button class="btn primary big">Сохранить</button></div></form>`);
  const f = $('form', m.el), out = $('.aw-res', f), go = $('.btn.primary', f);
  f.secret.focus();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const body = { ...cfg, [sec[0]]: f.secret.value.trim() };
    go.disabled = true;
    out.innerHTML = '<div class="aw-wait"><span class="spin"></span> Проверяю код, до 20 секунд</div>';
    const r = await api('/printers/test', { method: 'POST', json: body }).catch((x) => ({ ok: false, error: x.message }));
    go.disabled = false;
    if (!r.ok) { out.innerHTML = `<div class="aw-bad">${esc(r.error || 'Принтер не ответил')}</div>`; f.secret.select(); return; }
    if (await guard(() => api(`/printers/${id}`, { method: 'PUT', json: { [sec[0]]: body[sec[0]] } }), 'Код сохранён')) { m.close(); refreshPrinters(); }
  };
}

/** Пошаговая проверка связи; useHost(адрес) — если принтер нашёлся по другому адресу. */
async function diagnose(body, useHost) {
  const d = modal('Почему не подключается', '<div class="aw-wait"><span class="spin"></span> Проверяю сеть, порты и вход. До минуты</div>');
  const r = await guard(() => api('/printers/diagnose', { method: 'POST', json: body }));
  if (!r) { d.close(); return; }
  d.el.innerHTML = `<ul class="issues">${r.steps.map((s) => `<li class="${s.ok ? 'ok' : 'error'}">${s.ok ? '✓' : '✗'} <b>${esc(s.step)}</b>: ${esc(s.detail)}</li>`).join('')}</ul>
    ${r.suggest_host ? `<p><button class="btn primary" id="diag-host">Использовать адрес ${esc(r.suggest_host)}</button></p>` : ''}
    <p class="small muted" style="margin-top:10px">${r.ok ? 'Всё в порядке.' : 'Не получается исправить — пришлите снимок этого окна.'}</p>`;
  if (r.suggest_host) $('#diag-host', d.el).onclick = () => { d.close(); useHost(r.suggest_host); };
}

/** Настройки уже добавленного принтера: главное сверху, остальное — под «Дополнительно». */
function editPrinter(cfg) {
  const kinds = S.drivers;
  const bv = cfg.build_volume || [0, 0, 0];
  const sec = SECRET[cfg.kind];
  const field = (label, name, value, attrs = '') => `<label class="field">${label}<input name="${name}" value="${esc(value ?? '')}" ${attrs}></label>`;
  const m = modal('Настройки принтера', `
    <div class="aw-head">${artImg(cfg)}<div class="aw-txt"><b>${esc(cfg.name)}</b><span class="small muted">${esc(cfg.model || '')}</span></div><span class="spacer"></span>
      <label class="switch"><input type="checkbox" name="enabled" ${cfg.enabled !== false ? 'checked' : ''}><i></i><span>Подключён</span></label></div>
    <div class="form form-2" style="margin-top:16px">
      ${field('Название', 'name', cfg.name)}
      ${field('IP-адрес', 'host', cfg.host, 'inputmode="decimal"')}
      ${sec ? field(sec[1], sec[0], cfg[sec[0]], `class="aw-code" autocomplete="off" placeholder="${esc(sec[3])}"`) : ''}
      ${field('Мощность, Вт (для расчёта стоимости)', 'power_w', cfg.power_w || '', 'type="number" min="0"')}
    </div>
    <div class="aw-res" role="status"></div>
    <details class="aw-more"><summary>Дополнительно</summary><div class="form form-2">
      <label class="field">Модель<input name="model" value="${esc(cfg.model || '')}" list="model-list"><datalist id="model-list">${Object.keys(PRESETS).map((k) => `<option>${esc(k)}</option>`).join('')}</datalist></label>
      <label class="field">Тип подключения<select name="kind">${kinds.map((d) => `<option value="${d.kind}" ${d.kind === cfg.kind ? 'selected' : ''}>${esc(d.title)}</option>`).join('')}</select></label>
      <label class="field">Чем печатает<select name="technology"><option value="fdm" ${cfg.technology !== 'resin' ? 'selected' : ''}>Пластик (FDM)</option><option value="resin" ${cfg.technology === 'resin' ? 'selected' : ''}>Смола</option></select></label>
      <div class="field">Область печати, мм<span class="row aw-xyz">${['x', 'y', 'z'].map((a, i) => `<input name="b${a}" type="number" min="0" aria-label="${a.toUpperCase()}" placeholder="${a.toUpperCase()}" value="${bv[i] || ''}">`).join('<span>×</span>')}</span></div>
      ${['bambu', 'elegoo_sdcp', 'elegoo_cc2'].includes(cfg.kind) ? field('Серийный номер', 'serial', cfg.serial, 'placeholder="определится сам"') : ''}
      ${field('Порт', 'port', cfg.port || '', 'type="number" min="0" placeholder="обычный"')}
    </div></details>
    <div class="row aw-foot"><button class="btn danger" id="del">Удалить</button><span class="spacer"></span>
      <button class="btn" id="test">Проверить связь</button><button class="btn primary" id="save">Сохранить</button></div>`);
  const f = m.el, inp = (n) => $(`[name="${n}"]`, f), out = $('.aw-res', f);
  const val = () => {
    const g = (n, d = '') => (inp(n) ? inp(n).value.trim() : d);
    return { id: cfg.id, kind: g('kind'), name: g('name') || g('host'), host: g('host'), model: g('model'), serial: g('serial', cfg.serial || ''),
      access_code: g('access_code', cfg.access_code || ''), api_key: g('api_key', cfg.api_key || ''), port: +g('port') || 0, technology: g('technology'),
      build_volume: [+g('bx') || 0, +g('by') || 0, +g('bz') || 0], power_w: +g('power_w') || 0, enabled: inp('enabled').checked };
  };
  // выбрали модель из списка — размеры и мощность подставятся сами
  inp('model').onchange = () => {
    const p = presetOf(inp('model').value);
    if (!p) return;
    p.build_volume.forEach((v, i) => { inp('b' + 'xyz'[i]).value = v; });
    inp('power_w').value = p.power_w; inp('technology').value = p.technology || 'fdm';
  };
  const save = async () => {
    const r = await guard(() => api(`/printers/${cfg.id}`, { method: 'PUT', json: val() }), 'Сохранено');
    if (r) { m.close(); await refreshPrinters(); }
  };
  $('#test', f).onclick = async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    out.innerHTML = '<div class="aw-wait"><span class="spin"></span> Проверяю связь, до 20 секунд</div>';
    const r = await api('/printers/test', { method: 'POST', json: val() }).catch((x) => ({ ok: false, error: x.message }));
    b.disabled = false;
    if (r.ok) {
      if (r.serial && inp('serial') && !inp('serial').value) inp('serial').value = r.serial;
      if (r.model && !inp('model').value) inp('model').value = r.model;
      if (r.moved_to) inp('host').value = r.moved_to;
      out.innerHTML = `<div class="aw-good">✓ Связь есть</div>${r.warning ? `<div class="aw-warn small">${esc(r.warning)}</div>` : ''}`;
      return;
    }
    out.innerHTML = `<div class="aw-bad"><b>Нет связи</b><br>${esc(r.error || 'Принтер не ответил')}</div><button class="btn small" data-diag>🩺 Найти причину</button>`;
    $('[data-diag]', out).onclick = () => diagnose(val(), (host) => { inp('host').value = host; out.innerHTML = '<div class="aw-good">Новый адрес подставлен, нажмите «Сохранить»</div>'; });
  };
  $('#save', f).onclick = save;
  $('#del', f).onclick = async () => {
    if (!confirmBox(`Удалить принтер «${cfg.name}» из списка? История печати останется.`)) return;
    if (await guard(() => api(`/printers/${cfg.id}`, { method: 'DELETE' }), 'Удалён')) { m.close(); refreshPrinters(); }
  };
}

// ------------------------------------------------------------------ каталог моделей
const isMold = (it) => it.kind === 'mesh' && /_(opalubka|forma)\.3mf$/i.test(it.filename);
const CATS = [
  ['all', 'Все', () => true],
  ['models', 'Модели', (it) => it.kind === 'mesh' && !isMold(it)],
  ['molds', 'Опалубки', isMold],
  ['print', 'Для печати', (it) => it.kind !== 'mesh'],
];
const CAT_EMPTY = {
  all: 'Каталог пуст — нажмите «＋ Новая модель» или перетащите файлы в окно',
  models: 'Моделей пока нет — нажмите «＋ Новая модель» (STL, OBJ, 3MF)',
  molds: 'Форм пока нет — откройте модель и нажмите «🫖 Форма»',
  print: 'Файлов для печати пока нет — нарежьте модель («🛠 Подготовка») или загрузите G-code / 3MF / файл смолы',
};

async function renderLibrary() {
  const items = await api('/library');
  S.cat = S.cat || localStorageGet('cat') || 'all';
  S.q = S.q || '';
  const el = view('models-body');
  const byId = Object.fromEntries(items.map((it) => [it.id, it]));
  // нарезки и исправленные копии живут внутри карточки своей модели; отдельно — только во вкладке «Для печати»
  const child = (it) => !!(it.source_id && byId[it.source_id]);
  items.forEach((it) => { it.versions = items.filter((x) => x.source_id === it.id); });
  const test = (cat) => (it) => (CATS.find(([id]) => id === cat) || CATS[0])[2](it) && (cat === 'print' ? it.role !== 'prepared' : !child(it));
  const folders = [...new Set(items.map((i) => i.folder).filter(Boolean))].sort((x, y) => x.localeCompare(y, 'ru'));
  if (S.folder && !folders.includes(S.folder)) S.folder = '';
  if (S.onPrinter && !S.printers[S.onPrinter]) S.onPrinter = '';
  const inFolder = (it) => !S.folder || it.folder === S.folder;
  const top = items.filter((i) => !child(i));
  const printers = S.order.map((id) => S.printers[id]).filter(Boolean);
  el.innerHTML = `
    ${modelsTitle('Каталог', '<button class="btn primary" id="new-model">＋ Добавить файлы</button>')}
    <input type="file" id="file" multiple hidden>
    <div class="row cat-bar">
      <div class="chips">${CATS.map(([id, t]) => `<button class="chip ${id === S.cat ? 'active' : ''}" data-cat="${id}">${t} <span>${items.filter(test(id)).filter(inFolder).length}</span></button>`).join('')}</div>
      <span class="spacer"></span>
      ${printers.length ? `<select id="cat-printer" aria-label="Показать модели, которые есть на принтере"><option value="">Все принтеры</option>${printers.map((p) => `<option value="${p.config.id}" ${p.config.id === S.onPrinter ? 'selected' : ''}>Есть для: ${esc(p.config.name)}</option>`).join('')}</select>` : ''}
      <input id="cat-q" type="search" placeholder="Поиск по названию" value="${esc(S.q)}" style="width:220px">
    </div>
    ${folders.length ? `<div class="chips folder-bar"><button class="chip ${S.folder ? '' : 'active'}" data-folder="">Все папки</button>${folders.map((f) => `<button class="chip ${f === S.folder ? 'active' : ''}" data-folder="${esc(f)}">📁 ${esc(f)} <span>${top.filter((i) => i.folder === f).length}</span></button>`).join('')}</div>` : ''}
    <div id="uploads" class="small muted"></div>
    <div id="catalog" class="catalog"></div>
    <p class="small muted drop-hint">Каталог общий для всех принтеров и устройств. Файлы можно перетащить в это окно: STL, OBJ, 3MF, G-code, файлы смолы.
      Метки на карточке: <span class="ptag on">🖨 принтер</span> файл уже на нём, <span class="ptag">✂ принтер</span> нарезка готова.</p>`;
  const fill = () => {
    const q = S.q.trim().toLowerCase();
    const list = items.filter(test(S.cat)).filter(inFolder).filter((it) => !S.onPrinter || it.printers[S.onPrinter])
      .filter((it) => !q || `${it.filename} ${it.folder || ''}`.toLowerCase().includes(q));
    const box = $('#catalog');
    if (!list.length) { box.innerHTML = `<div class="panel empty" style="grid-column:1/-1">${q || S.onPrinter ? 'Ничего не найдено' : S.folder ? 'В этой папке таких файлов нет' : CAT_EMPTY[S.cat]}</div>`; return; }
    box.innerHTML = list.map(catalogCard).join('');
    bindCatalog(box, byId, folders);
    list.filter((it) => it.kind === 'mesh' && !it.has_thumb).forEach((it) => queueThumb(it.id));
  };
  fill();
  $$('[data-cat]', el).forEach((x) => { x.onclick = () => { S.cat = x.dataset.cat; localStorageSet('cat', S.cat); renderLibrary(); }; });
  $$('[data-folder]', el).forEach((x) => { x.onclick = () => { S.folder = x.dataset.folder; renderLibrary(); }; });
  if ($('#cat-printer')) $('#cat-printer').onchange = (e) => { S.onPrinter = e.target.value; fill(); };
  $('#cat-q').oninput = (e) => { S.q = e.target.value; fill(); };
  const input = $('#file');
  $('#new-model').onclick = () => input.click();
  input.onchange = () => uploadFiles(input.files);
  // перетаскивание файлов в любое место страницы
  const main = $('#main');
  main.ondragover = (e) => { e.preventDefault(); main.classList.add('drag-over'); };
  main.ondragleave = (e) => { if (e.target === main) main.classList.remove('drag-over'); };
  main.ondrop = (e) => { e.preventDefault(); main.classList.remove('drag-over'); if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files); };
}

/** Метки: на каких принтерах модель уже есть. Нажатие — печать на этом принтере. */
function printerTags(it) {
  return S.order.filter((id) => (it.printers || {})[id] && S.printers[id]).map((id) => {
    const on = it.printers[id] === 'on', name = S.printers[id].config.name;
    return `<button class="ptag ${on ? 'on' : ''}" data-tag="${it.id}" data-pid="${id}" title="${on ? `Файл уже лежит на «${esc(name)}»` : `Нарезка для «${esc(name)}» готова`}. Нажмите, чтобы напечатать">${on ? '🖨' : '✂'} ${esc(name)}</button>`;
  }).join('');
}

function catalogCard(it) {
  const s = it.summary || {};
  const mat = s.material_ml ? fmtNum(s.material_ml, 1) + ' мл' : s.material_g ? fmtNum(s.material_g, 1) + ' г' : '';
  const kind = isMold(it) ? 'Опалубка / форма' : (KIND_RU[it.kind] || it.kind);
  const meta = [kind, s.time_s ? fmtDur(s.time_s) + (it.kind === 'mesh' ? '*' : '') : '', mat, fmtSize(it.size)].filter(Boolean).join(' · ');
  const thumb = it.has_thumb ? `<img loading="lazy" src="api/library/${it.id}/thumbnail" alt="">`
    : `<div class="cthumb-ph">${it.kind === 'mesh' ? '⏳' : it.kind === 'resin' ? '🧪' : '🧾'}</div>`;
  const main = it.kind === 'other' ? '' : `<button class="btn small primary" data-send="${it.id}">▶ Печать</button>${it.kind !== 'mesh' ? ''
    : `<button class="btn small" data-prep="${it.id}">🛠 Подготовка</button>${isMold(it) ? '' : `<button class="btn small" data-mold="${it.id}" title="Пластиковая форма для литья или опалубка под силикон">🫖 Форма</button>`}`}`;
  const tags = printerTags(it);
  return `<div class="panel citem" data-id="${it.id}">
    <div class="cthumb" data-thumb="${it.id}">${thumb}</div>
    <div class="cbody">
      <div class="cname" title="${esc(it.filename)}">${esc(it.filename)}</div>
      <div class="small muted">${it.folder ? `📁 ${esc(it.folder)} · ` : ''}${esc(meta)}${it.for_model ? ` · ${esc(it.for_model)}` : ''}</div>
      ${tags ? `<div class="ptags">${tags}</div>` : ''}
      ${it.analysis && it.analysis.error ? `<div class="small" style="color:var(--err)">${esc(it.analysis.error)}</div>` : ''}
      <div class="cact">${main}</div>
      <div class="cicons">
        <button class="btn small" data-info="${it.id}" title="Подробности">ℹ</button>
        <button class="btn small" data-cost="${it.id}" title="Стоимость">₸</button>
        <button class="btn small" data-file="${it.id}" title="Название, папка, нарезки">✎${it.versions && it.versions.length ? ` ${it.versions.length}` : ''}</button>
        <a class="btn small" href="api/library/${it.id}/download" title="Скачать">⬇</a>
        <button class="btn small danger" data-del="${it.id}" title="Удалить">🗑</button></div>
    </div></div>`;
}

function bindCatalog(box, byId, folders) {
  $$('[data-send]', box).forEach((b) => { b.onclick = () => sendDialog(b.dataset.send); });
  $$('[data-tag]', box).forEach((b) => { b.onclick = () => sendDialog(b.dataset.tag, b.dataset.pid); });
  $$('[data-prep]', box).forEach((b) => { b.onclick = () => { S.prepare.id = b.dataset.prep; localStorageSet('prepare_id', S.prepare.id); setTab('models', 'prepare'); }; });
  $$('[data-info]', box).forEach((b) => { b.onclick = () => itemInfo(b.dataset.info); });
  $$('[data-mold]', box).forEach((b) => { b.onclick = () => { moldState().id = b.dataset.mold; localStorageSet('mold_id', b.dataset.mold); setTab('models', 'mold'); }; });
  $$('[data-cost]', box).forEach((b) => { b.onclick = () => { S.calcItem = b.dataset.cost; setTab('models', 'calc'); }; });
  $$('[data-file]', box).forEach((b) => { b.onclick = () => fileDialog(byId[b.dataset.file], folders); });
  $$('[data-del]', box).forEach((b) => {
    b.onclick = async () => {
      const n = byId[b.dataset.del].versions.length;
      if (!confirmBox(`Удалить «${byId[b.dataset.del].filename}» из каталога${n ? ` вместе с её нарезками и копиями (${n})` : ''}? С принтеров файлы не удаляются.`)) return;
      await guard(() => api(`/library/${b.dataset.del}`, { method: 'DELETE' })); renderLibrary();
    };
  });
}

/** Название, папка и что уже нарезано из этой модели. */
function fileDialog(it, folders) {
  const stem = it.filename.replace(/(\.gcode)?\.[^.]+$/i, '');
  const m = modal('Файл в каталоге', `<form class="aw-form"><div class="form form-2">
      <label class="field">Название<input name="name" value="${esc(stem)}" maxlength="150" required></label>
      <label class="field">Папка<input name="folder" value="${esc(it.folder || '')}" list="folder-list" maxlength="60" placeholder="без папки"><datalist id="folder-list">${folders.map((f) => `<option>${esc(f)}</option>`).join('')}</datalist></label></div>
    ${it.versions.length ? `<div><b class="small">Сделано из этой модели</b>${it.versions.map((v) => `<div class="ck-item"><span class="ck-ic">${v.role === 'sliced' ? '✂' : '🛠'}</span>
      <span class="aw-txt">${v.role === 'sliced' ? `Нарезка: ${esc(v.for_model || 'принтер не указан')}` : 'Исправленная копия'}<span class="small muted">${[v.summary && v.summary.time_s ? fmtDur(v.summary.time_s) : '', fmtSize(v.size), fmtDate(v.uploaded_at)].filter(Boolean).join(' · ')}</span></span>
      <a class="btn small" href="api/library/${v.id}/download" title="Скачать">⬇</a><button type="button" class="btn small danger" data-vdel="${v.id}" title="Удалить">🗑</button></div>`).join('')}</div>` : ''}
    <div class="row"><span class="spacer"></span><button class="btn primary">Сохранить</button></div></form>`);
  const f = $('form', m.el);
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (await guard(() => api(`/library/${it.id}`, { method: 'PUT', json: { name: f.elements.name.value, folder: f.elements.folder.value } }), 'Сохранено')) { m.close(); renderLibrary(); }
  };
  $$('[data-vdel]', f).forEach((b) => { b.onclick = async () => {
    if (await guard(() => api(`/library/${b.dataset.vdel}`, { method: 'DELETE' }))) b.closest('.ck-item').remove();
  }; });
}

// превью 3D-моделей: рисуются по очереди в браузере и сохраняются на сервере
const thumbQueue = [];
let thumbBusy = false;
function queueThumb(id) {
  if (!thumbQueue.includes(id)) thumbQueue.push(id);
  if (!thumbBusy) runThumbs();
}
async function runThumbs() {
  thumbBusy = true;
  try {
    const { renderThumbnail } = await import('./viewer.js');
    while (thumbQueue.length) {
      const id = thumbQueue.shift();
      try {
        const data = await renderThumbnail(`api/library/${id}/mesh.stl`);
        await api(`/library/${id}/thumbnail`, { method: 'POST', json: { data_url: data } });
        const slot = $(`[data-thumb="${id}"]`);
        if (slot) slot.innerHTML = `<img src="${data}" alt="">`;
      } catch { const slot = $(`[data-thumb="${id}"]`); if (slot) slot.innerHTML = '<div class="cthumb-ph">🧊</div>'; }
    }
  } finally { thumbBusy = false; }
}

function uploadFiles(files) {
  const box = $('#uploads');
  return Promise.all([...files].map((file) => new Promise((resolve) => {
    const row = document.createElement('div');
    row.textContent = `⬆ ${file.name}: 0%`;
    box.appendChild(row);
    const fd = new FormData();
    fd.append('file', file);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', 'api/library?' + new URLSearchParams({ folder: S.folder || '' }));
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) row.textContent = `⬆ ${file.name}: ${Math.round((e.loaded / e.total) * 100)}%${e.loaded === e.total ? ' — анализ…' : ''}`; };
    xhr.onload = () => {
      if (xhr.status < 300) { row.textContent = `✓ ${file.name}`; } else { row.textContent = `✗ ${file.name}: ${xhr.responseText}`; }
      resolve();
    };
    xhr.onerror = () => { row.textContent = `✗ ${file.name}: ошибка сети`; resolve(); };
    xhr.send(fd);
  }))).then(() => { if (S.tab === 'models' && S.sub === 'list') renderLibrary(); });
}

// ------------------------------------------------------------------ формы для литья и опалубки
// Страница «Формы»: выбор, что отливаем; 3D — отливка и форма на своих местах, шов, воронки;
// параметры по группам, пересборка на лету; в каталог — по кнопке, детали STL — архивом.
const MOLD_KINDS = [
  ['silicone_box', '🧱', 'Опалубка под силикон',
    'Печатаете стенки вокруг модели и заливаете силикон: получается мягкая многоразовая форма для сложных моделей с зацепами.'],
  ['two_part', '🫖', 'Пластиковая форма — сразу отливка',
    'Печатаете две половины по форме модели и льёте прямо в них воск, мыло, гипс, бетон или смолу. Замки, шов, воронка и воздушники уже на месте.'],
];
const MOLD_DEFAULTS = {
  two_part: { material: 'wax', shape: 'contour', axis: 'auto', offset: null, lock: 'tongue', pry: true, wall: 4, bands: true, chamfer: 1,
    funnel_d: 18, sprue_d: 6, flare: 2, vent_d: 2.5, wick: false, wick_d: 2, clearance: 0.3, shrinkage: null, sprue_points: null },
  silicone_box: { shape: 'contour', gap: 7, over: null, wall: 2.4, fastening: 'printed', with_base: false },
};

function moldState() {
  if (!S.mold) {
    let saved = {};
    try { saved = JSON.parse(localStorageGet('mold_opts') || '{}'); } catch { saved = {}; }
    S.mold = { id: localStorageGet('mold_id') || '', kind: localStorageGet('mold_kind') || 'silicone_box', rotate: [0, 0, 0],
      opts: { two_part: { ...MOLD_DEFAULTS.two_part, ...(saved.two_part || {}), offset: null, sprue_points: null },
        silicone_box: { ...MOLD_DEFAULTS.silicone_box, ...(saved.silicone_box || {}) } },
      viewer: null, preview: null, explode: false, pick: false, seq: 0, timer: null };
  }
  return S.mold;
}

function saveMoldOpts() {
  const M = moldState();
  const keep = (o) => Object.fromEntries(Object.entries(o).filter(([k]) => !['offset', 'sprue_points'].includes(k)));
  localStorageSet('mold_opts', JSON.stringify({ two_part: keep(M.opts.two_part), silicone_box: M.opts.silicone_box }));
}

function moldParamsHtml(kind, mats) {
  const o = moldState().opts[kind];
  const num = (k, label, step, min, max, title = '') => `<label class="field" ${title ? `title="${esc(title)}"` : ''}>${label}
    <input data-mo="${k}" type="number" step="${step}" min="${min}" max="${max}" value="${o[k] ?? ''}"></label>`;
  const chk = (k, label, title = '') => `<label class="row small" ${title ? `title="${esc(title)}"` : ''}><input type="checkbox" data-mo="${k}" ${o[k] ? 'checked' : ''}> ${label}</label>`;
  const sel = (k, label, opts, title = '') => `<label class="field" ${title ? `title="${esc(title)}"` : ''}>${label}<select data-mo="${k}">${opts.map(([v, t]) =>
    `<option value="${esc(v)}" ${String(o[k]) === String(v) ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
  if (kind === 'silicone_box') {
    return `<div class="mgroup"><h4>Опалубка</h4><div class="form form-2">
      ${sel('shape', 'Форма стенок', [['contour', 'по контуру модели'], ['box', 'прямоугольный короб']], 'По контуру — силикона уходит в 2–3 раза меньше')}
      ${num('gap', 'Отступ от модели, мм', 0.5, 3, 30, 'Толщина силиконовой формы по бокам')}
      ${num('over', 'Силикон над моделью, мм', 0.5, 3, 30, 'Пусто — по высоте модели: 4–8 мм')}
      ${num('wall', 'Стенки опалубки, мм', 0.2, 1.2, 6)}
      ${sel('fastening', 'Крепление стенок', [['printed', 'печатные скобы'], ['clips', 'прищепки / зажимы'], ['bolts', 'болты M3'], ['none', 'без креплений']])}
      </div><div class="checks">${chk('with_base', 'печатать дно', 'Обычно не нужно — стенки ставятся на ровный стол вокруг модели')}</div></div>`;
  }
  const castMats = mats.filter((m) => m.id !== 'silicone');
  return `
    <div class="mgroup"><h4>Что льёте</h4><div class="form form-2">
      ${sel('material', 'Материал', castMats.map((m) => [m.id, m.name]), 'По материалу — поправка на усадку и вес заливки')}
      ${num('shrinkage', 'Усадка, %', 0.1, 0, 20, 'Пусто — по материалу: воск 1 %, бетон 0,5 %, смола 0,2 %')}
    </div></div>
    <div class="mgroup"><h4>Шов и замки</h4><div class="form form-2">
      ${sel('axis', 'Шов', [['auto', 'авто — без зацепов'], ['y', 'вертикальный, вдоль X'], ['x', 'вертикальный, вдоль Y'], ['z', 'горизонтальный']],
    'Плоскость, по которой форма раскрывается на половины. Авто перебирает варианты и берёт тот, где отливка выходит легче')}
      ${sel('lock', 'Как держатся половины', [['tongue', 'выступ и паз'], ['pins', 'штырьки'], ['both', 'оба замка'], ['none', 'без замков']],
    'Выступ и паз идёт рамкой вокруг полости и не даёт материалу протечь по шву; штырьки держат от сдвига')}
      <label class="field mo-span" title="Двигайте плоскость шва, чтобы он не прошёл по лицу модели">Положение шва, мм
        <span class="row"><input type="range" data-mo="offset" step="0.5" style="flex:1"><span class="small" id="mo-offset-val">авто</span>
        <button class="btn small" id="mo-offset-auto" title="Вернуть автоматический выбор">авто</button></span></label>
    </div><div class="checks ${o.shape === 'box' ? '' : 'hidden'}">${chk('pry', 'выемки для разъёма', 'Лунки на шве по бокам — за них форму разжимают')}</div></div>
    <div class="mgroup"><h4>Корпус</h4><div class="form form-2">
      ${sel('shape', 'Форма корпуса', [['contour', 'по форме модели'], ['box', 'блок']],
    'По форме — оболочка вокруг модели со стенкой одной толщины: пластика в 2–3 раза меньше, стягивается стяжками через ушки. Блок — проще, стягивается резинками')}
      ${num('wall', 'Стенка, мм', 0.5, 1.5, 10, '2,5–4 мм хватает почти всегда; под бетон — от 4 мм')}
      <span class="${o.shape === 'box' ? '' : 'hidden'}">${num('chamfer', 'Фаска по краям, мм', 0.5, 0, 3)}</span>
    </div><div class="checks ${o.shape === 'box' ? '' : 'hidden'}">${chk('bands', 'канавки под резинки', 'Резинки стягивают половины, пока материал застывает')}</div></div>
    <div class="mgroup"><h4>Воронка и воздух</h4><div class="form form-2">
      ${num('funnel_d', 'Ширина воронки, мм', 1, 6, 40, 'Сюда льёте: шире — легче попасть струёй, но в воронке застывает больше')}
      ${num('sprue_d', 'Отверстие в полость, мм', 0.5, 3, 20, 'Меньше — аккуратнее след на отливке, больше — свободнее идёт густой материал')}
      ${num('flare', 'Крутизна воронки', 0.5, 1, 4, '1 — прямой конус; больше — канал узкий почти до верха')}
      ${num('vent_d', 'Воздушники, мм', 0.5, 0, 6, 'Тонкие каналы из «куполов» полости, где иначе останется пузырь. 0 — без них')}
    </div>
    <div class="row small" style="margin-top:6px;gap:6px;flex-wrap:wrap">
      <button class="btn small" id="mo-pick" title="Скрыть форму и кликнуть по модели — туда встанет воронка (до 4 точек)">📍 Указать, куда лить</button>
      <button class="btn small" id="mo-pick-reset">↺ на макушку (авто)</button>
      <span class="muted" id="mo-points"></span></div></div>
    <div class="mgroup"><h4>Свеча</h4><div class="form form-2">
      ${num('wick_d', 'Толщина фитиля, мм', 0.5, 0.5, 8)}</div>
      <div class="checks">${chk('wick', 'держатель фитиля и отверстие в дне', 'Шайба с прорезью на воронку держит фитиль по оси, пока воск застывает')}</div></div>
    <details class="mgroup"><summary><b>Дополнительно</b></summary><div class="form form-2" style="margin-top:8px">
      ${num('clearance', 'Зазор в замках, мм', 0.05, 0.05, 1, 'Если половины не сходятся — 0,4 мм')}</div></details>`;
}

async function renderMold() {
  const M = moldState();
  const items = (await api('/library')).filter((i) => i.kind === 'mesh' && !isMold(i));
  if (!items.length) {
    view('models-body').innerHTML = `${modelsTitle('Формы для литья')}<div class="panel empty"><h3>Нет 3D-моделей</h3>
      <p>Загрузите STL, OBJ или 3MF в каталог — по любой модели можно сделать форму.</p></div>`;
    return;
  }
  if (!items.find((i) => i.id === M.id)) M.id = items[0].id;
  const mats = await api('/mold/materials');
  view('models-body').innerHTML = `
  <div class="row" style="margin-bottom:12px;gap:12px;align-items:flex-end">
    <button class="btn small" data-mnav="list" style="align-self:center">← Все модели</button>
    <h2 style="margin:0;align-self:center">Формы для литья</h2><span class="spacer"></span>
    <label class="field">Модель<select id="mo-item">${items.map((i) => `<option value="${i.id}" ${i.id === M.id ? 'selected' : ''}>${esc(i.filename)}</option>`).join('')}</select></label>
    <button class="btn small" data-mnav="calc" style="align-self:center">₸ Калькулятор</button>
  </div>
  <div class="mk-cards">${MOLD_KINDS.map(([k, ic, t, d]) => `<button class="mk-card ${k === M.kind ? 'active' : ''}" data-mk="${k}">
    <span class="mk-ic">${ic}</span><span><b>${t}</b><span class="small muted">${d}</span></span></button>`).join('')}</div>
  <div class="cols">
    <div class="panel">
      <div id="mold-viewer"><div class="mv-status" id="mv-status">Собираю форму…</div></div>
      <div class="row small mv-bar">
        <button class="btn small" id="mv-explode">↔ Раздвинуть</button>
        <label class="row"><input type="checkbox" id="mv-mold" checked> ${M.kind === 'two_part' ? 'форма' : 'опалубка'}</label>
        <label class="row"><input type="checkbox" id="mv-seam" checked> ${M.kind === 'two_part' ? 'шов' : 'уровень заливки'}</label>
        <span class="spacer"></span>
        <span class="muted">повернуть модель:</span>
        <button class="btn small" data-rot="0" title="На 90° вокруг X">X ↻</button>
        <button class="btn small" data-rot="1" title="На 90° вокруг Y">Y ↻</button>
        <button class="btn small" data-rot="2" title="На 90° вокруг Z">Z ↻</button>
      </div>
      <p class="small muted" id="mv-hint" style="margin:6px 0 0">${M.kind === 'two_part' ? 'Отливка — цветом материала. '
    : 'Мастер-модель внутри опалубки, голубая плоскость — до какого уровня лить силикон. '}Мышь: вращение, колесо: масштаб, правая кнопка: сдвиг.</p>
    </div>
    <div>
      <div class="panel" id="mo-params">${moldParamsHtml(M.kind, mats)}</div>
      <div class="panel" id="mo-result"><span class="muted">Собираю…</span></div>
    </div>
  </div>`;
  const { MoldViewer } = await import('./moldview.js');
  if (M.viewer) M.viewer.dispose();
  M.viewer = new MoldViewer($('#mold-viewer'));
  M.viewer.onPick = (p) => {
    if (!M.pick || M.kind !== 'two_part') return;
    const o = M.opts.two_part;
    const pts = (o.sprue_points || []).slice(0, 3);
    pts.push([Math.round(p.x * 10) / 10, Math.round(p.y * 10) / 10]);
    o.sprue_points = pts;
    showPoints();
    rebuildMold(true);
  };
  const showPoints = () => {
    const el = $('#mo-points');
    if (!el) return;
    const o = M.opts.two_part;
    el.textContent = o.sprue_points ? `точек: ${o.sprue_points.length} из 4` : 'на макушке, по шву';
  };
  $('#mo-item').onchange = (e) => { M.id = e.target.value; localStorageSet('mold_id', M.id); M.rotate = [0, 0, 0];
    M.opts.two_part.sprue_points = null; M.opts.two_part.offset = null; renderMold(); };
  $$('[data-mk]').forEach((b) => { b.onclick = () => { M.kind = b.dataset.mk; localStorageSet('mold_kind', M.kind); renderMold(); }; });
  $$('[data-rot]').forEach((b) => { b.onclick = () => {
    const i = +b.dataset.rot; M.rotate[i] = (M.rotate[i] + 90) % 360;
    M.opts.two_part.sprue_points = null; M.opts.two_part.offset = null; showPoints(); rebuildMold(false);
  }; });
  $('#mv-explode').onclick = () => { M.explode = !M.explode; M.viewer.animateExplode(M.explode ? 1 : 0);
    $('#mv-explode').textContent = M.explode ? '⇥ Собрать' : '↔ Раздвинуть'; };
  $('#mv-mold').onchange = (e) => M.viewer.setMoldVisible(e.target.checked);
  $('#mv-seam').onchange = (e) => M.viewer.setSeamVisible(e.target.checked);
  // параметры: любое изменение — пересборка через полсекунды
  $$('[data-mo]').forEach((el) => {
    const k = el.dataset.mo;
    const read = () => {
      const o = M.opts[M.kind];
      if (el.type === 'checkbox') o[k] = el.checked;
      else if (k === 'offset') { o.offset = +el.value; if (o.axis === 'auto' && M.preview) o.axis = M.preview.info.split_axis; }
      else if (el.type === 'number') o[k] = el.value === '' ? null : +el.value;
      else o[k] = el.value;
      if (k === 'axis') o.offset = null;
      saveMoldOpts();
      if (k === 'shape') { renderMold(); return; }
      rebuildMold(true);
    };
    el.addEventListener(el.type === 'range' ? 'input' : 'change', read);
  });
  if (M.kind === 'two_part') {
    $('#mo-pick').onclick = () => {
      M.pick = !M.pick;
      $('#mo-pick').classList.toggle('primary', M.pick);
      $('#mo-pick').textContent = M.pick ? '✓ Готово' : '📍 Указать, куда лить';
      $('#mv-mold').checked = !M.pick;
      M.viewer.setMoldVisible(!M.pick);
      $('#mv-hint').textContent = M.pick ? 'Кликните по модели там, куда лить (самая высокая точка — без пузырей). До 4 точек.'
        : 'Отливка — цветом материала. Мышь: вращение, колесо: масштаб, правая кнопка: сдвиг.';
    };
    $('#mo-pick-reset').onclick = () => { M.opts.two_part.sprue_points = null; showPoints(); rebuildMold(true); };
    $('#mo-offset-auto').onclick = () => { M.opts.two_part.offset = null; rebuildMold(true); };
    showPoints();
  }
  rebuildMold(false);
}

function rebuildMold(debounce = false, keepCamera = false) {
  const M = moldState();
  clearTimeout(M.timer);
  M.timer = setTimeout(() => buildMoldPreview(keepCamera || debounce), debounce ? 500 : 0);
}

async function buildMoldPreview(keepCamera) {
  const M = moldState();
  const seq = ++M.seq;
  const st = $('#mv-status');
  if (st) { st.textContent = 'Собираю форму…'; st.classList.remove('hidden'); }
  const options = { ...M.opts[M.kind], rotate: M.rotate };
  let r;
  try {
    r = await api(`/library/${M.id}/mold/preview`, { method: 'POST', json: { kind: M.kind, options } });
  } catch (e) {
    if (seq !== M.seq) return;
    if (st) st.textContent = '⚠ ' + e.message;
    $('#mo-result').innerHTML = `<div class="msg" style="color:var(--err)">⚠ ${esc(e.message)}</div>`;
    return;
  }
  if (seq !== M.seq || !M.viewer) return;
  M.preview = r;
  const i = r.info;
  const seam = M.kind === 'two_part' ? { axis: i.split_axis, at: i.split_mm } : { axis: 'z', at: i.fill_height_mm };
  const vents = M.kind === 'two_part' ? (i.air_traps || []).slice(0, i.vents) : [];
  try {
    await M.viewer.show(r.view, { castColor: r.cast_color, seam, sprues: i.sprues || [], vents, keepCamera });
  } catch (e) { toast('Не удалось показать форму: ' + e.message, 'error'); }
  if (seq !== M.seq) return;
  if (st) st.classList.add('hidden');
  if (!M.viewer || !$('#mv-mold')) return;      // пока форма собиралась, ушли на другую страницу
  M.viewer.setMoldVisible(!M.pick && $('#mv-mold').checked);
  M.viewer.setSeamVisible($('#mv-seam') ? $('#mv-seam').checked : true);
  // ползунок шва — в пределах модели по оси шва
  const rng = $('[data-mo="offset"]');
  if (rng && M.kind === 'two_part' && M.viewer.cast) {
    const b = M.viewer.castBounds();
    const ax = i.split_axis;
    const [lo, hi] = [b.min[ax], b.max[ax]];
    const mid = ax === 'z' ? 0 : (lo + hi) / 2;
    rng.min = (lo - mid).toFixed(1); rng.max = (hi - mid).toFixed(1);
    rng.value = (i.split_mm - mid).toFixed(1);
    $('#mo-offset-val').textContent = (M.opts.two_part.offset == null ? 'авто: ' : '') + fmtNum(i.split_mm - mid, 1);
  }
  $('#mo-result').innerHTML = moldResultHtml(r, M.kind);
  const toProd = $('#mo-to-prod');
  if (toProd) toProd.onclick = async () => {
    const opt = $('#mo-item') && $('#mo-item').selectedOptions[0];
    const name = (opt ? opt.textContent : 'Форма').replace(/\.(stl|obj|3mf)$/i, '').trim();
    const i = r.info;
    // сухого гипса на изделие ≈ 1,3 г на см³ (высокопрочный гипс, вода/гипс ≈ 0,35) — поправите в изделии
    const plaster = i.model_cm3 ? Math.round(i.model_cm3 * 1.3) : 0;
    setTab('production');
    await new Promise((ok) => setTimeout(ok, 300));
    if (!S.prod || !S.prod.data) S.prod = { ...(S.prod || {}), data: await api('/production') };
    const exist = S.prod.data.products.find((p) => p.name.toLowerCase() === name.toLowerCase());
    editMold({ name: `${name} — форма`, silicone_g: Math.round(i.silicone_g_with_reserve || i.silicone_g || 0),
      product_id: exist ? exist.id : null }, exist ? {} : { newProduct: { name, plaster_g: plaster } });
  };
  $('#mo-save').onclick = async () => {
    const s = await guard(() => api(`/mold/preview/${r.preview_id}/save`, { method: 'POST' }), 'Форма сохранена в каталог');
    if (s) { $('#mo-save').textContent = `✓ ${s.filename}`; $('#mo-prep').classList.remove('hidden');
      $('#mo-prep').onclick = () => { S.prepare.id = s.item_id; localStorageSet('prepare_id', s.item_id); setTab('models', 'prepare'); }; }
  };
}

function moldResultHtml(r, kind) {
  const i = r.info;
  const parts = r.parts.length;
  const sup = r.parts.filter((p) => p.needs_support);
  let head, list;
  if (kind === 'two_part') {
    const mat = (r.view.length && i.pour_g) ? `<b>${fmtNum(i.pour_g, 0)} г</b> на заливку` : '';
    head = `Форма ${i.mold_mm.map((v) => fmtNum(v, 0)).join(' × ')} мм · ${parts} ${parts < 5 ? 'детали' : 'деталей'} · ${mat}`;
    list = `
      <li>Шов: <b>${esc(i.split_desc)}</b>${i.split_auto ? ' (выбран автоматически)' : ''}${i.undercut_cm2 >= 0.5 ? `, зацепы ${fmtNum(i.undercut_cm2, 1)} см²` : ', зацепов нет'}</li>
      <li>Замки: ${esc(i.lock)}; стенка ${fmtNum(i.wall_mm, 1)} мм</li>
      <li>Корпус ${i.shape === 'contour' ? '<b>по форме модели</b>' : 'блоком'}: пластика ≈ ${fmtNum(i.plastic_cm3, 0)} см³${i.shape === 'contour'
    ? ` — блоку понадобилось бы ${fmtNum(i.block_plastic_cm3, 0)} см³ (в ${fmtNum(i.block_plastic_cm3 / Math.max(i.plastic_cm3, 1), 1)} раза больше)` : ''}</li>
      ${i.ears ? `<li>Стяжка: ${i.ears} ${i.ears < 5 ? 'ушка' : 'ушек'} с отверстиями Ø4,6 — стяжки-хомуты или болты M4</li>` : ''}
      <li>Отливка: ${fmtNum(i.cast_cm3, 1)} см³ ≈ ${fmtNum(i.cast_g, 0)} г; с запасом на воронку — ${fmtNum(i.cast_g_with_reserve, 0)} г${i.shrinkage_pct ? `; полость больше на усадку ${fmtNum(i.shrinkage_pct, 1)} %` : ''}</li>
      <li>Воронок: ${i.sprues.length}, воздушников: ${i.vents}</li>
      ${i.bands ? `<li>Стяжка: ${esc(i.bands)}</li>` : ''}
      <li>${i.petg ? '🔥 Печатайте из <b>PETG</b>: PLA размягчается около 60 °C' : 'Пластик формы: PLA подойдёт'}</li>`;
  } else {
    head = `Силикона ≈ <b>${fmtNum(i.silicone_g, 0)} г</b> (с запасом ${fmtNum(i.silicone_g_with_reserve, 0)} г) · ${parts} ${parts < 5 ? 'детали' : 'деталей'}`;
    list = `${i.box_silicone_g ? `<li>Экономия: <b>${i.saved_pct}%</b> против прямоугольного короба (${fmtNum(i.box_silicone_g, 0)} г)</li>` : ''}
      <li>Уровень заливки: ${fmtNum(i.fill_height_mm, 0)} мм от дна</li>
      ${i.tiers > 1 ? `<li>Высокие стенки разделены на ${i.tiers} ${i.tiers < 5 ? 'яруса' : 'ярусов'} — печатаются надёжнее</li>` : ''}
      ${i.plug_gap_mm ? `<li>Полость сверху у модели — добавлена заглушка с зазором ${fmtNum(i.plug_gap_mm, 0)} мм</li>` : ''}`;
  }
  return `<p style="margin:0 0 8px">${head}</p>
    ${r.warnings.map((w) => `<div class="msg" style="color:var(--warn)">⚠ ${esc(w)}</div>`).join('')}
    ${(r.advice || []).map((f) => `<div class="ck-item ${f.severity}"><span class="ck-ic">${CHECK_ICO[f.kind] || '•'}</span><span class="aw-txt">${esc(f.text)}</span></div>`).join('')}
    <ul class="small">${list}
      <li>${sup.length ? sup.map((p) => `🟠 ${esc(p.name)}: нужны поддержки (${fmtNum(p.overhang_cm2, 1)} см²)`).join('; ')
    : '🟢 Детали уже лежат как надо — <b>поддержки не нужны</b>'}</li>
      <li class="muted">Детали: ${r.parts.map((p) => `${esc(p.name)} ${p.size_mm.map((v) => fmtNum(v, 0)).join('×')} мм`).join(', ')}</li></ul>
    <details class="small"><summary>Как пользоваться</summary><ol>${i.steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol></details>
    <div class="row" style="margin-top:10px;gap:8px;flex-wrap:wrap">
      <button class="btn primary" id="mo-save">💾 В каталог (3MF)</button>
      <a class="btn" href="api/mold/preview/${r.preview_id}/parts.zip">⬇ STL по деталям</a>
      ${kind === 'silicone_box' ? '<button class="btn" id="mo-to-prod" title="Завести силиконовую форму в «Гипс и силикон»: ресурс, заливки, себестоимость">＋ В учёт форм</button>' : ''}
      <button class="btn hidden" id="mo-prep">✨ Подготовить к печати</button></div>`;
}

async function itemInfo(id) {
  const it = await api(`/library/${id}`);
  const a = it.analysis || {};
  let html = '';
  if (a.kind === 'gcode') {
    const g = a.gcode;
    html = `<div class="kv">
      <span>Слайсер</span><span>${esc(g.slicer.slicer || '?')} ${esc(g.slicer.version || '')}</span>
      <span>Принтер в профиле</span><span>${esc(g.slicer.printer_model || '—')}</span>
      <span>Время</span><span>${fmtDur(g.time_s)} <span class="muted small">(${g.time_source === 'slicer' ? 'по данным слайсера' : 'по симуляции'})</span></span>
      <span>Симуляция</span><span>${fmtDur(g.sim_time_s)}</span>
      <span>Филамент</span><span>${fmtNum(g.filament_mm / 1000, 2)} м · ${fmtNum(g.filament_g, 1)} г · ${fmtNum(g.filament_cm3, 1)} см³</span>
      <span>Материал</span><span>${esc((g.slicer.filament_type || []).join(', ') || '—')}</span>
      <span>Слоёв</span><span>${g.layers} · высота ${fmtNum(g.max_z, 2)} мм${g.slicer.layer_height ? ` · слой ${g.slicer.layer_height} мм` : ''}</span>
      <span>Габариты печати</span><span>${g.bbox_min.map((v, i) => fmtNum(g.bbox_max[i] - v, 1)).join(' × ')} мм</span>
      <span>Смен инструмента</span><span>${g.tool_changes}</span>
      <span>Строк</span><span>${fmtNum(g.lines, 0)}</span></div>
      ${(g.warnings || []).map((w) => `<div class="msg">${esc(w)}</div>`).join('')}`;
  } else if (a.kind === '3mf') {
    const t = a.threemf;
    html = `<p>Принтер в проекте: <b>${esc(t.printer_model || '—')}</b></p><div class="table-wrap"><table><thead><tr><th>Пластина</th><th class="num">Время</th><th class="num">Вес</th><th>Филаменты</th></tr></thead><tbody>
      ${t.plates.map((p) => `<tr><td>№${p.index}${p.objects.length ? `<div class="small muted">${esc(p.objects.slice(0, 5).join(', '))}</div>` : ''}</td><td class="num">${fmtDur(p.prediction_s)}</td><td class="num">${fmtNum(p.weight_g, 1)} г</td>
      <td>${p.filaments.map((f) => `<span class="slot"><span class="swatch" style="background:${esc(f.color)}"></span>${esc(f.type)} ${fmtNum(f.used_g, 1)} г</span>`).join(' ')}</td></tr>`).join('')}
      </tbody></table></div>`;
  } else if (a.kind === 'resin') {
    const r = a.resin;
    html = `<div class="kv">${Object.entries(r).filter(([, v]) => typeof v !== 'object').map(([k, v]) => `<span>${esc(k)}</span><span>${esc(typeof v === 'number' ? fmtNum(v, 3) : v)}</span>`).join('')}</div>`;
  } else if (a.kind === 'mesh') {
    html = meshReportHtml(a.mesh);
  }
  if (a.error) html += `<div class="msg err">${esc(a.error)}</div>`;
  modal(it.filename, html || '<p class="muted">Нет данных</p>');
}

const PO_DEFAULT = { repair: true, aggressive: false, merge_bodies: true, fit_rotate: true, scale_to_fit: false, slice: true, tune: true, orient: 'auto', material: 'PLA',
    supports: 'auto', support_type: 'auto', support_plate_only: false, support_angle: '', resin_supports: 'medium' };
/** Настройки подготовки, запомненные в браузере. raw — со всеми полями, для формы. */
function prepOpts(raw = false) {
  let po = { ...PO_DEFAULT };
  try { po = { ...PO_DEFAULT, ...JSON.parse(localStorageGet('prep_opts') || '{}') }; } catch { /* по умолчанию */ }
  if (!raw) { delete po.slice; if (po.support_angle === '') delete po.support_angle; }
  return po;
}

const QUALITIES = [['fast', 'Быстро', 'черновик'], ['standard', 'Обычно', 'слой 0,2'], ['fine', 'Красиво', 'тонкий слой'], ['strong', 'Прочно', 'толще стенки']];
const TARGET_TXT = { ready: ['idle', 'готов к печати'], slice: ['printing', 'нарежется сам'], other: ['paused', 'другой принтер'], no: ['offline', 'нельзя'] };
/** Печать из каталога на любом принтере (или сразу на нескольких). prefer — какой отметить сразу. */
async function sendDialog(id, prefer = '') {
  if (!S.order.length) { toast('Сначала добавьте принтер', 'error'); addPrinterWizard(); return; }
  const m = modal('Печать', '<div class="aw-wait"><span class="spin"></span> Смотрю, на каких принтерах можно напечатать…</div>');
  const got = await guard(() => Promise.all([api(`/library/${id}`), api(`/library/${id}/targets`), api('/materials')]));
  if (!got || !m.el.isConnected) { m.close(); return; }
  const [it, tg_] = got;
  S.materials = got[2];
  const T = Object.fromEntries(tg_.targets.map((x) => [x.printer_id, x]));
  const list = S.order.map((pid) => S.printers[pid]).filter((p) => p && T[p.config.id]);
  const busy = (p) => ['printing', 'paused', 'preparing'].includes(p.status?.state);
  const off = (p) => p.status?.state === 'offline';
  const can = (p) => T[p.config.id].mode !== 'no';
  const first = list.find((p) => p.config.id === prefer && can(p)) || list.find((p) => T[p.config.id].mode === 'ready' && !busy(p) && !off(p)) ||
    list.find((p) => can(p) && !busy(p) && !off(p)) || list.find(can);
  const plates = it.analysis?.threemf?.plates || [];
  const stock = S.materials.filter((x) => x.technology !== 'casting');
  m.el.innerHTML = `<div class="aw-head">${it.has_thumb || it.kind === 'mesh' ? `<img class="send-thumb" src="api/library/${id}/thumbnail" alt="">` : ''}<div class="aw-txt"><b>${esc(it.filename)}</b>
      <span class="small muted">${[it.summary?.time_s ? `≈ ${fmtDur(it.summary.time_s)}` : '', it.summary?.material_g ? `${fmtNum(it.summary.material_g, 0)} г` : ''].filter(Boolean).join(' · ')}</span></div></div>
    <div class="aw-list send-list">${list.map((p) => { const c = p.config, x = T[c.id], [cls, txt] = x.made ? ['idle', 'уже нарезан'] : TARGET_TXT[x.mode];
    return `<label class="aw-card ${can(p) ? '' : 'is-off'}"><input type="checkbox" value="${c.id}" ${p === first ? 'checked' : ''} ${can(p) ? '' : 'disabled'}>${artImg(c)}
        <span class="aw-txt"><b>${esc(c.name)}</b><span class="small muted">${esc(STATE_RU[p.status?.state] || '')}${busy(p) && p.status.remaining_s ? `, ещё ${fmtDur(p.status.remaining_s)}` : ''}${x.why ? ` · ${esc(x.why)}` : ''}</span></span>
        <span class="badge ${cls}">${txt}</span></label>`; }).join('')}</div>
    <div class="form form-2" style="margin-top:14px">
      <div class="field">Сколько штук<span class="qty"><button type="button" class="btn" data-q="-1" aria-label="Меньше">−</button><input name="qty" type="number" min="1" max="1000" value="1" inputmode="numeric" aria-label="Сколько штук"><button type="button" class="btn" data-q="1" aria-label="Больше">+</button></span></div>
      <label class="field">Чем печатаем<select name="material"><option value="">не учитывать на складе</option>${stock.map((x) => `<option value="${x.id}">${esc(x.name)} · ${esc(x.type)} · ${fmtNum(x.remaining_g, 0)} г</option>`).join('')}</select></label>
      ${plates.length > 1 ? `<label class="field">Пластина<select name="plate">${plates.map((p) => `<option value="${p.index}">№${p.index} · ${fmtDur(p.prediction_s)} · ${fmtNum(p.weight_g, 1)} г</option>`).join('')}</select></label>` : ''}</div>
    <div id="send-quality" class="hidden"><div class="field" style="margin-top:12px">Качество<div class="seg q-seg">${QUALITIES.map(([k, n, s]) => `<button type="button" data-quality="${k}"><b>${n}</b><span class="small muted">${s}</span></button>`).join('')}</div></div>
      <label class="field" style="margin-top:12px;max-width:260px">Заполнение<select name="infill"><option value="">как обычно для этого качества</option>${[10, 15, 25, 40, 60, 100].map((v) => `<option value="${v}">${v}%${v === 100 ? ', монолит' : ''}</option>`).join('')}</select></label></div>
    <div id="send-plan" class="small"></div>
    <details class="aw-more"><summary>Параметры запуска</summary><div class="checks" style="margin-top:6px">
      <label data-for="bambu"><input type="checkbox" name="use_ams" checked> AMS</label>
      <label data-for="any"><input type="checkbox" name="bed_leveling" checked> Выравнивание стола</label>
      <label data-for="bambu"><input type="checkbox" name="flow_cali"> Калибровка потока</label>
      <label data-for="any"><input type="checkbox" name="timelapse"> Таймлапс</label></div></details>
    <div class="aw-res"></div>
    <div class="row aw-foot"><button class="btn" id="upload-only">Только загрузить</button><span class="spacer"></span>
      <button class="btn" id="to-queue">В очередь</button><button class="btn primary" id="go">▶ Напечатать</button></div>`;
  const f = m.el, out = $('.aw-res', f), g = (n) => $(`[name="${n}"]`, f);
  const chosen = () => $$('.send-list input:checked', f).map((x) => S.printers[x.value]).filter(Boolean);
  // материал — тот, что сейчас заправлен в первый выбранный принтер
  let touched = false, plan = null, planTimer, planSeq = 0;
  let quality = localStorageGet('quality') || 'standard';
  const drawQuality = () => $$('[data-quality]', f).forEach((x) => x.classList.toggle('active', x.dataset.quality === quality));
  $$('[data-quality]', f).forEach((x) => { x.onclick = () => { quality = x.dataset.quality; localStorageSet('quality', quality); drawQuality(); upd(); }; });
  drawQuality();
  const qty = () => Math.max(1, Math.min(1000, Math.round(+g('qty').value) || 1));
  $$('[data-q]', f).forEach((x) => { x.onclick = () => { g('qty').value = Math.max(1, qty() + +x.dataset.q); upd(); }; });
  g('qty').oninput = () => upd();
  g('infill').onchange = () => upd();
  const cuts = (pp) => !!tg_.source_id && (T[pp.config.id].mode === 'slice' || qty() > 1);      // нарезка будет наша — качество выбираем мы
  const body = (action) => ({ action, qty: qty(), printers: chosen().map((pp) => ({ printer_id: pp.config.id, options: opts(pp) })), ...common() });
  /** Как тираж разложится по столам. Считает сервер: сколько штук входит на стол, зависит от положения детали. */
  function askPlan() {
    clearTimeout(planTimer);
    const el = $('#send-plan', f), seq = ++planSeq;
    plan = null;
    if (qty() < 2 || !chosen().length) { el.innerHTML = ''; return; }
    el.innerHTML = '<div class="aw-wait" style="margin-top:12px"><span class="spin"></span> Считаю, сколько войдёт на стол…</div>';
    planTimer = setTimeout(async () => {
      const x = await api(`/library/${id}/batch`, { method: 'POST', json: body('plan') }).catch((e) => ({ error: e.message }));
      if (seq !== planSeq || !el.isConnected) return;
      if (x.error) { el.innerHTML = `<div class="aw-bad" style="margin-top:12px">${esc(x.error)}</div>`; return; }
      plan = x.plan;
      const by = {};
      plan.forEach((y) => { (by[y.name] = by[y.name] || []).push(y.copies); });
      el.innerHTML = `<div class="plan">${Object.entries(by).map(([n, a]) => `<div><b>${esc(n)}</b>: ${a.map((c) => `${c} шт.`).join(' → ')}</div>`).join('')}
        ${plan.length > Object.keys(by).length ? '<div class="muted">Первый стол сейчас, остальные встанут в очередь: каждый начнётся, когда вы нажмёте «Стол очищен» на карточке принтера.</div>' : ''}</div>`;
    }, 350);
  }
  g('material').onchange = () => { touched = true; upd(); };
  const loaded = (p) => { const s = (p.status?.materials || []); const a = s.find((x) => x.active) || (s.length === 1 ? s[0] : null); return a ? (a.type || '').toUpperCase() : ''; };
  const matType = () => { const x = stock.find((y) => y.id === +g('material').value); return x ? (x.type || '').toUpperCase() : ''; };
  function upd() {
    const ps = chosen();
    if (!touched && ps.length) { const x = stock.find((y) => (y.type || '').toUpperCase() === loaded(ps[0])); g('material').value = x ? x.id : ''; }
    const has = (k) => ps.some((p) => k.includes(p.config.kind));
    $$('[data-for]', f).forEach((el) => el.classList.toggle('hidden', el.dataset.for === 'bambu' ? !has(['bambu']) : !has(['bambu', 'elegoo_sdcp', 'elegoo_cc2', 'anycubic_lan'])));
    $('#send-quality', f).classList.toggle('hidden', !ps.some((p) => cuts(p) && p.config.technology !== 'resin'));
    askPlan();
    const notes = [];
    ps.forEach((p) => { const b = T[p.config.id].last_bad; if (b) notes.push([b.fix ? 'good' : 'warn', `В прошлый раз на «${p.config.name}» эта модель ${b.text === 'сломалась' || b.text.startsWith('отлип') || b.text === 'провисло' ? '' : 'не удалась: '}${b.text}. Теперь ${b.tip}.`]); });
    ps.filter((p) => T[p.config.id].mode === 'slice' && !T[p.config.id].made).forEach((p) => notes.push(['good', `Для «${p.config.name}» сначала нарежу модель, обычно это пара минут. В следующий раз возьму готовое.`]));
    ps.filter((p) => T[p.config.id].mode === 'other').forEach((p) => notes.push(['bad', `Файл нарезан под другой принтер, для «${p.config.name}» это может быть опасно. Добавьте в каталог исходную модель (STL или 3MF): нарежу под него.`]));
    ps.filter(busy).forEach((p) => notes.push(['warn', `«${p.config.name}» печатает: можно поставить в очередь.`]));
    ps.filter(off).forEach((p) => notes.push(['warn', `«${p.config.name}» не в сети: можно поставить в очередь.`]));
    const want = matType();
    ps.forEach((p) => { const now = loaded(p); if (want && now && !now.startsWith(want) && !want.startsWith(now)) notes.push(['warn', `В «${p.config.name}» сейчас ${now}, а выбран ${want}.`]); });
    const x = stock.find((y) => y.id === +g('material').value), need = (it.summary?.material_g || 0) * Math.max(qty(), ps.length);
    if (x && need && x.remaining_g < need) notes.push(['warn', `Материала может не хватить: нужно около ${fmtNum(need, 0)} г, на складе ${fmtNum(x.remaining_g, 0)} г.`]);
    out.innerHTML = notes.map(([k, s]) => `<div class="aw-${k}" style="font-weight:400">${esc(s)}</div>`).join('');
    const free = ps.filter((p) => !busy(p) && !off(p) && T[p.config.id].can_start);
    $('#go', f).disabled = !ps.length || free.length !== ps.length;
    $('#go', f).textContent = ps.length > 1 ? `▶ Напечатать на ${ps.length}` : '▶ Напечатать';
    $('#to-queue', f).disabled = !ps.length;
    $('#upload-only', f).disabled = !ps.length || ps.some(off) || qty() > 1;
  }
  $$('.send-list input', f).forEach((x) => { x.onchange = upd; });
  upd();
  const opts = (p) => {
    const k = p.config.kind, c = (n) => g(n).checked, prep = { ...prepOpts() }, bad = T[p.config.id].last_bad;
    if (p.config.technology !== 'resin') { prep.quality = quality; if (g('infill').value) prep.infill = +g('infill').value; }
    if (bad && bad.fix) prep.fix = [bad.fix];
    if (matType()) prep.material = matType();
    const o = k === 'bambu' ? { use_ams: c('use_ams'), bed_leveling: c('bed_leveling'), flow_cali: c('flow_cali'), timelapse: c('timelapse') }
      : ['elegoo_sdcp', 'elegoo_cc2'].includes(k) ? { calibration: c('bed_leveling'), timelapse: c('timelapse') }
        : k === 'anycubic_lan' ? { bed_leveling: c('bed_leveling'), timelapse: c('timelapse') } : {};
    return { ...o, prep };
  };
  const common = () => ({ plate: g('plate') ? +g('plate').value : 1, material_id: g('material').value ? +g('material').value : null });
  const send = async (start) => {
    const ps = chosen(), risky = ps.filter((p) => T[p.config.id].mode === 'other').map((p) => p.config.name);
    if (risky.length && !confirmBox(`Файл нарезан под другой принтер. Всё равно отправить на «${risky.join('», «')}»?`)) return;
    if (start && !confirmBox(`Стол свободен и материал заправлен: ${ps.map((p) => p.config.name).join(', ')}? Запустить печать?`)) return;
    const x = await guard(() => api(`/library/${id}/batch`, { method: 'POST', json: body(start ? 'start' : 'upload') }));
    if (!x) return;
    const bad = x.plan.filter((y) => y.error);
    bad.forEach((y) => toast(`${y.name}: ${y.error}`, 'error', 10000));
    if (bad.length < x.plan.length) { m.close(); toast('Принято. Ход подготовки и загрузки виден на карточке принтера'); setTab('printers'); }
  };
  $('#go', f).onclick = () => send(true);
  $('#upload-only', f).onclick = () => send(false);
  $('#to-queue', f).onclick = async () => {
    const x = await guard(() => api(`/library/${id}/batch`, { method: 'POST', json: body('queue') }));
    if (x) { m.close(); toast(`В очереди: ${x.plan.length} ${plural(x.plan.length, 'задание', 'задания', 'заданий')}`, 'ok'); }
  };
}

// ------------------------------------------------------------------ подготовка модели
function meshReportHtml(r) {
  if (!r) return '';
  const issues = r.issues && r.issues.length ? r.issues : [{ severity: 'ok', text: 'Проблем не найдено — модель готова к нарезке' }];
  return `<div class="kv">
      <span>Размер</span><span><b>${r.size_mm.map((v) => fmtNum(v, 2)).join(' × ')}</b> мм</span>
      <span>Объём</span><span>${fmtNum(r.volume_cm3, 2)} см³</span>
      <span>Площадь</span><span>${fmtNum(r.area_cm2, 1)} см²</span>
      <span>Треугольников</span><span>${fmtNum(r.faces, 0)}</span>
      <span>Тел</span><span>${r.bodies}</span>
      <span>Замкнута</span><span>${r.watertight ? '✓ да' : '✗ нет'}</span>
      <span>Нависания</span><span>${fmtNum(r.overhang_pct, 1)}% (${fmtNum(r.overhang_area_cm2, 1)} см²)</span>
      <span>Контакт со столом</span><span>${fmtNum(r.bed_contact_cm2, 2)} см²</span>
      ${r.fits_build_volume !== null ? `<span>Помещается</span><span>${r.fits_build_volume ? '✓ да' : '✗ нет'}</span>` : ''}
    </div>
    <ul class="issues" style="margin-top:10px">${issues.map((i) => `<li class="${i.severity}">${esc(i.text)}${i.count ? `: <b>${i.count}</b>` : ''}</li>`).join('')}</ul>`;
}

const CHECK_ICO = { island: '🏝', sag: '⤵', bridge: '🌉', steep: '⛰', thin: '〰', neck: '🦴', tip: '⚖', brim: '📐', cavity: '🫧', slot: '〰', gap: '↔', wall: '🧱' };
/** Итог послойной проверки: вывод, советы, места на модели (по клику — показать). */
function checkHtml(c) {
  const v = !c.checked ? ['warn', 'Проверить не получилось'] : c.verdict === 'fix' ? ['bad', 'Сначала лучше исправить']
    : c.verdict === 'attention' ? ['warn', 'Печатать можно, но есть слабые места'] : ['good', 'Можно печатать'];
  const row = (f, i) => `<button class="ck-item ${f.severity}" data-mark="${i}" ${f.pos ? '' : 'disabled'}><span class="ck-ic">${CHECK_ICO[f.kind] || '•'}</span>
    <span class="aw-txt">${esc(f.text)}</span>${f.support ? '<span class="badge">нужна опора</span>' : ''}${f.pos ? '<span class="aw-go">Показать</span>' : ''}</button>`;
  const items = c.findings.map((f, i) => [f, i]);
  const main = items.filter(([f]) => f.severity !== 'info'), rest = items.filter(([f]) => f.severity === 'info');
  const first = main.slice(0, 5), more = [...main.slice(5), ...rest];
  return `<div class="aw-${v[0]} ck-top"><b>${v[1]}</b></div>
    <ul class="ck-advice">${c.advice.map((a) => `<li>${esc(a)}</li>`).join('')}</ul>
    ${first.map(([f, i]) => row(f, i)).join('')}
    ${more.length ? `<details class="aw-more"><summary>Ещё ${more.length} ${plural(more.length, 'место', 'места', 'мест')}</summary>${more.map(([f, i]) => row(f, i)).join('')}</details>` : ''}`;
}

async function renderPrepare() {
  const items = (await api('/library')).filter((i) => i.kind === 'mesh');
  const printers = S.order.map((id) => S.printers[id]).filter(Boolean);
  if (!items.length) {
    view('models-body').innerHTML = `<div class="panel empty"><h3>Нет 3D-моделей</h3><p>Загрузите STL, OBJ или 3MF в списке моделей.</p><button class="btn primary" id="go-lib">К списку моделей</button></div>`;
    $('#go-lib').onclick = () => setTab('library');
    return;
  }
  if (!items.find((i) => i.id === S.prepare.id)) S.prepare.id = items[0].id;
  const info = S.info.slicers || [];
  const pr = S.printers[S.prepare.printer];
  view('models-body').innerHTML = `
  <div class="row" style="margin-bottom:12px;gap:12px;align-items:flex-end">
    <button class="btn small" data-mnav="list" style="align-self:center">← Все модели</button>
    <h2 style="margin:0;align-self:center">Подготовка модели</h2><span class="spacer"></span>
    <label class="field">Модель<select id="prep-item">${items.map((i) => `<option value="${i.id}" ${i.id === S.prepare.id ? 'selected' : ''}>${esc(i.filename)}</option>`).join('')}</select></label>
    <label class="field">Принтер (область печати)<select id="prep-printer"><option value="">—</option>${printers.map((p) => `<option value="${p.config.id}" ${p.config.id === S.prepare.printer ? 'selected' : ''}>${esc(p.config.name)}</option>`).join('')}</select></label>
    <button class="btn small" data-mnav="calc" style="align-self:center">₸ Калькулятор</button>
  </div>
  <div class="cols">
    <div class="panel">
      <div id="viewer"></div>
      <div class="row small" style="margin-top:8px"><label class="row"><input type="checkbox" id="show-over" checked> подсветить нависания (красным)</label>
        <span class="spacer"></span><span class="muted">мышь: вращение, колесо: масштаб, правая кнопка: сдвиг</span></div>
    </div>
    <div>
      <div class="panel">
        <button class="btn primary" id="auto-prep" style="width:100%;justify-content:center;font-size:16px;min-height:46px">✨ Подготовить к печати</button>
        <p class="small muted" style="margin:8px 0 0">${pr ? `Для принтера «${esc(pr.config.name)}»: ` : 'Выберите принтер выше: '}программа исправит модель, положит её устойчиво, проверит, что помещается на стол, и нарежет${pr && pr.config.technology === 'resin' ? ' для фотополимера' : ''}.</p>
        <div id="prep-result"></div>
      </div>
      <div class="panel"><h3>Как напечатается</h3><div id="check"><div class="aw-wait"><span class="spin"></span> Смотрю модель по слоям…</div></div>
        <details class="aw-more"><summary>Размеры и ошибки модели</summary><div id="report" class="muted">Анализ…</div></details></div>
      <div class="panel"><h3>Оценка до нарезки</h3><div id="estimate" class="small muted">—</div></div>
      <details id="prep-adv" ${localStorageGet('prep_adv_open') === '1' ? 'open' : ''}>
      <summary class="panel" style="cursor:pointer;list-style:none;margin-top:14px"><b>⚙ Дополнительные настройки</b> <span class="small muted">— если нужно что-то поправить вручную</span></summary>
      <div class="panel"><h3>Автоподготовка</h3>
        <div class="form" style="grid-template-columns:1fr 1fr">
          <label class="row small"><input type="checkbox" data-po="repair"> исправлять ошибки модели</label>
          <label class="row small"><input type="checkbox" data-po="aggressive"> глубокий ремонт (MeshFix)</label>
          <label class="row small"><input type="checkbox" data-po="merge_bodies"> объединять пересекающиеся тела</label>
          <label class="row small"><input type="checkbox" data-po="fit_rotate"> разворачивать, чтобы поместилось</label>
          <label class="row small"><input type="checkbox" data-po="scale_to_fit"> уменьшать, если не помещается</label>
          <label class="row small"><input type="checkbox" data-po="slice"> нарезать после подготовки</label>
          <label class="row small"><input type="checkbox" data-po="tune"> добавлять кайму и периметры, если модели это нужно</label>
          <label class="field">Ориентация<select data-po="orient">
            <option value="auto">авто (менять, только если плохая)</option><option value="none">не менять</option>
            <option value="balanced">баланс</option><option value="supports">минимум поддержек</option>
            <option value="contact">максимум контакта со столом</option><option value="height">минимальная высота</option></select></label>
          <label class="field">Материал (для профиля слайсера)<select data-po="material">
            ${['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC'].map((x) => `<option>${x}</option>`).join('')}</select></label>
        </div>
        <h3 style="margin-top:14px">Поддержки</h3>
        <div class="form" style="grid-template-columns:1fr 1fr">
          <label class="field">Когда ставить<select data-po="supports">
            <option value="auto">авто — если есть нависания</option><option value="on">всегда</option><option value="off">никогда</option></select></label>
          <label class="field">Тип (пластик)<select data-po="support_type">
            <option value="auto">подобрать по модели</option><option value="tree">древовидные — легко снимаются</option><option value="normal">обычные — для плоских нависаний</option></select></label>
          <label class="row small"><input type="checkbox" data-po="support_plate_only"> только от стола (не опираться на модель)</label>
          <label class="field">Угол нависания, ° (пусто — из профиля)<input type="number" min="10" max="80" data-po="support_angle" placeholder="30"></label>
          <label class="field">Плотность (смола)<select data-po="resin_supports">
            <option value="light">лёгкие</option><option value="medium">средние</option><option value="heavy">тяжёлые</option></select></label>
        </div>
        <p class="small muted">Красным в 3D-просмотре подсвечены места, которым нужны поддержки.</p>
      </div>
      <div class="panel"><h3>Исправление</h3>
        <div class="row"><button class="btn primary" data-repair="basic">🩹 Исправить</button>
          <button class="btn" data-repair="aggressive" title="MeshFix: тяжёлые случаи, самопересечения">Глубокий ремонт</button>
          <button class="btn" data-repair="merge" title="Объединить пересекающиеся тела в одно">Объединить тела</button></div>
        <div id="repair-res" class="small" style="margin-top:8px"></div>
      </div>
      <div class="panel"><h3>Размещение</h3>
        <div class="row">
          <button class="btn" data-op='{"op":"lay_flat","goal":"balanced"}'>⬇ Положить на грань</button>
          <button class="btn" id="orients">Варианты ориентации…</button>
          <button class="btn" data-op='{"op":"rotate","x":90}'>X +90°</button>
          <button class="btn" data-op='{"op":"rotate","y":90}'>Y +90°</button>
          <button class="btn" data-op='{"op":"rotate","z":90}'>Z +90°</button>
          <button class="btn" data-op='{"op":"mirror","axis":0}'>Зеркало X</button>
        </div>
        <div class="row" style="margin-top:10px">
          <label class="field">Масштаб, %<input id="scale-pct" type="number" value="100" style="width:90px"></label>
          <button class="btn" id="scale-go">Применить</button>
          <button class="btn small" data-op='{"op":"scale","value":10}' title="Модель была в сантиметрах">см→мм ×10</button>
          <button class="btn small" data-op='{"op":"scale","value":25.4}' title="Модель была в дюймах">дюймы→мм ×25.4</button>
        </div>
        <div class="row" style="margin-top:10px">
          <label class="field">Подогнать по оси<select id="fit-axis"><option value="0">X</option><option value="1">Y</option><option value="2" selected>Z (высота)</option></select></label>
          <label class="field">до, мм<input id="fit-size" type="number" style="width:90px"></label>
          <button class="btn" id="fit-go">Применить</button>
        </div>
        <p class="small muted">Каждая операция сохраняет новую версию файла в библиотеке (исходник не меняется).</p>
      </div>
      <div class="panel"><h3>Нарезка вручную (выбор профилей)</h3>
        ${info.length ? `<p class="small">FDM: ${info.map((s) => esc(s.name)).join(', ')}</p>
          <button class="btn primary" id="slice-btn">✂ Нарезать для FDM…</button>` :
    `<p class="small muted">FDM-слайсер не найден. Установите OrcaSlicer (подходит для Bambu, Elegoo и Anycubic) и укажите путь в «Настройках», либо нарежьте модель в своём слайсере и загрузите G-code / 3MF во «Файлы».</p>`}
        ${S.info.prusaslicer && S.info.uvtools ? `<p class="small" style="margin-top:10px">Смола: PrusaSlicer + UVtools</p>
          <button class="btn" id="slice-resin-btn">✂ Нарезать для фотополимера…</button>` :
    `<p class="small muted" style="margin-top:10px">Для нарезки под фотополимер установите PrusaSlicer и UVtools (бесплатные) — или режьте в Chitubox / Photon Workshop и загружайте готовый файл.</p>`}
      </div>
      </details>
    </div>
  </div>`;
  // настройки автоподготовки — запоминаются в браузере
  const po = prepOpts(true);
  $$('[data-po]').forEach((el) => {
    const k = el.dataset.po;
    if (el.type === 'checkbox') el.checked = !!po[k]; else el.value = po[k];
    el.onchange = () => {
      po[k] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? (el.value === '' ? '' : +el.value) : el.value;
      localStorageSet('prep_opts', JSON.stringify(po));
      if (k === 'material') runCheck();
    };
  });
  $('#prep-adv').ontoggle = (e) => localStorageSet('prep_adv_open', e.target.open ? '1' : '0');
  // опалубки и формы уже разложены на столе по деталям — не поворачивать и не сливать их
  const cur = items.find((i) => i.id === S.prepare.id);
  const isMold = cur && /_(opalubka|forma)\.3mf$/i.test(cur.filename);
  $('#auto-prep').onclick = () => autoPrepare(S.prepare.id, isMold
    ? { ...po, orient: 'none', merge_bodies: false, fit_rotate: false, scale_to_fit: false } : po);
  $('#prep-item').onchange = (e) => { S.prepare.id = e.target.value; localStorageSet('prepare_id', S.prepare.id); renderPrepare(); };
  $('#prep-printer').onchange = (e) => { S.prepare.printer = e.target.value; localStorageSet('prepare_printer', S.prepare.printer); renderPrepare(); };
  const bed = pr && pr.config.build_volume && pr.config.build_volume[0] ? pr.config.build_volume : [256, 256, 256];
  const { ModelViewer } = await import('./viewer.js');
  if (S.prepare.viewer) S.prepare.viewer.dispose();
  const viewer = new ModelViewer($('#viewer'));
  S.prepare.viewer = viewer;
  viewer.setBed(bed);
  $('#show-over').onchange = (e) => viewer.setOverhangsVisible(e.target.checked);
  const id = S.prepare.id;
  const item = items.find((i) => i.id === id);
  let marks = null, ready = false;
  const drawMarks = () => { if (ready && marks && S.prepare.viewer === viewer) viewer.setMarks(marks); };
  async function runCheck() {
    const box = $('#check');
    const c = await api(`/library/${id}/mesh/check`, { method: 'POST', json: { printer_id: S.prepare.printer, material: po.material } })
      .catch((e) => ({ checked: false, advice: [e.message], findings: [] }));
    if (!box || !box.isConnected) return;
    box.innerHTML = checkHtml(c);
    marks = c.findings; drawMarks();
    $$('[data-mark]', box).forEach((b) => { b.onclick = () => { viewer.focusMark(+b.dataset.mark); $('#viewer').scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }; });
  }
  runCheck();
  viewer.loadUrl(`api/library/${id}/mesh.stl`).then(() => {
    ready = true; drawMarks();
    if (!item.has_thumb) setTimeout(() => api(`/library/${id}/thumbnail`, { method: 'POST', json: { data_url: viewer.snapshot() } }).catch(() => {}), 300);
  }).catch((e) => toast('Не удалось загрузить модель: ' + e.message, 'error'));
  api(`/library/${id}/mesh/analyze`, { method: 'POST', json: { printer_id: S.prepare.printer } })
    .then((r) => { const el = view('report'); el.classList.remove('muted'); el.innerHTML = meshReportHtml(r);
      if (!r.printable) { const d = el.closest('details'); if (d) d.open = true; } })
    .catch((e) => { view('report').innerHTML = `<span style="color:var(--err)">${esc(e.message)}</span>`; });
  const tech = pr ? pr.config.technology : 'fdm';
  api('/estimate', { method: 'POST', json: { library_id: id, printer_id: S.prepare.printer, technology: tech } }).then((r) => {
    const e = r.estimate;
    $('#estimate').innerHTML = tech === 'resin'
      ? `Смола: <b>${fmtNum(e.resin_ml, 1)} мл</b> (${fmtNum(e.resin_g, 1)} г), слоёв ${e.layers}, время ≈ <b>${fmtDur(e.time_s)}</b>, стоимость ≈ <b>${money(r.cost.total)}</b><br>${esc(e.note)}`
      : `Пластик ≈ <b>${fmtNum(e.filament_g, 1)} г</b> (${fmtNum(e.filament_m, 1)} м), время ≈ <b>${fmtDur(e.time_s)}</b>, стоимость ≈ <b>${money(r.cost.total)}</b><br>${esc(e.note)}`;
  }).catch(() => {});

  const after = async (newId, msg) => {
    toast(msg, 'ok');
    S.prepare.id = newId; localStorageSet('prepare_id', newId);
    renderPrepare();
  };
  $$('[data-repair]').forEach((b) => {
    b.onclick = async () => {
      const mode = b.dataset.repair;
      b.disabled = true; $('#repair-res').textContent = 'Исправляю…';
      const r = await guard(() => api(`/library/${id}/mesh/repair`, { method: 'POST', json: { printer_id: S.prepare.printer, aggressive: mode === 'aggressive', merge_bodies: mode === 'merge' } }));
      b.disabled = false;
      if (!r) { $('#repair-res').textContent = ''; return; }
      toast(r.steps.join('; '), 'ok', 9000);
      after(r.item_id, `Сохранена исправленная версия${r.after.printable ? ' — модель готова к печати' : ' — остались проблемы'}`);
    };
  });
  const transform = async (ops) => {
    const r = await guard(() => api(`/library/${id}/mesh/transform`, { method: 'POST', json: { ops, printer_id: S.prepare.printer } }));
    if (r) after(r.item_id, 'Сохранена новая версия модели');
  };
  $$('[data-op]').forEach((b) => { b.onclick = () => transform([JSON.parse(b.dataset.op)]); });
  $('#scale-go').onclick = () => { const v = +$('#scale-pct').value; if (v > 0 && v !== 100) transform([{ op: 'scale', value: v / 100 }]); };
  $('#fit-go').onclick = () => { const v = +$('#fit-size').value; if (v > 0) transform([{ op: 'scale_to', axis: +$('#fit-axis').value, size: v }]); };
  $('#orients').onclick = async () => {
    const m = modal('Варианты ориентации', '<p class="muted">Считаю…</p>');
    const goals = { balanced: 'Баланс', supports: 'Минимум поддержек', contact: 'Максимум контакта', height: 'Минимальная высота' };
    const load = async (goal) => {
      const opts = await guard(() => api(`/library/${id}/mesh/orientations?goal=${goal}`));
      if (!opts) return;
      m.el.innerHTML = `<div class="row" style="margin-bottom:10px">${Object.entries(goals).map(([k, v]) => `<button class="btn small ${k === goal ? 'primary' : ''}" data-goal="${k}">${v}</button>`).join('')}</div>
        <table><thead><tr><th>#</th><th class="num">Контакт, см²</th><th class="num">Нависания, см²</th><th class="num">Высота, мм</th><th></th></tr></thead><tbody>
        ${opts.map((o, i) => `<tr><td>${i + 1}</td><td class="num">${fmtNum(o.contact_cm2, 2)}</td><td class="num">${fmtNum(o.overhang_cm2, 1)}</td><td class="num">${fmtNum(o.height_mm, 1)}</td><td><button class="btn small primary" data-apply="${i}">Применить</button></td></tr>`).join('')}</tbody></table>`;
      m.el.querySelectorAll('[data-goal]').forEach((b) => { b.onclick = () => load(b.dataset.goal); });
      m.el.querySelectorAll('[data-apply]').forEach((b) => { b.onclick = () => { m.close(); transform([{ op: 'orientation', matrix: opts[+b.dataset.apply].matrix }]); }; });
    };
    load('balanced');
  };
  const sb = $('#slice-btn');
  if (sb) sb.onclick = () => sliceDialog(id);
  const rb = $('#slice-resin-btn');
  if (rb) rb.onclick = () => sliceResinDialog(id);
}

async function autoPrepare(id, po) {
  const btn = $('#auto-prep');
  const box = $('#prep-result');
  const pid = S.prepare.printer;
  if (!pid && po.slice) toast('Принтер не выбран: модель будет подготовлена, но не нарезана', 'info', 7000);
  btn.disabled = true;
  btn.textContent = po.slice && pid ? '⏳ Готовлю и нарезаю… (до нескольких минут)' : '⏳ Готовлю…';
  box.innerHTML = '';
  const opts = { ...po, slice: po.slice && !!pid };
  if (opts.support_angle === '') delete opts.support_angle;
  const r = await guard(() => api(`/library/${id}/prepare`, { method: 'POST', json: { printer_id: pid, options: opts } }));
  btn.disabled = false;
  btn.textContent = '✨ Подготовить к печати';
  if (!r) return;
  let cost = '';
  if (r.sliced_item_id) {
    const e = await api('/estimate', { method: 'POST', json: { library_id: r.sliced_item_id, printer_id: pid } }).catch(() => null);
    if (e) {
      const c = e.cost;
      cost = `<div class="stats" style="margin:12px 0">
        <div class="stat"><span class="v">${fmtDur(e.time_s)}</span><span class="l">время</span></div>
        <div class="stat"><span class="v">${c.material_ml ? fmtNum(c.material_ml, 1) + ' мл' : fmtNum(c.material_g, 1) + ' г'}</span><span class="l">материал</span></div>
        <div class="stat"><span class="v">${money(c.total)}</span><span class="l">себестоимость</span></div></div>`;
    }
  }
  box.innerHTML = `<ul class="issues" style="margin-top:12px">${r.steps.map((s) => `<li class="${s.ok ? 'ok' : 'error'}">${s.ok ? '✓' : '✗'} <b>${esc(s.step)}</b>: ${esc(s.detail)}</li>`).join('')}</ul>
    ${cost}
    <div class="row" style="margin-top:10px">
      ${r.sliced_item_id ? `<button class="btn primary" id="prep-send">▶ Отправить на печать</button>` : ''}
      <button class="btn" id="prep-open">Показать подготовленную модель</button></div>
    ${!r.sliced_item_id && r.printable ? '<p class="small muted">Модель готова. Чтобы напечатать, нарежьте её (раздел «Дополнительные настройки») или в своём слайсере.</p>' : ''}`;
  const send = $('#prep-send');
  if (send) send.onclick = () => sendDialog(r.sliced_item_id);
  $('#prep-open').onclick = () => { S.prepare.id = r.mesh_item_id; localStorageSet('prepare_id', r.mesh_item_id); renderPrepare(); };
  toast(r.sliced_item_id ? 'Готово к печати' : r.printable ? 'Модель подготовлена' : 'Есть проблемы — смотрите список', r.printable ? 'ok' : 'error');
}

async function sliceResinDialog(id) {
  const m = modal('Нарезка для фотополимера (PrusaSlicer + UVtools)', '<p class="muted">Загружаю профили…</p>');
  const prof = await guard(() => api('/slicer/resin-profiles'));
  if (!prof) { m.close(); return; }
  if (!prof.printers.length) { m.el.innerHTML = `<div class="msg err">${esc(prof.error || 'Профили не найдены')}</div>`; return; }
  const opt = (arr) => arr.map((p) => `<option value="${esc(p.path)}">${esc(p.name)}</option>`).join('');
  m.el.innerHTML = `<div class="form" style="grid-template-columns:1fr">
    <label class="field">Принтер<select id="r-printer">${opt(prof.printers)}</select></label>
    <label class="field">Профиль (слой и поддержки)<select id="r-print">${opt(prof.prints)}</select></label></div>
    <div class="form" style="margin-top:8px">
      <label class="field">Экспозиция, с<input id="r-exp" type="number" step="0.1" value="2.5"></label>
      <label class="field">Экспозиция нижних слоёв, с<input id="r-bexp" type="number" step="1" value="25"></label>
      <label class="field">Нижних слоёв<input id="r-bl" type="number" value="5"></label></div>
    <p class="small muted">Формат файла (.goo, .ctb, .pwmx, .pm4n…) выбирается автоматически по профилю принтера. Поддержки генерирует PrusaSlicer.</p>
    <div class="row"><span class="spacer"></span><button class="btn primary" id="go">✂ Нарезать</button></div>`;
  $('#go', m.el).onclick = async () => {
    const btn = $('#go', m.el); btn.disabled = true; btn.textContent = 'Нарезаю… (может занять несколько минут)';
    const r = await guard(() => api(`/library/${id}/slice-resin`, { method: 'POST', json: {
      printer: $('#r-printer', m.el).value, print: $('#r-print', m.el).value, exposure_s: +$('#r-exp', m.el).value,
      bottom_exposure_s: +$('#r-bexp', m.el).value, bottom_layers: +$('#r-bl', m.el).value } }));
    btn.disabled = false; btn.textContent = '✂ Нарезать';
    if (r) { toast(`Готово: ${fmtDur(r.summary.time_s)}, ${fmtNum(r.summary.material_ml, 1)} мл`, 'ok', 9000); m.close(); setTab('library'); }
  };
}

async function sliceDialog(id) {
  const m = modal('Нарезка в OrcaSlicer', '<p class="muted">Загружаю профили…</p>');
  const prof = await guard(() => api('/slicer/profiles'));
  if (!prof) { m.close(); return; }
  if (!prof.machines || !prof.machines.length) {
    m.el.innerHTML = `<div class="msg err">Профили не найдены (${esc(prof.error || prof.dir || '')}). Укажите папку профилей в «Настройках».</div>`;
    return;
  }
  const opt = (arr) => arr.map((p) => `<option value="${esc(p.path)}">${esc(p.name)}</option>`).join('');
  m.el.innerHTML = `<div class="form" style="grid-template-columns:1fr">
    <label class="field">Принтер<input list="dl-mach" id="mach" placeholder="начните вводить: Bambu Lab A1 0.4 nozzle"><datalist id="dl-mach">${opt(prof.machines)}</datalist></label>
    <label class="field">Профиль печати<input list="dl-proc" id="proc" placeholder="0.20mm Standard"><datalist id="dl-proc">${opt(prof.processes)}</datalist></label>
    <label class="field">Филамент<input list="dl-fil" id="fil" placeholder="Bambu PLA Basic"><datalist id="dl-fil">${opt(prof.filaments)}</datalist></label>
    <label class="field">Тип стола<select id="bed">${(prof.bed_types || []).map((b) => `<option>${esc(b)}</option>`).join('')}</select></label>
    <label class="field">Поддержки<select id="sup"><option value="">как в профиле печати</option><option value="tree">включить: древовидные</option>
      <option value="normal">включить: обычные</option><option value="off">выключить</option></select></label>
    <label class="row small"><input type="checkbox" id="arrange" checked> авторасстановка</label>
    <label class="row small"><input type="checkbox" id="orient"> автоориентация</label></div>
    <p class="small muted">Можно выбрать из списка или вставить путь к своему .json-профилю, экспортированному из слайсера.</p>
    <div class="row"><span class="spacer"></span><button class="btn primary" id="go">✂ Нарезать</button></div><pre id="slog" class="small" style="white-space:pre-wrap;max-height:200px;overflow:auto"></pre>`;
  const resolve = (val, arr) => (arr.find((p) => p.name === val) || {}).path || val;
  $('#go', m.el).onclick = async () => {
    const btn = $('#go', m.el); btn.disabled = true; btn.textContent = 'Нарезаю… (до нескольких минут)';
    const r = await guard(() => api(`/library/${id}/slice`, { method: 'POST', json: {
      machine: resolve($('#mach', m.el).value, prof.machines), process: resolve($('#proc', m.el).value, prof.processes),
      filaments: [resolve($('#fil', m.el).value, prof.filaments)].filter(Boolean), arrange: $('#arrange', m.el).checked, orient: $('#orient', m.el).checked,
      bed_type: $('#bed', m.el).value,
      ...($('#sup', m.el).value ? { supports: $('#sup', m.el).value === 'off' ? 'off' : 'on', support_type: $('#sup', m.el).value } : {}) } }));
    btn.disabled = false; btn.textContent = '✂ Нарезать';
    if (r) {
      $('#slog', m.el).textContent = r.log || '';
      toast(`Готово: ${fmtDur(r.summary.time_s)}, ${fmtNum(r.summary.material_g, 1)} г`, 'ok', 9000);
      m.close(); setTab('library');
    }
  };
}

// ------------------------------------------------------------------ калькулятор
async function renderCalc() {
  const [items, materials] = await Promise.all([api('/library'), api('/materials')]);
  S.materials = materials.filter((x) => x.technology !== 'casting');
  const printers = S.order.map((id) => S.printers[id]).filter(Boolean);
  view('models-body').innerHTML = `${modelsTitle('Калькулятор времени и стоимости')}
  <div class="cols"><div class="panel">
    <div class="form">
      <label class="field">Файл из библиотеки<select id="c-item"><option value="">— ввести вручную —</option>${items.map((i) => `<option value="${i.id}" ${i.id === S.calcItem ? 'selected' : ''}>${esc(i.filename)}</option>`).join('')}</select></label>
      <label class="field">Принтер<select id="c-printer"><option value="">—</option>${printers.map((p) => `<option value="${p.config.id}">${esc(p.config.name)}</option>`).join('')}</select></label>
      <label class="field">Технология<select id="c-tech"><option value="fdm">FDM (пластик)</option><option value="resin">Фотополимер</option></select></label>
      <label class="field">Материал<select id="c-mat"><option value="">—</option>${materials.map((m) => `<option value="${m.id}">${esc(m.name)} — ${money(m.price)}/кг</option>`).join('')}</select></label>
      <label class="field">Количество, шт<input id="c-qty" type="number" value="1" min="1"></label>
    </div>
    <div class="form" id="manual" style="margin-top:10px">
      <label class="field">Время, ч<input id="c-h" type="number" value="2" step="0.1"></label>
      <label class="field">Материал, г<input id="c-g" type="number" value="50"></label>
      <label class="field">Смола, мл (для фотополимера)<input id="c-ml" type="number" value=""></label>
    </div>
    <details style="margin-top:10px"><summary class="small">Параметры оценки 3D-модели (до нарезки)</summary>
      <div class="form" style="margin-top:8px">
        <label class="field">Заполнение, %<input id="f-infill" type="number" value="15"></label>
        <label class="field">Толщина стенок, мм<input id="f-wall" type="number" value="1.2" step="0.1"></label>
        <label class="field">Объёмная скорость, мм³/с<input id="f-flow" type="number" value="12"></label>
        <label class="field">Слой смолы, мм<input id="r-layer" type="number" value="0.05" step="0.01"></label>
        <label class="field">Экспозиция, с<input id="r-exp" type="number" value="2.5" step="0.1"></label>
        <label class="field">Цикл подъёма, с<input id="r-lift" type="number" value="5" step="0.5"></label>
        <label class="field">Поддержки, % объёма<input id="r-sup" type="number" value="15"></label>
        <label class="row small"><input type="checkbox" id="r-hollow"> полая модель</label>
      </div></details>
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary" id="c-go">Рассчитать</button></div>
  </div>
  <div class="panel"><h3>Результат</h3><div id="c-res" class="muted">Нажмите «Рассчитать»</div>
    <p class="small muted">Тарифы и наценка — во вкладке «Настройки», цены материалов — в «Материалах».</p></div></div>`;
  const upd = () => { $('#manual').classList.toggle('hidden', !!$('#c-item').value); };
  $('#c-item').onchange = upd; upd();
  $('#c-printer').onchange = () => { const p = S.printers[$('#c-printer').value]; if (p) $('#c-tech').value = p.config.technology; };
  $('#c-go').onclick = async () => {
    const tech = $('#c-tech').value;
    const body = { technology: tech, printer_id: $('#c-printer').value, material_id: $('#c-mat').value ? +$('#c-mat').value : null, quantity: +$('#c-qty').value || 1,
      fdm: { infill_pct: +$('#f-infill').value, wall_mm: +$('#f-wall').value, volumetric_flow: +$('#f-flow').value },
      resin: { layer_height_mm: +$('#r-layer').value, exposure_s: +$('#r-exp').value, lift_cycle_s: +$('#r-lift').value, supports_pct: +$('#r-sup').value, hollow: $('#r-hollow').checked } };
    if ($('#c-item').value) body.library_id = $('#c-item').value;
    else { body.time_s = (+$('#c-h').value || 0) * 3600; body.material_g = +$('#c-g').value || 0; if ($('#c-ml').value) body.material_ml = +$('#c-ml').value; }
    const r = await guard(() => api('/estimate', { method: 'POST', json: body }));
    if (!r) return;
    const c = r.cost;
    $('#c-res').classList.remove('muted');
    $('#c-res').innerHTML = `<div class="stats" style="margin-bottom:12px">
        <div class="stat"><span class="v">${fmtDur(r.time_s)}</span><span class="l">время печати</span></div>
        <div class="stat"><span class="v">${c.material_ml ? fmtNum(c.material_ml, 1) + ' мл' : fmtNum(c.material_g, 1) + ' г'}</span><span class="l">материал</span></div>
        <div class="stat"><span class="v">${money(c.total)}</span><span class="l">за 1 шт</span></div>
        ${c.quantity > 1 ? `<div class="stat"><span class="v">${money(c.total_for_quantity)}</span><span class="l">за ${c.quantity} шт</span></div>` : ''}</div>
      <div class="kv"><span>Материал</span><span>${money(c.material_cost)}</span>
        <span>Электричество</span><span>${money(c.electricity_cost)} (${fmtNum(c.electricity_kwh, 2)} кВт·ч)</span>
        <span>Амортизация</span><span>${money(c.depreciation_cost)}</span>
        <span>Запас на брак</span><span>${money(c.failure_reserve)}</span>
        <span>Работа</span><span>${money(c.labor_cost)}</span>
        <span>Наценка</span><span>${money(c.markup)}</span></div>
      ${r.estimate && r.estimate.note ? `<p class="small muted">${esc(r.estimate.note)}</p>` : ''}`;
  };
  if (S.calcItem) { $('#c-go').click(); S.calcItem = null; }
}

// ------------------------------------------------------------------ очередь
function prepLabel(o) {
  const q = (o || {}).prep || {}, name = (QUALITIES.find(([k]) => k === q.quality && k !== 'standard') || [])[1];
  const s = [q.copies > 1 ? `${q.copies} шт.` : '', name ? name.toLowerCase() : ''].filter(Boolean).join(', ');
  return s ? ` <span class="badge">${s}</span>` : '';
}
async function renderQueue() {
  const [q, items] = await Promise.all([api('/queue'), api('/library')]);
  const printers = S.order.map((id) => S.printers[id]).filter(Boolean);
  const printable = items.filter((i) => i.kind !== 'other' && i.role !== 'prepared' && !(i.source_id && items.some((x) => x.id === i.source_id)));
  view('jobs-q').innerHTML = `<h2>Очередь печати</h2>
    <div class="panel"><div class="row">
      <label class="field">Файл<select id="q-item">${printable.map((i) => `<option value="${i.id}">${esc(i.filename)}</option>`).join('')}</select></label>
      <label class="field">Принтер<select id="q-printer"><option value="">— любой подходящий —</option>${printers.map((p) => `<option value="${p.config.id}">${esc(p.config.name)}</option>`).join('')}</select></label>
      <label class="row small"><input type="checkbox" id="q-auto"> автозапуск, когда стол свободен</label>
      <button class="btn primary" id="q-add" ${printable.length ? '' : 'disabled'}>Добавить</button></div>
      <p class="small muted">Автозапуск срабатывает, только когда вы нажмёте «Стол очищен» на карточке принтера: программа не знает, сняли ли деталь со стола. «Любой подходящий» — свободный принтер той модели, под которую нарезан файл.</p></div>
    <div class="panel">${q.length ? `<div class="table-wrap"><table><thead><tr><th>#</th><th>Файл</th><th>Принтер</th><th class="num">Время</th><th>Статус</th><th>Авто</th><th></th></tr></thead><tbody>
      ${q.map((x, i) => `<tr><td>${i + 1}</td><td>${esc(x.filename)}${prepLabel(x.options)}${x.plate > 1 ? ` <span class="small muted">пластина ${x.plate}</span>` : ''}</td>
        <td><select data-printer="${x.id}"><option value="">— любой —</option>${printers.map((p) => `<option value="${p.config.id}" ${p.config.id === x.printer_id ? 'selected' : ''}>${esc(p.config.name)}</option>`).join('')}</select></td>
        <td class="num">${fmtDur(x.summary.time_s)}</td><td class="small">${esc({ queued: 'ожидает', uploading: 'загрузка', uploaded: 'загружено', started: 'запущено', failed: 'ошибка' }[x.status] || x.status)}${x.message ? `<div class="muted">${esc(x.message)}</div>` : ''}</td>
        <td><input type="checkbox" data-auto="${x.id}" ${x.auto_start ? 'checked' : ''}></td>
        <td style="white-space:nowrap"><button class="btn small" data-up="${i}" ${i ? '' : 'disabled'}>↑</button>
          <button class="btn small primary" data-start="${x.id}">▶ Запустить</button>
          <button class="btn small danger" data-del="${x.id}">🗑</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Очередь пуста</div>'}</div>`;
  $('#q-add').onclick = async () => {
    await guard(() => api('/queue', { method: 'POST', json: { library_id: $('#q-item').value, printer_id: $('#q-printer').value || null, auto_start: $('#q-auto').checked } }), 'Добавлено');
    renderQueue();
  };
  $$('[data-printer]').forEach((s) => { s.onchange = () => api(`/queue/${s.dataset.printer}`, { method: 'PUT', json: { printer_id: s.value || null } }); });
  $$('[data-auto]').forEach((c) => { c.onchange = () => api(`/queue/${c.dataset.auto}`, { method: 'PUT', json: { auto_start: c.checked } }); });
  $$('[data-del]').forEach((b) => { b.onclick = async () => { await guard(() => api(`/queue/${b.dataset.del}`, { method: 'DELETE' })); renderQueue(); }; });
  $$('[data-up]').forEach((b) => {
    b.onclick = async () => {
      const i = +b.dataset.up; const a = q[i], c = q[i - 1];
      await api(`/queue/${a.id}`, { method: 'PUT', json: { position: c.position } });
      await api(`/queue/${c.id}`, { method: 'PUT', json: { position: a.position } });
      renderQueue();
    };
  });
  $$('[data-start]').forEach((b) => {
    b.onclick = async () => {
      const x = q.find((y) => y.id === +b.dataset.start);
      const pid = x.printer_id || x.suggest_printer_id;
      if (!pid) { toast('Нет свободного принтера, под который нарезан этот файл. Выберите принтер сами.', 'error'); return; }
      if (!confirmBox(`Стол принтера «${S.printers[pid] ? S.printers[pid].config.name : pid}» свободен? Запустить печать?`)) return;
      const r = await guard(() => api(`/queue/${x.id}/start`, { method: 'POST', json: { printer_id: pid } }), 'Отправка начата');
      if (r) renderQueue();
    };
  });
}

// ------------------------------------------------------------------ история
async function renderHistory() {
  const [jobs, stats, reasons] = await Promise.all([api('/jobs'), api('/stats'), api('/reasons')]);
  const why = Object.fromEntries(reasons.map((x) => [x.id, x.text]));
  const t = stats.total || {};
  const STATUS = { printing: 'печатается', finished: '✓ готово', cancelled: 'отменено', error: '✗ ошибка' };
  view('jobs-h').innerHTML = `<h2>История и статистика</h2>
    <div class="panel"><div class="stats">
      <div class="stat"><span class="v">${t.jobs || 0}</span><span class="l">заданий</span></div>
      <div class="stat"><span class="v">${t.jobs ? Math.round((100 * (t.finished || 0)) / t.jobs) : 0}%</span><span class="l">успешных</span></div>
      <div class="stat"><span class="v">${fmtNum((t.hours_s || 0) / 3600, 1)} ч</span><span class="l">время печати</span></div>
      <div class="stat"><span class="v">${fmtNum((t.material_g || 0) / 1000, 2)} кг</span><span class="l">пластика</span></div>
      <div class="stat"><span class="v">${fmtNum(t.material_ml || 0, 0)} мл</span><span class="l">смолы</span></div>
      <div class="stat"><span class="v">${money(t.cost || 0)}</span><span class="l">себестоимость</span></div></div></div>
    ${stats.per_printer.length ? `<div class="panel"><h3>По принтерам</h3><div class="table-wrap"><table><thead><tr><th>Принтер</th><th class="num">Заданий</th><th class="num">Успешно</th><th class="num">Сбоев</th><th class="num">Часы</th><th class="num">Материал</th><th class="num">Стоимость</th></tr></thead><tbody>
      ${stats.per_printer.map((p) => `<tr><td>${esc(p.printer_name)}</td><td class="num">${p.jobs}</td><td class="num">${p.finished}</td><td class="num">${p.failed}</td><td class="num">${fmtNum(p.hours_s / 3600, 1)}</td><td class="num">${p.material_ml ? fmtNum(p.material_ml, 0) + ' мл' : fmtNum(p.material_g, 0) + ' г'}</td><td class="num">${money(p.cost)}</td></tr>`).join('')}</tbody></table></div></div>` : ''}
    ${(stats.bad || []).length ? `<div class="panel"><h3>Причины брака</h3>${stats.bad.map((x) => `<div class="ck-item warning"><span class="aw-txt"><b>${esc(why[x.reason] || 'не указана')}</b><span class="small muted">${esc(x.printer_name)}</span></span><span class="badge">${x.n}</span></div>`).join('')}</div>` : ''}
    <div class="panel"><h3>Задания</h3>${jobs.length ? `<div class="table-wrap"><table><thead><tr><th>Начало</th><th>Принтер</th><th>Файл</th><th>Статус</th><th class="num">Длительность</th><th class="num">Материал</th><th class="num">Стоимость</th></tr></thead><tbody>
      ${jobs.map((j) => `<tr><td class="small">${fmtDate(j.started_at)}</td><td>${esc(j.printer_name)}</td><td style="overflow-wrap:anywhere">${esc(j.filename)}</td><td class="small">${j.result === 'bad' ? `<span style="color:var(--err)">✗ брак${why[j.reason] ? `: ${esc(why[j.reason])}` : ''}</span>` : `${STATUS[j.status] || esc(j.status)}${j.result === 'good' ? ' 👍' : ''}`}
          ${j.status !== 'printing' ? `<button class="btn small rate-h" data-hrate="${j.id}" title="${j.result ? 'Изменить оценку' : 'Как напечаталось?'}">${j.result === 'bad' ? '↺' : '👎'}</button>` : ''}</td>
        <td class="num">${fmtDur(j.duration_s ?? (Date.now() / 1000 - j.started_at))}</td><td class="num">${j.material_ml ? fmtNum(j.material_ml, 1) + ' мл' : j.material_g ? fmtNum(j.material_g, 1) + ' г' : '—'}</td><td class="num">${j.cost != null ? money(j.cost) : '—'}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Пока ничего не печаталось</div>'}</div>`;
}

document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-hrate]');
  if (b) rateJob(+b.dataset.hrate, b.textContent.trim() === '↺' ? '' : 'bad', renderHistory);
});

// ------------------------------------------------------------------ материалы
async function renderMaterials() {
  S.materials = await api('/materials');
  view('set-mat').innerHTML = `<div class="row" style="margin-bottom:12px"><h2 style="margin:0">Материалы</h2><span class="spacer"></span><button class="btn primary" id="m-add">+ Добавить</button></div>
    <div class="panel"><div class="table-wrap"><table><thead><tr><th></th><th>Название</th><th>Тип</th><th>Технология</th><th class="num">Цена за кг</th><th class="num">Плотность</th><th class="num">Остаток</th><th></th></tr></thead><tbody>
    ${S.materials.map((m) => `<tr><td><span class="swatch" style="background:${esc(m.color || '#888')}"></span></td><td>${esc(m.name)}</td><td>${esc(m.type)}</td><td>${m.technology === 'resin' ? 'смола' : m.technology === 'casting' ? 'литьё' : 'пластик'}</td>
      <td class="num">${money(m.price)}</td><td class="num">${fmtNum(m.density, 2)} г/см³</td><td class="num">${fmtNum(m.remaining_g, 0)} г${m.remaining_g < 150 ? ' ⚠' : ''}</td>
      <td style="white-space:nowrap"><button class="btn small" data-edit="${m.id}">✎</button><button class="btn small danger" data-del="${m.id}">🗑</button></td></tr>`).join('')}</tbody></table></div>
    <p class="small muted">Остаток уменьшается автоматически после печати, если при отправке выбран материал.</p></div>`;
  $('#m-add').onclick = () => editMaterial({ technology: 'fdm', type: 'PLA', density: 1.24, diameter: 1.75, remaining_g: 1000, price: 1500, color: '#ffffff' });
  $$('[data-edit]').forEach((b) => { b.onclick = () => editMaterial(S.materials.find((m) => m.id === +b.dataset.edit)); });
  $$('[data-del]').forEach((b) => { b.onclick = async () => { if (confirmBox('Удалить материал?')) { await api(`/materials/${b.dataset.del}`, { method: 'DELETE' }); renderMaterials(); } }; });
}

function editMaterial(mt, onSaved) {
  const m = modal(mt.id ? 'Материал' : 'Новый материал', `<div class="form">
    <label class="field">Название<input name="name" value="${esc(mt.name || '')}"></label>
    <label class="field">Технология<select name="technology"><option value="fdm" ${mt.technology === 'fdm' ? 'selected' : ''}>пластик</option><option value="resin" ${mt.technology === 'resin' ? 'selected' : ''}>смола</option><option value="casting" ${mt.technology === 'casting' ? 'selected' : ''}>литьё (гипс, силикон, лак)</option></select></label>
    <label class="field">Тип<input name="type" value="${esc(mt.type || '')}" placeholder="PLA, PETG, ABS-like…"></label>
    <label class="field">Цвет<input name="color" type="color" value="${esc(mt.color || '#ffffff')}"></label>
    <label class="field">Цена за кг<input name="price" type="number" value="${mt.price ?? ''}"></label>
    <label class="field">Плотность, г/см³<input name="density" type="number" step="0.01" value="${mt.density ?? ''}"></label>
    <label class="field">Диаметр нити, мм<input name="diameter" type="number" step="0.01" value="${mt.diameter ?? 1.75}"></label>
    <label class="field">Остаток, г<input name="remaining_g" type="number" value="${mt.remaining_g ?? 1000}"></label></div>
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary" id="save">Сохранить</button></div>`);
  $('#save', m.el).onclick = async () => {
    const g = (n) => m.el.querySelector(`[name=${n}]`).value;
    const body = { id: mt.id, name: g('name'), technology: g('technology'), type: g('type'), color: g('color'), price: +g('price') || 0, density: +g('density') || 1.24, diameter: +g('diameter') || 0, remaining_g: +g('remaining_g') || 0, notes: mt.notes || '' };
    if (await guard(() => api('/materials', { method: 'POST', json: body }), 'Сохранено')) { m.close(); (onSaved || renderMaterials)(); }
  };
}

// ------------------------------------------------------------------ обновления
const UPD_STATUS = {
  idle: 'ожидание', checking: 'проверка…', available: 'доступна новая версия', downloading: 'загрузка…',
  ready: 'загружено, устанавливается', waiting: 'ждём окончания передачи файлов', installing: 'установка… программа перезапустится',
  up_to_date: 'установлена последняя версия', error: 'ошибка', disabled: 'источник обновлений не настроен',
};

function renderUpdateBar() {
  const u = S.update || {};
  let bar = $('#update-bar');
  const show = ['downloading', 'ready', 'waiting', 'installing'].includes(u.status) || (u.status === 'available' && u.installed);
  if (!show) {
    if (bar) bar.style.display = 'none';
    return;
  }
  if (!bar) {
    bar = document.createElement('div');
    bar.id = 'update-bar';
    bar.className = 'msg';
    bar.style.cssText = 'margin:0;border-radius:0;text-align:center';
    document.body.insertBefore(bar, $('main'));
  }
  bar.style.display = '';
  bar.textContent = u.status === 'downloading' ? `⬇ Загружается обновление ${u.latest}: ${fmtNum(u.progress, 0)}%`
    : u.status === 'installing' ? `🔄 Устанавливается версия ${u.latest}. Страница обновится сама через минуту.`
      : u.status === 'waiting' ? `⏳ Обновление ${u.latest} установится после окончания передачи файлов`
        : `✨ Доступна версия ${u.latest} — установится автоматически`;
  if (u.status === 'installing' && !S.reloadPlanned) {
    S.reloadPlanned = true;
    setTimeout(() => location.reload(), 60000);
  }
}

function renderUpdatePanel() {
  const el = $('#update-panel');
  if (!el) return;
  const u = S.update || {};
  el.innerHTML = `<div class="kv">
      <span>Установлена</span><span><b>${esc(u.current || S.info.version || '')}</b>${u.installed ? '' : ' (запуск из исходников — автоустановка отключена)'}</span>
      <span>Последняя</span><span>${esc(u.latest || '—')}</span>
      <span>Статус</span><span>${esc(UPD_STATUS[u.status] || u.status || '—')}${u.status === 'downloading' ? ' ' + fmtNum(u.progress, 0) + '%' : ''}</span>
      <span>Проверено</span><span>${u.last_check ? fmtDate(u.last_check) : '—'}</span>
      <span>Источник</span><span class="small">${esc(u.source || '—')}</span></div>
    ${u.error ? `<div class="msg err">${esc(u.error)}</div>` : ''}
    ${u.notes && u.status === 'available' ? `<details style="margin-top:8px"><summary class="small">Что нового</summary><pre class="small" style="white-space:pre-wrap">${esc(u.notes)}</pre></details>` : ''}
    <div class="row" style="margin-top:10px"><button class="btn" id="upd-check">Проверить обновления</button>
      ${u.installed && ['available', 'ready', 'error'].includes(u.status) ? '<button class="btn primary" id="upd-install">Обновить сейчас</button>' : ''}</div>`;
  $('#upd-check').onclick = async () => {
    const r = await guard(() => api('/update/check', { method: 'POST' }));
    if (r) { S.update = r; renderUpdatePanel(); renderUpdateBar(); }
  };
  const ib = $('#upd-install');
  if (ib) {
    ib.onclick = async () => {
      const r = await guard(() => api('/update/install', { method: 'POST' }));
      if (r) { S.update = r; renderUpdatePanel(); renderUpdateBar(); }
    };
  }
}

// ------------------------------------------------------------------ настройки
const CURRENCIES = [
  ['₸', 'тенге'], ['₽', 'рубль'], ['$', 'доллар США'], ['€', 'евро'], ['сўм', 'узбекский сум'], ['сом', 'киргизский сом'],
  ['Br', 'белорусский рубль'], ['₴', 'гривна'], ['₾', 'лари'], ['֏', 'драм'], ['₼', 'манат'], ['ЅМ', 'сомони'],
  ['¥', 'юань'], ['₺', 'турецкая лира'], ['£', 'фунт'], ['AED', 'дирхам ОАЭ'],
];

async function renderSettings() {
  S.settings = await api('/settings');
  const s = S.settings;
  const ev = new Set(s.notify_events || []);
  view('set-main').innerHTML = `<h2>Настройки</h2>
  <div class="cols"><div>
    <div class="panel" id="crm-panel"></div>
    <div class="panel"><h3>Стоимость</h3><div class="form">
      <label class="field">Валюта<select name="currency">${CURRENCIES.concat(CURRENCIES.some(([c]) => c === s.currency) || !s.currency ? [] : [[s.currency, s.currency]])
        .map(([c, n]) => `<option value="${esc(c)}" ${c === (s.currency || '₸') ? 'selected' : ''}>${esc(c)} — ${esc(n)}</option>`).join('')}</select></label>
      <label class="field">Электричество, за кВт·ч<input name="electricity_price" type="number" step="0.01" value="${s.electricity_price}"></label>
      <label class="field">Амортизация, за час<input name="depreciation_per_hour" type="number" step="0.1" value="${s.depreciation_per_hour}"></label>
      <label class="field">Работа, за задание<input name="labor_per_job" type="number" value="${s.labor_per_job}"></label>
      <label class="field">Запас на брак, %<input name="failure_pct" type="number" value="${s.failure_pct}"></label>
      <label class="field">Наценка, %<input name="markup_pct" type="number" value="${s.markup_pct}"></label></div>
      <div class="row" style="margin-top:10px"><button class="btn small" id="recalc">💱 Пересчитать все цены по курсу…</button>
        <span class="small muted">тариф, амортизация, работа и цены материалов</span></div></div>
    <div class="panel"><h3>Уведомления в Telegram</h3><div class="form">
      <label class="field">Токен бота (от @BotFather)<input name="telegram_token" value="${esc(s.telegram_token)}"></label>
      <label class="field">Chat ID<input name="telegram_chat_id" value="${esc(s.telegram_chat_id)}"></label></div>
      <div class="row" style="margin-top:8px">${[['finished', 'завершение'], ['error', 'ошибка'], ['paused', 'пауза'], ['cancelled', 'отмена'], ['offline', 'потеря связи при печати'], ['first_layer', 'снимок первого слоя (если есть камера)']].map(([k, v]) => `<label class="row small"><input type="checkbox" data-ev="${k}" ${ev.has(k) ? 'checked' : ''}> ${v}</label>`).join('')}</div>
      <div class="row" style="margin-top:8px"><button class="btn" id="tg-test">Отправить тест</button></div></div>
  </div><div>
    <div class="panel"><h3>Слайсер</h3><div class="form" style="grid-template-columns:1fr">
      <label class="field">Путь к OrcaSlicer / Bambu Studio (пусто — искать автоматически)<input name="slicer_path" value="${esc(s.slicer_path)}" placeholder="C:\\Program Files\\OrcaSlicer\\orca-slicer.exe"></label>
      <label class="field">Папка профилей (пусто — профили из установки слайсера)<input name="slicer_profiles_dir" value="${esc(s.slicer_profiles_dir)}"></label>
      <label class="field">PrusaSlicer (для смолы)<input name="prusaslicer_path" value="${esc(s.prusaslicer_path)}" placeholder="C:\\Program Files\\Prusa3D\\PrusaSlicer\\prusa-slicer-console.exe"></label>
      <label class="field">UVtoolsCmd (для смолы)<input name="uvtools_path" value="${esc(s.uvtools_path)}"></label></div>
      <p class="small muted">Найдено: ${(S.info.slicers || []).map((x) => esc(x.name + ' — ' + x.path)).join('<br>') || 'FDM-слайсер не найден'}
        ${S.info.prusaslicer ? '<br>PrusaSlicer — ' + esc(S.info.prusaslicer) : ''}${S.info.uvtools ? '<br>UVtools — ' + esc(S.info.uvtools) : ''}</p></div>
    <div class="panel"><h3>Сеть и доступ</h3><div class="form">
      <label class="field">Подсеть для поиска<input name="discovery_subnet" value="${esc(s.discovery_subnet)}" placeholder="${esc(S.info.subnet || '192.168.1.0/24')}"></label>
      <label class="field">Кадров камеры в секунду<input name="camera_fps" type="number" step="0.5" value="${s.camera_fps}"></label>
      </div>
      <div id="pin-panel"></div></div>
    <div class="panel" id="move-panel"><h3>Перенос на другой компьютер</h3>
      <p class="small muted" style="margin:0 0 10px">Например, с офисного ПК на Mac mini. В копии — принтеры с кодами доступа,
        настройки, история, изделия и формы, весь каталог файлов. Храните её у себя.</p>
      <div class="row"><a class="btn" href="api/backup" download>⬇ Скачать копию</a>
        <label class="btn" style="cursor:pointer">⬆ Восстановить из копии…<input type="file" id="restore-file" accept=".zip" hidden></label></div>
      <div class="small muted" id="restore-msg" style="margin-top:8px"></div></div>
    <div class="panel"><h3>Обновления</h3><div id="update-panel"></div>
      <label class="row small" style="margin-top:10px"><input type="checkbox" name="auto_update" ${s.auto_update !== false ? 'checked' : ''}> устанавливать обновления автоматически</label>
      <details style="margin-top:8px"><summary class="small muted">Источник обновлений</summary><div class="form" style="grid-template-columns:1fr;margin-top:8px">
        <label class="field">Репозиторий GitHub (владелец/имя)<input name="update_repo" value="${esc(s.update_repo || '')}" placeholder="из сборки"></label>
        <label class="field">или адрес JSON-манифеста<input name="update_url" value="${esc(s.update_url || '')}"></label></div></details></div>
    <div class="panel small muted">REVER 3D ${esc(S.info.version || '')} · данные: <code>${esc(S.info.data_dir || '')}</code></div>
  </div></div>
  <div class="row" style="margin-top:14px"><span class="spacer"></span><button class="btn primary" id="save">Сохранить</button></div>`;
  if (!EMBED) renderCrmPanel();   // внутри CRM связь с ней настраивать незачем
  $('#restore-file').onchange = (e) => restoreBackup(e.target.files[0]);
  $('#save').onclick = async () => {
    const body = {};
    $$('#main [name]').forEach((el) => { body[el.name] = el.type === 'number' ? +el.value : el.type === 'checkbox' ? el.checked : el.value; });
    body.notify_events = $$('[data-ev]').filter((c) => c.checked).map((c) => c.dataset.ev);
    if (await guard(() => api('/settings', { method: 'PUT', json: body }), 'Настройки сохранены')) {
      S.info = await api('/info');
      renderSettings();
    }
  };
  renderPinPanel();
  $('#recalc').onclick = async () => {
    const from = S.settings.currency || '₽';
    const rate = parseFloat(String(window.prompt(`Сколько новых единиц валюты в 1 ${from}?\nНапример, из рублей в тенге: 1 ₽ ≈ 6 ₸ — введите 6.\nВсе цены будут умножены на это число.`, '') || '').replace(',', '.'));
    if (!rate || rate <= 0) return;
    const to = $('[name=currency]').value;
    const keys = ['electricity_price', 'depreciation_per_hour', 'labor_per_job'];
    const body = { currency: to };
    keys.forEach((k) => { body[k] = Math.round((+S.settings[k] || 0) * rate * 100) / 100; });
    const mats = await api('/materials');
    await guard(async () => {
      await api('/settings', { method: 'PUT', json: body });
      for (const m of mats) await api('/materials', { method: 'POST', json: { ...m, price: Math.round((+m.price || 0) * rate) } });
    }, `Цены пересчитаны: ×${rate}, валюта ${to}`);
    renderSettings();
  };
  $('#tg-test').onclick = async () => {
    const r = await guard(() => api('/settings/test-telegram', { method: 'POST' }));
    if (r) toast(r.ok ? 'Сообщение отправлено' : 'Не удалось — проверьте токен и Chat ID (и что вы написали боту /start)', r.ok ? 'ok' : 'error');
  };
  S.update = await api('/update').catch(() => S.update);
  renderUpdatePanel();
}

// ------------------------------------------------------------------ старт
// ------------------------------------------------------------------ REVER CRM
// Раздел «3D-печать» в CRM: программа сама отправляет туда принтеры, каталог и себестоимость
// и выполняет команды «пауза / стоп / печатать». Ключ — CRM → Настройки → REVER 3D.
function crmAgo(t) {
  if (!t) return 'ещё не было';
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 60 ? `${s} с назад` : s < 3600 ? `${Math.round(s / 60)} мин назад` : new Date(t * 1000).toLocaleString('ru-RU');
}
async function renderCrmPanel() {
  const el = $('#crm-panel');
  if (!el) return;
  let c;
  try { c = await api('/crm'); } catch (e) { el.innerHTML = `<h3>REVER CRM</h3><p class="msg err">${esc(e.message || e)}</p>`; return; }
  const badge = { ok: ['idle', 'на связи'], error: ['error', 'нет связи'], off: ['offline', 'не подключено'] }[c.state] || ['offline', c.state];
  el.innerHTML = `<div class="row"><h3 style="margin:0">REVER CRM</h3><span class="spacer"></span><span class="badge ${badge[0]}">${badge[1]}</span></div>
    <p class="small muted" style="margin:8px 0 10px">Принтеры, каталог файлов и себестоимость гипса будут видны в CRM в разделе «3D-печать»;
      оттуда можно поставить на паузу, остановить или запустить печать. Компьютер с REVER 3D должен быть включён.</p>
    ${c.state === 'error' ? `<p class="msg err" style="margin:0 0 10px">${esc(c.message)}</p>` : ''}
    ${c.state === 'ok' ? `<p class="small" style="margin:0 0 10px">✓ ${esc(c.message)} · последний обмен ${esc(crmAgo(c.last_ok))}</p>` : ''}
    ${c.tunnel && c.tunnel.state === 'ok' ? `<p class="small" style="margin:0 0 10px">🌐 Удалённый доступ: вся программа открывается из CRM по адресу
      <b>${esc((c.url || '').replace(/^https?:\/\//, ''))}/r3d/</b> (владелец и админ)</p>`
      : c.tunnel && c.tunnel.state === 'error' && c.key_set ? `<p class="small muted" style="margin:0 0 10px">Удалённый доступ: ${esc(c.tunnel.message)}</p>` : ''}
    <div class="form" style="grid-template-columns:1fr">
      <label class="field">Адрес CRM<input id="crm-url" value="${esc(c.url || 'https://crm.rever.kz')}" placeholder="https://crm.rever.kz"></label>
      <label class="field">Ключ (CRM → Настройки → REVER 3D)<input id="crm-key" type="password" autocomplete="off"
        placeholder="${c.key_set ? 'ключ сохранён — вставьте новый, чтобы заменить' : 'r3d_…'}"></label></div>
    <div class="row" style="margin-top:10px"><button class="btn primary" id="crm-connect">${c.key_set ? 'Сохранить и проверить' : 'Подключить'}</button>
      ${c.key_set ? '<button class="btn" id="crm-off">Отключить</button>' : ''}
      <span class="spacer"></span><span class="small muted">Этот компьютер: ${esc(c.device || '')}</span></div>`;
  $('#crm-connect').onclick = async () => {
    const key = $('#crm-key').value.trim();
    if (!key && !c.key_set) { toast('Вставьте ключ из CRM', 'error'); return; }
    const btn = $('#crm-connect');
    btn.disabled = true; btn.textContent = 'Проверяю…';
    const r = key ? await guard(() => api('/crm/connect', { method: 'POST', json: { url: $('#crm-url').value.trim(), key } }))
      : await guard(() => api('/settings', { method: 'PUT', json: { crm_url: $('#crm-url').value.trim() } }));
    if (r && r.state === 'ok') toast('REVER 3D подключён к CRM', 'ok');
    else if (r && r.state === 'error') toast(r.message, 'error');
    setTimeout(renderCrmPanel, key ? 0 : 1500);
  };
  if ($('#crm-off')) $('#crm-off').onclick = async () => {
    if (!confirmBox('Отключить REVER 3D от CRM? Принтеры пропадут из раздела «3D-печать».')) return;
    await guard(() => api('/crm/disconnect', { method: 'POST' }), 'Отключено от CRM');
    renderCrmPanel();
  };
}
// ------------------------------------------------------------------ перенос на другой компьютер
// Копия: api/backup (zip). Восстановление: данные из копии встают на место при перезапуске программы,
// прежние откладываются в папку before-restore-… (не удаляются).
function restoreBackup(file) {
  if (!file) return;
  const msg = $('#restore-msg');
  if (!confirmBox(`Восстановить REVER 3D из копии «${file.name}»?\n\nПринтеры, настройки, история и каталог этого компьютера ` +
    'заменятся данными из копии (нынешние не удалятся, а отложатся в папку before-restore). Программа перезапустится.\n\n' +
    'На старом компьютере REVER 3D нужно выключить: два сервера с одним ключом CRM мешают друг другу.')) return;
  const fd = new FormData();
  fd.append('file', file);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', 'api/backup/restore');
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) msg.textContent = `Загружаю копию: ${Math.round((e.loaded / e.total) * 100)}%`; };
  xhr.onload = () => {
    let r = {};
    try { r = JSON.parse(xhr.responseText); } catch { /* */ }
    if (xhr.status >= 300) { msg.textContent = '✗ ' + (r.detail || xhr.responseText || xhr.statusText); return; }
    if (r.restart) {
      msg.textContent = `✓ Копия${r.from ? ' с компьютера «' + r.from + '»' : ''} принята. Программа перезапускается…`;
      setTimeout(() => location.reload(), 9000);
    } else {
      msg.textContent = '✓ Копия принята. Перезапустите REVER 3D, чтобы данные встали на место.';
    }
  };
  xhr.onerror = () => { msg.textContent = '✗ Ошибка сети при загрузке копии'; };
  msg.textContent = 'Загружаю копию…';
  xhr.send(fd);
}

// Кнопка «Подключить этот компьютер» в CRM открывает REVER 3D с адресом и ключом в ссылке.
async function crmLinkConnect() {
  const m = location.hash.match(/^#crm-connect\?(.+)$/);
  if (!m) return;
  history.replaceState(null, '', location.pathname + location.search);
  const q = new URLSearchParams(m[1]);
  const url = q.get('url') || '', key = q.get('key') || '';
  if (!/^https?:\/\/[^/]+$/.test(url) || !/^r3d_[A-Za-z0-9_-]{10,}$/.test(key)) { toast('Ссылка из CRM повреждена', 'error'); return; }
  if (!confirmBox(`Подключить REVER 3D к CRM ${url.replace(/^https?:\/\//, '')}?\nСотрудники CRM будут видеть принтеры и смогут запускать печать.`)) return;
  const r = await guard(() => api('/crm/connect', { method: 'POST', json: { url, key } }));
  if (r) toast(r.state === 'ok' ? 'REVER 3D подключён к CRM' : r.message, r.state === 'ok' ? 'ok' : 'error');
  if (S.tab === 'settings') renderSettings();
}

(async () => {
  try {
    const a = await fetch('api/auth').then((r) => r.json());
    if (a.state && a.state !== 'ok') { await showLock(); return; }
  } catch (e) { /* сервер перезапускается — обычная загрузка ниже покажет ошибку и подключится снова */ }
  try {
    [S.info, S.drivers, S.settings] = await Promise.all([api('/info'), api('/drivers'), api('/settings')]);
    setPrinters(await api('/printers'));
    S.update = S.info.update;
    renderUpdateBar();
  } catch (e) { toast('Сервер недоступен: ' + e.message, 'error'); }
  connectWs();
  setTab(S.tab);
  crmLinkConnect();
  // обновлять «осталось/будет готово» раз в минуту
  setInterval(() => { if (S.tab === 'printers') S.order.forEach(updatePrinterCard); }, 60000);
})();

// ------------------------------------------------------------------ производство из гипса
// Силиконовые формы (ресурс и счётчик заливок), изделия (себестоимость и цена), партия (сроки и материалы),
// склад литья (гипс, силикон, лак). Данные — /api/production, связь с REVER — поле «ID товара в REVER».
const PROD_TABS = [['molds', 'Формы'], ['products', 'Изделия'], ['batch', 'Партия'], ['stock', 'Склад']];
const WEAR_TXT = { ok: '', soon: 'скоро менять', worn: 'ресурс исчерпан', retired: 'списана' };
const WEAR_CLR = { ok: 'var(--ok)', soon: 'var(--warn)', worn: 'var(--err)', retired: 'var(--muted)' };
const kg = (g) => `${fmtNum((+g || 0) / 1000, (+g || 0) < 10000 ? 2 : 1)} кг`;
const cur = () => (S.prod && S.prod.data && S.prod.data.currency) || (S.settings && S.settings.currency) || '₸';
const tg = (v) => `${fmtNum(v, 0)} ${cur()}`;
const plural = (n, one, few, many) => { const a = Math.abs(n) % 100, b = a % 10;
  return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many; };

async function renderProduction(tab) {
  S.prod = S.prod || { tab: localStorageGet('prod_tab') || 'molds', data: null, showRetired: false };
  if (tab) { S.prod.tab = tab; localStorageSet('prod_tab', tab); }
  $('#main').innerHTML = `<div class="row" style="align-items:flex-start;margin-bottom:6px">
      <div><h2 style="margin-bottom:4px">Гипс и силикон</h2>
        <div class="page-sub" style="margin:0 0 16px">Силиконовые формы и их ресурс, себестоимость изделий, расчёт партии</div></div>
      <span class="spacer"></span>
      <div class="tabs" id="prod-tabs">${PROD_TABS.map(([k, t]) => `<button data-pt="${k}" class="${k === S.prod.tab ? 'active' : ''}">${t}</button>`).join('')}</div>
    </div><div id="prod-body"><p class="muted">Загрузка…</p></div>`;
  $('#prod-tabs').onclick = (e) => { const b = e.target.closest('[data-pt]'); if (b) renderProduction(b.dataset.pt); };
  try {
    S.prod.data = await api('/production');
    if (!S.settings || !S.settings.currency) S.settings = await api('/settings');
  } catch (e) {
    view('prod-body').innerHTML = `<p class="msg err">${esc(e.message || e)}</p>`;
    return;
  }
  ({ molds: prodMolds, products: prodProducts, batch: prodBatch, stock: prodStock })[S.prod.tab]();
}
function prodRefresh(data) { if (data && data.molds) S.prod.data = data; renderProduction(); }
const prodProduct = (id) => (S.prod.data.products || []).find((p) => p.id === id);
const castMats = (type) => (S.prod.data.materials || []).filter((m) => !type || (m.type || '').toLowerCase().includes(type));
function matOptions(sel, type) {
  return `<option value="">—</option>${castMats(type).concat(type ? castMats().filter((m) => !(m.type || '').toLowerCase().includes(type)) : [])
    .map((m) => `<option value="${m.id}" ${+sel === m.id ? 'selected' : ''}>${esc(m.name)}${m.price ? ` · ${tg(m.price)}/кг` : ' · цена не указана'}</option>`).join('')}`;
}

// ---------------------------------------------------------------- формы
function prodMolds() {
  const D = S.prod.data;
  const list = D.molds.filter((m) => S.prod.showRetired || m.state !== 'retired');
  const soon = D.molds.filter((m) => m.state === 'soon' || m.state === 'worn').length;
  view('prod-body').innerHTML = `<div class="row" style="margin-bottom:14px">
      <button class="btn primary" id="pm-add">+ Новая форма</button>
      <label class="row small muted" style="gap:6px"><input type="checkbox" id="pm-ret" ${S.prod.showRetired ? 'checked' : ''}> показывать списанные</label>
      <span class="spacer"></span>
      ${soon ? `<span class="badge paused">${soon} ${plural(soon, 'форму', 'формы', 'форм')} пора менять</span>` : ''}
    </div>
    ${list.length ? `<div class="grid">${list.map(moldCard).join('')}</div>` : `<div class="panel empty">
      <p style="font-size:15px;margin:0 0 6px"><b>Форм пока нет</b></p>
      <p class="small">Добавьте силиконовую форму: сколько изделий даёт за заливку и сколько заливок выдерживает.<br>
      Или сделайте опалубку в «Формах для литья» и нажмите там «＋ В учёт форм».</p></div>`}`;
  $('#pm-add').onclick = () => editMold({});
  $('#pm-ret').onchange = (e) => { S.prod.showRetired = e.target.checked; prodMolds(); };
  $$('[data-mcast]').forEach((b) => { b.onclick = () => addCasts(+b.dataset.mcast, 1); });
  $$('[data-mcasts]').forEach((b) => { b.onclick = () => castDialog(+b.dataset.mcasts); });
  $$('[data-mlog]').forEach((b) => { b.onclick = () => moldLog(+b.dataset.mlog); });
  $$('[data-medit]').forEach((b) => { b.onclick = () => editMold(D.molds.find((m) => m.id === +b.dataset.medit)); });
}
function moldCard(m) {
  const p = m.product_id ? prodProduct(m.product_id) : null;
  const pct = Math.min(100, Math.round(m.wear * 100));
  return `<div class="panel">
    <div class="card-head"><div style="min-width:0"><div class="title">${esc(m.name)}</div>
      <div class="sub">${p ? esc(p.name) : 'без изделия'} · ${m.cavities} ${plural(m.cavities, 'изделие', 'изделия', 'изделий')} за заливку</div></div>
      <span class="spacer"></span>${WEAR_TXT[m.state] ? `<span class="badge" style="color:${WEAR_CLR[m.state]};background:color-mix(in srgb, ${WEAR_CLR[m.state]} 15%, transparent)">${WEAR_TXT[m.state]}</span>` : ''}</div>
    <div class="progress" title="Ресурс формы"><div style="width:${pct}%;background:${m.state === 'ok' ? 'var(--logo-grad)' : WEAR_CLR[m.state]}"></div></div>
    <div class="row small" style="justify-content:space-between"><span><b style="font-size:15px">${m.casts}</b> из ${m.life} заливок</span>
      <span class="muted">осталось ${m.left}</span></div>
    <div class="small muted" style="margin-top:6px">${m.silicone_g ? `силикон ${fmtNum(m.silicone_g, 0)} г · ` : ''}форма стоит ${tg(m.cost)}${m.made_at ? ` · с ${fmtDate(m.made_at).split(',')[0]}` : ''}</div>
    <div class="actions">${m.state !== 'retired' ? `<button class="btn small primary" data-mcast="${m.id}">+1 заливка</button>
      <button class="btn small" data-mcasts="${m.id}">+ несколько…</button>` : ''}
      <button class="btn small" data-mlog="${m.id}">История</button>
      <button class="btn small" data-medit="${m.id}" title="Изменить">✎</button></div></div>`;
}
async function addCasts(id, casts, defects = 0, note = '') {
  const r = await guard(() => api(`/production/molds/${id}/casts`, { method: 'POST', json: { casts, defects, note } }),
    casts === 1 ? 'Заливка записана' : `Записано заливок: ${casts}`);
  if (r) prodRefresh(r);
}
function castDialog(id) {
  const m = S.prod.data.molds.find((x) => x.id === id);
  const d = modal(`Заливки — ${m.name}`, `<div class="form form-2">
      <label class="field">Сколько заливок<input name="casts" type="number" min="1" value="1" autofocus></label>
      <label class="field">Из них в брак, изделий<input name="defects" type="number" min="0" value="0"></label>
      <label class="field mo-span">Заметка<input name="note" placeholder="например: смена Андрея"></label></div>
    <p class="small muted">Счётчик формы вырастет, гипс спишется со склада (если у изделия указан гипс).</p>
    <div class="row"><span class="spacer"></span><button class="btn primary" id="ok">Записать</button></div>`);
  $('#ok', d.el).onclick = () => {
    const g = (n) => d.el.querySelector(`[name=${n}]`).value;
    d.close(); addCasts(id, Math.max(1, +g('casts') || 1), +g('defects') || 0, g('note'));
  };
}
async function moldLog(id) {
  const m = S.prod.data.molds.find((x) => x.id === id);
  const d = modal(`История заливок — ${m.name}`, '<p class="muted">Загрузка…</p>');
  const log = await api(`/production/molds/${id}/log`);
  d.el.innerHTML = log.length ? `<div class="table-wrap"><table><thead><tr><th>Когда</th><th class="num">Заливок</th><th class="num">Брак</th><th>Заметка</th></tr></thead><tbody>
    ${log.map((r) => `<tr><td>${fmtDate(r.at)}</td><td class="num">${r.casts}</td><td class="num">${r.defects || ''}</td><td>${esc(r.note || '')}</td></tr>`).join('')}</tbody></table></div>`
    : '<p class="muted">Заливок пока не было</p>';
}
function editMold(mo, opts = {}) {
  const D = S.prod.data;
  const isNew = !mo.id;
  const sil = mo.silicone_material_id || (castMats('силикон')[0] || {}).id;
  const np = opts.newProduct;
  const d = modal(isNew ? 'Новая силиконовая форма' : `Форма — ${mo.name}`, `<div class="form form-2">
      <label class="field mo-span">Название<input name="name" value="${esc(mo.name || '')}" placeholder="например: Шкатулка-асык, корпус №2"></label>
      <label class="field mo-span">Изделие<select name="product_id"><option value="">— без изделия —</option>
        ${np ? `<option value="__new" selected>＋ новое изделие «${esc(np.name)}»${np.plaster_g ? ` (гипса ≈ ${fmtNum(np.plaster_g, 0)} г)` : ''}</option>` : ''}
        ${D.products.map((p) => `<option value="${p.id}" ${mo.product_id === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label>
      <label class="field">Изделий за одну заливку<input name="cavities" type="number" min="1" value="${mo.cavities || 1}"></label>
      <label class="field">Ресурс, заливок<input name="life" type="number" min="1" value="${mo.life || 50}" title="Сколько заливок выдерживает форма: обычно 30–80"></label>
      <label class="field">Силикона на форму, г<input name="silicone_g" type="number" min="0" value="${mo.silicone_g || ''}"></label>
      <label class="field">Какой силикон<select name="silicone_material_id">${matOptions(sil, 'силикон')}</select></label>
      <label class="field">Прочее на форму, ${cur()}<input name="extra_cost" type="number" min="0" value="${mo.extra_cost || ''}" title="печать опалубки и мастер-модели и т.п."></label>
      ${isNew ? '' : `<label class="field">Уже залито раз<input name="casts" type="number" min="0" value="${mo.casts || 0}"></label>
      <label class="field">Состояние<select name="status"><option value="active" ${mo.status !== 'retired' ? 'selected' : ''}>в работе</option>
        <option value="retired" ${mo.status === 'retired' ? 'selected' : ''}>списана</option></select></label>`}
      <label class="field mo-span">Заметка<input name="notes" value="${esc(mo.notes || '')}"></label></div>
    ${isNew ? `<label class="row small" style="gap:8px;margin-top:10px"><input type="checkbox" name="take_silicone" checked> списать силикон со склада</label>` : ''}
    <div class="row" style="margin-top:14px">${isNew ? '' : '<button class="btn danger" id="del">Удалить</button>'}
      <span class="spacer"></span><button class="btn primary" id="save">Сохранить</button></div>`);
  if (!isNew) $('#del', d.el).onclick = async () => {
    if (!confirmBox(`Удалить форму «${mo.name}» вместе с историей заливок? Списать проще: «Состояние → списана».`)) return;
    const r = await guard(() => api(`/production/molds/${mo.id}`, { method: 'DELETE' }), 'Удалено');
    if (r) { d.close(); prodRefresh(r); }
  };
  $('#save', d.el).onclick = async () => {
    const g = (n) => { const el = d.el.querySelector(`[name=${n}]`); return el ? (el.type === 'checkbox' ? el.checked : el.value) : undefined; };
    let pid = g('product_id');
    if (pid === '__new') {
      const r = await guard(() => api('/production/products', { method: 'POST', json: { name: np.name, plaster_g: np.plaster_g || 0,
        plaster_material_id: (castMats('гипс')[0] || {}).id || null } }));
      if (!r) return;
      pid = r.product.id;
    }
    const body = { id: mo.id, name: g('name'), product_id: pid ? +pid : null, cavities: +g('cavities') || 1, life: +g('life') || 50,
      silicone_g: +g('silicone_g') || 0, silicone_material_id: g('silicone_material_id') ? +g('silicone_material_id') : null,
      extra_cost: +g('extra_cost') || 0, notes: g('notes'), take_silicone: !!g('take_silicone') };
    if (!isNew) { body.casts = +g('casts') || 0; body.status = g('status'); }
    const r = await guard(() => api('/production/molds', { method: 'POST', json: body }), 'Сохранено');
    if (r) { d.close(); S.prod.tab = 'molds'; prodRefresh(r); }
  };
}

// ---------------------------------------------------------------- изделия
function prodProducts() {
  const D = S.prod.data;
  view('prod-body').innerHTML = `<div class="row" style="margin-bottom:14px">
      <button class="btn primary" id="pp-add">+ Новое изделие</button><span class="spacer"></span>
      <label class="row small muted" style="gap:8px">Час работы мастера, ${cur()}
        <input id="pp-labor" type="number" min="0" style="width:110px" value="${D.labor_per_hour || ''}" placeholder="0"></label></div>
    ${D.products.length ? `<div class="panel"><div class="table-wrap"><table><thead><tr><th>Изделие</th><th class="num">Гипс</th><th class="num">Форм</th>
      <th class="num">Себестоимость</th><th class="num">Цена</th><th>REVER</th><th></th></tr></thead><tbody>
      ${D.products.map((p) => `<tr data-pedit="${p.id}" style="cursor:pointer"><td><b>${esc(p.name)}</b>
        ${p.calc.missing.length ? `<div class="small" style="color:var(--warn)">не указана ${esc(p.calc.missing.join(', '))}</div>` : ''}</td>
        <td class="num">${p.plaster_g ? fmtNum(p.plaster_g, 0) + ' г' : '—'}</td><td class="num">${p.calc.molds}</td>
        <td class="num"><b>${tg(p.calc.cost)}</b></td><td class="num">${tg(p.calc.price)}</td>
        <td class="small muted">${esc(p.rever_product_id || '')}</td><td><button class="btn small">✎</button></td></tr>`).join('')}
      </tbody></table></div><p class="small muted" style="margin:10px 0 0">Себестоимость: гипс + износ силиконовой формы
      (цена формы ÷ ресурс ÷ изделий за заливку) + лак/краска + работа + упаковка, с запасом на брак. Цена — с наценкой.</p></div>`
    : `<div class="panel empty"><p style="font-size:15px;margin:0 0 6px"><b>Изделий пока нет</b></p>
      <p class="small">Изделие — то, что получается из формы: сколько в нём гипса, краски и минут работы.</p></div>`}`;
  $('#pp-add').onclick = () => editProduct({});
  $('#pp-labor').onchange = async (e) => {
    const r = await guard(() => api('/settings', { method: 'PUT', json: { cast_labor_per_hour: +e.target.value || 0 } }), 'Сохранено');
    if (r) { S.settings = r; renderProduction(); }
  };
  $$('[data-pedit]').forEach((tr) => { tr.onclick = () => editProduct(prodProduct(+tr.dataset.pedit)); });
}
function editProduct(p) {
  const isNew = !p.id;
  const c = p.calc;
  const row = (l, v) => `<div class="row small" style="justify-content:space-between"><span class="muted">${l}</span><span>${tg(v)}</span></div>`;
  const d = modal(isNew ? 'Новое изделие' : p.name, `<div class="form form-2">
      <label class="field mo-span">Название<input name="name" value="${esc(p.name || '')}" placeholder="например: Шкатулка-асык"></label>
      <label class="field">Гипса на изделие, г<input name="plaster_g" type="number" min="0" value="${p.plaster_g || ''}" title="сухого порошка"></label>
      <label class="field">Какой гипс<select name="plaster_material_id">${matOptions(p.plaster_material_id || (isNew && (castMats('гипс')[0] || {}).id), 'гипс')}</select></label>
      <label class="field">Лак/краска на изделие, г<input name="paint_g" type="number" min="0" value="${p.paint_g || ''}"></label>
      <label class="field">Какой лак/краска<select name="paint_material_id">${matOptions(p.paint_material_id || (isNew && (castMats('лак')[0] || {}).id), 'лак')}</select></label>
      <label class="field">Работа на изделие, мин<input name="labor_min" type="number" min="0" value="${p.labor_min || ''}"></label>
      <label class="field">Заливок одной формы в день<input name="casts_per_day" type="number" min="1" value="${p.casts_per_day || 3}"></label>
      <label class="field">Упаковка, ${cur()}<input name="packaging" type="number" min="0" value="${p.packaging || ''}"></label>
      <label class="field">Прочее, ${cur()}<input name="extra" type="number" min="0" value="${p.extra || ''}"></label>
      <label class="field">Брак, %<input name="defect_pct" type="number" min="0" max="90" value="${p.defect_pct ?? 5}"></label>
      <label class="field">Наценка, %<input name="markup_pct" type="number" min="0" value="${p.markup_pct ?? 100}"></label>
      <label class="field mo-span">ID товара в REVER CRM <span class="muted">(для связи, можно пусто)</span><input name="rever_product_id" value="${esc(p.rever_product_id || '')}"></label></div>
    ${c ? `<div class="panel" style="margin-top:14px;padding:14px"><h3 style="margin-bottom:8px">Себестоимость одного изделия</h3>
      ${row('Гипс', c.parts.plaster)}${row(`Износ формы (${c.molds} ${plural(c.molds, 'форма', 'формы', 'форм')})`, c.parts.mold)}
      ${row('Лак/краска', c.parts.paint)}${row('Работа', c.parts.labor)}${row('Упаковка', c.parts.packaging)}${row('Прочее', c.parts.extra)}
      ${row('Запас на брак', c.defect)}
      <div class="row" style="justify-content:space-between;margin-top:6px;border-top:1px solid var(--border);padding-top:6px">
        <b>Себестоимость</b><b>${tg(c.cost)}</b></div>
      <div class="row" style="justify-content:space-between"><span>Цена с наценкой</span><b style="color:var(--accent)">${tg(c.price)}</b></div>
      ${c.missing.length ? `<p class="small" style="color:var(--warn);margin:8px 0 0">Не указана ${esc(c.missing.join(', '))} — расчёт занижен. Цены — во вкладке «Склад».</p>` : ''}</div>` : ''}
    <div class="row" style="margin-top:14px">${isNew ? '' : '<button class="btn danger" id="del">Удалить</button>'}
      <span class="spacer"></span><button class="btn primary" id="save">Сохранить</button></div>`);
  if (!isNew) $('#del', d.el).onclick = async () => {
    if (!confirmBox(`Удалить изделие «${p.name}»? Формы останутся, но без изделия.`)) return;
    const r = await guard(() => api(`/production/products/${p.id}`, { method: 'DELETE' }), 'Удалено');
    if (r) { d.close(); prodRefresh(r); }
  };
  $('#save', d.el).onclick = async () => {
    const g = (n) => d.el.querySelector(`[name=${n}]`).value;
    const num = (n) => +g(n) || 0;
    const body = { id: p.id, name: g('name'), plaster_g: num('plaster_g'), plaster_material_id: g('plaster_material_id') || null,
      paint_g: num('paint_g'), paint_material_id: g('paint_material_id') || null, labor_min: num('labor_min'),
      casts_per_day: Math.max(1, num('casts_per_day')), packaging: num('packaging'), extra: num('extra'),
      defect_pct: num('defect_pct'), markup_pct: num('markup_pct'), rever_product_id: g('rever_product_id').trim() };
    const r = await guard(() => api('/production/products', { method: 'POST', json: body }), 'Сохранено');
    if (r) { d.close(); prodRefresh(r); }
  };
}

// ---------------------------------------------------------------- партия
function prodBatch() {
  const D = S.prod.data;
  if (!D.products.length) {
    view('prod-body').innerHTML = '<div class="panel empty"><p>Сначала добавьте изделие во вкладке «Изделия» — партия считается по нему.</p></div>';
    return;
  }
  const b = S.prod.batch || { product_id: D.products[0].id, qty: 100, days: '' };
  view('prod-body').innerHTML = `<div class="cols" style="grid-template-columns:minmax(0,.8fr) minmax(0,1.3fr)"><div class="panel" style="align-self:start"><h3>Что и сколько</h3><div class="form form-2">
      <label class="field mo-span">Изделие<select id="pb-p">${D.products.map((p) => `<option value="${p.id}" ${p.id === b.product_id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label>
      <label class="field">Сколько годных, шт<input id="pb-q" type="number" min="1" value="${b.qty}"></label>
      <label class="field">Срок, рабочих дней <span class="muted">(можно пусто)</span><input id="pb-d" type="number" min="1" value="${b.days}"></label></div>
      <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary" id="pb-go">Рассчитать</button></div></div>
    <div id="pb-res"><div class="panel muted">Укажите изделие и количество — посчитаю заливки, дни, гипс и силикон,
      и хватит ли ресурса форм.</div></div></div>`;
  const go = async () => {
    S.prod.batch = { product_id: +$('#pb-p').value, qty: +$('#pb-q').value || 1, days: $('#pb-d').value };
    const r = await guard(() => api('/production/plan', { method: 'POST', json: S.prod.batch }));
    if (r) view('pb-res').innerHTML = batchHtml(r);
  };
  $('#pb-go').onclick = go;
  if (S.prod.batch) go();
}
function batchHtml(r) {
  const tile = (v, l, warn) => `<div class="stat"><span class="v" style="${warn ? 'color:var(--warn)' : ''}">${v}</span><span class="l">${l}</span></div>`;
  return `<div class="panel"><div class="stats">
      ${tile(r.casts, `${plural(r.casts, 'заливка', 'заливки', 'заливок')} (${r.pieces} шт с браком)`)}
      ${tile(r.days_with_current ?? '—', r.molds_active ? `дней на ${r.molds_active} ${plural(r.molds_active, 'форме', 'формах', 'формах')}` : 'форм нет — добавьте', !r.molds_active)}
      ${r.days ? tile(r.molds_needed_for_deadline, `форм нужно, чтобы успеть за ${r.days} дн.`, r.molds_to_add_for_deadline > 0) : ''}
      ${tile(r.new_molds, 'новых форм сделать', r.new_molds > 0)}
      ${tile(tg(r.cost_total), 'себестоимость партии')}${tile(tg(r.price_total), 'по цене продажи')}</div>
    ${r.warnings.length ? `<ul class="issues" style="margin-top:14px">${r.warnings.map((w) => `<li class="warning">${esc(w)}</li>`).join('')}</ul>`
      : '<ul class="issues" style="margin-top:14px"><li class="ok">Форм и материалов хватает</li></ul>'}
    ${r.materials.length ? `<div class="table-wrap" style="margin-top:14px"><table><thead><tr><th>Материал</th><th class="num">Нужно</th>
      <th class="num">На складе</th><th class="num">Докупить</th><th class="num">Стоимость</th></tr></thead><tbody>
      ${r.materials.map((m) => `<tr><td>${esc(m.what)}${m.material ? `<div class="small muted">${esc(m.material)}</div>` : ''}</td>
        <td class="num">${kg(m.need_g)}</td><td class="num">${m.have_g == null ? '—' : kg(m.have_g)}</td>
        <td class="num" style="${m.buy_g ? 'color:var(--warn);font-weight:600' : ''}">${m.buy_g ? kg(m.buy_g) : '—'}</td>
        <td class="num">${m.cost ? tg(m.cost) : '—'}</td></tr>`).join('')}</tbody></table></div>` : ''}</div>`;
}

// ---------------------------------------------------------------- склад литья
function prodStock() {
  const D = S.prod.data;
  view('prod-body').innerHTML = `<div class="row" style="margin-bottom:14px"><button class="btn primary" id="ps-add">+ Материал</button>
      <span class="spacer"></span><span class="small muted">Гипс списывается при записи заливок, силикон — при новой форме</span></div>
    <div class="grid">${D.materials.map((m) => `<div class="panel">
      <div class="card-head"><span class="swatch" style="width:18px;height:18px;border-radius:6px;background:${esc(m.color || '#ccc')}"></span>
        <div><div class="title">${esc(m.name)}</div><div class="sub">${esc(m.type || '')}</div></div><span class="spacer"></span>
        ${m.price ? '' : '<span class="badge paused">цена не указана</span>'}${m.remaining_g < 1000 ? ' <span class="badge error">заканчивается</span>' : ''}</div>
      <div class="stats" style="margin-top:12px"><div class="stat"><span class="v">${kg(m.remaining_g)}</span><span class="l">на складе</span></div>
        <div class="stat"><span class="v">${m.price ? tg(m.price) : '—'}</span><span class="l">за кг</span></div></div>
      <div class="actions"><button class="btn small primary" data-sin="${m.id}">+ Приход</button>
        <button class="btn small" data-sedit="${m.id}">✎ Цена и остаток</button></div></div>`).join('')}</div>`;
  $('#ps-add').onclick = () => editMaterial({ technology: 'casting', type: '', density: 1, diameter: 0, remaining_g: 0, price: 0, color: '#dddddd' },
    () => renderProduction());
  $$('[data-sedit]').forEach((b) => { b.onclick = () => editMaterial(D.materials.find((m) => m.id === +b.dataset.sedit), () => renderProduction()); });
  $$('[data-sin]').forEach((b) => { b.onclick = () => stockIn(D.materials.find((m) => m.id === +b.dataset.sin)); });
}
function stockIn(mt) {
  const d = modal(`Приход — ${mt.name}`, `<div class="form form-2">
      <label class="field">Сколько пришло, кг<input name="kg" type="number" min="0" step="0.1" autofocus></label>
      <label class="field">Цена за кг, ${cur()} <span class="muted">(если изменилась)</span><input name="price" type="number" min="0" value="${mt.price || ''}"></label></div>
    <div class="row" style="margin-top:12px"><span class="spacer"></span><button class="btn primary" id="ok">Оприходовать</button></div>`);
  $('#ok', d.el).onclick = async () => {
    const add = (+d.el.querySelector('[name=kg]').value || 0) * 1000;
    const price = +d.el.querySelector('[name=price]').value || mt.price || 0;
    const r = await guard(() => api('/materials', { method: 'POST', json: { ...mt, remaining_g: (+mt.remaining_g || 0) + add, price } }),
      `Оприходовано ${fmtNum(add / 1000, 1)} кг`);
    if (r) { d.close(); renderProduction(); }
  };
}
