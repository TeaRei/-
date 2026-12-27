'use strict';
// Живые карты: наклон, перелив, дыхание, переворот и карусель.
// Один общий цикл requestAnimationFrame на все карты. Меняются только transform и opacity.
const Motion = (() => {
  /* ---------- настройки, их можно крутить ---------- */
  const TILT = 13;            // наибольший наклон за пальцем, градусы
  const BREATH = 1.8;         // покачивание в покое, градусы
  const GLARE_EVERY = 5;      // раз в сколько секунд по карте проходит блик
  const CARD_SECONDS = 3.5;   // карусель: секунд на одну карту
  const RESUME_AFTER = 2;     // карусель: через сколько секунд после свайпа крутится сама

  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const cards = new Map();    // элемент карты → её состояние
  let wheel = null, raf = 0, last = 0, clock = 0;

  /* ---------- слабые устройства: 0 всё включено, 1 без бликов, 2 движение только под пальцем ---------- */
  let level = 0, frames = 0, spent = 0;
  function measure(ms) {
    if (clock < 1.5 || ms > 250) return;     // запуск и возврат на вкладку не считаем
    spent += ms;
    if (++frames < 60) return;
    if (spent / frames > (level ? 42 : 30) && level < 2) document.documentElement.classList.toggle('lite', !!++level);
    frames = spent = 0;
  }

  /* ---------- что сейчас на экране ---------- */
  const seen = new IntersectionObserver(list => {
    for (const e of list) {
      const s = cards.get(e.target) || (wheel?.root === e.target && wheel);
      if (s) s.visible = e.isIntersecting;
    }
    wake();
  }, { rootMargin: '40px' });
  const dialog = () => document.querySelector('dialog[open]');
  function wake() {
    if (!raf && !document.hidden) { last = 0; raf = requestAnimationFrame(tick); }
  }
  document.addEventListener('visibilitychange', () => { document.hidden ? gyro.stop() : wake(); });

  /* ---------- гироскоп через Telegram ---------- */
  const gyro = (() => {
    const tg = window.Telegram?.WebApp;
    const can = !calm && !!tg?.initData && /^(android|ios)/.test(tg.platform || '') && tg.isVersionAtLeast('8.0') && !!tg.DeviceOrientation;
    const g = { x: 0, y: 0, on: false, start() {}, stop() {} };
    if (!can) return g;
    let base = null;
    tg.onEvent('deviceOrientationChanged', () => {
      const { beta, gamma } = tg.DeviceOrientation;            // радианы
      if (typeof beta !== 'number' || typeof gamma !== 'number') return;
      base ||= { beta, gamma };
      // Нулём считается то, как телефон держат сейчас: точка отсчёта медленно догоняет руку
      base.beta += (beta - base.beta) * .02; base.gamma += (gamma - base.gamma) * .02;
      g.x = clamp((beta - base.beta) * -28, -8, 8); g.y = clamp((gamma - base.gamma) * 28, -8, 8);
    });
    g.start = () => { if (!g.on) { g.on = true; base = null; tg.DeviceOrientation.start({ refresh_rate: 40, need_absolute: false }); } };
    g.stop = () => { if (g.on) { g.on = false; g.x = g.y = 0; tg.DeviceOrientation.stop(); } };
    return g;
  })();

  /* ---------- одна карта ---------- */
  function add(el, major) {
    const s = { el, tilt: el.querySelector('.tilt'), visible: false, held: false, hold: 0, x: 0, y: 0, vx: 0, vy: 0, tx: 0, ty: 0, angle: 0,
      phase: Math.random() * 10, power: major ? 1 : .68,
      sides: [...el.querySelectorAll('.side')].map(f => ({ sign: f.classList.contains('front') && el.classList.contains('rev') ? -1 : 1, shine: f.querySelector('.shine'), glare: f.querySelector('.glare') })) };
    cards.set(el, s);
    if (!calm) seen.observe(el);
    return s;
  }
  function aim(s, e) {
    if (calm) return;
    const b = s.el.getBoundingClientRect();
    s.ty = clamp((e.clientX - b.left) / b.width * 2 - 1, -1, 1) * TILT;
    s.tx = -clamp((e.clientY - b.top) / b.height * 2 - 1, -1, 1) * TILT;
    s.held = true; wake();
  }
  const release = s => { s.held = false; wake(); };

  function draw(s, dt) {
    const t = clock + s.phase, idle = level < 2;
    const tx = s.held ? s.tx : idle ? Math.sin(t * 1.25) * BREATH + gyro.x : 0;
    const ty = s.held ? s.ty : idle ? Math.cos(t * .95) * BREATH + gyro.y : 0;
    // Пружина: чуть перелетает и мягко успокаивается
    s.vx += ((tx - s.x) * 110 - s.vx * 13) * dt; s.vy += ((ty - s.y) * 110 - s.vy * 13) * dt;
    s.x += s.vx * dt; s.y += s.vy * dt;
    s.hold += ((s.held ? 1 : 0) - s.hold) * Math.min(1, dt * 7);
    s.tilt.style.transform = `rotateX(${s.x.toFixed(2)}deg) rotateY(${s.y.toFixed(2)}deg)`;
    // Перелив едет за наклоном, а в карусели ещё и за поворотом круга
    const px = clamp(s.y / TILT * 11 + s.angle * 13 + Math.sin(t * .7) * 4, -26, 26), py = -s.x / TILT * 6;
    const pass = (t % GLARE_EVERY) / GLARE_EVERY / .4;                          // блик идёт 40% времени, потом пауза
    const gx = (pass < 1 ? -75 + pass * 150 : 75) * (1 - s.hold) + s.y / TILT * 38 * s.hold;
    const go = ((pass < 1 ? Math.sin(pass * Math.PI) * .8 : 0) * (1 - s.hold) + s.hold) * s.power;
    for (const f of s.sides) {
      if (f.shine) f.shine.style.transform = `translate3d(${(px * f.sign).toFixed(2)}%,${(py * f.sign).toFixed(2)}%,0)`;
      if (f.glare && !level) { f.glare.style.transform = `translate3d(${(gx * f.sign).toFixed(1)}%,0,0)`; f.glare.style.opacity = go.toFixed(3); }
    }
    return idle || s.held || Math.abs(s.x) + Math.abs(s.y) + Math.abs(s.vx) + Math.abs(s.vy) > .05;
  }

  function flip(el) {
    el.classList.toggle('open');
    vibrate('medium');
  }
  const vibrate = kind => { const tg = window.Telegram?.WebApp; if (tg?.initData && tg.isVersionAtLeast('6.1')) tg.HapticFeedback.impactOccurred(kind); };

  // Наклон, тап, двойной тап и свайп вверх на открытой карте
  function hold(el, major, onTap) {
    const s = add(el, major);
    let down = null, tapTimer = 0;
    el.addEventListener('pointermove', e => { if (e.pointerType === 'mouse' || down) aim(s, e); });
    el.addEventListener('pointerleave', () => release(s));
    el.addEventListener('pointercancel', () => { down = null; release(s); });
    el.addEventListener('pointerdown', e => { if (e.button) return; down = { x: e.clientX, y: e.clientY }; aim(s, e); });
    el.addEventListener('pointerup', e => {
      if (e.pointerType !== 'mouse') release(s);
      if (!down) return;
      const dx = e.clientX - down.x, dy = e.clientY - down.y; down = null;
      if (el.dataset.locked) return;                       // карту ещё сдают
      if (dy < -45 && -dy > Math.abs(dx) * 1.2) return flip(el);
      if (Math.hypot(dx, dy) > 10) return;
      if (tapTimer) { clearTimeout(tapTimer); tapTimer = 0; return flip(el); }
      tapTimer = setTimeout(() => { tapTimer = 0; onTap?.(); }, onTap ? 270 : 300);
    });
    el.addEventListener('keydown', e => {
      if (el.dataset.locked) return;
      if (e.key === 'Enter') onTap?.(); else if (e.key === ' ') { e.preventDefault(); flip(el); }
    });
  }

  /* ---------- карусель ---------- */
  function carousel(root, list, start, onTap) {
    const n = list.length, step = 2 * Math.PI / n;
    const items = list.map(el => ({ el, s: add(el, true), shade: el.querySelector('.shade'), z: null, off: null }));
    for (const it of items) seen.unobserve(it.el);         // видимостью карт управляет сама карусель
    const w = { root, visible: !calm, pos: start, speed: 0, wait: 0, drag: null, target: null, hover: false, radius: 150 };
    wheel = w;
    const near = () => Math.round(w.pos);
    const at = i => ((i % n) + n) % n;

    function place() {
      items.forEach((it, i) => {
        let d = (i - w.pos) % n; if (d > n / 2) d -= n; if (d < -n / 2) d += n;      // на сколько карт от центра
        const a = d * step, cos = Math.cos(a), off = cos < -.72;
        if (off !== it.off) { it.off = off; it.el.style.visibility = off ? 'hidden' : 'visible'; }
        it.s.visible = !off && Math.abs(d) < 2.6; it.s.angle = a; it.far = Math.abs(d) > .5;
        if (off) return;
        const depth = (1 + cos) / 2, z = Math.round(depth * 100);
        if (z !== it.z) it.el.style.zIndex = it.z = z;
        it.el.style.transform = `translate3d(${(Math.sin(a) * w.radius).toFixed(1)}px,${((1 - depth) * -10).toFixed(1)}px,0) scale(${(.42 + .58 * depth).toFixed(4)}) perspective(700px) rotateY(${(a * 34).toFixed(1)}deg)`;
        it.shade.style.opacity = ((1 - depth) * .85).toFixed(3);
      });
    }
    w.size = () => { w.radius = clamp(root.clientWidth * .4, 120, 190); place(); };
    w.update = dt => {
      if (w.drag) { /* ведёт палец */ }
      else if (w.target != null) {                         // доезжаем до карты после свайпа
        const left = w.target - w.pos;
        w.pos += left * Math.min(1, dt * 7);
        if (Math.abs(left) < .012) { w.pos = w.target; w.target = null; w.wait = RESUME_AFTER; w.speed = 0; if (w.swiped) vibrate('light'); w.swiped = false; }
      } else if (w.hover) w.speed = 0;
      else if (w.wait > 0) w.wait -= dt;
      else { w.speed += (1 / CARD_SECONDS - w.speed) * Math.min(1, dt * 1.5); w.pos += w.speed * dt; }
      place();
    };
    const go = (to, swiped) => {
      w.target = to; w.swiped = swiped;
      if (calm) { w.pos = to; w.target = null; place(); if (swiped) vibrate('light'); } else wake();
    };

    root.addEventListener('pointerdown', e => {
      if (e.button) return;
      w.drag = { x: e.clientX, y: e.clientY, from: w.pos, moved: 0, trail: [[e.timeStamp, e.clientX]], card: e.target.closest('.card') };
      w.target = null;
      const c = items[at(near())]; if (w.drag.card === c.el) aim(c.s, e);
    });
    root.addEventListener('pointermove', e => {
      const d = w.drag, c = items[at(near())];
      if (!d) { if (e.pointerType === 'mouse') { e.target.closest('.card') === c.el ? aim(c.s, e) : release(c.s); } return; }
      const dx = e.clientX - d.x;
      d.moved = Math.max(d.moved, Math.abs(dx), Math.abs(e.clientY - d.y));
      if (Math.abs(dx) < 8 && d.moved < 8) return;
      if (!d.captured) { d.captured = true; root.setPointerCapture(e.pointerId); items.forEach(it => release(it.s)); }
      d.trail.push([e.timeStamp, e.clientX]); if (d.trail.length > 6) d.trail.shift();
      w.pos = d.from - dx / (w.radius * .72);
      if (calm) place();
      wake();
    });
    const drop = (e, cancelled) => {
      const d = w.drag; if (!d) return;
      w.drag = null;
      items.forEach(it => { if (e.pointerType !== 'mouse' || it.far) release(it.s); });
      if (d.moved < 8 && !cancelled) {
        const i = items.findIndex(it => it.el === d.card);
        if (i < 0) return;
        let diff = (i - w.pos) % n; if (diff > n / 2) diff -= n; if (diff < -n / 2) diff += n;
        go(Math.round(w.pos + diff), Math.abs(diff) > .5);
        if (Math.abs(diff) <= .5) onTap(i);                // боковая карта сначала выезжает вперёд
        return;
      }
      const [t0, x0] = d.trail[0], [t1, x1] = d.trail.at(-1);
      const v = t1 - t0 > 0 && e.timeStamp - t1 < 80 ? (x1 - x0) / (t1 - t0) : 0;      // px за мс
      go(Math.round(w.pos - clamp(v * 1.9, -4, 4)), true);  // инерция: чем резче свайп, тем дальше
    };
    root.addEventListener('pointerup', e => drop(e));
    root.addEventListener('pointercancel', e => drop(e, true));
    root.addEventListener('pointerenter', e => { if (e.pointerType === 'mouse') { w.hover = true; if (!w.drag && w.target == null) go(near(), false); } });
    root.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') { w.hover = false; w.wait = Math.max(w.wait, .6); items.forEach(it => release(it.s)); } });
    root.addEventListener('keydown', e => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') go(near() + (e.key === 'ArrowLeft' ? -1 : 1), true);
      else if (e.key === 'Enter') onTap(at(near()));
    });
    new ResizeObserver(() => w.size()).observe(root);
    if (!calm) seen.observe(root);
    place();
  }

  /* ---------- общий цикл ---------- */
  function tick(now) {
    raf = 0;
    if (document.hidden) return;
    const ms = last ? now - last : 16; last = now;
    const dt = Math.min(ms, 34) / 1000;
    clock += dt; measure(ms);
    const top = dialog();
    let busy = false, tilting = false;
    if (wheel && !wheel.root.isConnected) wheel = null;
    if (wheel?.visible && !top) { wheel.update(dt); busy = true; }
    for (const [el, s] of cards) {
      if (!el.isConnected) { seen.unobserve(el); cards.delete(el); continue; }
      if (top && !top.contains(el)) continue;
      if (!s.visible || (el.closest('.wheel') && !wheel?.visible)) continue;
      tilting = true;
      if (draw(s, dt)) busy = true;
    }
    tilting ? gyro.start() : gyro.stop();
    if (busy) raf = requestAnimationFrame(tick);
  }

  return { hold, carousel, flip, wake };
})();
