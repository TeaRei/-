// Рисованная колода. Показывается, пока в assets/cards нет картинки для карты.
const Cards = (() => {
  const G = '#e3b95b', P = '#f6e2ae';
  const ROMAN = ['0','I','II','III','IV','V','VI','VII','VIII','IX','X','XI','XII','XIII','XIV','XV','XVI','XVII','XVIII','XIX','XX','XXI'];
  const COURT = { 11: 'Паж', 12: 'Рыцарь', 13: 'Королева', 14: 'Король' };
  // Знаки мастей в квадрате 24x24 с центром в нуле
  const SUIT = {
    wands: '<path d="M0 12V-9M0-9c-3-1-4-3-3-5 2 0 3 1 3 3 0-2 1-3 3-3 1 2 0 4-3 5M0 0c-3 0-5-1-5-3 3 0 5 1 5 3M0 5c3 0 5-1 5-3-3 0-5 1-5 3"/>',
    cups: '<path d="M-8-10H8C8 0 5 3 0 3S-8 0-8-10zM0 3v6M-5 11c0-2 2-2 5-2s5 0 5 2zM-7-5H7"/>',
    swords: '<path d="M0-13l2 4V5H-2V-9zM-6 5H6M0 5v6M-2 12H2M0-8V3"/>',
    pentacles: '<circle r="11"/><circle r="8.6"/><path d="M0-8.4L4.9 6.8-8 -2.6H8L-4.9 6.8z"/>',
  };
  const PIPS = { 1:[[0,0,3]], 2:[[0,-26],[0,26]], 3:[[0,-36],[0,0],[0,36]], 4:[[-18,-26],[18,-26],[-18,26],[18,26]],
    5:[[-18,-32],[18,-32],[0,0],[-18,32],[18,32]], 6:[[-18,-36],[18,-36],[-18,0],[18,0],[-18,36],[18,36]],
    7:[[-18,-38],[18,-38],[0,-19],[-18,0],[18,0],[-18,38],[18,38]],
    8:[[-18,-42],[18,-42],[-18,-14],[18,-14],[-18,14],[18,14],[-18,42],[18,42]],
    9:[[-18,-42],[18,-42],[-18,-14],[18,-14],[0,0],[-18,14],[18,14],[-18,42],[18,42]],
    10:[[-18,-42],[18,-42],[0,-28],[-18,-14],[18,-14],[-18,14],[18,14],[0,28],[-18,42],[18,42]] };

  const pt = (r, a) => `${(r * Math.sin(a)).toFixed(1)} ${(-r * Math.cos(a)).toFixed(1)}`;
  const star = (n, r1, r2) => 'M' + Array.from({ length: n * 2 }, (_, i) => pt(i % 2 ? r2 : r1, Math.PI * i / n)).join('L') + 'z';
  const rays = (n, a, b) => Array.from({ length: n }, (_, i) => `M${pt(a, 2 * Math.PI * i / n)}L${pt(b, 2 * Math.PI * i / n)}`).join('');
  const esc = s => String(s).replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`);

  const svg = body => `<svg viewBox="0 0 120 180" aria-hidden="true"><rect width="120" height="180" fill="#2a1148"/>${body}</svg>`;
  const frame = `<rect x="7" y="7" width="106" height="166" rx="5" fill="none" stroke="${G}" stroke-width=".8" opacity=".7"/>`;

  function face(c) {
    let art, top = '';
    if (c.suit === 'major') {
      const n = 6 + (c.num * 5) % 11;
      art = `<circle r="43" fill="#3d1c66"/><path d="${star(n, 42, 24)}" fill="#5b2e91" stroke="${G}"/>
        <path d="${rays(n * 2, 45, 50)}" stroke="${G}"/><circle r="20" fill="#160828" stroke="${P}"/>
        <text y="${c.num === 17 || c.num === 18 ? 4.5 : 6}" text-anchor="middle" font-size="${[19, 19, 19, 17, 14][ROMAN[c.num].length - 1] || 12.5}" fill="${P}" class="f">${ROMAN[c.num]}</text>`;
    } else {
      const g = SUIT[c.suit], court = c.num > 10;
      const pips = court ? [[0, 14, 3]] : PIPS[c.num];
      top = court ? '' : `<text x="60" y="24" text-anchor="middle" font-size="13" fill="${P}" class="f">${c.num === 1 ? 'Туз' : c.num}</text>`;
      art = (court ? `<path d="M-20-32l-4-18 13 9 11-15 11 15 13-9-4 18z" fill="#5b2e91" stroke="${P}"/>` : c.num === 1 ? `<path d="${rays(24, 46, 52)}" stroke="${G}"/>` : '')
        + pips.map(([x, y, k = 1]) => `<g transform="translate(${x} ${y}) scale(${k})" fill="#4a2379" stroke="${G}" stroke-width="${1.1 / Math.sqrt(k)}" stroke-linejoin="round">${g}</g>`).join('');
    }
    const small = c.name.length > 14 ? 9.5 : 11.5;
    return svg(`${frame}${top}<g transform="translate(60 ${c.suit === 'major' ? 80 : 86})">${art}</g>
      <text x="60" y="162" text-anchor="middle" font-size="${small}" fill="${P}" class="f">${esc(c.name)}</text>`);
  }

  const back = svg(`${frame}<rect x="12" y="12" width="96" height="156" rx="3" fill="#3d1c66" stroke="${G}" stroke-width=".6"/>
    <g transform="translate(60 90)" stroke="${G}" fill="none"><path d="${rays(32, 34, 44)}" stroke-width=".8"/>
    <path d="${star(16, 33, 25)}" fill="#5b2e91"/><circle r="21" fill="#160828" stroke="${P}"/>
    <path d="M7-13a14 14 0 1 0 0 26a11 11 0 1 1 0-26z" fill="${G}" stroke="none"/><path d="${star(4, 5, 1.6)}" transform="translate(8 0)" fill="${P}" stroke="none"/></g>
    ${[[60, 28], [60, 152]].map(([x, y]) => `<path d="${star(8, 9, 3)}" transform="translate(${x} ${y})" fill="${G}"/>`).join('')}
    ${[[22, 22], [98, 22], [22, 158], [98, 158]].map(([x, y]) => `<path d="${star(4, 5, 1.5)}" transform="translate(${x} ${y})" fill="${G}"/>`).join('')}`);

  return { face, back };
})();
