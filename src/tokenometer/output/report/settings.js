/* Tokenometer settings page (P4.6, served by `tokenometer start`). Shows the settings as a form and posts
   them to api/settings (relative URL: the random key stays in the path). The server checks every value
   with the same rules as `config set` and answers with translated errors per field; nothing is saved
   while any field is wrong. Texts come from the embedded locale files. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const DATA = JSON.parse($('tokenometer-data').textContent);
  const I18N = JSON.parse($('tokenometer-i18n').textContent);
  const META = DATA.meta;
  const LANG = I18N[META.lang] ? META.lang : 'en';
  const LANGS = Object.keys(I18N);
  const THEME_KEY = 'tokenometer.report.theme'; // shared with the report
  const DIVIDER = { variable: '--settings-w', storageKey: 'tokenometer.settings.width', standard: 480, min: 320, restMin: 360 };
  let initial = DATA; // last saved state
  let selftest = false, hashTheme = null, themeChoice = 'auto';
  const errors = [];
  window.addEventListener('error', (e) => errors.push(String(e.message || e)));

  function t(key, vars) {
    let s = (I18N[LANG] || {})[key];
    if (s === undefined) s = (I18N.en || {})[key];
    if (s === undefined) s = key;
    return vars ? s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m)) : s;
  }
  const has = (key) => (I18N[LANG] || {})[key] !== undefined || (I18N.en || {})[key] !== undefined;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (v) => new Intl.NumberFormat({ de: 'de-DE', en: 'en-US' }[LANG] || LANG).format(v);
  function dateText(ts) {
    if (!ts) return '-';
    const d = new Date(ts);
    if (isNaN(d)) return '-';
    const p = (n) => String(n).padStart(2, '0');
    return LANG === 'de' ? `${p(d.getDate())}.${p(d.getMonth() + 1)}.${d.getFullYear()}` : `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  }
  const fid = (key) => 'f-' + key.replace(/\./g, '-');
  const eid = (key) => 'err-' + key.replace(/\./g, '-');

  // -- theme (same choice as in the report) --------------------------------------------------------
  function applyTheme() {
    const th = hashTheme || themeChoice;
    if (th === 'light' || th === 'dark') document.documentElement.dataset.theme = th;
    else delete document.documentElement.dataset.theme;
    $('theme-btn').textContent = t('report.theme.' + th);
  }
  try { themeChoice = localStorage.getItem(THEME_KEY) || 'auto'; } catch (e) { themeChoice = 'auto'; }

  const flagOf = (l) => (window.TokenFlags || {})[l || LANG] || '';
  // -- form ----------------------------------------------------------------------------------------
  function input(key, kind, value) {
    const id = fid(key), help = has('settings.h.' + key) ? `<span class="hint" id="${id}-h">${esc(t('settings.h.' + key))}</span>` : '';
    const describedBy = help ? ` aria-describedby="${id}-h ${eid(key)}"` : ` aria-describedby="${eid(key)}"`;
    let control;
    if (kind === 'language') {
      const opts = [['', t('settings.language.system')]].concat(LANGS.map((l) => [l, (I18N[l]._language_name || l) + (l === 'de' || l === 'en' ? '' : ' (MT)')]));
      control = `<span class="lang-pick"><span class="flag" data-flag-for="${id}" aria-hidden="true">${flagOf(value)}</span><select id="${id}" name="${esc(key)}"${describedBy}>${opts.map(([v, l]) => `<option value="${esc(v)}"${v === value ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></span>`;
    } else {
      const type = kind === 'date' ? 'date' : 'text';
      const extra = kind === 'number' ? ' inputmode="decimal"' : kind === 'currency' ? ' maxlength="3" autocapitalize="characters" spellcheck="false"' : '';
      control = `<input type="${type}" id="${id}" name="${esc(key)}" value="${esc(value)}"${extra}${describedBy}>`;
    }
    return `<div class="field" data-key="${esc(key)}"><label for="${id}">${esc(t('settings.f.' + key))}</label>${control}${help}<div class="field-error" id="${eid(key)}" role="alert"></div></div>`;
  }
  function renderGeneral() {
    $('general').innerHTML = DATA.sections.map(([name, keys]) => {
      const hint = has(`settings.section.${name}.hint`) ? `<p class="group-hint">${esc(t(`settings.section.${name}.hint`))}</p>` : '';
      return `<fieldset class="group"><legend>${esc(t('settings.section.' + name))}</legend>${hint}${keys.map((k) => input(k, DATA.kinds[k], initial.values[k] || '')).join('')}</fieldset>`;
    }).join('');
  }
  function renderProjects() {
    const head = `<thead><tr><th>${esc(t('settings.col.project'))}</th><th>${esc(t('settings.col.label'))}</th><th class="chk">${esc(t('settings.col.hidden'))}</th><th class="r">${esc(t('settings.col.records'))}</th><th>${esc(t('settings.col.last'))}</th></tr></thead>`;
    if (!initial.projects.length) {
      $('projects-table').innerHTML = head + `<tbody><tr><td colspan="5" class="empty-msg">${esc(t('settings.projects.none'))}</td></tr></tbody>`;
      return;
    }
    const rows = initial.projects.map((p, i) => {
      const ph = p.db_label ? ` placeholder="${esc(p.db_label)}"` : '';
      return `<tr data-i="${i}" data-key="${esc(p.key)}"${p.hidden ? ' class="is-hidden"' : ''}>`
        + `<td class="name">${esc(p.name)}${p.path ? `<small>${esc(p.path)}</small>` : ''}</td>`
        + `<td class="label"><input type="text" data-role="label" value="${esc(p.label)}"${ph} aria-label="${esc(t('settings.col.label') + ': ' + p.name)}"></td>`
        + `<td class="chk"><input type="checkbox" data-role="hidden"${p.hidden ? ' checked' : ''} aria-label="${esc(t('settings.col.hidden') + ': ' + p.name)}"></td>`
        + `<td class="r">${num(p.records)}</td><td>${esc(dateText(p.last_ts))}</td></tr>`;
    }).join('');
    $('projects-table').innerHTML = head + `<tbody>${rows}</tbody>`;
  }
  function renderStatic() {
    document.documentElement.lang = LANG;
    document.documentElement.dir = window.TokenRTL && window.TokenRTL.has(LANG) ? 'rtl' : 'ltr';
    document.title = t('settings.title');
    $('page-title').textContent = t('report.settings');
    $('report-link').textContent = t('settings.back');
    $('general-title').textContent = t('settings.general');
    $('projects-title').textContent = t('settings.projects');
    $('projects-hint').textContent = t('settings.projects.hint');
    $('search-label').textContent = t('settings.search');
    $('save-btn').textContent = t('settings.save');
    $('undo-btn').textContent = t('settings.undo');
    $('theme-btn').title = t('report.theme.hint');
    $('divider').setAttribute('aria-label', t('report.divider'));
    $('divider').title = t('report.divider');
    $('stand-text').textContent = t('settings.stand', { version: META.version });
    $('foot').innerHTML = `<p>${esc(t('settings.foot.file', { path: META.config_path || '-' }))}</p><p>${esc(t('settings.foot.check'))}</p><p>${esc(t('settings.foot.local'))}</p>`;
  }

  // -- state of the form ---------------------------------------------------------------------------
  function collect() {
    const values = {};
    for (const [, keys] of DATA.sections) for (const k of keys) values[k] = $(fid(k)).value;
    const projects = Array.from(document.querySelectorAll('#projects-table tbody tr[data-key]')).map((tr) => ({
      key: tr.dataset.key,
      label: tr.querySelector('[data-role=label]').value,
      hidden: tr.querySelector('[data-role=hidden]').checked,
    }));
    return { values, projects, lang: LANG };
  }
  function markChanged() {
    for (const [, keys] of DATA.sections) for (const k of keys) {
      $(fid(k)).closest('.field').classList.toggle('changed', $(fid(k)).value !== (initial.values[k] || ''));
    }
    for (const tr of document.querySelectorAll('#projects-table tbody tr[data-key]')) {
      const p = initial.projects[Number(tr.dataset.i)];
      const hidden = tr.querySelector('[data-role=hidden]').checked;
      tr.classList.toggle('changed', tr.querySelector('[data-role=label]').value !== p.label || hidden !== p.hidden);
      tr.classList.toggle('is-hidden', hidden);
    }
  }
  function clearErrors() {
    for (const el of document.querySelectorAll('.field-error')) el.textContent = '';
    for (const el of document.querySelectorAll('.field.bad')) el.classList.remove('bad');
    for (const el of document.querySelectorAll('[aria-invalid]')) el.removeAttribute('aria-invalid');
  }
  function showErrors(errs) {
    let first = null;
    for (const [key, msg] of Object.entries(errs)) {
      const box = $(eid(key)) || $('err-projects');
      box.textContent = msg;
      const field = $(fid(key));
      if (field) {
        field.closest('.field').classList.add('bad');
        field.setAttribute('aria-invalid', 'true');
        if (!first) first = field;
      }
    }
    if (first && !selftest) first.focus();
  }
  function status(text, kind) {
    const el = $('save-status');
    el.textContent = text;
    el.className = 'save-status' + (kind ? ' ' + kind : '');
  }
  function filterProjects() {
    const q = $('project-search').value.trim().toLowerCase();
    for (const tr of document.querySelectorAll('#projects-table tbody tr[data-key]')) {
      const p = initial.projects[Number(tr.dataset.i)];
      const text = `${p.name} ${p.path || ''} ${tr.querySelector('[data-role=label]').value}`.toLowerCase();
      tr.hidden = q !== '' && !text.includes(q);
    }
  }

  async function save() {
    clearErrors();
    status(t('settings.status.saving'));
    $('save-btn').disabled = true;
    const body = collect();
    let res;
    try {
      const r = await fetch('api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), cache: 'no-store' });
      res = await r.json();
    } catch (e) {
      status(t('settings.status.offline'), 'bad');
      return { ok: false, offline: true };
    } finally {
      $('save-btn').disabled = false;
    }
    if (!res.ok) {
      showErrors(res.errors || {});
      const n = Object.keys(res.errors || {}).length;
      status(res.message || t('settings.status.invalid', { n: num(n) }), 'bad');
      return res;
    }
    const langBefore = initial.values.language || '';
    initial = Object.assign({}, initial, res.state);
    if ((initial.values.language || '') !== langBefore && !selftest) { location.reload(); return res; }
    renderGeneral(); renderProjects(); filterProjects(); markChanged();
    status(t('settings.status.saved'), 'ok');
    return res;
  }

  function wire() {
    $('settings').addEventListener('submit', (e) => { e.preventDefault(); save(); });
    $('settings').addEventListener('input', markChanged);
    $('settings').addEventListener('change', markChanged);
    $('settings').addEventListener('change', (e) => {
      const f = e.target.id && document.querySelector(`[data-flag-for="${e.target.id}"]`);
      if (f) f.innerHTML = flagOf(e.target.value);
    });
    $('undo-btn').addEventListener('click', () => { clearErrors(); renderGeneral(); renderProjects(); filterProjects(); markChanged(); status(''); });
    $('project-search').addEventListener('input', filterProjects);
    $('theme-btn').addEventListener('click', () => {
      const cur = hashTheme || themeChoice;
      themeChoice = { auto: 'light', light: 'dark', dark: 'auto' }[cur] || 'auto';
      hashTheme = null;
      try { localStorage.setItem(THEME_KEY, themeChoice); } catch (e) { /* not remembered */ }
      applyTheme();
    });
  }

  // -- self-test (headless browser): divider, layout, and that a wrong value is refused with a message --
  async function runSelftest(div) {
    const out = { ok: true, page: 'settings', viewport: window.innerWidth, load_ms: Math.round(performance.now()) };
    const de = document.documentElement;
    const sticking = Array.from(document.querySelectorAll('body *')).filter((el) => {
      if (el.closest('.tablebox') || el.closest('#selftest')) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.right > de.clientWidth + 1;
    });
    out.sticking_out = sticking.slice(0, 5).map((el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : ''));
    out.horizontal_scroll = de.scrollWidth > de.clientWidth + 1 || sticking.length > 0;
    const h = $('divider');
    out.divider_visible = getComputedStyle(h).display !== 'none';
    if (out.divider_visible) {
      out.divider = window.TokenDivider.selftest(div, Object.assign({ handle: h, first: $('side'), second: $('main') }, DIVIDER));
      if (Object.values(out.divider).some((v) => v !== true)) out.ok = false;
    }
    // a wrong exchange rate must come back as a translated message at that field, and nothing is saved
    const field = $(fid('usd_rate')), before = field.value;
    field.value = 'abc';
    const res = await save();
    out.refused = res.ok === false && !res.offline && $(eid('usd_rate')).textContent.length > 0
      && field.getAttribute('aria-invalid') === 'true' && $('save-status').classList.contains('bad');
    out.error_text = $(eid('usd_rate')).textContent;
    field.value = before; clearErrors(); status('');
    if (!out.refused) out.ok = false;
    out.fields = document.querySelectorAll('.field').length;
    out.projects = document.querySelectorAll('#projects-table tbody tr[data-key]').length;
    out.errors = errors.slice();
    if (out.errors.length || out.horizontal_scroll) out.ok = false;
    $('selftest').textContent = JSON.stringify(out);
  }

  function start() {
    try {
      const p = new URLSearchParams(location.hash.slice(1));
      selftest = p.get('selftest') === '1';
      hashTheme = ['light', 'dark'].includes(p.get('theme')) ? p.get('theme') : null;
      if (selftest) { try { localStorage.setItem(DIVIDER.storageKey, '333'); } catch (e) { /* no storage */ } }
      renderStatic(); applyTheme(); renderGeneral(); renderProjects(); markChanged();
      const div = window.TokenDivider(Object.assign({ grid: $('layout'), handle: $('divider') }, DIVIDER));
      wire();
      if (selftest) runSelftest(div).catch((err) => { errors.push(String(err)); $('selftest').textContent = JSON.stringify({ ok: false, errors }); });
    } catch (err) {
      errors.push(String(err && err.stack || err));
      if (selftest) $('selftest').textContent = JSON.stringify({ ok: false, errors });
      throw err;
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
