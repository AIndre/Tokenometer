/* Language flags as small inline SVGs (E-15): no images, no network. One entry per language file.
   Simplified drawings, 3:2 boxes (viewBox 0 0 30 20). Shared by the report and the settings page. */
(function (root) {
  'use strict';
  const R = (x, y, w, h, c) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"/>`;
  const svg = (inner, vb) => `<svg viewBox="${vb || '0 0 30 20'}">${inner}</svg>`;
  const STAR = 'M0,-1L.2245,-.309L.951,-.309L.363,.118L.588,.809L0,.382L-.588,.809L-.363,.118L-.951,-.309L-.2245,-.309Z';
  const star = (cx, cy, r, c, rot) => `<path d="${STAR}" transform="translate(${cx} ${cy}) scale(${r})${rot ? ` rotate(${rot})` : ''}" fill="${c}"/>`;
  const hbands = (colors) => svg(colors.map((c, i) => R(0, (20 * i) / colors.length, 30, 20 / colors.length + 0.05, c)).join(''));
  const vbands = (colors) => svg(colors.map((c, i) => R((30 * i) / colors.length, 0, 30 / colors.length + 0.05, 20, c)).join(''));
  const crescent = (cx, cy, r, bg, fg) => `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fg}"/><circle cx="${cx + r * 0.3}" cy="${cy}" r="${r * 0.8}" fill="${bg}"/>`;

  const FLAGS = {
    de: '<svg viewBox="0 0 5 3"><rect width="5" height="1" fill="#000"/><rect y="1" width="5" height="1" fill="#D00"/><rect y="2" width="5" height="1" fill="#FFCE00"/></svg>',
    en: '<svg viewBox="0 0 60 30"><clipPath id="ukc"><path d="M30,15h30v15zv15h-30zh-30v-15zv-15h30z"/></clipPath><path d="M0,0v30h60v-30z" fill="#012169"/><path d="M0,0L60,30M60,0L0,30" stroke="#fff" stroke-width="6"/><path d="M0,0L60,30M60,0L0,30" clip-path="url(#ukc)" stroke="#C8102E" stroke-width="4"/><path d="M30,0v30M0,15h60" stroke="#fff" stroke-width="10"/><path d="M30,0v30M0,15h60" stroke="#C8102E" stroke-width="6"/></svg>',
    zh: svg(R(0, 0, 30, 20, '#DE2910') + star(5, 5, 3, '#FFDE00') + star(10, 2, 1, '#FFDE00') + star(12, 4.5, 1, '#FFDE00') + star(12, 8, 1, '#FFDE00') + star(10, 10.5, 1, '#FFDE00')),
    hi: svg(R(0, 0, 30, 7, '#FF9933') + R(0, 6.6, 30, 6.8, '#fff') + R(0, 13, 30, 7, '#138808') + '<circle cx="15" cy="10" r="2.6" fill="none" stroke="#000080" stroke-width=".7"/>'),
    es: svg(R(0, 0, 30, 20, '#AA151B') + R(0, 5, 30, 10, '#F1BF00')),
    ar: svg(R(0, 0, 30, 20, '#007A3D') + crescent(15, 10, 5, '#007A3D', '#fff') + star(18.5, 10, 1.6, '#fff', 90)),
    pt: svg(R(0, 0, 30, 20, '#009C3B') + '<path d="M15,2L28,10L15,18L2,10Z" fill="#FFDF00"/><circle cx="15" cy="10" r="4.2" fill="#002776"/><path d="M11,9.2Q15,8 19,11" stroke="#fff" stroke-width=".8" fill="none"/>'),
    ru: hbands(['#fff', '#0039A6', '#D52B1E']),
    ja: svg(R(0, 0, 30, 20, '#fff') + '<circle cx="15" cy="10" r="6" fill="#BC002D"/>'),
    ko: svg(R(0, 0, 30, 20, '#fff') + '<circle cx="15" cy="10" r="5" fill="#CD2E3A"/><path d="M10,10a5,5 0 0 0 10,0a2.5,2.5 0 0 0 -5,0a2.5,2.5 0 0 1 -5,0z" fill="#0047A0"/>'
      + '<path d="M3,3l3,-1.5M3.8,4.6l3,-1.5M24,17l3,-1.5M24.8,18.6l3,-1.5M24,3l3,1.5M24.8,1.4l3,1.5M3,17l3,1.5M3.8,15.4l3,1.5" stroke="#000" stroke-width=".7"/>'),
    fr: vbands(['#0055A4', '#fff', '#EF4135']),
    tr: svg(R(0, 0, 30, 20, '#E30A17') + crescent(11, 10, 5, '#E30A17', '#fff') + star(16.5, 10, 2, '#fff', 90)),
    it: vbands(['#009246', '#fff', '#CE2B37']),
    id: hbands(['#CE1126', '#fff']),
    bn: svg(R(0, 0, 30, 20, '#006A4E') + '<circle cx="13" cy="10" r="6" fill="#F42A41"/>'),
    ur: svg(R(0, 0, 30, 20, '#01411C') + R(0, 0, 7.5, 20, '#fff') + crescent(19, 10, 5.5, '#01411C', '#fff') + star(22.5, 7.5, 2, '#fff', 20)),
    vi: svg(R(0, 0, 30, 20, '#DA251D') + star(15, 10.5, 6, '#FFFF00')),
    pl: hbands(['#fff', '#DC143C']),
    nl: hbands(['#AE1C28', '#fff', '#21468B']),
    uk: hbands(['#0057B7', '#FFD700']),
  };
  // flags on white pages: the border in CSS keeps the white ones visible
  root.TokenFlags = FLAGS;
  /* languages written right to left (P8.2) */
  root.TokenRTL = new Set(['ar', 'ur']);
})(typeof window !== 'undefined' ? window : globalThis);
