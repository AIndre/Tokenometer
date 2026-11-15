/* Draggable divider between filter column and content (E-18). Port of a reference
   divider from another project of the author: mouse, touch and pen drag it, arrow keys move it in
   16 px steps (Shift: 64 px), Home/End jump to the limits, a double click or Enter restores the
   default. The width is remembered per browser (localStorage) - a convenience, the page works without
   it. Below the breakpoint the grid has one column and the CSS hides the divider. */
(function (root) {
  'use strict';
  /**
   * @param {object} o
   * @param {HTMLElement} o.grid       grid that holds [first column, divider, second column]
   * @param {HTMLElement} o.handle     the divider element
   * @param {string} o.variable        CSS variable for the width of the first column
   * @param {string} o.storageKey      localStorage key
   * @param {number} o.standard        default width in px
   * @param {number} o.min             smallest width of the first column in px
   * @param {number} o.restMin         smallest width left for the second column in px
   */
  function divider({ grid, handle, variable, storageKey, standard, min, restMin }) {
    const max = () => Math.max(min, grid.clientWidth - handle.offsetWidth - restMin);
    const sign = () => (getComputedStyle(grid).direction === 'rtl' ? -1 : 1); // RTL: the first column sits on the right
    const clamp = (px) => Math.round(Math.min(max(), Math.max(min, px)));
    let width = standard;
    let wanted = standard; // what the user chose; the window may be too narrow for it right now

    function set(px, remember) {
      wanted = px;
      width = clamp(px);
      grid.style.setProperty(variable, `${width}px`);
      handle.setAttribute('aria-valuenow', String(width));
      handle.setAttribute('aria-valuemin', String(min));
      handle.setAttribute('aria-valuemax', String(Math.round(max())));
      if (remember) {
        try {
          if (width === clamp(standard)) localStorage.removeItem(storageKey);
          else localStorage.setItem(storageKey, String(width));
        } catch (e) { /* not remembered */ }
      }
    }

    let stored = NaN;
    try { stored = Number(localStorage.getItem(storageKey)); } catch (e) { /* none */ }
    set(Number.isFinite(stored) && stored > 0 ? stored : standard, false);

    // drag: pointer capture keeps the move on the divider even over text
    let start = null;
    handle.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      start = { x: e.clientX, width };
      try { handle.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointer (self-test) */ }
      handle.dataset.dragging = 'yes';
      document.documentElement.dataset.dividerDragging = 'yes';
    });
    handle.addEventListener('pointermove', (e) => {
      if (!start) return;
      set(start.width + sign() * (e.clientX - start.x), false);
    });
    const end = (e) => {
      if (!start) return;
      start = null;
      try { if (handle.hasPointerCapture && handle.hasPointerCapture(e.pointerId)) handle.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      delete handle.dataset.dragging;
      delete document.documentElement.dataset.dividerDragging;
      set(width, true);
    };
    handle.addEventListener('pointerup', end);
    handle.addEventListener('pointercancel', end);
    handle.addEventListener('dblclick', () => set(standard, true));

    handle.addEventListener('keydown', (e) => {
      const step = e.shiftKey ? 64 : 16;
      const target = {
        ArrowLeft: width - sign() * step,
        ArrowRight: width + sign() * step,
        Home: min,
        End: max(),
        Enter: standard,
      }[e.key];
      if (target === undefined) return;
      e.preventDefault();
      set(target, true);
    });

    // the grid got narrower: keep the second column at least restMin wide, and give the first column its
    // chosen width back when it grows again
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => set(wanted, false)).observe(grid);
    return { set: (px) => set(px, true), width: () => width, max, min, standard };
  }

  /* Self-test for the headless browser (A4.4): synthetic mouse/touch/pen drags, keys, double click,
     remembered width and minimum widths. The page stores 333 px under storageKey before the divider is
     created, so the first check proves the width was restored. Returns {check: true|false}. */
  function selftest(div, { handle, first, second, storageKey, standard, min, restMin }) {
    const h = handle, d = {};
    const width = () => Math.round(first.getBoundingClientRect().width);
    const stored = () => { try { return localStorage.getItem(storageKey); } catch (e) { return 'n/a'; } };
    const ptr = (type, x, kind) => h.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, button: 0, pointerId: 7, pointerType: kind, isPrimary: true }));
    const rtl = getComputedStyle(h).direction === 'rtl'; // RTL: moving left makes the first column (on the right) wider
    const drag = (dx0, kind) => { const dx = rtl ? -dx0 : dx0; const x0 = h.getBoundingClientRect().left + 5; ptr('pointerdown', x0, kind); ptr('pointermove', x0 + dx / 2, kind); ptr('pointermove', x0 + dx, kind); ptr('pointerup', x0 + dx, kind); };
    const key = (k, shift) => h.dispatchEvent(new KeyboardEvent('keydown', { key: k, shiftKey: !!shift, bubbles: true, cancelable: true }));
    d.restored_from_storage = div.width() === 333 && width() === 333;
    h.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    d.dblclick_standard = div.width() === standard && stored() === null;
    drag(100, 'mouse'); d.mouse = div.width() === standard + 100 && width() === standard + 100;
    d.stored_after_drag = stored() === String(standard + 100);
    drag(-40, 'touch'); d.touch = div.width() === standard + 60;
    drag(20, 'pen'); d.pen = div.width() === standard + 80;
    key(rtl ? 'ArrowRight' : 'ArrowLeft'); d.arrow_left = div.width() === standard + 64;
    key(rtl ? 'ArrowLeft' : 'ArrowRight', true); d.shift_arrow_right = div.width() === standard + 128;
    key('Home'); d.home_min = div.width() === min;
    drag(-500, 'mouse'); d.min_width_kept = div.width() === min && width() >= min;
    drag(5000, 'mouse');
    const restW = Math.round(second.getBoundingClientRect().width);
    d.max_keeps_rest = div.width() === Math.round(div.max()) && restW >= restMin;
    key('End'); d.end_max = div.width() === Math.round(div.max());
    key('Enter'); d.enter_standard = div.width() === standard && stored() === null;
    d.aria = h.getAttribute('role') === 'separator' && h.getAttribute('aria-valuenow') === String(standard);
    return d;
  }
  divider.selftest = selftest;
  root.TokenDivider = divider;
})(typeof window !== 'undefined' ? window : globalThis);
