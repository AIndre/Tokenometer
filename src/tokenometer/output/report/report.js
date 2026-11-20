/* Tokenometer report - page (P4.3, P4.5). Reads the embedded aggregate, filters in the browser, keeps the
   state in the address (#...), texts from the embedded locale files. No network, no storage of data. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const C = window.TokenCharts, TM = window.TokenModel;
  const esc = C.esc;
  const DATA = JSON.parse($('tokenometer-data').textContent);
  const I18N = JSON.parse($('tokenometer-i18n').textContent);
  const META = DATA.meta, D = DATA.dims, M = TM.prepare(DATA);
  const LANGS = Object.keys(I18N);
  const STORE = 'tokenometer.report.';
  const CAT_COLORS = ['var(--s1)', 'var(--s2)', 'var(--s3)'];
  const MODEL_COLORS = ['var(--s1)', 'var(--s2)', 'var(--s3)', 'var(--s4)', 'var(--s5)', 'var(--s6)', 'var(--s7)'];
  const EFFORT_ORDER = ['low', 'medium', 'high', 'xhigh', 'max', 'unknown'];
  const EFFORT_COLORS = { low: 'var(--seq-2)', medium: 'var(--seq-3)', high: 'var(--seq-4)', xhigh: 'var(--seq-5)', max: 'var(--seq-6)', unknown: 'var(--other)' };
  const FAMILIES = [['opus', 'Opus', 'var(--s1)'], ['sonnet', 'Sonnet', 'var(--s2)'], ['haiku', 'Haiku', 'var(--s3)'], ['fable', 'Fable', 'var(--s7)']];
  const TOP = 12;

  const DEFAULTS = { since: '', until: '', cat: '', proj: '', sess: '', model: '', effort: '', gran: 'day', stack: 'category', metric: 'tokens', heat: 'time', anon: false, lang: LANGS.includes(META.lang) ? META.lang : LANGS[0] };
  const HASH = { since: 'from', until: 'to', cat: 'cat', proj: 'proj', sess: 'sess', model: 'model', effort: 'effort', gran: 'gran', stack: 'stack', metric: 'metric', heat: 'heat', lang: 'lang', anon: 'anon' };
  const CHOICES = { gran: ['day', 'week', 'month'], stack: ['category', 'model'], metric: ['tokens', 'cost'], heat: ['time', 'tokens', 'cost'] };
  const S = Object.assign({}, DEFAULTS, { all: {} });
  // filters given on the command line (report --since ...) are the starting view; the address wins
  const INIT = META.initial || {};
  for (const k of ['since', 'until', 'cat', 'proj', 'model', 'effort']) if (INIT[k] !== undefined && INIT[k] !== null) S[k] = String(INIT[k]);
  let R = null, themeChoice = 'auto', hashTheme = null, selftest = false;
  const charts = new Map();
  const timings = { first_render_ms: null, renders: [] };

  // -- texts and numbers ----------------------------------------------------------------------------
  function t(key, vars) {
    let s = (I18N[S.lang] || {})[key];
    if (s === undefined) s = (I18N.en || {})[key];
    if (s === undefined) s = key;
    return vars ? s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m)) : s;
  }
  // number/date formats per language through Intl (P8.2); de/en keep their fixed formats
  const LOCALE_TAG = { de: 'de-DE', en: 'en-US' };
  const loc = () => LOCALE_TAG[S.lang] || S.lang;
  const SYMBOL_AFTER = new Set(['de', 'fr', 'es', 'it', 'pt', 'ru', 'uk', 'pl', 'vi', 'tr', 'id', 'nl', 'ar', 'ur']);
  const nf = new Map();
  function num(v, dec) {
    dec = dec || 0;
    const k = S.lang + dec;
    if (!nf.has(k)) nf.set(k, new Intl.NumberFormat(loc(), { minimumFractionDigits: dec, maximumFractionDigits: dec }));
    return nf.get(k).format(v || 0);
  }
  // right-to-left text: keep a number with its unit as one left-to-right run ("227.9 M", not "M 227.9")
  const iso = (s) => (window.TokenRTL && window.TokenRTL.has(S.lang) ? `⁦${s}⁩` : s);
  function compact(v) {  // same rule as Translator.compact: 999,950 -> "1.0 M", not "1,000.0 k"
    const units = [[1e3, 'k'], [1e6, 'M'], [1e9, 'G']];
    for (let i = units.length - 1; i >= 0; i--) {
      let [limit, suffix] = units[i];
      if (Math.abs(v) >= limit) {
        if (i + 1 < units.length && Math.abs(Math.round(v / limit * 10) / 10) >= 1000) [limit, suffix] = units[i + 1];
        return iso(`${num(v / limit, 1)} ${suffix}`);
      }
    }
    if (Math.abs(Math.round(v)) >= 1000) return iso(`${num(v / 1e3, 1)} k`);
    return num(v);
  }
  function money(usd, dec) {
    if (usd === null || usd === undefined) return t('cost.no_price');
    const amount = num(usd * (META.usd_rate || 1), dec === undefined ? 2 : dec);
    const cur = META.currency || 'USD', sym = { USD: '$', EUR: '€' }[cur] || cur;
    return iso(SYMBOL_AFTER.has(S.lang) ? `${amount} ${sym}` : `${sym}${amount}`);
  }
  function moneyAxis(v) { return money(v, v >= 100 || v === 0 ? 0 : v >= 10 ? 1 : 2); }
  function duration(sec) {
    let minutes = Math.round((sec || 0) / 60);
    const hours = Math.floor(minutes / 60);
    minutes -= hours * 60;
    return iso(hours ? `${num(hours)} h ${String(minutes).padStart(2, '0')} min` : `${minutes} min`);
  }
  function hoursAxis(sec) { return `${num(sec / 3600, sec && sec < 36000 ? 1 : 0)} h`; }
  const dayFmt = new Map();
  function dayText(iso, opts) {
    const k = S.lang + JSON.stringify(opts);
    if (!dayFmt.has(k)) dayFmt.set(k, new Intl.DateTimeFormat(loc(), { ...opts, timeZone: 'UTC' }));
    return dayFmt.get(k).format(new Date(Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10))));
  }
  function dateText(iso) {
    if (S.lang === 'de') return `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}`;
    return S.lang === 'en' ? iso : dayText(iso, { year: 'numeric', month: '2-digit', day: '2-digit' });
  }
  function dateShort(iso) {
    if (S.lang === 'de') return `${iso.slice(8, 10)}.${iso.slice(5, 7)}.`;
    // RTL languages: Intl inserts direction marks that scramble short axis labels, so use MM-DD
    return S.lang === 'en' || (window.TokenRTL && window.TokenRTL.has(S.lang)) ? iso.slice(5) : dayText(iso, { month: '2-digit', day: '2-digit' });
  }
  function dateTime(ts) {
    if (!ts) return '-';
    const d = new Date(ts);
    const iso = isoLocal(d), hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    return `${dateText(iso)} ${hm}`;
  }
  function periodText(key, by) {
    if (by === 'day') return dateText(key);
    if (by === 'week') return t('report.week', { year: key.slice(0, 4), week: key.slice(6) });
    const d = new Date(Date.UTC(+key.slice(0, 4), +key.slice(5, 7) - 1, 1));
    return new Intl.DateTimeFormat(loc(), { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(d);
  }
  function periodShort(key, by) {
    if (by === 'day') return dateShort(key);
    if (by === 'week') return key.slice(5);
    return periodText(key, by);
  }
  function weekdays(len) { // index = Python weekday (0 = Monday), as in D.days[i][3]
    const f = new Intl.DateTimeFormat(loc(), { weekday: len || 'short', timeZone: 'UTC' });
    return [0, 1, 2, 3, 4, 5, 6].map((i) => f.format(new Date(Date.UTC(2024, 0, 1 + i)))); // 1 Jan 2024 = Monday
  }
  // display order of the weekdays (config week_start; the week keys in D.days come from Python already)
  const WEEK_ORDER = META.week_start === 'sunday' ? [6, 0, 1, 2, 3, 4, 5] : [0, 1, 2, 3, 4, 5, 6];
  function pct(part, whole, dec) { return whole ? iso(`${num((100 * part) / whole, dec === undefined ? 1 : dec)} %`) : '-'; }

  // -- dates ----------------------------------------------------------------------------------------
  function isoLocal(d) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
  function addDays(iso, n) { const d = new Date(iso + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
  function dayRange(a, b) { const out = []; for (let d = a; d <= b && out.length < 4000; d = addDays(d, 1)) out.push(d); return out; }
  const firstDay = D.days.length ? D.days[0][0] : null, lastDay = D.days.length ? D.days[D.days.length - 1][0] : null;
  const genDay = isoLocal(new Date(META.generated_at));
  function quickRanges() {
    const g = genDay, m0 = g.slice(0, 8) + '01';
    const pm = new Date(g.slice(0, 7) + '-01T00:00:00Z'); pm.setUTCMonth(pm.getUTCMonth() - 1);
    const p0 = pm.toISOString().slice(0, 10);
    return [['d7', addDays(g, -6), g], ['d30', addDays(g, -29), g], ['month', m0, g], ['lastmonth', p0, addDays(m0, -1)],
      ['year', g.slice(0, 4) + '-01-01', g], ['all', '', '']];
  }

  // -- names (anonymous mode replaces projects, labels and sessions) ----------------------------------
  function letters(i) { let s = ''; i += 1; while (i > 0) { const r = (i - 1) % 26; s = String.fromCharCode(65 + r) + s; i = Math.floor((i - 1) / 26); } return s; }
  const tagList = Array.from(new Set(D.projects.map((p) => p[2]).filter(Boolean))).sort();
  // Anonymous letters like the exports (§9, exports.build_dataset): "Projekt A" is the most expensive project
  // of the current view, then by tokens. Before session 11 the letter came from the raw index - it differed
  // from the XLSX/CSV of the same view, skipped A when the first entry was "no project", and "Projekt Q"
  // revealed that at least 17 projects exist. Projects outside the view follow, in index order.
  let anonRank = new Map();
  function rankProjects() {
    const inView = Array.from(R.byProject.entries())
      .filter(([p, a]) => D.projects[p] && D.projects[p][0] !== '-' && a.s[0] > 0)
      .sort((x, y) => (y[1].s[8] - x[1].s[8]) || (TM.tokens(y[1]) - TM.tokens(x[1])) || (x[0] - y[0]))
      .map(([p]) => p);
    anonRank = new Map(inView.map((p, k) => [p, k]));
    D.projects.forEach((p, i) => { if (p[0] !== '-' && !anonRank.has(i)) anonRank.set(i, anonRank.size); });
  }
  function projectName(i) {
    const p = D.projects[i];
    if (!p || p[0] === '-') return t('project.none');
    return S.anon ? t('report.anon.project', { x: letters(anonRank.has(i) ? anonRank.get(i) : i) }) : p[1];
  }
  function tagName(tag) { return S.anon ? t('report.anon.label', { x: letters(tagList.indexOf(tag)) }) : tag; }
  function sessionName(i) {
    const s = D.sessions[i];
    if (S.anon) return t('report.anon.session', { n: num(i + 1) });
    return `${projectName(s[0])} · ${s[3] || s[2]}`;
  }
  function modelName(i) { const m = D.models[i]; return m.startsWith('claude-') ? m.slice(7) : m; }
  function effortName(e) { return t('effort.' + e); }

  // -- state <-> address ----------------------------------------------------------------------------
  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    for (const [k, h] of Object.entries(HASH)) {
      if (!p.has(h)) continue;
      const v = p.get(h);
      if (k === 'anon') S.anon = v === '1';
      else if (CHOICES[k]) { if (CHOICES[k].includes(v)) S[k] = v; }
      else if (k === 'lang') { if (LANGS.includes(v)) S.lang = v; }
      else if ((k === 'since' || k === 'until') && v && !/^\d{4}-\d{2}-\d{2}$/.test(v)) continue;
      else S[k] = v;
    }
    if (S.sess !== '' && !D.sessions[+S.sess]) S.sess = '';
    if (S.model !== '' && !D.models[+S.model]) S.model = '';
    if (S.cat && !D.categories.includes(S.cat)) S.cat = '';
    hashTheme = ['light', 'dark', 'auto'].includes(p.get('theme')) ? p.get('theme') : null;
    selftest = p.get('selftest') === '1';
    // share picture: #share=card|review&month=YYYY-MM&sanon=0|1&stheme=dark|light (&png=1 for the CLI)
    if (['card', 'review'].includes(p.get('share'))) { SH.kind = p.get('share'); SH.open = true; }
    if (/^\d{4}-\d{2}$/.test(p.get('month') || '')) SH.month = p.get('month');
    if (p.has('sanon')) SH.anon = p.get('sanon') === '1';
    if (['dark', 'light'].includes(p.get('stheme'))) SH.theme = p.get('stheme');
    SH.png = p.get('png') === '1';
  }
  function writeHash() {
    const p = new URLSearchParams();
    for (const [k, h] of Object.entries(HASH)) {
      const v = S[k];
      if (k === 'anon') { if (v) p.set(h, '1'); } else if (v !== DEFAULTS[k] && v !== '') p.set(h, v);
    }
    if (hashTheme) p.set('theme', hashTheme);
    if (selftest) p.set('selftest', '1');
    const text = p.toString();
    if (location.hash.slice(1) !== text) history.replaceState(null, '', text ? '#' + text : location.pathname + location.search);
  }

  function filter(withSession) {
    const f = { since: S.since || null, until: S.until || null, category: S.cat || null, effort: S.effort || null, projects: null, sessions: null, models: null };
    if (S.proj.startsWith('p:')) f.projects = new Set([+S.proj.slice(2)]);
    else if (S.proj.startsWith('l:')) {
      const tag = S.proj.slice(2);
      f.projects = new Set(D.projects.map((p, i) => (p[2] === tag ? i : -1)).filter((i) => i >= 0));
    }
    if (withSession !== false && S.sess !== '') f.sessions = new Set([+S.sess]);
    if (S.model !== '') f.models = new Set([+S.model]);
    return f;
  }

  // -- theme ----------------------------------------------------------------------------------------
  function applyTheme() {
    const th = hashTheme || themeChoice;
    if (th === 'light' || th === 'dark') document.documentElement.dataset.theme = th;
    else delete document.documentElement.dataset.theme;
  }
  try { themeChoice = localStorage.getItem(STORE + 'theme') || 'auto'; } catch (e) { themeChoice = 'auto'; }

  // -- flags ----------------------------------------------------------------------------------------
  const FLAGS = window.TokenFlags || {};

  // -- static texts ---------------------------------------------------------------------------------
  function renderStatic() {
    document.documentElement.lang = S.lang;
    document.documentElement.dir = window.TokenRTL && window.TokenRTL.has(S.lang) ? 'rtl' : 'ltr';
    document.title = t('report.title');
    const set = (id, key, vars) => { $(id).textContent = t(key, vars); };
    set('filter-title', 'report.filters'); set('lg-period', 'report.f.period'); set('lb-since', 'report.f.since');
    set('lb-until', 'report.f.until'); set('lb-category', 'report.f.category'); set('lb-project', 'report.f.project');
    set('lb-session', 'report.f.session'); set('lb-model', 'report.f.model'); set('lb-effort', 'report.f.effort');
    set('reset-btn', 'report.f.reset'); set('anon-label', 'report.anon.toggle'); set('print-btn', 'report.print'); set('share-btn', 'report.share.button');
    set('json-btn', 'report.json'); set('theme-btn', 'report.theme.' + (hashTheme || themeChoice));
    $('theme-btn').title = t('report.theme.hint');
    $('share-btn').title = t('report.share.button_hint');
    // served by `tokenometer start`: link to the settings page (relative, keeps the key in the path)
    if (META.server && META.server.settings) {
      const a = $('settings-link');
      a.hidden = false; a.href = META.server.settings; a.textContent = t('report.settings');
    }
    if (META.server) renderExportLinks();
    $('divider').setAttribute('aria-label', t('report.divider'));
    $('divider').title = t('report.divider');
    $('lang-select').innerHTML = LANGS.map((l) => `<option value="${l}"${l === S.lang ? ' selected' : ''}>${esc(I18N[l]._language_name || l)}</option>`).join('');
    $('lang-select').setAttribute('aria-label', t('report.language'));
    $('lang-flag').innerHTML = FLAGS[S.lang] || '';
    $('anon-toggle').checked = S.anon;
    $('stand-text').textContent = t('report.stand', { when: dateTime(META.generated_at), prices: META.prices.as_of ? dateText(String(META.prices.as_of).slice(0, 10)) : '-' });
    const a = S.since || firstDay, b = S.until || lastDay;
    $('period-text').textContent = a ? `${dateText(a)} – ${dateText(b)}` : t('report.no_data');
  }

  // -- exports (only when served by `tokenometer start`; the server builds the files) -----------------
  function exportQuery() {
    const q = new URLSearchParams();
    if (S.since) q.set('since', S.since);
    if (S.until) q.set('until', S.until);
    if (S.cat) q.set('cat', S.cat);
    if (S.proj.startsWith('p:')) { const p = D.projects[+S.proj.slice(2)]; if (p && p[0] !== '-') q.set('project_key', p[0]); }
    else if (S.proj.startsWith('l:')) q.set('label', S.proj.slice(2));
    if (S.sess !== '' && D.sessions[+S.sess]) q.set('session', D.sessions[+S.sess][2]);
    if (S.model !== '' && D.models[+S.model]) q.set('model', D.models[+S.model]);
    if (S.effort) q.set('effort', S.effort);
    if (S.anon) q.set('anon', '1');
    const text = q.toString();
    return text ? '?' + text : '';
  }
  function renderExportLinks() {
    const box = $('export-links'), query = exportQuery();
    box.hidden = false;
    box.title = t('report.export.title');
    box.innerHTML = [['xlsx', 'XLSX'], ['csv', 'CSV'], ['md', 'Markdown']]
      .map(([f, label]) => `<a class="btn" href="export/${f}${esc(query)}" download>${label}</a>`).join('');
  }

  // -- filter column --------------------------------------------------------------------------------
  function options(list, value) {
    return list.map(([v, label, group]) => (group !== undefined ? group : '') + `<option value="${esc(v)}"${String(v) === String(value) ? ' selected' : ''}>${esc(label)}</option>`).join('');
  }
  function renderFilters() {
    $('quick').innerHTML = quickRanges().map(([k, a, b]) =>
      `<button type="button" class="btn${S.since === a && S.until === b ? ' on' : ''}" data-range="${a}|${b}">${esc(t('report.q.' + k))}</button>`).join('');
    $('f-since').value = S.since; $('f-until').value = S.until;
    $('f-since').min = $('f-until').min = firstDay || ''; $('f-since').max = $('f-until').max = lastDay || '';
    $('f-category').innerHTML = options([['', t('report.all')]].concat(D.categories.map((c) => [c, t('category.' + c)])), S.cat);
    const projs = D.projects.map((p, i) => i).filter((i) => D.projects[i][0] !== '-').sort((a, b) => projectName(a).localeCompare(projectName(b)));
    let html = options([['', t('report.all')]], S.proj);
    if (tagList.length) html += `<optgroup label="${esc(t('report.f.labels'))}">` + options(tagList.map((g) => ['l:' + g, tagName(g)]), S.proj) + '</optgroup>';
    html += `<optgroup label="${esc(t('report.f.projects'))}">` + options(projs.map((i) => ['p:' + i, projectName(i)]), S.proj) + '</optgroup>';
    if (D.projects.some((p) => p[0] === '-')) html += options([['p:' + D.projects.findIndex((p) => p[0] === '-'), t('project.none')]], S.proj);
    $('f-project').innerHTML = html;
    const base = S.sess !== '' ? TM.select(M, filter(false)) : R;
    let sess = Array.from(base.bySession.keys()).sort((a, b) => (base.sessionDays.get(b)[1] - base.sessionDays.get(a)[1]) || (TM.tokens(base.bySession.get(b)) - TM.tokens(base.bySession.get(a))));
    const more = sess.length > 300;
    sess = sess.slice(0, 300);
    if (S.sess !== '' && !sess.includes(+S.sess)) sess.unshift(+S.sess);
    $('f-session').innerHTML = options([['', t('report.all') + (more ? ' ' + t('report.f.session_limit', { n: num(300) }) : '')]]
      .concat(sess.map((i) => [String(i), `${dateShort(D.days[(base.sessionDays.get(i) || [0, 0])[1]][0])} ${sessionName(i)}`])), S.sess);
    $('f-model').innerHTML = options([['', t('report.all')]].concat(M.modelRank.map((i) => [String(i), modelName(i)])), S.model);
    const efforts = EFFORT_ORDER.filter((e) => D.efforts.includes(e));
    $('f-effort').innerHTML = options([['', t('report.all')]].concat(efforts.map((e) => [e, effortName(e)])), S.effort);
    const tot = R.total;
    $('side-summary').innerHTML = `<dl>
      <dt>${esc(t('report.k.records'))}</dt><dd>${num(tot.s[0])}</dd>
      <dt>${esc(t('report.k.tokens'))}</dt><dd>${compact(TM.tokens(tot))}</dd>
      <dt>${esc(t('report.k.cost'))}</dt><dd>${money(tot.s[8])}</dd>
      <dt>${esc(t('report.k.compute'))}</dt><dd>${duration(tot.active)}</dd>
      <dt>${esc(t('report.k.presence'))}</dt><dd>${duration(tot.presence)}</dd>
      <dt>${esc(t('report.k.sessions'))}</dt><dd>${num(tot.sess ? tot.sess.size : 0)}</dd>
      <dt>${esc(t('report.k.days'))}</dt><dd>${num(Array.from(R.byDay.values()).filter((a) => a.s[0] > 0).length)}</dd></dl>`;
  }

  // -- blocks ---------------------------------------------------------------------------------------
  function block(id, title, sub, body, cls) {
    return `<section class="block${cls ? ' ' + cls : ''}" id="b-${id}" aria-labelledby="h-${id}"><h2 id="h-${id}">${esc(title)}</h2>` +
      (sub ? `<p class="sub">${esc(sub)}</p>` : '') + body + '</section>';
  }
  function chart(id, fn) { charts.set(id, fn); return `<div class="chart" data-chart="${id}"></div>`; }
  function optButtons(key, values, labelPrefix) {
    return values.map((v) => `<button type="button" class="btn${S[key] === v ? ' on' : ''}" data-opt="${key}=${v}" aria-pressed="${S[key] === v}">${esc(t(labelPrefix + v))}</button>`).join('');
  }
  function legend(items) { return `<div class="legend">${items.map(([name, color]) => `<span><i style="background:${color}"></i>${esc(name)}</span>`).join('')}</div>`; }
  function table(headers, rows, align, attrs) {
    return `<div class="tablebox"><table><thead><tr>${headers.map((h, i) => `<th class="${align[i] === 'r' ? 'r' : ''}">${esc(h)}</th>`).join('')}</tr></thead><tbody>` +
      rows.map((r, k) => `<tr${attrs ? attrs(k) : ''}>${r.map((c, i) => `<td class="${align[i] === 'r' ? 'r' : align[i] === 'n' ? 'name' : ''}">${c}</td>`).join('')}</tr>`).join('') +
      '</tbody></table></div>';
  }
  function alt(headers, rows, align) { return `<details class="alt"><summary>${esc(t('report.as_table'))}</summary>${table(headers, rows, align)}</details>`; }
  function lightHtml(light, label) {
    const icon = { green: '✓', yellow: '!', red: '✕' }[light] || '–';
    return `<span class="light ${light || 'none'}"><span class="dot" aria-hidden="true">${icon}</span>${esc(label || t(light ? 'light.' + light : 'report.light.none'))}</span>`;
  }

  // selected day range (for continuous axes)
  function selectedDays() {
    const keys = Array.from(R.byDay.keys());
    if (!keys.length) return [];
    let a = Math.min(...keys), b = Math.max(...keys);
    return dayRange(D.days[a][0], D.days[b][0]);
  }
  const dayIndex = new Map(D.days.map((d, i) => [d[0], i]));
  function periodLabels(by) {
    const days = selectedDays();
    if (by === 'day') return days;
    const col = by === 'week' ? 1 : 2, out = [];
    for (const iso of days) {
      const i = dayIndex.get(iso);
      const key = i !== undefined ? D.days[i][col] : (by === 'month' ? iso.slice(0, 7) : null);
      if (key && out[out.length - 1] !== key) out.push(key);
    }
    return out;
  }

  // "≈ " in front of values that contain estimated chat tokens (§6.8, A6.2)
  function est(a) { return a && a.s[TM.I.est] > 0 ? '≈ ' : ''; }

  function bTiles() {
    const has = D.categories.map((c, i) => M.data.facts.some((f) => f[4] === i));
    const tile = (title, a, color, cat, everHas) => {
      const noPrice = a.s[0] > 0 && a.s[10] === a.s[0];
      const body = everHas
        ? `<div class="big">${est(a)}${compact(TM.tokens(a))}</div><dl>
          <dt>${esc(t('report.k.cost'))}</dt><dd>${noPrice ? esc(t('cost.no_price')) : money(a.s[8])}</dd>
          <dt>${esc(t('report.k.compute'))}</dt><dd>${est(a)}${duration(a.active)}</dd>
          <dt>${esc(t('report.k.sessions'))}</dt><dd>${num(a.sess ? a.sess.size : 0)}</dd>
          <dt>${esc(t('report.k.records'))}</dt><dd>${num(a.s[0])}</dd></dl>`
        : `<div class="big">–</div><p class="note">${esc(t('report.tile.not_measurable'))}</p>`;
      const tag = cat ? 'button' : 'div';
      const attr = cat ? ` type="button" data-set="cat=${S.cat === cat ? '' : cat}" title="${esc(t('report.tile.click'))}"` : '';
      return `<${tag} class="tile${everHas ? '' : ' empty'}" style="--tile:${color}"${attr}><h3>${esc(title)}${S.cat === cat && cat ? ' ✓' : ''}</h3>${body}</${tag}>`;
    };
    const tiles = D.categories.map((c, i) => tile(t('category.' + c), R.byCategory[i], CAT_COLORS[i], c, has[i])).join('') +
      tile(t('report.total'), R.total, 'var(--other)', null, true);
    return block('tiles', t('report.b.tiles'), t('report.b.tiles.sub'), `<div class="tiles">${tiles}</div>`, 'full');
  }

  function bAmpel() {
    const sub = DATA.subscription, plan = DATA.plan;
    const parts = [];
    const lights = [];
    if (plan && plan.latest && plan.latest.length) {
      for (const acc of plan.latest) {
        const win = (value, light, stale, label, reset) => {
          if (value === null || value === undefined) return '';
          if (!stale && light) lights.push(light);
          const color = stale ? 'var(--other)' : { green: 'var(--good)', yellow: 'var(--warning)', red: 'var(--critical)' }[light] || 'var(--other)';
          return `<div><div>${esc(label)}: <b>${num(value, 0)} %</b> ${stale ? lightHtml(null, t('report.plan.stale')) : lightHtml(light)}</div>
            <div class="meter" role="img" aria-label="${esc(label)} ${num(value, 0)} %"><span style="width:${Math.min(100, value)}%;background:${color}"></span></div>
            ${reset && !stale ? `<p class="note">${esc(t('report.plan.reset', { when: dateTime(reset) }))}</p>` : ''}</div>`;
        };
        parts.push(`<div class="fact"><span>${esc(t('report.plan.title') + (plan.latest.length > 1 ? ' ' + acc.account : ''))}</span>
          ${win(acc.five_hour, acc.five_hour_light, acc.five_hour_stale, t('report.plan.five'), acc.resets_five_hour)}
          ${win(acc.seven_day, acc.seven_day_light, acc.seven_day_stale, t('report.plan.week'), acc.resets_seven_day)}
          <p class="note">${esc(t('report.plan.measured', { when: dateTime(acc.t) }))}</p></div>`);
      }
    }
    const months = (sub && sub.months) || [];
    const cur = months.find((m) => m.current) || months[months.length - 1];
    if (cur) {
      if (cur.traffic_light) lights.push(cur.traffic_light);
      let rows = `<div>${esc(t('report.sub.month', { month: periodText(cur.month, 'month') }))}: <b>${money(cur.api_usd)}</b></div>`;
      if (cur.forecast_api_usd !== null) rows += `<div>${esc(t('report.sub.forecast'))}: <b>${money(cur.forecast_api_usd)}</b>${cur.forecast_leverage !== null ? ` (${num(cur.forecast_leverage, 1)}×)` : ''}</div>`;
      if (sub.monthly_price_usd !== null && cur.subscription_active) {
        rows += `<div>${esc(t('report.sub.price', { plan: sub.plan || '-' }))}: <b>${money(sub.monthly_price_usd)}</b></div>`;
        if (cur.leverage !== null) rows += `<div>${esc(t('report.sub.leverage'))}: <b>${num(cur.leverage, 1)}×</b></div>`;
        if (cur.usd_per_mtok !== null) rows += `<div>${esc(t('report.sub.per_mtok'))}: <b>${money(cur.usd_per_mtok)}</b></div>`;
      }
      if (cur.traffic_light) {
        rows += `<div>${lightHtml(cur.traffic_light)} ${esc(t('report.sub.ratio', { pct: num(100 * cur.ratio, 0), ref: t(cur.reference === 'plan_limit' ? 'report.sub.ref.limit' : 'report.sub.ref.sub') }))}</div>`;
      } else {
        rows += `<p class="note">${esc(t('report.sub.none'))}</p>`;
      }
      if (sub.monthly_price !== null && sub.monthly_price_usd === null) rows += `<p class="note">${esc(t('report.sub.not_convertible'))}</p>`;
      parts.push(`<div class="fact"><span>${esc(t('report.sub.title'))}</span>${rows}</div>`);
    }
    const order = { red: 3, yellow: 2, green: 1 };
    const head = lights.sort((a, b) => order[b] - order[a])[0] || null;
    const source = plan && plan.latest && plan.latest.some((a) => !a.five_hour_stale || !a.seven_day_stale) ? 'report.ampel.by_plan' : 'report.ampel.by_sub';
    const headline = `<p>${lightHtml(head, head ? t('report.ampel.head.' + head) : t('report.light.none'))} <span class="note">${esc(head ? t(source) : t('report.ampel.none'))}</span></p>`;
    return block('ampel', t('report.b.ampel'), t('report.b.ampel.sub'), headline + `<div class="ampel">${parts.join('')}</div>`);
  }

  function bHistory() {
    const by = S.gran, mi = S.metric === 'cost' ? 1 : 0;
    const labels = periodLabels(by);
    const col = by === 'week' ? 1 : by === 'month' ? 2 : 0;
    const pos = new Map(labels.map((l, i) => [l, i]));
    let series;
    if (S.stack === 'category') {
      series = D.categories.map((c, i) => ({ name: t('category.' + c), color: CAT_COLORS[i], values: new Array(labels.length).fill(0) }));
      for (const [day, dc] of R.dayCategory) { const k = pos.get(D.days[day][col]); if (k !== undefined) for (let c = 0; c < 3; c++) series[c].values[k] += dc[c * 2 + mi]; }
    } else {
      const top = M.modelRank.slice(0, MODEL_COLORS.length);
      series = top.map((m, i) => ({ model: m, name: modelName(m), color: MODEL_COLORS[i], values: new Array(labels.length).fill(0) }));
      const other = { name: t('report.other'), color: 'var(--other)', values: new Array(labels.length).fill(0) };
      const at = new Map(top.map((m, i) => [m, i]));
      for (const [day, dm] of R.dayModel) {
        const k = pos.get(D.days[day][col]);
        if (k === undefined) continue;
        for (const [m, v] of dm) (at.has(m) ? series[at.get(m)] : other).values[k] += v[mi];
      }
      series.push(other);
    }
    series = series.filter((s) => s.values.some((v) => v > 0));
    const fmt = mi ? (v) => money(v) : (v) => compact(v);
    const opts = `<div class="opts">${optButtons('gran', CHOICES.gran, 'report.gran.')}<span>&nbsp;</span>${optButtons('stack', CHOICES.stack, 'report.stack.')}<span>&nbsp;</span>${optButtons('metric', CHOICES.metric, 'report.metric.')}</div>`;
    const body = opts + chart('history', (w) => C.stackedBars({ width: w, height: 260, labels, series, fmt, fmtAxis: mi ? moneyAxis : compact, fmtLabel: (l) => periodShort(l, by), title: t('report.b.history') })) +
      legend(series.map((s) => [s.name, s.color])) +
      alt([t('report.col.period')].concat(series.map((s) => s.name), [t('report.total')]),
        labels.map((l, i) => [esc(periodText(l, by))].concat(series.map((s) => fmt(s.values[i])), [fmt(series.reduce((a, s) => a + s.values[i], 0))])),
        'l' + 'r'.repeat(series.length + 1));
    return block('history', t('report.b.history'), t('report.b.history.sub'), body, 'full');
  }

  function bParallel() {
    const by = S.gran, labels = periodLabels(by), rolled = TM.rollup(M, R, by);
    const act = labels.map((l) => (rolled.get(l) || { active: 0 }).active), pres = labels.map((l) => (rolled.get(l) || { presence: 0 }).presence);
    const series = [{ name: t('report.k.compute'), color: 'var(--s1)', values: act }, { name: t('report.k.presence'), color: 'var(--s2)', values: pres, dash: true }];
    const factor = R.total.presence ? R.total.active / R.total.presence : 0;
    const body = chart('parallel', (w) => C.lineChart({ width: w, height: 220, labels, series, fmt: duration, fmtAxis: hoursAxis, fmtLabel: (l) => periodShort(l, by), title: t('report.b.parallel'),
      extraTip: (i) => (pres[i] ? t('report.parallel.factor', { f: num(act[i] / pres[i], 2) }) : '') })) +
      legend(series.map((s) => [s.name, s.color])) +
      `<p class="note">${esc(t('report.parallel.note', { f: num(factor, 2) }))}</p>` +
      alt([t('report.col.period'), t('report.k.compute'), t('report.k.presence')], labels.map((l, i) => [esc(periodText(l, by)), duration(act[i]), duration(pres[i])]), 'lrr');
    return block('parallel', t('report.b.parallel'), t('report.b.parallel.sub'), body);
  }

  function bHeat() {
    const k = { tokens: 0, cost: 1, time: 2 }[S.heat];
    const fmt = k === 0 ? compact : k === 1 ? (v) => money(v) : duration;
    const ws = weekdays('short'), wls = weekdays('long');
    const wd = WEEK_ORDER.map((i) => ws[i]), wdl = WEEK_ORDER.map((i) => wls[i]);
    const values = WEEK_ORDER.map((r) => Array.from({ length: 24 }, (_, h) => R.heat[(r * 24 + h) * 3 + k]));
    const hours = Array.from({ length: 24 }, (_, h) => String(h));
    const perDay = values.map((row) => row.reduce((a, v) => a + v, 0));
    const perHour = hours.map((_, h) => values.reduce((a, row) => a + row[h], 0));
    const total = perDay.reduce((a, v) => a + v, 0);
    let best = [0, 0];
    values.forEach((row, r) => row.forEach((v, h) => { if (v > values[best[0]][best[1]]) best = [r, h]; }));
    const night = perHour.reduce((a, v, h) => a + (h >= 22 || h < 6 ? v : 0), 0);
    const topDay = perDay.indexOf(Math.max(...perDay)), topHour = perHour.indexOf(Math.max(...perHour));
    const favs = total > 0 ? `<div class="facts">
      <div class="fact"><b>${esc(`${wd[best[0]]} ${best[1]}–${best[1] + 1}`)}</b><span>${esc(t('report.fav.slot'))}</span></div>
      <div class="fact"><b>${esc(wdl[topDay])}</b><span>${esc(t('report.fav.day'))}</span></div>
      <div class="fact"><b>${esc(`${topHour}–${topHour + 1}`)}</b><span>${esc(t('report.fav.hour'))}</span></div>
      <div class="fact"><b>${pct(night, total)}</b><span>${esc(t('report.fav.night'))}</span></div></div>` : '';
    const body = `<div class="opts">${optButtons('heat', CHOICES.heat, 'report.heat.')}</div>` +
      chart('heat', (w) => C.heatmap({ width: w, rows: wd, cols: hours, values, fmt, title: t('report.b.heat'), colTip: (h) => `${h}–${h + 1}` })) +
      `<p class="note">${esc(t('report.heat.note'))}</p>` +
      alt([t('report.col.weekday')].concat(hours), values.map((row, r) => [esc(wd[r])].concat(row.map((v) => (v ? fmt(v) : '')))), 'l' + 'r'.repeat(24));
    const profile = chart('weekday', (w) => C.stackedBars({ width: w, height: 170, labels: wd, series: [{ name: t('report.heat.' + S.heat), color: 'var(--s1)', values: perDay }], fmt, fmtAxis: k === 1 ? moneyAxis : k === 2 ? hoursAxis : compact, title: t('report.b.weekday') })) +
      `<p class="note">${esc(t('report.weekday.metric', { metric: t('report.heat.' + S.heat) }))}</p>` +
      alt([t('report.col.weekday'), t('report.heat.' + S.heat)], perDay.map((v, r) => [esc(wdl[r]), fmt(v)]), 'lr');
    weekdayHtml = block('weekday', t('report.b.weekday'), t('report.b.weekday.sub'), profile + favs);
    return block('heat', t('report.b.heat'), t('report.b.heat.sub'), body, 'full');
  }
  let weekdayHtml = '';
  function bWeekday() { return weekdayHtml; } // built together with the heatmap (same numbers)

  function showAllButton(key, n) {
    if (n <= TOP) return '';
    return `<div class="more"><button type="button" class="btn" data-all="${key}">${esc(S.all[key] ? t('report.show_less') : t('report.show_all', { n: num(n) }))}</button></div>`;
  }

  function bProjects() {
    const days = selectedDays();
    const rows = Array.from(R.byProject.entries()).filter(([, a]) => a.s[0] > 0).sort((a, b) => TM.tokens(b[1]) - TM.tokens(a[1]));
    const shown = S.all.projects ? rows : rows.slice(0, TOP);
    const total = TM.tokens(R.total) || 1;
    const body = rows.length ? table(
      [t('report.col.project'), t('report.k.sessions'), t('report.k.tokens'), t('report.col.share'), t('report.k.cost'), t('report.k.compute'), t('report.k.presence'), t('report.col.trend')],
      shown.map(([p, a]) => {
        const pd = R.projectDay.get(p) || new Map();
        const vals = days.map((iso) => { const i = dayIndex.get(iso); return i === undefined ? 0 : pd.get(i) || 0; });
        const tag = D.projects[p][2];
        return [`${esc(projectName(p))}${tag ? `<span class="tag">${esc(tagName(tag))}</span>` : ''}`, num(a.sess ? a.sess.size : 0), compact(TM.tokens(a)),
          pct(TM.tokens(a), total), money(a.s[8]), duration(a.active), duration(a.presence),
          C.sparkline({ width: 110, height: 22, values: vals, title: t('report.col.trend') })];
      }), 'nrrrrrrl', (k) => ` class="clickable" data-set="proj=p:${shown[k][0]}" title="${esc(t('report.click_filter'))}"`) + showAllButton('projects', rows.length)
      : `<p class="empty-msg">${esc(t('report.no_data'))}</p>`;
    return block('projects', t('report.b.projects'), t('report.b.projects.sub'), body, 'full');
  }

  function bSessions() {
    const rows = Array.from(R.bySession.entries()).sort((a, b) => TM.tokens(b[1]) - TM.tokens(a[1]));
    const shown = S.all.sessions ? rows : rows.slice(0, TOP);
    const body = rows.length ? table(
      [t('report.col.session'), t('report.col.days'), t('report.k.records'), t('report.k.tokens'), t('report.k.cost'), t('report.k.compute')],
      shown.map(([s, a]) => {
        const sd = R.sessionDays.get(s) || [0, 0], d0 = D.days[sd[0]][0], d1 = D.days[sd[1]][0];
        return [esc(sessionName(s)), esc(d0 === d1 ? dateText(d0) : `${dateShort(d0)}–${dateText(d1)}`), num(a.s[0]), compact(TM.tokens(a)), money(a.s[8]), duration(a.active)];
      }), 'nlrrrr', (k) => ` class="clickable" data-set="sess=${shown[k][0]}" title="${esc(t('report.click_filter'))}"`) + showAllButton('sessions', rows.length)
      : `<p class="empty-msg">${esc(t('report.no_data'))}</p>`;
    return block('sessions', t('report.b.sessions'), t('report.b.sessions.sub'), body);
  }

  function bDays() {
    const wdl = weekdays('short');
    const rows = Array.from(R.byDay.entries()).sort((a, b) => TM.tokens(b[1]) - TM.tokens(a[1])).slice(0, 10);
    const body = rows.length ? table([t('report.col.day'), t('report.k.tokens'), t('report.k.cost'), t('report.k.compute'), t('report.k.presence')],
      rows.map(([d, a]) => [esc(`${wdl[D.days[d][3]]} ${dateText(D.days[d][0])}`), compact(TM.tokens(a)), money(a.s[8]), duration(a.active), duration(a.presence)]), 'lrrrr',
      (k) => ` class="clickable" data-set="since=${D.days[rows[k][0]][0]}&until=${D.days[rows[k][0]][0]}" title="${esc(t('report.click_filter'))}"`)
      : `<p class="empty-msg">${esc(t('report.no_data'))}</p>`;
    return block('days', t('report.b.days'), t('report.b.days.sub'), body);
  }

  function bModels() {
    const fam = FAMILIES.map(([key, name, color]) => ({ key, name, color, value: 0 }));
    const other = { name: t('report.other'), color: 'var(--other)', value: 0 };
    const rows = Array.from(R.byModel.entries()).sort((a, b) => b[1].s[8] - a[1].s[8]);
    for (const [m, a] of rows) (fam.find((f) => D.models[m].toLowerCase().includes(f.key)) || other).value += a.s[8];
    const parts = fam.concat([other]).filter((p) => p.value > 0);
    const whole = R.total.s[8];
    const opus = fam[0].value, sonnet = fam[1].value;
    const body = `<div class="facts"><div class="fact"><b>${pct(opus, whole, 0)}</b><span>${esc(t('report.models.opus_share'))}</span></div>
      <div class="fact"><b>${pct(sonnet, whole, 0)}</b><span>${esc(t('report.models.sonnet_share'))}</span></div></div>` +
      chart('models', () => C.ring({ size: 190, parts, center: money(whole, 0), sub: t('report.k.cost'), fmt: (v) => money(v), title: t('report.b.models') })) +
      legend(parts.map((p) => [p.name, p.color])) +
      table([t('report.col.model'), t('report.k.records'), t('report.k.tokens'), t('report.k.cost'), t('report.col.share')],
        rows.map(([m, a]) => [esc(modelName(m)), num(a.s[0]), compact(TM.tokens(a)), a.s[10] === a.s[0] ? esc(t('cost.no_price')) : money(a.s[8]), pct(a.s[8], whole)]), 'lrrrr',
        (k) => ` class="clickable" data-set="model=${rows[k][0]}" title="${esc(t('report.click_filter'))}"`);
    return block('models', t('report.b.models'), t('report.b.models.sub'), body);
  }

  function bEffort() {
    const levels = EFFORT_ORDER.filter((e) => D.efforts.includes(e));
    const counts = levels.map((e) => { const a = R.byEffort.get(D.efforts.indexOf(e)); return a ? a.s[0] : 0; });
    const total = counts.reduce((a, v) => a + v, 0);
    const parts = levels.map((e, i) => ({ name: effortName(e), color: EFFORT_COLORS[e], value: counts[i] }));
    const srcs = D.effort_sources;
    const body = chart('effort', () => C.ring({ size: 190, parts, center: num(total), sub: t('report.k.records'), fmt: (v) => num(v), title: t('report.b.effort') })) +
      legend(parts.filter((p) => p.value > 0).map((p) => [p.name, p.color])) +
      table([t('report.col.effort'), t('report.k.records'), t('report.col.share')].concat(srcs.map((s) => t('effort_source.' + s))),
        levels.map((e, i) => {
          const es = R.effortSources.get(D.efforts.indexOf(e)) || [];
          return [esc(effortName(e)), num(counts[i]), pct(counts[i], total)].concat(srcs.map((_, k) => (es[k] ? num(es[k]) : '')));
        }), 'lrr' + 'r'.repeat(srcs.length)) +
      `<p class="note">${esc(t('report.effort.note'))}</p>`;
    return block('effort', t('report.b.effort'), t('report.b.effort.sub'), body);
  }

  function bCache() {
    const a = R.total, cost = a.s[8], plainCost = a.s[9], saved = plainCost - cost;
    const inputSide = a.s[1] + a.s[3] + a.s[4] + a.s[5];
    const body = `<div class="facts">
      <div class="fact"><b>${money(saved)}</b><span>${esc(t('report.cache.saved'))}</span></div>
      <div class="fact"><b>${pct(saved, plainCost)}</b><span>${esc(t('report.cache.saved_share'))}</span></div>
      <div class="fact"><b>${money(plainCost)}</b><span>${esc(t('report.cache.without'))}</span></div>
      <div class="fact"><b>${money(cost)}</b><span>${esc(t('report.cache.with'))}</span></div>
      <div class="fact"><b>${pct(a.s[5], inputSide)}</b><span>${esc(t('report.cache.read_share'))}</span></div></div>
      <p class="note">${esc(t('report.cache.note'))}</p>`;
    return block('cache', t('report.b.cache'), '', body);
  }

  function bMonths() {
    const rolled = TM.rollup(M, R, 'month');
    const keys = Array.from(rolled.keys()).sort();
    const subMonths = new Map(((DATA.subscription || {}).months || []).map((m) => [m.month, m]));
    const showLev = keys.some((k) => subMonths.get(k) && subMonths.get(k).leverage !== null);
    const body = keys.length ? table(
      [t('report.col.month'), t('report.k.tokens'), t('report.k.cost'), t('report.col.change'), t('report.k.compute'), t('report.k.presence'), t('report.k.sessions')].concat(showLev ? [t('report.sub.leverage')] : [], ['']),
      keys.map((k, i) => {
        const a = rolled.get(k), prev = i ? rolled.get(keys[i - 1]).s[8] : 0;
        const change = i && prev ? `${a.s[8] >= prev ? '+' : ''}${num((100 * (a.s[8] - prev)) / prev, 0)} %` : '–';
        const sm = subMonths.get(k);
        return [esc(periodText(k, 'month')), compact(TM.tokens(a)), money(a.s[8]), change, duration(a.active), duration(a.presence), num(a.sess ? a.sess.size : 0)]
          .concat(showLev ? [sm && sm.leverage !== null ? `${num(sm.leverage, 1)}×` : '–'] : [],
            [`<button type="button" class="btn small review-col" data-review="${esc(k)}" title="${esc(t('report.review.button_hint'))}">${esc(t('report.review.button'))}</button>`]);
      }), 'lrrrrrr' + (showLev ? 'r' : '') + 'l') + (showLev ? `<p class="note">${esc(t('report.months.leverage_note'))}</p>` : '')
      : `<p class="empty-msg">${esc(t('report.no_data'))}</p>`;
    return block('months', t('report.b.months'), t('report.b.months.sub'), body);
  }

  function bRecords() {
    if (!R.total.s[0]) return '';
    let longest = null, priciest = null, dayTok = null, dayCost = null;
    for (const [s, a] of R.bySession) {
      if (!longest || a.active > longest[1].active) longest = [s, a];
      if (!priciest || a.s[8] > priciest[1].s[8]) priciest = [s, a];
    }
    for (const [d, a] of R.byDay) {
      if (!dayTok || TM.tokens(a) > TM.tokens(dayTok[1])) dayTok = [d, a];
      if (!dayCost || a.s[8] > dayCost[1].s[8]) dayCost = [d, a];
    }
    const { best, bestEnd, current: streak } = streakOf(R, selectedDays());
    const fact = (value, label, hint) => `<div class="fact"><b>${value}</b><span>${esc(label)}${hint ? '<br>' + esc(hint) : ''}</span></div>`;
    const body = `<div class="facts">
      ${fact(duration(longest[1].active), t('report.rec.longest'), sessionName(longest[0]))}
      ${fact(money(priciest[1].s[8]), t('report.rec.priciest'), sessionName(priciest[0]))}
      ${fact(compact(TM.tokens(dayTok[1])), t('report.rec.day_tokens'), dateText(D.days[dayTok[0]][0]))}
      ${fact(money(dayCost[1].s[8]), t('report.rec.day_cost'), dateText(D.days[dayCost[0]][0]))}
      ${fact(t('report.rec.days', { n: num(best) }), t('report.rec.streak'), bestEnd ? t('report.rec.until', { d: dateText(bestEnd) }) : '')}
      ${fact(t('report.rec.days', { n: num(streak) }), t('report.rec.current'), '')}</div>`;
    return block('records', t('report.b.records'), t('report.b.records.sub'), body);
  }
  // longest run of days with records inside `days` (ISO list), its last day, and the run at the end
  function streakOf(Rx, days) {
    const active = new Set(Array.from(Rx.byDay.entries()).filter(([, a]) => a.s[0] > 0).map(([d]) => D.days[d][0]));
    let best = 0, bestEnd = null, run = 0;
    for (const iso of days) {
      if (active.has(iso)) { run += 1; if (run > best) { best = run; bestEnd = iso; } } else run = 0;
    }
    return { best, bestEnd, current: run, active: active.size };
  }

  // -- share card and monthly review (P5.4, P5.5): pictures drawn by share.js from the numbers below --------
  // own anonymous switch (default: config anonymous_share or the page switch), pseudonym from share_name
  const SH = { kind: 'card', month: '', anon: null, name: null, theme: 'dark', png: false, open: false };
  const MONTHS = Array.from(new Set(D.days.map((d) => d[2]))).sort().reverse();
  function bigNumber(v) {
    for (const [limit, key] of [[1e9, 'G'], [1e6, 'M'], [1e3, 'k']]) if (Math.abs(v) >= limit) return t('report.share.unit.' + key, { n: num(v / limit, 1) });
    return num(v);
  }
  function topEntry(map, value) {
    let best = null;
    for (const [k, a] of map) if (a.s[0] > 0 && (!best || value(a) > value(best[1]))) best = [k, a];
    return best;
  }
  function favoriteSlot(Rx) { // weekday and hour with the most compute time
    let best = 0, at = -1;
    for (let i = 0; i < 7 * 24; i++) if (Rx.heat[i * 3 + 2] > best) { best = Rx.heat[i * 3 + 2]; at = i; }
    let night = 0, all = 0;
    for (let i = 0; i < 7 * 24; i++) { const v = Rx.heat[i * 3 + 2]; all += v; if (i % 24 >= 22 || i % 24 < 6) night += v; }
    return at < 0 ? null : { wd: Math.floor(at / 24), h: at % 24, night, all };
  }
  // filters other than the period, as short words for the picture (names follow the share switch)
  function filterWords() {
    const out = [];
    if (S.cat) out.push(t('category.' + S.cat));
    if (S.proj.startsWith('p:')) out.push(projectName(+S.proj.slice(2)));
    else if (S.proj.startsWith('l:')) out.push(tagName(S.proj.slice(2)));
    if (S.model !== '') out.push(modelName(+S.model));
    if (S.effort) out.push(effortName(S.effort));
    return out;
  }
  // "claude-sonnet-4-5-20250929" -> "Sonnet 4.5" (pictures only; tables keep the exact ID)
  function prettyModel(i) {
    const parts = modelName(i).split('-').filter((p) => !/^\d{8}$/.test(p));
    if (!parts.length || !/^[a-z]+$/.test(parts[0])) return modelName(i);
    const nums = [], rest = [];
    for (const p of parts.slice(1)) (/^\d+$/.test(p) && !rest.length ? nums : rest).push(p);
    return [parts[0][0].toUpperCase() + parts[0].slice(1), nums.join('.')].concat(rest).filter(Boolean).join(' ');
  }
  function share(v, total) { return v > 0 && v / total < 0.005 ? t('report.share.below_one') : pct(v, total, 0); }
  function modelMix(Rx) {
    const rows = Array.from(Rx.byModel.entries()).map(([m, a]) => [m, TM.tokens(a)]).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]);
    const total = rows.reduce((s, r) => s + r[1], 0) || 1;
    const parts = rows.slice(0, 4).map(([m, v]) => ({ name: prettyModel(m), share: v / total, text: share(v, total) }));
    const rest = rows.slice(4).reduce((s, r) => s + r[1], 0);
    if (rest > 0) parts.push({ name: t('report.other'), share: rest / total, text: share(rest, total) });
    return parts;
  }
  function common(a) {
    const estimated = a && a.s[TM.I.est] > 0
      ? ' · ' + t('report.share.estimated', { share: pct(a.s[TM.I.esttok], TM.tokens(a) || 1, 0) }) : '';
    return { theme: SH.theme, name: SH.anon ? '' : (SH.name || '').trim().slice(0, 40), footer: t('report.share.made_with', { name: 'Tokenometer' }),
      note: t('report.share.note') + estimated };
  }
  function cardSpec() {
    const a = R.total, days = selectedDays(), tot = TM.tokens(a) || 1;
    const from = S.since || firstDay, to = S.until || lastDay;
    const tp = topEntry(R.byProject, TM.tokens), tm = topEntry(R.byModel, (x) => x.s[8]);
    const active = Array.from(R.byDay.values()).filter((x) => x.s[0] > 0).length;
    const period = [from ? `${dateText(from)} – ${dateText(to)}` : t('report.no_data'), t('report.share.active_days', { n: num(active) })]
      .concat(S.sess !== '' ? [sessionName(+S.sess)] : [], filterWords()).join(' · ');
    return Object.assign(common(a), {
      title: t('report.share.title'), period,
      hero: { value: est(a) + bigNumber(TM.tokens(a)), label: t('report.share.tokens') },
      stats: [
        { value: money(a.s[8], 0), label: t('report.share.cost') },
        { value: duration(a.active), label: t('report.k.compute') },
        { value: duration(a.presence), label: t('report.k.presence') },
        { value: num(a.sess ? a.sess.size : 0), label: t('report.k.sessions') },
        { value: tm ? prettyModel(tm[0]) : '–', label: t('report.share.top_model', { share: tm ? pct(tm[1].s[8], a.s[8], 0) : '-' }) },
        { value: tp ? projectName(tp[0]) : '–', label: t('report.share.top_project', { share: tp ? pct(TM.tokens(tp[1]), tot, 0) : '-' }) },
      ],
      bars: days.map((iso) => { const i = dayIndex.get(iso), x = i === undefined ? null : R.byDay.get(i); return x ? TM.tokens(x) : 0; }),
      barsLabel: t('report.share.bars'),
      raw: { tokens: TM.tokens(a), cost_usd: a.s[8], active_seconds: a.active, presence_seconds: a.presence, sessions: a.sess ? a.sess.size : 0, active_days: active },
    });
  }
  function monthBounds(m) {
    const end = new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7), 0));
    return [m + '-01', end.toISOString().slice(0, 10)];
  }
  function prevMonth(m) { const d = new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 2, 1)); return d.toISOString().slice(0, 7); }
  function monthName(m) {
    return new Intl.DateTimeFormat(loc(), { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 1, 1)));
  }
  function reviewSpec(month) {
    const [a, b] = monthBounds(month), days = dayRange(a, b);
    // a running month is compared with the same days of the month before (1st to today's day number)
    const running = genDay >= a && genDay <= b, upto = running ? genDay : b, elapsed = dayRange(a, upto).length;
    const Rm = TM.select(M, Object.assign(filter(false), { since: a, until: upto }));
    const pm = prevMonth(month), [pa, pbFull] = monthBounds(pm);
    const pb = running ? (addDays(pa, elapsed - 1) < pbFull ? addDays(pa, elapsed - 1) : pbFull) : pbFull;
    const Rp = TM.select(M, Object.assign(filter(false), { since: pa, until: pb }));
    const x = Rm.total, tok = TM.tokens(x), ptok = TM.tokens(Rp.total);
    const st = streakOf(Rm, days), wdl = weekdays('long');
    const tp = topEntry(Rm.byProject, TM.tokens), td = topEntry(Rm.byDay, TM.tokens);
    let longest = null;
    for (const [s, v] of Rm.bySession) if (!longest || v.active > longest[1].active) longest = [s, v];
    const slot = favoriteSlot(Rm);
    const highlights = [
      { label: t('report.review.top_project'), value: tp ? projectName(tp[0]) : '–',
        hint: tp ? t('report.review.project_hint', { share: pct(TM.tokens(tp[1]), tok || 1, 0), time: duration(tp[1].active) }) : '' },
      { label: t('report.review.top_day'), value: td ? `${wdl[D.days[td[0]][3]]}, ${dateText(D.days[td[0]][0])}` : '–',
        hint: td ? t('report.review.day_hint', { tokens: bigNumber(TM.tokens(td[1])), cost: money(td[1].s[8], 0) }) : '' },
      { label: t('report.rec.longest'), value: longest ? duration(longest[1].active) : '–', hint: longest ? sessionName(longest[0]) : '' },
      { label: t('report.review.slot'), value: slot ? t('report.review.slot_value', { day: wdl[slot.wd], from: slot.h, to: slot.h + 1 }) : '–',
        hint: slot ? t('report.review.night', { share: pct(slot.night, slot.all, 0) }) : '' },
      { label: t('report.rec.streak'), value: t('report.rec.days', { n: num(st.best) }), hint: st.bestEnd ? t('report.rec.until', { d: dateText(st.bestEnd) }) : '' },
    ];
    // subscription leverage is for the whole account: only without filters, otherwise the cache saving
    const sm = ((DATA.subscription || {}).months || []).find((m) => m.month === month);
    const unfiltered = !S.cat && !S.proj && S.model === '' && !S.effort;
    if (unfiltered && sm && sm.leverage !== null && sm.leverage !== undefined) {
      highlights.push({ label: t('report.sub.leverage'), value: `${num(sm.leverage, 1)}×`, hint: t('report.review.leverage_hint', { price: money(DATA.subscription.monthly_price_usd, 0) }) });
    } else {
      highlights.push({ label: t('report.b.cache'), value: money(x.s[9] - x.s[8], 0), hint: t('report.review.cache_hint', { share: pct(x.s[9] - x.s[8], x.s[9], 0) }) });
    }
    const values = days.map((iso) => { const i = dayIndex.get(iso), v = i === undefined ? null : Rm.byDay.get(i); return v ? TM.tokens(v) : 0; });
    const first = new Date(a + 'T00:00:00Z'), offset = (first.getUTCDay() + (WEEK_ORDER[0] === 6 ? 0 : 6)) % 7;
    return Object.assign(common(x), {
      kicker: [t('report.review.kicker')].concat(running ? [t('report.review.running', { d: dateText(upto) })] : [], filterWords()).join(' · '),
      title: monthName(month),
      hero: { value: est(x) + bigNumber(tok), label: t('report.share.tokens'),
        delta: ptok > 0 ? `${tok >= ptok ? '+' : '−'}${num(Math.abs((100 * (tok - ptok)) / ptok), 0)} %` : '', deltaGood: null,
        deltaLabel: running ? t('report.review.vs_days', { from: dateShort(pa), to: dateShort(pb) }) : t('report.review.vs', { month: monthName(pm) }) },
      stats: [
        { value: money(x.s[8], 0), label: t('report.share.cost') },
        { value: duration(x.active), label: t('report.k.compute') },
        { value: num(x.sess ? x.sess.size : 0), label: t('report.k.sessions') },
        { value: `${num(st.active)} / ${num(elapsed)}`, label: t('report.review.active_days') },
      ],
      highlights,
      calendar: { title: t('report.review.calendar'), weekdays: WEEK_ORDER.map((i) => weekdays('short')[i].slice(0, 2)), offset, values,
        days: days.map((iso) => String(+iso.slice(8))), less: t('report.review.less'), more: t('report.review.more') },
      mix: { title: t('report.review.mix'), parts: modelMix(Rm) },
      raw: { month, running, until: upto, previous_until: pb, tokens: tok, cost_usd: x.s[8], active_seconds: x.active, sessions: x.sess ? x.sess.size : 0, active_days: st.active, previous_tokens: ptok },
    });
  }
  // draw with the share switch applied to all names; returns {spec, picture}
  function drawShare(canvas) {
    const keep = S.anon;
    S.anon = SH.anon;
    try {
      const spec = SH.kind === 'review' ? reviewSpec(SH.month) : cardSpec();
      const pic = SH.kind === 'review' ? window.TokenShare.drawReview(canvas, spec) : window.TokenShare.drawCard(canvas, spec);
      return { spec, pic };
    } finally { S.anon = keep; }
  }
  function defaultMonth() {
    // the last finished month if it has records, else the newest month
    const prev = prevMonth(genDay.slice(0, 7));
    return MONTHS.includes(prev) ? prev : MONTHS[0] || genDay.slice(0, 7);
  }
  function shareInit() {
    if (SH.anon === null) SH.anon = S.anon || META.anonymous_share !== false;
    if (SH.name === null) SH.name = META.share_name || '';
    if (!SH.month || !MONTHS.includes(SH.month)) SH.month = defaultMonth();
  }
  function renderShare() {
    shareInit();
    const set = (id, key) => { $(id).textContent = t(key); };
    set('share-h', 'report.share.dialog'); set('sh-close', 'report.share.close'); set('sh-kind-l', 'report.share.kind');
    set('sh-month-l', 'report.share.month'); set('sh-theme-l', 'report.share.theme'); set('sh-name-l', 'report.share.name');
    set('sh-anon-l', 'report.anon.toggle'); set('sh-save', 'report.share.save'); set('sh-copy', 'report.share.copy');
    $('sh-kind').innerHTML = options([['card', t('report.share.kind.card')], ['review', t('report.share.kind.review')]], SH.kind);
    $('sh-month').innerHTML = options(MONTHS.map((m) => [m, monthName(m)]), SH.month);
    $('sh-theme').innerHTML = options([['dark', t('report.share.theme.dark')], ['light', t('report.share.theme.light')]], SH.theme);
    $('sh-month-box').hidden = SH.kind !== 'review';
    $('sh-name-box').hidden = SH.anon;
    $('sh-name').value = SH.name; $('sh-name').placeholder = t('report.share.name_hint');
    $('sh-anon').checked = SH.anon;
    $('sh-note').textContent = t(SH.anon ? 'report.share.privacy_anon' : 'report.share.privacy_named');
    const { pic } = drawShare($('sh-canvas'));
    $('sh-canvas').setAttribute('role', 'img');
    $('sh-canvas').setAttribute('aria-label', pic.texts.join(' · '));
    $('sh-canvas').style.aspectRatio = `${pic.width} / ${pic.height}`;
  }
  function shareFile() {
    return SH.kind === 'review' ? `tokenometer-review-${SH.month}.png` : `tokenometer-card-${genDay}.png`;
  }
  function openShare(kind, month) {
    if (kind) SH.kind = kind;
    if (month) SH.month = month;
    renderShare();
    const dlg = $('share-dlg');
    $('sh-status').textContent = '';
    if (!dlg.open) { if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', ''); }
  }
  function closeShare() { const dlg = $('share-dlg'); if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
  // headless export (CLI export --format png): the picture as data URL plus every drawn text
  function sharePng() {
    shareInit();
    const canvas = document.createElement('canvas');
    const { spec, pic } = drawShare(canvas);
    $('sharepng').textContent = JSON.stringify({ kind: SH.kind, month: SH.kind === 'review' ? SH.month : null, anonymous: SH.anon,
      width: canvas.width, height: canvas.height, texts: pic.texts, raw: spec.raw, png: canvas.toDataURL('image/png') });
  }

  function renderBlocks() {
    charts.clear();
    let html = bTiles();
    if (!R.total.s[0]) html += block('empty', t('report.no_data'), t('report.no_data.sub'), '', 'full');
    // full-width blocks between pairs of half-width blocks, so two columns have no holes
    else html += bAmpel() + bCache() + bHistory() + bParallel() + bRecords() + bHeat() + bProjects() + bWeekday() + bSessions() + bDays() + bModels() + bEffort() + bMonths();
    $('blocks').innerHTML = html;
    drawCharts();
  }
  function drawCharts() {
    document.querySelectorAll('.chart[data-chart]').forEach((el) => {
      const fn = charts.get(el.dataset.chart);
      if (fn) el.innerHTML = fn(Math.floor(el.clientWidth || 600));
    });
  }

  function renderFooter() {
    const p = META.prices, tot = R.total;
    const lines = [
      t('report.foot.estimated', { source: t('prices.source.' + p.source), as_of: p.as_of || '-' }),
      t('report.foot.subscription'),
    ];
    // estimated: the chat export (category chat) and, outside chat, Claude Code compactions (Frage 30)
    const chat = R.byCategory[2], chatTok = chat.s[TM.I.esttok], compTok = tot.s[TM.I.esttok] - chatTok;
    if (chat.s[TM.I.est]) {
      lines.push(t('report.foot.chat_estimated', { tokens: num(chatTok), share: pct(chatTok, TM.tokens(tot)),
        factor: num(META.chat_chars_per_token, 1), minutes: num(META.chat_idle_minutes) }));
    }
    if (tot.s[TM.I.est] - chat.s[TM.I.est] > 0) {
      lines.push(t('report.foot.compaction_estimated', { tokens: num(compTok), share: pct(compTok, TM.tokens(tot)),
        records: num(tot.s[TM.I.est] - chat.s[TM.I.est]), output: num(META.compaction_output_tokens || 5000) }));
    }
    if (tot.s[10]) lines.push(t('report.foot.no_price', { n: num(tot.s[10]), share: pct(tot.s[10], tot.s[0]) }));
    lines.push(t('report.foot.time', { user: num(META.timing.idle_user_minutes), work: num(META.timing.idle_work_minutes), tz: META.timezone }));
    if (META.hidden_records) lines.push(t('report.foot.hidden', { n: num(META.hidden_records) }));
    lines.push(t('report.foot.privacy'));
    lines.push(t('report.foot.generated', { when: dateTime(META.generated_at), version: META.version }));
    $('foot').innerHTML = lines.map((l) => `<p>${esc(l)}</p>`).join('');
  }

  function render() {
    const t0 = performance.now();
    R = TM.select(M, filter());
    rankProjects();
    renderStatic();
    renderFilters();
    renderBlocks();
    renderFooter();
    writeHash();
    const ms = performance.now() - t0;
    if (timings.first_render_ms === null) timings.first_render_ms = ms; else timings.renders.push(ms);
    return ms;
  }

  // -- events ---------------------------------------------------------------------------------------
  function setState(text) {
    for (const part of text.split('&')) {
      const [k, v] = part.split('=');
      if (k === 'since' || k === 'until' || k in DEFAULTS) S[k] = v === undefined ? '' : v;
    }
  }
  function wire() {
    const on = (id, ev, fn) => $(id).addEventListener(ev, fn);
    on('f-since', 'change', (e) => { S.since = e.target.value; render(); });
    on('f-until', 'change', (e) => { S.until = e.target.value; render(); });
    on('f-category', 'change', (e) => { S.cat = e.target.value; render(); });
    on('f-project', 'change', (e) => { S.proj = e.target.value; S.sess = ''; render(); });
    on('f-session', 'change', (e) => { S.sess = e.target.value; render(); });
    on('f-model', 'change', (e) => { S.model = e.target.value; render(); });
    on('f-effort', 'change', (e) => { S.effort = e.target.value; render(); });
    on('reset-btn', 'click', () => { Object.assign(S, { since: '', until: '', cat: '', proj: '', sess: '', model: '', effort: '' }); render(); });
    on('quick', 'click', (e) => { const b = e.target.closest('[data-range]'); if (!b) return; const [a, z] = b.dataset.range.split('|'); S.since = a; S.until = z; render(); });
    on('lang-select', 'change', (e) => { S.lang = e.target.value; render(); if ($('share-dlg').open) renderShare(); });
    on('anon-toggle', 'change', (e) => { S.anon = e.target.checked; render(); });
    on('theme-btn', 'click', () => {
      const cur = hashTheme || themeChoice;
      themeChoice = { auto: 'light', light: 'dark', dark: 'auto' }[cur] || 'auto';
      hashTheme = null;
      try { localStorage.setItem(STORE + 'theme', themeChoice); } catch (e) { /* not remembered */ }
      applyTheme(); renderStatic(); writeHash();
    });
    on('print-btn', 'click', () => window.print());
    on('share-btn', 'click', () => openShare());
    on('sh-close', 'click', closeShare);
    on('sh-kind', 'change', (e) => { SH.kind = e.target.value; renderShare(); });
    on('sh-month', 'change', (e) => { SH.month = e.target.value; renderShare(); });
    on('sh-theme', 'change', (e) => { SH.theme = e.target.value; renderShare(); });
    on('sh-anon', 'change', (e) => { SH.anon = e.target.checked; renderShare(); });
    on('sh-name', 'input', (e) => { SH.name = e.target.value; renderShare(); });
    on('sh-save', 'click', () => {
      $('sh-canvas').toBlob((blob) => {
        if (!blob) { $('sh-status').textContent = t('report.share.failed'); return; }
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = shareFile();
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        $('sh-status').textContent = t('report.share.saved', { file: shareFile() });
      }, 'image/png');
    });
    on('sh-copy', 'click', () => {
      $('sh-canvas').toBlob((blob) => {
        const done = (ok) => { $('sh-status').textContent = t(ok ? 'report.share.copied' : 'report.share.copy_failed'); };
        try {
          if (!blob || !navigator.clipboard || typeof ClipboardItem === 'undefined') { done(false); return; }
          navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]).then(() => done(true), () => done(false));
        } catch (err) { done(false); }
      }, 'image/png');
    });
    on('json-btn', 'click', () => {
      const blob = new Blob([$('tokenometer-data').textContent], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = 'tokenometer-data.json';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    on('blocks', 'click', (e) => {
      const el = e.target.closest('[data-set],[data-opt],[data-all],[data-review]');
      if (!el) return;
      if (el.dataset.review) { openShare('review', el.dataset.review); return; }
      if (el.dataset.set !== undefined) setState(el.dataset.set);
      else if (el.dataset.opt) setState(el.dataset.opt);
      else S.all[el.dataset.all] = !S.all[el.dataset.all];
      render();
    });
    window.addEventListener('hashchange', () => { readHash(); applyTheme(); render(); });
    // hover layer: one tooltip for every mark with data-tip
    const tip = $('tip');
    document.addEventListener('pointermove', (e) => {
      const el = e.target.closest && e.target.closest('[data-tip]');
      if (!el) { tip.hidden = true; return; }
      tip.textContent = el.getAttribute('data-tip');
      tip.hidden = false;
      const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8), y = Math.min(e.clientY + 14, window.innerHeight - tip.offsetHeight - 8);
      tip.style.left = `${Math.max(4, x)}px`; tip.style.top = `${Math.max(4, y)}px`;
    });
    document.addEventListener('pointerleave', () => { tip.hidden = true; });
    let lastWidth = 0;
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => {
      const w = $('blocks').clientWidth;
      if (Math.abs(w - lastWidth) < 2) return;
      lastWidth = w;
      requestAnimationFrame(drawCharts);
    }).observe($('blocks'));
  }

  // -- self-test (headless browser, A4.3/A4.4): results go to <pre id="selftest"> ---------------------
  const DIVIDER = { variable: '--filter-w', storageKey: STORE + 'filter-width', standard: 290, min: 200, restMin: 360 };
  function runSelftest(div) {
    const out = { ok: true, load_ms: Math.round(performance.now()), first_render_ms: Math.round(timings.first_render_ms), errors: errors.slice() };
    const fd = [['cat', 'code'], ['gran', 'week'], ['metric', 'cost'], ['since', firstDay ? addDays(lastDay, -6) : '']];
    out.filter_ms = fd.map(([k, v]) => { const old = S[k]; S[k] = v; const ms = render(); S[k] = old; render(); return Math.round(ms); });
    out.max_filter_ms = Math.max(...out.filter_ms);
    const de = document.documentElement;
    out.viewport = window.innerWidth;
    // body clips sideways overflow, so also look for elements that stick out (tables scroll in their own box)
    const sticking = Array.from(document.querySelectorAll('body *')).filter((el) => {
      if (el.closest('.tablebox') || el.closest('#tip') || el.closest('#selftest')) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.right > de.clientWidth + 1;
    });
    out.sticking_out = sticking.slice(0, 5).map((el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : ''));
    out.horizontal_scroll = de.scrollWidth > de.clientWidth + 1 || sticking.length > 0;
    const h = $('divider');
    out.divider_visible = getComputedStyle(h).display !== 'none';
    if (out.divider_visible) {
      const d = window.TokenDivider.selftest(div, Object.assign({ handle: h, first: $('side'), second: $('main') }, DIVIDER));
      out.divider = d;
      if (Object.values(d).some((v) => v !== true)) out.ok = false;
    }
    try {
      const keep = [SH.kind, SH.month];
      openShare('card');
      const box = $('share-dlg').getBoundingClientRect();
      out.share_card = $('sh-canvas').width + 'x' + $('sh-canvas').height;
      openShare('review', MONTHS[0]);
      out.share_review = $('sh-canvas').width + 'x' + $('sh-canvas').height;
      out.share_fits = box.width > 0 && box.right <= de.clientWidth + 1 && box.left >= -1;
      closeShare();
      SH.kind = keep[0]; SH.month = keep[1];
      if (!out.share_fits) out.ok = false;
    } catch (err) { errors.push('share: ' + err); }
    out.footer = Array.from($('foot').querySelectorAll('p')).map((p) => p.textContent);  // notes as shown
    out.errors = errors.slice();
    if (out.errors.length || out.horizontal_scroll) out.ok = false;
    $('selftest').textContent = JSON.stringify(out);
  }

  const errors = [];
  window.addEventListener('error', (e) => errors.push(String(e.message || e)));
  function start() {
    try {
      readHash();
      try { const p = new URLSearchParams(location.hash.slice(1)); if (p.get('selftest') === '1') localStorage.setItem(DIVIDER.storageKey, '333'); } catch (e) { /* no storage */ }
      applyTheme();
      const div = window.TokenDivider(Object.assign({ grid: $('layout'), handle: $('divider') }, DIVIDER));
      wire();
      render();
      if (SH.png) sharePng();
      else if (SH.open) openShare();
      if (selftest) runSelftest(div);
    } catch (err) {
      errors.push(String(err && err.stack || err));
      const box = $('error');
      box.hidden = false;
      box.textContent = 'Tokenometer: ' + String(err && err.message || err);
      if (selftest) $('selftest').textContent = JSON.stringify({ ok: false, errors });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
