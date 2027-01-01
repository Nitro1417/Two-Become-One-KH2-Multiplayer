// Two Become One launcher page: talks to launcher_web.pyw through pywebview's js_api.
"use strict";
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let api = null, cfg = {}, logSeq = 0, last = {};

// ---------- background particles ----------
(() => {
  const box = $("#particles");
  for (let i = 0; i < 28; i++) {
    const p = document.createElement("span");
    p.style.left = (35 + Math.random() * 65) + "%";
    p.style.animationDuration = (9 + Math.random() * 12) + "s";
    p.style.animationDelay = (-Math.random() * 20) + "s";
    const s = 1.5 + Math.random() * 2.5;
    p.style.width = p.style.height = s + "px";
    box.appendChild(p);
  }
})();

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.remove("hidden");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.add("hidden"), 1800);
}

// ---------- navigation ----------
function show(page) {
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + page));
}
$$(".nav-item").forEach((b) => b.addEventListener("click", () => show(b.dataset.page)));

// ---------- settings in the page ----------
function set(key, value) { cfg[key] = value; api.set(key, value); render(); }

// Through a Steam friend (Steam version only), not a lobby code
let kh2Connection = null;
const kh1 = () => cfg.game === "kh1";
const inGameDll = () => kh1() || cfg.dll_mode !== false;   // KH1 has no classic co-op
const character = () => (kh1() ? cfg.play_as_kh1 : cfg.play_as) || "sora";
const NAMES = { sora: "Sora", roxas: "Roxas", riku: "Riku", kairi: "Kairi" };
const steamOn = () => inGameDll() && !!cfg.steam_ok && cfg.conn !== "code";

function render() {
  const dll = inGameDll(), one = kh1();
  // KH1 sets these two for itself: KH2 (its classic mode) gets its own back
  if (one && !kh2Connection) kh2Connection = { role: cfg.role, local_mode: cfg.local_mode };
  if (!one && kh2Connection) { Object.assign(cfg, kh2Connection); kh2Connection = null; }
  if (dll) { cfg.role = character() === "sora" ? "host" : "join"; cfg.local_mode = false; }
  $$(".py-only").forEach((e) => e.classList.toggle("hidden", dll));
  $$(".dll-only").forEach((e) => e.classList.toggle("hidden", !dll || (one && e.classList.contains("kh2-only"))));
  $$(".kh1-only").forEach((e) => e.classList.toggle("hidden", !one));
  showMods();
  $$(".kh2-only:not(.dll-only)").forEach((e) => e.classList.toggle("hidden", one));
  $$("#segGame button").forEach((b) => b.classList.toggle("active", b.dataset.v === (one ? "kh1" : "kh2")));
  $("#eyebrow").textContent = (one ? "Kingdom Hearts Final Mix" : "Kingdom Hearts II Final Mix") + " \u00b7 Online Co-op";
  const steam = steamOn();
  $$(".steam-only").forEach((e) => e.classList.toggle("hidden", !steam));
  $$(".code-only").forEach((e) => e.classList.toggle("hidden", steam));
  $("#lobbyLabel").textContent = steam ? "Play together" : "Lobby";
  $$("#segHow button").forEach((b) => b.classList.toggle("active", b.dataset.v === (steam ? "steam" : "code")));
  const load = one ? "Load your save" : "Load your save with <b>LOAD (CO-OP)</b>";
  $("#steamSteps").innerHTML = (cfg.role === "join"
    ? ["Press <b>PLAY</b> and wait for the title screen",
       "Once your friend has loaded their save, right-click them in Steam and pick <b>Join Game</b>",
       load]
    : ["Press <b>PLAY</b>",
       load,
       "Your friend presses PLAY, then picks <b>Join Game</b> on you in Steam"]).map((t) => `<li>${t}</li>`).join("");
  $$(".char[data-char] small").forEach((e) => { e.textContent = dll ? e.dataset.dll : e.dataset.py; });
  $("#modeItem").textContent = dll ? "Use classic co-op (old)" : "Use in-game co-op (new)";
  $("#tagline").textContent = one ? "The host plays Sora, the friend plays Riku or Kairi. Share the story, fights, items and summons. Early version."
    : dll ? "The host plays Sora, the friend plays Roxas. Same world, same enemies, shared progress."
    : "Classic co-op. One plays Sora, the other plays Roxas.";
  $$(".char[data-char]").forEach((b) => b.classList.toggle("active", b.dataset.char === cfg.play_as));
  $$(".char[data-kh1]").forEach((b) => b.classList.toggle("active", b.dataset.kh1 === character()));
  $$("#segConn button").forEach((b) => b.classList.toggle("active", b.dataset.v === (cfg.local_mode ? "local" : "online")));
  $$("#segRole button").forEach((b) => b.classList.toggle("active", b.dataset.v === cfg.role));
  $$(".toggle input").forEach((i) => { i.checked = !!cfg[i.dataset.key]; });
  $("#adoptRow").classList.toggle("disabled", !(cfg.role === "join" && cfg.share));
  showVersion();
  if (newsFor !== cfg.game) loadNews();
}

// The other KH1 mods that only Nexus may hand out: the player downloads one there, the launcher picks it up
function showMods() {
  const mod = kh1() && last.mods;
  $("#modCard").classList.toggle("hidden", !mod);
  if (!mod) return;
  const busy = mod.done > 0;
  $("#modTitle").textContent = busy ? `Putting in ${mod.name}: ${Math.round(mod.done * 100)}%`
    : mod.waiting ? `Download ${mod.name}` : `Get ${mod.name}` + (mod.left > 1 ? ` (${mod.left} mods left)` : "");
  $("#modSub").textContent = mod.waiting
    ? "On Nexus: Manual download, then Slow download. Have it already? Choose the file."
    : mod.why;
  $("#modGet").textContent = mod.waiting ? "Open page" : "Get it";
  $("#modNo").textContent = mod.waiting ? "Cancel" : "No thanks";
  $("#modPick").classList.toggle("hidden", !mod.waiting);
  $("#modGet").disabled = $("#modNo").disabled = $("#modPick").disabled = busy;
}

// The version badge and the patch notes are the picked game's: KH1 and KH2 have their own releases
let newsFor = null, kh1Version = "";
function showVersion() {
  $("#ver").textContent = kh1() ? "KH1 " + (kh1Version || "not installed") : "v" + (cfg.version_txt || cfg.version).replace(/^v/, "");
}

$$(".char[data-char]").forEach((b) => b.addEventListener("click", () => set("play_as", b.dataset.char)));
$$(".char[data-kh1]").forEach((b) => b.addEventListener("click", () => set("play_as_kh1", b.dataset.kh1)));
$$("#segGame button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.v !== (cfg.game || "kh2")) set("game", b.dataset.v);
}));
$$("#segConn button").forEach((b) => b.addEventListener("click", () => set("local_mode", b.dataset.v === "local")));
$$("#segHow button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.v === "steam" && !cfg.steam_ok) { toast("Steam friends need the Steam version of the game"); return; }
  set("conn", b.dataset.v);
}));
$$("#segRole button").forEach((b) => b.addEventListener("click", () => set("role", b.dataset.v)));
$$(".toggle input").forEach((i) => i.addEventListener("change", () => set(i.dataset.key, i.checked)));
$$(".name-input").forEach((i) => i.addEventListener("input", () => {
  $$(".name-input").forEach((o) => { if (o !== i) o.value = i.value; });
  set("name", i.value);
}));
$("#codeInput").addEventListener("input", (e) => {
  e.target.value = e.target.value.toUpperCase().replace(/[^A-Z]/g, "");
  set("code", e.target.value);
});
$("#addrInput").addEventListener("input", (e) => set("address", e.target.value.trim()));

// ---------- actions ----------
const act = (name) => api && api.action(name);
$("#playBtn").addEventListener("click", () => {
  if (last.install && last.install.needed) { if (!last.install.busy) act("install"); return; }
  act(last.busy ? "stop" : "start");
});
$("#lobbyBtn").addEventListener("click", () => act("lobby"));
$("#readyBtn").addEventListener("click", () => act("ready"));
$("#leaveBtn").addEventListener("click", () => act("leave"));
$("#modGet").addEventListener("click", () => act("getmod"));
$("#modPick").addEventListener("click", () => act("pickmod"));
$("#modNo").addEventListener("click", () => act("nomod"));
$("#updateBtn").addEventListener("click", () => act("update"));
$("#pickFolder").addEventListener("click", () => act("folder"));
$("#moreBtn").addEventListener("click", (e) => { e.stopPropagation(); $("#moreMenu").classList.toggle("hidden"); });
document.addEventListener("click", () => $("#moreMenu").classList.add("hidden"));
$$("#moreMenu button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.act === "mode") {
    set("dll_mode", cfg.dll_mode === false);
    toast(cfg.dll_mode ? "In-game co-op (new)" : "Classic co-op (old): both players must use it");
    return;
  }
  if (b.dataset.act === "solo" && last.install && last.install.needed) { toast("Press INSTALL first"); return; }
  act(b.dataset.act);
  if (b.dataset.act !== "folder") show(b.dataset.act === "unpatch" ? "log" : "home");
}));
$("#copyBtn").addEventListener("click", () => {
  navigator.clipboard.writeText($("#codeDisplay").textContent).then(() => toast("Code copied"));
});
$("#copyLog").addEventListener("click", () => navigator.clipboard.writeText($("#log").textContent).then(() => toast("Log copied")));
$("#discordBtn").addEventListener("click", () => api.open_url(cfg.discord));
$("#discordCard").addEventListener("click", () => api.open_url(cfg.discord));
$("#githubBtn").addEventListener("click", () => api.open_url("https://github.com/" + cfg.repo));
$("#allNews").addEventListener("click", () => api.open_url("https://github.com/" + (kh1() ? cfg.kh1_repo : cfg.repo) + "/releases"));
$("#makeShortcut").addEventListener("click", async () => {
  toast((await api.make_shortcut()) ? "Shortcut added to your desktop" : "Couldn't make the shortcut");
});
$("#folderBtn").addEventListener("click", () => api.open_folder());
$("#minBtn").addEventListener("click", () => api.minimize());
$("#closeBtn").addEventListener("click", () => api.close());

// ---------- live state from Python ----------
function btn(el, w) {
  el.disabled = !!w.disabled;
  if (w.text) el.textContent = w.text;
}

function applyState(s) {
  last = s;
  if (s.game && s.game !== cfg.game && cfg.game === applyState.game) { cfg.game = s.game; render(); }   // (it said no)
  applyState.game = cfg.game;
  $$("#segGame button").forEach((b) => { b.disabled = s.busy || !!(s.install || {}).busy || !!s.start.disabled; });
  // play button
  const play = $("#playBtn");
  play.classList.toggle("stop", s.busy);
  $("#playText").textContent = s.busy ? "STOP" : "PLAY";
  play.disabled = s.busy ? s.stop.disabled : s.start.disabled;
  $("#statusText").textContent = s.status;
  $("#statusDot").className = "status-dot " + (s.connected ? "ok" : s.statusColor);
  // one-click install: INSTALL until everything the player needs is in place
  const inst = s.install || {};
  $("#installBar").classList.toggle("hidden", !inst.busy);
  if (inst.needed && !s.busy) {
    $("#playText").textContent = inst.busy ? "INSTALLING" : "INSTALL";
    play.disabled = !!inst.busy;
    if (inst.busy) {
      $("#statusText").textContent = inst.text + "  \u00b7  " + Math.round(inst.frac * 100) + "%";
      $("#statusDot").className = "status-dot warn";
      $("#installFill").style.width = Math.round(inst.frac * 100) + "%";
    } else if (inst.noGame) {
      $("#statusText").textContent = "Game not found: pick its folder in Settings";
    } else if (s.statusColor !== "err") {
      $("#statusText").textContent = kh1() ? "First time: INSTALL sets up OpenKH, which loads the co-op"
        : "First time: INSTALL sets up everything (OpenKH, the mods, the game files)";
    }
  }

  // lobby
  btn($("#lobbyBtn"), s.lobbyBtn);
  btn($("#readyBtn"), s.readyBtn);
  $("#leaveBtn").disabled = s.leaveBtn.disabled;
  const joining = cfg.role === "join";
  const online = !cfg.local_mode;
  $("#codeBox").classList.toggle("hidden", !(s.code && online && !joining) || steamOn());
  $("#codeDisplay").textContent = s.code || "";
  $("#codeInput").classList.toggle("hidden", !(online && joining && cfg.relay) || steamOn());
  $("#addrInput").classList.toggle("hidden", !(online && joining && !cfg.relay) || steamOn());
  $("#lobbySub").textContent = steamOn() ? "No codes: your friend joins you through Steam" : cfg.local_mode ? "Both games on this PC"
    : joining ? "Enter your friend's code, then Join" : "Host, then share the code";
  const pl = (el, text, fallback) => {
    el.querySelector(".pname").textContent = text || fallback;
    el.classList.toggle("here", !!text && !/not (in the lobby|joined)/.test(text));
    el.classList.toggle("ready", /\(ready\)/.test(text || ""));
  };
  pl($("#pMe"), s.lobbyMe, "You: " + (cfg.name || "Player") + " as " + NAMES[character()]);
  pl($("#pPeer"), s.lobbyPeer, "Friend: waiting for the lobby");
  const note = $("#lobbyNote");
  note.textContent = s.lobbyNote || (s.inLobby ? "" : "Both open the lobby, press Ready, and the game starts for both at once.");
  note.className = "note code-only " + (s.lobbyNote ? s.noteColor : "") + (steamOn() ? " hidden" : "");

  showMods();
  if (s.kh1Version !== undefined && s.kh1Version !== kh1Version) { kh1Version = s.kh1Version; showVersion(); }

  // update banner
  const ub = $("#updateBanner");
  ub.classList.toggle("hidden", !s.update.shown);
  if (s.update.shown) $("#updateText").textContent = s.update.text.replace(/^✦\s*/, "");
  $("#updateBtn").classList.toggle("hidden", !/click Install/.test(s.update.text));
  if (s.update.tag && s.update.tag !== newsTag) { newsTag = s.update.tag; loadNews(); }   // (its patch notes too)

  // log
  if (s.log.length) {
    const box = $("#log");
    const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
    box.textContent += s.log.map((l) => l[1]).join("\n") + "\n";
    logSeq = s.log[s.log.length - 1][0];
    if (box.textContent.length > 120000) box.textContent = box.textContent.slice(-90000);
    if (atEnd) box.scrollTop = box.scrollHeight;
  }
}

async function poll() {
  try { applyState(await api.state(logSeq)); } catch (e) { /* window closing */ }
  setTimeout(poll, 250);
}

function esc(t) { const d = document.createElement("div"); d.textContent = t; return d.innerHTML; }

// What changed in a release, from its GitHub text: [{ head, items }]. How to update or install, and the lines above the
// first list, are the same in every release: left out. No list at all: its first lines that aren't about versions.
function patchNotes(body) {
  const plain = (t) => t.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[*`]/g, "").trim();
  const out = [];
  let cur = { head: "", items: [] }, skip = false;
  const text = [];
  body.split(/\r?\n/).forEach((line) => {
    const h = line.match(/^#+\s*(.+)/), item = line.match(/^\s*[-*]\s+(.+)/);
    if (h) {
      skip = /^(update|updating|install|new here|good to know)/i.test(plain(h[1]));
      cur = { head: plain(h[1]), items: [] };
      if (!skip) out.push(cur);
    } else if (item && !skip) {
      if (!out.includes(cur)) out.push(cur);
      cur.items.push(plain(item[1]));
    } else if (line.trim() && !skip && !/both players need/i.test(line)) text.push(plain(line));
  });
  const lists = out.filter((s) => s.items.length);
  return lists.length ? lists : text.length ? [{ head: "", items: text.slice(0, 2) }] : [];
}

let newsTag = null;   // the update the news cards were last loaded for
async function loadNews() {
  const game = newsFor = cfg.game;
  const items = await api.news(game);
  if (game !== newsFor) return;   // (the other game was picked in the meantime)
  const box = $("#news");
  if (!items || !items.length) {
    box.innerHTML = `<div class="news-card"><h3>No patch notes yet</h3><p>Releases on GitHub show up here.</p></div>`;
    return;
  }
  box.innerHTML = "";
  items.forEach((n) => {
    const b = document.createElement("button");
    b.className = "news-card";
    const notes = patchNotes(n.body);
    const list = notes.map((s) => (s.head ? `<h4>${esc(s.head)}</h4>` : "") +
      `<ul>${s.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`).join("");
    b.innerHTML = `<div class="meta"><span class="tag">${esc(n.tag)}</span><span>${esc(n.date)}</span></div>
      <h3>${esc(n.title)}</h3>${list || "<p>See the release on GitHub.</p>"}`;
    b.addEventListener("click", () => api.open_url(n.url));
    box.appendChild(b);
  });
}

async function boot(a) {
  api = a;
  cfg = await api.init();
  $$(".name-input").forEach((i) => { i.value = cfg.name || ""; });
  $("#codeInput").value = (cfg.code || "").slice(0, 4);
  $("#addrInput").value = cfg.address || "";
  $("#gameDir").textContent = cfg.game_dir || "Not found: press Change and pick the game's folder";
  $("#about").textContent = `Two Become One ${cfg.version_txt || "v" + cfg.version} · KH1 and KH2 Final Mix co-op · github.com/${cfg.repo} (KH2, launcher) · github.com/${cfg.kh1_repo} (KH1) · Character portraits by xFenrir (Instagram)`;
  render();
  poll();
}

window.addEventListener("pywebviewready", () => boot(window.pywebview.api));

// Opened in a normal browser (designing the page): a stand-in API with sample data.
setTimeout(() => {
  if (api) return;
  const st = { status: "Ready to play", statusColor: "info", busy: false, connected: false,
    start: {}, stop: { disabled: true }, echo: {}, lobbyBtn: { text: "Host lobby" }, readyBtn: { text: "Ready", disabled: true },
    leaveBtn: { disabled: true }, inLobby: false, code: "", lobbyMe: "", lobbyPeer: "", lobbyNote: "", noteColor: "info",
    update: { shown: false, text: "" }, log: [[1, "Two Become One launcher (preview)"]] };
  boot({
    init: async () => ({ game: "kh2", play_as_kh1: "sora", play_as: "sora", role: "host", local_mode: false, code: "", address: "", name: "Nitro", run: "new",
      share: true, adopt: true, enemy_sync: true, travel_together: false, dll_mode: true, dll_twin: true, dll_auto_limit: true, dll_diag: false,
    dll_achievements: false, dll_dev_logs: true, hud: true, check_updates: true, kh1_camera: true, version: "1.0.0",
      version_txt: "", relay: true, discord: "", repo: "Nitro1417/Two-Become-One-KH2-Multiplayer", kh1_repo: "Nitro1417/Two-Become-One-KH1-Multiplayer", game_dir: "" }),
    state: async () => { const s = { ...st }; st.log = []; return s; },
    set: () => {}, action: () => {}, news: async () => [], open_url: () => {}, open_folder: () => {}, minimize: () => {}, close: () => {},
  });
}, 1500);
