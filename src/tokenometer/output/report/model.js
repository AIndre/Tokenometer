/* Tokenometer report - the numbers (no DOM). Python twin: analysis/aggregate.py select().
   Filters act on facts; time comes from the pieces of the sessions that have a matching fact,
   inside the date range - the same rule as the command line (A4.2). */
(function (root) {
  'use strict';
  const SUMS = ['records', 'input', 'output', 'cache_write_5m', 'cache_write_1h', 'cache_read', 'thinking',
    'web_search', 'cost_usd', 'cost_no_cache_usd', 'no_price_records', 'estimated_records', 'estimated_tokens'];
  const N = SUMS.length;
  const I = { records: 0, input: 1, output: 2, cw5: 3, cw1: 4, cr: 5, thinking: 6, web: 7, cost: 8, nocache: 9, noprice: 10,
    est: 11, esttok: 12 };
  const KEYS = 8; // day, hour, session, project, category, model, effort, effort_source

  function acc() { return { s: new Float64Array(N), sess: null, active: 0, presence: 0 }; }
  function tokens(a) { const s = a.s; return s[1] + s[2] + s[3] + s[4] + s[5]; }
  function add(a, f, withSessions) {
    const s = a.s;
    for (let i = 0; i < N; i++) s[i] += f[KEYS + i];
    if (withSessions) (a.sess || (a.sess = new Set())).add(f[2]);
  }
  function getAcc(map, key) {
    let a = map.get(key);
    if (!a) { a = acc(); map.set(key, a); }
    return a;
  }

  function prepare(data) {
    const want = ['day', 'hour', 'session', 'project', 'category', 'model', 'effort', 'effort_source'].concat(SUMS);
    want.forEach((name, i) => { if (data.fact_fields[i] !== name) throw new Error('fact field ' + i + ' != ' + name); });
    const days = data.dims.days;
    // global model ranking by tokens: colors follow the model, never the current rank
    const modelTokens = new Float64Array(data.dims.models.length);
    for (const f of data.facts) modelTokens[f[5]] += f[9] + f[10] + f[11] + f[12] + f[13];
    const modelRank = Array.from(modelTokens.keys()).sort((a, b) => modelTokens[b] - modelTokens[a]);
    return { data, dims: data.dims, days, modelRank };
  }

  /* f: {since, until: 'YYYY-MM-DD'|null, category: name|null, projects/sessions/models: Set of indices|null,
         effort: name|null} */
  function select(m, f) {
    const d = m.dims, days = d.days, nDays = days.length;
    const dayOk = new Uint8Array(nDays);
    for (let i = 0; i < nDays; i++) dayOk[i] = (!f.since || days[i][0] >= f.since) && (!f.until || days[i][0] <= f.until) ? 1 : 0;
    const cat = f.category ? d.categories.indexOf(f.category) : -1;
    const eff = f.effort ? d.efforts.indexOf(f.effort) : -1;
    const nothing = (f.category && cat < 0) || (f.effort && eff < 0);
    const P = f.projects, S = f.sessions, M = f.models;

    const R = {
      total: acc(), byDay: new Map(), byCategory: [acc(), acc(), acc()], byModel: new Map(), byEffort: new Map(),
      effortSources: new Map(), bySource: new Map(), byProject: new Map(), bySession: new Map(),
      dayCategory: new Map(), dayModel: new Map(), heat: new Float64Array(7 * 24 * 3), projectDay: new Map(),
      sessionDays: new Map(), dayOk, chosen: 0,
    };
    R.total.sess = new Set();
    const chosen = new Uint8Array(d.sessions.length);
    if (!nothing) {
      for (const fa of m.data.facts) {
        const day = fa[0];
        if (!dayOk[day]) continue;
        if (cat >= 0 && fa[4] !== cat) continue;
        if (eff >= 0 && fa[6] !== eff) continue;
        if (P && !P.has(fa[3])) continue;
        if (S && !S.has(fa[2])) continue;
        if (M && !M.has(fa[5])) continue;
        chosen[fa[2]] = 1;
        add(R.total, fa, true);
        add(getAcc(R.byDay, day), fa, true);
        add(R.byCategory[fa[4]], fa, true);
        add(getAcc(R.byModel, fa[5]), fa, true);
        add(getAcc(R.byEffort, fa[6]), fa, true);
        add(getAcc(R.bySource, fa[7]), fa, false);
        let es = R.effortSources.get(fa[6]);
        if (!es) { es = new Float64Array(d.effort_sources.length); R.effortSources.set(fa[6], es); }
        es[fa[7]] += fa[KEYS];
        add(getAcc(R.byProject, fa[3]), fa, true);
        add(getAcc(R.bySession, fa[2]), fa, false);
        let sd = R.sessionDays.get(fa[2]);
        if (!sd) R.sessionDays.set(fa[2], [day, day]); else { if (day < sd[0]) sd[0] = day; if (day > sd[1]) sd[1] = day; }
        const tok = fa[9] + fa[10] + fa[11] + fa[12] + fa[13], cost = fa[KEYS + I.cost];
        let dc = R.dayCategory.get(day);
        if (!dc) { dc = new Float64Array(6); R.dayCategory.set(day, dc); }
        dc[fa[4] * 2] += tok; dc[fa[4] * 2 + 1] += cost;
        let dm = R.dayModel.get(day);
        if (!dm) { dm = new Map(); R.dayModel.set(day, dm); }
        const mv = dm.get(fa[5]);
        if (mv) { mv[0] += tok; mv[1] += cost; } else dm.set(fa[5], [tok, cost]);
        const h = (days[day][3] * 24 + fa[1]) * 3;
        R.heat[h] += tok; R.heat[h + 1] += cost;
        let pd = R.projectDay.get(fa[3]);
        if (!pd) { pd = new Map(); R.projectDay.set(fa[3], pd); }
        pd.set(day, (pd.get(day) || 0) + tok);
      }
    }
    // time: pieces are sorted by (day, start), so every union is one linear pass
    const unions = new Map(); // key -> [day, start, end, target acc or null, dayAcc?]
    function unite(key, day, a, b, target, perDay) {
      let u = unions.get(key);
      if (u && u[0] === day && a <= u[2]) { if (b > u[2]) u[2] = b; return; }
      if (u) flush(u); else { u = [0, 0, 0, null, false]; unions.set(key, u); }
      u[0] = day; u[1] = a; u[2] = b; u[3] = target; u[4] = perDay;
    }
    function flush(u) {
      const sec = (u[2] - u[1]) / 1000;
      if (u[4]) { getAcc(R.byDay, u[0]).presence += sec; R.total.presence += sec; } else u[3].presence += sec;
    }
    for (const p of m.data.time) {
      const day = p[0], s = p[2];
      if (!dayOk[day] || !chosen[s]) continue;
      const sec = (p[4] - p[3]) / 1000;
      const sess = d.sessions[s];
      R.total.active += sec;
      getAcc(R.byDay, day).active += sec;
      getAcc(R.bySession, s).active += sec;
      const pa = getAcc(R.byProject, sess[0]); pa.active += sec;
      const ca = R.byCategory[sess[1]]; ca.active += sec;
      R.heat[(days[day][3] * 24 + p[1]) * 3 + 2] += sec;
      unite('t', day, p[3], p[4], null, true);
      unite('p' + sess[0], day, p[3], p[4], pa, false);
      unite('c' + sess[1], day, p[3], p[4], ca, false);
    }
    for (const u of unions.values()) flush(u);
    for (let i = 0; i < chosen.length; i++) R.chosen += chosen[i];
    return R;
  }

  /* day accumulators -> week or month accumulators (sessions united, times added) */
  function rollup(m, R, by) {
    if (by === 'day') return new Map(Array.from(R.byDay.entries()).map(([k, v]) => [m.days[k][0], v]));
    const col = by === 'week' ? 1 : 2;
    const out = new Map();
    const keys = Array.from(R.byDay.keys()).sort((a, b) => a - b);
    for (const day of keys) {
      const v = R.byDay.get(day), key = m.days[day][col];
      const a = getAcc(out, key);
      for (let i = 0; i < N; i++) a.s[i] += v.s[i];
      if (v.sess) { a.sess = a.sess || new Set(); v.sess.forEach((x) => a.sess.add(x)); }
      a.active += v.active; a.presence += v.presence;
    }
    return out;
  }

  /* plain numbers like Analyzer.summarize rows (used by the A4.2 test under Node) */
  function plain(a) {
    const o = {};
    SUMS.forEach((name, i) => { o[name] = a.s[i]; });
    o.total_tokens = tokens(a);
    o.sessions = a.sess ? a.sess.size : 0;
    o.active_seconds = a.active;
    o.presence_seconds = a.presence;
    return o;
  }
  function summary(m, f, by) {
    const R = select(m, f);
    const rows = {};
    // like the CLI: a period is a row only if it has records; time of other days still counts in the total
    for (const [k, v] of rollup(m, R, by || 'day')) if (v.s[0] > 0) rows[k] = plain(v);
    return { total: plain(R.total), rows };
  }

  const api = { SUMS, I, prepare, select, rollup, summary, plain, tokens, acc };
  root.TokenModel = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
