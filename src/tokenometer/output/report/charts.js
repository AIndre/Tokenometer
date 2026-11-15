/* Tokenometer charts (P4.4): plain SVG strings, no library. Every function is self-contained so the
   blocks can be reused later (wallpaper). Colors are CSS variables (style="fill:var(--s1)"), marks
   carry data-tip for the hover layer, text uses the muted ink. */
(function (root) {
  'use strict';
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const r1 = (v) => Math.round(v * 10) / 10;

  function niceMax(v) {
    if (!(v > 0)) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    for (const k of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (k * p >= v) return k * p;
    return 10 * p;
  }
  function ticks(max, n) {
    const out = [];
    for (let i = 0; i <= n; i++) out.push(max * i / n);
    return out;
  }
  // rectangle with rounded top corners (data end), square at the baseline
  function topRounded(x, y, w, h, r) {
    r = Math.min(r, w / 2, h);
    if (h <= 0 || w <= 0) return '';
    return `M${r1(x)},${r1(y + h)}V${r1(y + r)}Q${r1(x)},${r1(y)} ${r1(x + r)},${r1(y)}H${r1(x + w - r)}` +
      `Q${r1(x + w)},${r1(y)} ${r1(x + w)},${r1(y + r)}V${r1(y + h)}Z`;
  }
  function svgOpen(w, h, label) {
    return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${esc(label || '')}" xmlns="http://www.w3.org/2000/svg">`;
  }
  function yAxis(o, max, left, top, plotW, plotH) {
    let s = '';
    for (const t of ticks(max, 4)) {
      const y = r1(top + plotH - (t / max) * plotH);
      s += `<line class="grid" x1="${left}" x2="${left + plotW}" y1="${y}" y2="${y}"/>`;
      s += `<text x="${left - 6}" y="${y + 4}" text-anchor="end">${esc(o.fmtAxis ? o.fmtAxis(t) : t)}</text>`;
    }
    return s;
  }
  function xLabels(labels, left, step, top, fmt) {
    const every = Math.max(1, Math.ceil(labels.length / Math.max(1, Math.floor((step * labels.length) / 50))));
    let s = '';
    labels.forEach((l, i) => {
      if (i % every) return;
      s += `<text x="${r1(left + step * (i + 0.5))}" y="${top}" text-anchor="middle">${esc(fmt ? fmt(l) : l)}</text>`;
    });
    return s;
  }

  /* o: {width, height, labels, series:[{name, color, values}], fmt, fmtAxis, fmtLabel, title} */
  function stackedBars(o) {
    const W = Math.max(200, o.width), H = o.height || 240, left = 56, right = 8, top = 10, bottom = 24;
    const plotW = W - left - right, plotH = H - top - bottom, n = o.labels.length;
    const totals = o.labels.map((_, i) => o.series.reduce((a, s) => a + (s.values[i] || 0), 0));
    const max = niceMax(Math.max(0, ...totals));
    const step = n ? plotW / n : plotW, bw = Math.max(1, Math.min(48, step - (step > 6 ? 2 : 0)));
    let s = svgOpen(W, H, o.title) + yAxis(o, max, left, top, plotW, plotH);
    o.labels.forEach((label, i) => {
      const x = left + step * i + (step - bw) / 2;
      let y = top + plotH;
      const visible = o.series.filter((se) => (se.values[i] || 0) > 0);
      visible.forEach((se, k) => {
        const h = (se.values[i] / max) * plotH;
        const gap = k < visible.length - 1 && h > 3 ? 2 : 0; // 2px surface gap between stacked fills
        y -= h;
        const top1 = k === visible.length - 1;
        s += top1 ? `<path d="${topRounded(x, y, bw, h, 4)}" style="fill:${se.color}"/>`
          : `<rect x="${r1(x)}" y="${r1(y + gap)}" width="${r1(bw)}" height="${r1(Math.max(0, h - gap))}" style="fill:${se.color}"/>`;
      });
      const tip = [o.fmtLabel ? o.fmtLabel(label) : label].concat(
        o.series.filter((se) => se.values[i]).map((se) => `${se.name}: ${o.fmt(se.values[i])}`));
      if (o.series.length > 1) tip.push(`Σ ${o.fmt(totals[i])}`);
      s += `<rect x="${r1(left + step * i)}" y="${top}" width="${r1(step)}" height="${plotH}" fill="transparent" data-tip="${esc(tip.join('\n'))}"/>`;
    });
    s += `<line class="base" x1="${left}" x2="${left + plotW}" y1="${top + plotH}" y2="${top + plotH}"/>`;
    s += xLabels(o.labels, left, step, H - 6, o.fmtLabel);
    return s + '</svg>';
  }

  /* o: {width, height, labels, series:[{name, color, values}], fmt, fmtAxis, fmtLabel, title} */
  function lineChart(o) {
    const W = Math.max(200, o.width), H = o.height || 220, left = 56, right = 8, top = 10, bottom = 24;
    const plotW = W - left - right, plotH = H - top - bottom, n = o.labels.length;
    const max = niceMax(Math.max(0, ...o.series.flatMap((se) => se.values)));
    const step = n ? plotW / n : plotW;
    const X = (i) => left + step * (i + 0.5), Y = (v) => top + plotH - (v / max) * plotH;
    let s = svgOpen(W, H, o.title) + yAxis(o, max, left, top, plotW, plotH);
    s += `<line class="base" x1="${left}" x2="${left + plotW}" y1="${top + plotH}" y2="${top + plotH}"/>`;
    for (const se of o.series) {
      const pts = se.values.map((v, i) => `${r1(X(i))},${r1(Y(v || 0))}`).join(' ');
      s += `<polyline points="${pts}" fill="none" style="stroke:${se.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"${se.dash ? ' stroke-dasharray="5 4"' : ''}/>`;
      if (n <= 40) se.values.forEach((v, i) => { s += `<circle cx="${r1(X(i))}" cy="${r1(Y(v || 0))}" r="3.5" style="fill:${se.color};stroke:var(--surface)" stroke-width="2"/>`; });
    }
    o.labels.forEach((label, i) => {
      const tip = [o.fmtLabel ? o.fmtLabel(label) : label].concat(o.series.map((se) => `${se.name}: ${o.fmt(se.values[i] || 0)}`));
      if (o.extraTip) tip.push(o.extraTip(i));
      s += `<rect x="${r1(left + step * i)}" y="${top}" width="${r1(step)}" height="${plotH}" fill="transparent" data-tip="${esc(tip.join('\n'))}"/>`;
    });
    s += xLabels(o.labels, left, step, H - 6, o.fmtLabel);
    return s + '</svg>';
  }

  /* o: {width, rows:[label], cols:[label], values:[[v]], fmt, title, rowTip, colTip} ; 8-step sequential ramp */
  function heatmap(o) {
    const left = 34, top = 4, bottom = 20, W = Math.max(240, o.width);
    const cw = (W - left - 4) / o.cols.length, ch = Math.max(14, Math.min(28, cw * 0.9));
    const H = top + ch * o.rows.length + bottom;
    const max = Math.max(0, ...o.values.flat());
    let s = svgOpen(W, H, o.title);
    o.rows.forEach((rl, r) => {
      s += `<text x="${left - 6}" y="${r1(top + ch * r + ch / 2 + 4)}" text-anchor="end">${esc(rl)}</text>`;
      o.cols.forEach((cl, c) => {
        const v = o.values[r][c] || 0;
        const step = v <= 0 || max <= 0 ? 0 : Math.min(7, 1 + Math.floor((v / max) * 6.999));
        s += `<rect x="${r1(left + cw * c + 1)}" y="${r1(top + ch * r + 1)}" width="${r1(cw - 2)}" height="${r1(ch - 2)}" rx="2" style="fill:var(--seq-${step})" data-tip="${esc(`${rl} ${o.colTip ? o.colTip(c) : cl}\n${o.fmt(v)}`)}"/>`;
      });
    });
    const every = cw < 18 ? 3 : cw < 30 ? 2 : 1;
    o.cols.forEach((cl, c) => {
      if (c % every) return;
      s += `<text x="${r1(left + cw * c + cw / 2)}" y="${H - 5}" text-anchor="middle">${esc(cl)}</text>`;
    });
    return s + '</svg>';
  }

  /* o: {size, parts:[{name, color, value}], center, sub, fmt, title} ; donut with 2px surface gaps */
  function ring(o) {
    const S = o.size || 180, R = S / 2 - 4, r = R * 0.62, cx = S / 2, cy = S / 2;
    const total = o.parts.reduce((a, p) => a + Math.max(0, p.value), 0);
    let s = svgOpen(S, S, o.title);
    if (total <= 0) {
      s += `<circle cx="${cx}" cy="${cy}" r="${(R + r) / 2}" fill="none" style="stroke:var(--grid)" stroke-width="${R - r}"/>`;
    } else {
      let a0 = -Math.PI / 2;
      for (const p of o.parts) {
        if (p.value <= 0) continue;
        const a1 = a0 + (p.value / total) * Math.PI * 2;
        const share = (100 * p.value / total).toFixed(1);
        const tip = esc(`${p.name}: ${o.fmt(p.value)} (${share} %)`);
        if (p.value >= total) {
          s += `<circle cx="${cx}" cy="${cy}" r="${(R + r) / 2}" fill="none" style="stroke:${p.color}" stroke-width="${R - r}" data-tip="${tip}"/>`;
        } else {
          const large = a1 - a0 > Math.PI ? 1 : 0;
          const pt = (rad, a) => `${r1(cx + rad * Math.cos(a))},${r1(cy + rad * Math.sin(a))}`;
          s += `<path d="M${pt(R, a0)}A${R},${R} 0 ${large} 1 ${pt(R, a1)}L${pt(r, a1)}A${r},${r} 0 ${large} 0 ${pt(r, a0)}Z" ` +
            `style="fill:${p.color};stroke:var(--surface)" stroke-width="2" data-tip="${tip}"/>`;
        }
        a0 = a1;
      }
    }
    if (o.center) s += `<text x="${cx}" y="${cy + (o.sub ? 0 : 5)}" text-anchor="middle" style="fill:var(--ink);font-size:16px;font-weight:600">${esc(o.center)}</text>`;
    if (o.sub) s += `<text x="${cx}" y="${cy + 18}" text-anchor="middle">${esc(o.sub)}</text>`;
    return s + '</svg>';
  }

  /* o: {width, height, values, color, title} */
  function sparkline(o) {
    const W = o.width || 120, H = o.height || 24, n = o.values.length;
    const max = Math.max(0, ...o.values);
    if (!n || max <= 0) return svgOpen(W, H, o.title) + `<line class="base" x1="0" x2="${W}" y1="${H - 1}" y2="${H - 1}"/></svg>`;
    const X = (i) => (n === 1 ? W / 2 : (i / (n - 1)) * (W - 2) + 1), Y = (v) => H - 2 - (v / max) * (H - 4);
    const pts = o.values.map((v, i) => `${r1(X(i))},${r1(Y(v))}`).join(' ');
    return svgOpen(W, H, o.title) + `<polyline points="${pts}" fill="none" style="stroke:${o.color || 'var(--s1)'}" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
  }

  const api = { stackedBars, lineChart, heatmap, ring, sparkline, niceMax, esc };
  root.TokenCharts = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
