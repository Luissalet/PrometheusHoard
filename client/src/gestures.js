// What Prometheus puts inside the family's gestures (Space, Ctrl K, the tray): its own actions over what is selected, and its search.
import { api } from "./api.js";
import { openDialog } from "./components/dialogs.js";

const said = (es, en) => ({ es, en });
const kindIs = (...kinds) => (things) => things.length > 0 && things.every((x) => x.app === "prometheus" && kinds.includes(x.kind));
const none = (things) => !things.length;
const go = (hash) => () => { window.location.hash = hash; };
const toast = (text, extra) => window.hoardGestures?.toast?.(text, extra);

export function installGestures(app) {
  const act = (name, args, done) => async (things) => {
    try {
      for (const x of things) await api.call(name, args(x));
      app().changed();
      if (done) toast(done);
    } catch (e) { app().toastError(e); }
  };
  const nodes = () => app().ov?.nodes || [];
  const live = (x) => (app().ov?.deployments || []).find((d) => d.recipe === x.id)?.state;
  const all = (rule) => (things) => kindIs("recipe", "serving")(things) && things.every((x) => rule(live(x)));
  const kit = Object.assign(window.hoardGestures || {}, {
    ctrlK: true,
    actions: [
      { id: "load", title: said("Cargar el modelo", "Load the model"), icon: "play", keywords: "arrancar deploy start", when: (th) => th.length === 1 && all((s) => !s || s === "stopped" || s === "failed")(th), run: (th) => openDialog("load", { recipe: th[0].id }) },
      { id: "unload", title: said("Descargar el modelo a una hora", "Unload the model at a time"), icon: "deadline", keywords: "parar stop", when: (th) => th.length === 1 && all((s) => s === "running")(th), run: (th) => openDialog("load", { recipe: th[0].id, action: "unload" }) },
      { id: "restart", title: said("Reiniciar el modelo", "Restart the model"), icon: "play", keywords: "recargar reload", when: all((s) => s === "running" || s === "failed" || s === "unknown"), run: act("deploy_restart", (x) => ({ recipe: x.id }), said("Reiniciando", "Restarting")) },
      { id: "workshop", title: said("Pasar a taller", "Turn into a workshop"), icon: "item", keywords: "prestar liberar entrenar agentes borrow lend", when: (th) => kindIs("node")(th) && th.every((x) => { const n = nodes().find((y) => y.id === x.id); return n && !n.reserved && n.mode !== "workshop"; }), run: (th) => go(`#/taller?go=open&nodes=${th.map((x) => encodeURIComponent(x.id)).join(",")}`)() },
      { id: "files", title: said("Ver sus archivos", "Open its files"), icon: "folder", when: (th) => th.length === 1 && kindIs("node")(th), run: (th) => go(`#/archivos/${encodeURIComponent(th[0].id)}`)() },
      { id: "wake", title: said("Encender", "Wake"), icon: "play", when: (th) => kindIs("node")(th) && th.every((x) => app().ov?.nodes?.find((n) => n.id === x.id)?.online === false), run: act("power", (x) => ({ node: x.id, action: "wake", confirm: true }), said("Señal de encendido enviada", "Wake signal sent")) },
      { id: "cancel-plan", title: said("Cancelar lo programado", "Cancel the plan"), icon: "x", when: kindIs("plan"), run: act("plan_cancel", (x) => ({ plan: x.id }), said("Cancelado", "Cancelled")) },
      { id: "load-any", title: said("Cargar un modelo", "Load a model"), icon: "plus", keywords: "programar hora deploy", when: none, run: () => openDialog("load") },
      { id: "workshop-any", title: said("Pasar a taller", "Turn into a workshop"), icon: "item", keywords: "prestar liberar entrenar agentes descargar modelo", when: (th) => none(th) && nodes().some((n) => n.mode !== "workshop"), run: go("#/taller?go=open") },
      { id: "model-back", title: said("Volver al modelo", "Back to the model"), icon: "play", keywords: "cerrar taller cargar", when: (th) => none(th) && nodes().some((n) => n.mode === "workshop"), run: go("#/taller?go=close") },
    ],
  });
  window.hoardGestures = kit;
  const provide = () => {
    const k = window.hoardGestures;
    if (!k?.provide || k.prometheusReady) return;
    k.prometheusReady = true;
    k.provide("prometheus-places", (text) => !text.trim() ? [] : [...document.querySelectorAll(".pt-lado a.h-fila")].map((link) => ({
      group: said("Ir a", "Go to"), title: link.querySelector(".h-crece").textContent, icon: "app", run: () => link.click() })));
    k.provide("prometheus-records", async (text) => {
      const q = text.trim().toLowerCase();
      if (q.length < 2) return [];
      const { ov, lang } = app();
      const has = (...parts) => parts.join(" ").toLowerCase().includes(q);
      const group = said("En Prometheus", "In Prometheus");
      const rows = [
        ...(ov?.nodes || []).filter((n) => has(n.name, n.id, n.hostname)).map((n) => ({ title: n.name, detail: "Spark", icon: "item", run: go(`#/spark/${encodeURIComponent(n.id)}`) })),
        ...(ov?.deployments || []).filter((d) => has(d.title, d.recipe, d.served_model_name, d.model)).map((d) => ({ title: d.title, detail: lang === "en" ? "Recipe" : "Receta", icon: "model", run: go(`#/modelos?s=recipes&recipe=${encodeURIComponent(d.recipe)}`) })),
      ];
      const disk = await api.call("models_list", {}).catch(() => null);
      for (const [node, models] of Object.entries(disk?.nodes || {})) {
        for (const m of models) if (has(m.name, m.repo || "")) rows.push({ title: m.name, detail: ov?.nodes?.find((n) => n.id === node)?.name || node, icon: "model", run: go(`#/archivos/${encodeURIComponent(node)}?folder=${encodeURIComponent(m.path)}`) });
      }
      return rows.slice(0, 14).map((r) => ({ group, always: true, ...r }));
    });
  };
  provide();
  document.addEventListener("hoard-gestures", provide);
  return () => document.removeEventListener("hoard-gestures", provide);
}
