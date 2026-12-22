import { api } from "../api.js";
import { useApp } from "../context.js";
import { useBusy } from "./ui.jsx";

/** Load, unload and reload a recipe, asking first when something else is using its Sparks. */
export function useDeploy(reload = () => {}) {
  const { t, notify, toastError, confirm, changed, ov } = useApp();
  const [busy, run] = useBusy();
  const start = (r, title) => run(`start-${r}`, async () => {
    const needs = (ov?.deployments || []).find((d) => d.recipe === r)?.nodes || [];
    if ((ov?.nodes || []).some((n) => needs.includes(n.id) && n.mode === "workshop")) {      // someone may be working there: its window says what stops
      window.location.hash = `#/taller?go=close&recipe=${encodeURIComponent(r)}`;
      return;
    }
    try {
      await api.call("deploy_start", { recipe: r });
      notify(t("loading_model", { title }));
    } catch (e) {
      if (e.code !== "conflict") throw e;
      if (e.externalConflicts?.length) {
        notify(t("preview_external", { names: e.externalConflicts.join(", ") }), "error");
        return;
      }
      const names = (e.conflicts || []).join(", ");
      const ok = await confirm({
        title: names ? t("conflict_title", { names }) : t("conflict_mem_title"),
        message: names ? t("conflict_msg", { names, title }) : e.message,
        detail: e.preferredConflict ? t("preview_preferred", { name: e.preferredConflict }) : names ? "" : e.hint || "",
        confirmLabel: names ? t("conflict_go", { names }) : t("try_anyway"),
        danger: true,
      });
      if (!ok) return;
      try {
        await api.call("deploy_start", { recipe: r, stop_conflicts: true, expected_conflicts: e.conflicts || [] });
      } catch (issue) {
        if (!issue.conflictsChanged) throw issue;
        notify(t("preview_changed"), "error");
        reload();
        return;
      }
      notify(t("loading_model", { title }));
    }
    reload();
    changed();
  }, { silent: true }).catch(toastError);
  const stop = async (d) => {
    const ok = await confirm({ title: t("unload_title", { title: d.title }), message: t("unload_msg"), confirmLabel: t("unload"), danger: true });
    if (!ok) return;
    const p = run(`stop-${d.recipe}`, async () => {
      await api.call("deploy_stop", { recipe: d.recipe });
      notify(t("unloaded", { title: d.title }));
      reload();
      changed();
    });
    setTimeout(reload, 600);
    await p;
  };
  const restart = (d) => run(`restart-${d.recipe}`, async () => {
    await api.call("deploy_restart", { recipe: d.recipe });
    notify(t("restarting_model", { title: d.title }));
    reload();
    changed();
  }).catch(toastError);
  return { busy, start, stop, restart };
}
