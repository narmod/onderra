/* Onderra : mode Poste. On zappe sur la FM, le DAB+ ou ses radios internet, sur dix postes d'époque.
   Chargé après app.js : utilise api, P, S, esc, hm, audio, openPlayer, views, viewTimer. */
"use strict";

const POSTES = [
  { id: "tsf", name: "Poste à lampes", year: "1955", kind: "analogique" },
  { id: "transistor", name: "Transistor", year: "1966", kind: "analogique" },
  { id: "auto72", name: "Autoradio", year: "1972", kind: "analogique" },
  { id: "hifi", name: "Ampli-tuner hi-fi", year: "1978", kind: "analogique" },
  { id: "boombox", name: "Radio-cassette", year: "1985", kind: "analogique" },
  { id: "auto93", name: "Autoradio K7", year: "1993", kind: "numérique" },
  { id: "chaine", name: "Mini-chaîne", year: "1999", kind: "numérique" },
  { id: "auto05", name: "Autoradio CD", year: "2005", kind: "numérique" },
  { id: "dab", name: "Radio DAB+", year: "2014", kind: "numérique" },
  { id: "ecran", name: "Écran tactile", year: "2026", kind: "numérique" },
];
const PZ_W = { tsf: [1000, 640], transistor: [1000, 600], auto72: [1000, 480], hifi: [1000, 400], boombox: [1000, 600],
  auto93: [1000, 380], chaine: [1000, 560], auto05: [1000, 400], dab: [1000, 620], ecran: [1000, 500] };
const DAB_CH = ["5A", "5B", "5C", "5D", "6A", "6B", "6C", "6D", "7A", "7B", "7C", "7D", "8A", "8B", "8C", "8D", "9A", "9B", "9C", "9D",
  "10A", "10N", "10B", "10C", "10D", "11A", "11N", "11B", "11C", "11D", "12A", "12N", "12B", "12C", "12D", "13A", "13B", "13C", "13D", "13E", "13F"];
const BANDS = { fm: "FM", dab: "DAB+", web: "Mes radios" };

const PZ = {
  skin: localStorage.getItem("posteSkin") || "tsf",
  band: localStorage.getItem("posteBand") || "",
  i: 0, pos: null, mem: false, armed: 0, timer: null, ac: null,
  noise: localStorage.getItem("posteNoise") !== "0",
  bands: { fm: [], dab: [], web: [] },
  mems: JSON.parse(localStorage.getItem("posteMem") || "{}"),
};
if (!POSTES.some((p) => p.id === PZ.skin)) PZ.skin = "tsf";

function pzBands(all) {
  const fm = [], dab = [], web = [];
  for (const st of all) {
    for (const s of st.sources || []) {
      if (s.kind === "fm") { const f = parseFloat(String(s.url).slice(5)); if (f >= 87 && f <= 108.5) fm.push({ st, f }); }
      else if (s.kind === "dab") { const ch = String(s.url).slice(6).split("/")[0].toUpperCase(); if (DAB_CH.includes(ch)) dab.push({ st, ch }); }
    }
    if (st.favorite) web.push({ st });
  }
  fm.sort((a, b) => a.f - b.f);
  fm.forEach((x) => { x.pos = (x.f - 87.5) / 20.5 * 100; x.key = "fm:" + x.f.toFixed(1); });
  dab.sort((a, b) => DAB_CH.indexOf(a.ch) - DAB_CH.indexOf(b.ch) || a.st.name.localeCompare(b.st.name));
  const per = {};
  dab.forEach((x) => { (per[x.ch] = per[x.ch] || []).push(x); });
  for (const ch in per) per[ch].forEach((x, k, arr) => {
    x.pos = (DAB_CH.indexOf(ch) + 0.5 + (arr.length > 1 ? (k / (arr.length - 1) - 0.5) * 0.7 : 0)) / DAB_CH.length * 100;
    x.key = "dab:" + x.st.id;
  });
  web.forEach((x, k) => { x.pos = (k + 0.5) / web.length * 100; x.key = "web:" + x.st.id; });
  return { fm, dab, web };
}

// nom court façon RDS : 8 caractères, majuscules sans accents
function pzPS(name, n = 8) {
  const u = (name || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().replace(/^RADIO\s+/, "").trim();
  if (u.length <= n) return u;
  const w = u.split(/\s+/)[0];
  return w.length >= 4 && w.length <= n ? w : u.replace(/\s+/g, "").slice(0, n);
}
function pzNice(it) {
  if (!it) return "";
  const n = it.st.name || "";
  return /^FM \d/.test(n) ? it.f.toFixed(1).replace(".", ",") + " MHz" : n;
}

function pzCtx() {
  const list = PZ.bands[PZ.band] || [];
  const it = list[PZ.i] || null;
  const st = it && it.st;
  const on = !!(st && P.cur && P.cur.id === st.id && !audio().paused);
  const air = st && st.on_air;
  const np = st && st.now_playing;
  const show = air ? air.title : np ? np.title : st ? "En direct" : "";
  const sub = air && air.hosts ? "avec " + air.hosts : air && air.subtitle ? air.subtitle : np && air ? "♪ " + np.title : "";
  const next = st && st.next_show ? "Ensuite " + hm(st.next_show.start) + " · " + st.next_show.title : "";
  const pct = air ? Math.max(0, Math.min(100, (now() - air.start) / (air.end - air.start) * 100)) : 0;
  const freq = !it ? "" : PZ.band === "fm" ? it.f.toFixed(1) : PZ.band === "dab" ? it.ch : String(PZ.i + 1).padStart(2, "0");
  const mem = (PZ.mems[PZ.band] || []).indexOf(it ? it.key : "#") + 1;
  const d = new Date();
  return {
    list, it, st, on, show, sub, next, pct, freq, mem,
    freqFr: PZ.band === "fm" && it ? freq.replace(".", ",") : freq,
    unit: PZ.band === "fm" ? "MHz" : PZ.band === "dab" ? "Canal" : "Mémoire",
    name: pzNice(it), ps: it ? (/^FM \d/.test(st.name) ? freq.replace(".", ",") : pzPS(st.name)) : "",
    art: st ? st.art || st.logo || st.favicon || "" : "", image: air && air.image ? air.image : "",
    pos: PZ.pos != null ? PZ.pos : it ? it.pos : 0,
    band: PZ.band, bandName: BANDS[PZ.band], time: d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }),
    signal: !it ? 0 : PZ.band === "web" ? 5 : PZ.band === "dab" ? 5 : 3 + (Math.round(it.f * 10) % 3),
  };
}

// ---- éléments communs
const pzA = (act, label, inner = "", cls = "") => `<button type="button" class="${cls}" data-pz="${act}" aria-label="${esc(label)}">${inner}</button>`;
function pzTicks(c) {
  if (c.band === "fm") return [88, 90, 92, 94, 96, 98, 100, 102, 104, 106, 108].map((f) => ({ l: String(f), p: (f - 87.5) / 20.5 * 100 }));
  if (c.band === "dab") return ["5A", "6A", "7A", "8A", "9A", "10A", "11A", "12A", "13A"].map((ch) => ({ l: ch, p: (DAB_CH.indexOf(ch) + 0.5) / DAB_CH.length * 100 }));
  return c.list.map((x, k) => ({ l: String(k + 1), p: x.pos }));
}
// cadran à aiguille : graduations, noms imprimés à leur fréquence, aiguille
function pzDial(c, { names = true, rows = 3, minor = true } = {}) {
  const ticks = pzTicks(c).map((t) => `<span class="pz-num" style="left:${t.p}%">${t.l}</span>`).join("");
  const seen = new Set();
  const lab = names ? c.list.map((x, k) => {
    const n = /^FM \d/.test(x.st.name) ? "" : x.st.name;
    if (!n || seen.has(n + x.pos.toFixed(0))) return "";
    seen.add(n + x.pos.toFixed(0));
    return `<span class="pz-st ${k === PZ.i ? "on" : ""}" style="left:${x.pos}%;top:${(k % rows) * 1.35}em">${esc(n.length > 16 ? n.slice(0, 15) + "…" : n)}</span>`;
  }).join("") : "";
  return `<div class="pz-dial" data-pzdial><div class="pz-nums">${ticks}</div>${minor ? '<div class="pz-minor"></div>' : ""}
    <div class="pz-names">${lab}</div><i class="pz-needle" style="left:${c.pos}%"></i></div>`;
}
// bouton rond : moitié gauche = station précédente, moitié droite = suivante ; il tourne avec l'aiguille
function pzKnob(c, cls, label) {
  return `<div class="pz-knob ${cls}" style="--r:${(c.pos * 2.7).toFixed(1)}deg" role="group" aria-label="${esc(label)}">
    <i class="cap"></i>${pzA("prev", "Station précédente", "", "h l")}${pzA("next", "Station suivante", "", "h r")}</div>`;
}
function pzPower(cls, label = "Marche / arrêt") { return `<div class="pz-knob ${cls}" style="--r:${PZ_ON() ? 120 : 0}deg"><i class="cap"></i>${pzA("power", label, "", "h all")}</div>`; }
const PZ_ON = () => !!(P.cur && !audio().paused);
function pzPresets(c, n = 6, cls = "") {
  return Array.from({ length: n }, (_, k) => {
    const set = (PZ.mems[PZ.band] || [])[k];
    return pzA("preset:" + (k + 1), "Mémoire " + (k + 1) + (set ? "" : " (vide)"), `<span>${k + 1}</span>`, `${cls} ${c.mem === k + 1 ? "on" : ""} ${PZ.mem ? "armed" : ""}`);
  }).join("");
}
function pzBandBtns(cls = "", labels = BANDS) {
  return Object.keys(BANDS).map((b) => pzA("band:" + b, "Bande " + BANDS[b], `<span>${labels[b]}</span>`, `${cls} ${PZ.band === b ? "on" : ""}`)).join("");
}
// afficheur à segments : les segments éteints en fond, comme un vrai LCD
function pzSeg(txt, len, cls = "") { return `<span class="pz-seg ${cls}"><span class="g">${"8".repeat(len)}</span><span class="t">${esc(String(txt).padStart(len, " "))}</span></span>`; }
function pzMarq(txt, cls = "") {
  const t = esc(txt || "");
  return `<span class="pz-marq ${cls}"><span class="${txt && txt.length > 22 ? "run" : ""}">${t}</span></span>`;
}
const pzLogo = (c, cls = "") => `<span class="pz-logo ${cls}" style="${c.art ? `background-image:url('${esc(c.art)}')` : ""}">${c.art ? "" : esc((c.name || "?").slice(0, 2))}</span>`;
const pzSig = (c) => `<span class="pz-sig">${[1, 2, 3, 4, 5].map((k) => `<i class="${k <= c.signal ? "on" : ""}" style="height:${k * 20}%"></i>`).join("")}</span>`;
const pzBars = (n, cls) => `<span class="${cls}">${Array.from({ length: n }, (_, k) => `<i style="--d:${((k * 37) % 11) / 10}s;--h:${30 + ((k * 53) % 70)}%"></i>`).join("")}</span>`;

// ---- les dix postes
const PZ_SKINS = {
  tsf: (c) => `<div class="pz-p tsf ${c.on ? "lit" : ""}">
    <div class="glass">${pzDial(c, { rows: 3 })}<div class="bands">${pzBandBtns("bl", { fm: "FM", dab: "DAB+", web: "RADIOS" })}</div><i class="shine"></i></div>
    <div class="mid">
      <div class="cloth"><div class="ts-badge">Onderra</div></div>
      <div class="side">
        <div class="eye"><i style="--s:${c.signal / 5}"></i></div>
        <div class="lbl">${esc(c.name || "—")}</div>
        <div class="lbl2">${esc(c.show)}</div>
        <div class="knobs">${pzPower("bake", "Marche, volume")}${pzKnob(c, "bake", "Accord")}</div>
        <div class="kl"><span>Marche</span><span>Accord</span></div>
      </div>
    </div>
    <div class="keys">${pzA("band:fm", "FM", "FM", PZ.band === "fm" ? "down" : "")}${pzA("band:dab", "DAB+", "DAB+", PZ.band === "dab" ? "down" : "")}${pzA("band:web", "Mes radios", "Radios", PZ.band === "web" ? "down" : "")}${pzA("mem", "Mémoriser", "Mém.", PZ.mem ? "down" : "")}${pzA("start", "Depuis le début", "Début")}${pzA("player", "Lecteur", "Lecteur")}</div>
    <i class="foot l"></i><i class="foot r"></i></div>`,

  transistor: (c) => `<div class="pz-p transistor">
    <i class="strap"></i>
    <div class="case"><div class="face">
      <div class="grille"><div class="plate">ONDERRA<small>${c.band === "dab" ? "DIGITAL" : "8 TRANSISTORS"}</small></div></div>
      <div class="right">
        <div class="win">${pzDial(c, { names: false })}</div>
        <div class="info"><b>${esc(c.name || "—")}</b><span>${esc(c.show)}</span></div>
        <div class="slide">${pzBandBtns("sb", { fm: "FM", dab: "DAB", web: "WEB" })}</div>
        <div class="tr-row">${pzA("power", "Marche / arrêt", c.on ? "ARRÊT" : "MARCHE", "push")}${pzA("mem", "Mémoriser", "MÉM", "push " + (PZ.mem ? "on" : ""))}${pzA("player", "Lecteur", "PLUS", "push")}</div>
      </div>
    </div></div>
    <div class="wheel" role="group" aria-label="Accord">${pzA("prev", "Station précédente", "", "h t")}${pzA("next", "Station suivante", "", "h b")}<i style="--o:${(c.pos * 4) % 12}px"></i></div>
  </div>`,

  auto72: (c) => `<div class="pz-p auto72"><div class="dash"><i class="vent l"></i><i class="vent r"></i>
    <div class="face">
      ${pzPower("chrome left", "Marche, volume")}
      <div class="center">
        <div class="win">${pzDial(c, { names: false })}<span class="bandtag">${c.bandName}</span></div>
        <div class="push">${pzPresets(c, 5, "pb")}</div>
      </div>
      ${pzKnob(c, "chrome right", "Accord")}
    </div>
    <div class="plaque"><b>${esc(c.name || "—")}</b> · ${esc(c.show)}</div>
    <div class="lever">${pzBandBtns("lv", { fm: "FM", dab: "DAB", web: "NET" })}${pzA("mem", "Mémoriser", "MÉM", "lv " + (PZ.mem ? "on" : ""))}</div>
  </div></div>`,

  hifi: (c) => `<div class="pz-p hifi"><i class="wood l"></i><i class="wood r"></i><div class="alu">
    <div class="hf-top"><span class="hf-brand">ONDERRA <small>AM-FM-DAB STEREO RECEIVER  OR-1978</small></span><span class="hf-st ${c.on ? "on" : ""}">STEREO</span></div>
    <div class="glassw">${pzDial(c, { rows: 2 })}<i class="glow"></i></div>
    <div class="bot">
      <div class="meters"><div class="meter"><i style="--a:${-50 + c.signal * 20}deg"></i><span>SIGNAL</span></div><div class="meter"><i style="--a:${PZ.pos == null ? 0 : 30}deg"></i><span>TUNING</span></div></div>
      <div class="toggles">${pzBandBtns("tg", { fm: "FM", dab: "DAB", web: "AUX" })}${pzA("mem", "Mémoriser", "<span>MEMO</span>", "tg " + (PZ.mem ? "on" : ""))}${pzA("power", "Marche / arrêt", "<span>POWER</span>", "tg pw " + (c.on ? "on" : ""))}</div>
      <div class="lcd"><b>${esc(c.name || "—")}</b><small>${esc(c.show)}</small></div>
      ${pzKnob(c, "fly", "Accord")}
    </div></div></div>`,

  boombox: (c) => `<div class="pz-p boombox"><i class="handle"></i><div class="body">
    <div class="spk l"><i></i></div>
    <div class="ctr">
      <div class="tuner">${pzDial(c, { rows: 1, names: false })}<span class="bd">${c.bandName}</span></div>
      <div class="vu">${pzBars(14, "leds" + (c.on ? " on" : ""))}${pzBars(14, "leds" + (c.on ? " on" : ""))}</div>
      <div class="deck"><div class="tape"><i class="reel ${c.on ? "spin" : ""}"></i><i class="reel ${c.on ? "spin" : ""}"></i><span>${esc(c.name || "ONDERRA")}</span></div></div>
      <div class="pk">${pzA("prev", "Station précédente", "◀◀")}${pzA("power", "Écouter / arrêter", c.on ? "■" : "▶", c.on ? "down" : "")}${pzA("next", "Station suivante", "▶▶")}${pzA("mem", "Mémoriser", "MEM", PZ.mem ? "down" : "")}${pzA("band:" + (c.band === "fm" ? "dab" : c.band === "dab" ? "web" : "fm"), "Changer de bande", "BAND")}</div>
    </div>
    <div class="spk r"><i></i></div>
  </div></div>`,

  auto93: (c) => `<div class="pz-p auto93"><div class="dash"><div class="unit">
    ${pzPower("rub", "Marche, volume")}
    <div class="mid">
      <div class="lcd ${c.on ? "on" : ""}">
        <div class="l1"><span class="bandi">${c.band === "fm" ? "FM1" : c.band === "dab" ? "DAB" : "NET"}</span>${c.mem ? `<span class="pn">P${c.mem}</span>` : ""}<span class="ico">${c.band === "fm" ? "ST · RDS" : "TP"}</span></div>
        <div class="l2">${c.band === "web" ? pzSeg(c.ps, 8, "big") : pzSeg(c.ps || c.freq, 8, "big")}</div>
        <div class="l3">${pzSeg(c.band === "fm" ? c.freq : c.band === "dab" ? c.freq : "P" + c.freq, 5)}<span class="clk">${c.time}</span></div>
      </div>
      <div class="slot"><i></i><span>AUTO REVERSE · DOLBY B</span></div>
      <div class="pre">${pzPresets(c, 6, "rb")}</div>
    </div>
    <div class="rt">${pzA("prev", "Recherche arrière", "◂ SEEK", "rb w")}${pzA("next", "Recherche avant", "SEEK ▸", "rb w")}${pzA("band:" + (c.band === "fm" ? "dab" : c.band === "dab" ? "web" : "fm"), "Bande", "BAND", "rb w")}${pzA("mem", "Mémoriser", "MEM", "rb w " + (PZ.mem ? "on" : ""))}<i class="led"></i></div>
  </div></div></div>`,

  chaine: (c) => `<div class="pz-p chaine"><div class="shell">
    <div class="topstrip"><span>ONDERRA</span><small>MICRO HI-FI COMPONENT SYSTEM</small></div>
    <div class="vfd ${c.on ? "on" : ""}">
      <div class="r1"><span>${c.bandName.toUpperCase()}</span><span>${c.mem ? "PRESET " + c.mem : "TUNED"}</span><span>${c.band === "fm" ? "STEREO" : "DIGITAL"}</span><span>${c.time}</span></div>
      <div class="r2">${esc(c.band === "fm" ? c.freq + " MHz" : c.band === "dab" ? "CH " + c.freq : "NET " + c.freq)}</div>
      <div class="r3">${pzMarq((c.name || "") + (c.show ? "  ·  " + c.show : ""))}</div>
      ${pzBars(18, "spec" + (c.on ? " on" : ""))}
    </div>
    <div class="ctrls">
      <div class="btns">${pzBandBtns("cb", { fm: "FM", dab: "DAB", web: "NET" })}${pzA("mem", "Mémoriser", "<span>MEMORY</span>", "cb " + (PZ.mem ? "on" : ""))}${pzA("power", "Marche / arrêt", "<span>⏻</span>", "cb pw " + (c.on ? "on" : ""))}</div>
      ${pzKnob(c, "jog", "Molette d'accord")}
      <div class="btns">${pzPresets(c, 6, "cb sm")}</div>
    </div>
    <div class="tray"><i></i></div>
  </div></div>`,

  auto05: (c) => `<div class="pz-p auto05"><div class="dash"><div class="unit">
    <div class="cd"><i></i><span>MP3 · WMA · CD-R/RW</span></div>
    <div class="row">
      ${pzPower("blue", "Marche, volume")}
      <div class="dm ${c.on ? "on" : ""}">
        <div class="d1"><span class="ic">${c.band === "fm" ? "FM1" : c.band === "dab" ? "DAB" : "NET"}</span><span class="dot">${esc(c.band === "fm" ? c.freq + " MHz" : c.band === "dab" ? "CH " + c.freq : "P" + c.freq)}</span><span class="ic">${c.mem ? "P" + c.mem : ""}</span></div>
        <div class="d2 dot">${pzMarq((c.name || "").toUpperCase() + (c.show ? " - " + c.show.toUpperCase() : ""))}</div>
      </div>
      <div class="side">${pzA("prev", "Station précédente", "⏮", "sq")}${pzA("next", "Station suivante", "⏭", "sq")}</div>
    </div>
    <div class="bot">${pzA("band:" + (c.band === "fm" ? "dab" : c.band === "dab" ? "web" : "fm"), "Source", "SRC", "sq")}${pzPresets(c, 6, "sq")}${pzA("mem", "Mémoriser", "MEM", "sq " + (PZ.mem ? "on" : ""))}${pzA("player", "Affichage", "DISP", "sq")}</div>
  </div></div></div>`,

  dab: (c) => `<div class="pz-p dab"><div class="box"><div class="front">
    <div class="fab"></div>
    <div class="panel">
      <div class="tft">
        <div class="hd"><span>${c.bandName}</span>${pzSig(c)}<span>${c.time}</span></div>
        <div class="bd">${pzLogo(c, "lg")}<div class="tx"><b>${esc(c.name || "—")}</b><span>${esc(c.show)}</span></div></div>
        <div class="dls">${pzMarq(c.sub || c.next || "Onderra · DAB+ · FM · Internet")}</div>
        <div class="ft">${c.band === "fm" ? c.freqFr + " MHz" : c.band === "dab" ? "Canal " + c.freq : "Mémoire " + c.freq}${c.mem ? " · Préréglage " + c.mem : ""}</div>
      </div>
      <div class="btns">${pzA("prev", "Station précédente", "◀", "sb")}${pzA("power", "Marche / arrêt", "⏻", "sb " + (c.on ? "on" : ""))}${pzA("next", "Station suivante", "▶", "sb")}</div>
      <div class="btns">${pzBandBtns("sb t", { fm: "FM", dab: "DAB", web: "Web" })}</div>
      <div class="btns">${pzPresets(c, 4, "sb t")}${pzA("mem", "Mémoriser", "Mém", "sb t " + (PZ.mem ? "on" : ""))}</div>
    </div>
    ${pzKnob(c, "steel", "Molette d'accord")}
  </div></div></div>`,

  ecran: (c) => {
    const L = c.list, i = PZ.i, win = [];
    for (let k = -3; k <= 3; k++) { const x = L[(i + k + L.length * 9) % (L.length || 1)]; if (x && L.length > Math.abs(k) * 2 - 1) win.push([k, x]); }
    return `<div class="pz-p ecran"><div class="bezel"><div class="scr">
    <div class="bg" style="${c.image || c.art ? `background-image:url('${esc(c.image || c.art)}')` : ""}"></div>
    <div class="hdr"><span class="ec-chip">${c.bandName}${c.band !== "web" ? " · " + esc(c.band === "fm" ? c.freqFr + " MHz" : "canal " + c.freq) : ""}</span>${pzSig(c)}<span class="clk">${c.time}</span></div>
    <div class="main">${pzLogo(c, "big")}<div class="tx"><small>${c.on ? "EN DIRECT" : "PRÊT"}</small><b>${esc(c.name || "—")}</b><span>${esc(c.show)}</span><em>${esc(c.next)}</em>
      <div class="ec-prog"><i style="width:${c.pct}%"></i></div></div>
    <div class="pzc">${pzA("prev", "Station précédente", "‹", "gb")}${pzA("power", "Lecture / pause", c.on ? "❚❚" : "▶", "gb play")}${pzA("next", "Station suivante", "›", "gb")}</div></div>
    <div class="car">${win.map(([k, x]) => `<button type="button" data-pz="goto:${L.indexOf(x)}" class="cl ${k === 0 ? "on" : ""}" style="--k:${k}" aria-label="${esc(pzNice(x))}">
      <span class="lg" style="${x.st.art || x.st.logo || x.st.favicon ? `background-image:url('${esc(x.st.art || x.st.logo || x.st.favicon)}')` : ""}">${x.st.art || x.st.logo || x.st.favicon ? "" : esc(pzNice(x).slice(0, 2))}</span><small>${esc(pzNice(x))}</small></button>`).join("")}</div>
    <div class="tune">${pzDial(c, { names: false, minor: true })}</div>
    <div class="dock">${pzBandBtns("db", BANDS)}${pzA("mem", "Mémoriser", "<span>★ Mémoriser</span>", "db " + (PZ.mem ? "on" : ""))}${pzPresets(c, 6, "db n")}</div>
  </div></div></div>`;
  },
};

// ---- page
function pzRender(root) {
  const c = pzCtx();
  const [w, h] = PZ_W[PZ.skin];
  const p = POSTES.find((x) => x.id === PZ.skin);
  const empty = !c.list.length ? `<div class="pz-empty">${PZ.band === "web" ? "Aucune radio en favori." : `Aucune radio ${BANDS[PZ.band]} trouvée : lancez une recherche dans Administration › Clé radio.`}</div>` : "";
  root.innerHTML = `<div class="pz" data-skin="${PZ.skin}">
    <div class="pz-head">
      <a class="pz-x" href="#/" aria-label="Fermer le poste">✕</a>
      <div class="pz-title"><b>${esc(p.name)}</b><span>${p.year} · ${p.kind}</span></div>
      <button type="button" class="pz-pick" data-pz="picker" aria-expanded="${PZ.picker ? "true" : "false"}">Changer de poste ▾</button>
    </div>
    ${PZ.picker ? `<div class="pz-skins">${POSTES.map((x) => `<button type="button" data-pz="skin:${x.id}" class="${x.id === PZ.skin ? "on" : ""}"><b>${x.year}</b><span>${esc(x.name)}</span></button>`).join("")}</div>` : ""}
    <div class="pz-stage"><div class="pz-fit" style="--w:${w}px;--h:${h}px"><div class="pz-scale">${PZ_SKINS[PZ.skin](c)}</div></div></div>
    ${empty}
    <p class="pz-rot">Tournez le téléphone pour un poste en grand.</p>
    <div class="pz-now">${c.st ? `<b>${esc(c.name)}</b><span>${esc(c.show)}${c.next ? " · " + esc(c.next) : ""}</span>` : ""}</div>
    <div class="pz-bar">
      <div class="seg">${Object.keys(BANDS).map((b) => `<button type="button" data-pz="band:${b}" class="${PZ.band === b ? "on" : ""}">${BANDS[b]} <small>${PZ.bands[b].length}</small></button>`).join("")}</div>
      <div class="pz-main">
        <button type="button" data-pz="prev" aria-label="Station précédente">‹</button>
        <button type="button" data-pz="power" class="pw" aria-label="${c.on ? "Arrêter" : "Écouter"}">${c.on ? "❚❚" : "▶"}</button>
        <button type="button" data-pz="next" aria-label="Station suivante">›</button>
        <button type="button" data-pz="scan" class="txt ${PZ.scan ? "on" : ""}">${PZ.scan ? "Arrêter" : "Balayer"}</button>
      </div>
      <div class="pz-mems"><button type="button" data-pz="mem" class="txt ${PZ.mem ? "on" : ""}">${PZ.mem ? "Choisir 1-6…" : "★ Mémoriser"}</button>${pzPresets(c, 6, "m")}</div>
      <div class="pz-opts"><button type="button" data-pz="noise" class="txt ${PZ.noise ? "on" : ""}">Grésillement ${PZ.noise ? "oui" : "non"}</button><button type="button" data-pz="player" class="txt">Lecteur complet</button></div>
    </div></div>`;
  pzFit(root);
}
function pzFit(root = document) {
  const f = $(".pz-fit", root), stage = $(".pz-stage", root);
  if (!f || !stage) return;
  const [w, h] = PZ_W[PZ.skin];
  const below = ($(".pz-now", root)?.offsetHeight || 0) + ($(".pz-bar", root)?.offsetHeight || 0) + ($(".pz-empty", root)?.offsetHeight || 0) + 50;
  const availH = Math.max(200, window.innerHeight - stage.getBoundingClientRect().top - below);
  const k = Math.min(stage.clientWidth / w, availH / h, 1.35);
  f.style.width = w * k + "px"; f.style.height = h * k + "px";
  f.firstElementChild.style.transform = `scale(${k})`;
}

// grésillement entre deux stations
function pzStatic(ms = 380) {
  if (!PZ.noise) return;
  try {
    PZ.ac = PZ.ac || new (window.AudioContext || window.webkitAudioContext)();
    const ac = PZ.ac, n = Math.floor(ac.sampleRate * ms / 1000), buf = ac.createBuffer(1, n, ac.sampleRate), d = buf.getChannelData(0);
    let last = 0;
    for (let k = 0; k < n; k++) { last = 0.82 * last + 0.18 * (Math.random() * 2 - 1); d[k] = last * (0.6 + 0.4 * Math.sin(k / 900)); }
    const src = ac.createBufferSource(), g = ac.createGain(), bp = ac.createBiquadFilter();
    bp.type = "bandpass"; bp.frequency.value = 2200; bp.Q.value = 0.6;
    g.gain.setValueAtTime(0.0001, ac.currentTime); g.gain.linearRampToValueAtTime(0.16, ac.currentTime + 0.04);
    g.gain.linearRampToValueAtTime(0.0001, ac.currentTime + ms / 1000);
    src.buffer = buf; src.connect(bp).connect(g).connect(ac.destination); src.start();
  } catch (_) {}
}

function pzTune(root, j, { play = true, wait = 650 } = {}) {
  const L = PZ.bands[PZ.band];
  if (!L.length) return;
  PZ.i = (j + L.length) % L.length; PZ.pos = null;
  pzStatic();
  pzRender(root);
  clearTimeout(PZ.timer);
  if (play) PZ.timer = setTimeout(() => { const it = L[PZ.i]; if (it) P.playStation(it.st, { fresh: true }).then(() => pzRender(root)).catch(() => {}); }, wait);
}
function pzSaveMem() { localStorage.setItem("posteMem", JSON.stringify(PZ.mems)); }

function pzAct(root, act) {
  const [a, arg] = act.split(":");
  const L = PZ.bands[PZ.band];
  if (a !== "scan" && PZ.scan) { clearInterval(PZ.scan); PZ.scan = null; }
  if (a === "prev") return pzTune(root, PZ.i - 1);
  if (a === "next") return pzTune(root, PZ.i + 1);
  if (a === "goto") return pzTune(root, +arg);
  if (a === "band") {
    PZ.band = arg; localStorage.setItem("posteBand", arg); PZ.pos = null;
    const curId = P.cur && P.cur.id;
    const k = PZ.bands[arg].findIndex((x) => x.st.id === curId);
    PZ.i = k >= 0 ? k : 0; pzStatic(250); return pzRender(root);
  }
  if (a === "power") {
    const it = L[PZ.i];
    if (!it) return;
    if (P.cur && P.cur.id === it.st.id) { P.toggle(); setTimeout(() => pzRender(root), 300); }
    else P.playStation(it.st, { fresh: true }).then(() => pzRender(root));
    return;
  }
  if (a === "scan") {
    if (PZ.scan) { clearInterval(PZ.scan); PZ.scan = null; return pzRender(root); }
    PZ.scan = setInterval(() => pzTune(root, PZ.i + 1, { wait: 300 }), 7000);
    return pzTune(root, PZ.i + 1, { wait: 300 });
  }
  if (a === "mem") { PZ.mem = !PZ.mem; return pzRender(root); }
  if (a === "preset") {
    const k = +arg - 1, arr = PZ.mems[PZ.band] = PZ.mems[PZ.band] || [];
    if (PZ.mem) {
      const it = L[PZ.i]; if (!it) return;
      arr[k] = it.key; PZ.mem = false; pzSaveMem(); toast(`${pzNice(it)} en mémoire ${k + 1}`); return pzRender(root);
    }
    const j = arr[k] ? L.findIndex((x) => x.key === arr[k]) : -1;
    if (j < 0) { toast(`Mémoire ${k + 1} vide : appuyez sur « Mémoriser » puis sur ${k + 1}`); return; }
    return pzTune(root, j, { wait: 200 });
  }
  if (a === "start") {
    const it = L[PZ.i], on = it && it.st.on_air;
    if (on && it.st.buffer && it.st.buffer.first && it.st.buffer.first <= on.start) P.playStation(it.st, { at: on.start }).then(() => pzRender(root));
    else toast("Le début de l'émission n'est pas dans le tampon");
    return;
  }
  if (a === "player") return openPlayer();
  if (a === "noise") { PZ.noise = !PZ.noise; localStorage.setItem("posteNoise", PZ.noise ? "1" : "0"); return pzRender(root); }
  if (a === "picker") { PZ.picker = !PZ.picker; return pzRender(root); }
  if (a === "skin") { PZ.skin = arg; localStorage.setItem("posteSkin", arg); PZ.picker = false; return pzRender(root); }
}

// tourner le cadran à la main : l'aiguille suit le doigt, grésille entre deux stations et s'accroche à la plus proche
function pzDrag(root, dial, e) {
  const L = PZ.bands[PZ.band];
  if (!L.length) return;
  const r = dial.getBoundingClientRect();
  const at = (x) => Math.max(0, Math.min(100, (x - r.left) / r.width * 100));
  let last = 0;
  const move = (ev) => {
    PZ.pos = at(ev.clientX);
    const n = $(".pz-needle", root); if (n) n.style.left = PZ.pos + "%";
    if (Date.now() - last > 420) { last = Date.now(); pzStatic(300); }
  };
  const up = (ev) => {
    window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
    const p = at(ev.clientX);
    let best = 0;
    L.forEach((x, k) => { if (Math.abs(x.pos - p) < Math.abs(L[best].pos - p)) best = k; });
    pzTune(root, best);
  };
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  move(e);
}

views.poste = async (v) => {
  const all = await api("stations?all=1");
  PZ.bands = pzBands(all.filter((s) => s.url));
  if (!PZ.band || !PZ.bands[PZ.band].length) PZ.band = ["fm", "dab", "web"].find((b) => PZ.bands[b].length) || "web";
  const curId = P.cur && P.cur.id;
  const k = PZ.bands[PZ.band].findIndex((x) => x.st.id === curId);
  PZ.i = k >= 0 ? k : Math.min(PZ.i, Math.max(0, PZ.bands[PZ.band].length - 1));
  document.body.classList.add("poste-on");
  pzRender(v);
  if (!v._pz) {
    v._pz = true;
    v.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pz]");
      if (!b || !document.body.classList.contains("poste-on")) return;
      e.preventDefault(); e.stopPropagation();
      pzAct(v, b.dataset.pz);
    }, true);
    v.addEventListener("pointerdown", (e) => {
      const d = e.target.closest("[data-pzdial]");
      if (!d || e.target.closest("[data-pz]") || !document.body.classList.contains("poste-on")) return;
      e.preventDefault(); pzDrag(v, d, e);
    });
  }
  viewTimer = setInterval(async () => {
    if (!location.hash.startsWith("#/poste") || document.hidden) return;
    try { const fresh = await api("stations?all=1"); PZ.bands = pzBands(fresh.filter((s) => s.url)); if (PZ.pos == null) pzRender(v); } catch (_) {}
  }, 30000);
};

window.addEventListener("hashchange", () => {
  if (!location.hash.startsWith("#/poste")) { document.body.classList.remove("poste-on"); if (PZ.scan) { clearInterval(PZ.scan); PZ.scan = null; } }
});
window.addEventListener("resize", () => { if (document.body.classList.contains("poste-on")) pzFit(); });
document.addEventListener("keydown", (e) => {
  if (!document.body.classList.contains("poste-on") || e.target.closest("input,textarea,select")) return;
  const v = $("#view");
  if (e.key === "ArrowRight") { e.preventDefault(); pzAct(v, "next"); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); pzAct(v, "prev"); }
  else if (e.key === " ") { e.preventDefault(); pzAct(v, "power"); }
  else if (/^[1-6]$/.test(e.key)) pzAct(v, "preset:" + e.key);
});
