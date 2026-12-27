// The workshop page: what each Spark is for now, the way from the model to free hands and back, and the heavy work.
//   mount(element, {lang, call, upload, link, parts, onState}) -> {close(), refresh(), setLang(lang), state()}
// `call(tool, args)` runs a tool of Prometheus; `upload(file, onProgress)` leaves a file for a task; `link(url)` gives the address of an output.
// Without them it talks to the Prometheus that served this file. No dependencies and no build: the Hub loads this same file.
const ES = {
  model: "modelo", loading: "cargando el modelo", unloading: "descargando el modelo", workshop: "taller", preparing: "preparándose", closing: "volviendo al modelo", free: "libre", loose: "sin modelo", offline: "apagada",
  h_model: "{m} está cargado en {n}", h_shop: "{n} en taller", h_free: "El modelo está descargado", h_loose: "Sin modelo. Se está trabajando en {n}", also_loose: "También se está trabajando en {n}", h_offline: "Ninguna Spark contesta", h_open: "Pasando {n} a taller", h_close: "Cargando {m}",
  all_2: "las dos", all_3: "las tres", all_4: "las cuatro", all_n: "las {k}", and: " y ", nobody: "Nadie lo ha usado en los últimos diez minutos", using: "Contesta {r} peticiones ahora", using1: "Contesta 1 petición ahora", queued: ", {w} en cola", used: "{who} lo ha usado {ago}",
  back_at: "El modelo vuelve a las {t}", back_ready: "El modelo vuelve a las {t} y contesta hacia las {u}", back_idle: "El modelo vuelve cuando lleve {k} min sin trabajo", back_demand: "El modelo vuelve en cuanto alguien lo pida", back_none: "El modelo vuelve cuando tú digas",
  or: " o ", back_or_idle: "cuando lleve {k} min sin trabajo", back_or_demand: "en cuanto alguien lo pida", change: "Cambiar", asked: "{who} lo ha pedido {ago}", asked_n: "Lo han pedido {k} veces, la última {ago}",
  open: "Pasar a taller", close: "Volver al modelo", reload: "Volver a cargar el modelo", more: "Más máquinas", cancel: "Cancelar", left: "Quedan {t}", late: "Tarda más que otras veces", try_again: "Volver a intentarlo",
  f_open: "No se ha podido abrir el taller", f_close: "El modelo no ha vuelto", f_cancel_close: "La vuelta al modelo se ha cancelado", next_try: "Se intenta otra vez a las {t}",
  free_gb: "{g} libres", rest: "sistema", rest_model: "modelo", mem: "{a} de {b}", gpu: "GPU", since: "desde las {t}", since_day: "desde el {t}", more_n: "{k} más", less: "Menos", agents: "{k} de {m} agentes", warm: "frenada por calor", cut: "en pausa por calor, sigue al enfriarse", not_this: "{n} no: {w}", nothing: "Sin nada en marcha", cpu: "CPU", cores: "{a} de {b} núcleos", in_queue: "{k} en cola", between: "entre trabajos, {t}", idle: "sin trabajo desde hace {t}", did: "{s}, hecho en {t}", did0: "Hecho en {t}", went_bad: "{s}, ha fallado: {w}", went_bad0: "Ha fallado: {w}", dropped: "{s}, cancelado", dropped0: "Cancelado",
  tasks: "Trabajos", new_task: "Nuevo trabajo", no_tasks: "Aún no hay trabajos", no_open: "Los trabajos esperan a que haya una Spark libre",
  queued_s: "En cola", sending: "Enviando", running: "En marcha", done: "Hecho", failed: "Ha fallado", cancelled: "Cancelado", retry: "Repetir", remove: "Eliminar", stop: "Cancelar", ago: "hace {t}", now_s: "ahora mismo", eta: "acaba hacia las {t}",
  removed: "Eliminado", sent: "En cola", ask_remove: "Se borra también su carpeta en {n}. ¿Eliminar?",
  drop: "o arrastra hasta aquí", choose: "Elegir", from_spark: "O una ruta de una Spark, una por línea", from_ph: "spark2:~/work/pieza.glb", where: "Dónde", anywhere: "La primera que pueda", options: "Más opciones", start: "Empezar", back: "Atrás", kinds: "Qué hay que hacer", ready_in: "Listo en {n}", first: "La primera vez instala {g}", missing: "Falta: {w}", up: "Subiendo",
  d_open: "Pasar a taller", which: "Máquinas", rest_l: "En las demás", rest_none: "Nada", when: "El modelo vuelve", w_at: "A las", w_idle: "Al llevar sin trabajo", w_min: "min", w_demand: "En cuanto alguien lo pida", w_hint: "Sin marcar nada, vuelve cuando tú digas.", b_open: "Descargar y abrir", b_open0: "Abrir el taller", takes: "Unos {t}", save: "Guardar", saved: "Guardado", from: "Empezar a las", b_plan: "Programar", planned: "{n} pasa a taller a las {t}", planned_n: "{n} pasan a taller a las {t}", unplanned: "Cancelado", also: "También {m}",
  leave: "Cerrar", d_leave: "Cerrar el taller de {n}", leave_then: "{n} queda libre y no se carga el modelo. Un encargo nuevo la prepara otra vez si le hace falta.", b_leave: "Cerrar el taller", h_leave: "Cerrando el taller de {n}", f_leave: "No se ha podido cerrar el taller", leaving: "cerrándose",
  k_tests: "pruebas", k_build: "compilando", k_browser: "navegador", k_video: "vídeo", k_render: "render", k_server: "servidor en el {p}", k_server0: "servidor", k_shell: "terminal",
  d_close: "Volver al modelo", load: "Se carga", warn: "Avisar antes", w0: "No, ya", w5: "5 min", w10: "10 min", stops: "Se para", stops_none: "No hay nada en marcha", quiet: "{k} en espera", b_close: "Cargar el modelo", ready_by: "Contesta en unos {t}", unknown_t: "Aún no se sabe cuánto tarda",
  sec: "{k} s", min: "{k} min", hour: "{h} h {m} min", hour0: "{h} h", err: "Prometheus no contesta", retry_c: "Reintentar", shut: "Cerrar", loading_p: "Leyendo las máquinas", unloads: "Se descarga {m}", moved: "Ha cambiado lo que está cargado. Míralo otra vez.",
};
const EN = {
  model: "model", loading: "loading the model", unloading: "unloading the model", workshop: "workshop", preparing: "getting ready", closing: "back to the model", free: "free", loose: "no model", offline: "off",
  h_model: "{m} is loaded on {n}", h_shop: "{n} as a workshop", h_free: "The model is unloaded", h_loose: "No model. Work is going on in {n}", also_loose: "Work is also going on in {n}", h_offline: "No Spark answers", h_open: "Turning {n} into a workshop", h_close: "Loading {m}",
  all_2: "both", all_3: "all three", all_4: "all four", all_n: "all {k}", and: " and ", nobody: "Nobody has used it in the last ten minutes", using: "Answering {r} requests now", using1: "Answering 1 request now", queued: ", {w} queued", used: "{who} used it {ago}",
  back_at: "The model comes back at {t}", back_ready: "The model comes back at {t} and answers around {u}", back_idle: "The model comes back after {k} min without work", back_demand: "The model comes back as soon as somebody needs it", back_none: "The model comes back when you say so",
  or: " or ", back_or_idle: "after {k} min without work", back_or_demand: "as soon as somebody needs it", change: "Change", asked: "{who} asked for it {ago}", asked_n: "Asked for {k} times, last {ago}",
  open: "Turn into a workshop", close: "Back to the model", reload: "Load the model again", more: "More machines", cancel: "Cancel", left: "{t} left", late: "Taking longer than usual", try_again: "Try again",
  f_open: "The workshop could not be opened", f_close: "The model did not come back", f_cancel_close: "The way back to the model was cancelled", next_try: "Next try at {t}",
  free_gb: "{g} free", rest: "system", rest_model: "model", mem: "{a} of {b}", gpu: "GPU", since: "since {t}", since_day: "since {t}", more_n: "{k} more", less: "Less", agents: "{k} of {m} agents", warm: "slowed down by heat", cut: "paused by heat, goes on when it cools", not_this: "{n} no: {w}", nothing: "Nothing running", cpu: "CPU", cores: "{a} of {b} cores", in_queue: "{k} queued", between: "between jobs, {t}", idle: "no work for {t}", did: "{s}, done in {t}", did0: "Done in {t}", went_bad: "{s}, failed: {w}", went_bad0: "Failed: {w}", dropped: "{s}, cancelled", dropped0: "Cancelled",
  tasks: "Heavy work", new_task: "New task", no_tasks: "No tasks yet", no_open: "Tasks wait until a Spark is free",
  queued_s: "Queued", sending: "Sending", running: "Running", done: "Done", failed: "Failed", cancelled: "Cancelled", retry: "Repeat", remove: "Delete", stop: "Cancel", ago: "{t} ago", now_s: "just now", eta: "ends around {t}",
  removed: "Deleted", sent: "Queued", ask_remove: "Its folder on {n} is deleted too. Delete?",
  drop: "or drag here", choose: "Choose", from_spark: "Or a path on a Spark, one per line", from_ph: "spark2:~/work/part.glb", where: "Where", anywhere: "The first that can", options: "More options", start: "Start", back: "Back", kinds: "What has to be done", ready_in: "Ready on {n}", first: "The first time it installs {g}", missing: "Missing: {w}", up: "Uploading",
  d_open: "Turn into a workshop", which: "Machines", rest_l: "On the others", rest_none: "Nothing", when: "The model comes back", w_at: "At", w_idle: "After no work for", w_min: "min", w_demand: "As soon as somebody needs it", w_hint: "With nothing ticked it comes back when you say so.", b_open: "Unload and open", b_open0: "Open the workshop", takes: "About {t}", save: "Save", saved: "Saved", from: "Start at", b_plan: "Schedule", planned: "{n} turns into a workshop at {t}", planned_n: "{n} turn into a workshop at {t}", unplanned: "Cancelled", also: "Also {m}",
  leave: "Close", d_leave: "Close the workshop of {n}", leave_then: "{n} stays free and the model is not loaded. A new order prepares it again if it needs it.", b_leave: "Close the workshop", h_leave: "Closing the workshop of {n}", f_leave: "The workshop could not be closed", leaving: "closing",
  k_tests: "tests", k_build: "building", k_browser: "browser", k_video: "video", k_render: "render", k_server: "server on {p}", k_server0: "server", k_shell: "terminal",
  d_close: "Back to the model", load: "Load", warn: "Warn first", w0: "No, now", w5: "5 min", w10: "10 min", stops: "Stops", stops_none: "Nothing is running", quiet: "{k} idle", b_close: "Load the model", ready_by: "Answers in about {t}", unknown_t: "It is not known yet how long it takes",
  sec: "{k} s", min: "{k} min", hour: "{h} h {m} min", hour0: "{h} h", err: "Prometheus does not answer", retry_c: "Try again", shut: "Close", loading_p: "Reading the machines", unloads: "{m} is unloaded", moved: "What is loaded has changed. Look at it again.",
};
const ICON = {
  image: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15 9h.01", mesh: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM12 12l8-4.5M12 12v9M12 12L4 7.500", video: "M4 6h16v12H4zM10 9.500l5 2.500-5 2.500z", transcribe: "M5 7h14M5 12h9M5 17h12",
  render: "M12 4a8 8 0 100 16 8 8 0 000-16zM12 4c3 2 3 14 0 16M4 12h16", slice: "M5 17h14M6 13h12M7 9h10M8 5h8", train: "M5 19V9M10 19V5M15 19v-7M20 19V8", script: "M6 8l4 4-4 4M12 16h6", app: "M5 5h6v6H5zM13 5h6v6h-6zM5 13h6v6H5zM13 13h6v6h-6z", file: "M7 3h7l4 4v14H7zM14 3v4h4", x: "M6 6l12 12M18 6L6 18",
};
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const icon = (name) => `<svg class="tl-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[name] || ICON.file}"/></svg>`;
const KNOWN = [["k_tests", /\bpytest\b|exec\(eval\(sys\.stdin/], ["k_build", /\b(vite|webpack|rollup|esbuild|next|npm|cargo)\b.*\bbuild\b|\b(cmake|ninja|make|gcc|clang|tsc|esbuild)\b/], ["k_browser", /chrom(e|ium)|playwright|run-driver/i], ["k_video", /\bffmpeg\b/],
  ["k_render", /\bblender\b/i], ["k_server", /uvicorn|gunicorn|http\.server|\bserver?\b|server\/|_server|--port\b/], ["k_shell", /\btmux\b|^(ba|z|da)?sh\b/]];
const PICTURE = /\.(png|jpe?g|webp|gif)$/i;

// ---------------------------------------------------------------- the page is text; what changed is put in place, so nothing blinks or loses the focus
function morph(from, to) {
  if (from.nodeType !== to.nodeType || from.nodeName !== to.nodeName) { from.replaceWith(to); return; }
  if (from.nodeType !== 1) { if (from.data !== to.data) from.data = to.data; return; }
  if (from.hasAttribute("data-quieto") && to.hasAttribute("data-quieto")) return;
  for (const a of [...from.attributes]) if (!to.hasAttribute(a.name)) from.removeAttribute(a.name);
  for (const a of to.attributes) if (from.getAttribute(a.name) !== a.value) from.setAttribute(a.name, a.value);
  const key = (n) => n.nodeType === 1 ? n.getAttribute("data-k") : null;
  const kept = new Map([...from.childNodes].filter(key).map((n) => [key(n), n]));
  const want = [...to.childNodes];
  want.forEach((w, i) => {
    const k = key(w);
    let have = from.childNodes[i];
    if (k && kept.has(k) && kept.get(k) !== have) { from.insertBefore(kept.get(k), have || null); have = from.childNodes[i]; }
    else if (have && key(have) !== k) { from.insertBefore(w, have); return; }
    if (!have) from.append(w); else morph(have, w);
  });
  while (from.childNodes.length > want.length) from.lastChild.remove();
}

export function mount(root, options = {}) {
  const base = options.base || new URL(".", import.meta.url).origin;
  const parts = options.parts || ["machines", "tasks"];
  let lang = options.lang === "en" ? "en" : "es", T = lang === "en" ? EN : ES;
  let st = null, broken = "", kinds = null, timer = 0, dead = false, closed = null, drawn = {};
  const open = new Set(), wide = new Set(), detail = new Map();

  const call = options.call || (async (name, args = {}) => {
    const r = await fetch(`${base}/api/ui/call`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, arguments: args }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.error) throw Object.assign(new Error(data.error || `HTTP ${r.status}`), data);
    return data;
  });
  const upload = options.upload || ((file, tell) => new Promise((ok, no) => {
    const x = new XMLHttpRequest(), form = new FormData();
    form.append("files", file, file.name);
    x.open("POST", `${base}/api/workshop/files`);
    x.upload.onprogress = (e) => e.lengthComputable && tell(e.loaded / e.total);
    x.onload = () => { try { const d = JSON.parse(x.responseText); d.files ? ok(d.files[0]) : no(new Error(d.error || `HTTP ${x.status}`)); } catch { no(new Error(`HTTP ${x.status}`)); } };
    x.onerror = () => no(new Error(t("err")));
    x.send(form);
  }));
  const link = options.link || ((url) => base + url);

  // -------------------------------------------------------------- words
  const t = (id, v = {}) => (T[id] ?? id).replace(/\{(\w+)\}/g, (_, k) => v[k] ?? "");
  const say = (x) => (x && typeof x === "object" ? x[lang] || x.es || x.en || "" : x || "");
  const num = (n, d = 0) => Number(n).toLocaleString(lang === "es" ? "es-ES" : "en-GB", { maximumFractionDigits: d, minimumFractionDigits: 0 });
  const gb = (bytes) => bytes == null ? "" : bytes >= 9.95e9 ? `${num(bytes / 1e9)} GB` : bytes >= 1e8 ? `${num(bytes / 1e9, 1)} GB` : bytes >= 1e6 ? `${num(bytes / 1e6)} MB` : `${num(Math.max(1, bytes / 1e3))} KB`;
  const span = (s) => { s = Math.max(0, Math.round(s)); if (s < 90) return t("sec", { k: s }); const m = Math.round(s / 60); if (m < 90) return t("min", { k: m }); const h = Math.floor(m / 60); return m % 60 ? t("hour", { h, m: m % 60 }) : t("hour0", { h }); };
  const clock = (at) => new Date(at * 1000).toLocaleTimeString(lang === "es" ? "es-ES" : "en-GB", { hour: lang === "es" ? "numeric" : "2-digit", minute: "2-digit" });
  const since = (at) => { const same = new Date(at * 1000).toDateString() === new Date(st.now * 1000).toDateString(); return same ? t("since", { t: clock(at) }) : t("since_day", { t: `${new Date(at * 1000).toLocaleDateString(lang === "es" ? "es-ES" : "en-GB", { weekday: "short", day: "numeric" })} ${clock(at)}` }); };
  const ago = (at) => { const s = st.now - at; return s < 5 ? t("now_s") : t("ago", { t: span(s) }); };
  const join = (names) => names.length > 1 ? names.slice(0, -1).join(", ") + t("and") + names[names.length - 1] : names[0] || "";
  const which = (ids) => ids.length === st.sparks.length && ids.length > 1 ? t(T[`all_${ids.length}`] ? `all_${ids.length}` : "all_n", { k: ids.length }) : join(ids.map((id) => st.sparks.find((s) => s.id === id)?.name || id));
  const short = (title) => String(title || "").split(" · ")[0];          // a recipe is called by its name; the rest of its title is for whoever chooses it
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  // What a process is, for whoever did not start it. Its commands are in the title.
  const plainly = (d) => {
    if (d.kind === "task" && d.step) return `${d.step}${d.since ? `, ${span(st.now - d.since)}` : ""}${say(d.what) && !/^(en marcha|running|empezando|starting)$/i.test(say(d.what)) ? `. ${say(d.what)}` : ""}`;
    if (!["copy", "folder", "other"].includes(d.kind)) return say(d.what) || "";
    const all = d.commands?.length ? d.commands : [say(d.what) || ""], known = [...new Set(all.map((c) => KNOWN.find(([, is]) => is.test(c))?.[0]).filter(Boolean))].slice(0, 2);
    if (!known.length && d.ports?.length) known.push("k_server");
    return known.length ? cap(join(known.map((k) => k === "k_server" ? t(d.ports?.length ? k : "k_server0", { p: d.ports?.[0] }) : t(k)))) : all[0];
  };

  // -------------------------------------------------------------- state and command
  function returns(r) {
    if (!r) return t("back_none");
    const more = [];
    if (r.idle) more.push(t("back_or_idle", { k: num(r.idle_min) }));
    if (r.demand) more.push(t("back_or_demand"));
    if (r.at) return (r.ready_at - r.at > 100 ? t("back_ready", { t: clock(r.at), u: clock(r.ready_at) }) : t("back_at", { t: clock(r.at) })) + (more.length ? "," + t("or") + more.join(t("or")) : "");
    return r.idle ? t("back_idle", { k: num(r.idle_min) }) + (r.demand ? t("or") + t("back_or_demand") : "") : t("back_demand");
  }
  function uses(m) {
    const u = m.uses;
    if (!u) return "";
    const busy = u.running ? (u.running === 1 ? t("using1") : t("using", { r: num(u.running) })) + (u.waiting ? t("queued", { w: num(u.waiting) }) : "") : "";
    const last = u.who[0], who = last ? last.name + (last.programs?.length ? ` (${last.programs.join(", ")})` : "") : "";
    return [busy, last ? t("used", { who, ago: ago(last.last) }) : busy ? "" : t("nobody")].filter(Boolean).join(". ");
  }
  const soon = (p) => t(p.nodes.length > 1 ? "planned_n" : "planned", { n: which(p.nodes), t: new Date(p.at * 1000).toDateString() === new Date(st.now * 1000).toDateString() || p.at - st.now < 43200 ? clock(p.at) : `${clock(p.at)}, ${new Date(p.at * 1000).toLocaleDateString(lang === "es" ? "es-ES" : "en-GB", { weekday: "short", day: "numeric" })}` });
  function command() {
    const op = st.operation, going = op?.state === "running", m = st.model;
    const by = (...modes) => st.sparks.filter((s) => modes.includes(s.mode)).map((s) => s.id);
    const shop = by("workshop"), held = by("model"), loose = st.sparks.filter((s) => s.mode === "free" && s.working).map((s) => s.id), on = st.sparks.filter((s) => s.mode !== "offline");
    let title, lines = [], keys = "", notice = "";
    if (going) {
      title = op.kind === "open" ? t("h_open", { n: which(op.nodes) }) : op.kind === "leave" ? t("h_leave", { n: which(op.nodes) }) : t("h_close", { m: short(op.title || m.title) });
      const now = op.steps.find((s) => s.state === "running");
      keys = `<button class="h-btn" data-do="cancel">${t("cancel")}</button>`;
      lines.push(`<div class="tl-marcha"><div class="h-prog" role="progressbar" aria-label="${esc(title)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round((op.progress || 0) * 100)}" style="--v:${op.progress || 0}"></div>
        <div class="tl-ahora"><span>${esc(say(now?.detail) || say(now?.name))}</span><span>${op.left_s != null ? t("left", { t: span(op.left_s) }) : op.elapsed_s > 60 ? t("late") : ""}</span></div>
        <ol class="tl-pasos">${op.steps.map((s) => `<li data-s="${s.state}">${esc(say(s.name))}${s.state === "done" && s.seconds >= 1 ? ` <span>${span(s.seconds)}</span>` : ""}</li>`).join("")}</ol></div>`);
    } else {
      const loaded = [...new Set(st.sparks.filter((s) => s.mode === "model").map((s) => s.model.title))];
      title = !on.length ? t("h_offline") : loaded.length ? loaded.map((x) => t("h_model", { m: short(x), n: which(st.sparks.filter((s) => s.mode === "model" && s.model.title === x).map((s) => s.id)) })).join(". ") : shop.length ? cap(t("h_shop", { n: which(shop) })) : loose.length ? t("h_loose", { n: which(loose) }) : t("h_free");
      if (held.length && m.uses) lines.push(`<p>${esc(uses(m))}</p>`);
      if (loose.length && (shop.length || held.length)) lines.push(`<p>${esc(t("also_loose", { n: which(loose) }))}</p>`);
      if (shop.length && held.length) lines.push(`<p>${esc(cap(t("h_shop", { n: which(shop) })))}</p>`);
      if (shop.length || !held.length) lines.push(`<p>${esc(returns(st.returns))}. <button class="is-plain" data-do="returns">${t("change")}</button></p>`);
      for (const p of st.scheduled || []) lines.push(`<p>${esc(cap(soon(p)))}${p.error ? `. ${esc(p.error)}` : ""}. <button class="is-plain" data-do="unplan" data-id="${p.id}">${t("cancel")}</button></p>`);
      const d = st.demand;
      if (d && !held.length) lines.push(`<p>${esc(d.count > 1 ? t("asked_n", { k: num(d.count), ago: ago(d.last) }) : t("asked", { who: d.by, ago: ago(d.last) }))}</p>`);
      const back = (m.recipe || (shop.length && st.recipes.some((r) => r.nodes.length))) && m.state !== "running" && on.length, more = on.some((s) => s.mode !== "workshop" && !s.reserved);
      keys = (more ? `<button class="h-btn${back ? "" : " h-btn-1"}" data-do="open">${shop.length ? t("more") : t("open")}</button>` : "") + (back ? `<button class="h-btn h-btn-1" data-do="close">${t(shop.length ? "close" : "reload")}</button>` : "");
      if (op && (op.state === "failed" || op.state === "interrupted" || (op.state === "cancelled" && op.kind === "close")) && closed !== op.id) {
        const next = st.returns?.next_try;
        notice = `<div class="h-aviso" role="alert"><span class="h-crece"><b>${op.state === "cancelled" ? t("f_cancel_close") : t(`f_${op.kind}`)}</b>${op.error ? `. ${esc(say(op.error))}` : ""}${next ? `. ${t("next_try", { t: clock(next) })}` : ""}</span><button class="h-btn h-btn-0 h-btn-s" data-do="again">${t("try_again")}</button><button class="h-btn h-btn-0 h-btn-s" data-do="hush" data-id="${op.id}">${t("shut")}</button></div>`;
      }
    }
    return `${notice}<div class="tl-mando"><h1>${esc(title)}</h1>${lines.join("")}<div class="tl-teclas">${keys}</div></div>`;
  }

  // -------------------------------------------------------------- the machines
  // A Spark between two jobs: which piece it is on, how the last one ended and how long it has been without another.
  function resting(w) {
    const x = w.last, or0 = (id, v) => t(x.step ? id : `${id}0`, { s: x.step, ...v }), took = span(x.seconds || 0);
    const how = x.state === "failed" ? or0("went_bad", { w: say(x.error) || t("failed") }) : x.state === "cancelled" ? or0("dropped") : or0("did", { t: took });
    const wait = w.waiting_s == null ? "" : t(w.late ? "idle" : "between", { t: span(w.waiting_s) });
    return `<li class="tl-ultimo" data-k="last"${w.late ? " data-late" : ""}><b title="${esc(x.title)}">${esc(x.piece || x.title)}</b><span title="${esc(how)}">${esc(how)}</span><em>${esc(wait)}</em></li>`;
  }
  function machine(s) {
    const m = s.memory || {}, total = m.total || 0, weight = (d) => Math.max(d.rss || 0, (d.gpu_mb || 0) * 2 ** 20);
    const doing = [...s.doing].sort((a, b) => weight(b) - weight(a) || (b.cpu || 0) - (a.cpu || 0));
    let bar = "";
    if (total && m.used != null) {
      const busy = doing.filter((d) => weight(d) > total * 0.012).slice(0, 6), known = busy.reduce((n, d) => n + weight(d), 0), scale = known > m.used ? m.used / known : 1;
      const rest = Math.max(0, m.used - known * scale), holds = ["model", "loading", "unloading"].includes(s.mode);
      const piece = (type, share, label, hint) => share > 0.004 ? `<i data-t="${type}" style="--v:${share.toFixed(4)}" title="${esc(hint)}">${share > 0.07 ? esc(label) : ""}</i>` : "";
      bar = `<div class="tl-mem" role="img" aria-label="${esc(t("mem", { a: gb(m.used), b: gb(total) }))}">` + (holds ? piece("model", rest / total, short(s.model?.title) || t("rest_model"), `${s.model?.title || t("rest_model")}, ${gb(rest)}`) : "")
        + busy.map((d) => piece("work", weight(d) * scale / total, d.name, `${d.name}, ${gb(weight(d))}`)).join("") + (holds ? "" : piece("rest", rest / total, t("rest"), `${t("rest")}, ${gb(rest)}`))
        + `<i data-t="free" title="${esc(t("free_gb", { g: gb(total - m.used) }))}">${esc(m.used > total * 0.7 ? gb(total - m.used) : t("free_gb", { g: gb(total - m.used) }))}</i></div>`;
    }
    const all = wide.has(s.id), shown = all ? doing : doing.slice(0, 4);
    const rows = shown.map((d) => {
      const what = plainly(d), p = d.progress, name = d.kind === "task" && d.piece || d.name;
      return `<li data-k="${esc(d.kind + d.name + (d.id || ""))}"><b title="${esc(d.name)}">${d.url ? `<a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(name)}</a>` : esc(name)}</b><span title="${esc((d.commands || []).join("\n") || what)}">${esc(what)}</span>${p != null ? `<div class="h-prog" style="--v:${p}"></div>` : "<i></i>"}<small>${weight(d) ? gb(weight(d)) : ""}</small></li>`;
    }).join("");
    const w = s.work || {}, last = s.mode === "workshop" && !w.running && w.last ? resting(w) : "";
    const figures = [w.queued ? `<span>${t("in_queue", { k: num(w.queued) })}</span>` : "", s.agents ? `<span>${t("agents", { k: num(s.agents), m: num(st.limits?.agents || 0) })}</span>` : "", s.cpu != null ? `<span${s.cores ? ` title="${esc(t("cores", { a: num(s.cpu * s.cores / 100, 1), b: num(s.cores) }))}"` : ""}>${t("cpu")} <em>${num(s.cpu)} %</em></span>` : "", s.gpu != null ? `<span>${t("gpu")} <em>${num(s.gpu)} %</em></span>` : "", s.temp_c != null ? `<span><em>${num(s.temp_c)}</em> °C</span>` : ""].join("");
    const level = s.guard?.level, heat = level === "cut" || level === "warm" ? `<span data-t="${level}">${t(level)}</span>` : "";
    const changing = st.operation?.state === "running", leave = s.mode === "workshop" && !changing ? `<button class="h-btn h-btn-s tl-cierra" data-do="leave" data-id="${esc(s.id)}" aria-label="${esc(t("d_leave", { n: s.name }))}">${t("leave")}</button>` : "";
    const said = s.mode === "workshop" && s.since ? `${t("workshop")} ${since(s.since)}` : s.mode === "closing" && st.operation?.kind === "leave" ? t("leaving") : t(s.mode === "free" && s.working ? "loose" : s.mode);
    const extra = doing.length > 4 ? `<button class="tl-mas is-plain" data-do="wide" data-id="${esc(s.id)}" aria-expanded="${all}">${all ? t("less") : t("more_n", { k: doing.length - 4 })}</button>` : "";
    return `<li class="tl-maq" data-k="${esc(s.id)}" data-hoard-thing="hoard://prometheus/spark/${esc(s.id)}" data-hoard-type="spark" data-hoard-title="${esc(s.name)}"><div class="tl-cab"><b>${esc(s.name)}</b><span>${esc(said)}</span>${heat}<div class="tl-cifras">${s.online ? figures : ""}</div>${leave}</div>${bar}${rows || last ? `<ul class="tl-hace">${rows}${last}</ul>` : s.mode === "workshop" ? `<div class="tl-hace"><span class="tl-nada">${t("nothing")}</span></div>` : ""}${extra}</li>`;
  }

  // -------------------------------------------------------------- the heavy work
  const waiting = (x) => x.state === "queued" ? say(x.waiting) || t("queued_s") : x.state === "running" || x.state === "sending" ? say(x.step) || t(x.state) : x.state === "done" ? say(x.result?.summary) || t("done") : x.state === "failed" ? say(x.error) || t("failed") : t("cancelled");
  function task(x) {
    const picture = x.result?.preview && x.outputs.find((f) => f.name === x.result.preview) || x.outputs.find((f) => PICTURE.test(f.name));
    const going = x.state === "running" || x.state === "sending", shown = open.has(x.id);
    const when = going ? (x.ready_at && x.ready_at > st.now ? t("eta", { t: clock(x.ready_at) }) : x.seconds != null ? span(x.seconds) : "") : x.finished ? ago(x.finished) : "";
    const about = [say(x.kind_name), x.node_name, x.state === "done" && x.seconds != null ? span(x.seconds) : ""].filter(Boolean).join(", ");
    return `<li class="tl-tra" data-k="${x.id}" data-s="${x.state}" data-hoard-thing="hoard://prometheus/workshop-task/${x.id}" data-hoard-type="task" data-hoard-title="${esc(x.title)}"><button class="is-plain" data-do="detail" data-id="${x.id}" aria-expanded="${shown}">
      <span class="tl-mini"${picture ? ` style="background-image:url('${esc(link(picture.view))}')"` : ""}>${picture ? "" : icon(x.kind)}</span><span><b>${esc(x.title)}</b><span>${esc(about)}</span></span>
      <span class="tl-va">${going ? `<div class="h-prog" role="progressbar" aria-valuenow="${Math.round((x.progress || 0) * 100)}" aria-valuemin="0" aria-valuemax="100" aria-label="${esc(x.title)}" style="--v:${x.progress || 0}"></div>` : ""}<span title="${esc(waiting(x))}">${esc(waiting(x))}</span></span><time>${esc(when)}</time></button>${shown ? details(x) : ""}</li>`;
  }
  function details(x) {
    const log = detail.get(x.id)?.log || "", final = ["done", "failed", "cancelled"].includes(x.state);
    const files = x.outputs.filter((f) => !/\.log$/.test(f.name)), picture = files.find((f) => f.name === x.result?.preview) || files.find((f) => PICTURE.test(f.name)), film = files.find((f) => /\.(mp4|webm)$/i.test(f.name));
    return `<div class="tl-det">${x.state === "failed" ? `<p class="tl-error">${esc(say(x.error))}</p>` : ""}
      ${film ? `<video class="tl-fig" data-quieto controls playsinline preload="metadata" src="${esc(link(film.view))}"></video>` : picture ? `<a href="${esc(link(picture.view))}" target="_blank" rel="noopener"><img class="tl-fig" alt="${esc(x.title)}" src="${esc(link(picture.view))}"></a>` : ""}
      ${files.length ? `<div class="tl-fich">${files.slice(0, 40).map((f) => `<a href="${esc(link(f.url))}" download="${esc(f.name.split("/").pop())}"><span>${esc(f.name)}</span><small>${gb(f.size)}</small></a>`).join("")}</div>` : ""}
      ${log && x.state !== "done" ? `<pre>${esc(log.split("\n").filter((l) => !l.startsWith("@@")).slice(-14).join("\n"))}</pre>` : ""}
      <div class="tl-acc">${final ? `<button class="h-btn h-btn-s" data-do="retry" data-id="${x.id}">${t("retry")}</button><button class="h-btn h-btn-0 h-btn-s h-btn-x" data-do="remove" data-id="${x.id}">${t("remove")}</button>` : `<button class="h-btn h-btn-s" data-do="stop" data-id="${x.id}">${t("stop")}</button>`}</div></div>`;
  }
  function tasks() {
    const w = st.tasks || { active: [], recent: [] }, rows = [...w.active.filter((x) => x.state !== "queued"), ...w.active.filter((x) => x.state === "queued"), ...w.recent];
    const idle = w.active.some((x) => x.state === "queued") && !st.sparks.some((s) => s.mode === "workshop" || (s.mode === "free" && !s.reserved));
    return `<div class="tl-sec"><h2>${t("tasks")}</h2><button class="h-btn" data-do="new">${t("new_task")}</button></div>${idle ? `<div class="h-aviso"><span class="h-crece">${t("no_open")}</span></div>` : ""}${rows.length ? `<ul>${rows.map(task).join("")}</ul>` : `<div class="h-vacio"><b>${t("no_tasks")}</b></div>`}`;
  }

  // -------------------------------------------------------------- drawing
  const page = document.createElement("div");
  page.className = "tl";
  const holder = { command: el("div"), machines: el("ul"), tasks: el("section") };
  if (parts.includes("machines")) page.append(holder.command, holder.machines);
  if (parts.includes("tasks")) page.append(holder.tasks);
  const layer = el("div");
  root.replaceChildren(page, layer);
  function el(name) { return document.createElement(name); }
  function put(node, html) {
    if (drawn[node.k ||= Math.random()] === html) return;
    drawn[node.k] = html;
    const next = node.cloneNode(false);
    next.innerHTML = html;
    morph(node, next);
  }
  function draw() {
    if (dead) return;
    if (!st) {
      put(holder.command, broken ? `<div class="h-vacio" role="alert"><b>${t("err")}</b><button class="h-btn" data-do="refresh">${t("retry_c")}</button></div>` : `<div class="h-vacio"><b>${t("loading_p")}</b></div>`);
      return;
    }
    put(holder.command, (broken ? `<div class="h-aviso" role="status"><span class="h-crece">${t("err")}</span><button class="h-btn h-btn-0 h-btn-s" data-do="refresh">${t("retry_c")}</button></div>` : "") + command());
    put(holder.machines, st.sparks.map(machine).join(""));
    put(holder.tasks, tasks());
    options.onState?.(st);
  }
  async function refresh() {
    clearTimeout(timer);
    if (dead) return;
    if (st && root.checkVisibility && !root.checkVisibility()) { timer = setTimeout(refresh, 1500); return; }      // on another tab of the page it sits in: nobody is looking
    try {
      st = await call("workshop_status");
      broken = "";
      await Promise.all([...open].map(async (id) => { const x = [...st.tasks.active, ...st.tasks.recent].find((r) => r.id === id); if (x && (x.state !== "done") && !(detail.get(id)?.final)) { const d = await call("workshop_task_get", { task: id }).catch(() => null); if (d) detail.set(id, { log: d.log, final: ["failed", "cancelled"].includes(x.state) }); } }));
    } catch (e) { broken = e.message || "error"; }
    draw();
    const lively = st && (st.operation?.state === "running" || st.tasks?.active?.length || st.sparks.some((s) => ["loading", "unloading"].includes(s.mode)));
    clearTimeout(timer);
    timer = setTimeout(refresh, document.hidden ? 30000 : lively ? 2000 : 5000);
  }
  const wake = () => { if (!document.hidden) refresh(); };
  document.addEventListener("visibilitychange", wake);

  let toastTimer = 0;
  function toast(message, bad) {
    layer.querySelector(".tl-toast")?.remove();
    const n = el("div");
    n.className = "tl-toast h-suelto";
    n.setAttribute("role", bad ? "alert" : "status");
    n.textContent = message;
    layer.append(n);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => n.remove(), bad ? 9000 : 4000);
  }
  const fail = (e) => toast(e.plan?.blockers?.[0] ? say(e.plan.blockers[0]) : [e.message, e.hint].filter(Boolean).join(" "), true);

  // -------------------------------------------------------------- windows: they keep what is written while the page goes on refreshing behind
  let back = null;
  function shut() { layer.querySelectorAll(".tl-velo,.tl-lado,.tl-caja").forEach((n) => n.remove()); back?.focus?.({ preventScroll: true }); back = null; }
  function box(kind, title, body, foot) {
    back ||= document.activeElement;
    layer.querySelectorAll(".tl-velo,.tl-lado,.tl-caja").forEach((n) => n.remove());
    const veil = el("div"), form = el("form");
    veil.className = "tl-velo";
    veil.addEventListener("click", shut);
    form.className = `${kind} h-suelto`;
    form.setAttribute("role", "dialog");
    form.setAttribute("aria-modal", "true");
    form.setAttribute("aria-label", title);
    form.noValidate = true;
    form.innerHTML = `<header>${esc(title)}<button type="button" class="h-btn h-btn-0 h-btn-i" data-do="shut" aria-label="${t("shut")}">${icon("x")}</button></header><div>${body}</div><footer>${foot}</footer>`;
    layer.append(veil, form);
    (form.querySelector("[autofocus]") || form.querySelector(":scope>div :is(button,input,select,textarea):not([tabindex])") || form.querySelector("footer .h-btn-1"))?.focus({ preventScroll: true });
    return form;
  }
  const onKey = (e) => {
    const form = layer.querySelector(".tl-lado,.tl-caja");
    if (!form) return;
    if (e.key === "Escape") { e.stopPropagation(); shut(); }
    if (e.key === "Tab") {
      const all = [...form.querySelectorAll("button,input,select,textarea,summary,a[href]")].filter((n) => !n.disabled && n.offsetParent !== null);
      const first = all[0], last = all[all.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    }
  };
  document.addEventListener("keydown", onKey, true);

  const comeback = (r) => `<div class="tl-vuelve" role="group" aria-label="${t("when")}">
    <label><input type="checkbox" class="h-cas" name="at_on"${r?.at ? " checked" : ""}>${t("w_at")}<input class="h-campo" type="time" name="at" value="${r?.at ? new Date(r.at * 1000).toTimeString().slice(0, 5) : "07:00"}" aria-label="${t("w_at")}"></label>
    <label><input type="checkbox" class="h-cas" name="idle"${r?.idle ? " checked" : ""}>${t("w_idle")}<input class="h-campo tl-corto" inputmode="numeric" name="idle_min" value="${r?.idle_min ? Math.round(r.idle_min) : 10}" aria-label="${t("w_min")}">${t("w_min")}</label>
    <label><input type="checkbox" class="h-cas" name="demand"${r?.demand ? " checked" : ""}>${t("w_demand")}</label></div>`;
  function readBack(form) {
    const f = form.elements, out = {};
    if (f.at_on.checked && f.at.value) out.at = f.at.value;
    if (f.idle.checked) { out.idle = true; out.idle_min = Math.max(1, Number(f.idle_min.value) || 10); }
    if (f.demand.checked) out.demand = true;
    return Object.keys(out).length ? out : null;
  }
  const busy = (form, on) => { const b = form.querySelector("footer .h-btn-1"); if (b) b.disabled = on; };

  // ---- into a workshop
  function askOpen(only) {
    const free = st.sparks.filter((s) => s.mode !== "offline" && s.mode !== "workshop" && !s.reserved), kept = st.sparks.filter((s) => s.reserved), asked = Array.isArray(only) ? free.filter((s) => only.includes(s.id)) : [], chosen = new Set((asked.length ? asked : free).map((s) => s.id));
    let plan = null, turn = 0;
    const form = box("tl-caja", t("d_open"), `<div class="tl-maqs" role="group" aria-label="${t("which")}">${st.sparks.map((s) => `<button type="button" class="h-btn" data-n="${esc(s.id)}" aria-pressed="${chosen.has(s.id)}"${s.mode === "offline" || s.mode === "workshop" || s.reserved ? " disabled" : ""}>${esc(s.name)}</button>`).join("")}</div>${kept.length ? `<div class="tl-para">${kept.map((s) => `<div>${esc(t("not_this", { n: s.name, w: say(s.reserved) }))}</div>`).join("")}</div>` : ""}<div class="tl-para" data-plan aria-live="polite"></div><div data-rest></div><div class="tl-vuelve"><label><input type="checkbox" class="h-cas" name="from_on">${t("from")}<input class="h-campo" type="time" name="from" value="23:00" aria-label="${t("from")}"></label></div><div><div class="tl-para"><b>${t("when")}</b></div>${comeback(st.returns)}</div>`,
      `<span data-time></span><button type="button" class="h-btn" data-do="shut">${t("cancel")}</button><button class="h-btn h-btn-1" disabled>${t("b_open0")}</button>`);
    const later = () => (form.elements.from_on.checked ? form.elements.from.value : "");
    const look = async () => {
      const mine = ++turn, rest = form.elements.rest?.value || "";
      busy(form, true);
      if (!chosen.size) { form.querySelector("[data-plan]").textContent = ""; return; }
      try {
        const p = await call("workshop_plan", { action: "open", nodes: [...chosen], ...(rest ? { rest } : {}) });
        if (mine !== turn) return;
        plan = p;
        const lines = [...p.blockers, ...p.warnings].map((w) => `<div>${esc(say(w))}</div>`).join("");
        form.querySelector("[data-plan]").innerHTML = p.unloads.map((u) => `<b>${esc(t("unloads", { m: short(u.title) }))}</b>`).join("") + lines;
        const slot = form.querySelector("[data-rest]");
        if (p.rest_choices.length) { if (!slot.firstChild) slot.innerHTML = `<label class="h-dato"><span>${t("rest_l")}</span><select class="h-sel" name="rest"></select></label>`; const sel = form.elements.rest, had = sel.value; sel.innerHTML = `<option value="">${t("rest_none")}</option>` + p.rest_choices.map((r) => `<option value="${esc(r.recipe)}">${esc(r.title)}</option>`).join(""); sel.value = had; } else slot.replaceChildren();
        form.querySelector("[data-time]").textContent = p.seconds ? t("takes", { t: span(p.seconds) }) : "";
        const go = form.querySelector("footer .h-btn-1");
        go.textContent = later() ? t("b_plan") : p.unloads.length ? t("b_open") : t("b_open0");
        go.disabled = p.blockers.length > 0;
      } catch (e) { if (mine === turn) form.querySelector("[data-plan]").innerHTML = `<div class="tl-error">${esc(e.message)}</div>`; }
    };
    form.addEventListener("click", (e) => { const b = e.target.closest("[data-n]"); if (!b) return; chosen.has(b.dataset.n) ? chosen.delete(b.dataset.n) : chosen.add(b.dataset.n); b.setAttribute("aria-pressed", chosen.has(b.dataset.n)); look(); });
    form.addEventListener("change", (e) => { if (e.target.name === "from") form.elements.from_on.checked = true; if (e.target.name === "at") form.elements.at_on.checked = true; if (["rest", "from", "from_on"].includes(e.target.name)) look(); });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!plan || !chosen.size) return;
      busy(form, true);
      try {
        const args = { nodes: [...chosen], rest: form.elements.rest?.value || "", returns: readBack(form) };
        const made = await call("workshop_open", later() ? { ...args, at: later() } : { ...args, expected: plan.unloads.map((u) => u.recipe) });
        shut(); if (made.kind === "open" && made.at) toast(cap(soon(made))); refresh();
      } catch (err) { if (err.changed) { toast(t("moved"), true); look(); } else { fail(err); busy(form, false); } }
    });
    look();
  }
  const graceField = () => `<div class="h-dato"><span>${t("warn")}</span><select class="h-sel" name="grace" aria-label="${t("warn")}"><option value="">2 min</option><option value="0">${t("w0")}</option><option value="300">${t("w5")}</option><option value="600">${t("w10")}</option></select></div>`;
  const grace = (form) => (form.elements.grace.value === "" ? {} : { grace_s: Number(form.elements.grace.value) });
  const stopping = (p) => {
    const rows = p.stops.map((s) => `<div>${esc(s.name)}: ${esc([...s.working.slice(0, 6).map((d) => d.name + (d.progress != null ? ` (${num(d.progress * 100)} %)` : "")), ...(s.working.length > 6 ? [t("more_n", { k: s.working.length - 6 })] : []), ...(s.quiet ? [t("quiet", { k: s.quiet })] : [])].join(", "))}</div>`).join("");
    return p.blockers.map((w) => `<div class="tl-error">${esc(say(w))}</div>`).join("") + p.unloads.map((u) => `<b>${esc(t("unloads", { m: short(u.title) }))}</b>`).join("") + (rows ? `<b>${t("stops")}</b>${rows}` : `<div>${t("stops_none")}</div>`);
  };

  // ---- one workshop closes and nothing is loaded
  function askLeave(id) {
    const n = st.sparks.find((s) => s.id === id)?.name || id;
    let turn = 0;
    const form = box("tl-caja", t("d_leave", { n }), `<div class="tl-para" data-plan aria-live="polite"></div>${graceField()}<div class="tl-para">${esc(t("leave_then", { n }))}</div>`,
      `<span data-time></span><button type="button" class="h-btn" data-do="shut">${t("cancel")}</button><button class="h-btn h-btn-1" disabled>${t("b_leave")}</button>`);
    const look = async () => {
      const mine = ++turn;
      busy(form, true);
      try {
        const p = await call("workshop_plan", { action: "leave", nodes: [id], ...grace(form) });
        if (mine !== turn) return;
        form.querySelector("[data-plan]").innerHTML = stopping(p);
        form.querySelector("[data-time]").textContent = p.seconds ? t("takes", { t: span(p.seconds) }) : "";
        busy(form, p.blockers.length > 0);
      } catch (e) { if (mine === turn) form.querySelector("[data-plan]").innerHTML = `<div class="tl-error">${esc(e.message)}</div>`; }
    };
    form.addEventListener("change", look);
    form.addEventListener("submit", async (e) => { e.preventDefault(); busy(form, true); try { await call("workshop_close", { load: false, nodes: [id], ...grace(form) }); shut(); refresh(); } catch (err) { fail(err); busy(form, false); } });
    look();
  }
  // ---- back to the model
  function askClose(name) {
    let turn = 0;
    const names = st.recipes.filter((r) => r.nodes.length), first = names.some((r) => r.recipe === name) ? name : st.model.recipe;
    const form = box("tl-caja", t("d_close"), `<label class="h-dato"><span>${t("load")}</span><select class="h-sel" name="recipe">${names.map((r) => `<option value="${esc(r.recipe)}"${r.recipe === first ? " selected" : ""}>${esc(r.title)}</option>`).join("")}</select></label><label data-also hidden style="display:flex;align-items:center;gap:9px;min-height:32px"><input type="checkbox" class="h-cas" name="also" checked><span></span></label><div class="tl-para" data-plan aria-live="polite"></div>${graceField()}`,
      `<span data-time></span><button type="button" class="h-btn" data-do="shut">${t("cancel")}</button><button class="h-btn h-btn-1" disabled>${t("b_close")}</button>`);
    const args = () => ({ recipe: form.elements.recipe.value, only: !form.elements.also.checked, ...grace(form) });
    const look = async () => {
      const mine = ++turn;
      busy(form, true);
      try {
        const p = await call("workshop_plan", { action: "close", ...args() });
        if (mine !== turn) return;
        const more = form.querySelector("[data-also]");
        more.hidden = !p.also.length; more.style.display = p.also.length ? "flex" : "none";
        more.lastChild.textContent = t("also", { m: join(p.also.map((x) => short(x.title))) });
        form.querySelector("[data-plan]").innerHTML = stopping(p);
        form.querySelector("[data-time]").textContent = p.seconds ? t("ready_by", { t: span(p.seconds) }) : t("unknown_t");
        busy(form, p.blockers.length > 0);
      } catch (e) { if (mine === turn) form.querySelector("[data-plan]").innerHTML = `<div class="tl-error">${esc(e.message)}</div>`; }
    };
    form.addEventListener("change", look);
    form.addEventListener("submit", async (e) => { e.preventDefault(); busy(form, true); try { await call("workshop_close", args()); shut(); refresh(); } catch (err) { fail(err); busy(form, false); } });
    look();
  }
  function askReturns() {
    const form = box("tl-caja", t("when"), comeback(st.returns) + `<div class="tl-para">${t("w_hint")}</div>`, `<button type="button" class="h-btn" data-do="shut">${t("cancel")}</button><button class="h-btn h-btn-1">${t("save")}</button>`);
    form.addEventListener("submit", async (e) => { e.preventDefault(); busy(form, true); try { await call("workshop_return", { returns: readBack(form) }); shut(); toast(t("saved")); refresh(); } catch (err) { fail(err); busy(form, false); } });
  }

  // ---- new heavy work
  async function askTask(kindId = "") {
    try { kinds ||= (await call("workshop_kinds")).kinds; } catch (e) { fail(e); return; }
    const kind = kinds.find((k) => k.id === kindId);
    if (!kind) {
      const there = (k) => { const n = Object.entries(st.tasks?.installed || {}).filter(([, v]) => v.some((x) => x === `${k.id}:${k.version}`)).map(([id]) => st.sparks.find((s) => s.id === id)?.name || id); return n.length ? t("ready_in", { n: join(n) }) : k.install?.gb ? t("first", { g: `${num(k.install.gb, 1)} GB` }) : ""; };
      box("tl-lado", t("kinds"), `<div class="tl-tipos">${kinds.map((k) => `<button type="button" class="h-fila" data-do="kind" data-id="${k.id}"${k.status === "no" ? " disabled" : ""}>${icon(k.id)}<span class="h-crece"><b>${esc(say(k.name))}</b><small>${esc(k.status === "no" ? say(k.why_not) : say(k.gives))}${there(k) ? `. ${esc(there(k))}` : ""}</small></span></button>`).join("")}</div>`, "").querySelector("footer").remove();
      return;
    }
    const spec = kind.inputs || { max: 0 }, files = [];
    const field = (p) => {
      const name = esc(say(p.name)), hint = p.hint ? `<small>${esc(say(p.hint))}</small>` : "";
      if (p.type === "bool") return `<label class="tl-linea"><span>${name}</span><input type="checkbox" class="h-int" name="p_${p.id}"${p.default ? " checked" : ""}></label>`;
      if (p.type === "choice") return `<label class="tl-linea"><span>${name}</span><select class="h-sel" name="p_${p.id}">${p.choices.map((c) => `<option value="${esc(c.value)}"${String(c.value) === String(p.default) ? " selected" : ""}>${esc(say(c) || c.value)}</option>`).join("")}</select></label>`;
      if (p.type === "json") return "";
      if (p.lines) return `<label><span>${name}</span><textarea class="h-campo${p.mono ? " tl-mono" : ""}" rows="${p.lines}" name="p_${p.id}"${p.required ? " required" : ""} spellcheck="${p.mono ? "false" : "true"}">${esc(p.default ?? "")}</textarea>${hint}</label>`;
      if (p.type === "text") return `<label><span>${name}</span><input class="h-campo" name="p_${p.id}" value="${esc(p.default ?? "")}">${hint}</label>`;
      return `<label class="tl-linea"><span>${name}</span><input class="h-campo" style="width:96px" inputmode="decimal" name="p_${p.id}" value="${esc(p.default ?? "")}"></label>`;
    };
    const plain = kind.params.filter((p) => !p.advanced).map(field).join(""), extra = kind.params.filter((p) => p.advanced).map(field).join("");
    const where = `<label class="tl-linea"><span>${t("where")}</span><select class="h-sel" name="node"><option value="">${t("anywhere")}</option>${st.sparks.filter((s) => !s.reserved).map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("")}</select></label>`;
    const drop = spec.max ? `<div class="tl-suelta"><span>${esc(say(spec.label))}</span><ul class="tl-subidos" hidden></ul><div class="tl-acc" style="align-items:center"><button type="button" class="h-btn" data-pick>${t("choose")}</button><small>${t("drop")}</small></div><input type="file" tabindex="-1" aria-hidden="true"${spec.max > 1 ? " multiple" : ""}${spec.accept ? ` accept="${spec.accept.join(",")}"` : ""}></div>` : "";
    const form = box("tl-lado", say(kind.name), `<div class="tl-form">${drop}${plain}<details class="tl-mas-op"><summary>${t("options")}</summary><div class="tl-form">${extra}${where}${spec.max ? `<label><span>${t("from_spark")}</span><textarea class="h-campo tl-mono" rows="2" name="paths" placeholder="${t("from_ph")}" spellcheck="false"></textarea></label>` : ""}</div></details>${kind.note ? `<small>${esc(say(kind.note))}</small>` : ""}</div>`,
      `<span data-time></span><button type="button" class="h-btn" data-do="new">${t("back")}</button><button class="h-btn h-btn-1">${t("start")}</button>`);
    const list = form.querySelector(".tl-subidos"), input = form.querySelector("input[type=file]"), zone = form.querySelector(".tl-suelta");
    const paint = () => { list.hidden = !files.length; list.innerHTML = files.map((f, i) => `<li><span class="tl-mini"${f.view ? ` style="background-image:url('${f.view}')"` : ""}>${f.view ? "" : icon("file")}</span><span>${esc(f.name)}</span><small>${f.error ? esc(f.error) : f.upload ? gb(f.size) : `${num(f.share * 100)} %`}</small><button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s" data-drop="${i}" aria-label="${t("remove")}">${icon("x")}</button></li>`).join(""); };
    const add = (more) => { for (const file of more) { if (files.length >= spec.max) { if (spec.max > 1) break; files.length = 0; } const f = { name: file.name, size: file.size, share: 0, view: /^image\//.test(file.type) ? URL.createObjectURL(file) : "" }; files.push(f); f.wait = upload(file, (s) => { f.share = s; paint(); }).then((d) => Object.assign(f, d), (e) => { f.error = e.message; }).then(paint); } paint(); };
    form.querySelector("[data-pick]")?.addEventListener("click", () => input.click());
    input?.addEventListener("change", () => { add(input.files); input.value = ""; });
    list?.addEventListener("click", (e) => { const b = e.target.closest("[data-drop]"); if (b) { files.splice(Number(b.dataset.drop), 1); paint(); } });
    zone?.addEventListener("dragover", (e) => { e.preventDefault(); zone.dataset.encima = ""; });
    zone?.addEventListener("dragleave", () => delete zone.dataset.encima);
    zone?.addEventListener("drop", (e) => { e.preventDefault(); delete zone.dataset.encima; add(e.dataTransfer.files); });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const params = {}, paths = (form.elements.paths?.value || "").split("\n").map((x) => x.trim()).filter(Boolean), lack = kind.params.find((p) => p.required && p.type !== "json" && !form.elements[`p_${p.id}`].value.trim());
      if (lack || (spec.min && !files.length && !paths.length)) { toast(t("missing", { w: lack ? say(lack.name) : say(spec.label) }), true); (lack ? form.elements[`p_${lack.id}`] : form.querySelector("[data-pick]")).focus(); return; }
      for (const p of kind.params) { const f = form.elements[`p_${p.id}`]; if (!f) continue; if (p.type === "bool") params[p.id] = f.checked; else if (f.value.trim() !== "") params[p.id] = p.type === "int" || p.type === "number" ? Number(f.value.replace(",", ".")) : p.type === "choice" ? p.choices.find((c) => String(c.value) === f.value)?.value : f.value; }
      busy(form, true);
      form.querySelector("[data-time]").textContent = files.some((f) => !f.upload) ? t("up") : "";
      await Promise.all(files.map((f) => f.wait));
      const bad = files.find((f) => !f.upload);
      if (bad) { toast(`${bad.name}: ${bad.error}`, true); busy(form, false); return; }
      try { await call("workshop_task_start", { kind: kind.id, params, inputs: [...files.map((f) => f.upload), ...paths], node: form.elements.node.value }); shut(); toast(t("sent")); refresh(); } catch (err) { fail(err); busy(form, false); form.querySelector("[data-time]").textContent = ""; }
    });
  }

  // -------------------------------------------------------------- what a click does
  const act = {
    refresh, open: askOpen, close: askClose, leave: askLeave, returns: askReturns, shut, new: () => askTask(), kind: (id) => askTask(id),
    cancel: async () => { await call("workshop_cancel"); refresh(); }, unplan: async (id) => { await call("plan_cancel", { plan: id }); toast(t("unplanned")); refresh(); }, again: () => (st.operation.kind === "open" ? askOpen() : st.operation.kind === "leave" ? askLeave(st.operation.nodes[0]) : askClose()), hush: (id) => { closed = id; draw(); },
    wide: (id) => { wide.has(id) ? wide.delete(id) : wide.add(id); draw(); }, detail: (id) => { open.has(id) ? open.delete(id) : open.add(id); draw(); refresh(); },
    stop: async (id) => { await call("workshop_task_cancel", { task: id }); refresh(); }, retry: async (id) => { await call("workshop_task_retry", { task: id }); toast(t("sent")); refresh(); },
    remove: async (id) => { const x = st.tasks.recent.find((r) => r.id === id); const form = box("tl-caja", x?.title || t("remove"), `<div>${esc(t("ask_remove", { n: x?.node_name || "Spark" }))}</div>`, `<button type="button" class="h-btn" data-do="shut">${t("cancel")}</button><button class="h-btn h-btn-x h-lleno">${t("remove")}</button>`); form.addEventListener("submit", async (e) => { e.preventDefault(); shut(); try { await call("workshop_task_remove", { task: id }); open.delete(id); toast(t("removed")); refresh(); } catch (err) { fail(err); } }); },
  };
  const onClick = async (e) => {
    const b = e.target.closest("[data-do]");
    if (!b || b.disabled || !act[b.dataset.do]) return;
    try { await act[b.dataset.do](b.dataset.id); } catch (err) { fail(err); }
  };
  root.addEventListener("click", onClick);
  draw();
  refresh();
  return {
    refresh, state: () => st, newTask: askTask, open: (nodes) => st && askOpen(nodes), back: (recipe) => st && askClose(recipe),
    setLang(next) { lang = next === "en" ? "en" : "es"; T = lang === "en" ? EN : ES; drawn = {}; draw(); },
    close() { dead = true; clearTimeout(timer); clearTimeout(toastTimer); document.removeEventListener("visibilitychange", wake); document.removeEventListener("keydown", onKey, true); root.removeEventListener("click", onClick); root.replaceChildren(); },
  };
}
