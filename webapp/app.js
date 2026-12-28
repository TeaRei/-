'use strict';
const tg = window.Telegram?.WebApp;
const inTg = !!tg?.initData;
const $app = document.getElementById('app');
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const sleep = ms => new Promise(r => setTimeout(r, calm ? Math.min(ms, 60) : ms));
let S;                                   // данные с сервера: me, deck, spreads, images, scene
let draft = { spread: 'three', question: '' };
let screenId = 0;                        // растёт при смене экрана, чтобы старая анимация не рисовала в новый

const HINTS = ['Что сейчас важно для меня понять?', 'Как наладить отношения с близким человеком?', 'Стоит ли менять работу?'];

/* ---------- мелочи ---------- */
// h('div.a.b', {onclick}, дети...). Текст всегда вставляется как текст, не как разметка
function h(sel, props, ...kids) {
  const [tag, ...cls] = sel.split('.');
  const el = document.createElement(tag || 'div');
  if (cls.length) el.className = cls.join(' ');
  for (const [k, v] of Object.entries(props || {})) k in el ? (el[k] = v) : el.setAttribute(k, v);
  el.append(...kids.flat().filter(k => k != null && k !== false));
  return el;
}
async function api(path, body) {
  if (window.TAROT_MOCK) return window.TAROT_MOCK(path, body);
  let r;
  try {
    r = await fetch('/api' + path, {
      method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
      headers: { 'X-Init-Data': tg?.initData || '', ...(body && { 'Content-Type': 'application/json' }) },
    });
  } catch { throw { code: 'net', message: 'Нет связи. Проверь интернет и попробуй ещё раз.' }; }
  const data = await r.json().catch(() => null);
  if (!r.ok) throw data?.detail?.message ? data.detail : { code: 'server', message: 'Сервер не ответил. Попробуй ещё раз.' };
  return data;
}
let toastT;
function toast(text) {
  const t = document.getElementById('toast');
  t.textContent = text; t.classList.add('on');
  clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 3200);
}
const buzz = kind => { if (inTg && tg.isVersionAtLeast('6.1')) tg.HapticFeedback.impactOccurred(kind); };
const isMajor = c => c.id.startsWith('major');
const titleOf = r => r.spread === 'year' ? S.year_title : S.spreads[r.spread].title;
const nameOf = c => S.deck[c.id].name + (c.reversed ? ', перевёрнутая' : '');

/* ---------- карта ---------- */
function side(cls, src, svg) {
  // .foil: рисунок, поверх него бегущий перелив цвета
  const drawn = () => { const f = h('div.foil'); f.innerHTML = svg + '<i class="shine"></i><i class="tint"></i><i class="glare"></i>'; return f; };
  const el = h('div.side.' + cls);
  el.append(src ? h('div.foil.photo', null, h('img', { src, alt: '', onerror() { el.replaceChildren(drawn()); } }), h('i.shine'), h('i.glare')) : drawn());
  return el;
}
function card(c, open = false) {
  // .tilt наклоняется за пальцем, .in внутри него переворачивается
  const el = h('div.card', null, h('div.tilt', null, h('div.in', null,
    side('back', S.images.back, Cards.back),
    c && side('front', S.images[c.id], Cards.face(S.deck[c.id])))));
  el.classList.toggle('open', open);
  el.classList.toggle('rev', !!c?.reversed);
  return el;
}
function zoom(c) {
  const d = document.getElementById('zoom');
  const el = card(c, true);
  const turn = h('button.line', { onclick: () => Motion.flip(el) }, 'Перевернуть');
  d.replaceChildren(el, h('h2', null, nameOf(c)), h('div.zoom-row', null, turn, h('button.line', { onclick: () => d.close() }, 'Закрыть')));
  d.onclick = e => { if (e.target === d) d.close(); };
  d.onclose = () => { d.replaceChildren(); Motion.wake(); };
  Motion.hold(el, isMajor(c));
  d.showModal();
  turn.focus({ preventScroll: true });
  Motion.wake();
}
const mini = id => h(`div.mini.n${S.spreads[id].positions.length}.${id}`, null, S.spreads[id].positions.map(() => h('i')));

/* ---------- баланс раскладов ---------- */
// Баланс меняется и без участия экрана: наступила полночь, начислили награду, админ выдал расклад.
// Поэтому он перечитывается при открытии экрана, возврате в приложение и раз в минуту
let repaint = null;                      // как текущему экрану показать новый баланс
const canRead = () => S.me.free || S.me.credits > 0;
async function refresh() {
  S.me = await api('/me');
  repaint?.();
}
const quietRefresh = () => { if (S && repaint && !document.hidden) refresh().catch(() => {}); };
document.addEventListener('visibilitychange', quietRefresh);
setInterval(quietRefresh, 60000);

/* ---------- экраны ---------- */
const dockSize = new ResizeObserver(([e]) => { $app.style.paddingBottom = e.target.offsetHeight + 12 + 'px'; });
function show(back, ...kids) {
  screenId++;
  repaint = null;
  document.getElementById('zoom').close();
  $app.replaceChildren(...kids.filter(Boolean));
  // Место под нижнюю панель берётся по её настоящей высоте, чтобы она ничего не закрывала
  dockSize.disconnect();
  const dock = $app.querySelector('.dock');
  $app.style.paddingBottom = dock ? '' : '40px';
  if (dock) dockSize.observe(dock);
  scrollTo(0, 0);
  if (inTg && tg.isVersionAtLeast('6.1')) {
    tg.BackButton.offClick(show.back); show.back = back || (() => {});
    if (back) { tg.BackButton.onClick(back); tg.BackButton.show(); } else tg.BackButton.hide();
  }
  return screenId;
}
const top_ = (back, ...right) => h('div.top', null,
  back && !inTg && h('button.link', { onclick: back }, 'Назад'), back && h('span.grow'), right);

function home() {
  const major = Object.keys(S.deck).filter(k => k.startsWith('major'));
  const ring = [18, 17, 19, 21, 10, 6, 2, 9, 0].map(i => ({ id: major[i] }));       // карты карусели
  const wheelCards = ring.map(c => { const el = card(c, true); el.querySelector('.back').remove(); el.append(h('i.shade')); return el; });
  const wheel = h('div.wheel', { tabIndex: 0, role: 'group', ariaLabel: 'Карусель карт. Стрелки листают, Enter открывает карту' }, wheelCards);
  const status = h('p.status'), price = h('p');
  const paint = () => {
    const { me } = S;
    status.textContent = me.credits ? `Доступно раскладов: ${me.credits + (me.free ? 1 : 0)}`
      : me.free ? 'Сегодня один расклад бесплатно' : `Сейчас ${me.price} ⭐, бесплатно с 00:00 по Москве`;
    price.textContent = `Каждый следующий стоит ${me.price} ⭐. Купленный расклад не сгорает.`;
  };
  paint();
  show(null,
    top_(null, S.tasks.length && h('button.link.tasks-link', { onclick: tasks_ }, 'Задания', todo() && h('span.badge', { ariaLabel: `доступно наград: ${todo()}` }, todo())), h('span.grow'), S.me.admin && h('button.link', { onclick: admin }, 'Админка'), h('button.link', { onclick: history_ }, 'Мои расклады')),
    h('div.wheel-box', null, wheel, S.me.year.on && giftButton()),
    h('div.hello', null, h('h1', null, 'Что я умею'), h('p', null, 'Задай вопрос, вытяни карты и получи толкование под свою ситуацию.')),
    h('div.spreads', null, Object.entries(S.spreads).map(([id, s]) =>
      h('button.spread', { onclick: () => { draft.spread = id; ask(); } }, mini(id),
        h('div', null, h('h3', null, s.title), h('p', null, s.about))))),
    h('div.facts', null,
      h('div', null, h('h3', null, 'Один расклад в день бесплатно'), price),
      h('div', null, h('h3', null, 'Карты выбирает случай'), h('p', null, 'Колода из 78 карт перемешивается заново перед каждым раскладом. Нейросеть только толкует то, что выпало.')),
      h('p.small', null, 'Расклады носят развлекательный характер и не заменяют консультацию специалиста.')),
    h('div.dock', null, status,
      h('button.gold', { onclick: ask }, 'Сделать расклад')));
  Motion.carousel(wheel, wheelCards, 1, i => zoom(ring[i]));
  celebrate();
  repaint = paint;
  quietRefresh();
}

function ask() {
  const field = h('textarea', { id: 'question', maxLength: 500, value: draft.question, placeholder: 'Например: что ждёт меня на новой работе?',
    oninput: e => { draft.question = e.target.value; } });
  const qBox = h('div', null, h('label', { htmlFor: 'question' }, 'Твой вопрос'), field,
    h('div.hints', null, HINTS.map(t => h('button', { onclick: () => { field.value = draft.question = t; } }, t))));
  const about = h('p.dim');
  const go = h('button.gold', { onclick: () => start(go) }, 'Сделать расклад');
  const terms = h('p.small.dim', { hidden: true, style: 'text-align:center;margin-bottom:8px' }, 'Оплачивая, ты принимаешь условия. Они в боте по команде /terms');
  const paint = () => {
    go.textContent = canRead() ? 'Сделать расклад' : `Сделать расклад за ${S.me.price} ⭐`;
    terms.hidden = !!canRead();
  };
  const buttons = Object.entries(S.spreads).map(([id, s]) => h('button', { onclick: () => { draft.spread = id; sync(); } }, mini(id), s.title));
  function sync() {
    Object.keys(S.spreads).forEach((id, i) => buttons[i].setAttribute('aria-pressed', id === draft.spread));
    about.textContent = S.spreads[draft.spread].about;
    qBox.hidden = !S.spreads[draft.spread].question;
  }
  sync();
  show(home, top_(home), h('h1', null, 'Новый расклад'), h('div.pick', null, buttons), about, h('div', { style: 'height:20px' }), qBox, h('div.dock', null, terms, go));
  repaint = paint;
  refresh().catch(paint);                // цену показываем только по свежему балансу
}

async function start(btn) {
  const s = S.spreads[draft.spread];
  if (s.question && draft.question.trim().length < 3) {
    toast('Напиши вопрос, хотя бы пару слов.');
    return document.getElementById('question').focus();
  }
  btn.disabled = true;
  try {
    let r;
    try { r = await create(); }
    catch (e) {
      if (e.code !== 'payment') throw e;
      const expected = canRead();        // кнопка обещала бесплатно, а расклад уже потрачен, например на другом устройстве
      await refresh();
      if (expected && !canRead()) return toast(`Бесплатные расклады закончились. Следующий стоит ${S.me.price} ⭐.`);
      if (!await pay()) return;
      r = await create();
    }
    draft.question = '';
    reading(r, true);
  } catch (e) { toast(e.message || 'Что-то пошло не так. Попробуй ещё раз.'); console.error(e); }
  finally {
    btn.disabled = false;
    refresh().catch(() => {});
  }
}
const create = () => api('/readings', { spread: draft.spread, question: S.spreads[draft.spread].question ? draft.question : '' });

// Открывает счёт в Stars и ждёт, пока бот зачислит оплату
async function pay() {
  if (canRead()) return true;            // расклад уже есть, платить не за что
  const had = S.me.credits;
  const { link, available } = await api('/invoice', {});
  if (available) return true;
  if (link) {
    const status = await new Promise(res => tg.openInvoice(link, res));
    if (status === 'cancelled') return false;
    if (status === 'failed') throw { message: 'Оплата не прошла, звёзды не списаны.' };
  }
  for (let i = 0; i < 15; i++) {
    S.me = await api('/me');
    if (S.me.credits > had) return true;
    await new Promise(r => setTimeout(r, 1000));
  }
  throw { message: 'Оплата ещё обрабатывается. Расклад появится на главном экране через минуту.' };
}

/* ---------- стол ---------- */
function slots(n) {
  if (n === 1) return [[50, 118, 196]];
  if (n === 3) return [[18.5, 190, 112], [50, 190, 112], [81.5, 190, 112]];
  return [[20, 96, 104], [50, 96, 104], [80, 96, 104], [35, 272, 104], [65, 272, 104]];
}
// Готовое видео с руками из assets/video/hands.mp4. Нет видео или оно не запустилось: тасуем рисованную колоду
async function handsVideo(stage) {
  const { video, deal_at = 2.2 } = S.scene;
  if (!video || calm) return false;
  const v = h('video', { src: video, muted: true, playsInline: true, preload: 'auto' });
  v.setAttribute('playsinline', '');
  stage.prepend(v);
  const ok = await Promise.race([
    (async () => { await v.play(); while (v.currentTime < deal_at && !v.ended) await sleep(50); return true; })().catch(() => false),
    sleep(deal_at * 1000 + 6000).then(() => false)]);
  if (!ok) v.remove();
  return ok;
}
async function reading(r, animate) {
  if (r.spread === 'year') return year(r, false, history_);
  const n = r.cards.length;
  const cards = r.cards.map((c, i) => {
    const el = card(c, !animate), [x, y, w] = slots(n)[i];
    el.style.cssText = `--x:${x}%;--y:${y}px;--w:${n === 1 ? w + 'px' : `min(${w}px,29vw)`}`;
    el.classList.toggle('wait0', animate);
    el.role = 'button'; el.tabIndex = 0; el.ariaLabel = nameOf(c);
    if (animate) el.dataset.locked = 1;
    Motion.hold(el, isMajor(c), () => zoom(c));
    return el;
  });
  const stage = h('div.stage', null, cards);
  const { from_x = 50, from_y = 20, deal_step = .45 } = S.scene;
  stage.style.setProperty('--fx', from_x + '%');
  stage.style.setProperty('--fy', from_y + '%');
  const [up, cut] = { 1: [96, 100], 3: [166, 236], 5: [72, 72] }[n];   // насколько поднять карты и укоротить стол
  stage.style.setProperty('--up', up + 'px');
  stage.style.setProperty('--cut', cut + 'px');
  const out = h('div.reading');
  const id = show(animate ? home : history_, top_(animate ? home : history_),
    h('p.asked', null, r.question || S.spreads[r.spread].title), stage, out);

  // Толкование запрашиваем сразу: пока идёт анимация, нейросеть уже пишет
  const text = r.result ? Promise.resolve(r) : api(`/readings/${r.id}/interpret`, {});
  text.catch(() => {});
  if (animate) {
    if (!await handsVideo(stage)) {
      const deck = h('div.deck', null, Array.from({ length: 6 }, () => card(null)));
      stage.prepend(deck);
      await sleep(1900);
    }
    for (const el of cards) { el.classList.remove('wait0'); buzz('light'); await sleep(deal_step * 1000); }
    await sleep(450);
    stage.classList.add('done');
    for (const el of cards) { el.classList.add('open'); buzz('medium'); await sleep(420); }
    await sleep(500);
    for (const el of cards) delete el.dataset.locked;
  } else stage.classList.add('done');
  if (id === screenId) fill(out, r, text, id);
}
async function fill(out, r, text, id) {
  out.replaceChildren(h('p.think', null, 'Читаю карты…'));
  try {
    const { result } = await text;
    if (id !== screenId) return;
    out.replaceChildren(
      ...r.cards.map((c, i) => h('div', null, h('span.pos', null, S.spreads[r.spread].positions[i]), h('h3', null, nameOf(c)),
        result.cards[i] && h('p', null, result.cards[i]))),
      h('div.total', null, h('h2', null, 'Общий смысл'), h('p', null, result.summary)),
      shareBox(r),
      h('button.gold', { onclick: ask }, 'Новый расклад'));
  } catch (e) {
    if (id !== screenId) return;
    out.replaceChildren(h('div.fail', null, h('p', null, e.message || 'Толкование не пришло.'),
      h('button.line', { onclick: () => fill(out, r, api(`/readings/${r.id}/interpret`, {}), id) }, 'Получить толкование')));
  }
}

/* ---------- новогодний подарок: расклад на год ---------- */
const GIFT = `<svg viewBox="0 0 132 104" aria-hidden="true"><defs>
  <linearGradient id="g-cloud" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8d56d6"/><stop offset=".55" stop-color="#5b2e91"/><stop offset="1" stop-color="#34165e"/></linearGradient>
  <linearGradient id="g-gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff0c2"/><stop offset=".45" stop-color="#e3b95b"/><stop offset="1" stop-color="#a8731f"/></linearGradient>
  <linearGradient id="g-box" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a1a6b"/><stop offset="1" stop-color="#1f0d38"/></linearGradient></defs>
  <path d="M33 94C16 94 5 83 5 69c0-13 9-22 21-24C27 27 41 14 58 14c13 0 24 7 30 18 3-1 6-2 9-2 13 0 23 9 24 21 5 4 7 10 7 17 0 15-11 26-27 26z" fill="url(#g-cloud)" stroke="url(#g-gold)" stroke-width="2.4"/>
  <path d="M20 58c3-6 8-9 14-9M42 32c4-6 10-9 17-9" fill="none" stroke="#e9d6ff" stroke-width="3" stroke-linecap="round" opacity=".6"/>
  <g class="box"><path d="M44 58h46v24a4 4 0 0 1-4 4H48a4 4 0 0 1-4-4z" fill="url(#g-box)" stroke="url(#g-gold)" stroke-width="2"/><path d="M62 58h10v28H62z" fill="url(#g-gold)"/>
  <g class="lid"><rect x="40" y="47" width="54" height="13" rx="3" fill="#4b2487" stroke="url(#g-gold)" stroke-width="2"/><path d="M61 47h12v13H61z" fill="url(#g-gold)"/>
  <path d="M67 46c-4-13-22-15-21-5 1 6 13 6 21 5zm0 0c4-13 22-15 21-5-1 6-13 6-21 5z" fill="#2a1148" stroke="url(#g-gold)" stroke-width="3" stroke-linejoin="round"/></g></g></svg>`;
const LOCK = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10.5" width="14" height="10" rx="2.5" fill="#241003"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" fill="none" stroke="#241003" stroke-width="2.2"/></svg>';

function giftButton() {
  const b = h('button.gift', { ariaLabel: 'Подарок: расклад на 2027 год', onclick: () => openGift(b) });
  b.innerHTML = GIFT + '<i class="spark"></i><i class="spark"></i><i class="spark"></i>';
  b.append(h('span', null, S.me.year.paid ? 'Мой 2027' : 'Подарок'));
  return b;
}
async function openGift(btn) {
  if (btn) { btn.disabled = true; btn.classList.add('opening'); buzz('medium'); }
  try {
    const first = !S.me.year.opened;
    const [r] = await Promise.all([api('/year', {}), btn && sleep(450)]);
    S.me.year.opened = true;
    if (!btn || btn.isConnected) year(r, first, home);
  } catch (e) {
    toast(e.message || 'Подарок не открылся. Попробуй ещё раз.');
    if (btn) { btn.disabled = false; btn.classList.remove('opening'); }
  }
}

// r.cards: у закрытых месяцев карты нет, сервер её до оплаты не присылает
async function year(r, animate, back) {
  const grid = h('div.year'), out = h('div.reading');
  const terms = h('p.small.dim', { style: 'text-align:center;margin-bottom:8px' }, 'Оплачивая, ты принимаешь условия. Они в боте по команде /terms');
  const buy = h('button.gold', { onclick: purchase }), dock = !r.paid && h('div.dock', null, terms, buy);
  const cells = r.cards.map((c, i) => {
    const cell = h('div.month', { style: `--i:${i}` });
    place(cell, c, !animate);
    return cell;
  });
  grid.append(...cells);
  grid.classList.toggle('deal', !!animate);
  // Январь бесплатный, поэтому он наверху целиком, а не под сеткой закрытых карт
  const janText = h('div'), janCard = card(r.cards[0], !animate);
  const jan = h('div.month-text.first', null, janCard, h('div', null, h('h2', null, 'Январь'), h('h3', null, nameOf(r.cards[0])), janText));
  const id = show(back, top_(back), h('h1', null, 'Твой 2027 год'),
    h('p.dim', { style: 'margin-top:8px' }, '12 карт, по одной на каждый месяц.'), jan, grid, out, dock);
  const paint = () => { buy.textContent = `Открыть весь год за ${S.me.year.price} ⭐`; };
  if (!r.paid) { paint(); repaint = paint; quietRefresh(); }

  function place(cell, c, open) {
    const el = card(c.locked ? null : c, open && !c.locked);
    if (c.locked) {
      const lock = h('i.lock'); lock.innerHTML = LOCK;
      el.append(lock);
      el.onclick = () => { el.classList.remove('no'); void el.offsetWidth; el.classList.add('no'); buzz('light'); toast(`${c.position} откроется вместе со всем годом.`); };
    } else {
      el.role = 'button'; el.tabIndex = 0; el.ariaLabel = `${c.position}: ${nameOf(c)}`;
      Motion.hold(el, isMajor(c), () => zoom(c));
    }
    cell.replaceChildren(el, h('span', null, c.position));
    return el;
  }
  const block = (c, text) => h('div.month-text', null, card(c, true),
    h('div', null, h('h2', null, c.position), h('h3', null, nameOf(c)), h('p', null, text)));

  function draw() {
    if (r.first) janText.replaceChildren(...[r.first.text, r.first.step].filter(Boolean).map(t => h('p', null, t)));
    out.replaceChildren(...[...(r.months ? r.cards.slice(1).map((c, i) => block(c, r.months.cards[i])) : []),
      r.months && h('div.total', null, h('h2', null, 'Главное в твоём году'), h('p', null, r.months.summary)),
      !r.paid && h('div.total', null, h('h2', null, 'Остальные 11 месяцев'), h('p', null, 'Карты уже выпали и лежат на столе. Откроются именно они, с толкованием каждого месяца и общим смыслом года.')),
      r.first && shareBox(r)].filter(Boolean));
  }
  // Толкует то, чего не хватает: январь или, после оплаты, весь год
  let turn = 0;
  async function load() {
    const my = ++turn, alive = () => my === turn && id === screenId;
    draw();
    if (r.first && (!r.paid || r.months)) return;
    const wait = h('p.think', null, r.first ? 'Читаю карты на весь год. Это займёт до минуты…' : 'Читаю твой январь…');
    r.first ? out.prepend(wait) : janText.replaceChildren(wait);
    try {
      const got = await api(`/readings/${r.id}/interpret`, {});
      if (!alive()) return;
      r = got; draw();
    } catch (e) {
      if (alive()) wait.replaceWith(h('div.fail', null, h('p', null, e.message || 'Толкование не пришло.'), h('button.line', { onclick: load }, 'Получить толкование')));
    }
  }

  async function purchase() {
    buy.disabled = true;
    try {
      const { link, available } = await api('/year/invoice', {});
      if (link && !available) {
        const status = await new Promise(res => tg.openInvoice(link, res));
        if (status === 'cancelled') return;
        if (status === 'failed') throw { message: 'Оплата не прошла, звёзды не списаны.' };
      }
      let got;
      for (let i = 0; i < 15 && !got?.paid; i++) {
        if (i) await new Promise(res => setTimeout(res, 1000));
        got = await api('/year', {}).catch(() => null);
      }
      if (!got?.paid) throw { message: 'Оплата ещё обрабатывается. Месяцы откроются через минуту, зайди в подарок снова.' };
      S.me.year.paid = true;
      if (id !== screenId) return;
      r = got; repaint = null;
      dock.remove(); dockSize.disconnect(); $app.style.paddingBottom = '40px';
      load();
      grid.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'center' });
      for (let i = 1; i < cells.length && id === screenId; i++) {
        const el = place(cells[i], r.cards[i], false);
        await sleep(60); el.classList.add('open'); buzz('light'); await sleep(200);
      }
    } catch (e) { toast(e.message || 'Что-то пошло не так. Попробуй ещё раз.'); console.error(e); }
    finally { buy.disabled = false; }
  }

  load();
  if (animate) { await sleep(1500); if (id === screenId) { janCard.classList.add('open'); cells[0].firstChild.classList.add('open'); buzz('medium'); } }
}

/* ---------- поделиться ---------- */
function shareBox(r) {
  const show = h('input', { type: 'checkbox', id: 'show-question' });
  const btn = h('button.line.wide', { onclick: () => share(r, show.checked, btn) }, 'Поделиться');
  return h('div.share', null, btn, r.question && h('label.check', { htmlFor: 'show-question' }, show, 'Показать мой вопрос'));
}
// Запасной способ для старых версий Telegram: обычный выбор чата со ссылкой на бота
function shareLink() {
  if (!inTg || !S.share_link) return toast('Поделиться можно из Telegram.');
  tg.openTelegramLink('https://t.me/share/url?url=' + encodeURIComponent(S.share_link)
    + '&text=' + encodeURIComponent('Я сделал расклад таро в этом боте. Попробуй и ты, один расклад в день бесплатно.'));
}
async function share(r, showQuestion, btn) {
  if (!inTg || !tg.isVersionAtLeast('8.0')) return shareLink();
  btn.disabled = true; btn.textContent = 'Готовлю картинку…';
  try {
    const { id } = await api(`/readings/${r.id}/share`, { show_question: showQuestion });
    tg.shareMessage(id, sent => sent && toast('Расклад отправлен'));
  } catch (e) {
    console.error(e);
    e.code === 'share' ? shareLink() : toast(e.message || 'Не получилось поделиться. Попробуй ещё раз.');
  } finally { btn.disabled = false; btn.textContent = 'Поделиться'; }
}

/* ---------- история ---------- */
async function history_() {
  const list = h('div.list'), more = h('button.line', { hidden: true, onclick: () => load() }, 'Показать ещё');
  const id = show(home, top_(home), h('h1', null, 'Мои расклады'), list, more);
  let last = 0;
  async function load() {
    try {
      const rows = await api('/readings?before=' + last);
      if (id !== screenId) return;
      if (!rows.length && !last) return list.replaceChildren(h('div.empty', null, h('p.dim', null, 'Здесь появятся твои расклады.'), h('button.gold', { onclick: ask }, 'Сделать расклад')));
      list.append(...rows.map(r => h('button.item', { onclick: () => reading(r, false) },
        h('div.thumbs', null, r.cards.slice(0, 5).map(c => c.locked ? card(null) : card(c, true))),
        h('div', null, h('b', null, r.question || titleOf(r)),
          h('span.small.dim', null, new Date(r.created).toLocaleDateString('ru', { day: 'numeric', month: 'long' }), r.question ? ', ' + titleOf(r).toLowerCase() : r.spread === 'year' && !r.paid ? ', открыт январь' : '')))));
      last = rows.at(-1)?.id || last;
      more.hidden = rows.length < 20;
    } catch (e) { toast(e.message); more.hidden = false; }
  }
  load();
}

/* ---------- задания ---------- */
const plural = (n, one, few, many) => n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many;
const readings = n => `${n} ${plural(n, 'расклад', 'расклада', 'раскладов')}`;
const todo = () => S.tasks.filter(t => !t.done).length;
const TASKS = {
  invite: { title: 'Пригласи друга', about: 'Отправь другу ссылку. Награда придёт, когда он впервые зайдёт в бота и сделает расклад.', each: 'за каждого друга',
    progress: t => `${t.progress} из ${t.goal} в этом месяце`, done: 'Лимит на этот месяц набран', act: 'Пригласить', news: 'Твой друг сделал расклад' },
  subscribe: { title: 'Подпишись на канал', about: 'Подпишись и нажми «Проверить».', each: 'один раз', progress: () => '', done: 'Выполнено', act: 'Открыть канал', news: 'Спасибо за подписку' },
  streak: { title: 'Заходи каждый день', about: 'Открывай приложение без пропусков. Пропустишь день, и серия начнётся заново.', each: 'за каждую серию',
    progress: t => `${t.progress} из ${t.goal} ${plural(t.goal, 'дня', 'дней', 'дней')}`, done: 'Серия собрана, завтра начнётся новая', news: 'Серия дней собрана' },
  share: { title: 'Поделись раскладом', about: 'Отправь другу свой расклад. Награда придёт, когда кто-то новый зайдёт в бота по кнопке из этого сообщения.', each: 'за каждого, кто зашёл',
    progress: t => `${t.progress} из ${t.goal} в этом месяце`, done: 'Лимит на этот месяц набран', act: 'Выбрать расклад', news: 'По твоему раскладу пришёл новый человек' },
};
function openLink(url) { inTg ? tg.openTelegramLink(url) : toast('Это работает внутри Telegram.'); }
const taskActions = {
  invite: () => S.invite_link ? openLink('https://t.me/share/url?url=' + encodeURIComponent(S.invite_link) + '&text=' + encodeURIComponent('Держи бота с раскладами таро. Один расклад в день бесплатно.')) : toast('Ссылка пока не готова. Открой приложение заново из бота.'),
  subscribe: t => openLink('https://t.me/' + t.channel.slice(1)),
  share: () => history_(),
};
function takeTasks(d) { S.tasks = d.tasks; S.me = d.me; S.news = [...(S.news || []), ...d.news]; }

async function tasks_() {
  const list = h('div.tasks');
  const id = show(home, top_(home), h('h1', null, 'Задания'), h('p.dim', { style: 'margin:8px 0 18px' }, 'Выполняй и получай бесплатные расклады. Они не сгорают.'), list);
  const draw = () => list.replaceChildren(...S.tasks.map(row));
  function row(t) {
    const T = TASKS[t.id];
    const check = t.id === 'subscribe' && !t.done && h('button.line', { onclick: async () => {
      check.disabled = true;
      try { takeTasks(await api('/tasks/subscribe/check', {})); if (id === screenId) { draw(); celebrate(); } } catch (e) { toast(e.message); }
      check.disabled = false;
    } }, 'Проверить');
    const meter = t.id === 'subscribe' ? null
      : t.goal <= 10 ? h('div.pips', { ariaHidden: 'true' }, Array.from({ length: t.goal }, (_, i) => h('i' + (i < t.progress ? '.on' : ''))))
      : h('div.bar', { ariaHidden: 'true' }, h('i', { style: `width:${t.progress / t.goal * 100}%` }));
    return h('section.task' + (t.done ? '.done' : ''), null,
      h('div.task-head', null, h('h3', null, T.title), h('b.gain', null, '+' + readings(t.reward))),
      h('p', null, T.about, ' ', h('span.each', null, `Награда ${T.each}.`)),
      meter, h('p.small.state', null, t.done ? T.done : T.progress(t)),
      !t.done && T.act && h('div.row', null, h('button.line', { onclick: () => taskActions[t.id](t) }, t.id === 'subscribe' ? 'Открыть ' + t.channel : T.act), check));
  }
  draw();
  try { takeTasks(await api('/tasks')); if (id === screenId) { draw(); celebrate(); } } catch (e) { toast(e.message); }
}

// Уведомление о награде: карта вылетает, переворачивается и показывает, сколько раскладов начислено
let awardT;
function celebrate() {
  const news = S.news || []; S.news = [];
  if (!news.length) return;
  const sum = news.reduce((a, n) => a + n.amount, 0);
  document.querySelector('.award')?.remove(); clearTimeout(awardT);
  const c = card({ id: 'major_17_star' });
  const box = h('div.award', { role: 'status' }, h('div.award-card', null, c), h('div', null, h('h2', null, '+' + readings(sum)),
    h('p', null, news.map(n => TASKS[n.task].news + (n.count > 1 ? ` (${n.count})` : '')).join('. '))));
  const close = () => { clearTimeout(awardT); box.classList.add('bye'); setTimeout(() => box.remove(), 350); };
  box.onclick = close;
  document.body.append(box);
  setTimeout(() => c.classList.add('open'), 450);
  if (inTg && tg.isVersionAtLeast('6.1')) tg.HapticFeedback.notificationOccurred('success');
  awardT = setTimeout(close, 4500);
}

// Текст поста с сервера: переносим только жирный, ссылку и спойлер, остальное вставляем как текст
function postText(html) {
  const out = h('div.post-text');
  const copy = (from, to) => from.childNodes.forEach(n => {
    if (n.nodeType === 3) return to.append(n.data);
    const tag = { B: 'b', A: 'u', 'TG-SPOILER': 'span.spoiler' }[n.nodeName], el = tag ? h(tag) : to;
    copy(n, el); if (tag) to.append(el);
  });
  copy(new DOMParser().parseFromString(html, 'text/html').body, out);
  return out;
}

/* ---------- админка ---------- */
async function admin() {
  const id = show(home, top_(home), h('p.wait', null, 'Загружаю…'));
  let st;
  try { st = await api('/admin/stats'); } catch (e) { toast(e.message); return home(); }
  if (id !== screenId) return;
  const num = (v, t) => h('div', null, h('b', null, v.toLocaleString('ru')), h('span.small.dim', null, t));
  const price = h('input', { id: 'price', type: 'number', min: 1, max: 10000, value: st.price, inputMode: 'numeric' });
  const savePrice = async () => {
    const v = Number(price.value);
    if (!Number.isInteger(v) || v < 1 || v > 10000) return toast('Цена от 1 до 10 000 звёзд, целым числом.');
    try { S.me.price = (await api('/admin/price', { price: v })).price; toast(`Цена сохранена: ${v} ⭐`); } catch (e) { toast(e.message); }
  };
  // Подарок «Расклад на год»: цена, показ кнопки и сколько людей дошло до оплаты
  const giftBox = h('div.panel');
  function drawGift(y) {
    const cost = h('input', { id: 'year-price', type: 'number', min: 1, max: 10000, value: y.price, inputMode: 'numeric' });
    const on = h('input', { type: 'checkbox', id: 'year-on', checked: y.on });
    const save = h('button.line.wide', { onclick: async () => {
      const v = Number(cost.value);
      if (!Number.isInteger(v) || v < 1 || v > 10000) return toast('Цена от 1 до 10 000 звёзд, целым числом.');
      save.disabled = true;
      try { const d = await api('/admin/year', { price: v, on: on.checked }); Object.assign(S.me.year, { price: d.price, on: d.on }); drawGift(d); toast('Подарок сохранён'); } catch (e) { toast(e.message); }
      save.disabled = false;
    } }, 'Сохранить подарок');
    giftBox.replaceChildren(h('div.nums.three', null, num(y.opened, 'Открыли'), num(y.paid, 'Оплатили'), num(y.stars, 'Звёзд')),
      h('label', { htmlFor: 'year-price' }, 'Цена годового расклада в звёздах'), h('div', { style: 'height:8px' }), cost,
      h('label.check.left', { htmlFor: 'year-on' }, on, 'Показывать подарок на главном экране'), save);
  }
  drawGift(st.year);
  const rub = v => v.toLocaleString('ru', { minimumFractionDigits: 2, maximumFractionDigits: v && v < 1 ? 4 : 2 }) + ' ₽';
  const money = h('div.panel');
  function drawMoney(m) {
    const row = (t, p) => h('tr', null, h('th', { scope: 'row' }, t), h('td', null, p.stars.toLocaleString('ru') + ' ⭐'), h('td', null, rub(p.rub)));
    const a = m.all;
    money.replaceChildren(h('table', null,
      h('thead', null, h('tr', null, h('td'), h('th', { scope: 'col' }, 'Доход'), h('th', { scope: 'col' }, 'Нейросеть'))),
      h('tbody', null, row('Сегодня', m.today), row('30 дней', m.month), row('Всё время', a))),
      h('p.small.dim', null, a.readings ? `Одно толкование в среднем: ${rub((a.rub - a.posts_rub) / a.readings)}. Посты в канал: ${rub(a.posts_rub)}. Токенов: ${a.tokens_in.toLocaleString('ru')} на входе, ${a.tokens_out.toLocaleString('ru')} на выходе.` : 'Расходы появятся после первого нового толкования.'),
      ...(a.estimated ? [h('p.small.dim', null, `Запросов без точной суммы от ProxyAPI: ${a.estimated}. Они посчитаны по ценам за токены ниже.`)] : []),
      balance);
  }
  const balance = h('p.small.dim');
  drawMoney(st.money);
  api('/admin/balance').then(b => { balance.textContent = b.error ? 'Баланс ProxyAPI: ' + b.error : b.balance == null ? '' : `Баланс ProxyAPI: ${rub(b.balance)}`; }).catch(() => {});
  const tokenField = (id, v) => h('input', { id, type: 'text', inputMode: 'decimal', value: String(v).replace('.', ',') });
  const tin = tokenField('token-in', st.token_prices.input), tout = tokenField('token-out', st.token_prices.output);
  const saveTokens = async () => {
    const [input, output] = [tin, tout].map(f => f.value.trim() === '' ? NaN : Number(f.value.trim().replace(',', '.')));
    if (![input, output].every(v => v >= 0 && v <= 100000)) return toast('Впиши цены числом, например 26 или 1,3.');
    try { drawMoney((await api('/admin/token-prices', { input, output })).money); toast('Цены за токены сохранены'); } catch (e) { toast(e.message); }
  };
  const taskBox = h('div.panel', null, h('p.dim', null, 'Загружаю…'));
  api('/admin/tasks').then(drawTasks).catch(e => taskBox.replaceChildren(h('p.dim', null, e.message)));
  function drawTasks({ conf, stats }) {
    const limits = { invite: 'Лимит в месяц', streak: 'Дней подряд', share: 'Лимит в месяц' };
    const num = (id, v, max) => h('input', { id, type: 'number', min: 1, max, value: v, inputMode: 'numeric' });
    const f = {}, given = Object.values(stats).reduce((a, s) => a + s.given, 0);
    const channel = h('input', { id: 'task-channel', type: 'text', value: conf.channel, placeholder: '@username', autocapitalize: 'off', spellcheck: false });
    const blocks = Object.keys(TASKS).map(t => {
      f[t] = { on: h('input', { type: 'checkbox', id: `on-${t}`, checked: !!conf[t].on }), reward: num(`reward-${t}`, conf[t].reward, 50), limit: num(`limit-${t}`, conf[t].limit, 1000) };
      return h('div.task-conf', null, h('label.check', { htmlFor: `on-${t}` }, f[t].on, TASKS[t].title),
        h('p.small.dim', null, `Выполнено: ${stats[t].done}. Выдано раскладов: ${stats[t].given}`),
        h('div.pair', null, h('label.small', { htmlFor: `reward-${t}` }, 'Награда, раскладов'), limits[t] ? h('label.small', { htmlFor: `limit-${t}` }, limits[t]) : h('label.small', { htmlFor: 'task-channel' }, 'Канал'),
          f[t].reward, limits[t] ? f[t].limit : channel));
    });
    const save = h('button.line.wide', { onclick: async () => {
      const body = { channel: channel.value };
      for (const t in f) {
        const reward = Number(f[t].reward.value), limit = Number(f[t].limit.value);
        if (!(Number.isInteger(reward) && reward >= 1 && reward <= 50 && Number.isInteger(limit) && limit >= 1 && limit <= 1000)) return toast(`«${TASKS[t].title}»: награда от 1 до 50, лимит от 1 до 1000.`);
        body[t] = { on: f[t].on.checked, reward, limit };
      }
      save.disabled = true;
      try { const d = await api('/admin/tasks', body); drawTasks(d); toast(d.problem || 'Задания сохранены'); api('/tasks').then(takeTasks).catch(() => {}); } catch (e) { toast(e.message); }
      save.disabled = false;
    } }, 'Сохранить задания');
    taskBox.replaceChildren(h('p', null, `Выдано бесплатно за задания: ${readings(given)}`), ...blocks, h('p.small.dim', null, 'Без канала задание «Подпишись» скрыто. Бот должен быть админом канала.'), save);
  }
  const postBox = h('div.panel', null, h('p.dim', null, 'Загружаю…'));
  api('/admin/posts').then(drawPosts).catch(e => postBox.replaceChildren(h('p.dim', null, e.message)));
  function drawPosts({ conf, error, came, today }) {
    const channel = h('input', { id: 'post-channel', type: 'text', value: conf.channel, placeholder: '@username', autocapitalize: 'off', spellcheck: false });
    const f = {}, rows = Object.entries(conf.slots).map(([id, s]) => {
      const on = h('input', { type: 'checkbox', id: `post-${id}-on`, checked: s.on });
      const time = h('input', { type: 'time', id: `post-${id}`, value: s.time, ariaLabel: `${s.title}: время` });
      f[id] = { on, time };
      return h('div.task-conf.slot', null, h('label.check', { htmlFor: on.id }, on, s.title), time);
    });
    const STATE = { sent: ['вышел', 'done'], planned: ['выйдет', ''], now: ['выходит', 'soon'], missed: ['не вышел', 'bad'], skip: ['с завтрашнего дня', 'off'], sending: ['проверь в канале', 'bad'] };
    const plan = h('div.plan', null, today.length ? today.map(p => h('div.plan-row.' + (STATE[p.state][1] || 'next'), null, h('b', null, p.time), h('span', null, p.title), h('span.small', null, STATE[p.state][0])))
      : h('p.dim', null, conf.channel ? 'Сегодня постов нет: ни один не включён.' : 'Впиши канал и включи посты, тогда здесь появится расписание.'));

    // Ручная публикация: выбрал рубрику, посмотрел, отправил
    const desk = h('div.desk');
    const picks = Object.entries(conf.slots).map(([kind, s]) => h('button.line', { onclick: () => prepare(kind) }, s.title));
    const lock = on => desk.parentNode?.querySelectorAll('.desk button, .picks button').forEach(b => { b.disabled = on; });
    async function prepare(kind) {
      desk.replaceChildren(h('p.think', { style: 'padding:24px 0' }, 'Готовлю пост…')); lock(true);
      try {
        const d = await api('/admin/posts/draft', { kind });
        const act = (to_me, done) => async () => {
          lock(true);
          try { const v = await api('/admin/posts/send', { id: d.id, to_me }); toast(done); if (!to_me) return drawPosts(v); }
          catch (e) { toast(e.message); }
          lock(false);
        };
        desk.replaceChildren(h('img', { src: d.image, alt: 'Картинка поста' }), postText(d.text),
          h('p.small.dim', null, d.replaces ? `Выйдет вместо запланированного на ${d.replaces}, второй раз сегодня эта рубрика не повторится.` : 'Выйдет дополнительно, расписание не изменится.'),
          h('button.gold', { onclick: act(false, 'Пост опубликован') }, 'Опубликовать сейчас'),
          h('div.row.wrap', null, h('button.line', { onclick: () => prepare(kind) }, 'Другой вариант'), h('button.line', { onclick: act(true, 'Пост пришёл тебе в чат с ботом') }, 'Прислать мне')));
      } catch (e) { desk.replaceChildren(h('p.dim', null, e.message)); }
      lock(false);
    }
    const save = h('button.line.wide', { onclick: async () => {
      save.disabled = true;
      try {
        const d = await api('/admin/posts', { channel: channel.value, slots: Object.fromEntries(Object.entries(f).map(([k, s]) => [k, { on: s.on.checked, time: s.time.value }])) });
        drawPosts(d); toast(d.problem || 'Автопосты сохранены');
      } catch (e) { toast(e.message); }
      save.disabled = false;
    } }, 'Сохранить автопосты');
    postBox.replaceChildren(...[h('h3', null, 'Сегодня'), plan, error && h('p.small.err', null, error),
      h('h3', null, 'Выложить самому'), h('div.row.wrap.picks', null, picks), desk,
      h('h3', null, 'Расписание'), h('label', { htmlFor: channel.id }, 'Канал или группа'), h('div', { style: 'height:8px' }), channel, ...rows,
      h('p.small.dim', null, 'Время московское. В канале бот должен быть админом с правом публикации.'), save,
      h('p.small.dim', { style: 'margin-top:14px' }, `Новых людей из канала: ${came}`)].filter(Boolean));
  }
  const people = h('div'), more = h('button.line', { hidden: true, onclick: () => find(true) }, 'Показать ещё');
  let t, offset = 0, seq = 0;
  const q = h('input', { id: 'find', type: 'search', placeholder: 'Имя, @username или ID', ariaLabel: 'Найти пользователя',
    oninput: () => { clearTimeout(t); t = setTimeout(find, 300); } });
  async function find(next) {
    if (next !== true) offset = 0;
    const my = ++seq;
    try {
      const rows = await api(`/admin/users?q=${encodeURIComponent(q.value)}&offset=${offset}`);
      if (my !== seq) return;
      if (!offset) people.replaceChildren(...(rows.length ? [] : [h('p.dim', { style: 'padding:14px 0' }, 'Никого не нашлось.')]));
      people.append(...rows.map(person));
      offset += rows.length; more.hidden = rows.length < 30;
    } catch (e) { toast(e.message); }
  }
  function person(u) {
    const info = h('span.small.dim'), draw = () => { info.textContent = `Раскладов: ${u.readings}. Привёл: ${u.invited}. Потрачено: ${u.stars} ⭐. На счету: ${u.credits}`; };
    draw();
    const give = h('button.line', { onclick: async () => {
      give.disabled = true;
      try { u.credits = (await api('/admin/grant', { user_id: u.id, amount: 1 })).credits; draw(); toast('Расклад выдан'); } catch (e) { toast(e.message); }
      give.disabled = false;
    } }, 'Выдать расклад');
    return h('div.person', null, h('div', null, h('div', null, u.name || u.id, u.username ? ` @${u.username}` : ''), info), give);
  }
  show(home, top_(home), h('h1', null, 'Админка'),
    h('div.nums', null, num(st.payments, 'Оплаты'), num(st.readings, `Расклады, сегодня ${st.readings_today}`),
      num(st.users, `Пользователи, сегодня ${st.users_today}`), num(st.images, `Картинки карт из 78. Видео с руками: ${st.video ? 'есть' : 'нет'}`)),
    h('h2', { style: 'margin-bottom:12px' }, 'Доход и расход'), money,
    h('h2', { style: 'margin-bottom:12px' }, 'Цена'),
    h('div.panel', null, h('label', { htmlFor: 'price' }, 'Цена расклада в звёздах'), h('div.row', null, price, h('button.line', { onclick: savePrice }, 'Сохранить')),
      h('p.small.dim', { style: 'margin:18px 0 4px' }, 'Цены нейросети за 1 млн токенов в рублях, из прайса ProxyAPI'),
      h('div.pair', null, h('label', { htmlFor: 'token-in' }, 'Вход'), h('label', { htmlFor: 'token-out' }, 'Выход'), tin, tout),
      h('button.line.wide', { onclick: saveTokens, style: 'margin-top:10px' }, 'Сохранить цены токенов')),
    h('h2', { style: 'margin-bottom:12px' }, 'Подарок: расклад на год'), giftBox,
    h('h2', { style: 'margin-bottom:12px' }, 'Задания'), taskBox,
    h('h2', { style: 'margin-bottom:12px' }, 'Автопосты в канал'), postBox,
    h('h2', { style: 'margin-bottom:12px' }, 'Пользователи'), q, people, more);
  find();
}

/* ---------- запуск ---------- */
(function sky() {
  const el = document.getElementById('sky');
  for (let i = 0; i < 46; i++) {
    const s = Math.random() < .15 ? 3 : 1 + Math.random();
    el.append(h('i', { style: `left:${Math.random() * 100}%;top:${Math.random() * 100}%;width:${s}px;height:${s}px;opacity:${.3 + Math.random() * .6};animation-delay:-${Math.random() * 5}s;animation-duration:${3 + Math.random() * 5}s` }));
  }
})();
async function boot() {
  if (inTg) {
    tg.ready(); tg.expand();
    if (tg.isVersionAtLeast('6.1')) { tg.setHeaderColor('#2a1148'); tg.setBackgroundColor('#160828'); }
    if (tg.isVersionAtLeast('7.7')) tg.disableVerticalSwipes();
  }
  try {
    S = await api('/boot');
    const screen = new URLSearchParams(location.search).get('screen');
    if (screen === 'admin' && S.me.admin) return admin();
    home();
    if (screen === 'year') openGift();
  } catch (e) {
    $app.replaceChildren(h('div.empty', null, h('p', null, e.message || 'Не получилось загрузиться.'), h('button.gold', { onclick: boot }, 'Попробовать ещё раз')));
    console.error(e);
  }
}
boot();
