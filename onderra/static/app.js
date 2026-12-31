/* Onderra — web app. Pas de framework : des vues en gabarits et un lecteur. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DAYS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];
const SKINS = [
  { id: "studio", name: "Studio", sw: "linear-gradient(135deg,#f2b44c,#151824 70%)" },
  { id: "bakelite", name: "Bakélite", sw: "linear-gradient(135deg,#e8a454,#6b3a1f 60%)" },
  { id: "cassette", name: "Cassette", sw: "linear-gradient(135deg,#7fd1c7,#f0a35e)" },
  { id: "vinyle", name: "Vinyle", sw: "radial-gradient(circle,#c63b3b 0 22%,#111 23%)" },
  { id: "neon", name: "Néon", sw: "linear-gradient(135deg,#ff4fd8,#3df2ff)" },
  { id: "papier", name: "Papier", sw: "linear-gradient(135deg,#f6f1e7,#b2452c)" },
];
const ICON = {
  play: '<svg viewBox="0 0 24 24"><path d="M7 4.5v15l13-7.5z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><rect x="6" y="4.5" width="4.2" height="15" rx="1.2"/><rect x="13.8" y="4.5" width="4.2" height="15" rx="1.2"/></svg>',
  star: '<svg viewBox="0 0 24 24"><path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.1 6.1L12 16.8l-5.4 2.9 1.1-6.1-4.5-4.2 6.1-.8z"/></svg>',
  starFill: '<svg viewBox="0 0 24 24" style="fill:currentColor"><path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.1 6.1L12 16.8l-5.4 2.9 1.1-6.1-4.5-4.2 6.1-.8z"/></svg>',
  rec: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5" style="fill:currentColor"/></svg>',
  trash: '<svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13"/></svg>',
  dl: '<svg viewBox="0 0 24 24"><path d="M12 4v11m-5-5 5 5 5-5M5 20h14"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  gear: '<svg viewBox="0 0 24 24"><path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="m15 5 4 4L8 20H4v-4z"/></svg>',
  search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
  filter: '<svg viewBox="0 0 24 24"><path d="M4 6h16M7 12h10M10 18h4"/></svg>',
  more: '<svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/></svg>',
};

// ------------------------------------------------------------------ API
async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && typeof o.body !== "string" && !(o.body instanceof Blob)) { o.body = JSON.stringify(o.body); o.headers["Content-Type"] = "application/json"; }
  const tok = localStorage.getItem("onderra-admin"); if (tok) o.headers["X-Onderra-Admin"] = tok;
  let r;
  try { r = await fetch("api/" + path, o); }
  catch (_) { setOffline(true); const er = new Error("Serveur Onderra injoignable"); er.offline = true; throw er; }
  if (NET.off) setOffline(false);
  if (r.status === 401 && !opts.noLogin) { await adminLogin(); return api(path, { ...opts, noLogin: true }); }
  if (!r.ok) {
    let msg = r.statusText;
    let detail = null;
    try { detail = (await r.json()).detail; msg = (detail && detail.message) || detail || msg; } catch (_) {}
    const e = new Error(typeof msg === "string" ? msg : JSON.stringify(msg)); e.status = r.status; e.detail = detail; throw e;
  }
  return r.json();
}
// serveur injoignable (Wi-Fi coupé, hors de la maison, serveur qui redémarre) : bandeau + nouvel essai toutes les 5 s
const NET = { off: false, t: null };
function setOffline(v) {
  if (NET.off === v) return;
  NET.off = v;
  const el = $("#offline"); if (el) el.classList.toggle("hidden", !v);
  document.body.classList.toggle("offline", v);
  clearInterval(NET.t);
  if (v) {
    NET.t = setInterval(async () => { try { const r = await fetch("healthz", { cache: "no-store" }); if (r.ok) setOffline(false); } catch (_) {} }, 5000);
  } else {
    toast("Serveur Onderra de retour");
    if ($("#view .offline-page")) route();
    P.recover("réseau revenu");
  }
}
function offlinePage() {
  return `<div class="empty offline-page"><b>Serveur Onderra injoignable</b>Le téléphone n'arrive pas à joindre le serveur : Wi-Fi coupé, hors de la maison, ou Onderra en train de redémarrer.
    Onderra réessaie tout seul toutes les 5 secondes et reprend la lecture dès qu'il revient.
    <div class="row" style="justify-content:center;margin-top:16px"><button class="btn" data-retry>Réessayer maintenant</button></div></div>`;
}
const toastEl = () => $("#toast");
let toastT;
function toast(msg) {
  const t = toastEl(); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 2600);
}

// ------------------------------------------------------------------ formats
const pad = (n) => String(n).padStart(2, "0");
const hm = (ts) => { const d = new Date(ts * 1000); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
function dur(sec, signed = false) {
  if (!isFinite(sec)) return "";
  const s = Math.max(0, Math.round(Math.abs(sec)));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const out = h ? `${h}:${pad(m)}:${pad(r)}` : `${m}:${pad(r)}`;
  return signed && sec < 0 ? "−" + out : out;
}
function human(sec) {
  sec = Math.round(sec / 60);
  if (sec < 60) return `${sec} min`;
  const h = Math.floor(sec / 60), m = sec % 60;
  return m ? `${h} h ${pad(m)}` : `${h} h`;
}
function dayLabel(ts) {
  const d = new Date(ts * 1000), t = new Date();
  const diff = Math.round((new Date(d.toDateString()) - new Date(t.toDateString())) / 864e5);
  if (diff === 0) return "aujourd'hui";
  if (diff === -1) return "hier";
  if (diff === 1) return "demain";
  return d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
}
const bytes = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " Go" : n > 1e6 ? Math.round(n / 1e6) + " Mo" : Math.round(n / 1e3) + " ko";
function initials(name) {
  const words = (name || "?").replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter((w) => w && !/^(la|le|les|de|du|des|the)$/i.test(w));
  if (words.length > 1) return esc((words[0][0] + words[1][0]).toUpperCase());
  const w = words[0] || "?";
  return esc(w.length <= 4 ? w.toUpperCase() : w[0].toUpperCase() + w[1].toLowerCase());
}
function hue(name) { let h = 0; for (const c of name || "") h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
function tint(name) { const h = hue(name); return `background-image:linear-gradient(135deg,hsl(${h} 55% 46%),hsl(${(h + 40) % 360} 60% 28%));color:#fff`; }
function detailsHtml(d) {
  const ppl = (list, label) => list.length ? `<div class="ni-sec"><div class="lu-k">${label}</div>${list.map((p) => `<div class="ni-p">${p.image ? `<i style="background-image:url('${esc(p.image)}')"></i>` : ""}
    <div><b>${esc(p.name)}</b>${p.description ? ` <small class="muted">${esc(p.description)}</small>` : ""}${p.extract ? `<details><summary>${esc(p.extract.slice(0, 120))}${p.extract.length > 120 ? "…" : ""}</summary><p>${esc(p.extract)}</p></details>` : ""}
    ${p.url ? `<a class="link" href="${esc(p.url)}" target="_blank" rel="noopener">Wikipédia ›</a>` : ""}</div></div>`).join("")}</div>` : "";
  const sh = d.show, w = sh && sh.wiki, t = d.track;
  const parts = [];
  if (sh && (sh.description || w)) parts.push(`<div class="ni-sec"><div class="lu-k">L'émission</div><b>${esc(sh.title)}</b>
    ${sh.description ? `<p>${esc(sh.description)}</p>` : ""}${w && w.extract ? `<details><summary>Sur Wikipédia : ${esc(w.extract.slice(0, 110))}…</summary><p>${esc(w.extract)}</p></details>` : ""}
    <div class="row" style="gap:10px">${sh.url ? `<a class="link" href="${esc(sh.url)}" target="_blank" rel="noopener">Page de l'émission ›</a>` : ""}${w && w.url ? `<a class="link" href="${esc(w.url)}" target="_blank" rel="noopener">Wikipédia ›</a>` : ""}</div></div>`);
  parts.push(ppl(d.hosts.filter((p) => p.extract || p.image), "Présentation"));
  parts.push(ppl(d.guests, "Invités"));
  if (t) parts.push(`<div class="ni-sec"><div class="lu-k">Le morceau</div><div class="ni-p">${t.image ? `<i style="background-image:url('${esc(t.image)}')"></i>` : ""}<div><b>${esc(t.song)}</b> · ${esc(t.artist)}
    ${t.wiki && t.wiki.extract ? `<details><summary>${esc(t.wiki.extract.slice(0, 120))}…</summary><p>${esc(t.wiki.extract)}</p></details>` : ""}
    <div class="row" style="gap:10px"><a class="link" href="${esc(t.deezer)}" target="_blank" rel="noopener">Deezer ›</a>${t.wiki && t.wiki.url ? `<a class="link" href="${esc(t.wiki.url)}" target="_blank" rel="noopener">Wikipédia ›</a>` : ""}</div></div></div></div>`);
  const html = parts.filter(Boolean).join("");
  return html ? `<div class="zap-h">En savoir plus</div><div class="ni">${html}</div>` : "";
}
// ------------------------------------------------------------------ activité (ce qu'Onderra fait en ce moment)
async function pollActivity() {
  let a; try { a = await api("activity"); } catch (_) { return; }
  S.activity = a;
  const b = $("#btn-activity"); if (!b) return;
  const n = a.running.length, warn = a.failed.length + a.sources_down.length;
  b.classList.toggle("busy", n > 0); b.classList.toggle("warn", !n && warn > 0);
  b.querySelector("span").textContent = n ? (n === 1 ? a.running[0].label : `${n} actions en cours`) : warn ? `⚠ ${warn} à voir` : "✓ Rien en cours";
  const box = document.querySelector("[data-actbox]"); if (box) box.innerHTML = activityHtml(a);
}
function activityHtml(a) {
  const KN = { web: "internet", dab: "DAB+", fm: "FM" };
  const row = (x) => `<div class="act-row"><b>${esc(x.label)}</b>${x.detail ? `<small>${esc(x.detail)}</small>` : ""}${x.progress != null ? `<div class="pbar"><i style="width:${x.progress}%"></i></div>` : ""}</div>`;
  return `<div class="zap-h">En cours</div>${a.running.length ? a.running.map(row).join("") : '<p class="muted">Rien en cours.</p>'}
    ${a.tuners.length ? `<div class="zap-h">Récepteurs actifs</div>${a.tuners.map((t) => `<div class="act-row"><b>${esc(t.name)}</b><small>${KN[t.source] || t.source} · ${t.running ? "reçoit" : "en attente"}${t.note ? " · " + esc(t.note) : ""}${t.error ? " · ⚠ " + esc(t.error) : ""}</small></div>`).join("")}` : ""}
    ${a.sources_down.length ? `<div class="zap-h">Radios qui ne répondent pas</div>${a.sources_down.map((x) => `<div class="act-row"><b>⚠ ${esc(x.name)}</b><small>${esc(x.error)}</small></div>`).join("")}` : ""}
    ${a.failed.length ? `<div class="zap-h">Enregistrements ratés (48 h)</div>${a.failed.map((x) => `<div class="act-row"><b>⚠ ${esc(x.title)}</b><small>${esc(dayHm(x.start))} · ${esc(x.error || "échec")}</small></div>`).join("")}` : ""}
    ${a.next ? `<div class="zap-h">Prochain enregistrement</div><div class="act-row"><b>${esc(a.next.title)}</b><small>${esc(a.next.name || "")} · ${esc(dayHm(a.next.start))}</small></div>` : ""}
    ${a.recent.length ? `<div class="zap-h">Récemment</div>${a.recent.map((x) => `<div class="act-row"><b>${esc(x.label)}</b><small>${esc(ago(x.at))}${x.result ? " · " + esc(x.result) : ""}</small></div>`).join("")}` : ""}`;
}
function openActivity() {
  sheet(`<h3>Activité d'Onderra</h3><div data-actbox>${S.activity ? activityHtml(S.activity) : '<div class="spinner"></div>'}</div>`, null, () => {
    pollActivity();
    const t = setInterval(() => { if (!document.querySelector("[data-actbox]")) return clearInterval(t); pollActivity(); }, 4000);
  });
}
function logo(st, cls = "logo") {
  const url = st && (st.art || st.logo || st.favicon);
  return url ? `<div class="${cls} img" style="background-image:url('${esc(url)}')"></div>`
             : `<div class="${cls}" style="${tint(st && st.name)}">${initials(st && st.name)}</div>`;
}
const now = () => Date.now() / 1000;

// logos transparents : blanc sur fond sombre, noir sur fond clair, selon ce que contient l'image
const TONE = JSON.parse(localStorage.getItem("logoTone") || "{}");
function toneOf(url) {
  return new Promise((res) => {
    const im = new Image(); im.crossOrigin = "anonymous";
    im.onload = () => {
      try {
        const c = document.createElement("canvas"); c.width = c.height = 24;
        const x = c.getContext("2d"); x.drawImage(im, 0, 0, 24, 24);
        const d = x.getImageData(0, 0, 24, 24).data;
        let n = 0, tr = 0, lum = 0;
        for (let i = 0; i < d.length; i += 4) { if (d[i + 3] < 40) { tr++; continue; } n++; lum += 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; }
        res(tr < 30 ? "opaque" : !n ? "" : lum / n > 190 ? "light" : lum / n < 70 ? "dark" : "mid");
      } catch (_) { res(""); }
    };
    im.onerror = () => res(""); im.src = url;
  });
}
let toneBusy = false;
async function toneLogos() {
  if (toneBusy) return; toneBusy = true;
  try {
    for (const el of document.querySelectorAll(".img[style*='background-image']:not([data-tone])")) {
      const m = /url\(['"]?([^'")]+)/.exec(el.getAttribute("style") || ""); if (!m) continue;
      const u = m[1].replace(/&amp;/g, "&");
      if (TONE[u] === undefined) { TONE[u] = await toneOf(u); localStorage.setItem("logoTone", JSON.stringify(TONE)); }
      el.dataset.tone = TONE[u] || "-";
    }
  } finally { toneBusy = false; }
}
new MutationObserver(() => { clearTimeout(toneLogos.t); toneLogos.t = setTimeout(toneLogos, 250); }).observe(document.documentElement, { childList: true, subtree: true });

// ------------------------------------------------------------------ état
const S = { settings: {}, stations: [], feedToken: "", installEvt: null };

// ------------------------------------------------------------------ lecteur
const audio = () => $("#audio");
const P = {
  cur: null, hls: null, mode: null, buf: null, bufAt: 0, loading: false, speed: 1,
  wantPlay: false, lastProg: { t: 0, at: 0 }, lastRecover: 0, switching: false,
  sleepAt: 0, lastSave: 0, history: { shows: [], tracks: [] }, dragging: null, left: {}, zapHtml: "",

  isLive() { return this.cur && this.cur.kind === "live"; },
  seekStart() { const a = audio(); return a.seekable.length ? a.seekable.start(0) : 0; },
  seekEnd() { const a = audio(); return a.seekable.length ? a.seekable.end(a.seekable.length - 1) : 0; },
  wall() { // heure murale de ce qu'on entend
    if (!this.isLive()) return null;
    if (this.mode !== "hls" || !this.buf || !this.buf.first) return now() - 4;
    const a = audio();
    // heure exacte grâce aux balises PROGRAM-DATE-TIME du tampon
    if (this.hls && this.hls.playingDate) return this.hls.playingDate.getTime() / 1000;
    if (a.getStartDate) { const d = a.getStartDate().getTime(); if (d && isFinite(d)) return d / 1000 + a.currentTime; }
    return this.buf.first + (a.currentTime - this.seekStart());
  },

  async playStation(st, { at = null, open = false, fresh = false } = {}) {
    if (!this._qplay) this.endQueue();
    // zapping : on note où l'on quitte la radio en cours, pour y revenir au même endroit
    if (this.isLive() && this.cur.id !== st.id) this.left[this.cur.id] = { wall: this.wall(), at: now(), station: this.cur.station };
    const back = this.left[st.id];
    const lingerS = (+S.settings.linger_minutes || 10) * 60;
    if (at == null && !fresh && back && now() - back.at < lingerS && now() - back.wall > 20) at = back.wall;
    const resumed = at != null && back && at === back.wall;
    delete this.left[st.id];
    this.stop(false);
    this.wantPlay = true;
    this.cur = { kind: "live", station: st, title: st.name, art: st.art || st.logo || st.favicon, id: st.id };
    this.render(); if (open) openPlayer();
    this.setLoading(true);
    try { this.buf = await api(`stations/${encodeURIComponent(st.id)}/tune`, { method: "POST" }); }
    catch (e) {
      if (e.status === 409 && e.detail && e.detail.scan) {
        this.setLoading(false); this.stop(true);
        return sheet(`<h3>Clé radio occupée</h3><p style="font-size:15px">${esc(e.detail.message)}</p>
          <p class="muted" style="font-size:13px">La clé ne capte qu'une chose à la fois. Les radios déjà trouvées sont gardées si vous arrêtez la recherche.</p>
          <div class="row" style="justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:10px"><button class="btn ghost" data-sheet-act="wait">Laisser finir</button><button class="btn" data-sheet-act="stop">Arrêter la recherche et écouter</button></div>`,
          async (act) => { if (act === "wait") return closeSheet(); if (act !== "stop") return; await api("radio/scan-stop", { method: "POST" }).catch(() => {}); closeSheet(); toast("Arrêt de la recherche…"); setTimeout(() => P.playStation(st, { open: true }), 12000); });
      }
      if (e.status === 409 && e.detail && e.detail.busy) { this.setLoading(false); this.stop(true); return keyBusy(st, e.detail); }
      toast(e.message);
    }
    // radio reçue par la clé (DAB+/FM) : pas de flux lisible directement par le navigateur, on attend le tampon
    const air = !/^https?:/i.test(st.url || "") && !(st.sources || []).some((x) => x.kind === "web");
    if (air && !at) toast(`Réglage de la clé radio (${(st.url || "").startsWith("fm:") ? "FM" : "DAB+"})…`);
    const ready = await this.waitBuffer(at || air ? 25 : 2.5);
    if (this.cur?.id !== st.id) return;
    if (ready) { this.loadHls(at); if (resumed) toast(`Reprise là où vous l'aviez quittée (${hm(at)}) · DIRECT pour le direct`); }
    else if (air) { this.setLoading(false); toast(this.buf?.error ? `Clé radio : ${this.buf.error}` : "La clé radio ne reçoit rien pour l'instant : réessayez dans un moment"); }
    else if (at) { toast("Ce moment n'est pas dans le tampon"); this.loadDirect(); }
    else this.loadDirect();
    this.loadHistory();
  },

  async waitBuffer(maxSec) {
    const t0 = now(), id = this.cur.id;
    while (now() - t0 < maxSec && this.cur?.id === id) {
      try { this.buf = await api(`stations/${encodeURIComponent(id)}/buffer`); this.bufAt = now(); } catch (_) {}
      if (this.buf && this.buf.live) return true;
      await new Promise((r) => setTimeout(r, 900));
    }
    return !!(this.buf && this.buf.live);
  },

  loadDirect() {
    // en attendant le tampon : flux d'origine, pour un démarrage immédiat
    this.mode = "direct";
    // flux d'origine lisible par le navigateur : la source internet de la fiche (jamais dab:// ni fm://)
    const st = this.cur.station, web = /^https?:/i.test(st.url || "") ? st.url : ((st.sources || []).find((x) => x.kind === "web") || {}).url;
    if (!web) return;
    const a = audio(); a.src = web; a.playbackRate = 1;
    a.play().catch(() => this.setLoading(false));
    this.render();
  },

  loadHls(at = null, autoplay = true) {
    const id = this.cur.id;
    const url = `api/stations/${encodeURIComponent(id)}/live.m3u8` + (at ? `?at=${at}` : "");
    const a = audio();
    this.destroyHls();
    this.mode = "hls";
    // Safari/iPhone : lecteur HLS natif (lecture en arrière-plan fiable) ; ailleurs hls.js
    const ua = navigator.userAgent;
    const apple = /iPhone|iPad|iPod/.test(ua) || (/Safari/.test(ua) && !/Chrome|Chromium|Edg|Android|Firefox/.test(ua));
    const native = a.canPlayType("application/vnd.apple.mpegurl") && apple;
    if (!native && window.Hls && Hls.isSupported()) {
      const h = new Hls({ liveDurationInfinity: true, liveSyncDurationCount: 3, maxBufferLength: 90, maxMaxBufferLength: 240,
        backBufferLength: 600, manifestLoadingMaxRetry: 6, levelLoadingMaxRetry: 8, fragLoadingMaxRetry: 8 });
      this.hls = h;
      h.on(Hls.Events.ERROR, (_, d) => {
        if (!d.fatal) return;
        if (d.type === Hls.ErrorTypes.MEDIA_ERROR) h.recoverMediaError();
        else setTimeout(() => this.cur?.id === id && this.loadHls(this.wall()), 2500);
      });
      h.loadSource(url); h.attachMedia(a);
    } else {
      a.src = url;
    }
    if (at) {
      const target = at;
      a.addEventListener("loadedmetadata", () => setTimeout(() => {
        if (Math.abs((this.wall() || 0) - target) > 12) this.seekWall(target);
      }, 300), { once: true });
    }
    if (autoplay) a.play().catch(() => this.setLoading(false));
    this.render();
  },

  playFile(item) {
    // item : {kind:'episode'|'rec', url, title, sub, art, key, duration, position}
    if (!this._qplay) this.endQueue();
    this.stop(false);
    this.wantPlay = true;
    this.cur = item; this.mode = "file";
    const a = audio(); a.src = item.url;
    a.playbackRate = this.speed;
    if (item.position && (!item.duration || item.position < item.duration - 30)) {
      a.addEventListener("loadedmetadata", () => { a.currentTime = item.position; }, { once: true });
    }
    // reprise à la seconde près : la position la plus récente, même écoutée sur un autre appareil
    if (item.key) api("progress?item=" + encodeURIComponent(item.key)).then((p) => {
      if (this.cur !== item || !p || !p.position || p.done || Math.abs(p.position - (item.position || 0)) < 5) return;
      const go = () => { a.currentTime = p.position; toast(`Reprise à ${dur(p.position)}`); };
      if (a.readyState >= 1) go(); else a.addEventListener("loadedmetadata", go, { once: true });
    }).catch(() => {});
    a.play().catch(() => {});
    this.render();
  },

  destroyHls() { if (this.hls) { this.hls.destroy(); this.hls = null; } },
  // ---- Ma radio : file d'éléments enchaînés
  queue: null, qi: 0, qTimer: null, qName: "",
  endQueue() { clearTimeout(this.qTimer); this.qTimer = null; this.queue = null; },
  async playQueue(list, i = 0, name = "Ma radio") {
    this.endQueue();
    this.queue = list; this.qName = name;
    return this.queueAt(i);
  },
  async queueAt(i) {
    const q = this.queue; if (!q) return;
    if (i >= q.length) { this.endQueue(); toast(`${this.qName} : fin du programme`); return; }
    this.qi = i; clearTimeout(this.qTimer);
    const e = q[i], tag = `${this.qName} · ${i + 1}/${q.length}`;
    this._qplay = true;
    try {
      if (e.kind === "live") {
        const st = S.stations.find((x) => x.id === e.station_id) || (await api("stations?all=true")).find((x) => x.id === e.station_id);
        if (!st) return this.queueAt(i + 1);
        await this.playStation(st, { fresh: true });
        this.qTimer = setTimeout(() => this.queueAt(i + 1), e.minutes * 60000);
        toast(`${tag} : ${st.name} en direct ${e.minutes} min`);
      } else {
        this.playFile({ ...e, sub: `${tag} · ${e.sub || ""}` });
        const a = audio(); a.volume = 0; let v = 0;
        const fade = setInterval(() => { v = Math.min(1, v + 0.1); a.volume = v; if (v >= 1) clearInterval(fade); }, 120);
      }
    } finally { this._qplay = false; }
  },
  queueNext() { if (this.queue) this.queueAt(this.qi + 1); },

  // flux coupé, Wi-Fi revenu, téléphone qui se réveille : on relance là où l'on en était
  recover(why = "") {
    const c = this.cur; if (!c || !this.wantPlay || now() - this.lastRecover < 8) return;
    this.lastRecover = now(); this.lastProg = { t: 0, at: now() };
    const a = audio();
    if (this.isLive()) {
      if (this.mode === "hls") this.loadHls(this.liveOffset() > 30 ? this.wall() : null);
      else this.playStation(c.station, { fresh: true });
    } else {
      const pos = a.currentTime;
      this.switching = true; a.src = c.url; setTimeout(() => { this.switching = false; }, 1500);
      a.addEventListener("loadedmetadata", () => { a.currentTime = pos; }, { once: true });
      a.play().catch(() => {});
    }
    toast("Reconnexion du lecteur…" + (why ? ` (${why})` : ""));
  },
  watchdog() {
    const a = audio();
    if (!this.cur || !this.wantPlay || a.paused || NET.off) { this.lastProg = { t: a.currentTime, at: now() }; return; }
    if (Math.abs(a.currentTime - this.lastProg.t) > 0.2) { this.lastProg = { t: a.currentTime, at: now() }; return; }
    if (now() - this.lastProg.at > (this.loading ? 25 : 15)) this.recover("son bloqué");
  },

  stop(clear = true) {
    this.saveProgress(true);
    this.switching = true; setTimeout(() => { this.switching = false; }, 1500);
    if (clear) this.wantPlay = false;
    this.destroyHls();
    const a = audio(); a.pause(); a.removeAttribute("src"); a.load();
    if (clear) { this.cur = null; this.render(); }
  },
  toggle() {
    const a = audio();
    if (!this.cur) return;
    if (a.paused) {
      this.wantPlay = true;
      if (this.isLive() && this.mode === "direct") { this.loadDirect(); return; }
      a.play().catch(() => {});
    } else { this.wantPlay = false; a.pause(); }
  },

  seekWall(T) {
    if (!this.isLive()) return;
    if (this.mode !== "hls") {
      if (this.buf && this.buf.first && T >= this.buf.first) this.loadHls(T);
      else toast("Retour en arrière disponible dans quelques secondes");
      return;
    }
    const b = this.buf; if (!b || !b.first) return;
    const liveNow = b.live ? b.live + Math.max(0, now() - (this.bufAt || now())) : now(); // le tampon a avancé depuis la dernière lecture
    const target = Math.max(b.first, Math.min(T, liveNow - 6));
    const a = audio(), w = this.wall();
    a.currentTime = Math.max(0, a.currentTime + (target - w));
  },
  jump(sec) {
    if (this.isLive()) {
      const w = this.wall();
      if (sec > 0 && this.liveOffset() < sec + 8) return this.goLive();
      this.seekWall(w + sec);
    } else {
      const a = audio(); a.currentTime = Math.max(0, Math.min(a.duration || 1e9, a.currentTime + sec));
    }
  },
  goLive() {
    if (!this.isLive()) return;
    if (this.mode !== "hls") return;
    const a = audio();
    if (this.hls && this.hls.liveSyncPosition) a.currentTime = this.hls.liveSyncPosition;
    else a.currentTime = Math.max(this.seekStart(), this.seekEnd() - 15);
    a.play().catch(() => {});
  },
  liveOffset() {
    if (!this.isLive() || this.mode !== "hls" || !this.buf) return 0;
    return Math.max(0, now() - this.wall() - 14);
  },

  async loadHistory() {
    if (!this.isLive()) return;
    try { this.history = await api(`stations/${encodeURIComponent(this.cur.id)}/history?since=${(this.buf?.first || now() - 3600) - 60}`); } catch (_) {}
  },
  onAir(at) {
    const h = this.history.shows || [];
    return h.filter((s) => s.start <= at && s.end > at).sort((a, b) => b.start - a.start)[0] || (this.cur?.station?.on_air && this.cur.station.on_air.start <= at && this.cur.station.on_air.end > at ? this.cur.station.on_air : null);
  },
  trackObjAt(at) {
    const t = (this.history.tracks || []).filter((x) => x.at <= at + 10);
    const last = t[t.length - 1];
    return last && at - last.at < 900 ? last : (this.cur?.station?.now_playing && !this.history.tracks?.length ? this.cur.station.now_playing : null);
  },
  trackAt(at) { const t = this.trackObjAt(at); return t ? t.title : ""; },
  artNow() {
    // visuel du moment : pochette du titre, sinon image de l'émission, sinon logo
    const c = this.cur; if (!c) return null;
    if (!this.isLive()) return c.art || null;
    const w = this.wall(), tr = this.trackObjAt(w), sh = this.onAir(w);
    return (tr && (tr.image || tr.artist_image)) || (sh && sh.image) || c.art || null;
  },

  saveProgress(force = false) {
    const c = this.cur; if (!c || c.kind === "live" || !c.key) return;
    const a = audio(); if (!a.duration || !isFinite(a.duration)) return;
    if (!force && now() - this.lastSave < 15) return;
    this.lastSave = now();
    const done = a.currentTime > a.duration - 45;
    const meta = { kind: c.kind, url: c.url, title: c.title, sub: c.sub || "", art: c.art || null };
    api("progress", { method: "PUT", body: { item: c.key, position: a.currentTime, duration: a.duration, done, meta } }).catch(() => {});
  },

  setLoading(v) { this.loading = v; $("#player").classList.toggle("loading", v); $("#mini").classList.toggle("loading", v); },

  // ---------------------------------------------------- affichage
  render() {
    const c = this.cur, mini = $("#mini");
    if (!c) { mini.classList.add("hidden"); closePlayer(); return; }
    mini.classList.remove("hidden");
    const a = audio();
    const paused = a.paused;
    document.body.classList.toggle("paused", paused);
    $(".mini-play").innerHTML = paused ? ICON.play : ICON.pause;
    $(".ctl.play").innerHTML = paused ? ICON.play : ICON.pause;
    const live = this.isLive();
    const w = this.wall();
    const show = live ? this.onAir(w) : null;
    const track = live ? this.trackAt(w) : "";
    const title = live ? (show ? show.title : c.title) : c.title;
    const sub = live ? (show ? c.title + (show.subtitle ? " · " + show.subtitle : "") : (track || "En direct")) : c.sub || "";
    const art = this.artNow();
    if (art !== this.shownArt) {
      this.shownArt = art;
      $(".mini-art").src = art || "icons/icon-192.png";
      $("#player").style.setProperty("--art", art ? `url('${art}')` : "none");
      const el = $("#stage .art, #stage .center");
      if (el) { el.style.backgroundImage = art ? `url('${art}')` : ""; el.textContent = art ? "" : initials(c.title); if (!art) el.setAttribute("style", tint(c.title)); }
    }
    $(".mini-text b").textContent = title;
    $(".mini-text small").textContent = sub;
    const ml = $(".mini-live");
    if (live) {
      const off = this.liveOffset();
      ml.textContent = off > 20 ? "−" + dur(off) : "DIRECT"; ml.classList.toggle("on", off <= 20);
    } else ml.textContent = "";
    // lecteur plein écran
    $(".player-source").textContent = live ? (this.mode === "hls" ? `${c.title} · tampon` : `${c.title} · direct`) : (c.kind === "rec" ? "Enregistrement" : "Podcast");
    $(".p-title").textContent = title;
    $(".p-sub").textContent = live ? (show ? c.title : "") : c.sub || "";
    $(".p-track").textContent = live && track ? "♪ " + track : "";
    const pb = live ? srcBadge(this.buf) : "";
    if ($(".p-badge").innerHTML !== pb) $(".p-badge").innerHTML = pb;
    const isRec = !live && c.kind === "rec" && /^rec:\d+$/.test(c.key || "");
    const fb = $("[data-act=source] span");
    if (fb) fb.textContent = live && this.buf && this.buf.source ? srcKind(this.buf.source).replace(/^internet$/, "Internet") : "Flux";
    $$("[data-act=recmenu],[data-act=share],[data-act=live],[data-act=source]", $("#player")).forEach((b) => b.classList.toggle("hidden", !live));
    const am = $("[data-act=admark]");
    am.classList.toggle("hidden", !isRec);
    $("span", am).textContent = isRec && this.adA != null && this.adKey === c.key ? `Fin de la pub (début ${dur(this.adA)})` : "Marquer une pub";
    $("[data-act=speed]").classList.toggle("hidden", live);
    $("[data-act=speed]").textContent = this.speed + "×";
    $("[data-act=sleep] span").textContent = this.sleepAt ? `${Math.ceil((this.sleepAt - now()) / 60)} min` : "Minuterie";
    $("[data-act=sleep]").classList.toggle("on", !!this.sleepAt);
    // horaires, animateurs et résumé de l'émission en cours
    const hrs = live && show ? `${hm(show.start)} – ${hm(show.end)}${show.hosts ? " · avec " + show.hosts : ""}` : "";
    if ($(".p-hours").textContent !== hrs) $(".p-hours").textContent = hrs;
    const sum = live && show ? (show.description || show.subtitle || "") : "";
    const ps = $(".p-sum");
    if (ps.textContent !== sum) { ps.textContent = sum; ps.classList.toggle("open", false); }
    $(".live-btn").classList.toggle("on", live && this.liveOffset() <= 20);
    this.renderZap();
    this.renderSides(live ? w : null, show);
    this.loadDetails(live ? w : null, show);
    this.renderTimeline();
    updateStage();
    this.lockScreen(live, show, track, title, art);
  },

  // écran verrouillé / centre de contrôle : émission, animateurs, titre en cours, visuel du moment
  lockScreen(live, show, track, title, art) {
    if (!("mediaSession" in navigator)) return;
    const c = this.cur, ms = navigator.mediaSession;
    const abs = (u) => new URL(u || "icons/icon-512.png", location.href).href;
    const m = live
      ? { title: track || title, artist: [c.title, show && show.hosts].filter(Boolean).join(" · "), album: track && show ? show.title : show ? "En direct" : "En direct · Onderra" }
      : { title, artist: c.sub || "", album: c.kind === "rec" ? "Enregistrement · Onderra" : "Podcast" };
    const key = JSON.stringify([m, art]);
    if (key !== this.msKey) {
      this.msKey = key;
      const src = abs(art || c.art);
      ms.metadata = new MediaMetadata({ ...m, artwork: [96, 192, 256, 512].map((n) => ({ src, sizes: `${n}x${n}` })) });
    }
    const a = audio(), st = a.paused ? "paused" : "playing";
    if (st !== this.msState) { this.msState = st; ms.playbackState = st; }
    // iPhone : redonner la position à l'écran verrouillé chaque seconde fait accrocher le son.
    // On ne la donne que si elle a changé autrement qu'en avançant normalement (lecture, pause, saut, vitesse).
    if (!live && a.duration && isFinite(a.duration) && ms.setPositionState) {
      const rate = a.playbackRate || 1, t = now(), p = this.msPos;
      const expected = p ? p.pos + (p.st === "playing" ? (t - p.at) * p.rate : 0) : -1;
      if (!p || p.dur !== a.duration || p.rate !== rate || p.st !== st || Math.abs(expected - a.currentTime) > 2) {
        this.msPos = { pos: a.currentTime, at: t, rate, st, dur: a.duration };
        try { ms.setPositionState({ duration: a.duration, position: Math.min(a.currentTime, a.duration), playbackRate: rate }); } catch (_) {}
      }
    } else this.msPos = null;
  },

  range() {
    const a = audio();
    if (this.isLive()) {
      const b = this.buf || {};
      const end = now();
      const start = this.mode === "hls" && b.first ? b.first : end - 60;
      return { start, end, pos: this.wall() || end };
    }
    return { start: 0, end: a.duration && isFinite(a.duration) ? a.duration : 0, pos: a.currentTime };
  },
  lineup(w, on) {
    const st = this.cur.station || {};
    const shows = [...(this.history.shows || [])].sort((a, b) => a.start - b.start);
    const ref = on ? on.start : w;
    const prev = [...shows].reverse().find((x) => x.end <= ref + 60 && x !== on) || (st.prev_show && st.prev_show.end <= ref + 60 ? st.prev_show : null);
    const nref = on ? on.end : w;
    const next = shows.find((x) => x.start >= nref - 60 && x !== on) || (st.next_show && st.next_show.start >= nref - 60 ? st.next_show : null);
    return { prev, on, next };
  },
  // émission d'avant à gauche de l'image, celle d'après à droite
  renderSides(w, on) {
    const pv = $("#p-prev"), nx = $("#p-next"); if (!pv) return;
    const L = w == null ? {} : this.lineup(w, on);
    const first = this.buf && this.buf.first;
    const card = (it, kind) => {
      if (!it) return "";
      const replay = kind === "prev" && first && it.start >= first - 60;
      const act = kind === "prev" ? (replay ? "⤺ Réécouter" : "") : "⏺ Enregistrer";
      const data = kind === "prev" ? (replay ? `data-lineplay="${it.start}"` : "")
        : `data-sideprog='${esc(JSON.stringify({ start: it.start, end: it.end, title: it.title, subtitle: it.subtitle || null, hosts: it.hosts || null, description: it.description || null, image: it.image || null }))}'`;
      return `<button class="ps-card" ${data} ${data ? "" : "disabled"}>
        ${it.image ? `<i style="background-image:url('${esc(it.image)}')"></i>` : ""}
        <small>${kind === "prev" ? "Avant" : "Ensuite"} · ${hm(it.start)}–${hm(it.end)}</small>
        <b>${esc(it.title)}</b>${it.hosts ? `<em>${esc(it.hosts)}</em>` : ""}${act ? `<span>${act}</span>` : ""}</button>`;
    };
    const hp = card(L.prev, "prev"), hn = card(L.next, "next");
    if (hp + "|" + hn === this.sideHtml) return;
    this.sideHtml = hp + "|" + hn;
    pv.innerHTML = hp; nx.innerHTML = hn;
    $(".p-trio").classList.toggle("bare", !hp && !hn);
  },
  // « En savoir plus » : émission, présentateurs, invités, morceau (grille, page de l'émission, Wikipédia)
  loadDetails(w, on) {
    const box = $("#nowinfo"); if (!box) return;
    if (w == null || !this.cur || this.cur.kind !== "live") { if (box.innerHTML) box.innerHTML = ""; this.detKey = null; return; }
    const tr = this.trackObjAt(w);
    const key = `${this.cur.id}|${on ? on.start : ""}|${tr ? tr.title : ""}`;
    if (key === this.detKey) return;
    this.detKey = key;
    clearTimeout(this.detTimer);
    this.detTimer = setTimeout(async () => {
      let d; try { d = await api(`stations/${encodeURIComponent(this.cur.id)}/details?at=${Math.round(w)}`); } catch (_) { return; }
      if (this.detKey !== key) return;
      box.innerHTML = detailsHtml(d);
    }, 1200);
  },
  zapList() {
    const lingerS = (+S.settings.linger_minutes || 10) * 60;
    for (const [id, l] of Object.entries(this.left)) if (now() - l.at > lingerS) delete this.left[id];
    return Object.entries(this.left).sort((a, b) => b[1].at - a[1].at);
  },
  renderZap() {
    const z = this.zapList();
    $("#mini").dataset.zap = z.length ? z[0][0] : "";
    $(".mini-zap").classList.toggle("hidden", !z.length);
    const box = $("#zapstrip"); if (!box) return;
    const live = this.isLive();
    const list = live ? zapStations() : [];
    const key = live ? list.map((s) => s.id).join(",") + "|" + this.cur.id + "|" + z.map((x) => x[0]).join(",") : "";
    if (key === this.zapHtml) return;
    this.zapHtml = key;
    box.innerHTML = list.length > 1 ? list.map((s) => `<button class="zs ${s.id === this.cur.id ? "on" : ""} ${this.left[s.id] ? "warm" : ""}" data-zapto="${esc(s.id)}" title="${esc(s.name)}${this.left[s.id] ? " · reprend où vous l'avez quittée" : ""}">${logo(s, "zl")}<small>${esc(s.name)}</small></button>`).join("") : "";
    const on = $(".zs.on", box); if (on) on.scrollIntoView({ block: "nearest", inline: "center" });
    const n = +(localStorage.getItem("zapHint") || 0);
    $("#zap-hint").classList.toggle("hidden", !(live && list.length > 1 && n < 4));
  },
  // zapping : radio favorite suivante (+1) ou précédente (-1)
  zapFav(d) {
    if (!this.cur || !this.isLive()) return;
    const list = zapStations(); if (list.length < 2) return;
    const i = list.findIndex((s) => s.id === this.cur.id);
    localStorage.setItem("zapHint", +(localStorage.getItem("zapHint") || 0) + 1);
    this.playStation(list[(i + d + list.length) % list.length]);
  },
  renderTimeline() {
    const r = this.range(), span = Math.max(1, r.end - r.start);
    const pos = this.dragging != null ? this.dragging : r.pos;
    const f = Math.max(0, Math.min(1, (pos - r.start) / span));
    $(".tl-fill").style.width = f * 100 + "%";
    $(".tl-head").style.left = f * 100 + "%";
    $(".mini-progress i").style.width = (this.isLive() ? (this.mode === "hls" ? f : 1) : f) * 100 + "%";
    if (this.isLive()) {
      const off = Math.max(0, r.end - pos - 14);
      $(".tl-left").textContent = this.mode === "hls" ? hm(r.start) : "";
      const mid = $(".tl-mid");
      mid.textContent = off > 20 ? `${hm(pos)} · −${dur(off)}` : "● EN DIRECT";
      mid.classList.toggle("live", off <= 20);
      $(".tl-right").textContent = hm(r.end);
      const marks = (this.history.shows || []).filter((s) => s.start > r.start && s.start < r.end);
      $(".tl-shows").innerHTML = marks.map((s) => `<i style="left:${((s.start - r.start) / span) * 100}%" title="${esc(s.title)}"></i>`).join("");
    } else {
      $(".tl-left").textContent = dur(pos);
      $(".tl-mid").textContent = ""; $(".tl-mid").classList.remove("live");
      $(".tl-right").textContent = r.end ? "−" + dur(r.end - pos) : "";
      $(".tl-shows").innerHTML = "";
    }
  },
};

// glisser sur la frise
function bindTimeline() {
  const bar = $(".tl-bar");
  const posFrom = (e) => {
    const rect = bar.getBoundingClientRect();
    const f = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const r = P.range(); return r.start + f * (r.end - r.start);
  };
  bar.addEventListener("pointerdown", (e) => { bar.setPointerCapture(e.pointerId); P.dragging = posFrom(e); P.renderTimeline(); });
  bar.addEventListener("pointermove", (e) => { if (P.dragging != null) { P.dragging = posFrom(e); P.renderTimeline(); } });
  const end = (e) => {
    if (P.dragging == null) return;
    const t = posFrom(e); P.dragging = null;
    if (P.isLive()) { if (now() - t < 20) P.goLive(); else P.seekWall(t); }
    else audio().currentTime = t;
    P.renderTimeline();
  };
  bar.addEventListener("pointerup", end); bar.addEventListener("pointercancel", () => { P.dragging = null; });
}

// ------------------------------------------------------------------ scène des skins
// apparence : comme l'appareil, selon l'heure (clair de 7 h à 19 h), toujours sombre ou toujours clair
function themeMode() { return localStorage.getItem("theme") || "auto"; }
function applyTheme() {
  const m = themeMode(), h = new Date().getHours();
  const light = m === "light" || (m === "time" && h >= 7 && h < 19) || (m === "auto" && matchMedia("(prefers-color-scheme: light)").matches);
  document.body.dataset.mode = light ? "light" : "dark";
  const tc = document.querySelector("meta[name=theme-color]");
  if (tc) tc.content = getComputedStyle(document.body).getPropertyValue("--bg").trim() || "#0d0f16";
}
function skin() { return document.body.dataset.skin; }
function setSkin(id, save = true) {
  document.body.dataset.skin = id;
  localStorage.setItem("skin", id);
  const meta = document.querySelector('meta[name=theme-color]');
  meta.content = getComputedStyle(document.body).getPropertyValue("--bg").trim() || "#0d0f16";
  if (save) api("settings", { method: "PUT", body: { skin: id } }).catch(() => {});
  renderStage();
}
function renderStage() {
  const c = P.cur || {}, st = c.station || {}, art = P.artNow();
  const artStyle = art ? `style="background-image:url('${esc(art)}')"` : `style="${tint(c.title)}"`;
  const name = esc(c.title || "Onderra");
  const stage = $("#stage");
  const sk = skin();
  if (sk === "bakelite") {
    stage.innerHTML = `<div class="sc-bakelite"><div class="cab">
      <div class="dial"><div class="scale"><span>−3 h</span><span>−2 h</span><span>−1 h</span><span>DIRECT</span></div>
      <div class="ticks"></div><div class="needle" style="left:96%"></div><div class="stname">${name}</div></div>
      <div class="grille"></div>
      <div class="knobs"><div class="knob" data-knob="vol"></div><div class="lamp"></div><div class="knob" data-knob="tune"></div></div></div></div>`;
  } else if (sk === "cassette") {
    stage.innerHTML = `<div class="sc-cassette"><div class="label"><small>${esc(c.kind === "live" ? "Face A · direct" : "Face B")}</small><span class="lt">${name}</span></div>
      <div class="window"><div class="reel l"></div><div class="reel r"></div></div></div>`;
  } else if (sk === "vinyle") {
    stage.innerHTML = `<div class="sc-vinyle"><div class="disc"><div class="center" ${artStyle}>${art ? "" : initials(c.title)}</div></div><div class="arm"></div></div>`;
  } else if (sk === "neon") {
    const bars = Array.from({ length: 22 }, (_, i) => `<i class="bar" style="--h:${25 + Math.round(Math.abs(Math.sin(i * 1.7)) * 70)}%;animation-delay:${-(i * 0.13).toFixed(2)}s"></i>`).join("");
    stage.innerHTML = `<div class="sc-neon"><div class="ttl">${name}</div><div class="bars">${bars}</div></div>`;
  } else if (sk === "papier") {
    const bars = Array.from({ length: 40 }, (_, i) => `<i style="--h:${20 + Math.round(Math.abs(Math.sin(i * 0.9) * Math.cos(i * 0.31)) * 80)}%;animation-delay:${-(i * 0.07).toFixed(2)}s"></i>`).join("");
    stage.innerHTML = `<div class="sc-papier"><div class="kick">${esc(c.kind === "live" ? "À l'antenne" : c.kind === "rec" ? "Enregistrement" : "Podcast")}</div>
      <h4 class="pt">${name}</h4><p class="ps"></p><div class="wave">${bars}</div></div>`;
  } else {
    stage.innerHTML = `<div class="sc-studio"><i class="ring"></i><i class="ring"></i><i class="ring"></i><div class="art" ${artStyle}>${art ? "" : initials(c.title)}</div></div>`;
  }
  updateStage();
}
function updateStage() {
  const sk = skin(), r = P.range(), span = Math.max(1, r.end - r.start);
  const f = Math.max(0, Math.min(1, ((P.dragging ?? r.pos) - r.start) / span));
  if (sk === "bakelite") {
    const n = $(".sc-bakelite .needle"); if (n) n.style.left = 6 + f * 88 + "%";
    const tune = $('[data-knob="tune"]'); if (tune) tune.style.transform = `rotate(${f * 270 - 135}deg)`;
    const sc = $(".sc-bakelite .scale");
    if (sc && P.isLive() && P.mode === "hls") {
      const marks = [0, 1 / 3, 2 / 3].map((x) => hm(r.start + x * span));
      sc.innerHTML = marks.map((m) => `<span>${m}</span>`).join("") + "<span>DIRECT</span>";
    }
  } else if (sk === "cassette") {
    const l = $(".sc-cassette .reel.l"), rr = $(".sc-cassette .reel.r");
    if (l && rr) { l.style.width = (40 - 22 * f) + "%"; rr.style.width = (18 + 22 * f) + "%"; }
    const lt = $(".sc-cassette .lt"); if (lt) lt.textContent = $(".p-title").textContent;
  } else if (sk === "papier") {
    const pt = $(".sc-papier .pt"), ps = $(".sc-papier .ps");
    if (pt) pt.textContent = $(".p-title").textContent;
    if (ps) ps.textContent = [$(".p-sub").textContent, $(".p-track").textContent].filter(Boolean).join(" — ");
  } else if (sk === "neon") {
    const t = $(".sc-neon .ttl"); if (t) t.textContent = $(".p-title").textContent;
  }
}

// changer de flux pendant l'écoute (internet, DAB+, FM, autre flux internet)
async function sourcePicker(id) {
  let r; try { r = await api(`stations/${encodeURIComponent(id)}/sources`); } catch (e) { return toast(e.message); }
  const kk = (k) => ({ dab: "DAB+", fm: "FM", web: "Internet" })[k];
  const live = r.status && r.status.running ? r.status.source : null;
  sheet(`<h3>Changer de flux</h3>
    <div class="src-list"><div class="src ${r.auto ? "on" : ""}" data-pick="auto"><span class="k">Auto</span><span class="l">Automatique${r.auto ? " · choisi" : ""}<small>selon la priorité des flux (Administration)</small></span></div>
    ${r.sources.map((s) => `<div class="src ${!r.auto && s.active ? "on" : ""}" data-pick="${esc(s.url)}"><span class="k">${kk(s.kind)}</span>
      <span class="l">${esc(s.label)}${live === s.url ? " · en écoute" : ""}${s.ads ? ' <span class="sbadge warn">pub ajoutée</span>' : ""}<small>${esc(s.url)}${s.origin ? " · " + esc(s.origin) : ""}</small></span></div>`).join("")}</div>
    <div class="src" data-pick="__more"><span class="k">＋</span><span class="l">Chercher d'autres flux…<small>${r.sources.length < 2 ? "un seul flux connu pour cette radio : " : ""}annuaire internet et clé radio (DAB+/FM)</small></span></div>
    <div class="hint">L'antenne (DAB+/FM) a moins de retard que les flux internet. La clé ne capte qu'un bouquet ou une fréquence à la fois : un enregistrement en cours garde la priorité.</div>`, null, (card) => {
    card.onclick = async (e) => {
      const b = e.target.closest("[data-pick]"); if (!b) return;
      if (b.dataset.pick === "__more") { closeSheet(); await stationSettings(id); setTimeout(() => { const cd = $("#sheet .sheet-card"); if (cd) loadSources(cd, id, true); }, 250); return; }
      const body = b.dataset.pick === "auto" ? { auto: true } : { url: b.dataset.pick };
      try {
        const ns = await api(`stations/${encodeURIComponent(id)}/source`, { method: "PUT", body });
        const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = ns;
        closeSheet(); toast(body.auto ? "Flux automatique" : `Écoute par ${srcKind(body.url)}…`);
        P.playStation(ns, { open: true, fresh: true });
      } catch (err) { toast(err.message); }
    };
  });
}

// ------------------------------------------------------------------ lecteur : ouverture, actions
function zapStations() { return (S.stations || []).filter((s) => s.favorite && !s.hidden); }
// le grand lecteur et les fenêtres du bas comptent comme une page : la touche Retour (télécommande, Android) les ferme
function pushLayer(kind) { if (!(history.state && history.state.layer === kind)) history.pushState({ layer: kind }, "", location.href); }
function popLayer(kind) {
  // après coup : si on vient de changer de page ou de rouvrir une fenêtre, on ne touche pas à l'historique
  setTimeout(() => {
    const still = kind === "sheet" ? $("#sheet").classList.contains("open") : $("#player").classList.contains("open");
    if (!still && history.state && history.state.layer === kind) { LAYER_POP = true; history.back(); }
  }, 0);
}
let LAYER_POP = false;
function openPlayer() {
  renderStage(); $("#player").classList.add("open"); $("#player").setAttribute("aria-hidden", "false"); pushLayer("player"); NAV.layers();
  if (!document.activeElement || document.activeElement === document.body || !$("#player").contains(document.activeElement)) setTimeout(() => { const b = $("#player [data-act=play]"); if (b) b.focus({ preventScroll: true }); }, 50);
}
function closePlayer(fromBack = false) {
  const was = $("#player").classList.contains("open");
  $("#player").classList.remove("open"); $("#player").setAttribute("aria-hidden", "true");
  if (was && !fromBack) popLayer("player");
  if (was && $("#player").contains(document.activeElement)) document.activeElement.blur();
  NAV.layers(); if (was) NAV.restoreSoon();
}

async function playerAction(act) {
  const c = P.cur;
  if (act === "close") return closePlayer();
  if (act === "skins") return openSettings(true);
  if (act === "cast") return openCast();
  if (act === "together") return TOG.begin();
  if (act === "togleave") return TOG.leave();
  if (act === "source") { if (c && P.isLive()) sourcePicker(c.id); return; }
  if (act === "stpage") { if (c && P.isLive()) { closePlayer(); location.hash = "#/station/" + encodeURIComponent(c.id); } return; }
  if (act === "play") return P.toggle();
  if (act === "back") return P.jump(-30);
  if (act === "fwd") return P.jump(30);
  if (act === "live") return P.goLive();
  if (act === "speed") {
    const speeds = [1, 1.25, 1.5, 1.75, 2, 0.8];
    P.speed = speeds[(speeds.indexOf(P.speed) + 1) % speeds.length];
    audio().playbackRate = P.speed; P.render(); return;
  }
  if (act === "sleep") return sleepSheet();
  if (act === "recmenu") return recMenu();
  if (act === "more") return moreMenu();
  if (act === "share") return shareSheet();
  if (act === "admark") return adMark();
  if (act === "recalways") {
    const s = c && P.isLive() ? P.onAir(now()) : null;
    if (!s) return toast("Pas d'émission connue en ce moment : ajoutez-la depuis la grille de la radio");
    return progSheet({ station: c.id, start: s.start, end: s.end, title: s.title, subtitle: s.subtitle, hosts: s.hosts || null, description: s.description || null, image: s.image || null });
  }
  if (!c || !P.isLive()) return;
  const w = P.wall();
  if (act === "showstart") { const s = P.onAir(w); if (s) P.seekWall(s.start + 2); return; }
  if (act === "clip") {
    const start = Math.max(P.buf?.first || w - 1800, w - 1800);
    const s = P.onAir(w);
    try {
      await api("recordings", { method: "POST", body: { station_id: c.id, start, end: w, exact: true, title: `${s ? s.title : c.title} (extrait ${hm(start)}–${hm(w)})` } });
      toast("Extrait gardé dans Mes émissions");
    } catch (e) { toast(e.message); }
    return;
  }
  if (act === "rec") {
    const s = P.onAir(now());
    const end = s && s.end > now() + 60 ? s.end : now() + 3600;
    try {
      await api("recordings", { method: "POST", body: { station_id: c.id, start: Math.min(w, now()), end, title: s ? s.title : c.title } });
      toast(`Enregistrement jusqu'à ${hm(end)}`);
    } catch (e) { toast(e.message); }
  }
}

// boutons regroupés du lecteur
function menuSheet(title, rows) {
  sheet(`<h3>${esc(title)}</h3><div class="mrows">${rows.filter(Boolean).map(([a, t, sub]) => `<button class="mrow" data-sheet-act="${a}"><b>${esc(t)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}</button>`).join("")}</div>`,
    (act) => { closeSheet(); playerAction(act); });
}
function recMenu() {
  const c = P.cur; if (!c || !P.isLive()) return;
  const w = P.wall(), s = P.onAir(now()), end = s && s.end > now() + 60 ? s.end : now() + 3600;
  menuSheet("Enregistrer", [
    ["rec", "La suite", s ? `${s.title}, jusqu'à ${hm(end)}` : `pendant 1 h, jusqu'à ${hm(end)}`],
    s && ["recalways", "Cette émission à chaque fois", `${s.title} · choisir les jours et ce qu'on garde`],
    ["clip", "Les 30 dernières minutes", `déjà dans le tampon, jusqu'à ${hm(w)}`],
  ]);
}
function moreMenu() {
  const c = P.cur; if (!c) return;
  const live = P.isLive(), w = live ? P.wall() : 0, s = live ? P.onAir(w) : null;
  const nsrc = live && c.station && c.station.sources ? c.station.sources.length : 0;
  menuSheet("Plus", [
    live && s && P.buf?.first && s.start >= P.buf.first - 5 && ["showstart", "Reprendre au début de l'émission", `${s.title}, depuis ${hm(s.start)}`],
    ["cast", "Écouter sur…", "une ou plusieurs enceintes de la maison"],
    TOG.on ? ["togleave", "Quitter l'écoute commune", "cet appareil reprend sa liberté"] : ["together", "Écouter ensemble", "d'autres téléphones ou ordinateurs suivent la même écoute, calés à la seconde"],
    live && ["stpage", "Grille de la radio", c.title],
    ["skins", "Habillage du lecteur", "skins et thème"],
  ]);
}

// minuterie avec fondu, et réveils sur une enceinte
function sleepSheet() {
  const c = P.cur, a = audio();
  const show = c && P.isLive() ? P.onAir(now()) : null;
  const left = c && !P.isLive() && a.duration && isFinite(a.duration) ? (a.duration - a.currentTime) / a.playbackRate : 0;
  const opts = [[15, "15 min"], [30, "30 min"], [45, "45 min"], [60, "1 h"], [90, "1 h 30"]].map(([m, l]) => `<button class="chip ${P.sleepAt && Math.abs(P.sleepAt - now() - m * 60) < 60 ? "on" : ""}" data-sheet-act="sleep:${m * 60}">${l}</button>`);
  if (show && show.end > now() + 60) opts.push(`<button class="chip" data-sheet-act="sleep:${Math.round(show.end - now())}">Fin de l'émission (${hm(show.end)})</button>`);
  if (left > 60) opts.push(`<button class="chip" data-sheet-act="sleep:${Math.round(left)}">Fin de l'épisode (${human(left)})</button>`);
  sheet(`<h3>Minuterie</h3><p class="muted" style="margin-top:-4px">Le son baisse doucement pendant la dernière minute, puis s'arrête.</p>
    <div class="chips wrap">${opts.join("")}${P.sleepAt ? '<button class="chip" data-sheet-act="sleep:0">Désactiver</button>' : ""}</div>
    <h3 style="margin-top:18px">Réveil</h3><p class="muted" style="margin-top:-4px">Une radio qui démarre toute seule sur une enceinte de la maison (Music Assistant), le son qui monte doucement.</p>
    <button class="btn ghost" data-sheet-act="alarms">⏰ Mes réveils…</button>`, (act) => {
    if (act === "alarms") return openAlarms();
    if (!act.startsWith("sleep:")) return;
    const sec = +act.slice(6);
    P.sleepAt = sec ? now() + sec : 0; audio().volume = 1;
    toast(sec ? `Arrêt à ${hm(P.sleepAt)}` : "Minuterie désactivée"); closeSheet(); P.render();
  });
}
const DAYNAMES = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
function daysLabel(d) {
  if (d === "0123456") return "tous les jours"; if (d === "01234") return "du lundi au vendredi"; if (d === "56") return "le week-end";
  return d.split("").map((x) => DAYS[+x]).join(" ");
}
async function openAlarms() {
  let alarms = [], players = [], perr = "";
  try { alarms = await api("alarms"); } catch (e) { return toast(e.message); }
  try { players = (await api("cast/players")).filter((p) => p.state !== "unavailable"); } catch (e) { perr = e.message; }
  const sts = S.stations.filter((s) => s.favorite);
  const name = (id, list, k = "id") => (list.find((x) => x[k] === id) || {}).name || id;
  const form = { time: "07:00", days: "01234", station_id: (P.cur && P.isLive() && P.cur.id) || (sts[0] && sts[0].id) || "", entity_id: (players[0] || {}).entity_id || "", volume: 30, fade: true };
  const draw = () => `<h3>Réveils</h3>
    ${alarms.length ? `<div class="list" style="margin:10px 0 18px">${alarms.map((x, i) => `<div class="item"><div class="txt"><b>${x.time} · ${esc(name(x.station_id, sts))}</b>
      <small>${daysLabel(x.days)} · ${esc(name(x.entity_id, players, "entity_id"))} · volume ${x.volume} %${x.fade ? " en douceur" : ""}</small></div>
      <div class="acts"><button class="${x.enabled ? "on" : ""}" data-sheet-act="tog:${i}" aria-label="Activer">${x.enabled ? "●" : "○"}</button><button data-sheet-act="del:${i}" aria-label="Supprimer">${ICON.trash}</button></div></div>`).join("")}</div>` : '<p class="muted">Aucun réveil pour l\'instant.</p>'}
    ${perr ? `<p class="hint">Enceintes indisponibles : ${esc(perr)}. Renseignez Home Assistant dans Réglages.</p>` : `
    <h4 class="sh-k">Nouveau réveil</h4>
    <div class="row"><div class="field" style="flex:1"><label>Heure</label><input type="time" name="time" value="${form.time}"></div>
      <div class="field" style="flex:1"><label>Volume</label><select name="volume">${[10, 15, 20, 25, 30, 40, 50, 60].map((v) => `<option ${v === form.volume ? "selected" : ""}>${v}</option>`).join("")}</select></div></div>
    <div class="field"><label>Jours</label><div class="chips wrap" data-days>${DAYS.map((d, i) => `<button type="button" class="chip ${form.days.includes(String(i)) ? "on" : ""}" data-day="${i}">${d}</button>`).join("")}</div></div>
    <div class="field"><label>Radio</label><select name="station">${sts.map((s) => `<option value="${esc(s.id)}" ${s.id === form.station_id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
    <div class="field"><label>Enceinte</label><select name="player">${players.map((p) => `<option value="${esc(p.entity_id)}" ${p.entity_id === form.entity_id ? "selected" : ""}>${esc(p.name)}${p.music_assistant ? " · Music Assistant" : ""}</option>`).join("")}</select></div>
    <label class="switch"><span><b>Son qui monte doucement</b><br><small class="muted">De très bas jusqu'au volume choisi, en 3 minutes.</small></span><input type="checkbox" name="fade" ${form.fade ? "checked" : ""}></label>
    <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn" data-sheet-act="add">Ajouter le réveil</button></div>`}`;
  const save = async (card) => { alarms = await api("alarms", { method: "PUT", body: alarms }); card.innerHTML = draw(); };
  sheet(draw(), async (act, card) => {
    try {
      if (act === "add") {
        const days = $$("[data-day].on", card).map((b) => b.dataset.day).join("");
        if (!days) return toast("Choisissez au moins un jour");
        alarms.push({ time: card.querySelector("[name=time]").value, days, station_id: card.querySelector("[name=station]").value,
          entity_id: card.querySelector("[name=player]").value, volume: +card.querySelector("[name=volume]").value, fade: card.querySelector("[name=fade]").checked, enabled: true });
        await save(card); toast("Réveil ajouté");
      }
      if (act.startsWith("tog:")) { const x = alarms[+act.slice(4)]; x.enabled = !x.enabled; await save(card); }
      if (act.startsWith("del:")) { alarms.splice(+act.slice(4), 1); await save(card); toast("Réveil supprimé"); }
    } catch (e) { toast(e.message); }
  }, (card) => card.addEventListener("click", (e) => { const d = e.target.closest("[data-day]"); if (d) d.classList.toggle("on"); }));
}

// ---- coupe-pub
async function adMark() {
  const c = P.cur; if (!c || c.kind !== "rec") return;
  const t = audio().currentTime;
  if (P.adA == null || P.adKey !== c.key) {
    P.adA = t; P.adKey = c.key; P.render();
    return toast("Début de la pub noté : laissez passer la pub, puis touchez « Fin de la pub »");
  }
  const a = P.adA; P.adA = null; P.render();
  if (t - a < 5) return toast("Marquez la fin après la pub (au moins 5 s après le début)");
  try {
    const r = await api(`recordings/${c.key.slice(4)}/ads/learn`, { method: "POST", body: { start: a, end: t, in_cut: true } });
    toast(r.learned ? "Pub coupée et jingles appris : Onderra les cherche dans les autres enregistrements de la radio" : "Pub coupée (pas de jingle net autour : marquez-en une autre)");
  } catch (e) { toast(e.message); }
}
const clock = (sec) => dur(sec);
async function adsSheet(rid) {
  let d;
  try { d = await api(`recordings/${rid}/ads`); } catch (e) { return toast(e.message); }
  const cuts = d.cuts.map((c) => ({ ...c }));
  const draw = () => `<h3>Coupe-pub</h3>
    <p class="muted" style="margin-top:-4px">${d.state === "en cours" ? "Recherche et coupe en cours…" : d.summary.count ? `${d.summary.count} page${d.summary.count > 1 ? "s" : ""} de pub coupée${d.summary.count > 1 ? "s" : ""}, ${human(d.summary.seconds)} en moins.` : "Aucune pub coupée dans cet enregistrement."}
      ${d.editable ? `L'original est gardé ${d.keep_days} jours : chaque coupure peut être remise.` : "L'original n'est plus gardé : coupures figées."}</p>
    ${cuts.length ? `<div class="list" style="margin:10px 0 14px">${cuts.map((c, i) => `<div class="item"><div class="txt"><b style="${c.on ? "" : "text-decoration:line-through;opacity:.6"}">${clock(c.start)} → ${clock(c.end)} · ${human(c.end - c.start)}</b>
      <small>${esc(c.source)}${c.score ? ` · ressemblance ${Math.round(c.score * 100)} %` : ""}${c.on ? "" : " · remise"}</small></div>
      <div class="acts"><button data-sheet-act="hear:${i}" aria-label="Écouter ce passage">${ICON.play}</button>${d.editable ? `<button class="btn ghost small" data-sheet-act="tog:${i}">${c.on ? "Remettre" : "Couper"}</button>` : ""}</div></div>`).join("")}</div>` : ""}
    ${d.editable && cuts.some((c, i) => c.on !== d.cuts[i].on) ? `<div class="row" style="justify-content:flex-end;margin-bottom:12px"><button class="btn" data-sheet-act="apply">Appliquer</button></div>` : ""}
    ${d.podcast ? `<p class="muted small" style="margin:-2px 2px 10px">Comparé au podcast ${d.podcast.episodes && d.podcast.episodes.length ? `« ${esc(d.podcast.episodes[0])} »` : ""} : ${d.podcast.cuts ? `${d.podcast.cuts} passage${d.podcast.cuts > 1 ? "s" : ""} absent${d.podcast.cuts > 1 ? "s" : ""} du podcast` : esc(d.podcast.why || "rien de plus que le podcast")} (${Math.round((d.podcast.cover || 0) * 100)} % retrouvé).</p>`
      : d.podcast_candidates && d.podcast_candidates.length ? `<p class="muted small" style="margin:-2px 2px 10px">Podcast du jour trouvé : la comparaison se fait dans l'heure.</p>` : ""}
    <div class="hint" style="margin-bottom:10px"><b>Avec un podcast</b> : abonnez-vous au podcast de l'émission (onglet Podcasts). Onderra compare l'enregistrement à l'épisode du jour et coupe tout ce que le podcast n'a pas (pubs, flashs).<br><b>Apprendre une pub</b> : écoutez l'enregistrement et, dans le lecteur, touchez « ✂ Marquer une pub » au début de la page de pub, puis à la fin. Onderra coupe ce passage, retient les jingles qui l'encadrent et les cherche dans les enregistrements de la radio. Les marqueurs des régies (RMC, BFM…) sont lus tout seuls.</div>
    <div class="row" style="justify-content:space-between;gap:8px">
      <span class="muted small">${d.jingles.length ? `${d.jingles.length} jingle${d.jingles.length > 1 ? "s" : ""} appris pour cette radio · <button class="link" data-sheet-act="forget" style="color:var(--accent)">oublier</button>` : "Aucun jingle appris pour cette radio"}</span>
      <div class="row" style="gap:8px"><button class="btn ghost small" data-sheet-act="play">${ICON.play} Écouter</button>${d.editable ? '<button class="btn ghost small" data-sheet-act="detect">Relancer la recherche</button>' : ""}</div></div>`;
  const poll = async (card) => {
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      try { d = await api(`recordings/${rid}/ads`); } catch (_) { return; }
      if (d.state !== "en cours") break;
    }
    cuts.splice(0, cuts.length, ...d.cuts.map((c) => ({ ...c })));
    if ($("#sheet").classList.contains("open")) card.innerHTML = draw();
    if (location.hash.startsWith("#/library")) route();
  };
  sheet(draw(), async (act, card) => {
    try {
      if (act.startsWith("tog:")) { const c = cuts[+act.slice(4)]; c.on = !c.on; card.innerHTML = draw(); return; }
      if (act.startsWith("hear:")) {  // le passage dans l'original, avec 5 s avant
        const c = cuts[+act.slice(5)];
        closeSheet(); P.playFile({ kind: "rec", url: `api/recordings/${rid}/audio?orig=1`, title: "Passage coupé", sub: `${clock(c.start)} → ${clock(c.end)}`, position: Math.max(0, c.start - 5) }); openPlayer();
        return;
      }
      if (act === "play") { const recs = await api("recordings"); const r = recs.find((x) => x.id === rid); if (r) { closeSheet(); P.playFile({ kind: "rec", ...recItem(r) }); openPlayer(); } return; }
      if (act === "apply") { await api(`recordings/${rid}/ads`, { method: "PUT", body: { cuts } }); d.state = "en cours"; card.innerHTML = draw(); poll(card); return; }
      if (act === "detect") { await api(`recordings/${rid}/ads/detect`, { method: "POST" }); d.state = "en cours"; card.innerHTML = draw(); poll(card); return; }
      if (act === "forget") {
        if (!confirm("Oublier les jingles appris pour cette radio ? Les coupures déjà faites restent.")) return;
        for (const j of d.jingles) await api(`adcut/jingles/${j.id}`, { method: "DELETE" });
        d.jingles = []; card.innerHTML = draw(); toast("Jingles oubliés");
      }
    } catch (e) { toast(e.message); }
  }, (card) => { if (d.state === "en cours") poll(card); });
}

// partager un extrait de ce qu'on vient d'entendre
function shareSheet() {
  const c = P.cur; if (!c || !P.isLive()) return;
  const w = P.wall(), s = P.onAir(w);
  sheet(`<h3>Partager un extrait</h3><p class="muted" style="margin-top:-4px">Ce que vous venez d'entendre sur ${esc(c.title)}, jusqu'à ${hm(w)}.</p>
    <div class="chips wrap">${[[30, "Les 30 dernières secondes"], [60, "La dernière minute"], [120, "Les 2 dernières minutes"], [300, "Les 5 dernières minutes"]].map(([d, l]) => `<button class="chip" data-sheet-act="clip:${d}">${l}</button>`).join("")}</div>
    <div data-clipres></div>`, async (act, card) => {
    const r = S.lastClip;
    if (act.startsWith("clip:")) {
      const d = +act.slice(5), box = card.querySelector("[data-clipres]");
      box.innerHTML = '<div class="spinner"></div>';
      try {
        S.lastClip = await api("clips", { method: "POST", body: { station_id: c.id, start: w - d, end: w, title: s ? `${s.title} · ${c.title}` : c.title } });
        box.innerHTML = `<div class="code" style="margin-top:12px">${esc(S.lastClip.url)}</div>
          <div class="row" style="gap:8px;margin-top:10px">${navigator.share ? '<button class="btn" data-sheet-act="share">Partager le lien</button>' : ""}
          <button class="btn ${navigator.share ? "ghost" : ""}" data-sheet-act="file">Partager le fichier</button><button class="btn ghost" data-sheet-act="copy">Copier le lien</button>
          <a class="btn ghost" href="${esc(S.lastClip.audio)}" download>Télécharger</a></div>
          <p class="hint">Le lien s'ouvre pour qui peut joindre Onderra (la maison). Pour quelqu'un d'autre, envoyez le fichier. Extrait gardé 30 jours.</p>`;
      } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
    }
    if (!r) return;
    if (act === "share") navigator.share({ title: r.title, url: r.url }).catch(() => {});
    if (act === "copy") copyText(r.url);
    if (act === "file") {
      try {
        const b = await (await fetch(r.audio)).blob();
        const f = new File([b], (r.title || "extrait").replace(/[\\/:*?"<>|]/g, "-").slice(0, 80) + ".m4a", { type: "audio/mp4" });
        if (navigator.canShare && navigator.canShare({ files: [f] })) await navigator.share({ files: [f], title: r.title });
        else { const l = document.createElement("a"); l.href = URL.createObjectURL(f); l.download = f.name; l.click(); }
      } catch (e) { if (e.name !== "AbortError") toast(e.message); }
    }
  });
}
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); toast("Lien copié"); }
  catch (_) { // http sur le réseau local : pas de presse-papiers « moderne »
    const ta = document.createElement("textarea"); ta.value = t; document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); toast("Lien copié"); } catch (__) { toast("Copie impossible"); }
    ta.remove();
  }
}

// ------------------------------------------------------------------ filtres : une seule façon de filtrer partout
// un sélecteur principal, une recherche, un bouton « Filtres » (feuille) et des pastilles retirables
const FB = {};
function filterBar(c) {
  FB[c.id] = c;
  const groups = c.groups || [];
  const pills = [];
  for (const g of groups) {
    if (g.allToggle) {  // radios : tout coché = pas de pastille ; rien = une pastille « Aucune radio »
      if (!g.value.length) pills.push(`<button class="fpill" data-fpill="${c.id}|${g.key}|">${esc(g.none || "Aucune")}<i>×</i></button>`);
      else if (g.value.length < g.options.length) for (const v of g.value) { const o = g.options.find((x) => x[0] === v); if (o) pills.push(`<button class="fpill" data-fpill="${c.id}|${g.key}|${esc(v)}">${o[2] || esc(o[1])}<i>×</i></button>`); }
      continue;
    }
    const vals = g.multi ? g.value : g.value !== g.def ? [g.value] : [];
    for (const v of vals) {
      const o = g.options.find((x) => x[0] === v); if (!o) continue;
      pills.push(`<button class="fpill" data-fpill="${c.id}|${g.key}|${esc(v)}" aria-label="Retirer ${esc(o[1])}">${o[2] || esc(o[1])}<i>×</i></button>`);
    }
  }
  const search = c.search != null ? `<label class="fsearch">${ICON.search}<input type="search" data-fq="${c.id}" placeholder="${esc(c.searchPh || "Rechercher")}" value="${esc(c.search)}" enterkeyhint="search"></label>` : "";
  return `<div class="fbar">
    ${c.seg ? `<div class="fseg-row"><div class="seg fseg">${c.seg.map(([k, l]) => `<button class="${c.segVal === k ? "on" : ""}" data-fseg="${c.id}|${esc(k)}">${l}</button>`).join("")}</div>${c.segExtra || ""}</div>` : ""}
    ${search || groups.length ? `<div class="frow">${search}${groups.length ? `<button class="fbtn ${pills.length ? "on" : ""}" data-fopen="${c.id}">${ICON.filter}<span>Filtres${pills.length ? ` · ${pills.length}` : ""}</span></button>` : ""}</div>` : ""}
    ${pills.length ? `<div class="fpills">${pills.join("")}<button class="link" data-freset="${c.id}">Tout effacer</button></div>` : ""}</div>`;
}
function fSet(id, k, v) {
  const c = FB[id], g = c && (c.groups || []).find((x) => x.key === k); if (!g) return;
  const all = g.options.map((o) => o[0]);
  const nv = g.allToggle ? (v === "" ? (g.value.length === all.length ? [] : all) : g.value.includes(v) ? g.value.filter((x) => x !== v) : [...g.value, v])
    : g.multi ? (v === "" ? [] : g.value.includes(v) ? g.value.filter((x) => x !== v) : [...g.value, v]) : (g.value === v && g.def != null ? g.def : v);
  g.value = nv; c.set(k, nv);
}
function openFilters(id) {
  const draw = () => {
    const c = FB[id];
    return `<h3>Filtres</h3>${(c.groups || []).map((g) => `<div class="field"><label>${g.label}${g.multi ? ' <small class="muted">· plusieurs choix possibles</small>' : ""}</label>
      <div class="chips wrap">${g.multi ? `<button class="chip ${(g.allToggle ? g.value.length === g.options.length : !g.value.length) ? "on" : ""}" data-sheet-act="f|${g.key}|">${g.all || "Toutes"}</button>` : ""}${g.options.map((o) => {
        const on = g.multi ? g.value.includes(o[0]) : g.value === o[0];
        return `<button class="chip ${o[2] ? "stchip" : ""} ${on ? "on" : ""}" data-sheet-act="f|${g.key}|${esc(o[0])}">${o[2] || esc(o[1])}</button>`;
      }).join("")}</div></div>`).join("")}
      <div class="row" style="justify-content:space-between;margin-top:8px"><button class="btn ghost" data-sheet-act="reset">Tout effacer</button><button class="btn" data-sheet-act="close">Voir le résultat</button></div>`;
  };
  if (!FB[id]) return;
  sheet(draw(), async (act, card) => {
    if (act === "close") return closeSheet();
    if (act === "reset") FB[id].reset();
    else { const [, k, ...v] = act.split("|"); fSet(id, k, v.join("|")); }
    await FB[id].refresh();
    card.innerHTML = draw();
  });
}

// ------------------------------------------------------------------ vues
const views = {};
let viewTimer = null;

// position de défilement gardée par page : on retrouve sa place en revenant en arrière
const SCROLL = {};
let routeKey = null;
// deux pages par onglet : Mes émissions = enregistrements + podcasts, Chercher = radios + tout
const PAGE_TABS = { library: [["#/library", "Enregistrements"], ["#/podcasts", "Podcasts"]], explore: [["#/explore", "Trouver des radios"], ["#/search", "Chercher partout"]] };
function pageTabs(v, name) {
  const grp = { library: "library", podcasts: "library", explore: "explore", search: "explore" }[name];
  if (!grp || $(".pagetabs", v)) return;
  const cur = "#/" + name;
  v.insertAdjacentHTML("afterbegin", `<nav class="pagetabs seg" aria-label="Rubriques">${PAGE_TABS[grp].map(([h, l]) => `<a href="${h}" class="${h === cur ? "on" : ""}" ${h === cur ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>`);
}
function route() {
  const h = location.hash.replace(/^#\/?/, "");
  const [name, arg] = h.split("/");
  const tab = { "": "listen", guide: "guide", explore: "explore", podcasts: "library", podcast: "library", library: "library", station: "guide", admin: "", search: "explore", poste: "listen" }[name] ?? "listen";
  $$("#tabs a").forEach((a) => a.classList.toggle("on", a.dataset.tab === tab));
  $("#btn-search").classList.toggle("on", tab === "search");
  clearInterval(viewTimer);
  const key = location.hash || "#/";
  if (routeKey !== null) SCROLL[routeKey] = window.scrollY;
  const same = routeKey === key;
  routeKey = key;
  const target = SCROLL[key] || 0;
  const v = $("#view");
  v.dataset.view = name || "listen";
  if (!same) { v.innerHTML = '<div class="spinner"></div>'; window.scrollTo(0, 0); if ($("#sheet").classList.contains("open") && !S.loginReject) closeSheet(); }
  else v.style.minHeight = v.offsetHeight + "px"; // même page (filtre changé) : pas de saut
  const fn = { "": views.listen, guide: views.guide, explore: views.explore, podcasts: views.podcasts, podcast: views.podcast, library: views.library, station: views.station, admin: views.admin, search: views.search, poste: views.poste }[name] || views.listen;
  return fn(v, arg ? decodeURIComponent(arg) : undefined)
    .catch((e) => { v.innerHTML = e.offline ? offlinePage() : `<div class="empty"><b>Oups</b>${esc(e.message)}</div>`; })
    .finally(() => { v.style.minHeight = ""; pageTabs(v, name); if (!same && target) requestAnimationFrame(() => window.scrollTo(0, target)); NAV.restoreSoon(); });
}

// garde-fou : la clé enregistre une autre fréquence
function keyBusy(st, d) {
  const r = d.busy.recording;
  sheet(`<h3>Clé radio occupée</h3><p style="font-size:15px">${esc(d.message)}</p>
    <p class="muted" style="font-size:13px">La clé ne capte qu'un bouquet DAB+ ou une fréquence FM à la fois. Onderra ne coupe jamais un enregistrement tout seul.</p>
    <div class="row" style="justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:10px"><button class="btn ghost" data-sheet-act="keep">Garder l'enregistrement</button>
    ${r ? `<button class="btn" data-sheet-act="stop">Arrêter l'enregistrement et écouter ${esc(st.name)}</button>` : ""}</div>`, async (act) => {
    if (act === "keep") return closeSheet();
    if (act !== "stop") return;
    if (!confirm(`Arrêter maintenant l'enregistrement « ${r.title} » ? Ce qui est déjà enregistré est gardé.`)) return;
    try { await api(`recordings/${r.id}/stop`, { method: "POST" }); closeSheet(); toast("Enregistrement arrêté, changement de fréquence…"); setTimeout(() => P.playStation(st, { open: true }), 2500); }
    catch (e) { toast(e.message); }
  });
}

// source réellement reçue : antenne, internet, secours, sport en direct
function srcKind(url) { return !url ? "" : url.startsWith("dab://") ? "DAB+" : url.startsWith("fm://") ? "FM" : "internet"; }
function srcBadge(b) {
  if (!b || !b.running || !b.source) return "";
  const k = srcKind(b.source);
  if (b.sport && (k !== "internet" || b.has_air)) return `<span class="sbadge sport ${k === "internet" ? "warn" : ""}" title="${esc(b.note || "Sport en direct")}">⚽ DIRECT · ${k}${k === "internet" ? " (secours)" : ""}</span>`;
  if (b.fallback || /occupée/.test(b.note || "")) return `<span class="sbadge warn" title="${esc(b.note || "")}">${k} (secours)</span>`;
  return k !== "internet" ? `<span class="sbadge air">📡 ${k}</span>` : "";
}
function viaBadges(via) {
  const v = new Set((via || "").split(",").filter(Boolean)); if (!v.size) return "";
  const k = ["dab", "fm", "web"].filter((x) => v.has(x)).map((x) => ({ dab: "DAB+", fm: "FM", web: "internet" })[x]).join(" + ");
  return (v.has("sport") ? `<span class="sbadge sport">⚽ DIRECT · ${k}</span>` : `<span class="sbadge ${v.has("dab") || v.has("fm") ? "air" : ""}">${k}</span>`) +
    (v.has("secours") ? ' <span class="sbadge warn">secours</span>' : "");
}

function stationCard(st) {
  const playing = P.cur && P.cur.id === st.id && !audio().paused;
  const on = st.on_air;
  let bar = "";
  if (on && on.end > on.start) bar = `<div class="bar"><i style="width:${Math.min(100, ((now() - on.start) / (on.end - on.start)) * 100)}%"></i></div>`;
  const rw = st.buffer && st.buffer.first ? now() - st.buffer.first : 0;
  const badge = rw > 120 ? `<span class="badge rw">↺ ${human(rw)}</span>` : st.always_buffer ? '<span class="badge">↺ tampon</span>' : "";
  const line = srcBadge(st.buffer) + (on ? esc(on.title) : st.now_playing ? "♪ " + esc(st.now_playing.title) : '<span class="muted">En direct</span>');
  return `<div class="st ${playing ? "playing" : ""}" role="button" tabindex="0" data-play="${esc(st.id)}">${badge}${logo(st)}
    <div><div class="name">${playing ? '<span class="eq"><i></i><i></i><i></i></span>' : ""}${esc(st.name)}</div>
    <div class="show">${line}</div>${st.next_show ? `<div class="next">Ensuite ${hm(st.next_show.start)} · ${esc(st.next_show.title)}</div>` : ""}
    <a class="st-grid" href="#/station/${encodeURIComponent(st.id)}">Grille ›</a></div>${bar}</div>`;
}

function nowCard(st) {
  const on = st.on_air, np = st.now_playing;
  const playing = P.cur && P.cur.id === st.id && !audio().paused;
  const img = on && on.image;
  const pct = on && on.end > on.start ? Math.min(100, ((now() - on.start) / (on.end - on.start)) * 100) : 0;
  const rw = st.buffer && st.buffer.first ? now() - st.buffer.first : 0;
  return `<div class="nowc ${playing ? "playing" : ""}" role="button" tabindex="0" data-play="${esc(st.id)}">
    <div class="nowc-bg" style="${img ? `background-image:url('${esc(img)}')` : tint(st.name)}"></div>
    <div class="nowc-top">${logo(st, "thumb")}<b>${playing ? '<span class="eq"><i></i><i></i><i></i></span>' : ""}${esc(st.name)}</b>
      <button class="icon-btn nowc-more" data-stsettings="${esc(st.id)}" aria-label="Options de ${esc(st.name)}">${ICON.more}</button></div>
    <div class="nowc-main"><div class="nowc-badges">${S.recNow && S.recNow.has(st.id) ? '<span class="sbadge rec">● Enregistre</span>' : ""}${srcBadge(st.buffer)}${rw > 120 ? `<span class="sbadge">↺ ${human(rw)}</span>` : ""}</div>
      <h3>${esc(on ? on.title : np ? np.title : "En direct")}</h3>
      ${on && on.hosts ? `<p>avec ${esc(on.hosts)}</p>` : on && on.subtitle ? `<p>${esc(on.subtitle)}</p>` : ""}
      ${on && np ? `<p class="np">♪ ${esc(np.title)}</p>` : ""}</div>
    ${on ? `<div class="nowc-time"><span>${hm(on.start)}</span><div class="bar"><i style="width:${pct}%"></i></div><span>${hm(on.end)}</span></div>` : ""}
    <div class="nowc-next">${st.next_show ? `Ensuite ${hm(st.next_show.start)} · ${esc(st.next_show.title)}` : "&nbsp;"}</div>
    <a class="nowc-grid" href="#/station/${encodeURIComponent(st.id)}">Grille ›</a></div>`;
}
function recItem(r) {
  return { url: `api/recordings/${r.id}/audio`, title: r.title, sub: `${r.station_name || ""} · ${dayLabel(r.start)} ${hm(r.start)}`, art: r.logo || r.favicon, key: `rec:${r.id}`, position: r.progress ? r.progress.position : 0, duration: r.end - r.start };
}
function resumeRow(p) {
  const m = p.meta || {}, pct = p.duration ? Math.min(100, (p.position / p.duration) * 100) : 0;
  return `<button class="item" data-resume='${esc(JSON.stringify({ kind: m.kind || "episode", url: m.url, title: m.title, sub: m.sub, art: m.art, key: p.item, position: p.position, duration: p.duration }))}'>
    ${m.art ? `<div class="thumb fit img" style="background-image:url('${esc(m.art)}')"></div>` : `<div class="thumb">${ICON.play}</div>`}
    <div class="txt"><b>${esc(m.title || "")}</b><small>${esc(m.sub || "")}${p.duration ? ` · reste ${human(p.duration - p.position)}` : ""} · ${ago(p.updated)}</small><div class="pbar"><i style="width:${pct}%"></i></div></div>
    <div class="side">${ICON.play}</div></button>`;
}
// qui écoute (appareils) et quelles radios tournent sur le serveur, avec de quoi les couper
const LISTEN = { data: null };
function earsBox(d) {
  if (!d) return "";
  const t = now();
  const others = d.listeners.filter((l) => l.client !== CID);
  const me = d.listeners.find((l) => l.client === CID);
  const rows = d.listeners.map((l) => `<div class="item ear"><div class="thumb">${/iPhone|Android|Téléphone/.test(l.name) ? "📱" : /iPad|Tablette/.test(l.name) ? "▭" : "🖥"}</div>
    <div class="txt"><b>${esc(l.name)}${l.client === CID ? ' <span class="me">cet appareil</span>' : ""}</b>
    <small>${l.playing ? "" : "en pause · "}${esc(l.station_name || l.title || "")}${l.kind && l.kind !== "live" ? " · " + esc(l.title || "") : ""} · ${t - l.since < 60 ? "à l'instant" : "depuis " + human(t - l.since)}</small></div>
    <button class="btn ghost small" data-earstop="${esc(l.client)}" data-name="${esc(l.name)}">Couper</button></div>`).join("");
  const radios = d.radios.map((r) => `<div class="item ear"><div class="txt"><b>${esc(r.station_name || r.station_id)}</b>
    <small>${r.why.length ? esc(r.why.join(" · ")) : "ouverte, personne n'écoute (fermeture automatique)"} · ${t - r.since < 60 ? "ouverte à l'instant" : "ouverte depuis " + human(t - r.since)}</small></div>
    ${r.closable ? `<button class="btn ghost small" data-radioclose="${esc(r.station_id)}" data-name="${esc(r.station_name || "")}">Fermer</button>` : `<span class="lock" title="Sert à un enregistrement ou à une émission préchargée">🔒</span>`}</div>`).join("");
  if (!rows && !radios) return "";
  return `<section class="section ears"><div class="section-head"><h2>À l'écoute</h2><button class="link" data-rename>Renommer cet appareil</button></div>
    ${rows ? `<div class="list">${rows}</div>` : `<p class="muted small">Aucun appareil n'écoute en ce moment.</p>`}
    ${others.length > 1 ? `<div class="row" style="margin-top:8px"><button class="btn ghost small" data-earstopall>Couper les ${others.length} autres appareils</button></div>` : ""}
    ${radios ? `<h3 class="ears-h">Radios ouvertes sur le serveur <span class="muted">${d.radios.length}</span></h3><div class="list">${radios}</div>` : ""}
    ${me ? "" : ""}</section>`;
}
const HOME = { mode: localStorage.getItem("homeMode") || "cards", sort: localStorage.getItem("homeSort") || "mine",
  scope: localStorage.getItem("homeScope") || "fav", th: localStorage.getItem("homeTheme") || "", q: "", onair: null };
// « Tout ce qui passe » : toutes les radios qui ont une grille, filtrées par type d'émission et recherche
function onairHtml() {
  const l = HOME.onair;
  if (!l) return '<div class="spinner"></div>';
  const q = HOME.q.toLowerCase();
  const counts = {};
  for (const st of l) if (st.theme) counts[st.theme] = (counts[st.theme] || 0) + 1;
  const chips = `<div class="thchips"><button class="chip ${!HOME.th ? "on" : ""}" data-hth="">Tout <small>${l.length}</small></button>${THEMES.filter((k) => counts[k]).map((k) => `<button class="chip ${HOME.th === k ? "on" : ""}" data-hth="${k}">${k} <small>${counts[k]}</small></button>`).join("")}
    <input class="thq" type="search" data-hq placeholder="Radio, émission, animateur…" value="${esc(HOME.q)}" aria-label="Chercher dans ce qui passe"></div>`;
  const t = now();
  const shown = l.filter((st) => (!HOME.th || st.theme === HOME.th) && (!q || [st.name, st.on_air && st.on_air.title, st.on_air && st.on_air.hosts, st.on_air && st.on_air.description].some((x) => x && x.toLowerCase().includes(q))))
    .sort((a, b) => (b.favorite ? 1 : 0) - (a.favorite ? 1 : 0) || (b.on_air ? b.on_air.start : 0) - (a.on_air ? a.on_air.start : 0) || a.name.localeCompare(b.name, "fr"));
  const body = shown.length ? (HOME.mode === "cards" ? `<div class="nowgrid">${shown.map(nowCard).join("")}</div>` : `<div class="grid">${shown.map(stationCard).join("")}</div>`)
    : `<div class="empty"><b>Rien en ce moment</b>${HOME.th ? `Aucune émission « ${esc(HOME.th)} » ne passe à ${hm(t)}.` : "Aucune radio ne correspond."}</div>`;
  return chips + body;
}
const HOME_SORTS = { mine: "Mon ordre", live: "Émission en cours d'abord", recent: "Dernières écoutées", az: "De A à Z" };
function sortHome(list) {
  const l = [...list];
  if (HOME.sort === "recent") l.sort((a, b) => (b.last_played || 0) - (a.last_played || 0));
  else if (HOME.sort === "az") l.sort((a, b) => a.name.localeCompare(b.name, "fr"));
  else if (HOME.sort === "live") l.sort((a, b) => (b.on_air ? 1 : 0) - (a.on_air ? 1 : 0));
  return l;
}
// enregistrements en cours (et ceux qui démarrent dans l'heure), en tête de la page Écouter
function recStrip(recs) {
  const t = now();
  const live = recs.filter((r) => r.status === "recording" || r.status === "exporting");
  const soon = recs.filter((r) => r.status === "scheduled" && r.start > t && r.start - t < 3600).sort((a, b) => a.start - b.start);
  S.recNow = new Set(live.filter((r) => r.status === "recording").map((r) => r.station_id));
  if (!live.length && !soon.length) return "";
  const row = (r) => {
    const st = S.stations.find((x) => x.id === r.station_id) || { id: r.station_id, name: r.station_name, logo: r.logo, favicon: r.favicon };
    const rec = r.status === "recording", exp = r.status === "exporting";
    const pct = Math.max(0, Math.min(100, ((t - r.start) / (r.end - r.start)) * 100));
    const state = rec ? `<span class="recdot"></span>Enregistre · encore ${human(r.end - t)}` : exp ? "Finalisation (coupe-pub)…" : `Démarre dans ${human(r.start - t)}`;
    return `<div class="recrow ${rec ? "on" : ""}">${logo(st, "thumb")}
      <div class="txt"><b>${esc(r.title)}</b><small>${esc(st.name || "")} · ${hm(r.start)}–${hm(r.end)}${r.via ? " · " + esc([...new Set(String(r.via).split(",").map((k) => ({ fm: "FM", dab: "DAB+", web: "internet", air: "antenne", secours: "secours" })[k.trim()] || k.trim()))].join(", ")) : ""}</small>
      <small class="rs">${state}${r.warning ? ` · <span class="warn">⚠ ${esc(r.warning)}</span>` : ""}</small>
      ${rec ? `<div class="pbar"><i style="width:${pct}%"></i></div>` : ""}</div>
      <div class="acts">${rec ? `<button class="btn small" data-play="${esc(st.id)}">${ICON.play.replace("<svg", '<svg style="fill:currentColor;stroke:none;width:14px;height:14px"')} Direct</button>
        <button class="btn ghost small" data-play-at="${esc(st.id)}" data-at="${r.start}">⤺ Depuis le début</button>
        <button class="btn ghost small" data-recstop="${r.id}" data-title="${esc(r.title)}">■ Arrêter</button>` : ""}</div></div>`;
  };
  return `<section class="section recstrip"><div class="section-head"><h2>${live.length ? `Enregistrement${live.length > 1 ? "s" : ""} en cours` : "Enregistrements à venir"}</h2><a class="link" href="#/library">Mes émissions ›</a></div>
    <div class="reclist">${[...live, ...soon].map(row).join("")}</div></section>`;
}
// ---- accueil en rangées (disposition A) : ce qui compte maintenant en grand, puis des rangées qu'on fait défiler
function tile({ art, title, sub, attrs, badge = "", pct = 0, round = false, cls = "" }) {
  return `<button class="tile ${cls}" ${attrs}><span class="tile-art ${round ? "round" : ""}">${art}${badge}${pct ? `<i class="tile-bar"><i style="width:${pct}%"></i></i>` : ""}</span>
    <b class="tile-t">${title}</b>${sub ? `<small class="tile-s">${sub}</small>` : ""}</button>`;
}
const artImg = (url, name) => url ? `<span class="ta img" style="background-image:url('${esc(url)}')"></span>` : `<span class="ta" style="${tint(name)}">${initials(name)}</span>`;
function rail(title, items, more = "") {
  if (!items.length) return "";
  return `<section class="rail-sec"><div class="rail-head"><h2>${title}</h2>${more}</div><div class="rail">${items.join("")}</div></section>`;
}
function stTile(st) {
  const on = st.on_air, playing = P.cur && P.cur.id === st.id && !audio().paused;
  const pct = on && on.end > on.start ? Math.min(100, ((now() - on.start) / (on.end - on.start)) * 100) : 0;
  const rec = S.recNow && S.recNow.has(st.id);
  return tile({ art: artImg(st.art || st.logo || st.favicon, st.name), cls: playing ? "playing" : "",
    title: `${playing ? '<span class="eq"><i></i><i></i><i></i></span>' : ""}${esc(st.name)}`,
    sub: esc(on ? on.title : st.now_playing ? "♪ " + st.now_playing.title : "En direct"),
    attrs: `data-play="${esc(st.id)}" aria-label="Écouter ${esc(st.name)}${on ? ", " + esc(on.title) : ""}"`,
    badge: rec ? '<span class="tile-badge rec">● REC</span>' : "", pct });
}
views.listen = async (v) => {
  const [all, guide, resume, recs, lis, eps] = await Promise.all([api("stations?hidden=true"), api("guide").catch(() => ({ stations: [] })), api("progress/recent").catch(() => []),
    api("recordings").catch(() => []), api("listen").catch(() => null), api("episodes/latest?limit=12").catch(() => [])]);
  S.stations = all; LISTEN.data = lis;
  recStrip(recs); // met à jour S.recNow
  const stations = all.filter((s) => !s.hidden), hidden = all.filter((s) => s.hidden);
  if (!stations.length) {
    v.innerHTML = `<div class="empty"><b>Vos radios, sans pub</b>Cherchez vos stations dans l'annuaire mondial (plus de 50 000 radios), puis ajoutez-les en favori.
      <div class="row" style="justify-content:center;margin-top:16px"><a class="btn" href="#/explore">Trouver des radios</a></div></div>`;
    return;
  }
  const t = now();
  const live = recs.filter((r) => r.status === "recording");
  // en grand : ce qu'on écoute, sinon un enregistrement en cours, sinon la dernière radio écoutée
  const last = [...stations].sort((a, b) => (b.last_played || 0) - (a.last_played || 0))[0];
  const recSt = live.length ? stations.find((s) => s.id === live[0].station_id) : null;
  const heroSt = (P.isLive() && stations.find((s) => s.id === P.cur.id)) || recSt || last;
  const heroRec = live.find((r) => r.station_id === heroSt.id);
  const on = heroSt.on_air;
  const listening = P.isLive() && P.cur.id === heroSt.id;
  const fromStart = heroRec ? heroRec.start : on && heroSt.buffer?.first && heroSt.buffer.first <= on.start ? on.start : 0;
  const hero = `<section class="hhero" style="${on && on.image ? "" : tint(heroSt.name)}">
    ${on && on.image ? `<div class="hhero-bg" style="background-image:url('${esc(on.image)}')"></div>` : ""}
    ${logo(heroSt, "hhero-logo")}
    <div class="hhero-txt"><div class="hhero-k">${heroRec ? '<span class="tile-badge rec">● En direct · enregistre</span>' : listening ? "En écoute" : "Reprendre"}</div>
      <h1>${esc(on ? on.title : heroSt.name)}</h1>
      <p>${on ? `${esc(heroSt.name)} · ${hm(on.start)} – ${hm(on.end)}${on.hosts ? " · " + esc(on.hosts) : ""}` : heroSt.now_playing ? "♪ " + esc(heroSt.now_playing.title) : "En direct"}</p>
      ${heroSt.next_show ? `<p class="muted">Ensuite ${hm(heroSt.next_show.start)} · ${esc(heroSt.next_show.title)}</p>` : ""}
      <div class="hhero-acts"><button class="btn" data-play="${esc(heroSt.id)}">${ICON.play.replace("<svg", '<svg style="fill:currentColor;stroke:none;width:16px;height:16px"')} Écouter</button>
      ${fromStart ? `<button class="btn ghost" data-play-at="${esc(heroSt.id)}" data-at="${fromStart}">⤺ Depuis le début</button>` : ""}
      <a class="btn ghost" href="#/station/${encodeURIComponent(heroSt.id)}">Grille</a></div></div></section>`;
  // enregistrements en cours ou qui démarrent bientôt (hors celui du haut)
  const recRail = recs.filter((r) => r !== heroRec && (r.status === "recording" || r.status === "exporting" || (r.status === "scheduled" && r.start > t && r.start - t < 3600))).map((r) => {
    const st = S.stations.find((x) => x.id === r.station_id) || { id: r.station_id, name: r.station_name, logo: r.logo };
    const on2 = r.status === "recording";
    return tile({ art: artImg(st.art || st.logo || st.favicon, st.name), title: esc(r.title),
      sub: on2 ? `${esc(st.name)} · encore ${human(r.end - t)}` : r.status === "exporting" ? "Finalisation…" : `${esc(st.name)} · dans ${human(r.start - t)}`,
      attrs: on2 ? `data-play="${esc(st.id)}"` : `data-recmenu="${r.id}"`, badge: on2 ? '<span class="tile-badge rec">● REC</span>' : "",
      pct: on2 ? ((t - r.start) / (r.end - r.start)) * 100 : 0 });
  });
  S.recs = Object.fromEntries(recs.map((r) => [r.id, r]));
  const radios = HOME.scope === "all" ? [] : sortHome(stations).map(stTile);
  radios.push(`<a class="tile add" href="#/explore"><span class="tile-art"><span class="ta plus">＋</span></span><b class="tile-t">Ajouter</b><small class="tile-s">une radio</small></a>`);
  radios.push(`<a class="tile add" href="#/poste"><span class="tile-art"><span class="ta plus">📻</span></span><b class="tile-t">Poste</b><small class="tile-s">FM et DAB+</small></a>`);
  const scope = `<div class="seg scope-seg"><button class="${HOME.scope === "fav" ? "on" : ""}" data-hscope="fav">Mes radios</button><button class="${HOME.scope === "all" ? "on" : ""}" data-hscope="all">Tout ce qui passe</button></div>`;
  const resumeT = resume.slice(0, 10).map((p) => { const m = p.meta || {}; return tile({ art: artImg(m.art, m.title), title: esc(m.title || ""), sub: esc(m.sub || "") + (p.duration ? ` · reste ${human(p.duration - p.position)}` : ""),
    pct: p.duration ? (p.position / p.duration) * 100 : 0,
    attrs: `data-resume='${esc(JSON.stringify({ kind: m.kind || "episode", url: m.url, title: m.title, sub: m.sub, art: m.art, key: p.item, position: p.position, duration: p.duration }))}'` }); });
  const recent = recs.filter((r) => r.status === "done").sort((a, b) => b.end - a.end).slice(0, 12).map((r) => {
    const st = S.stations.find((x) => x.id === r.station_id) || { name: r.station_name };
    const pr = r.progress, fresh = !pr;
    return tile({ art: artImg(st.art || r.logo || r.favicon, st.name), title: esc(r.title), sub: `${esc(r.station_name || "")} · ${dayLabel(r.start)}${r.ads_summary && r.ads_summary.count ? " · sans pub" : ""}`,
      attrs: `data-recplay='${esc(JSON.stringify(recItem(r)))}'`, badge: fresh ? '<span class="tile-badge new">nouveau</span>' : pr.done ? '<span class="tile-badge">écouté</span>' : "",
      pct: pr && !pr.done && pr.duration ? (pr.position / pr.duration) * 100 : 0 });
  });
  const pods = (eps || []).slice(0, 12).map((e) => {
    const img = e.image || e.podcast_image, url = e.dl === "done" ? `api/podcasts/${e.podcast_id}/audio?guid=${encodeURIComponent(e.guid)}` : e.audio_url, pr = e.progress;
    return tile({ art: artImg(img, e.podcast_title), title: esc(e.title), sub: esc(e.podcast_title || ""), pct: pr && pr.duration ? (pr.position / pr.duration) * 100 : 0,
      attrs: `data-episode='${esc(JSON.stringify({ url, title: e.title, sub: e.podcast_title || "", art: img, key: `ep:${e.podcast_id}:${e.guid}`, position: pr ? pr.position : 0, duration: e.duration || (pr && pr.duration) }))}'` });
  });
  const upcoming = [];
  for (const g of guide.stations) for (const it of g.items) if (it.start > t && it.start < t + 12 * 3600 && (it.kind === "mine" || it.favorite)) upcoming.push({ ...it, station: g.station });
  upcoming.sort((a, b) => a.start - b.start);
  const soon = upcoming.slice(0, 10).map((u) => tile({ art: artImg(u.image || u.station.art || u.station.logo, u.station.name), title: esc(u.title),
    sub: `${esc(u.station.name)} · ${dayLabel(u.start) === "aujourd'hui" ? hm(u.start) : dayLabel(u.start) + " " + hm(u.start)}`, badge: u.record ? '<span class="tile-badge rec">⏺ auto</span>' : "",
    attrs: `data-prog='${esc(JSON.stringify({ station: u.station.id, start: u.start, end: u.end, title: u.title, subtitle: u.subtitle, hosts: u.hosts || null, description: u.description || null, image: u.image || null, show_id: u.show_id || null }))}'` }));
  const others = lis ? lis.listeners.filter((l) => l.client !== CID) : [];
  v.innerHTML = `<div class="home2">${hero}
    ${rail("En cours d'enregistrement", recRail, '<a class="link" href="#/library">Mes émissions ›</a>')}
    <section class="rail-sec"><div class="rail-head">${scope}<a class="link" href="#/guide">Grilles ›</a></div>
      <div data-homegrid>${HOME.scope === "all" ? onairHtml() : `<div class="rail">${radios.join("")}</div>`}</div></section>
    ${rail("Reprendre l'écoute", resumeT)}
    ${rail("Enregistré pour vous", recent, '<a class="link" href="#/library">Tout voir ›</a>')}
    ${rail("Nouveaux épisodes", pods, '<a class="link" href="#/library">Podcasts ›</a>')}
    ${rail("Bientôt", soon, '<a class="link" href="#/guide">Grilles ›</a>')}
    ${others.length ? `<div data-ears>${earsBox(lis)}</div>` : ""}
    ${hidden.length ? `<p class="muted hid-note">${hidden.length} radio${hidden.length > 1 ? "s" : ""} masquée${hidden.length > 1 ? "s" : ""} : ${hidden.map((s) => `<button class="link" data-stsettings="${esc(s.id)}">${esc(s.name)}</button>`).join(", ")}</p>` : ""}</div>`;
  if (HOME.scope === "all") api("onair").then((l) => { HOME.onair = l; const g = $("[data-homegrid]", v); if (g && HOME.scope === "all") g.innerHTML = onairHtml(); }).catch(() => {});
  viewTimer = setInterval(async () => {
    if (location.hash.replace(/^#\/?/, "") !== "" || document.hidden) return;
    // on ne rafraîchit que le contenu des vignettes de radios, sans toucher à la sélection
    try {
      const fresh = await api("stations?hidden=true"); S.stations = fresh;
      for (const st of fresh) {
        const b = $(`.tile[data-play="${CSS.escape(st.id)}"]`, v); if (!b || st.hidden) continue;
        const on2 = st.on_air, s = $(".tile-s", b); if (s) s.textContent = on2 ? on2.title : st.now_playing ? "♪ " + st.now_playing.title : "En direct";
        const bar = $(".tile-bar i", b); if (bar && on2 && on2.end > on2.start) bar.style.width = Math.min(100, ((now() - on2.start) / (on2.end - on2.start)) * 100) + "%";
      }
      if (HOME.scope === "all" && !(document.activeElement && document.activeElement.matches("[data-hq]"))) { HOME.onair = await api("onair").catch(() => HOME.onair); const g = $("[data-homegrid]", v); if (g) g.innerHTML = onairHtml(); }
    } catch (_) {}
  }, 30000);
};

// ---- grilles
// ---- grille : vues jour / semaine / mois, filtres radios, thèmes, statut, recherche
const THEMES = ["Info", "Sport", "Magazine", "Humour", "Musique", "Culture", "Société", "Sciences", "Jeunesse"];
const GF = Object.assign({ view: "day", date: null, stations: [], themes: [], status: "all", sort: "station", q: "" },
  JSON.parse(localStorage.getItem("guideF") || "{}"));
GF.date = null; // on revient toujours sur aujourd'hui
if (!localStorage.getItem("guideSelV2")) { if (!GF.stations || !GF.stations.length) GF.stations = null; localStorage.setItem("guideSelV2", "1"); }
GF.hourOff = 0;
if (!localStorage.getItem("guideNowV1")) { GF.view = "now"; localStorage.setItem("guideNowV1", "1"); }
const TL_H = 8, TL_PX = 220; // frise : 8 h affichées par écran, 220 px par heure
function tlStart() { const d = new Date(); d.setMinutes(0, 0, 0); return d.getTime() / 1000 - 3600 + GF.hourOff * 3600; }
const saveGF = () => localStorage.setItem("guideF", JSON.stringify({ ...GF, date: null, q: "" }));
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const fromIso = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
function guideAnchor() { return GF.date ? fromIso(GF.date) : new Date(new Date().toDateString()); }
function guideRange() {
  if (GF.view === "now") { const d = new Date(tlStart() * 1000); d.setHours(0, 0, 0, 0); return { from: d, days: 2 }; }
  const d = guideAnchor();
  if (GF.view === "week") { const m = new Date(d); m.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return { from: m, days: 7 }; }
  if (GF.view === "month") {
    const f = new Date(d.getFullYear(), d.getMonth(), 1);
    return { from: f, days: new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate() };
  }
  return { from: d, days: 1 };
}
function guideShift(n) {
  if (GF.view === "now") { GF.hourOff += 3 * n; route(); return; }
  const d = guideAnchor();
  if (GF.view === "week") d.setDate(d.getDate() + 7 * n);
  else if (GF.view === "month") { d.setDate(1); d.setMonth(d.getMonth() + n); }
  else d.setDate(d.getDate() + n);
  GF.date = isoDate(d); route();
}
function guideLabel(r) {
  if (GF.view === "now") { const a = tlStart() + 3600; return GF.hourOff ? `${dayLabel(a).replace(/^./, (c) => c.toUpperCase())} ${new Date(a * 1000).getHours()} h` : "Maintenant"; }
  const f = r.from;
  if (GF.view === "month") return f.toLocaleDateString("fr-FR", { month: "long", year: "numeric" });
  if (GF.view === "week") { const e = new Date(f); e.setDate(f.getDate() + 6); return `${f.getDate()} ${f.getMonth() !== e.getMonth() ? f.toLocaleDateString("fr-FR", { month: "short" }) : ""} – ${e.getDate()} ${e.toLocaleDateString("fr-FR", { month: "short" })}`; }
  const lbl = dayLabel(f.getTime() / 1000 + 43200);
  return lbl.charAt(0).toUpperCase() + lbl.slice(1);
}
function itemMatches(it, st) {
  const t = now();
  if (GF.themes.length && !GF.themes.includes(it.theme)) return false;
  if (GF.status === "now" && !(it.start <= t && it.end > t)) return false;
  if (GF.status === "upcoming" && it.start <= t) return false;
  if (GF.status === "mine" && it.kind !== "mine" && !it.favorite) return false;
  if (GF.status === "replay") { const f = st.buffer && st.buffer.first; if (!(it.end < t && f && it.start >= f - 60)) return false; }
  if (GF.q) { const q = GF.q.toLowerCase(); if (!`${it.title} ${it.subtitle || ""}`.toLowerCase().includes(q)) return false; }
  return true;
}
function progBtn(it, st, { withStation = false, withDay = false } = {}) {
  const t = now(), first = st.buffer && st.buffer.first;
  const cls = it.end < t ? "past" : it.start <= t ? "now" : "";
  const replay = it.end < t && first && it.start >= first - 60;
  const tag = it.kind === "mine" ? (it.record ? '<span class="tag">⏺ auto</span>' : '<span class="tag">★</span>') : "";
  const nl = cls === "now" ? `<i class="now-line" style="width:${((t - it.start) / (it.end - it.start)) * 100}%"></i>` : "";
  const th = it.theme ? `<span class="theme th-${esc(it.theme)}">${esc(it.theme)}</span>` : "";
  return `<button class="prog ${cls} ${replay ? "replay" : ""}" data-prog='${esc(JSON.stringify({ station: st.id, start: it.start, end: it.end, title: it.title, subtitle: it.subtitle, hosts: it.hosts || null, description: it.description || null, image: it.image || null, show_id: it.show_id || null }))}'>
    <span class="t">${withDay ? `<small>${new Date(it.start * 1000).toLocaleDateString("fr-FR", { weekday: "short" })}</small>` : ""}${hm(it.start)}${withStation ? logo(st, "thumb pst") : ""}</span>
    <span class="pt">${it.image ? `<i class="pimg" style="background-image:url('${esc(it.image)}')"></i>` : ""}<b>${esc(it.title)}${tag}</b>${it.subtitle ? `<small>${esc(it.subtitle)}</small>` : ""}${withStation ? `<small class="stn">${esc(st.name)}</small>` : ""}</span>
    <span class="muted dur">${th}${replay ? "↺ " : ""}${human(it.end - it.start)}</span>${nl}</button>`;
}

// frise horaire : une ligne par radio, les émissions côte à côte, trait rouge à l'heure actuelle
function timeline(g, stations) {
  const a = tlStart(), b = a + TL_H * 3600 * 3; // on charge 24 h de frise, l'écran en montre 8
  const x = (ts) => ((Math.max(a, Math.min(b, ts)) - a) / 3600) * TL_PX;
  const t = now();
  const hours = [];
  for (let h = a; h < b; h += 3600) hours.push(`<span style="left:${x(h)}px">${new Date(h * 1000).getHours()} h</span>`);
  const rows = g.stations.map((gs) => {
    const st = stations.find((s) => s.id === gs.station.id) || gs.station;
    const first = st.buffer && st.buffer.first;
    const blocks = gs.items.filter((it) => it.end > a && it.start < b).map((it) => {
      const dim = !itemMatches(it, st);
      const cls = it.end < t ? "past" : it.start <= t ? "now" : "";
      const replay = it.end < t && first && it.start >= first - 60;
      const w = Math.max(4, x(it.end) - x(it.start) - 3);
      const data = esc(JSON.stringify({ station: st.id, start: it.start, end: it.end, title: it.title, subtitle: it.subtitle, hosts: it.hosts || null, description: it.description || null, image: it.image || null, show_id: it.show_id || null }));
      return `<button class="tlb ${cls} ${dim ? "dim" : ""} ${replay ? "replay" : ""} ${it.kind === "mine" ? "mine" : ""}" style="left:${x(it.start)}px;width:${w}px" data-prog='${data}'>
        <b>${esc(it.title)}</b><small>${hm(it.start)}–${hm(it.end)}${replay ? " · ↺" : ""}${it.hosts ? " · " + esc(it.hosts) : it.subtitle ? " · " + esc(it.subtitle) : ""}</small></button>`;
    }).join("");
    return `<div class="tlr"><a class="tll" href="#/station/${encodeURIComponent(st.id)}" title="${esc(st.name)}">${logo(st, "thumb")}<span>${esc(st.name)}</span></a>
      <div class="tlt" style="width:${x(b)}px">${blocks || `<span class="tlnone">Pas de grille — touche le logo pour ajouter des émissions</span>`}</div></div>`;
  }).join("");
  const nowLine = t > a && t < b ? `<i class="tlnow" style="left:${x(t)}px"></i>` : "";
  return `<div class="tl"><div class="tlscroll"><div class="tlin" style="width:${x(b) + 120}px"><div class="tlh">${hours.join("")}</div>${nowLine}${rows}</div></div></div>
    <p class="muted" style="font-size:13px">Touche une émission pour l'écouter, la reprendre au début ou l'enregistrer. Les flèches avancent de 3 h.</p>`;
}

const WK_PX = 54; // pixels par heure dans la vue Semaine
function weekGrid(g, stations, r, sel) {
  const t = now();
  const list = g.stations.map((gs) => stations.find((s) => s.id === gs.station.id) || gs.station);
  if (!list.length) return "";
  if (!list.some((s) => s.id === GF.weekSt)) GF.weekSt = list[0].id;
  const gs = g.stations.find((x) => x.station.id === GF.weekSt);
  const st = list.find((s) => s.id === GF.weekSt);
  const first = st.buffer && st.buffer.first;
  const tabs = list.length > 1 ? `<div class="chips wtabs">${list.map((s) => `<button class="chip stchip ${s.id === st.id ? "on" : ""}" data-wkst="${esc(s.id)}">${logo(s, "cl")}${esc(s.name)}</button>`).join("")}</div>` : "";
  const hours = Array.from({ length: 24 }, (_, h) => `<span style="top:${h * WK_PX}px">${pad(h)}:00</span>`).join("");
  const cols = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date(r.from); d.setDate(d.getDate() + i);
    const a = d.getTime() / 1000, b = a + 86400;
    const today = isoDate(d) === isoDate(new Date());
    let its = gs.items.filter((it) => it.end > a && it.start < b);
    // une émission perso qui recouvre une émission de la grille : on marque celle de la grille au lieu de doubler
    const grid = its.filter((it) => it.kind !== "mine");
    its = its.filter((it) => {
      if (it.kind !== "mine" || grid.includes(it)) return true;
      const twin = grid.find((x) => Math.min(x.end, it.end) - Math.max(x.start, it.start) > 0.5 * (it.end - it.start));
      if (twin) { twin.mineTwin = true; return false; }
      return true;
    });
    const blocks = its.map((it) => {
      const top = (Math.max(it.start, a) - a) / 3600 * WK_PX, hgt = Math.max(14, (Math.min(it.end, b) - Math.max(it.start, a)) / 3600 * WK_PX - 2);
      const cls = it.end < t ? "past" : it.start <= t ? "now" : "";
      const replay = it.end < t && first && it.start >= first - 60;
      const dim = !itemMatches(it, st);
      const data = esc(JSON.stringify({ station: st.id, start: it.start, end: it.end, title: it.title, subtitle: it.subtitle, hosts: it.hosts || null, description: it.description || null, image: it.image || null, show_id: it.show_id || null }));
      const sub = hgt >= 34 ? `<small>${hm(it.start)}–${hm(it.end)}${hgt >= 52 && (it.hosts || it.subtitle) ? " · " + esc(it.hosts || it.subtitle) : ""}</small>` : "";
      return `<button class="wb ${cls} ${dim ? "dim" : ""} ${replay ? "replay" : ""} ${it.kind === "mine" || it.mineTwin ? "mine" : ""} ${hgt < 26 ? "tiny" : ""}" style="top:${top}px;height:${hgt}px" data-prog='${data}' title="${esc(hm(it.start) + " " + it.title)}"><b>${esc(it.title)}</b>${sub}</button>`;
    }).join("");
    const nowLine = t >= a && t < b ? `<i class="wnow" style="top:${(t - a) / 3600 * WK_PX}px"></i>` : "";
    cols.push(`<div class="wcol ${today ? "today" : ""}"><button class="wch" data-gopen="${isoDate(d)}"><span>${d.toLocaleDateString("fr-FR", { weekday: "short" })}</span><b>${d.getDate()}</b></button>
      <div class="wct" style="height:${24 * WK_PX}px">${blocks}${nowLine}</div></div>`);
  }
  const empty = !gs.items.length ? `<div class="empty" style="margin-bottom:12px"><b>Pas de grille pour ${esc(st.name)} cette semaine</b>Réglez sa source dans <a href="#/admin/${encodeURIComponent(st.id)}" style="color:var(--accent)">Administration</a> ou ajoutez vos émissions.</div>` : "";
  setTimeout(() => {
    const sc = $(".wk"); if (!sc) return;
    const h = new Date().getHours();
    const inWeek = !!$(".wcol.today", sc);
    sc.scrollTop = Math.max(0, (inWeek ? h - 1 : 6) * WK_PX);
    const td = $(".wcol.today", sc); if (td && sc.scrollWidth > sc.clientWidth) sc.scrollLeft = Math.max(0, td.offsetLeft - 60);
  }, 0);
  return `${tabs}${empty}<div class="wk"><div class="wkin"><div class="wax"><div class="wch"></div><div class="wat" style="height:${24 * WK_PX}px">${hours}</div></div>${cols.join("")}</div></div>
    <p class="muted" style="font-size:13px">Une radio à la fois : changez-la avec les onglets. Touchez une émission pour l'écouter ou l'enregistrer, un jour pour sa grille complète.</p>`;
}

views.guide = async (v) => {
  const stations = await api("stations");
  S.stations = stations;
  const favs = stations.filter((s) => s.favorite);
  if (GF.stations) GF.stations = GF.stations.filter((id) => favs.some((s) => s.id === id));
  const r = guideRange();
  const sel = GF.stations || favs.map((s) => s.id);
  const g = sel.length ? await api(`guide?day=${isoDate(r.from)}&days=${r.days}&stations=${encodeURIComponent(sel.join(","))}`) : { stations: [] };
  const t = now();
  const all = []; // [it, st]
  const per = g.stations.map((gs) => {
    const st = stations.find((s) => s.id === gs.station.id) || gs.station;
    const items = gs.items.filter((it) => itemMatches(it, st));
    items.forEach((it) => all.push([it, st]));
    return { st, items, total: gs.items.length };
  });
  all.sort((a, b) => a[0].start - b[0].start || a[1].name.localeCompare(b[1].name));
  const filtered = GF.themes.length || GF.status !== "all" || GF.q;

  const statusOpts = [["all", "Tout"], ["now", "En ce moment"], ["upcoming", "À venir"], ["mine", "Mes émissions"], ["replay", "Réécoutables"]];
  const head = `<div class="phead"><h1>Grilles</h1><p class="muted">Ce qui passe sur vos radios, à écouter, reprendre au début ou enregistrer</p></div>` + filterBar({
    id: "guide", seg: [["now", "Maintenant"], ["day", "Jour"], ["week", "Semaine"], ["month", "Mois"]], segVal: GF.view,
    segExtra: `<div class="gnav"><button class="icon-btn" data-gshift="-1" aria-label="Précédent">‹</button><button class="glabel" data-gtoday>${esc(guideLabel(r))}</button><button class="icon-btn" data-gshift="1" aria-label="Suivant">›</button></div>`,
    search: GF.q, searchPh: "Une émission, un animateur…",
    groups: [
      { key: "stations", label: "Radios", multi: true, allToggle: true, value: sel, all: "Toutes mes radios", none: "Aucune radio", options: favs.map((s) => [s.id, s.name, `${logo(s, "cl")}${esc(s.name)}`]) },
      { key: "themes", label: "Thèmes", multi: true, value: GF.themes, all: "Tous", options: THEMES.map((k) => [k, k]) },
      { key: "status", label: "Afficher", value: GF.status, def: "all", options: statusOpts },
      ...(GF.view === "day" ? [{ key: "sort", label: "Classer", value: GF.sort, def: "station", options: [["station", "Par radio"], ["time", "Par heure"]] }] : []),
    ],
    set: (k, val) => { GF[k] = k === "stations" && val.length === favs.length ? null : val; saveGF(); }, onSeg: (k) => { GF.view = k; saveGF(); }, onQ: (q) => { GF.q = q; },
    reset: () => { GF.stations = null; GF.themes = []; GF.status = "all"; GF.sort = "station"; GF.q = ""; saveGF(); }, refresh: route,
  });

  let body = "";
  if (!favs.length) body = `<div class="empty"><b>Aucune radio favorite</b>Ajoutez des radios en favori pour voir leurs grilles.</div>`;
  else if (!sel.length) body = `<div class="empty"><b>Aucune radio choisie</b>Ouvrez « Filtres » pour choisir les radios à afficher, ou <button class="link" data-fpill="guide|stations|" style="color:var(--accent)">toutes les afficher</button>.</div>`;
  else if (GF.view === "now") body = timeline(g, stations);
  else if (GF.view === "day" && GF.sort === "station") {
    body = per.map(({ st, items, total }) => {
      if (!items.length && filtered) return "";
      const list = items.map((it) => progBtn(it, st)).join("");
      const empty = !total ? `<div class="empty" style="padding:16px">Pas de grille pour cette radio.
        <div class="row" style="justify-content:center;margin-top:10px"><button class="btn ghost small" data-newshow="${esc(st.id)}">${ICON.plus} Ajouter une émission</button>
        <button class="btn ghost small" data-stsettings="${esc(st.id)}">Source de grille</button></div></div>` : "";
      return `<div class="gst"><div class="gst-head">${logo(st, "thumb")}<b><a href="#/station/${encodeURIComponent(st.id)}">${esc(st.name)} ›</a></b>
        <button class="icon-btn" data-newshow="${esc(st.id)}" aria-label="Ajouter une émission">${ICON.plus}</button>
        <button class="icon-btn" data-stsettings="${esc(st.id)}" aria-label="Réglages de la station">${ICON.gear}</button></div>
        ${list ? `<div class="list">${list}</div>` : empty}</div>`;
    }).join("");
    body = `<div class="gsts">${body}</div>`;
  } else if (GF.view === "day") {
    body = all.length ? `<div class="list">${all.map(([it, st]) => progBtn(it, st, { withStation: true })).join("")}</div>` : "";
  } else if (GF.view === "week") {
    body = weekGrid(g, stations, r, sel);
  } else {
    const lead = (r.from.getDay() + 6) % 7;
    const cells = DAYS.map((d) => `<div class="mh">${d}</div>`);
    for (let i = 0; i < lead; i++) cells.push('<div class="mc out"></div>');
    for (let i = 0; i < r.days; i++) {
      const d = new Date(r.from); d.setDate(i + 1);
      const a = d.getTime() / 1000, b = a + 86400;
      const its = all.filter(([it]) => it.start >= a && it.start < b);
      const pick = filtered ? its : its.filter(([it]) => it.kind === "mine" || it.favorite);
      const today = isoDate(d) === isoDate(new Date());
      const sts = [...new Map(g.stations.filter((gs) => gs.items.some((it) => it.start >= a && it.start < b && it.kind !== "mine"))
        .map((gs) => [gs.station.id, stations.find((s) => s.id === gs.station.id) || gs.station])).values()];
      cells.push(`<button class="mc ${today ? "today" : ""} ${b < t ? "past" : ""}" data-gopen="${isoDate(d)}"><b>${i + 1}</b>
        ${pick.slice(0, 3).map(([it, st]) => `<span class="mi ${it.kind === "mine" ? "mine" : ""}">${logo(st, "ml")}<em>${hm(it.start)}</em> ${esc(it.title)}</span>`).join("")}
        ${pick.length > 3 ? `<span class="mi more">+${pick.length - 3} autres</span>` : ""}
        ${sts.length ? `<span class="mlogos" title="${sts.length} radio(s) avec une grille">${sts.slice(0, 8).map((st) => logo(st, "ml")).join("")}</span>` : ""}</button>`);
    }
    body = `<div class="month">${cells.join("")}</div>
      <p class="muted" style="font-size:13px">${filtered ? "Émissions correspondant aux filtres." : "En clair : vos émissions et enregistrements. Les petits logos : les radios dont la grille est connue ce jour-là."} Touchez un jour pour voir toute sa grille. Les radios ne publient leur grille que quelques jours à l'avance.</p>`;
  }
  if (favs.length && !body.replace(/<[^>]+>/g, "").trim() && GF.view !== "month") body = `<div class="empty"><b>Rien ne correspond</b>Changez les filtres ou la période.</div>`;
  v.innerHTML = `${head}${body}
    <p class="muted" style="font-size:13px;margin-top:20px">Grilles automatiques : Radio France (lue sur son site), Europe 1, Sud Radio, les radios présentes dans l’annuaire TuneIn et celles qui publient une grille RadioDNS. Pour les autres, ajoutez vos émissions : elles seront préchargées, et enregistrées si vous le souhaitez.</p>`;
  const n = $(".prog.now", v); if (n && GF.view === "day" && !GF.date && !SCROLL[routeKey]) setTimeout(() => n.scrollIntoView({ block: "center" }), 50);
};

function progSheet(p) {
  const st = S.stations.find((s) => s.id === p.station) || (P.cur && P.cur.id === p.station && P.cur.station) || { id: p.station, name: "" };
  const t = now();
  const first = st.buffer && st.buffer.first;
  const inBuf = first && p.start >= first - 60 && p.start < t;
  const isNow = p.start <= t && p.end > t;
  const future = p.start > t;
  const wd = (new Date(p.start * 1000).getDay() + 6) % 7;
  const mins = Math.round((p.end - p.start) / 60);
  const mo = Math.round(((p.end - p.start) / 3600) * 29);
  const recur = (days, label) => `<button class="item" data-sheet-act="rec:${days}">${ICON.rec}<div class="txt"><b>${label}</b><small>${hm(p.start)}, ${human(p.end - p.start)} · ajouté à Mes émissions et au podcast</small></div></button>`;
  sheet(`${p.image ? `<div class="ps-img" style="background-image:url('${esc(p.image)}')"></div>` : ""}
    <h3>${esc(p.title)}</h3><p class="muted" style="margin-top:-6px">${esc(st.name)} · ${dayLabel(p.start)} ${hm(p.start)}–${hm(p.end)}</p>
    ${p.subtitle ? `<p>${esc(p.subtitle)}</p>` : ""}${p.hosts ? `<p class="muted">avec ${esc(p.hosts)}</p>` : ""}
    ${p.description ? `<p class="muted" style="font-size:14px">${esc(p.description)}</p>` : ""}
    <div class="list" style="margin:16px 0">
      ${isNow ? `<button class="item" data-sheet-act="live">${ICON.play}<div class="txt"><b>Écouter en direct</b></div></button>` : ""}
      ${inBuf ? `<button class="item" data-sheet-act="fromstart">⤺<div class="txt"><b>Écouter depuis le début</b><small>Dans le tampon depuis ${hm(first)}</small></div></button>` : ""}
      ${future || isNow ? `<button class="item" data-sheet-act="record">${ICON.rec}<div class="txt"><b>Enregistrer cette fois-ci</b><small>${isNow ? "Depuis le tampon, jusqu'à " + hm(p.end) : dayLabel(p.start) + " à " + hm(p.start)} · environ ${mo} Mo</small></div></button>` : ""}
      ${!future && !isNow && inBuf ? `<button class="item" data-sheet-act="record">${ICON.rec}<div class="txt"><b>Garder cette émission</b><small>Extraite du tampon</small></div></button>` : ""}
    </div>
    <div class="row" style="justify-content:space-between;align-items:center;margin-top:4px"><h4 class="sh-k" style="margin:0">Enregistrer à chaque fois</h4>
      <label class="muted" style="font-size:13px;display:flex;gap:6px;align-items:center">Garder <select data-keep style="width:auto;padding:6px 10px">${[3, 5, 10, 20, 50].map((n) => `<option value="${n}" ${n === 10 ? "selected" : ""}>les ${n} derniers</option>`).join("")}</select></label></div>
    <div class="list" style="margin:8px 0 16px">
      ${recur(String(wd), `Chaque ${["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"][wd]}`)}
      ${wd < 5 ? recur("01234", "Du lundi au vendredi") : recur("56", "Le week-end")}
      ${recur("0123456", "Tous les jours")}
      ${st.margin_before || st.margin_after ? `<div class="item"><div class="txt"><small>Marges de ${esc(st.name)} : ${st.margin_before || 0} min avant, ${st.margin_after || 0} min après (options de la radio)</small></div></div>` : ""}
      <button class="item" data-sheet-act="weekly">${ICON.starFill}<div class="txt"><b>Autre rythme ou simple rappel…</b><small>Choisir les jours, précharger sans enregistrer</small></div></button>
    </div>`, async (act, card) => {
    if (act === "live") { closeSheet(); P.playStation(st, { open: true, fresh: true }); }
    if (act === "fromstart") { closeSheet(); P.playStation(st, { at: p.start + 2, open: true }); }
    if (act === "record") {
      const start = isNow && first ? Math.max(first, p.start) : p.start;
      try { await api("recordings", { method: "POST", body: { station_id: st.id, start, end: p.end, title: p.title } }); toast(future ? "Enregistrement programmé" : isNow ? "Enregistrement en cours" : "Émission gardée"); closeSheet(); }
      catch (e) { toast(e.message); }
    }
    if (act.startsWith("rec:")) {
      const days = act.slice(4);
      try {
        const keep = +((card && card.querySelector("[data-keep]")) || { value: 10 }).value;
        await api("shows", { method: "POST", body: { station_id: st.id, title: p.title, days, start: hm(p.start), duration: mins, favorite: 1, record: 1, keep } });
        if (isNow) await api("recordings", { method: "POST", body: { station_id: st.id, start: first ? Math.max(first, p.start) : t, end: p.end, title: p.title } }).catch(() => {});
        closeSheet(); toast(`« ${p.title} » sera enregistrée à chaque diffusion (${keep} derniers gardés)`); if (!$("#player").classList.contains("open")) route();
      } catch (e) { toast(e.message); }
    }
    if (act === "weekly") showForm({ station_id: st.id, title: p.title, days: String(wd), start: hm(p.start), duration: mins, favorite: 1, record: 1, keep: 10 });
  });
}

// ---- page d'une radio : toute sa grille
let stDay = 0;
views.station = async (v, id) => {
  const stations = await api("stations?all=1").catch(() => api("stations"));
  S.stations = stations;
  const st = stations.find((s) => s.id === id);
  if (!st) { v.innerHTML = '<div class="empty"><b>Radio introuvable</b></div>'; return; }
  const d = new Date(new Date().toDateString()); d.setDate(d.getDate() + stDay);
  const [g, shows] = await Promise.all([api(`guide?station=${encodeURIComponent(id)}&day=${isoDate(d)}`), api("shows").catch(() => [])]);
  const items = (g.stations[0] || { items: [] }).items;
  const mine = shows.filter((x) => x.station_id === id);
  const t = now();
  const chips = [-1, 0, 1, 2, 3, 4, 5, 6].map((i) => {
    const x = new Date(); x.setDate(x.getDate() + i);
    const label = i === -1 ? "Hier" : i === 0 ? "Aujourd'hui" : i === 1 ? "Demain" : x.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" });
    return `<button class="chip ${i === stDay ? "on" : ""}" data-stday="${i}">${label}</button>`;
  }).join("");
  const on = st.on_air;
  const recTitles = new Set(mine.filter((x) => x.record).map((x) => x.title.toLowerCase()));
  const list = items.map((it) => {
    const b = progBtn(it, st);
    return recTitles.has(it.title.toLowerCase()) ? b.replace('<span class="muted dur">', '<span class="muted dur"><span class="tag">⏺ auto</span>') : b;
  }).join("");
  const rf = st.guide_provider === "radiofrance";
  const noGrid = !items.filter((x) => x.kind !== "mine").length;
  const why = (rf && !S.settings.radiofrance_token
    ? `Pour la grille officielle complète, crée une clé gratuite sur <a href="https://developers.radiofrance.fr" target="_blank" rel="noopener" class="link">developers.radiofrance.fr</a> et colle-la dans les réglages (⚙︎). `
    : "") + "Aucune grille trouvée pour ce jour (site de la radio, TuneIn). Ajoute les émissions qui t'intéressent : elles seront préchargées, et enregistrées si tu veux.";
  v.innerHTML = `<div class="sthead">${logo(st, "logo")}<div style="min-width:0;flex:1"><h2>${esc(st.name)}</h2>
      <p class="muted">${on ? `En ce moment : <b>${esc(on.title)}</b>${on.hosts ? " · " + esc(on.hosts) : ""}` : "En direct"}</p>
      <div class="row"><button class="btn small" data-play="${esc(st.id)}">${ICON.play.replace("<svg", '<svg style="fill:currentColor;stroke:none;width:16px;height:16px"')} Écouter</button>
      <button class="btn ghost small" data-newshow="${esc(st.id)}">${ICON.plus} Ajouter une émission</button>
      <button class="icon-btn" data-stsettings="${esc(st.id)}" aria-label="Réglages de la radio">${ICON.gear}</button></div></div></div>
    <div class="days"><div class="chips">${chips}</div></div>
    ${noGrid ? `<div class="empty" style="padding:16px;text-align:left">${why}</div>` : ""}
    ${list ? `<div class="list">${list}</div>` : ""}
    ${mine.length ? `<section class="section"><div class="section-head"><h2>Mes émissions sur ${esc(st.name)}</h2></div><div class="list">${mine.map((x) => `<button class="item" data-editshow="${x.id}"><div class="txt"><b>${esc(x.title)}</b><small>${x.days.split("").map((k) => DAYS[+k]).join(", ")} · ${esc(x.start)} · ${x.duration} min${x.record ? " · ⏺ enregistrée" : ""}</small></div></button>`).join("")}</div></section>` : ""}`;
  const n = $(".prog.now", v); if (n && stDay === 0) setTimeout(() => n.scrollIntoView({ block: "center" }), 50);
};

function showForm(sh) {
  const stations = S.stations;
  const days = new Set((sh.days || "").split(""));
  sheet(`<h3>${sh.id ? "Modifier l'émission" : "Mon émission"}</h3>
    <div class="field"><label>Titre</label><input name="title" value="${esc(sh.title || "")}" placeholder="Ex. Le jeu des 1000 €"></div>
    <div class="field"><label>Radio</label><select name="station_id">${stations.map((s) => `<option value="${esc(s.id)}" ${s.id === sh.station_id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
    <div class="field"><label>Jours</label><div class="daypick">${DAYS.map((d, i) => `<button type="button" data-d="${i}" class="${days.has(String(i)) ? "on" : ""}">${d}</button>`).join("")}</div>
      <div class="row" style="margin-top:8px"><button type="button" class="chip" data-preset="01234">Semaine</button><button type="button" class="chip" data-preset="56">Week-end</button><button type="button" class="chip" data-preset="0123456">Tous les jours</button></div></div>
    <div class="row"><div class="field" style="flex:1"><label>Début</label><input name="start" type="time" value="${esc(sh.start || "07:00")}"></div>
      <div class="field" style="flex:1"><label>Durée (min)</label><input name="duration" type="number" min="1" max="1440" value="${esc(sh.duration || 60)}"></div></div>
    <label class="switch"><span><b>Précharger</b><br><small class="muted">Le tampon démarre ${S.settings.preroll_minutes || 5} min avant : l'émission est prête, avec retour en arrière.</small></span><input type="checkbox" name="favorite" ${sh.favorite ? "checked" : ""}></label>
    <label class="switch"><span><b>Enregistrer automatiquement</b><br><small class="muted">Chaque diffusion arrive dans Mes émissions et dans votre podcast privé.</small></span><input type="checkbox" name="record" ${sh.record ? "checked" : ""}></label>
    <div class="field"><label>Épisodes gardés</label><input name="keep" type="number" min="1" max="200" value="${esc(sh.keep || 10)}"></div>
    <div class="row" style="justify-content:flex-end;margin-top:8px">${sh.id ? `<button class="btn ghost" data-sheet-act="delete">Supprimer</button>` : ""}<button class="btn" data-sheet-act="save">Enregistrer</button></div>`,
  async (act, card) => {
    if (act === "delete") { await api("shows/" + sh.id, { method: "DELETE" }); closeSheet(); toast("Émission supprimée"); route(); return; }
    if (act !== "save") return;
    const f = (n) => card.querySelector(`[name=${n}]`);
    const body = { title: f("title").value.trim(), station_id: f("station_id").value, start: f("start").value, duration: +f("duration").value,
      days: $$(".daypick .on", card).map((b) => b.dataset.d).join(""), favorite: f("favorite").checked, record: f("record").checked, keep: +f("keep").value };
    try {
      await api(sh.id ? "shows/" + sh.id : "shows", { method: sh.id ? "PATCH" : "POST", body });
      closeSheet(); toast(body.record ? "Émission ajoutée, enregistrement automatique" : "Émission ajoutée"); route();
    } catch (e) { toast(e.message); }
  }, (card) => {
    card.addEventListener("click", (e) => {
      const d = e.target.closest("[data-d]"); if (d) d.classList.toggle("on");
      const p = e.target.closest("[data-preset]");
      if (p) $$(".daypick button", card).forEach((b) => b.classList.toggle("on", p.dataset.preset.includes(b.dataset.d)));
    });
  });
}

function stationSettings(id) {
  const st = S.stations.find((s) => s.id === id); if (!st) return;
  const mopts = (cur) => [0, 1, 2, 3, 5, 10, 15].map((m) => `<option value="${m}" ${+(cur || 0) === m ? "selected" : ""}>${m ? m + " min" : "aucune"}</option>`).join("");
  const others = S.stations.filter((x) => x.id !== id);
  sheet(`<h3>${esc(st.name)}</h3>
    <div class="field"><label>Source d'écoute</label><div class="src-list" data-srclist><div class="spinner"></div></div>
      <div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn ghost small" data-sheet-act="suggest">Chercher d'autres sources</button><button class="btn ghost small" data-sheet-act="addurl">Ajouter une adresse</button><button class="btn ghost small" data-sheet-act="dirlink">Associer à l'annuaire…</button></div>
      <div data-dirbox></div>
      <div class="hint">Touchez une source pour l'écouter. Les enregistrements passent par internet quand la radio en a un, et basculent sur l'antenne si le flux tombe (si la clé est libre). Le sport en direct s'écoute par l'antenne.</div></div>
    <div class="field"><label>Logo</label><div class="row" style="gap:10px;align-items:center">${logo(st, "thumb")}
      <label class="btn ghost small" style="cursor:pointer">Choisir une image…<input type="file" accept="image/png,image/jpeg,image/gif,image/webp" data-logofile hidden></label>
      ${st.logo_custom ? '<button class="btn ghost small" data-sheet-act="logoauto">Logo automatique</button>' : ""}</div>
      <div class="hint">Sans image choisie, Onderra prend le logo officiel (Wikidata, site de la radio) et en garde une copie sur le serveur.</div></div>
    <label class="switch"><span><b>Tampon permanent</b><br><small class="muted">Toujours reçue par le serveur : retour en arrière de ${S.settings.buffer_hours} h dès l'ouverture. Consomme ~${Math.round((S.settings.buffer_kbps || 96) * 0.45)} Mo/h de disque, effacés au fil de l'eau.</small></span><input type="checkbox" name="always" ${st.always_buffer ? "checked" : ""}></label>
    <label class="switch"><span><b>Masquer de mes listes</b><br><small class="muted">Elle reste dans vos radios et ses enregistrements continuent, mais n'apparaît plus dans Écouter, les Grilles ni le zapping. On la retrouve en bas de l'accueil.</small></span><input type="checkbox" name="hidden" ${st.hidden ? "checked" : ""}></label>
    <div class="field"><label>Qualité du tampon pour cette radio</label><select name="kbps"><option value="">Réglage général (${S.settings.buffer_kbps || 96} kbit/s)</option>${[64, 96, 128, 160, 192].map((k) => `<option value="${k}" ${+st.kbps === k ? "selected" : ""}>${k} kbit/s · ${Math.round(k * 0.45)} Mo/h</option>`).join("")}</select></div>
    <div class="row"><div class="field" style="flex:1"><label>Marge avant les enregistrements</label><select name="mb">${mopts(st.margin_before)}</select></div>
      <div class="field" style="flex:1"><label>Marge après</label><select name="ma">${mopts(st.margin_after)}</select></div></div>
    <div class="hint" style="margin:-6px 0 14px">Les émissions commencent et finissent rarement à l'heure pile : la marge évite de rater le début ou la fin.</div>
    <div class="field"><label>Grille des programmes</label><a class="btn ghost small" href="#/admin/${encodeURIComponent(id)}" data-sheet-act="admin">Choisir la source ou régler un lecteur sur mesure ›</a></div>
    ${others.length ? `<div class="field"><label>Rassembler un doublon dans cette fiche</label><div class="row" style="gap:8px"><select name="merge" style="flex:1"><option value="">Choisir une radio…</option>${others.map((o) => `<option value="${esc(o.id)}">${esc(o.name)}</option>`).join("")}</select><button class="btn ghost small" data-sheet-act="merge">Rassembler</button></div>
      <div class="hint">Ses sources, ses émissions, ses enregistrements et sa grille rejoignent « ${esc(st.name)} », puis sa fiche disparaît.</div></div>` : ""}
    <div class="row" style="justify-content:space-between;margin-top:8px"><button class="btn ghost" data-sheet-act="remove">Retirer des favoris</button><button class="btn" data-sheet-act="save">Enregistrer</button></div>`,
  async (act, card) => {
    if (act === "remove") { await api("stations/" + encodeURIComponent(id), { method: "DELETE" }); closeSheet(); toast("Retirée de vos radios"); route(); return; }
    if (act === "admin") { closeSheet(); return; }
    if (act === "suggest") return loadSources(card, id, true);
    if (act === "dirlink") return dirLink(card, id);
    if (act === "logoauto") {
      try { const ns = await api(`stations/${encodeURIComponent(id)}/logo`, { method: "DELETE" }); const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = ns; closeSheet(); toast("Logo automatique"); route(); } catch (e) { toast(e.message); }
      return;
    }
    if (act === "addurl") {
      const url = prompt("Adresse du flux (https://…, dab://canal/sid ou fm://89.5)"); if (!url) return;
      try { await api(`stations/${encodeURIComponent(id)}/sources`, { method: "POST", body: { url: url.trim() } }); loadSources(card, id); } catch (e) { toast(e.message); }
      return;
    }
    if (act === "merge") {
      const o = card.querySelector("[name=merge]").value; if (!o) return toast("Choisissez la radio à rassembler");
      const on = others.find((x) => x.id === o);
      if (!confirm(`Rassembler « ${on.name} » dans « ${st.name} » ?`)) return;
      try { await api(`stations/${encodeURIComponent(id)}/merge`, { method: "POST", body: { other: o } }); S.stations = await api("stations"); closeSheet(); toast(`« ${on.name} » rassemblée dans « ${st.name} »`); route(); }
      catch (e) { toast(e.message); }
      return;
    }
    if (act !== "save") return;
    const body = { always_buffer: card.querySelector("[name=always]").checked ? 1 : 0, hidden: card.querySelector("[name=hidden]").checked ? 1 : 0,
      kbps: +card.querySelector("[name=kbps]").value || null, margin_before: +card.querySelector("[name=mb]").value, margin_after: +card.querySelector("[name=ma]").value };
    try { await api("stations/" + encodeURIComponent(id), { method: "PATCH", body }); closeSheet(); toast("Station mise à jour"); route(); }
    catch (e) { toast(e.message); }
  }, (card) => {
    loadSources(card, id);
    const lf = card.querySelector("[data-logofile]");
    if (lf) lf.onchange = async () => {
      const f = lf.files[0]; if (!f) return;
      try { const ns = await api(`stations/${encodeURIComponent(id)}/logo`, { method: "POST", body: f }); const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = ns; closeSheet(); toast("Logo enregistré"); route(); }
      catch (e) { toast(e.message); }
    };
    card.onclick = async (e) => {  // remplacé à chaque ouverture (pas d'écouteurs empilés)
      let b;
      if ((b = e.target.closest("[data-dirpick]"))) {
        const r = JSON.parse(b.dataset.dirpick); b.disabled = true;
        try {
          const res = await api(`stations/${encodeURIComponent(id)}/directory`, { method: "POST", body: r });
          const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = res.station;
          toast(`Associée à « ${r.name} »` + (res.renamed ? ` (renommée)` : "") + (res.twin ? ` ; ce flux est déjà la fiche « ${res.twin.name} » : rassemblez-les` : res.source ? " ; flux internet ajouté en secours" : ""));
          card.querySelector("[data-dirbox]").innerHTML = ""; loadSources(card, id);
        } catch (err) { toast(err.message); b.disabled = false; }
        return;
      }
      if ((b = e.target.closest("[data-dirsearch]"))) return dirLink(card, id, card.querySelector("[name=dirq]").value);
      if ((b = e.target.closest("[data-srcdel]"))) {
        e.stopPropagation();
        try { await api(`stations/${encodeURIComponent(id)}/sources?url=${encodeURIComponent(b.dataset.srcdel)}`, { method: "DELETE" }); loadSources(card, id); } catch (err) { toast(err.message); }
      } else if ((b = e.target.closest("[data-srcadd]"))) {
        const src = JSON.parse(b.dataset.srcadd); b.disabled = true;
        try { await api(`stations/${encodeURIComponent(id)}/sources`, { method: "POST", body: src }); toast("Source ajoutée"); loadSources(card, id); } catch (err) { toast(err.message); b.disabled = false; }
      } else if ((b = e.target.closest("[data-srcauto]"))) {
        try {
          const ns = await api(`stations/${encodeURIComponent(id)}/source`, { method: "PUT", body: { auto: true } });
          const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = ns;
          toast("Source automatique (priorité des flux)"); loadSources(card, id);
        } catch (err) { toast(err.message); }
      } else if ((b = e.target.closest("[data-srcuse]"))) {
        try {
          const ns = await api(`stations/${encodeURIComponent(id)}/source`, { method: "PUT", body: { url: b.dataset.srcuse } });
          const i = S.stations.findIndex((x) => x.id === id); if (i >= 0) S.stations[i] = ns;
          toast(`Écoute par ${srcKind(b.dataset.srcuse)}`); loadSources(card, id);
        } catch (err) { toast(err.message); }
      }
    };
  });
}
async function dirLink(card, id, q) {
  const box = card.querySelector("[data-dirbox]"); if (!box) return;
  box.innerHTML = '<div class="spinner"></div>';
  let r;
  try { r = await api(`stations/${encodeURIComponent(id)}/directory${q ? "?q=" + encodeURIComponent(q) : ""}`); } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  box.innerHTML = `<p style="font-size:13px;margin:10px 0 6px"><b>Annuaire</b> · recherche « ${esc(r.query)} »${r.linked ? ` · déjà associée à « ${esc(r.linked.name)} »` : ""}</p>
    <div class="row" style="gap:6px;margin-bottom:6px"><input name="dirq" placeholder="Autre nom à chercher" value="${esc(q || "")}" style="flex:1"><button class="btn ghost small" data-dirsearch>Chercher</button></div>
    <div class="src-list scroll-list">${r.results.map((x) => `<div class="src">${x.favicon ? `<img src="${esc(x.favicon)}" alt="" style="width:28px;height:28px;border-radius:6px;object-fit:contain" onerror="this.remove()">` : '<span class="k">Web</span>'}
      <span class="l">${esc(x.name)}<small>${esc([x.country, x.tags, x.codec && x.bitrate ? x.codec + " " + x.bitrate + " k" : ""].filter(Boolean).join(" · "))}</small></span>
      <button class="btn small" data-dirpick='${esc(JSON.stringify(x))}'>Associer</button></div>`).join("") || '<p class="muted" style="font-size:13px">Rien trouvé sous ce nom : essayez le nom complet de la radio.</p>'}</div>
    <div class="hint">« Associer » recopie le logo, le site, le genre et la grille de la radio de l'annuaire, et ajoute son flux internet comme source de secours. Un nom court ou provisoire (« NOSTALGI », « FM 99.8 ») est remplacé par le vrai nom.</div>`;
}
async function loadSources(card, id, suggest) {
  const box = card.querySelector("[data-srclist]"); if (!box) return;
  if (suggest) box.insertAdjacentHTML("beforeend", '<div class="spinner" data-sugspin></div>');
  let r;
  try { r = await api(`stations/${encodeURIComponent(id)}/sources${suggest ? "?suggest=1" : ""}`); } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  const kk = (k) => ({ dab: "DAB+", fm: "FM", web: "Internet" })[k];
  const live = r.status && r.status.running ? r.status.source : null;
  let html = `<div class="src ${r.auto ? "on" : ""}" data-srcauto><span class="k">Auto</span>
    <span class="l">Automatique${r.auto ? " · choisi" : ""}<small>suit la priorité des flux (Administration) : écoute, enregistrement, sport en direct</small></span></div>`;
  html += r.sources.map((s) => `<div class="src ${s.active && !r.auto ? "on" : ""}" data-srcuse="${esc(s.url)}"><span class="k">${kk(s.kind)}</span>
    <span class="l">${esc(s.label)}${s.active && !r.auto ? " · choisie" : ""}${live === s.url && !s.active ? " · reçue en ce moment" : ""}<small>${esc(s.url)}${s.origin ? " · " + esc(s.origin) : ""}</small></span>
    ${r.sources.length > 1 ? `<button data-srcdel="${esc(s.url)}" aria-label="Retirer cette source">×</button>` : ""}</div>`).join("");
  if (r.status && r.status.note) html += `<p class="muted" style="font-size:13px;margin:4px 0 8px">${srcBadge(r.status)}${esc(r.status.note)}</p>`;
  if (suggest) {
    html += r.suggestions.length ? `<p style="font-size:13px;margin:10px 0 6px"><b>Trouvées ailleurs</b> (annuaire internet, clé radio)</p>` + r.suggestions.map((s) => `<div class="src"><span class="k">${kk(s.kind)}</span>
      <span class="l">${esc(s.label)}<small>${esc(s.name)} · ${esc(s.url)}</small></span><button class="btn small" data-srcadd='${esc(JSON.stringify({ url: s.url, codec: s.codec, bitrate: s.bitrate, origin: s.origin }))}'>Ajouter</button></div>`).join("")
      : `<p class="muted" style="font-size:13px">Aucune autre source trouvée${r.error ? " (annuaire : " + esc(r.error) + ")" : ""}. Lancez une recherche DAB+/FM dans Administration pour les radios captées par la clé.</p>`;
  }
  box.innerHTML = html;
}

// ------------------------------------------------------------------ administration
function adminLogin() {
  return new Promise((resolve, reject) => {
    sheet(`<h3>Mot de passe administrateur</h3>
      <p class="muted" style="font-size:14px;margin-top:-4px">Cette action est réservée à l'administrateur d'Onderra.</p>
      <form data-login><div class="field"><input name="pw" type="password" autocomplete="current-password" placeholder="Mot de passe" autofocus></div>
      <div class="field err hidden" style="color:var(--accent2);font-size:14px"></div>
      <div class="row" style="justify-content:flex-end"><button class="btn" type="submit">Se connecter</button></div></form>`, null, (card) => {
      setTimeout(() => { const i = card.querySelector("[name=pw]"); if (i) i.focus(); }, 50);
      card.querySelector("[data-login]").addEventListener("submit", async (e) => {
        e.preventDefault();
        const err = card.querySelector(".err");
        try {
          const r = await api("admin/login", { method: "POST", body: { password: card.querySelector("[name=pw]").value }, noLogin: true });
          localStorage.setItem("onderra-admin", r.token || "");
          S.loginReject = null; closeSheet(); resolve();
        } catch (ex) { err.textContent = ex.message; err.classList.remove("hidden"); }
      });
    });
    S.loginReject = reject;
  });
}

const PROVIDERS = [
  ["", "Automatique (TuneIn)"], ["radiofrance", "Radio France (site, ou API avec la clé)"], ["web", "Site connu (Europe 1, Sud Radio)"],
  ["tunein", "TuneIn (identifiant précis)"], ["mytuner", "myTuner (grille de la semaine)"], ["spi", "RadioDNS (fichier SPI)"], ["scraper", "Lecteur sur mesure"], ["none", "Aucune (seulement mes émissions)"]];
const provLabel = (p) => (PROVIDERS.find(([k]) => k === (p || "")) || [, p])[1];
const dayHm = (ts) => new Date(ts * 1000).toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" }) + " " + hm(ts);
const ago = (ts) => { const d = now() - ts; return d < 90 ? "à l'instant" : d < 3600 ? `il y a ${Math.round(d / 60)} min` : d < 86400 ? `il y a ${Math.round(d / 3600)} h` : dayHm(ts); };

function guideRow(g) {
  const st = g.status || {};
  const state = st.error ? `<span style="color:var(--accent2)">Erreur : ${esc(st.error)}</span>`
    : g.upcoming ? `${g.upcoming} émissions à venir, jusqu'à ${esc(dayHm(g.until))}` : `<span style="color:var(--accent2)">Aucune émission à venir</span>`;
  return `<div class="adm-row" data-gid="${esc(g.id)}">${logo({ name: g.name, art: g.art }, "thumb")}
    <div class="adm-main"><b>${esc(g.name)}</b><small>${esc(provLabel(g.provider))}${g.ref ? " · " + esc(g.ref) : ""}${g.provider === "scraper" && g.scraper ? " · " + esc(g.scraper.mode) : ""}</small>
      <small>${state}${st.at ? ` · lue ${esc(ago(st.at))}` : ""}</small></div>
    <div class="adm-act"><button class="btn ghost small" data-admrefresh="${esc(g.id)}">Relire</button><button class="btn small" data-admedit="${esc(g.id)}">Régler</button></div></div>`;
}

views.admin = async (v, focus) => {
  const status = await api("admin/status");
  if (!status.ok) { try { await adminLogin(); } catch (e) { v.innerHTML = `<div class="empty"><b>Administration</b>Mot de passe demandé.<div style="margin-top:12px"><a class="btn small" href="#/admin">Réessayer</a></div></div>`; return; } }
  const [data, dups, glog, keyFav, sets, rst, sgr, cln] = await Promise.all([api("admin/guides"), api("stations-duplicates").catch(() => []), api("admin/guide-log").catch(() => []),
    api("radio/key-favorites").catch(() => []), api("state").then((x) => x.settings || {}).catch(() => ({})),
    api("admin/reset").catch(() => ({ default_favorites: [], log: [], can_undo: false })), api("admin/sitegrids").catch(() => []), api("admin/clean-streams").catch(() => ({ ads: [] }))]);
  const unnamed = await api("radio/unnamed").catch(() => []);
  S.admin = data;
  const KN = { dab: "DAB+", fm: "FM", web: "internet" };
  const PDEF = { listen: ["web", "dab", "fm"], record: ["web", "dab", "fm"], sport: ["fm", "dab", "web"] };
  const prio = Object.assign({}, PDEF, sets.source_priority || {});
  const PUSE = { listen: "Écoute", record: "Enregistrement", sport: "Sport en direct" };
  const prioSel = (use, i) => `<select data-prio="${use}" data-i="${i}">${["web", "dab", "fm"].map((k) => `<option value="${k}" ${prio[use][i] === k ? "selected" : ""}>${KN[k]}</option>`).join("")}</select>`;
  const prioHtml = `<section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Priorité des flux</h3><button class="btn small" data-prio-save>Enregistrer</button></div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Pour les radios réglées sur « Automatique » (fiche ⋯ › Sources) : quel flux essayer d'abord, puis ensuite. Si un flux tombe en panne, Onderra passe au suivant. La clé ne capte qu'un bouquet DAB+ ou une fréquence FM à la fois : un enregistrement garde toujours la priorité sur la clé.</p>
    <div class="adm-list">${Object.keys(PUSE).map((use) => `<div class="adm-row"><div class="adm-main"><b>${PUSE[use]}</b></div>
      <div class="adm-act" style="gap:6px">${[0, 1, 2].map((i) => (i ? "› " : "") + prioSel(use, i)).join(" ")}</div></div>`).join("")}</div>
    <label class="switch" style="margin-top:10px"><span><b>Flux sans publicité ajoutée d'abord</b><br><small class="muted">Parmi les flux internet d'une radio, celui du diffuseur passe avant ceux de TuneIn, myTuner ou d'une régie publicitaire, qui ajoutent leurs propres pubs. Une source fixée à la main dans la fiche reste prioritaire.</small></span>
      <input type="checkbox" data-cleanpref ${sets.prefer_clean_streams === false ? "" : "checked"}></label>
    ${cln.ads && cln.ads.length ? `<div class="adm-box" style="margin-top:10px;font-size:14px"><b>${cln.ads.length} flux avec pub ajoutée</b> : ${[...new Set(cln.ads.map((x) => x.name))].map(esc).join(", ")}.
      ${cln.ads.some((x) => x.cleanable) ? `<br>Onderra peut essayer leur adresse sans les paramètres de pub, et ne garder la version propre que si elle marche. <button class="btn small" data-cleanrun>Nettoyer ces adresses</button>` : ""}
      ${cln.at ? `<br><span class="muted">Dernier nettoyage ${esc(ago(cln.at))} : ${cln.done.length} adresse(s) nettoyée(s)${cln.kept.length ? `, gardées telles quelles : ${cln.kept.map(esc).join(", ")}` : ""}.</span>` : ""}</div>` : ""}</section>`;
  const RST = {
    settings: ["Paramètres par défaut", "Remet la priorité des flux, le tampon, la qualité, le sport par l'antenne… comme à l'installation. Gardés : jetons et clés collés, adresses Home Assistant, habillage, mot de passe."],
    favorites: ["Favoris par défaut", `Remet en favori : ${rst.default_favorites.map((x) => esc(x.name)).join(", ") || "aucune radio"}. Les autres radios quittent les favoris (elles restent dans Explorer).`],
    fm: ["Remettre la FM à zéro", "Retire les radios FM (et la source FM des fiches qui ont aussi internet ou DAB+) et efface les résultats de la recherche FM."],
    dab: ["Remettre le DAB+ à zéro", "Retire les radios DAB+ (et la source DAB+ des fiches qui ont aussi internet ou FM) et efface les résultats de la recherche DAB+."],
  };
  const resetHtml = `<section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Réinitialiser</h3>${rst.can_undo ? '<button class="btn ghost small" data-rstundo>Annuler la dernière</button>' : ""}</div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Une copie de la base est faite avant chaque remise à zéro. Les enregistrements et les podcasts téléchargés ne sont jamais effacés. Impossible pendant un enregistrement ou une recherche.</p>
    <div class="adm-list">${Object.entries(RST).map(([k, [t, d]]) => `<div class="adm-row"><div class="adm-main"><b>${t}</b><small>${d}</small></div>
      <div class="adm-act">${k === "favorites" ? '<button class="btn ghost small" data-rstdeffav>Garder mes favoris actuels comme défaut</button>' : ""}<button class="btn ghost small" data-rst="${k}">Réinitialiser</button></div></div>`).join("")}</div>
    ${rst.log.length ? `<div class="adm-box" style="margin-top:10px;font-size:13px">${rst.log.slice(0, 8).map((l) => `<div>${esc(dayHm(l.at))} · <b>${esc(l.label)}</b> : ${esc(l.detail)}</div>`).join("")}</div>` : ""}</section>`;
  const keyFavHtml = keyFav.length ? `<div class="adm-box" style="margin-bottom:12px"><p style="font-size:14px;margin:0 0 10px">${keyFav.length} radio(s) FM/DAB+ venues de la clé sont dans vos favoris (ajoutées avant la nouvelle règle) : ${keyFav.slice(0, 8).map((x) => esc(x.name)).join(", ")}${keyFav.length > 8 ? "…" : ""}. Elles n'ont ni flux internet, ni émission suivie, ni enregistrement.</p>
    <button class="btn ghost small" data-keyfavoff>Les retirer des favoris (elles restent dans Explorer)</button></div>` : "";
  const dupHtml = dups.length ? `<section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Doublons à rassembler</h3></div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Ces fiches semblent être la même radio. « Rassembler » n'en garde qu'une, avec toutes les sources (internet, DAB+, FM), les émissions, les enregistrements et la grille.</p>
    <div class="adm-list">${dups.map((g) => `<div class="adm-row"><div class="adm-main"><b>${g.map((x) => esc(x.name) + ` <span class="sbadge">${KN[x.kind]}</span>`).join(" · ")}</b></div>
      <div class="adm-act"><button class="btn small" data-admmerge='${esc(JSON.stringify(g.map((x) => x.id)))}'>Rassembler dans « ${esc(g[0].name)} »</button></div></div>`).join("")}</div></section>` : "";
  v.innerHTML = `<section class="section"><div class="section-head"><h2>Administration</h2><a class="link" href="#/guide">Grilles ›</a></div>
    <div class="section-head"><h3 style="font:600 18px var(--serif)">Grilles des radios</h3><button class="btn ghost small" data-admall>Tout relire</button></div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Pour chaque radio favorite : d'où vient sa grille et ce qu'Onderra a trouvé. « Régler » permet de changer de source ou de décrire un lecteur sur mesure pour le site de la radio.</p>
    <div class="adm-list">${data.stations.map(guideRow).join("") || '<div class="empty">Aucune radio favorite.</div>'}</div></section>
    ${dupHtml}
    ${prioHtml}
    ${siteGridsHtml(sgr)}
    ${guideLogHtml(glog)}
    <section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Clé radio (DAB+ et FM)</h3>
      <div class="row" style="gap:6px;flex-wrap:wrap"><button class="btn small" data-scanall>Tout scanner</button><button class="btn ghost small" data-dabscan>Chercher en DAB+</button><button class="btn ghost small" data-fmscan>Chercher en FM</button><button class="btn ghost small" data-linkdir>Relier à l'annuaire</button></div></div>
      ${keyFavHtml}
      ${unnamed.length ? `<details class="adm-box" style="margin-bottom:12px"><summary style="cursor:pointer;font-size:14px"><b>${unnamed.length} station(s) FM sans nom</b> (le RDS n'a rien donné) : les nommer ou les retirer</summary>
        <div class="adm-list scroll-list" style="margin-top:8px">${unnamed.map((u) => `<div class="adm-row"><div class="adm-main"><b>${esc(u.name)}</b>${u.recordings ? '<small>a des enregistrements</small>' : ""}</div>
          <div class="adm-act" style="gap:6px"><input data-unname="${esc(u.id)}" placeholder="Nom de la radio" style="width:150px"><button class="btn ghost small" data-unsave="${esc(u.id)}">Nommer</button></div></div>`).join("")}</div>
        <button class="btn ghost small" data-unremove style="margin-top:8px">Retirer toutes les stations sans nom</button></details>` : ""}
      <div id="linkdir"></div>
      <div id="scanall"></div>
      <div class="adm-box" id="dabbox"><div class="spinner"></div></div></section>
    ${resetHtml}
    <section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Mot de passe administrateur</h3></div>
    <div class="adm-box"><p class="muted" style="font-size:14px;margin:0 0 12px">${status.password ? "Un mot de passe protège l'administration et les réglages. L'écoute et les enregistrements restent libres." : "Facultatif. Sans mot de passe, tout le monde sur le réseau (et dans Home Assistant) peut changer les réglages et les grilles."}</p>
      <div class="row"><input name="pw1" type="password" autocomplete="new-password" placeholder="${status.password ? "Nouveau mot de passe" : "Mot de passe"}" style="flex:1">
        <input name="pw2" type="password" autocomplete="new-password" placeholder="Confirmer" style="flex:1"></div>
      <div class="row" style="margin-top:12px;gap:8px;flex-wrap:wrap"><button class="btn small" data-admpw>${status.password ? "Changer le mot de passe" : "Poser le mot de passe"}</button>
        ${status.password ? '<button class="btn ghost small" data-admpwoff>Retirer le mot de passe</button><button class="btn ghost small" data-admlogout>Se déconnecter</button>' : ""}</div></div></section>`;
  const reload = () => views.admin(v);
  v.onclick = async (e) => {
    const t = e.target; let b;
    if ((b = t.closest("[data-admedit]"))) return guideEditor(data.stations.find((g) => g.id === b.dataset.admedit), data, reload);
    if ((b = t.closest("[data-admrefresh]"))) {
      b.disabled = true; b.textContent = "Lecture…";
      try { const g = await api(`admin/stations/${encodeURIComponent(b.dataset.admrefresh)}/refresh`, { method: "POST" }); const i = data.stations.findIndex((x) => x.id === g.id); data.stations[i] = g; b.closest(".adm-row").outerHTML = guideRow(g); }
      catch (err) { toast(err.message); b.disabled = false; b.textContent = "Relire"; }
      return;
    }
    if ((b = t.closest("[data-admmerge]"))) {
      const ids = JSON.parse(b.dataset.admmerge); b.disabled = true;
      try { for (const o of ids.slice(1)) await api(`stations/${encodeURIComponent(ids[0])}/merge`, { method: "POST", body: { other: o } }); toast("Fiches rassemblées"); S.stations = await api("stations"); }
      catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-scanstop]"))) { await api("radio/scan-stop", { method: "POST" }).catch(() => {}); toast("Arrêt de la recherche (les radios trouvées sont gardées)…"); return; }
    if ((b = t.closest("[data-scanall]"))) {
      if (!confirm("Tout scanner : recherche DAB+ puis FM (10 à 15 minutes, la clé ne sert qu'à ça pendant ce temps).\n\nLes nouvelles radios vont dans la liste générale (Explorer › DAB+ / FM), pas dans vos favoris. Une radio déjà dans vos favoris reçoit seulement la nouvelle source. Lancer ?")) return;
      b.disabled = true;
      try { await api("radio/scan-all", { method: "POST", body: {} }); } catch (err) { toast(err.message); }
      b.disabled = false; return scanAllPanel(v);
    }
    if ((b = t.closest("[data-dabscan]"))) { b.disabled = true; try { await api("dab/scan", { method: "POST", body: {} }); } catch (err) { toast(err.message); } b.disabled = false; return dabPanel(v); }
    if ((b = t.closest("[data-fmscan]"))) { b.disabled = true; try { await api("fm/scan", { method: "POST" }); } catch (err) { toast(err.message); } b.disabled = false; return dabPanel(v); }
    if ((b = t.closest("[data-radioall]"))) {
      b.disabled = true; b.textContent = "Ajout…";
      try { const r = await api("radio/add-found", { method: "POST", body: {} }); toast(`${r.added.length} radio(s) ajoutée(s) à la liste (Explorer)` + (r.linked.length ? `, ${r.linked.length} rattachée(s) à une fiche existante` : "")); } catch (err) { toast(err.message); }
      return dabPanel(v);
    }
    if ((b = t.closest("[data-dabadd]"))) {
      const f = JSON.parse(b.dataset.dabadd); b.disabled = true;
      const id = f.kind === "fm" ? `fm-${String(f.sid).replace(".", "-")}` : `dab-${f.channel}-${f.sid.replace(/^0x/, "")}`;
      try { const st = await api("stations", { method: "POST", body: { id, name: f.name, url: f.url, tags: f.kind, country: "FR", favorite: false } });
        toast(st.merged ? `Source ajoutée à « ${st.name} »` : `${f.name} ajoutée à la liste (Explorer › ${f.kind === "fm" ? "FM" : "DAB+"}) ; l'étoile la met dans vos favoris`); dabPanel(v); }
      catch (err) { toast(err.message); b.disabled = false; }
      return;
    }
    if ((b = t.closest("[data-rst]"))) {
      const k = b.dataset.rst;
      if (!confirm(`${RST[k][0]} ?\n\n${RST[k][1].replace(/<[^>]+>/g, "")}\n\nUne copie de la base est faite avant ; « Annuler la dernière » permet de revenir en arrière.`)) return;
      b.disabled = true;
      try { const r = await api(`admin/reset/${k}`, { method: "POST" }); toast(`${RST[k][0]} : ${r.detail}`); S.stations = await api("stations"); if (k === "settings") S.settings = (await api("state")).settings; }
      catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-rstundo]"))) {
      if (!confirm("Annuler la dernière remise à zéro ? La base revient exactement comme juste avant.")) return;
      try { await api("admin/reset/undo", { method: "POST" }); toast("Dernière remise à zéro annulée"); S.stations = await api("stations"); S.settings = (await api("state")).settings; }
      catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-rstdeffav]"))) {
      try { const r = await api("admin/reset/default-favorites", { method: "PUT" }); toast(`${r.count} radio(s) gardée(s) comme favoris par défaut`); } catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-unsave]"))) {
      const id = b.dataset.unsave, name = v.querySelector(`[data-unname="${CSS.escape(id)}"]`).value.trim();
      if (!name) return toast("Tapez le nom de la radio");
      try { await api(`stations/${encodeURIComponent(id)}`, { method: "PATCH", body: { name } }); await api("radio/sync", { method: "POST" }).catch(() => {}); toast(`Nommée « ${name} » (rattachée si une radio porte ce nom)`); S.stations = await api("stations"); } catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-unremove]"))) {
      if (!confirm(`Retirer les ${unnamed.length} stations FM sans nom ? Celles qui ont des enregistrements quittent seulement vos favoris. Une prochaine recherche FM pourra les retrouver.`)) return;
      try { const r = await api("radio/unnamed/remove", { method: "POST" }); toast(`${r.count} station(s) retirée(s)`); S.stations = await api("stations"); } catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-linkdir]"))) {
      b.disabled = true;
      try { await api("radio/link-directory", { method: "POST" }); } catch (err) { toast(err.message); }
      b.disabled = false; return linkDirPanel(v);
    }
    if (t.matches && t.matches("[data-cleanpref]")) {
      api("settings", { method: "PUT", body: { prefer_clean_streams: t.checked } }).then(() => toast(t.checked ? "Flux sans pub ajoutée d'abord" : "Ordre des flux de la fiche")).catch((err) => toast(err.message));
      return;
    }
    if ((b = t.closest("[data-cleanrun]"))) {
      b.disabled = true;
      try { await api("admin/clean-streams", { method: "POST" }); toast("Nettoyage lancé : chaque adresse est testée avant d'être gardée"); setTimeout(route, 15000); } catch (err) { toast(err.message); b.disabled = false; }
      return;
    }
    if ((b = t.closest("[data-prio-save]"))) {
      const out = {};
      for (const use of Object.keys(PUSE)) {
        out[use] = [0, 1, 2].map((i) => v.querySelector(`[data-prio="${use}"][data-i="${i}"]`).value);
        if (new Set(out[use]).size !== 3) return toast(`${PUSE[use]} : choisissez internet, DAB+ et FM une fois chacun`);
      }
      try { await api("settings", { method: "PUT", body: { source_priority: out } }); toast("Priorité des flux enregistrée"); } catch (err) { toast(err.message); }
      return;
    }
    if ((b = t.closest("[data-keyfavoff]"))) {
      if (!confirm(`Retirer ${keyFav.length} radio(s) FM/DAB+ de vos favoris ? Elles restent dans Explorer et l'étoile les remet en favori.`)) return;
      try { const r = await api("radio/key-favorites/unfavorite", { method: "POST" }); toast(`${r.count} radio(s) retirée(s) des favoris`); S.stations = await api("stations"); } catch (err) { toast(err.message); }
      return reload();
    }
    if ((b = t.closest("[data-admall]"))) { b.disabled = true; b.textContent = "Lecture…"; try { await api("guide/refresh", { method: "POST" }); } catch (err) { toast(err.message); } return reload(); }
    if ((b = t.closest("[data-admpw]"))) {
      const p1 = v.querySelector("[name=pw1]").value, p2 = v.querySelector("[name=pw2]").value;
      if (!p1) return toast("Tape un mot de passe");
      if (p1 !== p2) return toast("Les deux mots de passe sont différents");
      try { const r = await api("admin/password", { method: "PUT", body: { password: p1 } }); localStorage.setItem("onderra-admin", r.token || ""); toast("Mot de passe enregistré"); reload(); } catch (err) { toast(err.message); }
      return;
    }
    if ((b = t.closest("[data-admpwoff]"))) {
      if (!confirmDelete(b)) return;
      try { await api("admin/password", { method: "PUT", body: { password: "" } }); localStorage.removeItem("onderra-admin"); toast("Mot de passe retiré"); reload(); } catch (err) { toast(err.message); }
      return;
    }
    if ((b = t.closest("[data-admlogout]"))) { await api("admin/logout", { method: "POST" }).catch(() => {}); localStorage.removeItem("onderra-admin"); toast("Déconnecté"); location.hash = "#/"; }
  };
  if (focus) { const g = data.stations.find((x) => x.id === focus); if (g) guideEditor(g, data, reload); }
  dabPanel(v); scanAllPanel(v); linkDirPanel(v);
};

async function scanAllPanel(v) {
  const box = $("#scanall", v); if (!box) return;
  const st = await api("radio/scan-all").catch(() => null); if (!st) return;
  const r = st.report;
  let html = "";
  if (st.running) html = `<p style="margin:8px 0"><button class="btn small" data-scanstop style="float:right">Arrêter la recherche</button><b>Tout scanner…</b> ${esc(st.step)}${st.step.startsWith("Recherche DAB") && st.dab.total ? ` (canal ${esc(st.dab.channel || "")}, ${st.dab.done}/${st.dab.total})` : st.step.startsWith("Recherche FM") && st.fm.total ? ` (${st.fm.done}/${st.fm.total})` : ""}</p>`;
  else if (r) html = `<div class="adm-box" style="margin:8px 0;font-size:14px"><b>Dernier « Tout scanner »</b> · ${dayLabel(r.at)} ${hm(r.at)}${r.minutes ? ` · ${r.minutes} min` : ""}<br>
    ${r.error && !r.added ? `<span style="color:var(--accent2)">${esc(r.error)}</span>` : `${r.dab ?? 0} radios DAB+ et ${r.fm ?? 0} FM captées · <b>${(r.added || []).length} ajoutées</b> · <b>${(r.linked || []).length} rattachées</b> à une fiche existante${(r.unnamed || []).length ? ` · ${r.unnamed.length} FM sans nom RDS laissées de côté` : ""}${(r.duplicates || []).length ? ` · <span style="color:var(--accent2)">${r.duplicates.length} doublon(s) à vérifier ci-dessous</span>` : ""}
    ${(r.linked || []).length ? `<details style="margin-top:6px"><summary class="link" style="cursor:pointer">Rattachées</summary><small>${r.linked.map(esc).join("<br>")}</small></details>` : ""}
    ${(r.added || []).length ? `<details><summary class="link" style="cursor:pointer">Ajoutées</summary><small>${r.added.map(esc).join(", ")}</small></details>` : ""}`}</div>`;
  if (html !== box._html) { box.innerHTML = html; box._html = html; }
  if (st.running) setTimeout(() => { if (document.body.contains(box)) { scanAllPanel(v); dabPanel(v); } }, 4000);
  else if (box._wasRunning) { box._wasRunning = false; views.admin(v); return; }
  box._wasRunning = st.running;
}
async function dabPanel(v) {
  const box = $("#dabbox", v); if (!box) return;
  const [st, sc, fm] = await Promise.all([api("dab/status").catch((e) => ({ ok: false, error: e.message })), api("dab/scan"), api("fm/scan").catch(() => ({ running: false }))]);
  const found = sc.found || [];
  const running = sc.running || fm.running;
  const prog = sc.running ? `<p style="margin:0 0 10px"><button class="btn small" data-scanstop style="float:right">Arrêter la recherche</button><b>Recherche DAB+…</b> canal ${esc(sc.channel)} (${sc.done}/${sc.total}). Environ 5 minutes ; les radios de la clé sont coupées pendant ce temps.</p>`
    : fm.running ? `<p style="margin:0 0 10px"><button class="btn small" data-scanstop style="float:right">Arrêter la recherche</button><b>Recherche FM…</b> ${esc(fm.step || "")}${fm.total ? ` (${fm.done}/${fm.total})` : ""}. Environ 3 à 5 minutes.</p>` : "";
  const where = st.builtin ? "intégrée à Onderra" : esc(st.url || "");
  const state = !st.ok ? `<p style="color:var(--accent2);font-size:14px;margin:0 0 10px">Clé radio indisponible (${where}) : ${esc(st.error || "")}.</p>`
    : st.idle ? `<p class="muted" style="font-size:14px;margin:0 0 10px">Clé radio ${where}, ${st.fm ? `en FM sur ${esc(st.fm)} MHz` : "au repos"}.</p>`
    : `<p class="muted" style="font-size:14px;margin:0 0 10px">Clé radio ${where}${st.ensemble ? ` · bouquet « ${esc(st.ensemble)} »${st.channel ? " canal " + esc(st.channel) : ""}` : ""}${st.snr != null ? ` · signal ${Number(st.snr).toFixed(1)} dB` : ""}.</p>`;
  const todo = found.filter((f) => !f.added);
  const row = (f) => `<div class="adm-row"><div class="thumb">${esc(f.kind === "fm" ? "FM" : f.channel)}</div><div class="adm-main"><b>${esc(f.name)}</b><small>${f.kind === "fm" ? esc(f.ensemble) : `${esc(f.ensemble || "")} · canal ${esc(f.channel)}`}${f.dls ? " · " + esc(f.dls) : ""}</small>
      ${f.twin && !f.added ? `<small style="color:var(--accent)">rejoindra la fiche « ${esc(f.twin)} »</small>` : ""}</div>
      <div class="adm-act">${f.added ? '<span class="muted" style="font-size:13px">Dans vos radios</span>' : `<button class="btn small" data-dabadd='${esc(JSON.stringify(f))}'>${f.twin ? "Rattacher" : "Ajouter"}</button>`}</div></div>`;
  const list = found.length ? `${todo.length > 1 ? `<div class="row" style="justify-content:flex-end;margin-bottom:8px"><button class="btn small" data-radioall>Tout ajouter (${todo.length})</button></div>` : ""}
      <div class="adm-list">${found.map(row).join("")}</div>`
    : !running ? `<p class="muted" style="font-size:14px;margin:0">Aucune radio trouvée pour l'instant. « Chercher en DAB+ » parcourt les canaux 5A à 13F ; « Chercher en FM » repère les stations de 87,5 à 108 MHz et lit leur nom RDS.</p>` : "";
  const html = state + prog + list + (sc.error ? `<p style="color:var(--accent2);font-size:13px">${esc(sc.error)}</p>` : "") + (fm.error ? `<p style="color:var(--accent2);font-size:13px">${esc(fm.error)}</p>` : "");
  if (html !== box._html) {  // rafraîchi pendant la recherche : on garde la position de défilement de la liste
    const keep = box.querySelector(".adm-list")?.scrollTop || 0, y = window.scrollY;
    box.innerHTML = html; box._html = html;
    const l = box.querySelector(".adm-list"); if (l) l.scrollTop = keep;
    window.scrollTo(0, y);
  }
  if (running) setTimeout(() => { if (document.body.contains(box)) dabPanel(v); }, 4000);
}

async function linkDirPanel(v) {
  const box = v.querySelector("#linkdir"); if (!box) return;
  let st; try { st = await api("radio/link-directory"); } catch (_) { return; }
  const r = st.report;
  if (st.running) box.innerHTML = `<div class="adm-box" style="margin-bottom:10px;font-size:14px"><b>Rattachement à l'annuaire…</b> ${st.done}/${st.total}</div>`;
  else if (r) box.innerHTML = `<div class="adm-box" style="margin-bottom:10px;font-size:14px"><b>Annuaire</b> (${esc(ago(r.at))}) : ${r.linked.length} radio(s) reliée(s)${r.linked.length ? ` <small class="muted">(${r.linked.slice(0, 10).map(esc).join(", ")}${r.linked.length > 10 ? "…" : ""})</small>` : ""}.
    ${r.doubt.length ? `<br>À choisir vous-même (fiche ⋯ › Associer à l'annuaire) : ${r.doubt.map(esc).join(", ")}.` : ""}
    ${r.none.length ? `<br>Pas trouvées : ${r.none.map(esc).join(", ")}.` : ""}${r.twins.length ? `<br>Doublons à rassembler : ${r.twins.map(esc).join(", ")}.` : ""}
    ${st.todo ? `<br><span class="muted">${st.todo} radio(s) de la clé sans flux internet.</span>` : ""}</div>`;
  else box.innerHTML = "";
  if (st.running) setTimeout(() => { if (document.body.contains(box)) linkDirPanel(v); }, 3000);
}
// grilles lues directement sur les sites des radios (module maison, sans service extérieur)
function siteGridsHtml(list) {
  const l = (list || []).filter((x) => x.homepage && !x.skip);
  if (!l.length) return "";
  const ok = l.filter((x) => x.url && x.count);
  const row = (x) => `<div class="adm-row"><div class="adm-main"><b>${esc(x.name)}</b>
    <small>${x.url && x.count ? `<span style="color:var(--accent)">${x.count} émissions</span> · <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.url.replace(/^https?:\/\//, ""))}</a>${x.block ? ` · bloc « ${esc(x.block)} »` : ""} · réussi ${esc(ago(x.ok_at || x.at))}`
      : x.none_at ? `<span style="color:var(--accent2)">pas de grille trouvée sur ${esc((x.homepage || "").replace(/^https?:\/\//, ""))}</span> · ${esc(ago(x.none_at))} · autres sources utilisées` : "pas encore cherchée"}</small></div>
    <button class="btn ghost small" data-sgretry="${esc(x.id)}">Relancer</button></div>`;
  return `<section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Grilles des sites des radios</h3></div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Onderra lit lui-même la grille sur le site de chaque radio, sans réglage ni service extérieur : il trouve la page, repère les heures et les blocs qui se répètent, et complète les résumés avec la page de chaque émission. Si un site change, la recherche repart toute seule ; en attendant, TuneIn ou myTuner prennent le relais. ${ok.length}/${l.length} radios lues sur leur site.</p>
    <details ${ok.length < l.length ? "" : ""}><summary class="link" style="cursor:pointer;margin-bottom:8px">Détail par radio</summary><div class="adm-list">${l.map(row).join("")}</div></details></section>`;
}
function guideLogHtml(log) {
  if (!log.length) return "";
  const last = {}; log.forEach((l) => { last[l.sid] = l; });
  const missing = Object.values(last).filter((l) => !l.count);
  const rows = log.slice(-60).reverse().map((l) => `<div class="adm-row"><div class="thumb" style="font-size:11px">${hm(l.at)}</div><div class="adm-main"><b>${esc(l.name || l.sid)}</b>
    <small>${esc(l.provider)} · ${l.count ? `<span style="color:var(--accent)">${l.count} émissions</span>` : `<span style="color:var(--accent2)">${esc(l.error || "rien trouvé")}</span>`}${l.step && l.step !== "lecture" ? " · " + esc(l.step) : ""} · ${dayLabel(l.at)}</small></div></div>`).join("");
  return `<section class="section"><div class="section-head"><h3 style="font:600 18px var(--serif)">Journal des grilles</h3></div>
    <p class="muted" style="font-size:14px;margin:-4px 2px 12px">Chaque lecture de grille est notée ici. Une radio sans grille est relue toutes les 30 minutes ; si TuneIn n'a rien, Onderra cherche aussi sur myTuner et garde la source qui marche.
    ${missing.length ? `<br><b style="color:var(--accent2)">Sans grille pour l'instant : ${missing.map((l) => esc(l.name || l.sid)).join(", ")}</b> (« Régler » permet de donner l'adresse d'une page de grille).` : "<br>Toutes les radios ont une grille."}</p>
    <details><summary class="link" style="cursor:pointer;margin-bottom:8px">Voir les ${Math.min(60, log.length)} dernières lectures</summary><div class="adm-list">${rows}</div></details></section>`;
}

function scraperFields(c = {}) {
  const css = c.css || {}, js = c.json || {};
  const f = (grp, k, label, ph, val) => `<div class="field"><label>${label}</label><input name="${grp}.${k}" value="${esc(val || "")}" placeholder="${esc(ph)}"></div>`;
  return `<div class="adm-scraper">
    <div class="field"><label>Adresse de la page de grille</label><input name="url" value="${esc(c.url || "")}" placeholder="https://www.exemple.fr/grille?date={date:%Y-%m-%d}" inputmode="url">
      <div class="hint">{date:%d-%m-%Y} est remplacé par chaque jour (hier, aujourd'hui, les jours suivants), {week} par 0 puis 1, {ts} par le début du jour en secondes. Sans ces repères, la page est lue une fois.</div></div>
    <div class="row"><div class="field" style="flex:2"><label>Méthode</label><select name="mode">
        ${[["auto", "Automatique (données de la page, sinon texte)"], ["texte", "Texte : heures puis titres"], ["css", "Sélecteurs CSS"], ["json", "Réponse JSON"]].map(([k, l]) => `<option value="${k}" ${(c.mode || "auto") === k ? "selected" : ""}>${l}</option>`).join("")}</select></div>
      <div class="field" style="flex:1"><label>Jours lus</label><input name="days" type="number" min="1" max="14" value="${c.days || 7}"></div></div>
    <div class="m-texte m-auto"><div class="field"><label>Lignes à ignorer (expression régulière, facultatif)</label><input name="skip" value="${esc(c.skip || "")}" placeholder="(?i)^(écouter|voir plus|podcast)$"></div></div>
    <div class="m-css"><div class="hint" style="margin-bottom:10px">Un sélecteur par information, cherché dans chaque bloc. Ajoute @attribut pour lire un attribut (ex. time@datetime, img@src).</div>
      ${f("css", "item", "Bloc d'une émission", "li.programme", css.item)}
      <div class="row">${f("css", "start", "Heure de début", ".heure", css.start)}${f("css", "end", "Heure de fin (facultatif)", ".fin", css.end)}</div>
      <div class="row">${f("css", "title", "Titre", "h3", css.title)}${f("css", "subtitle", "Sous-titre", ".sous-titre", css.subtitle)}</div>
      <div class="row">${f("css", "hosts", "Animateurs", ".animateur", css.hosts)}${f("css", "description", "Résumé", "p", css.description)}</div>
      <div class="row">${f("css", "image", "Image", "img@src", css.image)}${f("css", "url", "Lien", "a@href", css.url)}</div></div>
    <div class="m-json"><div class="hint" style="margin-bottom:10px">Chemins séparés par des points (ex. data.grid ou items[0].steps). Heures en secondes, millisecondes, ISO 8601 ou « 06:30 ».</div>
      ${f("json", "items", "Liste des émissions", "data.grid", js.items)}
      <div class="row">${f("json", "start", "Début", "start", js.start)}${f("json", "end", "Fin", "end", js.end)}</div>
      <div class="row">${f("json", "title", "Titre", "title", js.title)}${f("json", "subtitle", "Sous-titre", "subtitle", js.subtitle)}</div>
      <div class="row">${f("json", "hosts", "Animateurs", "hosts", js.hosts)}${f("json", "image", "Image", "image", js.image)}</div></div>
    <div class="row" style="gap:8px"><button class="btn ghost small" data-sheet-act="test">Tester sans enregistrer</button></div>
    <div class="adm-test"></div></div>`;
}

function readScraper(card) {
  const c = { url: card.querySelector("[name=url]").value.trim(), mode: card.querySelector("[name=mode]").value,
    days: +card.querySelector("[name=days]").value || 7, skip: card.querySelector("[name=skip]").value.trim(), css: {}, json: {} };
  $$("[name^='css.'],[name^='json.']", card).forEach((i) => { const [g, k] = i.name.split("."); if (i.value.trim()) c[g][k] = i.value.trim(); });
  return c;
}

function guideEditor(g, data, done) {
  if (!g) return;
  const sel = (name, vals, cur) => `<select name="${name}">${vals.map((x) => `<option ${cur === x ? "selected" : ""}>${x}</option>`).join("")}</select>`;
  sheet(`<h3>Grille de ${esc(g.name)}</h3>
    <div class="field"><label>Source</label><select name="prov">${PROVIDERS.map(([k, l]) => `<option value="${k}" ${(g.provider || "") === k ? "selected" : ""}>${l}</option>`).join("")}</select></div>
    <div class="p p-radiofrance field"><label>Station Radio France</label>${sel("rf", data.radiofrance, g.provider === "radiofrance" ? g.ref : "")}</div>
    <div class="p p-web field"><label>Site</label>${sel("web", data.web, g.provider === "web" ? g.ref : "")}</div>
    <div class="p p-tunein field"><label>Identifiant TuneIn (sNNNN)</label><input name="tunein" value="${esc(g.tunein || "")}" placeholder="s6617">
      <div class="hint">Laisse vide en automatique : Onderra cherche la radio par son nom.${g.tunein ? ` Identifiant trouvé : ${esc(g.tunein)}.` : ""}</div></div>
    <div class="p p-mytuner field"><label>Page de la radio sur myTuner</label><input name="mytuner" value="${esc(g.provider === "mytuner" ? g.ref || "" : "")}" placeholder="https://mytuner-radio.com/fr/radio/…" inputmode="url">
      <div class="hint">Cherche la radio sur mytuner-radio.com et colle l'adresse de sa page : Onderra lit sa grille de la semaine (lundi → dimanche).</div></div>
    <div class="p p-spi field"><label>Adresse du fichier SPI</label><input name="spi" value="${esc(g.provider === "spi" ? g.ref || "" : "")}" placeholder="https://…/{date}_PI.xml"><div class="hint">{date} est remplacé par AAAAMMJJ.</div></div>
    <div class="p p-scraper">${scraperFields(g.scraper || { url: g.homepage || "" })}</div>
    <div class="row" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-sheet-act="save">Enregistrer et lire la grille</button></div>`,
  async (act, card) => {
    const prov = card.querySelector("[name=prov]").value;
    const out = card.querySelector(".adm-test");
    if (act === "test") {
      out.innerHTML = '<div class="spinner"></div>';
      try {
        const r = await api("admin/scraper/test", { method: "POST", body: readScraper(card) });
        const errs = r.pages.filter((p) => p.error);
        out.innerHTML = `<p style="margin:10px 0 6px"><b>${r.count} émission${r.count > 1 ? "s" : ""} trouvée${r.count > 1 ? "s" : ""}</b> sur ${r.pages.length} page${r.pages.length > 1 ? "s" : ""}.</p>
          ${errs.length ? `<p style="color:var(--accent2);font-size:13px;margin:0 0 6px">${errs.slice(0, 3).map((p) => esc(p.error)).join("<br>")}</p>` : ""}
          <div class="adm-items">${r.items.slice(0, 30).map((i) => `<div><span>${esc(dayHm(i.start))}–${hm(i.end)}</span><b>${esc(i.title)}</b>${i.subtitle || i.hosts ? `<small>${esc(i.hosts || i.subtitle)}</small>` : ""}</div>`).join("")}</div>`;
      } catch (e) { out.innerHTML = `<p style="color:var(--accent2)">${esc(e.message)}</p>`; }
      return;
    }
    if (act !== "save") return;
    const body = { provider: prov || null };
    if (prov === "radiofrance") body.ref = card.querySelector("[name=rf]").value;
    if (prov === "web") body.ref = card.querySelector("[name=web]").value;
    if (prov === "spi") body.ref = card.querySelector("[name=spi]").value.trim();
    if (prov === "mytuner") body.ref = card.querySelector("[name=mytuner]").value.trim();
    if (prov === "tunein") body.ref = card.querySelector("[name=tunein]").value.trim();
    if (!prov) body.tunein_reset = true;
    if (prov === "scraper") body.scraper = readScraper(card);
    const btn = card.querySelector("[data-sheet-act=save]"); btn.disabled = true; btn.textContent = "Lecture de la grille…";
    try {
      const r = await api(`admin/stations/${encodeURIComponent(g.id)}/guide`, { method: "PUT", body });
      closeSheet();
      toast(r.status && r.status.error ? "Enregistré, mais : " + r.status.error : `${r.upcoming} émissions à venir`);
      done();
    } catch (e) { toast(e.message); btn.disabled = false; btn.textContent = "Enregistrer et lire la grille"; }
  }, (card) => {
    const sync = () => {
      const p = card.querySelector("[name=prov]").value;
      $$(".p", card).forEach((el) => el.classList.toggle("hidden", !el.classList.contains("p-" + (p || "auto"))));
      const m = card.querySelector("[name=mode]").value;
      $$(".m-texte,.m-css,.m-json", card).forEach((el) => el.classList.toggle("hidden", !el.classList.contains("m-" + m)));
    };
    card.addEventListener("change", (e) => { if (e.target.name === "prov" || e.target.name === "mode") sync(); });
    sync();
  });
}

// ---- explorer
const COUNTRIES = [["FR", "France"], ["BE", "Belgique"], ["CH", "Suisse"], ["CA", "Canada"], ["GB", "Royaume-Uni"], ["US", "États-Unis"], ["", "Monde"]];
const TAGS = [["", "Populaires"], ["news", "Info"], ["talk", "Parlé"], ["jazz", "Jazz"], ["classical", "Classique"], ["rock", "Rock"], ["pop", "Pop"], ["electronic", "Électro"], ["chill", "Chill"], ["hip hop", "Rap"], ["sport", "Sport"], ["culture", "Culture"]];
const EX = { q: "", country: "FR", tag: "", kind: "", provider: "", results: [] };
const KINDS = [["", "Toutes réceptions"], ["web", "Internet"], ["dab", "DAB+"], ["fm", "FM"]];
views.explore = async (v) => {
  v.innerHTML = `<div class="phead"><h1>Explorer</h1><p class="muted">Plus de 50 000 radios dans le monde, et celles que capte votre clé DAB+/FM</p></div>
    <div id="ex-bar"></div><div id="ex-results"><div class="spinner"></div></div>
    <p class="muted" style="font-size:13px;margin-top:16px">Annuaire libre <a href="https://www.radio-browser.info" target="_blank" rel="noopener" style="color:var(--accent)">radio-browser</a>.
      Une radio manque ? <button class="link" data-addcustom style="color:var(--accent)">Ajouter un flux à la main</button></p>`;
  renderExBar(true);
  await searchDir();
};
function renderExBar(force = false) {
  const box = $("#ex-bar"); if (!box) return;
  if (!force && box.contains(document.activeElement)) return; // on ne coupe pas la saisie en cours
  const provs = [...new Set(EX.results.filter((r) => r.kind === "web").map((r) => r.provider).filter(Boolean))].sort((a, b) => a.localeCompare(b, "fr"));
  box.innerHTML = filterBar({
    id: "explore", seg: [["", "Toutes"], ["web", "Internet"], ["dab", "DAB+"], ["fm", "FM"]], segVal: EX.kind,
    search: EX.q, searchPh: "Nom d'une radio…", live: true,
    groups: [
      { key: "country", label: "Pays", value: EX.country, def: "FR", options: COUNTRIES },
      { key: "tag", label: "Genre", value: EX.tag, def: "", options: TAGS.map(([t, n]) => [t, t ? n : "Tous"]) },
      ...(provs.length > 1 || EX.provider ? [{ key: "provider", label: "Fournisseur du flux internet", value: EX.provider, def: "", options: [["", "Tous"], ...provs.map((p) => [p, p])] }] : []),
    ],
    set: (k, val) => { EX[k] = val; if (k !== "provider") EX.provider = ""; },
    onSeg: (k) => { EX.kind = k; EX.provider = ""; }, onQ: (q) => { EX.q = q; },
    reset: () => { EX.country = "FR"; EX.tag = ""; EX.provider = ""; EX.q = ""; },
    refresh: async () => { renderExBar(true); await searchDir(); }, refreshQ: () => searchDir(),
  });
}
async function searchDir() {
  const box = $("#ex-results"); if (!box) return;
  box.innerHTML = '<div class="spinner"></div>';
  try {
    EX.results = await api(`directory?q=${encodeURIComponent(EX.q)}&country=${EX.country}&tag=${encodeURIComponent(EX.tag)}&kind=${EX.kind}`);
  } catch (e) { box.innerHTML = `<div class="empty"><b>Annuaire injoignable</b>${esc(e.message)}</div>`; return; }
  if (!EX.results.length) { box.innerHTML = `<div class="empty">Aucune radio trouvée.${EX.kind === "dab" || EX.kind === "fm" ? " Pour la clé radio, lancez d'abord une recherche dans Administration › Clé radio." : ""}</div>`; return; }
  renderDir(box);
}
function renderDir(box) {
  const provs = [...new Set(EX.results.filter((r) => r.kind === "web").map((r) => r.provider))];
  if (EX.provider && !provs.includes(EX.provider)) EX.provider = "";
  renderExBar();
  const KB = { web: "Internet", dab: "DAB+", fm: "FM" };
  let rows = EX.results.map((r, i) => [r, i]).filter(([r]) => !EX.provider || (r.kind === "web" && r.provider === EX.provider));
  if (!EX.kind) {  // une ligne par radio, avec un badge par mode de réception
    const key = (n) => (n || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/\b(radio|fm|dab|lyon|hd|hq)\b/g, "").replace(/[^a-z0-9]/g, "");
    const groups = new Map();
    rows.forEach(([r, i]) => { const k = key(r.name) || r.url; const g = groups.get(k); if (g) { g.kinds.add(r.kind); if (r.favorite && !g.r.favorite) { g.r = r; g.i = i; } } else groups.set(k, { r, i, kinds: new Set([r.kind]) }); });
    rows = [...groups.values()].map((g) => [{ ...g.r, kinds: [...g.kinds] }, g.i]);
  }
  box.innerHTML = `<p class="count muted">${rows.length} radio${rows.length > 1 ? "s" : ""}</p>
    <div class="list">${rows.map(([r, i]) => `<div class="item">${logo(r, "thumb")}
    <div class="txt"><b>${esc(r.name)}</b><small>${(r.kinds || [r.kind]).map((k) => `<span class="sbadge ${k === "web" ? "" : "air"}">${KB[k] || "Internet"}</span>`).join("")}${esc([r.provider, r.codec && r.codec + (r.bitrate ? " " + r.bitrate + " k" : ""), r.kind === "web" ? (r.tags || "").split(",").slice(0, 2).join(", ") : ""].filter(Boolean).join(" · "))}</small>${r.twin ? `<small style="color:var(--accent)">Déjà dans vos radios (« ${esc(r.twin.name)} ») : l'étoile ajoute ce flux comme autre source</small>` : ""}</div>
    <div class="acts"><button data-explay="${i}" aria-label="Écouter">${ICON.play}</button>
    <button data-exfav="${i}" class="${r.favorite ? "on" : ""}" aria-label="Favori">${r.favorite ? ICON.starFill : ICON.star}</button></div></div>`).join("")}</div>`;
}
async function ensureStation(r, favorite) {
  const st = await api("stations", { method: "POST", body: { ...r, favorite } });
  const i = S.stations.findIndex((s) => s.id === st.id);
  if (i >= 0) S.stations[i] = st; else S.stations.push(st);
  return st;
}
function customStationForm() {
  sheet(`<h3>Ajouter un flux</h3>
    <div class="field"><label>Nom</label><input name="name" placeholder="Ma radio"></div>
    <div class="field"><label>Adresse du flux (MP3, AAC, HLS, .m3u…)</label><input name="url" placeholder="https://…" inputmode="url"></div>
    <div class="field"><label>Logo (facultatif)</label><input name="favicon" placeholder="https://…/logo.png" inputmode="url"></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" data-sheet-act="save">Ajouter</button></div>`, async (act, card) => {
    if (act !== "save") return;
    const g = (n) => card.querySelector(`[name=${n}]`).value.trim();
    try { await ensureStation({ name: g("name"), url: g("url"), favicon: g("favicon") }, true); closeSheet(); toast("Radio ajoutée"); location.hash = "#/"; }
    catch (e) { toast(e.message); }
  });
}

// ---- podcasts
const POD = { tab: localStorage.getItem("podTab") || "subs", q: "" };
views.podcasts = async (v) => {
  const [pods, latest] = await Promise.all([api("podcasts"), api("episodes/latest?limit=40")]);
  if (!pods.length && POD.tab !== "discover") POD.tab = "discover";
  const genres = PODTOP.genres || [];
  v.innerHTML = `<div class="phead"><h1>Podcasts</h1><p class="muted">Vos abonnements, les nouveaux épisodes et les classements</p></div>` + filterBar({
    id: "podcasts", seg: [["subs", "Mes podcasts"], ["new", "Nouveautés"], ["discover", "Découvrir"]], segVal: POD.tab,
    search: POD.q, searchPh: "Chercher un podcast ou coller un flux RSS", live: true,
    groups: POD.tab === "discover" && genres.length ? [{ key: "genre", label: "Genre", value: PODTOP.genre, def: "", options: genres.map(([g, n]) => [g, n]) }] : [],
    set: (k, val) => { PODTOP.genre = val; }, onSeg: (k) => { POD.tab = k; localStorage.setItem("podTab", k); }, onQ: (q) => { POD.q = q; },
    reset: () => { PODTOP.genre = ""; POD.q = ""; }, refresh: route, refreshQ: () => podSearch(),
  }) + `<div id="pod-results"></div><div id="pod-body"></div>`;
  const body = $("#pod-body", v);
  if (POD.tab === "subs") body.innerHTML = pods.length ? `<div class="grid">${pods.map((p) => `<a class="st" href="#/podcast/${p.id}">${p.image ? `<div class="logo" style="background-image:url('${esc(p.image)}');width:100%;height:auto;aspect-ratio:1;border-radius:14px"></div>` : logo({ name: p.title })}
        <div><div class="name">${esc(p.title || p.feed_url)}</div><div class="show">${esc(p.author || "")}</div></div></a>`).join("")}</div>`
      : `<div class="empty"><b>Aucun abonnement</b>Cherchez un podcast ci-dessus ou piochez dans Découvrir.</div>`;
  else if (POD.tab === "new") body.innerHTML = latest.length ? `<div class="list">${latest.map(episodeRow).join("")}</div>` : `<div class="empty">Pas encore d'épisode : abonnez-vous à un podcast.</div>`;
  else { body.innerHTML = `<p class="muted small" style="margin:0 2px 10px">Classements Apple Podcasts France</p><div id="pod-top"></div>`; await podTop($("#pod-top", v)); }
  if (POD.q) podSearch();
};
async function podSearch() {
  const box = $("#pod-results"); if (!box) return;
  const q = POD.q.trim(); if (!q) { box.innerHTML = ""; return; }
  box.innerHTML = '<div class="spinner"></div>';
  if (/^https?:\/\//.test(q)) { try { const p = await api("podcasts", { method: "POST", body: { feed_url: q } }); POD.q = ""; location.hash = "#/podcast/" + p.id; } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; } return; }
  try {
    const res = await api("podcasts/search?q=" + encodeURIComponent(q));
    if (q !== POD.q.trim()) return;
    box.innerHTML = res.length ? `<div class="section-head"><h2>Résultats</h2><button class="link" data-podclear>Fermer</button></div><div class="list" style="margin-bottom:24px">${res.map((r, i) => `<div class="item"><div class="thumb" style="background-image:url('${esc(r.image)}')"></div>
      <div class="txt"><b>${esc(r.title)}</b><small>${esc([r.author, r.source, r.feed_url ? "" : "flux à retrouver"].filter(Boolean).join(" · "))}</small></div><div class="acts"><button data-podadd="${i}" aria-label="S'abonner">${ICON.plus}</button></div></div>`).join("")}</div>` : '<div class="empty">Aucun résultat.</div>';
    box.onclick = async (e) => {
      if (e.target.closest("[data-podclear]")) { POD.q = ""; box.innerHTML = ""; const i = $("[data-fq=podcasts]"); if (i) i.value = ""; return; }
      const b = e.target.closest("[data-podadd]"); if (!b) return;
      b.innerHTML = '<div class="spinner" style="margin:0;width:16px;height:16px"></div>';
      try { const p = await api("podcasts", { method: "POST", body: res[+b.dataset.podadd] }); POD.q = ""; location.hash = "#/podcast/" + p.id; } catch (err) { toast(err.message); b.innerHTML = ICON.plus; }
    };
  } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
function episodeRow(e) {
  const pr = e.progress;
  const pct = pr && pr.duration ? Math.min(100, (pr.position / pr.duration) * 100) : 0;
  const img = e.image || e.podcast_image;
  const local = e.dl === "done";
  const url = local ? `api/podcasts/${e.podcast_id}/audio?guid=${encodeURIComponent(e.guid)}` : e.audio_url;
  const dlState = local ? "téléchargé" : e.dl === "queued" ? "en attente" : e.dl === "downloading" ? "téléchargement…" : (e.dl || "").startsWith("error") ? "⚠ échec" : "";
  return `<div class="item"><button class="txt" style="text-align:left;display:flex;gap:12px;align-items:center;min-width:0;flex:1;background:none;border:0;color:inherit;padding:0" data-episode='${esc(JSON.stringify({ url, title: e.title, sub: e.podcast_title || "", art: img, key: `ep:${e.podcast_id}:${e.guid}`, position: pr ? pr.position : 0, duration: e.duration || (pr && pr.duration) }))}'>
    ${img ? `<div class="thumb" style="background-image:url('${esc(img)}')"></div>` : `<div class="thumb">${ICON.play}</div>`}
    <span style="min-width:0;display:block"><b style="display:block">${pr && pr.done ? "✓ " : ""}${esc(e.title)}</b><small class="muted">${esc([e.podcast_title, e.published && new Date(e.published * 1000).toLocaleDateString("fr-FR", { day: "numeric", month: "short" }), e.duration && human(e.duration), dlState].filter(Boolean).join(" · "))}</small>
    ${pct && !pr.done ? `<div class="pbar"><i style="width:${pct}%"></i></div>` : ""}</span></button>
    <div class="acts">${local ? `<button data-epdl-del='${esc(JSON.stringify([e.podcast_id, e.guid]))}' aria-label="Effacer le fichier téléchargé" class="on">${ICON.trash}</button>`
      : e.dl === "queued" || e.dl === "downloading" ? "" : `<button data-epdl='${esc(JSON.stringify([e.podcast_id, e.guid]))}' aria-label="Télécharger sur le serveur">${ICON.dl}</button>`}</div></div>`;
}
async function addToMyRadio(item, label) {
  let radios = await api("myradio");
  if (!radios.length) radios = [{ name: "Ma radio", skip_heard: true, items: [] }];
  const r = radios[0];
  if (!r.items.some((x) => JSON.stringify(x) === JSON.stringify(item))) r.items.push(item);
  await api("myradio", { method: "PUT", body: radios.map(({ queue, ...x }) => x) });
  toast(`${label} ajouté à « ${r.name} »`);
}
const PODTOP = { genre: "" };
async function podTop(box) {
  box.innerHTML = '<div class="spinner"></div>';
  let r;
  try { r = await api("podcasts/top?genre=" + PODTOP.genre); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  PODTOP.items = r.items;
  const first = !PODTOP.genres; PODTOP.genres = r.genres;
  if (first && r.genres.length) { route(); return; } // la barre de filtres connaît maintenant les genres
  box.innerHTML = `<div class="list pod-top">${r.items.map((x, i) => `<div class="item"><div class="thumb" style="background-image:url('${esc(x.image || "")}')"></div>
      <div class="txt"><b>${x.rank}. ${esc(x.title || "")}</b><small>${esc([x.author, x.genre].filter(Boolean).join(" · "))}</small></div>
      <div class="acts">${x.subscribed ? '<span class="muted" style="font-size:12px">abonné</span>' : `<button data-podtop="${i}" aria-label="S'abonner">${ICON.plus}</button>`}
      <button data-podtopradio="${i}" aria-label="Ajouter à Ma radio" title="Ajouter à Ma radio">📻</button></div></div>`).join("") || '<div class="empty">Classement vide.</div>'}</div>`;
  box.onclick = async (e) => {
    let b;
    if ((b = e.target.closest("[data-podgenre]"))) { PODTOP.genre = b.dataset.podgenre; return podTop(box); }
    if ((b = e.target.closest("[data-podtop], [data-podtopradio]"))) {
      const x = PODTOP.items[+(b.dataset.podtop ?? b.dataset.podtopradio)]; const html = b.innerHTML;
      b.innerHTML = '<div class="spinner" style="margin:0;width:16px;height:16px"></div>';
      try {
        const p = await api("podcasts", { method: "POST", body: { feed_url: x.feed_url, title: x.title, image: x.image, itunes_id: x.itunes_id } });
        if (b.dataset.podtopradio != null) { await addToMyRadio({ type: "podcast", podcast_id: p.id }, `« ${p.title} »`); b.innerHTML = html; }
        else location.hash = "#/podcast/" + p.id;
      } catch (err) { toast(err.message); b.innerHTML = html; }
    }
  };
}
views.podcast = async (v, id) => {
  const [pods, eps] = await Promise.all([api("podcasts"), api(`podcasts/${id}/episodes`)]);
  const p = pods.find((x) => String(x.id) === String(id)); if (!p) { location.hash = "#/podcasts"; return; }
  eps.forEach((e) => { e.podcast_title = p.title; e.podcast_image = p.image; });
  v.innerHTML = `<div class="hero">${p.image ? `<div class="logo" style="background-image:url('${esc(p.image)}')"></div>` : logo({ name: p.title })}
    <div style="min-width:0"><div class="k">Podcast</div><h3>${esc(p.title)}</h3><p>${esc(p.author || "")}</p>
    <div class="row" style="flex-wrap:wrap;gap:6px"><button class="btn ghost small" data-podrefresh="${p.id}">Actualiser</button><button class="btn ghost small" data-podradio="${p.id}">📻 Ajouter à Ma radio</button><button class="btn ghost small" data-poddel="${p.id}">Se désabonner</button></div>
    <div class="row" style="margin-top:8px;gap:8px;align-items:center"><span class="muted" style="font-size:13px">Garder téléchargés sur le serveur :</span><select data-podauto="${p.id}">${[0, 1, 3, 5, 10, 20].map((n) => `<option value="${n}" ${+(p.auto_dl || 0) === n ? "selected" : ""}>${n ? `les ${n} derniers` : "aucun (écoute en ligne)"}</option>`).join("")}</select></div></div></div>
    ${p.description ? `<p class="muted" style="margin:-8px 2px 20px;font-size:14px">${esc(p.description)}</p>` : ""}
    <div class="list">${eps.map(episodeRow).join("") || '<div class="empty">Aucun épisode.</div>'}</div>`;
  const sel = $("[data-podauto]", v);
  if (sel) sel.addEventListener("change", async () => { await api(`podcasts/${p.id}`, { method: "PATCH", body: { auto_dl: +sel.value } }); toast(+sel.value ? `Les ${sel.value} derniers épisodes seront gardés sur le serveur` : "Téléchargement automatique arrêté"); setTimeout(route, 2000); });
};

// ---- recherche globale : radios, émissions des grilles, enregistrements, podcasts, épisodes
const SR = { q: "", res: null };
views.search = async (v) => {
  v.innerHTML = `<div class="phead"><h1>Rechercher</h1><p class="muted">Radios, émissions des grilles (veille et 8 jours à venir), enregistrements, podcasts et épisodes</p></div>
    <div class="fbar"><div class="frow"><label class="fsearch">${ICON.search}<input type="search" id="sr-q" placeholder="Une radio, une émission, un animateur, un podcast…" value="${esc(SR.q)}" enterkeyhint="search"></label></div></div>
    <div id="sr-res"></div>`;
  const input = $("#sr-q", v); let t;
  input.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { SR.q = input.value.trim(); runSearch(); }, 300); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") input.blur(); });
  if (!SCROLL[routeKey]) setTimeout(() => input.focus(), 60);
  runSearch();
};
async function runSearch() {
  const box = $("#sr-res"); if (!box) return;
  const q = SR.q;
  if (q.length < 2) { box.innerHTML = `<div class="empty"><b>Tout Onderra en un seul endroit</b>Tapez au moins deux lettres : le nom d'une radio, d'une émission, d'un animateur, d'un podcast…</div>`; return; }
  box.innerHTML = '<div class="spinner"></div>';
  let r; try { r = await api("search?q=" + encodeURIComponent(q)); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (q !== SR.q) return;
  r.stations.forEach((st) => { if (!S.stations.some((x) => x.id === st.id)) S.stations.push(st); });
  const sec = (title, n, html) => n ? `<section class="section"><div class="section-head"><h2>${title}</h2><span class="muted small">${n}</span></div>${html}</section>` : "";
  const html = sec("Radios", r.stations.length, `<div class="list">${r.stations.map((st) => `<div class="item" role="button" tabindex="0" data-play="${esc(st.id)}">${logo(st, "thumb")}
      <div class="txt"><b>${esc(st.name)}</b><small>${st.favorite ? "Dans vos radios" : "Liste générale"}${st.on_air ? " · " + esc(st.on_air.title) : ""}</small></div><div class="side">${ICON.play}</div></div>`).join("")}</div>`)
    + sec("Émissions", r.shows.length, `<div class="list">${r.shows.map((g) => progBtn(g, S.stations.find((x) => x.id === g.station_id) || { id: g.station_id, name: g.station_name, art: g.station_art }, { withStation: true, withDay: true })).join("")}</div>`)
    + sec("Enregistrements", r.recordings.length, `<div class="list">${r.recordings.map((x) => `<div class="item"><button class="txt" style="text-align:left" ${x.status === "done" ? `data-recplay='${esc(JSON.stringify(recItem(x)))}'` : ""}>
      <b>${esc(x.title)}</b><small>${esc(x.station_name || "")} · ${dayLabel(x.start)} ${hm(x.start)}${x.status !== "done" ? " · programmé" : ""}</small></button></div>`).join("")}</div>`)
    + sec("Podcasts", r.podcasts.length, `<div class="list">${r.podcasts.map((p) => `<a class="item" href="#/podcast/${p.id}"><div class="thumb" style="background-image:url('${esc(p.image || "")}')"></div><div class="txt"><b>${esc(p.title)}</b><small>${esc(p.author || "")}</small></div></a>`).join("")}</div>`)
    + sec("Épisodes", r.episodes.length, `<div class="list">${r.episodes.map(episodeRow).join("")}</div>`);
  box.innerHTML = html || `<div class="empty"><b>Rien trouvé</b>Essayez un autre mot. Pour une nouvelle radio, passez par Explorer ; pour un nouveau podcast, par Podcasts.</div>`;
}

// ---- mes émissions (enregistrements + émissions préférées)
let libTab = localStorage.getItem("libTab") || "done";
const LIB = { q: "", station: "", order: "recent", state: "all", group: localStorage.getItem("libGroup") || "show", open: new Set() };
// une ligne d'épisode : toucher = écouter, ⋯ = télécharger, coupe-pub, supprimer
function recRow(r, withTitle) {
  const pr = r.progress, pct = pr && pr.duration ? Math.min(100, (pr.position / pr.duration) * 100) : 0;
  const dur = human(r.end - r.start - (r.ads_summary ? r.ads_summary.seconds : 0));
  const ads = r.ads_summary && r.ads_summary.count ? `✂ ${r.ads_summary.count}` : r.ads_state === "en cours" ? "✂ …" : "";
  const st = r.status === "failed" ? "⚠ " + (r.error || "échec") : r.error ? "⚠ " + r.error : "";
  const when = `${dayLabel(r.start)} ${hm(r.start)}`;
  return `<div class="item rrow ${pr && pr.done ? "heard" : !pr && r.status === "done" ? "fresh" : ""}"><button class="txt" style="text-align:left" ${r.status === "done" ? `data-recplay='${esc(JSON.stringify(recItem(r)))}'` : `data-recmenu="${r.id}"`}>
    <b>${withTitle ? esc(r.title) : esc(when.charAt(0).toUpperCase() + when.slice(1))}</b>
    <small>${withTitle ? `${esc(r.station_name || "")} · ${hm(r.start)} · ` : ""}${dur}${ads ? " · " + ads : ""}${pr && pr.done ? " · écouté" : pct ? ` · reste ${human(pr.duration - pr.position)}` : ""}${st ? ` · <span class="warn">${esc(st)}</span>` : ""}</small>
    ${pct && !(pr && pr.done) ? `<div class="pbar"><i style="width:${pct}%"></i></div>` : ""}</button>
    <div class="acts">${r.status === "failed" ? `<button class="btn ghost small" data-recretry="${r.id}">Réessayer</button>` : ""}<button data-recmenu="${r.id}" aria-label="Plus d'actions">⋯</button></div></div>`;
}
function recByShow(list) {
  const groups = new Map();
  for (const r of list) { const k = `${r.station_id}|${(r.title || "").trim().toLowerCase()}`; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(r); }
  return `<div class="rgroups">${[...groups.entries()].map(([k, rs]) => {
    const r0 = rs[0], st = S.stations.find((s) => s.id === r0.station_id) || { name: r0.station_name, art: r0.logo || r0.favicon };
    const fresh = rs.filter((r) => r.status === "done" && !r.progress).length, open = LIB.open.has(k) || LIB.q;
    const total = rs.reduce((a, r) => a + (r.end - r.start), 0);
    return `<section class="rgroup ${open ? "open" : ""}"><button class="rg-head" data-rgroup="${esc(k)}">${logo(st, "thumb fit")}
      <span class="rg-t"><b>${esc(r0.title)}</b><small>${esc(r0.station_name || "")} · ${rs.length > 1 ? `${rs.length} ép. · ` : ""}${dayLabel(r0.start)}${rs.length > 1 ? "" : " · " + human(total)}</small></span>
      ${fresh ? `<span class="rg-new" title="Pas encore écoutés">${fresh}</span>` : ""}<span class="rg-chev">›</span></button>
      ${open ? `<div class="list">${rs.map((r) => recRow(r, false)).join("")}</div>` : ""}</section>`;
  }).join("")}</div>`;
}
function recByDate(list) {
  const days = new Map();
  for (const r of list) { const d = dayLabel(r.start); if (!days.has(d)) days.set(d, []); days.get(d).push(r); }
  return [...days.entries()].map(([d, rs]) => `<h3 class="rday">${esc(d.charAt(0).toUpperCase() + d.slice(1))}</h3><div class="list">${rs.map((r) => recRow(r, true)).join("")}</div>`).join("");
}
function recMenuSheet(id) {
  const r = S.recs && S.recs[id]; if (!r) return;
  sheet(`<h3>${esc(r.title)}</h3><p class="muted" style="margin-top:-6px">${esc(r.station_name || "")} · ${dayLabel(r.start)} ${hm(r.start)}–${hm(r.end)}${r.size ? " · " + bytes(r.size) : ""}${r.via ? " · " + viaBadges(r.via) : ""}</p>
    ${r.error || r.status === "failed" ? `<p style="color:var(--accent2);font-size:14px">⚠ ${esc(r.error || "échec")}</p>` : ""}
    <div class="mrows">${r.status === "done" ? `<button class="mrow" data-sheet-act="play"><b>▶ Écouter</b><small>${r.progress && !r.progress.done ? "reprendre là où vous en étiez" : "depuis le début"}</small></button>
      <a class="mrow" href="api/recordings/${r.id}/audio" download><b>⤓ Télécharger</b><small>fichier audio${r.size ? ", " + bytes(r.size) : ""}</small></a>
      <button class="mrow" data-sheet-act="ads"><b>✂ Coupe-pub</b><small>${r.ads_summary && r.ads_summary.count ? `${r.ads_summary.count} coupure(s), ${human(r.ads_summary.seconds)} retirées` : r.ads_state === "en cours" ? "analyse en cours" : "voir ou relancer l'analyse"}</small></button>` : ""}
      ${r.status === "failed" ? `<button class="mrow" data-sheet-act="retry"><b>↻ Réessayer</b><small>reprendre ce qui reste dans le tampon</small></button>` : ""}
      <button class="mrow danger" data-sheet-act="del"><b>🗑 Supprimer</b><small>touchez deux fois pour confirmer</small></button></div>`, async (act, el) => {
    if (act === "play") { closeSheet(); P.playFile({ kind: "rec", ...recItem(r) }); openPlayer(); return; }
    if (act === "ads") { closeSheet(); adsSheet(r.id); return; }
    if (act === "retry") { closeSheet(); try { const x = await api(`recordings/${r.id}/retry`, { method: "POST" }); toast(x.status === "done" ? "Enregistrement récupéré" : `Toujours impossible : ${x.error || "échec"}`); } catch (e) { toast(e.message); } route(); return; }
    if (act === "del") { const btn = $('[data-sheet-act="del"]'); if (!confirmDelete(btn)) return; await api("recordings/" + r.id, { method: "DELETE" }); closeSheet(); toast("Enregistrement supprimé"); route(); }
  });
}
views.library = async (v) => {
  const [recs, shows, stations, storage] = await Promise.all([api("recordings"), api("shows"), api("stations?all=true"), api("storage").catch(() => null)]);
  S.stations = stations.filter((s) => s.favorite);
  const done = recs.filter((r) => r.status === "done" || r.status === "failed");
  const upcoming = recs.filter((r) => ["scheduled", "recording", "exporting"].includes(r.status)).sort((a, b) => a.start - b.start);
  const feed = `${location.origin}${location.pathname.replace(/\/$/, "")}/feed/${S.feedToken}/recordings.xml`.replace(/([^:])\/\//g, "$1/");
  const tabs = [["done", "Enregistrées"], ["upcoming", `À venir${upcoming.length ? " · " + upcoming.length : ""}`], ["shows", "À chaque fois"], ["myradio", "Ma radio"]];
  const pool = libTab === "done" ? done : libTab === "upcoming" ? upcoming : libTab === "shows" ? shows : [];
  const stOpts = [...new Map(pool.map((x) => [x.station_id, x.station_name || x.station_id])).entries()].sort((a, b) => String(a[1]).localeCompare(String(b[1]), "fr"));
  if (LIB.station && !stOpts.some(([id]) => id === LIB.station)) LIB.station = "";
  const head = `<div class="phead"><h1>Mes émissions</h1><p class="muted">Vos enregistrements, ceux à venir et les émissions gardées à chaque diffusion</p></div>` + filterBar({
    id: "library", seg: tabs, segVal: libTab,
    search: libTab === "myradio" ? null : LIB.q, searchPh: "Un titre, une radio…",
    groups: libTab === "myradio" ? [] : [
      ...(stOpts.length > 1 || LIB.station ? [{ key: "station", label: "Radio", value: LIB.station, def: "", options: [["", "Toutes"], ...stOpts.map(([id, n]) => { const st = S.stations.find((s) => s.id === id); return [id, n, st ? `${logo(st, "cl")}${esc(n)}` : null]; })] }] : []),
      ...(libTab === "done" ? [{ key: "state", label: "État", value: LIB.state, def: "all", options: [["all", "Tous"], ["new", "Pas encore écoutés"], ["started", "Commencés"], ["failed", "Ratés ou incomplets"]] },
        { key: "group", label: "Affichage", value: LIB.group, def: "show", options: [["show", "Par émission"], ["date", "Par jour"]] },
        { key: "order", label: "Ordre", value: LIB.order, def: "recent", options: [["recent", "Plus récents d'abord"], ["old", "Plus anciens d'abord"], ["long", "Plus longs d'abord"]] }] : []),
    ],
    set: (k, val) => { LIB[k] = val; }, onSeg: (k) => { libTab = k; localStorage.setItem("libTab", k); }, onQ: (q) => { LIB.q = q; },
    reset: () => { Object.assign(LIB, { q: "", station: "", order: "recent", state: "all" }); }, refresh: () => { localStorage.setItem("libGroup", LIB.group); route(); },
  });
  const nq = (x) => (x || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const keep = (x) => (!LIB.station || x.station_id === LIB.station) && (!LIB.q || nq(`${x.title} ${x.station_name || ""}`).includes(nq(LIB.q)));
  let body = "";
  if (libTab === "myradio") {
    v.innerHTML = `${head}<div id="myradio"><div class="spinner"></div></div>`;
    return myRadioView($("#myradio", v), { recs: done.filter((r) => r.status === "done"), shows, stations: S.stations });
  }
  if (libTab === "done") {
    let list = done.filter(keep).filter((r) => LIB.state === "all" ? true : LIB.state === "failed" ? r.status === "failed" || r.error
      : LIB.state === "new" ? r.status === "done" && !r.progress : r.status === "done" && r.progress && !r.progress.done);
    if (LIB.order === "old") list = list.reverse(); else if (LIB.order === "long") list.sort((a, b) => (b.end - b.start) - (a.end - a.start));
    const filtered = list.length !== done.length;
    S.recs = Object.fromEntries(done.map((r) => [r.id, r]));
    body = list.length ? `${filtered ? `<p class="count muted">${list.length} sur ${done.length}</p>` : ""}${LIB.group === "date" ? recByDate(list) : recByShow(list)}`
      : done.length ? `<div class="empty"><b>Rien ne correspond</b>Changez les filtres.</div>` : `<div class="empty"><b>Rien d'enregistré pour l'instant</b>Dans les grilles, touchez une émission pour l'enregistrer, ou dans le lecteur, gardez les 30 dernières minutes.</div>`;
  } else if (libTab === "upcoming") {
    const list = upcoming.filter(keep);
    body = list.length ? `<div class="list">${list.map((r) => `<div class="item"><div class="thumb">${r.status === "recording" ? '<span style="color:var(--live)">●</span>' : ICON.rec}</div>
      <div class="txt"><b>${esc(r.title)}</b><small>${esc(r.station_name || "")} · ${dayLabel(r.start)} ${hm(r.start)}–${hm(r.end)}${r.status === "recording" ? " · en cours" : r.status === "exporting" ? " · finalisation" : ""}${r.via ? " · " + viaBadges(r.via) : ""}</small>
        ${r.warning || (r.status === "recording" && r.error) ? `<small style="color:var(--accent2)">⚠ ${esc(r.warning ? "source en panne : " + r.warning : r.error)}</small>` : ""}</div>
      <div class="acts"><button data-recdel="${r.id}" aria-label="Annuler">${ICON.trash}</button></div></div>`).join("")}</div>` : `<div class="empty">Aucun enregistrement programmé.</div>`;
  } else {
    const list = shows.filter(keep);
    body = `${list.length ? `<div class="list">${list.map((s) => `<div class="item"><div class="txt"><b>${esc(s.title)}</b>
      <small>${esc(s.station_name)} · ${s.days.split("").map((d) => DAYS[+d]).join(" ")} · ${s.start} · ${human(s.duration * 60)}</small></div>
      <div class="acts"><button data-showtoggle="${s.id}" data-field="favorite" class="${s.favorite ? "on" : ""}" aria-label="Préchargement">${s.favorite ? ICON.starFill : ICON.star}</button>
      <button data-showtoggle="${s.id}" data-field="record" class="${s.record ? "on" : ""}" aria-label="Enregistrement automatique">${ICON.rec}</button>
      <button data-showedit='${esc(JSON.stringify(s))}' aria-label="Modifier">${ICON.edit}</button></div></div>`).join("")}</div>` : `<div class="empty">Vos émissions préférées sont préchargées et peuvent s'enregistrer seules chaque semaine.</div>`}
      <div class="row" style="margin-top:14px"><button class="btn ghost" data-newshow="">${ICON.plus} Ajouter une émission</button></div>`;
  }
  v.innerHTML = `${head}
    ${body}
    <section class="section" style="margin-top:28px"><div class="section-head"><h2>Dans votre app de podcasts</h2></div>
      <p class="muted" style="margin:0 2px 12px;font-size:14px">Vos enregistrements forment un podcast privé : abonnez-vous une fois dans Apple Podcasts, ils se téléchargent tout seuls sur le Wi-Fi de la maison.</p>
      <div class="code">${esc(feed)}</div>
      <div class="row" style="margin-top:10px"><a class="btn small" href="${esc(feed.replace(/^https?:/, "podcast:"))}">Ouvrir dans Podcasts</a><button class="btn ghost small" data-copy="${esc(feed)}">Copier le lien</button></div></section>
    ${storage ? `<p class="muted" style="font-size:13px">Espace utilisé : enregistrements ${bytes(storage.recordings)}, podcasts téléchargés ${bytes(storage.podcasts || 0)}, tampon ${bytes(storage.buffer)}, libre ${bytes(storage.free)}.</p>` : ""}`;
};

// ---- Ma radio
const MR = { radios: [], ctx: null };
const fmtDur = (sec) => sec ? human(sec) : "";
async function myRadioView(box, ctx) {
  MR.ctx = ctx; MR.box = box;
  try { MR.radios = await api("myradio"); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (!MR.radios.length) MR.radios = [{ id: "", name: "Ma radio", skip_heard: true, items: [], queue: [] }];
  const label = (it) => {
    if (it.type === "rec") { const r = ctx.recs.find((x) => x.id === it.id); return ["Enregistrement", r ? r.title : `n° ${it.id} (effacé)`]; }
    if (it.type === "show") { const s = ctx.shows.find((x) => x.id === it.show_id); return ["Dernière émission", s ? `${s.title} · ${s.station_name || ""}` : "émission retirée"]; }
    if (it.type === "podcast") { const p = (MR.pods || []).find((x) => x.id === it.podcast_id); return ["Dernier épisode", p ? p.title : `podcast n° ${it.podcast_id}`]; }
    if (it.type === "episode") return ["Épisode", it.guid];
    if (it.type === "live") { const st = ctx.stations.find((x) => x.id === it.station_id); return ["Direct", `${st ? st.name : it.station_id} · ${it.minutes} min`]; }
    return ["?", ""];
  };
  if (!MR.pods) MR.pods = await api("podcasts").catch(() => []);
  const base = (S.settings.base_url || location.origin + location.pathname.replace(/\/$/, "")).replace(/\/$/, "");
  box.innerHTML = MR.radios.map((r, ri) => {
    const total = r.queue.reduce((a, e) => a + (e.duration || 0), 0);
    return `<section class="section mr"><div class="section-head"><h2>${esc(r.name)}</h2>
      <div class="row" style="gap:6px"><button class="btn small" data-mrplay="${ri}" ${r.queue.length ? "" : "disabled"}>${ICON.play.replace("<svg", '<svg style="fill:currentColor;stroke:none;width:15px;height:15px"')} Écouter</button>
      <button class="btn ghost small" data-mrname="${ri}">Renommer</button></div></div>
      <p class="muted" style="font-size:13px;margin:-4px 2px 10px">${r.queue.length} élément(s) prêt(s) à jouer${total ? " · " + fmtDur(total) : ""}. Joués à la suite, dans cet ordre, quelle que soit l'heure de diffusion d'origine.</p>
      <div class="list">${r.items.map((it, i) => { const [k, t] = label(it); return `<div class="item"><div class="thumb" style="font-size:10px;text-align:center">${esc(k)}</div><div class="txt"><b>${esc(t)}</b></div>
        <div class="acts"><button data-mrmove="${ri}:${i}:-1" aria-label="Monter" ${i ? "" : "disabled"}>↑</button><button data-mrmove="${ri}:${i}:1" aria-label="Descendre" ${i < r.items.length - 1 ? "" : "disabled"}>↓</button><button data-mrdel="${ri}:${i}" aria-label="Retirer">${ICON.trash}</button></div></div>`; }).join("") || '<div class="empty">Programme vide : ajoutez des émissions, des podcasts ou un direct.</div>'}</div>
      <div class="row" style="gap:8px;flex-wrap:wrap;margin-top:10px"><button class="btn ghost small" data-mradd="${ri}">${ICON.plus} Ajouter</button><button class="btn ghost small" data-mrauto="${ri}">Remplir automatiquement</button>
        <label class="muted" style="font-size:13px;display:flex;gap:6px;align-items:center;flex-basis:100%"><input type="checkbox" data-mrskip="${ri}" ${r.skip_heard ? "checked" : ""}> sauter ce qui est déjà écouté</label>
        ${r.id ? `<button class="btn ghost small" data-mrdelradio="${ri}">Supprimer cette radio</button>` : ""}</div>
      ${r.id ? `<p class="muted" style="font-size:12px;margin-top:10px">Flux continu pour Music Assistant, VLC ou les enceintes (aussi dans /stations.m3u) :</p><div class="code">${esc(base)}/api/myradio/${esc(r.id)}/stream.mp3</div>` : ""}
    </section>`;
  }).join("") + `<div class="row" style="margin-top:6px"><button class="btn ghost" data-mrnew>${ICON.plus} Nouvelle radio</button></div>`;
  box.onclick = myRadioClick;
}
async function mrSave() {
  try { MR.radios = await api("myradio", { method: "PUT", body: MR.radios.map(({ queue, ...r }) => r) }); } catch (e) { toast(e.message); }
  myRadioView(MR.box, MR.ctx);
}
async function myRadioClick(e) {
  const t = e.target; let b;
  if ((b = t.closest("[data-mrplay]"))) { const r = MR.radios[+b.dataset.mrplay]; const fresh = (await api("myradio")).find((x) => x.id === r.id) || r; return P.playQueue(fresh.queue, 0, r.name).then(() => openPlayer()); }
  if ((b = t.closest("[data-mrmove]"))) { const [ri, i, d] = b.dataset.mrmove.split(":").map(Number); const it = MR.radios[ri].items; [it[i], it[i + d]] = [it[i + d], it[i]]; return mrSave(); }
  if ((b = t.closest("[data-mrdel]"))) { const [ri, i] = b.dataset.mrdel.split(":").map(Number); MR.radios[ri].items.splice(i, 1); return mrSave(); }
  if ((b = t.closest("[data-mrskip]"))) { MR.radios[+b.dataset.mrskip].skip_heard = b.checked; return mrSave(); }
  if ((b = t.closest("[data-mrnew]"))) { const n = prompt("Nom de la nouvelle radio", "Ma radio du matin"); if (!n) return; MR.radios.push({ name: n, skip_heard: true, items: [] }); return mrSave(); }
  if ((b = t.closest("[data-mrname]"))) { const r = MR.radios[+b.dataset.mrname]; const n = prompt("Nom de la radio", r.name); if (!n) return; r.name = n; return mrSave(); }
  if ((b = t.closest("[data-mrdelradio]"))) { const r = MR.radios[+b.dataset.mrdelradio]; if (!confirm(`Supprimer « ${r.name} » ? (les émissions et podcasts ne sont pas effacés)`)) return; MR.radios.splice(+b.dataset.mrdelradio, 1); return mrSave(); }
  if ((b = t.closest("[data-mrauto]"))) {
    const r = MR.radios[+b.dataset.mrauto];
    const have = new Set(r.items.map((x) => JSON.stringify(x)));
    const add = [...MR.ctx.shows.filter((s) => s.record).map((s) => ({ type: "show", show_id: s.id })), ...(MR.pods || []).map((p) => ({ type: "podcast", podcast_id: p.id }))]
      .filter((x) => !have.has(JSON.stringify(x)));
    if (!add.length) return toast("Rien de plus à ajouter : enregistrez des émissions ou abonnez-vous à des podcasts");
    r.items.push(...add); toast(`${add.length} élément(s) ajouté(s)`); return mrSave();
  }
  if ((b = t.closest("[data-mradd]"))) return mrAddSheet(MR.radios[+b.dataset.mradd]);
}
function mrAddSheet(r) {
  const c = MR.ctx;
  const opt = (arr) => arr.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
  sheet(`<h3>Ajouter à « ${esc(r.name)} »</h3>
    <div class="field"><label>Type</label><select name="type">
      <option value="show">La dernière émission enregistrée de…</option><option value="podcast">Le dernier épisode du podcast…</option>
      <option value="rec">Un enregistrement précis</option><option value="live">Le direct d'une radio</option></select></div>
    <div class="field" data-for="show"><select name="show">${opt(c.shows.map((s) => [s.id, `${s.title} · ${s.station_name || ""}`]))}</select>${c.shows.length ? "" : '<div class="hint">Aucune émission préférée : touchez une émission dans une grille pour l\'enregistrer chaque semaine.</div>'}</div>
    <div class="field hidden" data-for="podcast"><select name="podcast">${opt((MR.pods || []).map((p) => [p.id, p.title]))}</select>${(MR.pods || []).length ? "" : '<div class="hint">Aucun podcast suivi (onglet Podcasts).</div>'}</div>
    <div class="field hidden" data-for="rec"><select name="rec">${opt(c.recs.map((x) => [x.id, `${x.title} · ${x.station_name || ""} · ${dayLabel(x.start)}`]))}</select></div>
    <div class="row hidden" data-for="live"><div class="field" style="flex:2"><select name="station">${opt(c.stations.map((x) => [x.id, x.name]))}</select></div>
      <div class="field" style="flex:1"><select name="minutes">${opt([[10, "10 min"], [15, "15 min"], [30, "30 min"], [60, "1 h"], [120, "2 h"]])}</select></div></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" data-sheet-act="add">Ajouter</button></div>`, async (act, card) => {
    if (act !== "add") return;
    const g = (n) => card.querySelector(`[name=${n}]`).value, type = g("type");
    const it = type === "show" ? { type, show_id: +g("show") } : type === "podcast" ? { type, podcast_id: +g("podcast") }
      : type === "rec" ? { type, id: +g("rec") } : { type, station_id: g("station"), minutes: +g("minutes") };
    if (Object.values(it).some((x) => x === 0 || Number.isNaN(x) || x === "")) return toast("Rien à choisir pour ce type");
    r.items.push(it); closeSheet(); mrSave();
  }, (card) => {
    card.querySelector("[name=type]").onchange = (e) => card.querySelectorAll("[data-for]").forEach((d) => d.classList.toggle("hidden", d.dataset.for !== e.target.value));
  });
}

// ---- Écouter sur… (Home Assistant / Music Assistant)
async function openCast() {
  const c = P.cur;
  if (!c) return toast("Rien en lecture");
  if (!S.settings.ha_url || !S.settings.ha_token) {
    try { S.settings = (await api("state")).settings; } catch (_) {}
  }
  if (!S.settings.ha_url || !S.settings.ha_token) {
    toast("Renseignez Home Assistant dans les réglages"); return openSettings();
  }
  sheet(`<h3>Écouter sur…</h3><div class="list cast-list"><div class="spinner"></div></div>`, null);
  let players;
  try { players = await api("cast/players"); }
  catch (e) { $(".cast-list").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  const body = { kind: c.kind === "live" ? "live" : c.kind === "rec" ? "rec" : "url" };
  if (body.kind === "live") { body.station_id = c.id; const off = P.liveOffset(); if (off > 20) body.at = P.wall(); }
  else if (body.kind === "rec") body.rec_id = +String(c.key || "").split(":")[1];
  else body.url = c.url;
  const list = players.filter((p) => p.state !== "unavailable");
  $(".cast-list").innerHTML = list.length ? list.map((p) => `<label class="item cast-item" style="width:100%;text-align:left;cursor:pointer">
      <div class="thumb">${p.music_assistant ? "♫" : "🔈"}</div><div style="min-width:0;flex:1"><b>${esc(p.name)}</b>
      <small class="muted" style="display:block">${p.music_assistant ? "Music Assistant" : "Home Assistant"}${p.playing ? " · ♪ " + esc(p.playing) : p.state === "playing" ? " · en lecture" : ""}</small></div>
      <input type="checkbox" data-cast="${esc(p.entity_id)}" style="width:22px;height:22px"></label>`).join("")
      + `<p class="muted small" style="margin:10px 4px 0">Cochez une ou plusieurs enceintes. Celles de Music Assistant jouent ensemble, parfaitement calées.</p>
      <div class="row" style="margin-top:10px"><button class="btn" data-castgo disabled>Écouter</button></div>`
    : '<div class="empty">Aucune enceinte disponible dans Home Assistant.</div>';
  const box = $(".cast-list");
  const checked = () => [...box.querySelectorAll("[data-cast]:checked")].map((x) => x.dataset.cast);
  box.addEventListener("change", () => { const n = checked().length; const g = box.querySelector("[data-castgo]"); g.disabled = !n; g.textContent = n > 1 ? `Écouter sur ${n} enceintes` : "Écouter"; });
  box.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-castgo]"); if (!b) return;
    const ids = checked();
    b.disabled = true; b.textContent = "…";
    try {
      const r = await api("cast", { method: "POST", body: { ...body, entity_ids: ids } });
      audio().pause(); closeSheet(); toast(`En lecture sur ${r.player}${ids.length > 1 ? (r.synced ? " (calées ensemble)" : " (chacune de son côté)") : ""}`);
    } catch (err) { toast(err.message); b.disabled = false; b.textContent = "Écouter"; }
  });
}

// ---- réglages
async function openSettings(skinsOnly = false) {
  const st = await api("state"); S.settings = st.settings; S.feedToken = st.feed_token;
  const s = S.settings;
  const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const skins = `<div class="skins">${SKINS.map((k) => `<button class="skin ${skin() === k.id ? "on" : ""}" data-skin="${k.id}"><div class="sw" style="background:${k.sw}"></div>${k.name}</button>`).join("")}</div>`;
  if (skinsOnly) {
    sheet(`<h3>Skin du lecteur</h3>${skins}`, null, (card) => card.addEventListener("click", (e) => {
      const b = e.target.closest("[data-skin]"); if (!b) return; setSkin(b.dataset.skin); $$(".skin", card).forEach((x) => x.classList.toggle("on", x === b));
    }));
    return;
  }
  const opt = (vals, cur, fmt = (x) => x) => vals.map((x) => `<option value="${x}" ${+cur === x ? "selected" : ""}>${fmt(x)}</option>`).join("");
  const lan = location.origin + location.pathname.replace(/\/$/, "");
  sheet(`<h3>Réglages</h3>
    <div class="field"><label>Skin</label>${skins}</div>
    <div class="field"><label>Apparence</label><div class="seg" data-themeseg>${[["auto", "Comme l'appareil"], ["time", "Clair le jour"], ["dark", "Sombre"], ["light", "Clair"]].map(([k, l]) => `<button type="button" class="${themeMode() === k ? "on" : ""}" data-theme="${k}">${l}</button>`).join("")}</div>
      <div class="hint">« Clair le jour » : clair de 7 h à 19 h, sombre le soir. Le skin Papier reste toujours clair.</div></div>
    ${standalone ? "" : `<div class="field"><label>Installer l'app</label>${S.installEvt ? `<button class="btn" data-sheet-act="install">Installer Onderra</button>` :
      `<div class="hint" style="font-size:14px">${isIOS ? "Dans Safari : bouton Partager, puis « Sur l'écran d'accueil »." : "Menu du navigateur, puis « Installer l'application » ou « Ajouter à l'écran d'accueil »."}</div>`}</div>`}
    <div class="row"><div class="field" style="flex:1"><label>Tampon des favoris</label><select name="buffer_hours">${opt([1, 2, 3, 4, 6, 8, 12, 24], s.buffer_hours, (x) => x + " h")}</select></div>
      <div class="field" style="flex:1"><label>Autres stations</label><select name="demand_minutes">${opt([15, 30, 60, 120], s.demand_minutes, (x) => human(x * 60))}</select></div></div>
    <div class="row"><div class="field" style="flex:1"><label>Qualité du tampon</label><select name="buffer_kbps">${opt([64, 96, 128, 160], s.buffer_kbps, (x) => x + " kbit/s")}</select></div>
      <div class="field" style="flex:1"><label>Qualité des enregistrements</label><select name="record_kbps">${opt([48, 64, 96, 128], s.record_kbps, (x) => `${x} kbit/s (${Math.round(x * 0.45)} Mo/h)`)}</select></div></div>
    <div class="row"><div class="field" style="flex:1"><label>Préchargement</label><select name="preroll_minutes">${opt([2, 5, 10, 15, 30], s.preroll_minutes, (x) => x + " min avant")}</select></div>
      <div class="field" style="flex:1"><label>Garder une radio quittée (zapping)</label><select name="linger_minutes">${opt([5, 10, 20, 60, 180], s.linger_minutes, (x) => human(x * 60))}</select></div></div>
    <label class="switch"><span><b>Tampon sur le disque</b><br><small class="muted">Le retour en arrière et les émissions en cours restent disponibles après un redémarrage ou une mise à jour d'Onderra. Prend effet au prochain redémarrage.</small></span><input type="checkbox" name="buffer_disk" ${s.buffer_disk !== false ? "checked" : ""}></label>
    <label class="switch"><span><b>Coupe-pub dans les enregistrements</b><br><small class="muted">À la fin de chaque enregistrement, les pages de pub repérées (marqueurs des régies, jingles appris) sont retirées. L'original est gardé 7 jours ; Mes émissions › ✂ pour remettre une coupure.</small></span><input type="checkbox" name="ad_cut" ${s.ad_cut !== false ? "checked" : ""}></label>
    <label class="switch"><span><b>Sport en direct par l'antenne</b><br><small class="muted">Pendant un match (repéré dans la grille), l'écoute passe en DAB+ ou FM quand la radio y est captée : quelques secondes de retard au lieu de 20 à 60 s. Les enregistrements restent sur internet.</small></span><input type="checkbox" name="sport_on_air" ${s.sport_on_air !== false ? "checked" : ""}></label>
    <div class="field"><label>Plex : vos radios en chaînes (à ajouter dans Dispatcharr)</label>
      <div class="code">${esc(lan)}/plex/playlist.m3u</div><div class="code" style="margin-top:6px">${esc(lan)}/plex/guide.xml</div>
      <div class="hint">Vos favoris et vos « Ma radio », numérotés à partir de 201, avec le logo, l'émission et le titre à l'écran.</div></div>
    <label class="switch"><span><b>Enregistrements et podcasts pour Plex</b><br><small class="muted">Copie rangée par radio et par émission dans data/plex, à ajouter dans Plex comme bibliothèque Musique. Podcasts : épisodes téléchargés. Mise à jour toutes les 10 min.</small></span><input type="checkbox" name="plex_library" ${s.plex_library ? "checked" : ""}></label>
    <div class="field"><label>Clé API Radio France (grilles d'Inter, Culture, FIP…)</label><input name="radiofrance_token" type="password" placeholder="${s.radiofrance_token ? "Clé enregistrée — coller pour remplacer" : "Coller la clé"}" autocomplete="off">
      <div class="hint">Gratuite sur <a href="https://developers.radiofrance.fr" target="_blank" rel="noopener" style="color:var(--accent)">developers.radiofrance.fr</a>.</div></div>
    <div class="field"><label>Podcast Index (facultatif : bibliothèque de podcasts en plus d'Apple et fyyd)</label>
      <div class="row"><input name="podcastindex_key" value="${esc(s.podcastindex_key || "")}" placeholder="API Key" autocomplete="off" style="flex:1"><input name="podcastindex_secret" type="password" placeholder="${s.podcastindex_secret ? "Secret enregistré" : "API Secret"}" autocomplete="off" style="flex:1"></div>
      <div class="hint">Gratuit sur <a href="https://api.podcastindex.org" target="_blank" rel="noopener" style="color:var(--accent)">api.podcastindex.org</a>.</div></div>
    <div class="field"><label>Home Assistant (pour « Écouter sur… » avec Music Assistant)</label>
      <input name="ha_url" value="${esc(s.ha_url || "")}" placeholder="http://192.168.3.3:8123" inputmode="url">
      <input name="ha_token" type="password" style="margin-top:8px" placeholder="${s.ha_token ? "Jeton enregistré — coller pour remplacer" : "Jeton d'accès longue durée"}" autocomplete="off">
      <div class="hint">Dans HA : votre profil › Sécurité › Jetons d'accès longue durée.</div>
      <input name="ha_notify" value="${esc(s.ha_notify || "")}" style="margin-top:8px" placeholder="Service de notification (ex. mobile_app_iphone)" autocomplete="off">
      <div class="hint">Onderra prévient d'un enregistrement raté ou d'une radio qui ne répond plus. Vide : notification dans Home Assistant. <button class="btn ghost small" type="button" data-sheet-act="notifytest">Tester</button></div></div>
    <div class="field"><label>Adresse de l'app vue des enceintes et du podcast (ex. http://192.168.3.91:8790)</label><input name="base_url" value="${esc(s.base_url || "")}" placeholder="${esc(location.origin)}" inputmode="url"></div>
    <div class="field"><a class="btn ghost small" href="#/admin" data-sheet-act="admin">Administration › grilles, lecteurs sur mesure, mot de passe</a></div>
    <div class="row" style="justify-content:space-between;margin-top:6px"><span class="muted" style="font-size:13px">Onderra ${esc(st.version)}</span><button class="btn" data-sheet-act="save">Enregistrer</button></div>`,
  async (act, card) => {
    if (act === "install" && S.installEvt) { S.installEvt.prompt(); S.installEvt = null; closeSheet(); return; }
    if (act === "admin") { closeSheet(); return; }
    if (act === "notifytest") {
      try { await api("settings", { method: "PUT", body: { ha_notify: card.querySelector("[name=ha_notify]").value.trim() } }); const r = await api("notify/test", { method: "POST" }); toast(r.ok ? "Notification envoyée" : "Échec : vérifiez l'adresse, le jeton et le service"); } catch (e) { toast(e.message); }
      return;
    }
    if (act !== "save") return;
    const body = {};
    ["buffer_hours", "demand_minutes", "buffer_kbps", "record_kbps", "preroll_minutes", "linger_minutes"].forEach((k) => body[k] = +card.querySelector(`[name=${k}]`).value);
    body.sport_on_air = card.querySelector("[name=sport_on_air]").checked;
    body.plex_library = card.querySelector("[name=plex_library]").checked;
    body.ad_cut = card.querySelector("[name=ad_cut]").checked;
    body.buffer_disk = card.querySelector("[name=buffer_disk]").checked;
    body.base_url = card.querySelector("[name=base_url]").value.trim();
    body.ha_url = card.querySelector("[name=ha_url]").value.trim();
    body.ha_notify = card.querySelector("[name=ha_notify]").value.trim();
    const hat = card.querySelector("[name=ha_token]").value.trim(); if (hat) body.ha_token = hat;
    body.podcastindex_key = card.querySelector("[name=podcastindex_key]").value.trim();
    const pis = card.querySelector("[name=podcastindex_secret]").value.trim(); if (pis) body.podcastindex_secret = pis;
    const tok = card.querySelector("[name=radiofrance_token]").value.trim(); if (tok) body.radiofrance_token = tok;
    try { S.settings = await api("settings", { method: "PUT", body }); closeSheet(); toast("Réglages enregistrés"); if (tok) api("guide/refresh", { method: "POST" }).then(() => route()).catch(() => {}); }
    catch (e) { toast(e.message); }
  }, (card) => card.addEventListener("click", (e) => {
    const th = e.target.closest("[data-theme]");
    if (th) { localStorage.setItem("theme", th.dataset.theme); applyTheme(); $$("[data-theme]", card).forEach((x) => x.classList.toggle("on", x === th)); return; }
    const b = e.target.closest("[data-skin]"); if (!b) return; setSkin(b.dataset.skin); $$(".skin", card).forEach((x) => x.classList.toggle("on", x === b));
  }));
}

// ------------------------------------------------------------------ feuille générique
let sheetHandler = null;
function sheet(html, onAct, onMount) {
  const el = $("#sheet"), card = $(".sheet-card", el);
  card.innerHTML = html; sheetHandler = onAct;
  const wasOpen = el.classList.contains("open");
  el.classList.add("open"); el.setAttribute("aria-hidden", "false");
  if (!wasOpen) { pushLayer("sheet"); NAV.opener = document.activeElement !== document.body ? document.activeElement : null; }
  NAV.layers();
  if (onMount) onMount(card);
  setTimeout(() => { const f = card.querySelector("button:not([disabled]),a[href],input,select"); if (f && !card.contains(document.activeElement)) f.focus({ preventScroll: true }); }, 60);
}
function closeSheet(fromBack = false) {
  const el = $("#sheet"); const was = el.classList.contains("open");
  el.classList.remove("open"); el.setAttribute("aria-hidden", "true"); sheetHandler = null;
  if (was && !fromBack) popLayer("sheet");
  NAV.layers();
  if (was) { const o = NAV.opener; NAV.opener = null; if (o && o.isConnected && !o.closest("[inert]")) { o.focus({ preventScroll: true }); setTimeout(() => NAV.reveal(o), 400); } else NAV.restoreSoon(); }
  if (S.loginReject) { const r = S.loginReject; S.loginReject = null; r(new Error("Connexion administrateur annulée")); }
}

// ------------------------------------------------------------------ événements
function bind() {
  window.addEventListener("hashchange", route);
  $("#btn-settings").addEventListener("click", () => openSettings());
  $("#btn-activity").addEventListener("click", () => openActivity());
  pollActivity(); setInterval(pollActivity, 15000);
  $("#mini").addEventListener("click", (e) => {
    if (e.target.closest(".mini-play")) { e.stopPropagation(); P.toggle(); return; }
    if (e.target.closest(".mini-zap")) { e.stopPropagation(); const id = $("#mini").dataset.zap, l = P.left[id]; if (l) P.playStation(S.stations.find((s) => s.id === id) || l.station); return; }
    openPlayer();
  });
  $("#player").addEventListener("click", (e) => {
    const sp = e.target.closest("[data-sideprog]");
    if (sp) { progSheet({ station: P.cur.id, ...JSON.parse(sp.dataset.sideprog) }); return; }
    const zt = e.target.closest("[data-zapto]");
    if (zt) { if (zt.dataset.zapto !== P.cur?.id) { const st = S.stations.find((x) => x.id === zt.dataset.zapto); if (st) P.playStation(st); } return; }
    if (e.target.closest(".p-badge .sbadge")) { playerAction("source"); return; }
    const psum = e.target.closest(".p-sum");
    if (psum) { psum.classList.toggle("open"); return; }
    const lp = e.target.closest("[data-lineplay]");
    if (lp) { P.seekWall(+lp.dataset.lineplay + 2); return; }
    const lr = e.target.closest("[data-linerec]");
    if (lr) { const it = JSON.parse(lr.dataset.linerec); api("recordings", { method: "POST", body: { station_id: P.cur.id, ...it } }).then(() => toast("Enregistrement programmé")).catch((err) => toast(err.message)); return; }
    const z = e.target.closest("[data-zap]");
    if (z) { const l = P.left[z.dataset.zap]; if (l) P.playStation(S.stations.find((s) => s.id === z.dataset.zap) || l.station); return; }
    const b = e.target.closest("[data-act]"); if (b) playerAction(b.dataset.act);
  });
  $("#sheet").addEventListener("click", (e) => {
    if (e.target.id === "sheet") return closeSheet();
    const b = e.target.closest("[data-sheet-act]"); if (b && sheetHandler) sheetHandler(b.dataset.sheetAct, $(".sheet-card"));
  });
  // glisser vers le bas pour fermer le lecteur
  // zapping : glisser à gauche ou à droite sur l'image (doigt ou souris)
  let sx = null, sy = 0;
  const stg = $("#stage");
  stg.addEventListener("pointerdown", (e) => { sx = e.clientX; sy = e.clientY; });
  stg.addEventListener("pointerup", (e) => {
    if (sx == null) return;
    const dx = e.clientX - sx, dy = e.clientY - sy; sx = null;
    if (Math.abs(dx) > 60 && Math.abs(dy) < Math.abs(dx) * 0.6) P.zapFav(dx < 0 ? 1 : -1);
  });
  stg.addEventListener("pointercancel", () => { sx = null; });
  let y0 = null;
  $("#player").addEventListener("touchstart", (e) => { y0 = e.target.closest(".timeline") ? null : e.touches[0].clientY; }, { passive: true });
  $("#player").addEventListener("touchend", (e) => { if (y0 != null && e.changedTouches[0].clientY - y0 > 120 && $("#player").scrollTop <= 0) closePlayer(); y0 = null; });

  $("#view").addEventListener("click", async (e) => {
    const t = e.target;
    let b;
    if ((b = t.closest("[data-stsettings]"))) { e.preventDefault(); stationSettings(b.dataset.stsettings); return; }
    if (t.closest("a[href]")) return;
    if ((b = t.closest("[data-fseg]"))) { const [id, ...k] = b.dataset.fseg.split("|"); const c = FB[id]; if (c) { c.onSeg(k.join("|")); c.refresh(); } return; }
    if ((b = t.closest("[data-fopen]"))) { openFilters(b.dataset.fopen); return; }
    if ((b = t.closest("[data-fpill]"))) { const [id, k, ...val] = b.dataset.fpill.split("|"); fSet(id, k, val.join("|")); FB[id].refresh(); return; }
    if ((b = t.closest("[data-freset]"))) { const c = FB[b.dataset.freset]; c.reset(); c.refresh(); return; }
    if ((b = t.closest("[data-retry]"))) { route(); return; }
    if ((b = t.closest("[data-earstop]"))) {
      const self = b.dataset.earstop === CID;
      if (self) { P.stop(true); closePlayer(); beat(true); setTimeout(route, 500); return; }
      api(`listen/${encodeURIComponent(b.dataset.earstop)}/stop`, { method: "POST", body: { by: deviceName() } }).then(() => { toast(`Écoute coupée sur ${b.dataset.name}`); route(); }).catch((e) => toast(e.message));
      return;
    }
    if ((b = t.closest("[data-earstopall]"))) {
      const others = (LISTEN.data?.listeners || []).filter((l) => l.client !== CID);
      Promise.all(others.map((l) => api(`listen/${encodeURIComponent(l.client)}/stop`, { method: "POST", body: { by: deviceName() } }))).then(() => { toast("Écoutes coupées"); route(); });
      return;
    }
    if ((b = t.closest("[data-radioclose]"))) {
      api(`listen/radios/${encodeURIComponent(b.dataset.radioclose)}/close`, { method: "POST" }).then(() => { if (P.cur && P.cur.id === b.dataset.radioclose) { P.stop(true); closePlayer(); } toast(`${b.dataset.name} fermée`); setTimeout(route, 800); }).catch((e) => toast(e.message));
      return;
    }
    if ((b = t.closest("[data-rename]"))) {
      const n = prompt("Nom de cet appareil (visible dans « À l'écoute ») :", deviceName());
      if (n != null) { if (n.trim()) localStorage.setItem("deviceName", n.trim().slice(0, 60)); else localStorage.removeItem("deviceName"); beat(true); setTimeout(route, 400); }
      return;
    }
    if ((b = t.closest("[data-recstop]"))) {
      if (!confirm(`Arrêter maintenant l'enregistrement « ${b.dataset.title} » ? Ce qui est déjà enregistré est gardé.`)) return;
      api(`recordings/${b.dataset.recstop}/stop`, { method: "POST" }).then(() => { toast("Enregistrement arrêté, le fichier se prépare"); route(); }).catch((e) => toast(e.message));
      return;
    }
    if ((b = t.closest("[data-sgretry]"))) { b.disabled = true; api(`admin/sitegrids/${encodeURIComponent(b.dataset.sgretry)}/retry`, { method: "POST" }).then(() => toast("Recherche relancée sur le site de la radio")).catch((err) => toast(err.message)); return; }
    if ((b = t.closest("[data-hscope]"))) { HOME.scope = b.dataset.hscope; localStorage.setItem("homeScope", HOME.scope); route(); return; }
    if ((b = t.closest("[data-hth]"))) { HOME.th = b.dataset.hth; localStorage.setItem("homeTheme", HOME.th); const g = $("[data-homegrid]"); if (g) g.innerHTML = onairHtml(); return; }
    if ((b = t.closest("[data-homemode]"))) { HOME.mode = b.dataset.homemode; localStorage.setItem("homeMode", HOME.mode); route(); return; }
    if ((b = t.closest("[data-resume]"))) { const it = JSON.parse(b.dataset.resume); P.playFile(it); openPlayer(); return; }
    if ((b = t.closest("[data-play]"))) { const st = S.stations.find((s) => s.id === b.dataset.play); if (st) { if (P.cur?.id === st.id) { P.toggle(); openPlayer(); } else P.playStation(st, { open: true }); } return; }
    if ((b = t.closest("[data-play-at]"))) { const st = S.stations.find((s) => s.id === b.dataset.playAt); if (st) P.playStation(st, { at: +b.dataset.at + 2, open: true }); return; }
    if ((b = t.closest("[data-stday]"))) { stDay = +b.dataset.stday; route(); return; }
    if ((b = t.closest("[data-editshow]"))) { const all = await api("shows"); const sh = all.find((x) => x.id === +b.dataset.editshow); if (sh) showForm(sh); return; }
    if ((b = t.closest("[data-gview]"))) { GF.view = b.dataset.gview; saveGF(); route(); return; }
    if ((b = t.closest("[data-gshift]"))) { guideShift(+b.dataset.gshift); return; }
    if ((b = t.closest("[data-gtoday]"))) { GF.date = null; GF.hourOff = 0; route(); return; }
    if ((b = t.closest("[data-wkst]"))) { GF.weekSt = b.dataset.wkst; saveGF(); route(); return; }
    if ((b = t.closest("[data-gopen]"))) { GF.view = "day"; GF.date = b.dataset.gopen; saveGF(); route(); return; }
    if ((b = t.closest("[data-gth]"))) { const k = b.dataset.gth; GF.themes = !k ? [] : GF.themes.includes(k) ? GF.themes.filter((x) => x !== k) : [...GF.themes, k]; saveGF(); route(); return; }
    if ((b = t.closest("[data-greset]"))) { GF.themes = []; GF.status = "all"; GF.q = ""; saveGF(); route(); return; }
    if ((b = t.closest("[data-prog]"))) { progSheet(JSON.parse(b.dataset.prog)); return; }
    if ((b = t.closest("[data-newshow]"))) { showForm({ station_id: b.dataset.newshow || (S.stations[0] && S.stations[0].id), days: "01234", start: "08:00", duration: 60, favorite: 1, keep: 10 }); return; }
    if ((b = t.closest("[data-stsettings]"))) { stationSettings(b.dataset.stsettings); return; }
    if ((b = t.closest("[data-exkind]"))) { EX.kind = b.dataset.exkind; EX.provider = ""; $$("[data-exkind]").forEach((x) => x.classList.toggle("on", x === b)); searchDir(); return; }
    if ((b = t.closest("[data-country]"))) { EX.country = b.dataset.country; $$("[data-country]").forEach((x) => x.classList.toggle("on", x === b)); searchDir(); return; }
    if ((b = t.closest("[data-tag]"))) { EX.tag = b.dataset.tag; $$("[data-tag]").forEach((x) => x.classList.toggle("on", x === b)); searchDir(); return; }
    if ((b = t.closest("[data-addcustom]"))) { customStationForm(); return; }
    if ((b = t.closest("[data-explay]"))) { const r = EX.results[+b.dataset.explay]; try { const st = await ensureStation(r, r.favorite); P.playStation(st, { open: true }); } catch (err) { toast(err.message); } return; }
    if ((b = t.closest("[data-exfav]"))) {
      const r = EX.results[+b.dataset.exfav];
      try {
        if (r.favorite && r.twin) { toast("Ce flux est une source d'une de vos radios : retirez-le depuis sa fiche (⋯ › Sources)"); return; }
        if (r.favorite) { await api("stations/" + encodeURIComponent(r.id), { method: "DELETE" }); r.favorite = false; toast("Retirée de vos radios"); }
        else { const st = await ensureStation(r, true); r.favorite = true; toast(st.merged ? `Flux ajouté comme source de « ${st.name} »` : `${r.name} ajoutée à vos radios`); }
        b.classList.toggle("on", r.favorite); b.innerHTML = r.favorite ? ICON.starFill : ICON.star;
      } catch (err) { toast(err.message); }
      return;
    }
    if ((b = t.closest("[data-epdl]"))) { const [pid, guid] = JSON.parse(b.dataset.epdl); b.disabled = true; try { await api(`podcasts/${pid}/download`, { method: "POST", body: { guid } }); toast("Téléchargement lancé sur le serveur"); setTimeout(route, 1500); } catch (err) { toast(err.message); b.disabled = false; } return; }
    if ((b = t.closest("[data-epdl-del]"))) { const [pid, guid] = JSON.parse(b.dataset.epdlDel); await api(`podcasts/${pid}/download?guid=${encodeURIComponent(guid)}`, { method: "DELETE" }); toast("Fichier effacé (l'épisode reste écoutable en ligne)"); route(); return; }
    if ((b = t.closest("[data-podradio]"))) { try { await addToMyRadio({ type: "podcast", podcast_id: +b.dataset.podradio }, "Le dernier épisode"); } catch (err) { toast(err.message); } return; }
    if ((b = t.closest("[data-episode]"))) { const it = JSON.parse(b.dataset.episode); P.playFile({ kind: "episode", ...it }); openPlayer(); return; }
    if ((b = t.closest("[data-recplay]"))) { const it = JSON.parse(b.dataset.recplay); P.playFile({ kind: "rec", ...it }); openPlayer(); return; }
    if ((b = t.closest("[data-ads]"))) { adsSheet(+b.dataset.ads); return; }
    if ((b = t.closest("[data-recmenu]"))) { recMenuSheet(+b.dataset.recmenu); return; }
    if ((b = t.closest("[data-rgroup]"))) { const k = b.dataset.rgroup; LIB.open.has(k) ? LIB.open.delete(k) : LIB.open.add(k); route(); return; }
    if ((b = t.closest("[data-recretry]"))) {
      b.disabled = true; b.textContent = "…";
      try { const r = await api(`recordings/${b.dataset.recretry}/retry`, { method: "POST" }); toast(r.status === "done" ? "Enregistrement récupéré" + (r.error ? ` (${r.error})` : "") : `Toujours impossible : ${r.error || "échec"}`); } catch (err) { toast(err.message); }
      route(); return;
    }
    if ((b = t.closest("[data-recdel]"))) { if (confirmDelete(b)) { await api("recordings/" + b.dataset.recdel, { method: "DELETE" }); route(); } return; }
    if ((b = t.closest("[data-libtab]"))) { libTab = b.dataset.libtab; route(); return; }
    if ((b = t.closest("[data-showtoggle]"))) { const on = !b.classList.contains("on"); await api("shows/" + b.dataset.showtoggle, { method: "PATCH", body: { [b.dataset.field]: on ? 1 : 0 } }); route(); return; }
    if ((b = t.closest("[data-showedit]"))) { showForm(JSON.parse(b.dataset.showedit)); return; }
    if ((b = t.closest("[data-copy]"))) { try { await navigator.clipboard.writeText(b.dataset.copy); toast("Lien copié"); } catch (_) { toast("Copie impossible"); } return; }
    if ((b = t.closest("[data-podrefresh]"))) { await api(`podcasts/${b.dataset.podrefresh}/refresh`, { method: "POST" }); route(); return; }
    if ((b = t.closest("[data-poddel]"))) { if (confirmDelete(b)) { await api("podcasts/" + b.dataset.poddel, { method: "DELETE" }); location.hash = "#/podcasts"; } return; }
  });

  // recherche des barres de filtres : en direct (Explorer, Podcasts) ou à la validation (Grilles, Mes émissions)
  let fqT;
  $("#view").addEventListener("input", (e) => {
    const i = e.target.closest("[data-fq]"); if (!i) return;
    const c = FB[i.dataset.fq]; if (!c || !c.live) return;
    clearTimeout(fqT); fqT = setTimeout(() => { c.onQ(i.value.trim()); (c.refreshQ || c.refresh)(); }, 400);
  });
  $("#view").addEventListener("input", (e) => {
    const i = e.target.closest("[data-hq]"); if (!i) return;
    HOME.q = i.value;
    const g = $("[data-homegrid]"); if (!g) return;
    const pos = i.selectionStart;
    g.innerHTML = onairHtml();
    const ni = $("[data-hq]", g); if (ni) { ni.focus(); try { ni.setSelectionRange(pos, pos); } catch (_) {} }
  });
  $("#view").addEventListener("change", (e) => {
    const hs = e.target.closest("[data-homesort]");
    if (hs) { HOME.sort = hs.value; localStorage.setItem("homeSort", HOME.sort); route(); return; }
    const i = e.target.closest("[data-fq]"); if (!i) return;
    const c = FB[i.dataset.fq]; if (!c || c.live) return;
    c.onQ(i.value.trim()); c.refresh();
  });
  $("#view").addEventListener("keydown", (e) => { const i = e.target.closest("[data-fq]"); if (i && e.key === "Enter") i.blur(); });
  $("#btn-search").addEventListener("click", () => { location.hash = "#/search"; });

  // reconnexion : réseau revenu, appli revenue au premier plan, son bloqué
  window.addEventListener("online", () => { setOffline(false); P.recover("réseau revenu"); });
  window.addEventListener("offline", () => setOffline(true));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    if (P.cur && P.wantPlay && audio().paused) P.recover("retour dans l'app");
    if (location.hash.replace(/^#\/?/, "") === "") route();
  });

  // audio
  const a = audio();
  a.addEventListener("pause", () => { if (!P.switching && !a.ended && a.readyState >= 2) P.wantPlay = false; setTimeout(() => beat(true), 300); });
  a.addEventListener("playing", () => beat(true));
  // en pause, le lecteur arrête de redemander la radio au bout d'une minute : le serveur peut la fermer
  a.addEventListener("pause", () => { clearTimeout(P.idleT); P.idleT = setTimeout(() => { if (a.paused && P.hls) { try { P.hls.stopLoad(); P.idleStopped = true; } catch (_) {} } }, 60000); });
  a.addEventListener("play", () => { clearTimeout(P.idleT); if (P.idleStopped && P.hls) { P.idleStopped = false; try { P.hls.startLoad(); } catch (_) {} } });
  ["play", "pause", "playing"].forEach((ev) => a.addEventListener(ev, () => { if (ev !== "pause") P.setLoading(false); P.render(); }));
  a.addEventListener("waiting", () => P.setLoading(true));
  a.addEventListener("canplay", () => P.setLoading(false));
  a.addEventListener("ended", () => { P.saveProgress(true); P.render(); if (P.queue && P.cur && P.cur.kind !== "live") P.queueNext(); });
  a.addEventListener("error", () => {
    if (!P.cur) return;
    P.setLoading(false);
    if (P.isLive()) {
      const id = P.cur.id;
      if (P.mode === "direct") { toast("Flux direct illisible, passage par le tampon…"); P.waitBuffer(20).then((ok) => { if (ok && P.cur?.id === id) P.loadHls(); }); }
      else setTimeout(() => P.cur?.id === id && P.loadHls(P.liveOffset() > 30 ? P.wall() : null), 2500);
    } else toast("Lecture impossible");
  });
  a.addEventListener("timeupdate", () => { P.saveProgress(); });

  if ("mediaSession" in navigator) {
    const ms = navigator.mediaSession;
    ms.setActionHandler("play", () => P.toggle());
    ms.setActionHandler("pause", () => P.toggle());
    ms.setActionHandler("seekbackward", () => P.jump(-30));
    ms.setActionHandler("seekforward", () => P.jump(30));
    const zap = (d) => P.zapFav(d);
    try { ms.setActionHandler("previoustrack", () => zap(-1)); ms.setActionHandler("nexttrack", () => zap(1)); } catch (_) {}
    try { ms.setActionHandler("seekto", (d) => { if (!P.isLive() && d.seekTime != null) audio().currentTime = d.seekTime; }); } catch (_) {}
  }
  bindTimeline();
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); S.installEvt = e; });
  window.addEventListener("popstate", () => {
    if (LAYER_POP) { LAYER_POP = false; return; }
    // Retour : on ferme d'abord la fenêtre du bas, puis le grand lecteur, avant de quitter la page
    if ($("#sheet").classList.contains("open")) { closeSheet(true); if ($("#player").classList.contains("open")) pushLayer("player"); return; }
    if ($("#player").classList.contains("open")) { closePlayer(true); return; }
  });
  NAV.bind();
  // la sélection reste visible : ni sous la barre du haut, ni sous les onglets et le mini-lecteur en bas
  document.addEventListener("focusin", (e) => {
    const el = e.target; if (!el || !el.getBoundingClientRect || el.closest("#player,#sheet")) return;
    NAV.remember(el); NAV.reveal(el);
  });

}
function confirmDelete(b) {
  if (b.dataset.armed) return true;
  b.dataset.armed = "1"; b.style.color = "var(--live)"; toast("Appuyez encore pour confirmer");
  setTimeout(() => { delete b.dataset.armed; b.style.color = ""; }, 3000);
  return false;
}

// ------------------------------------------------------------------ boucle
// cet appareil se signale au serveur : on voit qui écoute quoi, et on peut couper une écoute oubliée ailleurs
const CID = localStorage.getItem("clientId") || (() => { const v = Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4); localStorage.setItem("clientId", v); return v; })();
function autoDeviceName() {
  const u = navigator.userAgent;
  const dev = /iPhone/.test(u) ? "iPhone" : /iPad/.test(u) || (/Macintosh/.test(u) && navigator.maxTouchPoints > 1) ? "iPad" : /Android/.test(u) ? (/Mobile/.test(u) ? "Téléphone Android" : "Tablette Android")
    : /Windows/.test(u) ? "PC Windows" : /Macintosh/.test(u) ? "Mac" : /CrOS/.test(u) ? "Chromebook" : /Linux/.test(u) ? "PC Linux" : "Appareil";
  const br = /Edg\//.test(u) ? "Edge" : /Firefox\//.test(u) ? "Firefox" : /Chrome\//.test(u) ? "Chrome" : /Safari\//.test(u) ? "Safari" : "";
  return br ? `${dev} · ${br}` : dev;
}
const deviceName = () => localStorage.getItem("deviceName") || autoDeviceName();
let beatAt = 0, beatKey = "";
function beat(force = false) {
  const a = audio();
  const playing = !!(P.cur && !a.paused);
  const body = { client: CID, name: deviceName(), station_id: P.cur && P.cur.station ? P.cur.station.id : null, kind: P.cur ? P.cur.kind : null, title: P.cur ? P.cur.title : "", playing };
  const key = JSON.stringify(body);
  if (!force && key === beatKey && now() - beatAt < 15) return;
  if (!P.cur && !beatKey) return;
  beatKey = P.cur ? key : ""; beatAt = now();
  api("listen/beat", { method: "POST", body }).then((r) => {
    if (r && r.stop && P.cur) {
      P.stop(true); P.wantPlay = false; closePlayer();
      toast(`Écoute coupée depuis ${r.by}`);
    }
  }).catch(() => {});
}

function tick() {
  const d = new Date();
  beat();
  P.watchdog();
  if (d.getSeconds() === 0) applyTheme();
  $("#clock").textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (P.cur) {
    P.render();
    if (P.isLive() && now() - P.bufAt > 10) {
      P.bufAt = now();
      api(`stations/${encodeURIComponent(P.cur.id)}/buffer`).then((b) => {
        const wasReady = P.buf && P.buf.live; P.buf = b;
        if (!wasReady && b.live && P.mode === "direct") toast("↺ Retour en arrière disponible");
      }).catch(() => {});
      if (audio().paused) api(`stations/${encodeURIComponent(P.cur.id)}/tune`, { method: "POST" }).catch(() => {});
    }
    if (P.isLive() && now() % 60 < 1) P.loadHistory();
    if (P.sleepAt) {
      const left = P.sleepAt - now(), a = audio();
      if (left <= 0) { P.sleepAt = 0; P.wantPlay = false; a.pause(); a.volume = 1; toast("Bonne nuit"); }
      else if (left < 60) a.volume = Math.max(0.03, left / 60);
    }
  }
}

async function init() {
  setSkin(localStorage.getItem("skin") || "studio", false);
  applyTheme();
  matchMedia("(prefers-color-scheme: light)").addEventListener?.("change", applyTheme);
  bind();
  try {
    const st = await api("state"); S.settings = st.settings; S.feedToken = st.feed_token;
    if (!localStorage.getItem("skin") && st.settings.skin) setSkin(st.settings.skin, false);
  } catch (_) {}
  route();
  setInterval(tick, 1000); tick();
  renderStage();
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }
}
document.addEventListener("DOMContentLoaded", init);

// ------------------------------------------------------------------ télécommande, clavier, accessibilité
// Onderra déplace lui-même la sélection aux flèches (les navigateurs des télés ne le font pas) :
// vers l'élément le plus proche dans la direction, sans sauter vers les barres fixes tant que la page a encore quelque chose.
const NAV = {
  FOC: 'a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  BARS: ".top, #tabs, #mini, #together-bar",
  kbd: false, mem: {}, opener: null,
  tv: /SMART-TV|SmartTV|Tizen|Web0S|webOS|NetCast|HbbTV|BRAVIA|AFT[A-Z]|Android TV|GoogleTV|CrKey|VIDAA|Philips|AndroidTV/i.test(navigator.userAgent)
    || matchMedia("(hover: none) and (pointer: none)").matches,
  layer() { return $("#sheet").classList.contains("open") ? "sheet" : $("#player").classList.contains("open") ? "player" : ""; },
  scope() { const l = this.layer(); return l === "sheet" ? $("#sheet .sheet-card") : l === "player" ? $("#player") : document; },
  // ce qui est derrière une fenêtre ouverte n'est plus atteignable (Tab, lecteurs d'écran, flèches)
  layers() {
    const l = this.layer();
    const keep = l === "sheet" ? ["sheet", "toast", "audio"] : l === "player" ? ["player", "sheet", "toast", "audio"] : null;
    const els = [...$("#app").children, ...[...document.body.children].filter((x) => x.id !== "app" && x.tagName !== "SCRIPT")];
    for (const el of els) { const off = !!keep && !keep.includes(el.id) && el.tagName !== "AUDIO"; if (off) el.setAttribute("inert", ""); else el.removeAttribute("inert"); }
  },
  visible(el) {
    if (!el.getClientRects().length || el.closest("[inert], .hidden")) return false;
    const cs = getComputedStyle(el); return cs.visibility !== "hidden" && cs.display !== "none";
  },
  items() {
    const sc = this.scope();
    return [...sc.querySelectorAll(this.FOC)].filter((el) => (sc !== document || !el.closest("#player,#sheet")) && this.visible(el));
  },
  // les éléments cliquables qui ne sont pas des boutons deviennent atteignables
  enhance(root = document) {
    for (const el of root.querySelectorAll('[role=button]:not([tabindex]), [data-pick]:not(button), [data-srcuse]:not(button), [data-gid]:not(button), .tl-bar:not([tabindex])')) {
      el.tabIndex = 0;
      if (el.classList.contains("tl-bar")) { el.setAttribute("role", "slider"); el.setAttribute("aria-label", "Position dans l'écoute : flèches gauche et droite pour reculer ou avancer de 30 secondes"); }
      else if (!el.getAttribute("role")) el.setAttribute("role", "button");
    }
  },
  move(dir) {
    const cur = document.activeElement, all = this.items();
    if (!cur || cur === document.body || !all.includes(cur)) return this.first();
    const c = cur.getBoundingClientRect(), cx = (c.left + c.right) / 2, cy = (c.top + c.bottom) / 2;
    const inBar = (el) => !!el.closest(this.BARS);
    const pick = (list, strictRow) => {
      let best = null, bs = Infinity;
      for (const el of list) {
        if (el === cur || el.contains(cur) || cur.contains(el)) continue;
        // une carte cliquable compte comme un seul arrêt : ses petits boutons s'atteignent depuis la carte, par la droite
        const card = el.parentElement && el.parentElement.closest('[role=button][tabindex="0"]');
        if (card && card !== cur && !card.contains(cur) && list.includes(card)) continue;
        const r = el.getBoundingClientRect(), x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;
        let prim, orth;
        if (dir === "down") { if (y <= cy + 1 || r.top < c.top + 2) continue; prim = Math.max(0, r.top - c.bottom); orth = Math.max(0, r.left - c.right, c.left - r.right); }
        else if (dir === "up") { if (y >= cy - 1 || r.bottom > c.bottom - 2) continue; prim = Math.max(0, c.top - r.bottom); orth = Math.max(0, r.left - c.right, c.left - r.right); }
        else if (dir === "right") { if (x <= cx + 1 || r.left < c.left + 2) continue; prim = Math.max(0, r.left - c.right); orth = Math.max(0, r.top - c.bottom, c.top - r.bottom); if (strictRow && orth > 0) continue; }
        else { if (x >= cx - 1 || r.right > c.right - 2) continue; prim = Math.max(0, c.left - r.right); orth = Math.max(0, r.top - c.bottom, c.top - r.bottom); if (strictRow && orth > 0) continue; }
        const along = dir === "up" || dir === "down" ? Math.abs(x - cx) : Math.abs(y - cy);
        const sc = prim + orth * 4 + along * 0.15;
        if (sc < bs) { bs = sc; best = el; }
      }
      return best;
    };
    const horiz = dir === "left" || dir === "right";
    let next;
    if (this.layer() || inBar(cur)) next = pick(all, horiz) || (horiz ? null : pick(all, false));
    else {
      const page = all.filter((el) => !inBar(el));
      // d'une vignette à l'autre en montant ou descendant, sans s'arrêter sur les liens des titres de rangées
      const tiles = !horiz && cur.classList.contains("tile") ? this.nextRow(cur, page.filter((el) => el.classList.contains("tile")), dir) : null;
      next = tiles || pick(page, horiz) || (horiz ? null : pick(all.filter(inBar), false));
    }
    if (!next) {
      // rien plus bas : on fait défiler pour lire la suite
      if (!this.layer() && (dir === "down" || dir === "up")) window.scrollBy({ top: (dir === "down" ? 1 : -1) * innerHeight * 0.4, behavior: "smooth" });
      return;
    }
    this.go(next);
  },
  // la sélection reste visible : ni sous la barre du haut, ni sous les onglets, le mini-lecteur ou la barre « ensemble »
  reveal(el) {
    if (!el || el.closest("#player,#sheet") || el.closest(this.BARS)) return;
    const r = el.getBoundingClientRect();
    const top = ($(".top") ? $(".top").getBoundingClientRect().bottom : 0) + 8;
    let bottom = innerHeight;
    for (const sel of ["#tabs", ".mini", "#together-bar"]) {
      const b = $(sel); if (!b || b.offsetParent === null || b.classList.contains("hidden")) continue;
      const br = b.getBoundingClientRect(); if (br.top > innerHeight / 2 && br.left < r.right && br.right > r.left) bottom = Math.min(bottom, br.top);
    }
    bottom -= 8;
    if (r.bottom > bottom) window.scrollBy({ top: r.bottom - bottom + 16, behavior: "smooth" });
    else if (r.top < top) window.scrollBy({ top: r.top - top - 16, behavior: "smooth" });
  },
  // rangée suivante d'abord (jamais en sauter une), puis la vignette la plus proche dans cette rangée
  nextRow(cur, tiles, dir) {
    const c = cur.getBoundingClientRect(), cx = (c.left + c.right) / 2;
    const cand = tiles.filter((el) => { const r = el.getBoundingClientRect(); return dir === "down" ? r.top > c.bottom - 2 : r.bottom < c.top + 2; });
    if (!cand.length) return null;
    const rowY = (el) => el.getBoundingClientRect().top;
    const target = dir === "down" ? Math.min(...cand.map(rowY)) : Math.max(...cand.map(rowY));
    const row = cand.filter((el) => Math.abs(rowY(el) - target) < 24);
    // dans la nouvelle rangée, la vignette visible la plus proche de la colonne actuelle
    return row.sort((a, b) => { const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect(); return Math.abs((ra.left + ra.right) / 2 - cx) - Math.abs((rb.left + rb.right) / 2 - cx); })[0];
  },
  go(el) {
    // une liste qui défile de côté (filtres, zapping) suit la sélection, sans toucher au défilement de la page
    let p = el.parentElement;
    while (p && p !== document.body) {
      const cs = getComputedStyle(p);
      if (/(auto|scroll)/.test(cs.overflowX) && p.scrollWidth > p.clientWidth + 2) {
        const r = el.getBoundingClientRect(), pr = p.getBoundingClientRect();
        if (r.left < pr.left + 8) p.scrollLeft -= pr.left + 24 - r.left; else if (r.right > pr.right - 8) p.scrollLeft += r.right - pr.right + 24;
      }
      if (/(auto|scroll)/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 2) {
        const r = el.getBoundingClientRect(), pr = p.getBoundingClientRect();
        if (r.top < pr.top + 8) p.scrollTop -= pr.top + 24 - r.top; else if (r.bottom > pr.bottom - 8) p.scrollTop += r.bottom - pr.bottom + 24;
      }
      p = p.parentElement;
    }
    el.focus({ preventScroll: true });
  },
  // premier appui : dans une fenêtre, son premier bouton ; dans le lecteur, Lecture ; sur une page, « Écouter » / « Direct », jamais « Arrêter »
  first() {
    const l = this.layer();
    const el = l === "sheet" ? this.items()[0]
      : l === "player" ? $("#player [data-act=play]")
      : this.recall() || $("#view .recstrip [data-play]") || $("#view .hero [data-play]") || this.items().find((x) => x.closest("#view")) || this.items()[0];
    if (el) this.go(el);
  },
  // on se souvient de la sélection de chaque page, pour la retrouver après un rafraîchissement ou au retour sur la page
  key(el) {
    for (const a of el.attributes) if (a.name.startsWith("data-") && a.name !== "data-tone" && a.name !== "data-armed") return `${el.tagName.toLowerCase()}[${a.name}="${CSS.escape(a.value)}"]`;
    if (el.getAttribute("href")) return `a[href="${CSS.escape(el.getAttribute("href"))}"]`;
    if (el.id) return "#" + CSS.escape(el.id);
    return null;
  },
  remember(el) {
    if (!el.closest("#view")) return;
    const k = this.key(el); if (!k) return;
    const same = [...$("#view").querySelectorAll(k)];
    this.mem[location.hash || "#/"] = { k, i: Math.max(0, same.indexOf(el)) };
  },
  recall() {
    const m = this.mem[location.hash || "#/"]; if (!m) return null;
    let same; try { same = [...$("#view").querySelectorAll(m.k)].filter((x) => this.visible(x)); } catch (_) { return null; }
    return same[Math.min(m.i, same.length - 1)] || null;
  },
  restoreSoon() {
    if (!this.kbd) return;
    clearTimeout(this.rt);
    this.rt = setTimeout(() => {
      if (this.layer() || (document.activeElement && document.activeElement !== document.body)) return;
      const el = this.recall(); if (el) { this.go(el); setTimeout(() => this.reveal(el), 400); }
    }, 80);
  },
  setKbd(on) { if (this.kbd === on) return; this.kbd = on; document.documentElement.classList.toggle("kbd", on); },
  bind() {
    document.documentElement.classList.toggle("tv", this.tv);
    if (this.tv) this.setKbd(true);
    this.enhance();
    new MutationObserver(() => {
      this.enhance();
      // la page s'est rafraîchie sous la sélection : on la remet au même endroit
      if (this.kbd && !this.layer() && (!document.activeElement || document.activeElement === document.body)) this.restoreSoon();
    }).observe(document.body, { childList: true, subtree: true });
    document.addEventListener("pointerdown", (e) => { if (!this.tv && e.pointerType !== "") this.setKbd(false); }, true);
    document.addEventListener("keydown", (e) => this.key_(e));
  },
  key_(e) {
    const k = e.key, code = e.keyCode;
    const dirs = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };
    const dir = dirs[k];
    if (dir || k === "Tab" || k === "Enter") this.setKbd(true);
    const t = e.target, field = t.closest && t.closest("input,select,textarea");
    const back = k === "Escape" || k === "GoBack" || k === "BrowserBack" || k === "Backspace" && !field || code === 461 || code === 10009;
    if (back) {
      if (this.layer() === "sheet") { e.preventDefault(); closeSheet(); return; }
      if (this.layer() === "player") { e.preventDefault(); closePlayer(); return; }
      if (field && k === "Escape") { t.blur(); return; }
      if (k === "Backspace") { e.preventDefault(); history.back(); }
      return; // sinon : le navigateur revient à la page précédente
    }
    // touches multimédia de la télécommande
    const media = { MediaPlayPause: "toggle", MediaPlay: "play", MediaPause: "pause", MediaStop: "pause", MediaFastForward: "fwd", MediaRewind: "rew",
      MediaTrackNext: "next", MediaTrackPrevious: "prev", ChannelUp: "prev", ChannelDown: "next" }[k]
      || { 179: "toggle", 415: "play", 19: "pause", 413: "pause", 417: "fwd", 412: "rew", 427: "prev", 428: "next" }[code];
    if (media && !field) {
      e.preventDefault();
      if (!P.cur) return;
      const a = audio();
      if (media === "toggle") P.toggle(); else if (media === "play") { if (a.paused) P.toggle(); } else if (media === "pause") { if (!a.paused) P.toggle(); }
      else if (media === "fwd") P.jump(30); else if (media === "rew") P.jump(-30); else P.zapFav(media === "next" ? 1 : -1);
      return;
    }
    if (field) {
      // dans un champ : haut/bas sortent du champ, gauche/droite restent pour le texte
      if ((dir === "up" || dir === "down") && t.tagName !== "TEXTAREA" && t.tagName !== "SELECT") { e.preventDefault(); this.move(dir); }
      else if (t.tagName === "SELECT" && dir) { e.preventDefault(); this.move(dir); }
      return;
    }
    // poste de radio : gauche/droite accordent quand la sélection est sur le poste
    if (document.body.classList.contains("poste-on") && (dir === "left" || dir === "right") && (t === document.body || t.closest("[data-pz]"))) return;
    if (dir && t.classList && t.classList.contains("tl-bar") && (dir === "left" || dir === "right")) { e.preventDefault(); P.jump(dir === "left" ? -30 : 30); return; }
    if (dir) { e.preventDefault(); this.move(dir); return; }
    if ((k === "Enter" || k === " ") && t !== document.body && t.getAttribute && t.getAttribute("role") === "button" && !/^(BUTTON|A)$/.test(t.tagName)) { e.preventDefault(); t.click(); return; }
    if (k === " " && (t === document.body || !t.closest)) { e.preventDefault(); P.toggle(); }
  },
};


// ---- Écouter ensemble : plusieurs appareils sur la même radio ou le même enregistrement, à la même seconde.
// Le serveur garde l'état commun (quoi, position, lecture/pause, à quelle heure) ; chaque appareil s'y cale
// toutes les 2 s : saut si l'écart dépasse 1,5 s, sinon vitesse ±4 % le temps de rattraper.
const TOG = {
  on: localStorage.getItem("together") === "1", g: null, rev: 0, off: 0, applying: 0, timer: null, rate: 1, pubT: null,
  start() { if (!this.timer) { this.timer = setInterval(() => this.sync(), 2000); this.sync(); } },
  stop() { clearInterval(this.timer); this.timer = null; this.setRate(1); },
  async fetchState() {
    const t0 = Date.now() / 1000;
    const r = await api(`together?client=${encodeURIComponent(CID)}&name=${encodeURIComponent(deviceName())}`);
    const t1 = Date.now() / 1000;
    if (t1 - t0 < 0.5) this.off = this.off ? this.off * 0.7 + (r.now + (t1 - t0) / 2 - t1) * 0.3 : r.now + (t1 - t0) / 2 - t1;
    this.g = r.group;
    return r.group;
  },
  serverNow() { return Date.now() / 1000 + this.off; },
  // ce qu'on joue, sous la forme partagée
  item() {
    const c = P.cur; if (!c) return null;
    if (c.kind === "live") return { kind: "live", station_id: c.id, title: c.title };
    return { kind: c.kind === "rec" ? "rec" : "episode", url: c.url, title: c.title, sub: c.sub, art: c.art, key: c.key, duration: c.duration };
  },
  pos() { return P.isLive() ? P.wall() : audio().currentTime; },
  same(it) { const c = P.cur; if (!c || !it) return false; return it.kind === "live" ? c.kind === "live" && c.id === it.station_id : c.url === it.url; },
  expected(g) { return g.pos + (g.playing ? (this.serverNow() - g.t) * (g.rate || 1) : 0); },
  async publish(isNew = false) {
    if ((!this.on && !isNew) || this.applying > Date.now()) return;
    const it = this.item(); if (!it) return;
    const a = audio();
    try {
      const r = await api("together", { method: "POST", body: { client: CID, name: deviceName(), at: this.off ? this.serverNow() : null, item: it, pos: this.pos() - this.lag / 1000, playing: !a.paused, rate: P.isLive() ? 1 : (P.speed || 1), new: isNew } });
      this.g = r.group; this.rev = r.group.rev;
    } catch (_) {}
  },
  publishSoon() { clearTimeout(this.pubT); this.pubT = setTimeout(() => this.publish(), 400); },
  hold(ms = 2500) { this.applying = Date.now() + ms; },
  setRate(r) { if (this.rate === r) return; this.rate = r; const a = audio(); a.playbackRate = r * (P.isLive() ? 1 : (P.speed || 1)); },
  async sync() {
    if (!this.on) return;
    let g; try { g = await this.fetchState(); } catch (_) { return; }
    if (!g || !g.members.some((m) => m.client === CID)) { this.leave(true); return; }
    renderTogether();
    if (this.applying > Date.now()) return;
    const a = audio(), it = g.item;
    if (!this.same(it)) { // l'autre appareil a changé de radio ou d'enregistrement
      this.hold(6000); this.rev = g.rev;
      if (it.kind === "live") { const st = (S.stations || []).find((s) => s.id === it.station_id) || (await api("stations?all=true")).find((s) => s.id === it.station_id); if (st) P.playStation(st, { at: this.expected(g) }); }
      else P.playFile({ ...it, kind: it.kind, position: this.expected(g) });
      return;
    }
    if (g.playing && a.paused) { this.hold(); P.wantPlay = true; a.play().catch(() => {}); return; }
    if (!g.playing && !a.paused) { this.hold(); a.pause(); return; }
    if (!g.playing) return;
    // lag : retard propre à cet appareil (Bluetooth, AirPlay…), réglé à l'oreille avec − / +
    const want = this.expected(g) + this.lag / 1000, have = this.pos();
    if (have == null || !isFinite(have)) return;
    const d = want - have, t = Date.now();
    this.gap = d;
    if (this.seekCheck) { // après un saut : on apprend de combien ce lecteur rate sa cible (iPhone : saut au début d'un morceau)
      if (Math.abs(d) < 1.5) this.bias = Math.max(-2, Math.min(2, (this.bias || 0) + d * 0.5));
      this.seekCheck = false;
      if (window.TOGDBG) console.log("tog bias", this.bias.toFixed(3), "résidu", d.toFixed(3));
    }
    if (window.TOGDBG) console.log("tog d", d.toFixed(3), "rate", this.rate, "g.pos", g.pos.toFixed(2), "g.t", g.t.toFixed(2), "sn", this.serverNow().toFixed(2), "have", have.toFixed(2), "by", g.by, "rev", g.rev);
    const rateStuck = this.rate !== 1 && t - this.rateAt > 6000 && Math.abs(d) > Math.abs(this.rateD) * 0.7;
    if (Math.abs(d) > 1.5 || (Math.abs(d) > 0.08 && rateStuck)) {
      // grand écart, ou la vitesse n'a pas d'effet (lecteur natif de l'iPhone sur le direct) : saut précis
      this.hold(3500); this.setRate(1); this.seekCheck = true;
      const to = want + (this.bias || 0) + 0.05;
      if (P.isLive()) P.seekWall(to); else a.currentTime = Math.max(0, to);
    } else if (Math.abs(d) > 0.06) {
      if (this.rate === 1) { this.rateAt = t; this.rateD = d; }
      this.setRate(d > 0 ? 1.05 : 0.95);
    } else this.setRate(1);
    renderTogether();
  },
  lag: +(localStorage.getItem("togLag") || 0), gap: null, bias: +(localStorage.getItem("togBias") || 0), rateAt: 0, rateD: 0, seekCheck: false,
  nudge(ms) { this.lag += ms; localStorage.setItem("togLag", String(this.lag)); renderTogether(); },
  async begin() { // lance une écoute commune avec ce qu'on écoute
    this.on = true; localStorage.setItem("together", "1");
    await this.publish(true); this.start(); renderTogether();
    toast("Écoute commune lancée : sur un autre appareil, ouvrez Onderra et touchez « Rejoindre »");
  },
  async join() {
    try { await api("together/join", { method: "POST", body: { client: CID, name: deviceName() } }); } catch (e) { toast(e.message); return; }
    this.on = true; localStorage.setItem("together", "1"); this.start();
    openPlayer(); toast("Vous écoutez avec les autres appareils");
  },
  async leave(silent = false) {
    this.on = false; localStorage.removeItem("together"); this.stop();
    if (!silent) api("together/join", { method: "POST", body: { client: CID, leave: true } }).catch(() => {});
    renderTogether();
  },
};
// bandeau : dans le lecteur (membres) et sur l'accueil (« Rejoindre »)
function renderTogether() {
  const g = TOG.g, el = $("#together-bar"); if (!el) return;
  const mine = g && g.members.some((m) => m.client === CID);
  if (!g || (!mine && !g.members.length)) { el.innerHTML = ""; el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const others = g.members.filter((m) => m.client !== CID).map((m) => m.name);
  el.innerHTML = mine && TOG.on
    ? `<span>👥 ${others.length ? esc(others.join(", ")) : "en attente d'autres appareils"}${TOG.gap != null && others.length ? ` · ${Math.abs(TOG.gap) < 0.06 ? "calé" : (TOG.gap > 0 ? "+" : "−") + Math.round(Math.abs(TOG.gap) * 1000) + " ms"}` : ""}</span>
      <button class="tg-n" data-tognudge="-40" aria-label="Cet appareil 40 ms plus tard" title="Cet appareil est en avance : le retarder">−</button><small class="tg-lag" title="Réglage fin de cet appareil">${TOG.lag > 0 ? "+" : ""}${TOG.lag} ms</small><button class="tg-n" data-tognudge="40" aria-label="Cet appareil 40 ms plus tôt" title="Cet appareil est en retard : l'avancer">+</button>
      <button class="link" data-togleave>Quitter</button>`
    : `<span>👥 ${esc(g.item.title || "Écoute commune")} sur ${esc(g.members.map((m) => m.name).join(", "))}</span><button class="btn small" data-togjoin>Rejoindre</button>`;
}
(() => {
  const bar = document.createElement("div"); bar.id = "together-bar"; bar.className = "together-bar hidden";
  document.body.appendChild(bar);
  bar.addEventListener("click", (e) => { let b; if (e.target.closest("[data-togjoin]")) TOG.join(); if (e.target.closest("[data-togleave]")) TOG.leave(); if ((b = e.target.closest("[data-tognudge]"))) TOG.nudge(+b.dataset.tognudge); });
  setInterval(() => { if (TOG.bias) localStorage.setItem("togBias", String(TOG.bias.toFixed(3))); }, 30000);
  const a = audio();
  ["play", "pause", "seeked"].forEach((ev) => a.addEventListener(ev, () => { if (TOG.on && !P.switching) TOG.publishSoon(); }));
  // une autre écoute commune existe ? on le montre, toutes les 15 s
  setInterval(() => { if (!TOG.on) TOG.fetchState().then(renderTogether).catch(() => {}); }, 15000);
  TOG.fetchState().then(renderTogether).catch(() => {});
  if (TOG.on) TOG.start();
})();
