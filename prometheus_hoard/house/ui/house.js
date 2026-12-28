// The watch page: how everything is, what waits for a person, what has to be true before leaving, and the copies.
//   mount(element, {lang, call, query}) -> {close(), refresh(), setLang(lang)}
// `call(tool, args)` runs a tool of Prometheus; without it, it talks to the Prometheus that served this file. `query` carries what a notice on the phone
// opens: aviso and hacer (a button of the notice), or prueba. No dependencies and no build: the Hub can load this same file.
const ES = {
  now: "Ahora", ready: "Antes de irte", copies: "Copias", settings: "Ajustes", loading: "Leyendo las Sparks", err: "Prometheus no contesta", retry: "Reintentar", seen_at: "Sin conexión. Así estaba {t}",
  waits1: "Una cosa te espera", waits: "{n} cosas te esperan", well: "Todo bien", off: "La vigilancia está apagada", turn_on: "Encender", held: "En pausa hasta {t}", held_why: "{w}, hasta {t}", resume: "Seguir vigilando",
  model: "Modelo", m_ok: "Contesta en {s} s", m_busy: "Contesta a otros", m_bad: "No contesta bien", m_loading: "Se está cargando", m_changing: "Las Sparks cambian de uso", m_workshop: "Las Sparks están en taller", m_none: "Ninguno cargado", m_unknown: "Aún no se le ha preguntado", asked: "Preguntado {t}",
  a_ok: "Funciona", a_bad: "No funciona", a_wait: "Arrancando", a_mend: "Se está reiniciando", asleep: "En reposo", ms: "{n} ms", s_off: "No contesta", deg: "{a} °C", board: "placa {b} °C", disk: "{f} libres", days: "se llena en {d} días", brake: "Frenada a {m} MHz", brake_p: "Frenada, con {n} trabajos en pausa", brake_off: "Sin freno", 
  log: "Qué ha pasado", log_none: "Nada desde que vigila", today: "Hoy", yesterday: "Ayer", doing: "En marcha", done_ok: "Hecho", failed: "No ha salido: {e}", done: "Ya está", sure: "¿Seguro?", cancel: "Cancelar", go: "Seguir",
  r_ok: "Puedes irte", r_left1: "Falta una cosa", r_left: "Faltan {n} cosas", r_again: "Medir otra vez", test: "Mandar prueba", test_sent: "Enviada a {p}. Tócala en el móvil", test_fail: "No se ha podido enviar: {e}", test_seen: "La prueba ha llegado y se ha abierto desde aquí", copy: "Copiar ahora", install: "Poner",
  c_last: "Última copia, {t}, en la {k}", c_none: "Aún no hay ninguna copia", c_run: "Copiando", c_app: "App", c_night: "Hecha", c_size: "Datos", c_sent: "Viajó", c_state: "Restaurable", c_yes: "Comprobada", c_no: "No", c_hurt: "{p} ya estaba dañada", c_left: "Sin poder leer: {p}", c_back: "Volver", c_all: "Todas las noches", c_ask: "{a} vuelve a como estaba {t}. Se para un momento y lo de ahora se guarda aparte.", c_restoring: "Volviendo a la copia. Sigue en Modelos, Trabajos",
  st_mode: "Avisos", mode_auto: "Automático", mode_away: "Al móvil", mode_home: "En casa", st_report: "Parte del día", rep_away: "Si estoy fuera", rep_always: "Siempre", rep_never: "Nunca", st_at: "Hora", st_copy: "Copia de cada noche", st_ask: "Preguntar al modelo cada", min: "min", st_watch: "Vigilar", st_keep: "Noches que se guardan", saved: "Guardado", st_programs: "Programas en las Sparks", st_brake: "Frenar antes de apagarse por calor", st_brakes: "Freno en {b}", st_looks: "Vigías en {l}", none: "ninguna", put: "Poner o actualizar", put_done: "Puestos", take: "Quitar", ago_now: "ahora mismo", ago: "hace {t}", at: "a las {t}",
  pc_ok: "Se puede entrar", pc_ill: "Encendido, pero no deja entrar", pc_off: "Apagado, suspendido o sin red", pc_lost: "Sin red aquí: no se puede saber", pc_unknown: "Aún no ha contestado", pc_seen: "Visto {t}", pc_film: "vídeo en {n} ms", pc_wake: "Encenderlo", pc_hand: "Arrancar su control", pc_restart: "Reiniciar Windows", pc_ask: "Windows se cierra y vuelve a arrancar. Lo que no esté guardado se pierde.", pc_woken: "Señal enviada. Si hay cable, arranca en uno o dos minutos", pc_ordered: "Orden dejada. La recoge en menos de un minuto", pc_deaf: "Orden dejada, pero su vigilante no da señales", pc_waits: "Orden pendiente", pc_take: "Órdenes para el {p}", st_pc: "Dirección del PC", st_pc_name: "Cómo llamarlo",
  rl: "Relevo", rl_set: "Preparar", rl_try: "Ensayar", rl_go: "Pasar a la {s}", rl_back: "Volver a la {s}", rl_copy: "Copia de {t}", rl_no: "Sin copia todavía", rl_off: "No contesta", rl_has: "Tiene Faustus y Hermes", rl_tried: "Ensayo correcto, {t}", rl_bad: "El ensayo falló, {t}", rl_well: "Ha arrancado en {s} s con {n} bases sanas", rl_ask: "Faustus y Hermes se paran alrededor de un minuto y siguen en la {s}. No se pierde nada.", rl_wait: "En marcha. Tarda uno o dos minutos",
  rl_door: "Dirección para el móvil", rl_doors: "Abre cada enlace una vez y acepta. Desde entonces el móvil entra en Faustus y Hermes aunque la {h} esté apagada.", rl_accept: "Aceptar la {s}", rl_give: "Dársela", rl_opens: "Falta que aceptes los enlaces", rl_has_door: "El móvil entra en {u}", rl_doored: "Las Sparks de relevo ya tienen dirección",
};
const EN = {
  now: "Now", ready: "Before leaving", copies: "Copies", settings: "Settings", loading: "Reading the Sparks", err: "Prometheus does not answer", retry: "Try again", seen_at: "Offline. This is how it was {t}",
  waits1: "One thing waits for you", waits: "{n} things wait for you", well: "All well", off: "The watch is off", turn_on: "Turn on", held: "Paused until {t}", held_why: "{w}, until {t}", resume: "Watch again",
  model: "Model", m_ok: "Answers in {s} s", m_busy: "Answering others", m_bad: "Does not answer well", m_loading: "Loading", m_changing: "The Sparks are changing their use", m_workshop: "The Sparks are a workshop", m_none: "None loaded", m_unknown: "Not asked yet", asked: "Asked {t}",
  a_ok: "Works", a_bad: "Does not work", a_wait: "Starting", a_mend: "Restarting", asleep: "Idle", ms: "{n} ms", s_off: "Does not answer", deg: "{a} °C", board: "board {b} °C", disk: "{f} free", days: "full in {d} days", brake: "Slowed to {m} MHz", brake_p: "Slowed, {n} jobs paused", brake_off: "No brake",
  log: "What happened", log_none: "Nothing since it watches", today: "Today", yesterday: "Yesterday", doing: "Under way", done_ok: "Done", failed: "It did not work: {e}", done: "Dismiss", sure: "Sure?", cancel: "Cancel", go: "Go on",
  r_ok: "You can leave", r_left1: "One thing left", r_left: "{n} things left", r_again: "Measure again", test: "Send a test", test_sent: "Sent to {p}. Tap it on the phone", test_fail: "It could not be sent: {e}", test_seen: "The test arrived and opened from here", copy: "Copy now", install: "Install",
  c_last: "Last copy, {t}, on {k}", c_none: "There is no copy yet", c_run: "Copying", c_app: "App", c_night: "Made", c_size: "Data", c_sent: "Sent", c_state: "Restorable", c_yes: "Proved", c_no: "No", c_hurt: "{p} was already damaged", c_left: "Could not be read: {p}", c_back: "Go back", c_all: "Every night", c_ask: "{a} goes back to how it was {t}. It stops for a moment and what there is now is set aside.", c_restoring: "Going back to the copy. Follow it in Models, Jobs",
  st_mode: "Notices", mode_auto: "Automatic", mode_away: "To the phone", mode_home: "At home", st_report: "Line of the day", rep_away: "When away", rep_always: "Always", rep_never: "Never", st_at: "Time", st_copy: "Copy every night", st_ask: "Ask the model every", min: "min", st_watch: "Watch", st_keep: "Nights kept", saved: "Saved", st_programs: "Programs on the Sparks", st_brake: "Slow down before the heat turns them off", st_brakes: "Brake on {b}", st_looks: "Lookouts on {l}", none: "none", put: "Install or update", put_done: "Installed", take: "Remove", ago_now: "just now", ago: "{t} ago", at: "at {t}",
  pc_ok: "There is a way in", pc_ill: "On, but it lets nobody in", pc_off: "Off, asleep or without a network", pc_lost: "No network here: it cannot be known", pc_unknown: "It has not answered yet", pc_seen: "Seen {t}", pc_film: "video in {n} ms", pc_wake: "Switch it on", pc_hand: "Start its control again", pc_restart: "Restart Windows", pc_ask: "Windows closes and starts again. What is not saved is lost.", pc_woken: "Signal sent. With a cable it starts in a minute or two", pc_ordered: "Order left. It takes it within a minute", pc_deaf: "Order left, but its watch gives no sign", pc_waits: "Order waiting", pc_take: "Orders for the {p}", st_pc: "Address of the PC", st_pc_name: "What to call it",
  rl: "Relay", rl_set: "Set up", rl_try: "Rehearse", rl_go: "Move to {s}", rl_back: "Back to {s}", rl_copy: "Copy from {t}", rl_no: "No copy yet", rl_off: "Does not answer", rl_has: "Has Faustus and Hermes", rl_tried: "Rehearsed, {t}", rl_bad: "The rehearsal failed, {t}", rl_well: "It started in {s} s with {n} sound databases", rl_ask: "Faustus and Hermes stop for about a minute and go on in {s}. Nothing is lost.", rl_wait: "Under way. It takes a minute or two",
  rl_door: "Address for the phone", rl_doors: "Open each link once and accept. From then on the phone reaches Faustus and Hermes even with {h} off.", rl_accept: "Accept {s}", rl_give: "Give it one", rl_opens: "The links wait for you to accept", rl_has_door: "The phone opens {u}", rl_doored: "The Sparks in line already have an address",
};
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const KEEP = "hoard-house-last";

export function mount(root, { lang = "es", call, query } = {}) {
  let pcOpen = false, T = lang === "en" ? EN : ES, st = null, ready = null, nights = null, relay = null, doors = null, tab = "now", error = "", offline = null, ask = null, toast = null, timer = 0, closed = false, busy = "", shown = "";
  root.classList.add("vg");
  const w = (k, v = {}) => (T[k] ?? k).replace(/\{(\w+)\}/g, (_, n) => v[n] ?? "");
  const pick = (t) => (t && typeof t === "object" ? t[lang] || t.es || "" : t || "");
  const num = (n, d = 1) => Number(n || 0).toLocaleString(lang === "en" ? "en-GB" : "es-ES", { maximumFractionDigits: d, minimumFractionDigits: d });
  const bytes = (n) => (n >= 1e12 ? `${num(n / 1e12)} TB` : n >= 1e10 ? `${num(n / 1e9, 0)} GB` : n >= 1e9 ? `${num(n / 1e9)} GB` : n >= 1e6 ? `${num(n / 1e6, 0)} MB` : `${num((n || 0) / 1e3, 0)} kB`);
  const clock = (t) => new Date(t * 1000).toLocaleTimeString(lang === "en" ? "en-GB" : "es-ES", { hour: "2-digit", minute: "2-digit" });
  const dayOf = (t) => { const a = new Date(t * 1000), b = new Date(), d = Math.round((new Date(b.toDateString()) - new Date(a.toDateString())) / 864e5); return d === 0 ? w("today") : d === 1 ? w("yesterday") : a.toLocaleDateString(lang === "en" ? "en-GB" : "es-ES", { weekday: "short", day: "numeric", month: "short" }); };
  const when = (t) => { const d = dayOf(t); return d === w("today") ? w("at", { t: clock(t) }) : `${d.toLowerCase()} ${clock(t)}`; };
  const ago = (t) => { const s = Math.max(0, (st?.now || Date.now() / 1000) - t); return s < 90 ? w("ago_now") : w("ago", { t: s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d` }); };
  const nameOf = (id) => st?.sparks.find((x) => x.id === id)?.name || id;

  const run = call || (async (name, args = {}) => {
    const r = await fetch("/api/ui/call", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, arguments: args }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(d.error || `HTTP ${r.status}`), d);
    return r.headers.get("X-Prometheus-Kept") ? { ...d, kept: true } : d;      // with no network the page's worker answers with the last reading
  });

  async function refresh() {
    clearTimeout(timer);
    try {
      [st, relay] = await Promise.all([run("house_status"), run("relay_status").catch(() => relay)]);
      error = ""; offline = st.kept || Date.now() / 1000 - st.now > 90 ? st.now : null;
      try { localStorage.setItem(KEEP, JSON.stringify(st)); } catch { /* a private window keeps nothing */ }
    } catch (e) {
      if (!st) { try { st = JSON.parse(localStorage.getItem(KEEP) || "null"); } catch { st = null; } }
      offline = st ? st.now : null;
      error = e.message;
    }
    if (closed) return;
    paint();
    const quick = st && !error && (st.copy.running || st.model.state === "loading" || st.notices.some((n) => n.doing?.state === "running") || st.apps.some((a) => a.mending));
    timer = setTimeout(refresh, document.hidden ? 60000 : quick ? 2500 : 15000);
  }
  const measure = async () => { ready = null; paint(); try { ready = await run("house_ready"); } catch (e) { say(e.message, true); } paint(); };
  const readNights = async () => { try { nights = await run("house_copies"); } catch (e) { say(e.message, true); } paint(); };
  function say(text, bad) { toast = { text, bad }; paint(); clearTimeout(say.t); say.t = setTimeout(() => { toast = null; paint(); }, 6000); }

  // ------------------------------------------------------------------ what each part shows
  const row = (name, state, right, tone = "", extra = "") => `<div class="vg-fila"${tone ? ` data-t="${tone}"` : ""}><b>${esc(name)}</b><span>${esc(state)}</span><small>${right.filter(Boolean).map((x) => `<i>${esc(x)}</i>`).join("")}</small>${extra}</div>`;

  function notice(n) {
    const d = n.doing, on = d?.state === "running";
    const keys = n.actions.map((a, i) => a.url ? `<a class="h-btn${i ? "" : " h-btn-1"}" href="${esc(a.url)}" target="_blank" rel="noreferrer">${esc(pick(a.label))}</a>`
      : `<button class="h-btn${i ? "" : " h-btn-1"}" data-act="${esc(n.id)}:${esc(a.id)}"${on ? ' disabled aria-busy="true"' : ""}>${esc(pick(a.label))}</button>`).join("");
    return `<article class="vg-aviso" id="aviso-${esc(n.id)}"><div><b>${esc(pick(n.title))}</b><time>${esc(when(n.t))}</time></div><p>${esc(pick(n.body))}</p>
      ${on ? `<p class="vg-va" role="status">${esc(d.line || w("doing"))}</p>` : d?.state === "failed" ? `<p class="vg-mal" role="status">${esc(w("failed", { e: d.error }))}</p>` : ""}
      <div class="vg-teclas">${keys}<button class="h-btn h-btn-0" data-act="${esc(n.id)}:done"${on ? " disabled" : ""}>${w("done")}</button></div></article>`;
  }

  function modelRow() {
    const m = st.model, a = m.asked, text = m.state === "ok" ? w("m_ok", { s: num(a?.seconds) }) : m.state === "loading" ? pick(m.doing) || w("m_loading") : w(`m_${m.state}`);
    return row(m.title ? m.title.split(" · ")[0] : w("model"), text, [a && w("asked", { t: ago(a.at) })], m.state === "bad" ? "x" : m.state === "loading" ? "on" : "");
  }
  const appRow = (a) => row(a.name, a.mending ? w("a_mend") : a.asleep ? w("asleep") : w(`a_${a.state}`), [a.ms != null && a.state === "ok" && w("ms", { n: a.ms }), nameOf(a.node)], a.state === "bad" ? "x" : a.state === "wait" || a.mending ? "on" : "");
  function sparkRow(s) {
    const b = s.brake, slow = b?.on && b.level > 0;
    return row(s.name, !s.online ? w("s_off") : slow ? (b.paused ? w("brake_p", { n: b.paused }) : w("brake", { m: b.gpu_mhz })) : w("a_ok"),
      s.online ? [s.temp_c != null && w("deg", { a: Math.round(s.temp_c) }), s.board_c != null && w("board", { b: Math.round(s.board_c) }), s.disk && (s.disk.days != null && s.disk.days < 14 ? w("days", { d: Math.round(s.disk.days) }) : w("disk", { f: bytes(s.disk.free) }))] : [], !s.online ? "x" : slow ? "on" : "");
  }

  function logList() {
    if (!st.log.length) return `<p class="vg-nada">${w("log_none")}</p>`;
    let day = "";
    return `<ol class="vg-log">${st.log.slice(0, 40).map((h) => { const d = dayOf(h.t), head = d === day ? "" : `<li class="vg-dia">${esc(d)}</li>`; day = d; return `${head}<li><time>${clock(h.t)}</time><span>${esc(pick(h.text).replace(/ (a las|at|el \S+ a las|on \S+ at) \d\d:\d\d/, ""))}</span></li>`; }).join("")}</ol>`;
  }

  // The PC somebody handles from far away. Its orders are under the line, folded: they are for the day something is wrong.
  function pcRow() {
    const p = st.pc;
    if (!p) return "";
    const key = (what, text) => `<button class="h-btn h-btn-s" data-pc="${what}"${busy === `pc-${what}` ? ' disabled aria-busy="true"' : ""}>${esc(text)}</button>`;
    const keys = `${p.wakes.length && p.state !== "ok" ? key("wake", w("pc_wake")) : ""}${p.orders ? key("hand", w("pc_hand")) + key("restart", w("pc_restart")) : ""}`;
    return row(p.name, w(`pc_${p.state}`), [p.order && !p.order.taken && w("pc_waits"), p.state === "ok" ? p.film && w("pc_film", { n: p.film.ms }) : p.seen && w("pc_seen", { t: ago(p.seen) }), p.state === "ok" && w("ms", { n: p.ms })], ["ill", "off"].includes(p.state) ? "x" : "")
      + (keys ? `<details class="vg-pc"${pcOpen || p.state === "ill" || p.state === "off" ? " open" : ""}><summary>${esc(w("pc_take", { p: p.name }))}</summary><div class="vg-teclas">${keys}</div></details>` : "");
  }

  const viewNow = () => `${st.notices.map(notice).join("")}
    <section>${pcRow()}${modelRow()}${st.apps.map(appRow).join("")}${relay?.installed ? row(w("rl"), pick(relay.sentence), []) : ""}</section><section>${st.sparks.map(sparkRow).join("")}</section>
    <section><h2>${w("log")}</h2>${logList()}</section>`;

  function viewReady() {
    if (!ready) return `<p class="vg-nada" role="status">${w("loading")}</p>`;
    const keys = { phone_test: w("test"), copy: w("copy"), install: w("install"), relay_install: w("rl_set"), relay_address: w("rl_give") };
    return `<section><div class="vg-cab"><h2>${ready.left ? w(ready.left === 1 ? "r_left1" : "r_left", { n: ready.left }) : w("r_ok")}</h2><button class="h-btn h-btn-0 h-btn-s" data-do="measure">${w("r_again")}</button></div>
      ${doorLinks()}<ul class="vg-lista">${ready.rows.map((r) => `<li data-ok="${r.ok === null ? "q" : r.ok}"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="${r.ok ? "M3 8.500l3.200 3.200L13 4.800" : r.ok === null ? "M4 8h8" : "M4.500 4.500l7 7M11.500 4.500l-7 7"}"/></svg>
        <div><b>${esc(pick(r.text))}</b>${r.fix ? `<span>${esc(pick(r.fix))}</span>` : ""}</div>${r.act ? `<button class="h-btn" data-do="${r.act}"${busy === r.act || (r.act === "copy" && st.copy.running) ? ' disabled aria-busy="true"' : ""}>${r.act === "copy" && st.copy.running ? w("c_run") : keys[r.act]}</button>` : ""}</li>`).join("")}</ul></section>`;
  }

  // The link that makes a Spark in line one more device of the person's private network: only they can open it.
  const doorLinks = () => doors?.length ? `<div class="vg-puertas"><p>${esc(w("rl_doors", { h: relay?.home_name || "" }))}</p>${doors.map((d) => `<a class="h-btn" href="${esc(d.open)}" target="_blank" rel="noopener">${esc(w("rl_accept", { s: d.name }))}</a>`).join("")}</div>` : "";

  function viewRelay() {
    if (!relay) return "";
    const bare = relay.installed && relay.sparks.some((s) => s.role === "stand" && s.on && !s.address);
    const away = relay.installed && relay.holder && relay.holder !== relay.home_name, first = relay.sparks?.find((s) => s.role === "stand" && s.behind_s != null);
    const age = (s) => s < 120 ? w("ago", { t: `${s} s` }) : ago((st?.now || Date.now() / 1000) - s);
    const state = (s) => !s.on ? w("rl_off") : s.name === relay.holder ? w("rl_has") : s.role === "stand" ? (s.behind_s != null ? w("rl_copy", { t: age(s.behind_s) }) : w("rl_no")) : w("a_ok");
    const key = (what, text, main) => `<button class="h-btn${main ? "" : " h-btn-0"}" data-do="${what}"${busy === what ? ' disabled aria-busy="true"' : ""}>${esc(text)}</button>`;
    return `<section><div class="vg-cab vg-relevo"><h2>${esc(pick(relay.sentence))}</h2>${!relay.installed ? key("relay_install", w("rl_set"), 1) : away ? key("relay_back", w("rl_back", { s: relay.home_name }), 1) : first ? key("relay_rehearse", w("rl_try"), 1) + key("relay_move", w("rl_go", { s: first.name })) : ""}${bare && !doors?.length ? key("relay_address", w("rl_door")) : ""}</div>${doorLinks()}
      ${relay.installed ? `<ul class="vg-copias">${relay.sparks.filter((s) => s.role !== "witness").map((s) => `<li><div><b>${esc(s.name)}</b><span>${esc(state(s))}</span>${s.address ? `<span>${esc(w("rl_has_door", { u: s.address.replace("https://", "") }))}</span>` : ""}</div><small><i>${s.tried ? esc(w(s.tried_ok ? "rl_tried" : "rl_bad", { t: when(s.tried) })) : ""}</i></small></li>`).join("")}</ul>` : ""}</section>`;
  }

  function viewCopies() {
    const c = st.copy, line = c.good ? w("c_last", { t: when(c.good), k: c.keeper }) : w("c_none");
    const state = (a) => a.error ? `<span class="vg-mal">${esc(a.error)}</span>` : a.hurt?.length ? `<span class="vg-mal">${esc(w("c_hurt", { p: a.hurt.join(", ") }))}</span>` : a.proof?.ok && a.bad?.length ? `<span class="vg-mal">${esc(w("c_left", { p: a.bad.slice(0, 3).map((b) => b.p).join(", ") + (a.bad.length > 3 ? ` +${a.bad.length - 3}` : "") }))}</span>` : a.proof?.ok ? w("c_yes") : `<span class="vg-mal">${w("c_no")}</span>`;
    const stamp = (s) => s ? Date.parse(`${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}T${s.slice(9, 11)}:${s.slice(11, 13)}:00`) / 1000 : 0;
    const line2 = (a, made) => `<li><div><b>${esc((a.title || a.app).replace("'s Hoard", ""))}</b><span>${state(a)}</span></div><small><i>${made ? esc(when(made)) : ""}</i><i>${a.bytes ? bytes(a.bytes) : ""}</i></small>${a.proof?.ok && a.app !== "prometheus" ? `<button class="h-btn h-btn-s" data-back="${esc(a.app)}:${esc(a.stamp)}:${made}">${w("c_back")}</button>` : ""}</li>`;
    const all = nights ? nights.copies.map((x) => line2({ ...x, title: c.apps.find((a) => a.app === x.app)?.title || x.app }, x.made)).join("") : "";
    return `${viewRelay()}<section><div class="vg-cab"><h2>${esc(line)}</h2><button class="h-btn" data-do="copy"${c.running ? ' disabled aria-busy="true"' : ""}>${c.running ? w("c_run") : w("copy")}</button></div>
      <ul class="vg-copias">${nights ? all : c.apps.map((a) => line2(a, stamp(a.stamp))).join("")}</ul>${nights || !c.good ? "" : `<button class="h-btn h-btn-0 h-btn-s" data-do="nights">${w("c_all")}</button>`}</section>`;
  }

  function viewSettings() {
    const seg = (key, value, options) => `<div class="h-seg" role="group" aria-label="${esc(key)}">${options.map(([v, l]) => `<button data-set="${key}=${v}" aria-pressed="${v === value}">${esc(l)}</button>`).join("")}</div>`;
    const s = viewSettings.data;
    if (!s) return `<p class="vg-nada" role="status">${w("loading")}</p>`;
    const names = (ids) => ids.map(nameOf).join(", ") || w("none");
    return `<section class="vg-ajustes">
      <label><span>${w("st_watch")}</span><input type="checkbox" class="h-int" data-check="house_watch"${s.house_watch ? " checked" : ""}></label>
      <div><span>${w("st_mode")}</span>${seg("house_mode", s.house_mode, [["auto", w("mode_auto")], ["away", w("mode_away")], ["home", w("mode_home")]])}</div>
      <div><span>${w("st_report")}</span>${seg("house_report", s.house_report, [["away", w("rep_away")], ["always", w("rep_always")], ["never", w("rep_never")]])}<input type="time" class="h-campo" aria-label="${w("st_at")}" data-field="house_report_at" value="${esc(s.house_report_at)}"></div>
      <div><span>${w("st_copy")}</span><input type="checkbox" class="h-int" aria-label="${w("st_copy")}" data-check="house_copy"${s.house_copy ? " checked" : ""}><input type="time" class="h-campo" aria-label="${w("st_at")}" data-field="house_copy_at" value="${esc(s.house_copy_at)}"></div>
      <label><span>${w("st_keep")}</span><input type="number" class="h-campo" min="1" max="60" data-field="house_copy_keep" value="${esc(s.house_copy_keep)}"></label>
      <label><span>${w("st_ask")}</span><input type="number" class="h-campo" min="2" max="240" data-field="house_ask_min" value="${esc(s.house_ask_min)}"><em>${w("min")}</em></label>
      <label><span>${w("st_brake")}</span><input type="checkbox" class="h-int" data-check="house_brake"${s.house_brake ? " checked" : ""}></label>
      <label><span>${w("st_pc")}</span><input type="url" class="h-campo vg-ancho" data-field="house_pc_url" placeholder="https://" value="${esc(s.house_pc_url)}"></label>
      ${s.house_pc_url ? `<label><span>${w("st_pc_name")}</span><input type="text" class="h-campo" maxlength="40" data-field="house_pc_name" value="${esc(s.house_pc_name)}"></label>` : ""}
      <div><span>${w("st_programs")}</span><p>${esc(w("st_brakes", { b: names(st.brakes) }))}<br>${esc(w("st_looks", { l: names(st.lookouts) }))}</p><button class="h-btn h-btn-s" data-do="install"${busy === "install" ? ' disabled aria-busy="true"' : ""}>${w("put")}</button>${st.brakes.length ? `<button class="h-btn h-btn-0 h-btn-s" data-do="uninstall">${w("take")}</button>` : ""}</div>
    </section>`;
  }

  function paint() {
    if (closed) return;
    let html;
    if (!st) html = error ? `<div class="h-vacio vg-vacio"><b>${w("err")}</b><button class="h-btn" data-do="again">${w("retry")}</button></div>` : `<p class="vg-nada" role="status">${w("loading")}</p>`;
    else {
      const n = st.notices.length, line = pick(st.report.today.text);
      const head = !st.watching ? w("off") : st.hold ? (st.hold.why ? w("held_why", { w: st.hold.why, t: clock(st.hold.until) }) : w("held", { t: clock(st.hold.until) })) : n ? w(n === 1 ? "waits1" : "waits", { n }) : w("well");
      const key = !st.watching ? `<button class="h-btn h-btn-1" data-set="house_watch=true">${w("turn_on")}</button>` : st.hold ? `<button class="h-btn" data-do="resume">${w("resume")}</button>` : "";
      const clean = line.replace(/^(Todo bien|All well)[:.]\s*/, "").replace(/^(Pendiente|Pending): [^.]*\.\s*/, "");
      html = `<header class="vg-mando"${n ? ' data-t="x"' : ""}><div><h1>${esc(head)}</h1>${offline ? `<p class="vg-mal" role="status">${esc(w("seen_at", { t: when(offline) }))}</p>` : clean ? `<p>${esc(clean[0].toUpperCase() + clean.slice(1))}</p>` : ""}</div>${key}</header>
        <div class="h-tabs vg-tabs" role="tablist">${["now", "ready", "copies", "settings"].map((k) => `<button role="tab" data-tab="${k}" aria-selected="${tab === k}">${w(k)}</button>`).join("")}</div>
        <div class="vg-cuerpo" role="tabpanel">${{ now: viewNow, ready: viewReady, copies: viewCopies, settings: viewSettings }[tab]()}</div>`;
    }
    if (ask) html += `<div class="h-velo vg-velo" data-do="no"></div><div class="h-dialogo h-suelto vg-dialogo" role="dialog" aria-modal="true" aria-label="${esc(ask.title)}"><h2>${esc(ask.title)}</h2><p>${esc(ask.text)}</p><div class="h-pie"><button class="h-btn" data-do="no">${w("cancel")}</button><button class="h-btn h-btn-1" data-do="yes">${esc(ask.yes)}</button></div></div>`;
    if (toast) html += `<div class="h-toast h-suelto vg-toast" role="status"${toast.bad ? ' data-t="x"' : ""}>${esc(toast.text)}</div>`;
    if (html === shown) return;
    const at = document.activeElement, mark = root.contains(at) ? ["data-tab", "data-act", "data-do", "data-set", "data-field", "data-check", "data-back", "data-pc"].map((k) => at.getAttribute(k) && `[${k}="${CSS.escape(at.getAttribute(k))}"]`).find(Boolean) : "";
    if (at?.matches?.("input:not([type=checkbox])") && root.contains(at) && !ask) return;      // somebody is typing
    shown = html;
    root.innerHTML = html;
    const next = ask ? '[data-do="yes"]' : mark;
    if (next) root.querySelector(next)?.focus({ preventScroll: true });
  }

  // ------------------------------------------------------------------ what can be pressed
  function confirm(title, text, yes, then) { ask = { title, text, yes, then }; paint(); }
  async function press(id, action) {
    const n = st.notices.find((x) => x.id === id), a = n?.actions.find((x) => x.id === action);
    const go = async () => { try { await run("house_act", { notice: id, action }); } catch (e) { say(e.message, true); } refresh(); };
    if (a?.ask) confirm(pick(a.label), pick(a.ask), pick(a.label), go); else await go();
  }
  async function set(changes) {
    try { viewSettings.data = await run("settings_set", changes); say(w("saved")); } catch (e) { say(e.message, true); }
    refresh();
  }
  const relays = async (what, args, done) => { busy = what; paint(); try { const r = await run(what, args); say(done(r), r.ok === false); } catch (e) { say(e.message, true); } busy = ""; await refresh(); if (tab === "ready") measure(); };
  const does = {
    relay_install: () => relays("relay_install", {}, () => w("put_done")),
    relay_rehearse: () => relays("relay_rehearse", {}, (r) => r.ok ? w("rl_well", { s: Math.round(r.seconds), n: r.databases }) : w("failed", { e: r.why || r.damaged?.join(", ") || Object.values(r.apps || {}).map((a) => a.why).filter(Boolean).join(", ") })),
    relay_move() { const s = relay.sparks.find((x) => x.role === "stand" && x.behind_s != null); confirm(w("rl_go", { s: s.name }), w("rl_ask", { s: s.name }), w("go"), () => relays("relay_move", { to: s.id, confirm: true }, () => w("rl_wait"))); },
    relay_back: () => confirm(w("rl_back", { s: relay.home_name }), w("rl_ask", { s: relay.home_name }), w("go"), () => relays("relay_back", {}, () => w("rl_wait"))),
    relay_address: () => relays("relay_address", {}, (r) => { doors = r.sparks.filter((s) => /^https:/.test(s.open || "")); const bad = r.sparks.find((s) => s.error); return bad ? w("failed", { e: bad.error }) : doors.length ? w("rl_opens") : w("rl_doored"); }),
    again: refresh, measure, nights: readNights,
    no() { ask = null; paint(); },
    yes() { const then = ask?.then; ask = null; paint(); then?.(); },
    resume: async () => { await run("house_hold", { minutes: 0 }).catch((e) => say(e.message, true)); refresh(); },
    copy: async () => { try { await run("house_copy_now"); } catch (e) { say(e.message, true); } await refresh(); },
    phone_test: async () => { busy = "phone_test"; paint(); try { const r = await run("house_phone_test"); say(r.ok ? w("test_sent", { p: r.phones.join(", ") }) : w("test_fail", { e: r.error }), !r.ok); } catch (e) { say(e.message, true); } busy = ""; paint(); },
    install: async () => { busy = "install"; paint(); try { const r = await run("house_install"); say(r.ok ? w("put_done") : Object.values(r.failed).join(" "), !r.ok); } catch (e) { say(e.message, true); } busy = ""; await refresh(); if (tab === "ready") measure(); },
    uninstall: () => confirm(w("take"), w("st_programs"), w("take"), async () => { await run("house_uninstall").catch((e) => say(e.message, true)); refresh(); }),
  };
  function click(e) {
    const el = e.target.closest("[data-tab],[data-act],[data-do],[data-set],[data-back],[data-pc]");
    if (!el || el.disabled) return;
    const d = el.dataset;
    if (d.tab) open(d.tab);
    else if (d.pc) {
      const go = async () => { busy = `pc-${d.pc}`; paint(); try { const r = await run("house_pc_order", { what: d.pc, confirm: true }); say(w(d.pc === "wake" ? "pc_woken" : r.heard ? "pc_ordered" : "pc_deaf")); } catch (x) { say(x.message, true); } busy = ""; refresh(); };
      if (d.pc === "restart") confirm(w("pc_restart"), w("pc_ask"), w("pc_restart"), go); else go();
    }
    else if (d.act) press(...d.act.split(":"));
    else if (d.back) { const [app, stamp, made] = d.back.split(":"), name = (st.copy.apps.find((a) => a.app === app)?.title || app).replace("'s Hoard", ""); confirm(`${w("c_back")}: ${name}`, w("c_ask", { a: name, t: when(+made) }), w("c_back"), async () => { try { await run("house_restore", { app, stamp, confirm: true }); say(w("c_restoring")); } catch (x) { say(x.message, true); } refresh(); }); }
    else if (d.set) { const [k, v] = d.set.split("="); set({ [k]: v === "true" ? true : v }); }
    else does[d.do]?.();
  }
  function change(e) {
    const { check, field } = e.target.dataset;
    if (check) set({ [check]: e.target.checked });
    if (field) { const v = e.target.type === "number" ? Number(e.target.value) : e.target.value; e.target.blur(); if (v || field === "house_pc_url") set({ [field]: v }); }
  }
  const open = (name) => {
    tab = name; paint();
    if (tab === "ready") measure();
    if (tab === "settings") run("settings_get").then((s) => { viewSettings.data = s; paint(); }, (x) => say(x.message, true));
  };
  const keys = (e) => { if (e.key === "Escape" && ask) { e.stopPropagation(); does.no(); } };
  const wake = () => { if (!document.hidden) refresh(); };
  root.addEventListener("toggle", (e) => { if (e.target.matches?.(".vg-pc")) pcOpen = e.target.open; }, true);
  root.addEventListener("click", click); root.addEventListener("change", change); root.addEventListener("keydown", keys); document.addEventListener("visibilitychange", wake);

  // What a notice on the phone opens: its button does it here, once.
  (async () => {
    paint();
    await refresh();
    const q = query || new URLSearchParams(), id = q.get("aviso"), action = q.get("hacer"), test = q.get("prueba"), see = q.get("ver");
    if (id || test) history.replaceState(null, "", location.pathname + location.hash);
    if (["ready", "copies", "settings"].includes(see)) open(see);
    if (test) { const r = await run("house_phone_seen", { key: test }).catch(() => ({})); if (r.ok) say(w("test_seen")); }
    if (id && action && st?.notices.some((n) => n.id === id && n.actions.some((a) => a.id === action))) await press(id, action);
    if (id) root.querySelector(`#aviso-${CSS.escape(id)}`)?.scrollIntoView({ block: "center" });
  })();
  return {
    refresh, setLang(l) { lang = l; T = l === "en" ? EN : ES; paint(); },
    close() { closed = true; clearTimeout(timer); root.removeEventListener("click", click); root.removeEventListener("change", change); root.removeEventListener("keydown", keys); document.removeEventListener("visibilitychange", wake); root.classList.remove("vg"); root.innerHTML = ""; },
  };
}
