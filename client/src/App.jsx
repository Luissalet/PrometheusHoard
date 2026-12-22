import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, onKept } from "./api.js";
import { initialLang, makeT, saveLang } from "./i18n.js";
import { AppContext } from "./context.js";
import { createSerialPoll } from "./polling.js";
import { installGestures } from "./gestures.js";
import { hourMinute } from "./format.js";
import { ConfirmDialog, Icon, ICONS, Spinner } from "./components/ui.jsx";
import { useCopilotRefresh } from "./components/hooks.js";
import Equipo from "./pages/Equipo.jsx";
import { incidentHref } from "./components/Incidents.jsx";
import { alertLine } from "./components/alerts.js";
import { Dialogs } from "./components/Plans.jsx";
const Spark = lazy(() => import("./pages/Spark.jsx"));
// the remote desktop page carries the VNC client: loaded only when someone opens it
const Escritorio = lazy(() => import("./pages/Escritorio.jsx"));
const Sirviendo = lazy(() => import("./pages/Sirviendo.jsx"));
const Historial = lazy(() => import("./pages/Historial.jsx"));
const Archivos = lazy(() => import("./pages/Archivos.jsx"));
const Modelos = lazy(() => import("./pages/Modelos.jsx"));
const Taller = lazy(() => import("./pages/Taller.jsx"));
const Vigilancia = lazy(() => import("./pages/Vigilancia.jsx"));
const Ajustes = lazy(() => import("./pages/Ajustes.jsx"));

export { useApp } from "./context.js";

const PAGES = [
  { path: "", key: "nav_cluster", icon: ICONS.computer, component: Equipo, fast: true, tab: true },
  { path: "spark", key: "nav_cluster", icon: ICONS.computer, component: Spark, hidden: true, parent: "", fast: true },
  { path: "escritorio", key: "nav_desktop", icon: ICONS.desktop, component: Escritorio, hidden: true, parent: "" },
  { path: "taller", key: "nav_workshop", icon: ICONS.wrench, component: Taller, tab: true },
  { path: "modelos", key: "nav_models", icon: ICONS.models, component: Modelos, badge: "work", tab: true },
  { path: "sirviendo", key: "nav_serving", icon: ICONS.activity, component: Sirviendo, fast: true, tab: true },
  { path: "vigilancia", key: "nav_watch", icon: ICONS.check, component: Vigilancia, badge: "waits" },
  { path: "historial", key: "nav_history", icon: ICONS.clock, component: Historial, badge: "alerts" },
  { path: "archivos", key: "nav_files", icon: ICONS.folder, component: Archivos },
  { path: "ajustes", key: "nav_settings", icon: ICONS.settings, component: Ajustes },
];
const PROPOSALS = "/api/family/proposals.js";      // served by the app, not part of this build
const THEME = "M12 4a8 8 0 1 0 0 16zM12 4a8 8 0 0 1 0 16";
const BURGER = "M4 7h16M4 12h16M4 17h16";

function readHash() {
  const raw = window.location.hash.replace(/^#\/?/, "");
  const q = raw.indexOf("?");
  const path = q >= 0 ? raw.slice(0, q) : raw;
  const query = q >= 0 ? raw.slice(q + 1) : "";
  const parts = path.split("/").filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch { return p; } });
  return { page: parts[0] || "", param: parts[1] || null, query: new URLSearchParams(query), hash: window.location.hash };
}

function useHashRoute() {
  const [route, setRoute] = useState(readHash);
  useEffect(() => {
    const onChange = () => {
      const next = readHash();
      setRoute((cur) => {
        if (cur.page !== next.page || cur.param !== next.param) window.scrollTo(0, 0);
        return next;
      });
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

function Toasts({ toasts, onClose }) {
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((toast) => <ToastItem key={toast.id} toast={toast} onClose={onClose} />)}
    </div>
  );
}

function ToastItem({ toast, onClose }) {
  useEffect(() => {
    const timer = setTimeout(() => onClose(toast.id), toast.kind === "error" ? 10000 : 4500);
    return () => clearTimeout(timer);
  }, [toast, onClose]);
  return (
    <div className={`toast ${toast.kind === "error" ? "toast-error" : "toast-ok"}`} role={toast.kind === "error" ? "alert" : "status"}>
      <Icon d={toast.kind === "error" ? ICONS.warn : ICONS.check} size={15} />
      <div className="min-w-0 flex-1">
        <div>{toast.message}</div>
        {toast.hint && <div className="help">{toast.hint}</div>}
        {toast.action && (toast.action.run
          ? <button type="button" className="btn-link" onClick={() => { onClose(toast.id); toast.action.run(); }}>{toast.action.label}</button>
          : <a className="btn-link" href={toast.action.href} onClick={() => onClose(toast.id)}>{toast.action.label}</a>)}
      </div>
      <button type="button" className="btn-icon btn-ghost toast-x" onClick={() => onClose(toast.id)} aria-label="×"><Icon d={ICONS.close} size={13} /></button>
    </div>
  );
}

function useTheme() {
  const paint = () => {
    const light = document.documentElement.dataset.theme === "light";
    let meta = document.querySelector('meta[name="theme-color"]');
    if (!meta) { meta = document.createElement("meta"); meta.name = "theme-color"; document.head.append(meta); }
    meta.content = light ? "#f3f4f2" : "#2a2a29";
  };
  useEffect(paint, []);
  return () => {
    const root = document.documentElement;
    const light = root.dataset.theme !== "light";
    if (light) root.dataset.theme = "light"; else delete root.dataset.theme;
    try { localStorage.setItem("hoard-theme", light ? "light" : "dark"); } catch { /* it lasts this visit */ }
    paint();
  };
}

export default function App() {
  const route = useHashRoute();
  const [lang, setLang] = useState(initialLang);
  const t = useMemo(() => makeT(lang), [lang]);
  const [health, setHealth] = useState(null);
  const [ov, setOv] = useState(null);
  const [ovError, setOvError] = useState(null);
  const [kept, setKept] = useState(0);
  const [toasts, setToasts] = useState([]);
  const [confirmReq, setConfirmReq] = useState(null);
  const [version, setVersion] = useState(0);
  const [menu, setMenu] = useState(false);
  const confirmResolve = useRef(null);
  const toggleTheme = useTheme();

  useEffect(() => { document.documentElement.lang = lang; }, [lang]);
  useEffect(() => onKept(setKept), []);
  useEffect(() => { setMenu(false); }, [route.hash]);
  useEffect(() => {
    document.body.classList.toggle("pt-abierto", menu);
    const onKey = (e) => { if (e.key === "Escape") setMenu(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menu]);

  const refreshOv = useCallback(async () => {
    try {
      setOv(await api.overview(false));
      setOvError(null);
    } catch (e) {
      setOvError(e);
    }
  }, []);
  const changed = useCallback(() => { setVersion((v) => v + 1); refreshOv(); }, [refreshOv]);
  useCopilotRefresh(changed);   // the assistant finished a turn: reload the data on screen in place (pages keep their forms)

  const page = PAGES.find((p) => p.path === route.page) || PAGES[0];
  // Poll every 2 s on the cluster pages, every 3 s while something is starting or copying, else every 10 s; only while the tab is visible.
  const busy = !!(ov && ((ov.jobs || []).length || (ov.deployments || []).some((d) => d.state === "starting" || d.state === "stopping")
    || (ov.nodes || []).some((n) => !["on", "off", "unknown", "unreachable"].includes(n.power_state))));
  const every = page.fast ? 2000 : busy ? 3000 : 10000;
  useEffect(() => {
    const poll = createSerialPoll(refreshOv, { intervalMs: every, isHidden: () => document.hidden });
    const onVisible = () => poll.wake();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    return () => {
      poll.stop();
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
    };
  }, [refreshOv, every]);
  useEffect(() => { import(/* @vite-ignore */ PROPOSALS).catch(() => {}); }, []);
  useEffect(() => { document.addEventListener("hoard-proposal-applied", changed); return () => document.removeEventListener("hoard-proposal-applied", changed); }, [changed]);
  useEffect(() => { api.health().then(setHealth).catch(() => {}); }, []);

  const closeToast = useCallback((id) => setToasts((list) => list.filter((x) => x.id !== id)), []);
  const pushToast = useCallback((toast) => setToasts((list) => [...list.filter((x) => x.kind === "error").slice(-1), { ...toast, id: Math.random().toString(36).slice(2) }]), []);
  const notify = useCallback((message, kind = "ok", action) => pushToast({ message, kind, action }), [pushToast]);
  const errorText = useCallback((error) => {
    if (!error) return "";
    if (error.code === "network" || error.code === "offline") return t("needs_network");
    const label = error.code && t.has(`err_${error.code}`) ? t(`err_${error.code}`) : "";
    const base = error.message || String(error);
    return label && label !== base ? `${label}: ${base}` : base;
  }, [t]);
  const toastError = useCallback((error) => pushToast({ message: errorText(error), hint: error?.hint || "", kind: "error" }), [pushToast, errorText]);
  const confirm = useCallback((request) => new Promise((resolve) => {
    confirmResolve.current = resolve;
    setConfirmReq(request);
  }), []);
  const closeConfirm = useCallback((answer) => {
    setConfirmReq(null);
    if (confirmResolve.current) confirmResolve.current(answer);
    confirmResolve.current = null;
  }, []);

  const changeLang = useCallback((next) => { saveLang(next); setLang(next); }, []);
  const nodeName = useCallback((id) => (ov?.nodes || []).find((n) => n.id === id)?.name || id, [ov]);

  const value = useMemo(() => ({
    t, lang, setLang: changeLang, health, ov, ovError, kept, refreshOv, changed, version, notify, toastError, errorText, confirm, route, nodeName,
  }), [t, lang, changeLang, health, ov, ovError, kept, refreshOv, changed, version, notify, toastError, errorText, confirm, route, nodeName]);
  const latest = useRef(value);
  latest.current = value;
  useEffect(() => installGestures(() => latest.current), []);

  const Component = page.component;
  const current = page.hidden ? page.parent : page.path;
  const alarms = (ov?.alerts?.active || []).filter((a) => !a.expected);
  const badges = {
    work: (ov?.jobs || []).length + (ov?.deployments || []).filter((d) => d.state === "starting" || d.state === "stopping").length,
    alerts: alarms.length,
    waits: (ov?.waits || []).length,
  };
  const demo = health?.demo || ov?.demo;
  const old = kept || (ovError && ov);
  const count = (p) => { const n = p.badge ? badges[p.badge] : 0; return n > 0 ? <small aria-label={t("badge_n", { n })}>{n > 99 ? "99+" : n}</small> : null; };
  const where = page.path === "spark" || page.path === "escritorio" ? nodeName(route.param) : t(page.key);

  return (
    <AppContext.Provider value={value}>
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 skip-link focus:p-2" onClick={(event) => {
        event.preventDefault();
        const main = document.getElementById("main");
        main.focus({ preventScroll: true });
        main.scrollIntoView();
      }}>{t("skip")}</a>
      <div className="pt">
        <header className="pt-top h-barra h-arriba">
          {page.hidden
            ? <a className="h-btn h-btn-0 h-btn-i pt-menu" href="#/" aria-label={t("nav_cluster")}><Icon d={ICONS.back} size={18} /></a>
            : <button type="button" className="h-btn h-btn-0 h-btn-i pt-menu" aria-label={t("sections")} aria-expanded={menu} aria-controls="pt-lado" onClick={() => setMenu(!menu)}><Icon d={BURGER} size={18} /></button>}
          <a className="pt-marca" href="#/"><i className="h-canal" /><b>Prometheus</b></a>
          <b className="pt-donde">{where}</b>
          <button type="button" className="pt-buscar h-campo" aria-label={t("search_all")} onClick={() => window.hoardGestures?.palette?.({})}>
            <Icon d={ICONS.search} size={15} /><span className="h-crece">{t("search_all")}</span><kbd className="h-tecl">Ctrl K</kbd>
          </button>
          {old && ov && <span className="pt-red" role="status">{kept ? t("no_network_since", { time: hourMinute(kept / 1000, lang) }) : t("no_answer")}</span>}
          <button type="button" className="h-btn h-btn-0 h-btn-i pt-tema" aria-label={t("light_dark")} title={t("light_dark")} onClick={toggleTheme}><Icon d={THEME} size={18} /></button>
        </header>
        <nav className="pt-lado h-panel" id="pt-lado" aria-label={t("sections")}>
          {PAGES.filter((p) => !p.hidden).map((p) => (
            <a key={p.path} href={`#/${p.path}`} className="h-fila" aria-current={p.path === current ? "true" : undefined} onClick={() => setMenu(false)}>
              <span className="h-crece">{t(p.key)}</span>{count(p)}
            </a>
          ))}
          <div className="pt-fin">
            <button type="button" className="btn-link" onClick={() => changeLang(lang === "es" ? "en" : "es")}>{t("language")}</button>
            {health?.version && <span>{health.version}</span>}
            {demo && <span className="chip chip-amber">{t("demo_short")}</span>}
          </div>
        </nav>
        <main id="main" tabIndex={-1} className={route.page === "archivos" ? "main-explorer" : ""}>
          {ovError && !ov && (
            <div className="banner banner-danger mb-4" role="alert">
              {t("unreachable")}. <button type="button" className="btn-link" onClick={refreshOv}>{t("retry")}</button>
            </div>
          )}
          {alarms.length > 0 && !["", "historial", "archivos"].includes(route.page) && (
            <div className="banner banner-danger mb-4" role="alert">
              {alarms.map((a) => <div key={a.id}><a href={incidentHref(a.id)}>{alertLine(a, t, lang)}</a></div>)}
            </div>
          )}
          <Suspense fallback={<div className="help flex items-center gap-2"><Spinner /> {t("loading")}</div>}>
            <Component key={page.path === "spark" || page.path === "escritorio" || page.path === "historial" ? `${page.path}/${route.param}` : page.path} param={route.param} query={route.query} />
          </Suspense>
        </main>
        <nav className="pt-pie h-barra h-abajo" aria-label={t("destinations")}>
          {PAGES.filter((p) => p.tab).map((p) => (
            <a key={p.path} href={`#/${p.path}`} aria-current={p.path === current ? "true" : undefined}><Icon d={p.icon} size={20} />{t(p.key)}{count(p)}</a>
          ))}
        </nav>
      </div>
      <div id="family-arrival-status" className="sr-only" role="status" aria-atomic="true" />
      <Toasts toasts={toasts} onClose={closeToast} />
      <Dialogs />
      <ConfirmDialog request={confirmReq} onClose={closeConfirm} />
    </AppContext.Provider>
  );
}
