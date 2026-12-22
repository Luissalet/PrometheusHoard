import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { ctx, fromLocal, shortName, toLocal, when } from "../format.js";
import { onDialog, openDialog } from "./dialogs.js";
import { useDeploy } from "./deploy.jsx";
import { Busy, ErrorBox, Modal, Spinner, useBusy, useLoad } from "./ui.jsx";

const WORKING = ["unloading", "loading", "opening"];
const list = (names, lang) => new Intl.ListFormat(lang === "en" ? "en-GB" : "es-ES", { type: "conjunction" }).format(names);

export const planTitle = (p, t, lang) => (p.kind === "open" ? t("plan_open", { title: list(p.node_names, lang) }) : t(p.kind === "load" ? "plan_load" : "plan_unload", { title: shortName(p.title) }));

export default function PlanList({ plans, shop }) {
  const { t, lang, ov } = useApp();
  const back = shop?.returns;
  if (!plans.length && !back) return null;
  return (
    <section aria-labelledby="eq-planes">
      <div className="eq-cab"><h2 id="eq-planes">{t("plans")}</h2></div>
      <ul className="eq-lista">
        {plans.map((p) => <PlanRow key={p.id} p={p} />)}
        {back && (
          <li className="plan">
            <time dateTime={back.at ? new Date(back.at * 1000).toISOString() : undefined}>{back.at ? when(back.at, lang) : ""}</time>
            <div className="plan-que">
              <b>{shop.recipe ? t("plan_load", { title: shortName(ov.deployments.find((d) => d.recipe === shop.recipe)?.title) || shop.recipe }) : t("to_model")}</b>
              <span>{[t("mode_workshop"), back.idle && t("back_idle", { n: Math.round(back.idle_min || 10) }), back.demand && t("back_demand")].filter(Boolean).join(". ")}</span>
            </div>
            <div className="plan-hacer"><a className="btn" href="#/taller">{t("nav_workshop")}</a></div>
          </li>
        )}
      </ul>
    </section>
  );
}

function PlanRow({ p }) {
  const { t, lang, notify, changed, kept } = useApp();
  const [busy, run] = useBusy();
  const act = (name, args, said) => run(name, async () => { await api.call(name, { plan: p.id, ...args }); if (said) notify(t(said)); changed(); });
  const why = [p.reason, p.by].filter(Boolean).join(", ");
  const say = {
    scheduled: p.stop_conflicts ? t("plan_replaces") : "", unloading: t("plan_unloading"), loading: t("plan_loading"), opening: t("plan_opening"),
  }[p.state] || "";
  const time = p.state === "scheduled" ? p.at : null;
  return (
    <li className="plan" data-hoard-thing={p.uri}>
      <time dateTime={time ? new Date(time * 1000).toISOString() : undefined}>{WORKING.includes(p.state) ? <Spinner /> : time ? when(time, lang) : ""}</time>
      <div className="plan-que">
        <b>{planTitle(p, t, lang)}</b>
        {[why, say].filter(Boolean).length > 0 && <span>{[why, say].filter(Boolean).join(". ")}</span>}
        {p.error && <span className="mod-mal">{p.state === "failed" ? p.error : `${p.error} ${t("plan_again")}`}</span>}
      </div>
      <div className="plan-hacer">
        {p.state === "scheduled" && <>
          <button type="button" className="btn" disabled={!!kept} onClick={() => openDialog("change", { plan: p })}>{t("change_time")}</button>
          <Busy busy={busy.plan_cancel} disabled={!!kept} onClick={() => act("plan_cancel", {}, "plan_cancelled")}>{t("cancel")}</Busy>
        </>}
        {p.state === "failed" && <>
          <Busy busy={busy.plan_retry} disabled={!!kept} onClick={() => act("plan_retry")}>{t("retry")}</Busy>
          <Busy busy={busy.plan_cancel} disabled={!!kept} onClick={() => act("plan_cancel")}>{t("dismiss")}</Busy>
        </>}
      </div>
    </li>
  );
}

/** The dialogs any page (and Ctrl K) can open: load a model now or later, move a time. */
export function Dialogs() {
  const [open, setOpen] = useState(null);
  useEffect(() => onDialog((name, props) => setOpen({ name, props })), []);
  if (!open) return null;
  const close = () => setOpen(null);
  if (open.name === "load") return <LoadDialog {...open.props} onClose={close} />;
  return <ChangeDialog {...open.props} onClose={close} />;
}

function nextAt(hour) {
  const d = new Date();
  if (d.getHours() >= hour) d.setDate(d.getDate() + 1);
  d.setHours(hour, 0, 0, 0);
  return d.getTime() / 1000;
}

function LoadDialog({ recipe: first, action = "load", onClose }) {
  const { t, lang, ov, nodeName, notify, changed } = useApp();
  const { start } = useDeploy();
  const [busy, run] = useBusy();
  const [recipe, setRecipe] = useState(first || "");
  const [later, setLater] = useState(action === "unload");
  const [at, setAt] = useState(toLocal(nextAt(7)));
  const [replace, setReplace] = useState(true);
  const options = useLoad(() => api.call("deploy_options", {}), []);
  const rows = (options.data?.options || []).filter((r) => first ? r.recipe === first : r.status !== "running");
  const picked = rows.find((r) => r.recipe === recipe);
  const others = picked ? (ov?.deployments || []).filter((d) => d.recipe !== recipe && d.state !== "stopped" && d.nodes.some((n) => picked.nodes.some((x) => x.id === n))) : [];
  const go = () => run("go", async () => {
    const title = picked?.title || recipe;
    if (!later) { onClose(); await start(recipe, title); return; }
    const plan = await api.call("deploy_at", { recipe, action, at: String(fromLocal(at)), stop_conflicts: action === "load" && replace });
    notify(t(action === "load" ? "plan_set_load" : "plan_set_unload", { title, when: when(plan.at, lang) }));
    changed();
    onClose();
  });
  return (
    <Modal title={first ? t(action === "load" ? "plan_load" : "plan_unload", { title: picked?.title || first }) : t("load_model")} onClose={onClose}
      footer={<><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
        <Busy className="btn btn-primary" busy={busy.go} disabled={!recipe || (later && !at)} onClick={go}>{t(action === "unload" ? "unload" : later ? "schedule" : "load")}</Busy></>}>
      {options.error && <ErrorBox error={options.error} onRetry={options.reload} />}
      {options.loading && !options.data && <div className="help"><Spinner /> {t("loading")}</div>}
      {!first && options.data && (rows.length ? (
        <div role="radiogroup" aria-label={t("sec_recipes")} className="divide-list">
          {rows.map((r) => (
            <label key={r.recipe} className="elegir">
              <input type="radio" name="recipe" checked={recipe === r.recipe} onChange={() => setRecipe(r.recipe)} />
              <span className="min-w-0 break-anywhere">{r.title || r.recipe}<small>{[r.nodes.map((n) => nodeName(n.id)).join(", "), r.max_model_len ? t("ctx_n", { n: ctx(r.max_model_len, lang) }) : ""].filter(Boolean).join(". ")}</small></span>
              <small>{r.status === "ready" ? "" : t(`busy_${r.status}`)}</small>
            </label>
          ))}
        </div>
      ) : <p>{t("no_recipes")}</p>)}
      {action === "load" && (
        <div className="seg" role="group" aria-label={t("when")}>
          <button type="button" aria-pressed={!later} onClick={() => setLater(false)}>{t("now")}</button>
          <button type="button" aria-pressed={later} onClick={() => setLater(true)}>{t("at_a_time")}</button>
        </div>
      )}
      {later && <input type="datetime-local" className="field" aria-label={t("when")} value={at} onChange={(e) => setAt(e.target.value)} />}
      {later && others.length > 0 && action === "load" && (
        <label className="flex items-center gap-2 min-h-11"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />{t("replace_then", { names: list(others.map((d) => d.title), lang) })}</label>
      )}
    </Modal>
  );
}

function ChangeDialog({ plan: p, onClose }) {
  const { t, lang, changed, notify } = useApp();
  const [busy, run] = useBusy();
  const [value, setValue] = useState(toLocal(p.at || nextAt(7)));
  const go = () => run("go", async () => {
    const out = await api.call("plan_change", { plan: p.id, at: String(fromLocal(value)) });
    notify(when(out.at, lang));
    changed();
    onClose();
  });
  return (
    <Modal title={planTitle(p, t, lang)} onClose={onClose}
      footer={<><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button><Busy className="btn btn-primary" busy={busy.go} disabled={!value} onClick={go}>{t("save")}</Busy></>}>
      <label className="block"><span className="label">{t("when")}</span><input type="datetime-local" className="field" value={value} onChange={(e) => setValue(e.target.value)} /></label>
    </Modal>
  );
}
