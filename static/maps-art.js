/* Trees in Space: drawn art shared by /maps and the home page.
   mapArt(name): a "tactical map" (contour lines, the two bases, a zone), the same for a name every time.
   modeLook(mode) / modeIcon(mode): a color and an icon per game mode. rings(): the backdrop of a mode tile. */
const artNorm = s => String(s || "").toLowerCase().replace(/\s+/g, "");
// ---------- drawn art: a "tactical map" per map, the same every time (seeded by its name) ----------
function seedOf(s) { let h = 2166136261; for (const c of String(s)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; }
function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
  t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
let artN = 0;
function mapArt(name, cls = "", big = false) {
  const r = rng(seedOf(name)), W = 320, H = 180, id = "a" + (++artN);
  const hue = Math.floor(r() * 360), hue2 = (hue + 30 + r() * 80) % 360;
  const f = n => n.toFixed(1);
  let s = `<svg class="art ${cls}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid slice" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="${id}g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${hue} 45% 17%)"/><stop offset="1" stop-color="hsl(${hue2} 50% 9%)"/></linearGradient>
    <radialGradient id="${id}r" cx=".5" cy=".45" r=".7"><stop offset="0" stop-color="hsl(${hue} 70% 55%)" stop-opacity=".22"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient></defs>
    <rect width="${W}" height="${H}" fill="url(#${id}g)"/><rect width="${W}" height="${H}" fill="url(#${id}r)"/>
    <g stroke="hsl(${hue} 60% 80%)" stroke-opacity=".07" stroke-width="1">`;
  for (let x = 20; x < W; x += 20) s += `<path d="M${x} 0V${H}"/>`;
  for (let y = 20; y < H; y += 20) s += `<path d="M0 ${y}H${W}"/>`;
  s += `</g><g fill="none" stroke="hsl(${hue} 70% 78%)">`;
  const hills = 2 + Math.floor(r() * 3);
  for (let k = 0; k < hills; k++) {
    const cx = 40 + r() * (W - 80), cy = 30 + r() * (H - 60), base = 22 + r() * 40, rings = 4 + Math.floor(r() * 4);
    const ph = [r() * 6.3, r() * 6.3, r() * 6.3], amp = [.12 + r() * .12, .06 + r() * .1, .04 + r() * .06];
    for (let i = 1; i <= rings; i++) {
      const rad = base * i / rings, pts = [];
      for (let a = 0; a < 48; a++) {
        const t = a / 48 * Math.PI * 2;
        const q = rad * (1 + amp[0] * Math.sin(2 * t + ph[0]) + amp[1] * Math.sin(3 * t + ph[1]) + amp[2] * Math.sin(5 * t + ph[2]));
        pts.push(`${f(cx + q * Math.cos(t) * 1.35)} ${f(cy + q * Math.sin(t))}`);
      }
      s += `<path d="M${pts.join("L")}Z" stroke-opacity="${f(.1 + .32 * i / rings)}" stroke-width="${i === rings ? 1.4 : 1}"/>`;
    }
  }
  // a route between the two bases
  const bx = 26 + r() * 30, by = 30 + r() * (H - 60), rx = W - 26 - r() * 30, ry = 30 + r() * (H - 60);
  const mx = W / 2 + (r() - .5) * 80, my = H / 2 + (r() - .5) * 90;
  s += `</g><path d="M${f(bx)} ${f(by)} Q${f(mx)} ${f(my)} ${f(rx)} ${f(ry)}" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="1.4" stroke-dasharray="5 5"/>`;
  s += `<g stroke-width="2"><rect x="${f(bx - 7)}" y="${f(by - 7)}" width="14" height="14" fill="#2f80ed55" stroke="#56a8ff"/>
        <rect x="${f(rx - 7)}" y="${f(ry - 7)}" width="14" height="14" fill="#eb575755" stroke="#ff6b6b"/></g>`;
  // a contested zone near the middle
  s += `<circle cx="${f(mx)}" cy="${f(my)}" r="9" fill="none" stroke="hsl(${hue2} 90% 70%)" stroke-opacity=".8" stroke-width="1.6"/>
        <circle cx="${f(mx)}" cy="${f(my)}" r="2.5" fill="hsl(${hue2} 90% 70%)"/>`;
  // compass (detail only: the card has its win % there)
  if (big) s += `<g transform="translate(22 ${H - 46})" stroke="#fff" stroke-opacity=".4" fill="none"><circle r="10"/><path d="M0 -14V14M-14 0H14" stroke-opacity=".25"/><path d="M0 -9L3 0L0 9L-3 0Z" fill="#fff" fill-opacity=".45" stroke="none"/></g>`;
  return s + `</svg>`;
}

// ---------- drawn mode icons ----------
const MODE_ART = [
  // [words that match the mode / category, color, svg inner (viewBox 0 0 48 48, stroke)]
  [["ctf", "capturetheflag", "flag"], "#56a8ff", `<path d="M14 7v35"/><path d="M14 9c7-4 13 4 21 0v16c-8 4-14-4-21 0"/>`],
  [["oddball", "ball"], "#f2c94c", `<circle cx="28" cy="24" r="10"/><path d="M6 18h8M4 24h9M6 30h8"/><path d="M24 20l3 3m2-6 1 4" stroke-width="2"/>`],
  [["stronghold"], "#bb6bd9", `<path d="M24 6l6 6-6 6-6-6z"/><path d="M10 28l6 6-6 6-6-6z"/><path d="M38 28l6 6-6 6-6-6z"/><path d="M21 17l-8 12M27 17l8 12M15 34h18" stroke-dasharray="2 3"/>`],
  [["kingofthehill", "koth", "hill"], "#f2994a", `<path d="M4 40q20-26 40 0"/><path d="M15 20l2-10 7 6 7-6 2 10z"/><path d="M15 24h18"/>`],
  [["totalcontrol", "control"], "#27ae9f", `<rect x="5" y="18" width="11" height="11" rx="2"/><rect x="18.5" y="18" width="11" height="11" rx="2"/><rect x="32" y="18" width="11" height="11" rx="2"/><path d="M10.5 34v5h27v-5"/>`],
  [["stockpile", "seed"], "#6fcf97", `<path d="M17 9l7-4 7 4v8l-7 4-7-4z"/><path d="M9 25l7-4 7 4v8l-7 4-7-4z"/><path d="M25 25l7-4 7 4v8l-7 4-7-4z"/>`],
  [["extraction"], "#2dd4bf", `<path d="M24 26l8 8-8 8-8-8z"/><path d="M24 22V6M18 12l6-6 6 6M12 22l4-4M36 22l-4-4"/>`],
  [["attrition", "revive", "lives"], "#eb5757", `<path d="M24 5l15 6v11c0 10-7 17-15 21-8-4-15-11-15-21V11z"/><path d="M24 18v14M17 25h14"/>`],
  [["elimination"], "#ff6b6b", `<circle cx="24" cy="24" r="16"/><circle cx="24" cy="24" r="7"/><path d="M15 15l18 18M33 15L15 33"/>`],
  [["escort", "assault", "bomb", "neutralbomb"], "#f2994a", `<path d="M6 14l12 10-12 10M20 14l12 10-12 10"/><circle cx="39" cy="24" r="5"/>`],
  [["fiesta"], "#ff7eb6", `<path d="M24 5l4 12 13 1-10 8 4 13-11-7-11 7 4-13-10-8 13-1z"/>`],
  [["infection", "infected", "zombie"], "#9be15d", `<circle cx="24" cy="24" r="9"/><path d="M24 15V6M24 33v9M15 24H6M33 24h9M17.6 17.6l-6-6M30.4 30.4l6 6M30.4 17.6l6-6M17.6 30.4l-6 6"/><circle cx="24" cy="6" r="2"/><circle cx="24" cy="42" r="2"/><circle cx="6" cy="24" r="2"/><circle cx="42" cy="24" r="2"/>`],
  [["landgrab", "grab"], "#56ccf2", `<path d="M6 38l12-6 12 6 12-6V10l-12 6-12-6-12 6z"/><path d="M18 10v22M30 16v22"/><path d="M33 4v10l5-3-5-3" stroke-width="2"/>`],
  [["firefight", "pve"], "#f2994a", `<path d="M24 43c-9 0-14-6-14-13 0-9 9-12 9-22 6 3 11 9 11 15 2-2 3-4 3-7 5 4 5 9 5 14 0 7-5 13-14 13z"/><path d="M24 43c-4 0-6-3-6-6 0-4 4-6 6-10 2 4 6 6 6 10 0 3-2 6-6 6z"/>`],
  [["swat", "snipers", "headshot"], "#e0e7ef", `<circle cx="24" cy="24" r="15"/><path d="M24 4v12M24 32v12M4 24h12M32 24h12"/><circle cx="24" cy="24" r="2.5" fill="currentColor"/>`],
  [["slayer", "deathmatch", "ffa"], "#eb5757", `<circle cx="24" cy="24" r="14"/><path d="M24 4v10M24 34v10M4 24h10M34 24h10"/><circle cx="24" cy="24" r="3" fill="currentColor"/>`],
];
function modeLook(m) {
  const k = artNorm(m.name) + "|" + artNorm(m.category).replace(/_/g, "");
  for (const [words, color, svg] of MODE_ART) if (words.some(w => k.includes(w))) return {color, svg};
  return {color: "#4fd6e8", svg: `<path d="M24 5l19 19-19 19L5 24z"/><path d="M24 14l10 10-10 10-10-10z"/>`};
}
const modeIcon = (m, cls = "ic") => { const {svg} = modeLook(m);
  return `<svg class="${cls}" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${svg}</svg>`; };
const rings = () => `<svg class="rings" viewBox="0 0 320 180" preserveAspectRatio="xMidYMid slice" aria-hidden="true" fill="none" stroke="#fff" stroke-opacity=".12">
  <circle cx="160" cy="90" r="40"/><circle cx="160" cy="90" r="70"/><circle cx="160" cy="90" r="105"/><circle cx="160" cy="90" r="145"/><path d="M0 90H320M160 0V180" stroke-opacity=".06"/></svg>`;

