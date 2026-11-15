/* Tokenometer report - share card and monthly review as canvas pictures (P5.4, P5.5).
   No DOM besides the canvas it is given and no data access: the page passes a "spec" with ready texts and
   plain numbers. Every text that ends up in the picture is collected in `texts`, so the anonymous mode can be
   checked by a text search over what was drawn (A5.3) - the pixels themselves cannot be searched. */
(function (root) {
  'use strict';
  const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  const THEMES = {
    dark: { bg: '#121212', bg2: '#1c1c1b', panel: '#232321', ink: '#f0efec', ink2: '#c3c2b7', muted: '#a3a197',
      line: '#383835', accent: '#3987e5', accent2: '#d95926', good: '#199e70', bad: '#e66767',
      seq: ['#232321', '#0d366b', '#184f95', '#256abf', '#2a78d6', '#5598e7', '#86b6ef'],
      mix: ['#3987e5', '#d95926', '#199e70', '#c98500', '#9085e9', '#898781'] },
    light: { bg: '#f9f9f7', bg2: '#f2f1ed', panel: '#ffffff', ink: '#0b0b0b', ink2: '#52514e', muted: '#6f6d68',
      line: '#e1e0d9', accent: '#2a78d6', accent2: '#eb6834', good: '#0f8a5f', bad: '#d03b3b',
      seq: ['#f0efec', '#cde2fb', '#9ec5f4', '#6da7ec', '#3987e5', '#256abf', '#184f95'],
      mix: ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#6250d6', '#898781'] },
  };
  const SIZES = { card: [1200, 630], review: [1080, 1350] };

  function painter(canvas, kind, theme, scale) {
    const [w, h] = SIZES[kind];
    scale = scale || 2;
    canvas.width = w * scale; canvas.height = h * scale;
    const g = canvas.getContext('2d');
    g.setTransform(scale, 0, 0, scale, 0, 0);
    g.textBaseline = 'alphabetic';
    const P = { g, w, h, c: THEMES[theme] || THEMES.dark, texts: [] };
    P.font = (size, weight) => { g.font = `${weight || 400} ${size}px ${FONT}`; };
    // text with optional max width: the font shrinks until it fits (never cut, never spills)
    P.text = (s, x, y, o) => {
      s = String(s === null || s === undefined ? '' : s);
      if (!s) return 0;
      o = o || {};
      let size = o.size || 20;
      P.font(size, o.weight);
      if (o.max) while (size > 9 && g.measureText(s).width > o.max) { size -= 1; P.font(size, o.weight); }
      g.fillStyle = o.color || P.c.ink;
      g.textAlign = o.align || 'left';
      g.fillText(s, x, y);
      P.texts.push(s);
      return g.measureText(s).width;
    };
    P.round = (x, y, rw, rh, r, fill) => {
      g.beginPath();
      g.moveTo(x + r, y); g.arcTo(x + rw, y, x + rw, y + rh, r); g.arcTo(x + rw, y + rh, x, y + rh, r);
      g.arcTo(x, y + rh, x, y, r); g.arcTo(x, y, x + rw, y, r); g.closePath();
      g.fillStyle = fill; g.fill();
    };
    P.background = () => {
      g.fillStyle = P.c.bg; g.fillRect(0, 0, w, h);
      g.fillStyle = P.c.accent; g.fillRect(0, 0, w, 8);
    };
    P.logo = (x, y, r) => { // the report's "◔" drawn as a quarter-filled ring (no font dependency)
      g.beginPath(); g.arc(x, y, r, 0, 2 * Math.PI); g.lineWidth = r * 0.28; g.strokeStyle = P.c.accent; g.stroke();
      g.beginPath(); g.moveTo(x, y); g.arc(x, y, r, -Math.PI / 2, 0); g.closePath(); g.fillStyle = P.c.accent; g.fill();
    };
    return P;
  }

  function footer(P, spec) {
    const y = P.h - 34;
    P.g.fillStyle = P.c.line; P.g.fillRect(48, y - 30, P.w - 96, 1);
    P.logo(60, y - 7, 9);
    P.text(spec.footer, 78, y, { size: 18, weight: 600, color: P.c.ink2, max: P.w / 2 - 60 });
    P.text(spec.note, P.w - 48, y, { size: 16, color: P.c.muted, align: 'right', max: P.w / 2 - 70 });
  }

  function stat(P, x, y, w, item) {
    P.round(x, y, w, 96, 14, P.c.panel);
    P.text(item.value, x + 18, y + 48, { size: 32, weight: 700, max: w - 36 });
    P.text(item.label, x + 18, y + 78, { size: 16, color: P.c.muted, max: w - 36 });
  }

  function bars(P, x, y, w, h, values, color) {
    const n = values.length;
    if (!n) return;
    const top = Math.max(...values) || 1, gap = n > 60 ? 1 : 2, bw = Math.max(1, (w - gap * (n - 1)) / n);
    P.g.fillStyle = color;
    values.forEach((v, i) => {
      const bh = v > 0 ? Math.max(2, (h * v) / top) : 0;
      P.g.fillRect(x + i * (bw + gap), y + h - bh, bw, bh);
    });
    P.g.fillStyle = P.c.line; P.g.fillRect(x, y + h, w, 1);
  }

  /* spec: {theme, title, name, period, hero: {value, label}, stats: [{value, label}] (6), bars: [numbers],
            barsLabel, footer, note} */
  function drawCard(canvas, spec, scale) {
    const P = painter(canvas, 'card', spec.theme, scale);
    P.background();
    P.logo(64, 62, 14);
    P.text(spec.title, 90, 72, { size: 30, weight: 700, max: 640 });
    if (spec.name) P.text(spec.name, P.w - 48, 72, { size: 24, weight: 600, color: P.c.accent, align: 'right', max: 400 });
    P.text(spec.period, 48, 112, { size: 20, color: P.c.ink2, max: P.w - 96 });
    // hero number with label
    P.text(spec.hero.value, 48, 222, { size: 92, weight: 800, max: 560 });
    P.text(spec.hero.label, 52, 258, { size: 22, color: P.c.muted, max: 520 });
    bars(P, 640, 140, 512, 118, spec.bars || [], P.c.accent);
    P.text(spec.barsLabel, 1152, 284, { size: 15, color: P.c.muted, align: 'right', max: 512 });
    const items = (spec.stats || []).slice(0, 6), cols = 3, cw = (P.w - 96 - 16 * (cols - 1)) / cols;
    items.forEach((it, i) => stat(P, 48 + (i % cols) * (cw + 16), 308 + Math.floor(i / cols) * 112, cw, it));
    footer(P, spec);
    return { width: P.w, height: P.h, texts: P.texts };
  }

  /* spec: {theme, kicker, title, name, hero: {value, label, delta, deltaGood}, stats: [{value, label}] (4),
            highlights: [{label, value, hint}] (<= 6), calendar: {title, weekdays: [7], offset, values: [..],
            days: [labels], legend}, mix: {title, parts: [{name, share, text}]}, footer, note} */
  function drawReview(canvas, spec, scale) {
    const P = painter(canvas, 'review', spec.theme, scale);
    P.background();
    P.logo(64, 70, 14);
    P.text(spec.kicker, 90, 79, { size: 22, weight: 600, color: P.c.ink2, max: 600 });
    if (spec.name) P.text(spec.name, P.w - 48, 79, { size: 22, weight: 600, color: P.c.accent, align: 'right', max: 360 });
    P.text(spec.title, 48, 150, { size: 54, weight: 800, max: P.w - 96 });
    // hero
    P.text(spec.hero.value, 48, 262, { size: 104, weight: 800, max: 640 });
    P.text(spec.hero.label, 52, 302, { size: 24, color: P.c.muted, max: 600 });
    if (spec.hero.delta) {
      P.text(spec.hero.delta, P.w - 48, 232, { size: 34, weight: 700, align: 'right', max: 330,
        color: spec.hero.deltaGood === null ? P.c.ink2 : P.c.accent2 });
      P.text(spec.hero.deltaLabel, P.w - 48, 266, { size: 18, color: P.c.muted, align: 'right', max: 330 });
    }
    // four numbers
    const items = (spec.stats || []).slice(0, 4), cw = (P.w - 96 - 16 * 3) / 4;
    items.forEach((it, i) => stat(P, 48 + i * (cw + 16), 336, cw, it));
    // highlights: two columns of label / value / hint
    const hl = (spec.highlights || []).slice(0, 6), hw = (P.w - 96 - 16) / 2;
    hl.forEach((it, i) => {
      const x = 48 + (i % 2) * (hw + 16), y = 452 + Math.floor(i / 2) * 116;
      P.round(x, y, hw, 104, 14, P.c.panel);
      P.text(it.label, x + 18, y + 30, { size: 16, color: P.c.muted, max: hw - 36 });
      P.text(it.value, x + 18, y + 66, { size: 28, weight: 700, max: hw - 36 });
      P.text(it.hint, x + 18, y + 92, { size: 16, color: P.c.ink2, max: hw - 36 });
    });
    // calendar of the month (rows = weeks, columns = weekdays) and the model mix next to it
    const cal = spec.calendar, cy = 816;
    P.text(cal.title, 48, cy, { size: 18, weight: 600, color: P.c.ink2, max: 500 });
    const cell = 54, gap = 8, top = Math.max(...cal.values, 0) || 1;
    const rows = Math.ceil((cal.offset + cal.values.length) / 7);
    cal.weekdays.forEach((d, i) => P.text(d, 48 + i * (cell + gap) + cell / 2, cy + 30, { size: 13, color: P.c.muted, align: 'center', max: cell }));
    cal.values.forEach((v, i) => {
      const pos = i + cal.offset, x = 48 + (pos % 7) * (cell + gap), y = cy + 42 + Math.floor(pos / 7) * (cell + gap);
      const level = v > 0 ? 1 + Math.min(5, Math.floor((5 * v) / top + 0.0001)) : 0;
      P.round(x, y, cell, cell, 8, P.c.seq[level]);
      P.text(cal.days[i], x + cell / 2, y + cell / 2 + 6, { size: 15, weight: 600, align: 'center', max: cell - 6,
        color: level >= 4 ? '#ffffff' : P.c.ink2 });
    });
    // colour scale instead of words: in the dark theme "more" is lighter, in the light theme darker
    const ly = cy + 42 + rows * (cell + gap) + 6;
    const lw = P.text(cal.less, 48, ly + 15, { size: 14, color: P.c.muted, max: 120 });
    for (let k = 0; k < 6; k++) P.round(48 + lw + 10 + k * 24, ly, 20, 20, 4, P.c.seq[k + 1]);
    P.text(cal.more, 48 + lw + 10 + 6 * 24 + 6, ly + 15, { size: 14, color: P.c.muted, max: 120 });
    const mx = 48 + 7 * (cell + gap) + 40, mw = P.w - 48 - mx, mix = spec.mix;
    P.text(mix.title, mx, cy, { size: 18, weight: 600, color: P.c.ink2, max: mw });
    let bx = mx;
    mix.parts.forEach((p, i) => {
      const pw = Math.max(0, mw * p.share);
      P.g.fillStyle = P.c.mix[i % P.c.mix.length]; P.g.fillRect(bx, cy + 24, pw, 26); bx += pw;
    });
    mix.parts.slice(0, 5).forEach((p, i) => {
      const y = cy + 92 + i * 40;
      P.round(mx, y - 16, 16, 16, 4, P.c.mix[i % P.c.mix.length]);
      P.text(p.name, mx + 26, y, { size: 20, weight: 600, max: mw - 150 });
      P.text(p.text, P.w - 48, y, { size: 20, color: P.c.ink2, align: 'right', max: 140 });
    });
    footer(P, spec);
    return { width: P.w, height: P.h, texts: P.texts };
  }

  const api = { drawCard, drawReview, SIZES, THEMES };
  root.TokenShare = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
