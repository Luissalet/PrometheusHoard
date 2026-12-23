// Turning Sparks into a workshop and back. Each window first asks the server what would happen (workshop_plan).
import React, { useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { Busy, ErrorBox, Field, Modal, Spinner, useBusy, useLoad } from "./ui.jsx";

export const say = (x, lang) => (x && typeof x === "object" ? x[lang] || x.es || x.en || "" : x || "");
export const span = (s, t) => (s < 90 ? t("ws_sec", { n: Math.round(s) }) : t("ws_min", { n: Math.round(s / 60) }));

const hhmm = (ts) => new Date(ts * 1000).toTimeString().slice(0, 5);

function useReturns(current) {
  const [v, setV] = useState({ atOn: !!current?.at, at: current?.at ? hhmm(current.at) : "07:00", idle: !!current?.idle, idleMin: Math.round(current?.idle_min || 10), demand: !!current?.demand });
  const value = {
    ...(v.atOn && v.at ? { at: v.at } : {}),
    ...(v.idle ? { idle: true, idle_min: Math.max(1, Number(v.idleMin) || 10) } : {}),
    ...(v.demand ? { demand: true } : {}),
  };
  return [v, (patch) => setV((old) => ({ ...old, ...patch })), Object.keys(value).length ? value : null];
}

function ReturnFields({ v, set }) {
  const { t } = useApp();
  return (
    <fieldset className="space-y-2">
      <legend className="label">{t("ws_comeback")}</legend>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2"><input type="checkbox" checked={v.atOn} onChange={(e) => set({ atOn: e.target.checked })} />{t("ws_at")}</label>
        <input type="time" className="field" style={{ width: "auto" }} aria-label={t("ws_at")} value={v.at} onChange={(e) => set({ at: e.target.value, atOn: true })} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2"><input type="checkbox" checked={v.idle} onChange={(e) => set({ idle: e.target.checked })} />{t("ws_idle")}</label>
        <input type="number" min="1" className="field" style={{ width: 76 }} aria-label={t("ws_idle_min")} value={v.idleMin} onChange={(e) => set({ idleMin: e.target.value, idle: true })} />
        <span>min</span>
      </div>
      <label className="flex items-center gap-2"><input type="checkbox" checked={v.demand} onChange={(e) => set({ demand: e.target.checked })} />{t("ws_demand")}</label>
    </fieldset>
  );
}

function Preview({ plan }) {
  const { t, lang } = useApp();
  if (plan.error) return <ErrorBox error={plan.error} onRetry={plan.reload} />;
  const p = plan.data;
  if (!p || plan.loading) return <p className="help"><Spinner /> {t("loading")}</p>;
  return (
    <div className="space-y-2" aria-live="polite">
      {p.blockers.map((w, i) => <div key={i} className="banner banner-danger">{say(w, lang)}</div>)}
      {p.warnings.map((w, i) => <div key={i} className="banner banner-warn">{say(w, lang)}</div>)}
      {(p.unloads || []).map((u) => <p key={u.recipe}>{t("ws_unloads", { title: u.title })}</p>)}
      {(p.stops || []).map((s) => <p key={s.node}>{t("ws_stops", { name: s.name, what: [...s.working.map((d) => d.name), ...(s.quiet ? [t("ws_quiet", { n: s.quiet })] : [])].join(", ") })}</p>)}
      {p.seconds > 0 && <p className="help">{t("ws_takes", { time: span(p.seconds, t) })}</p>}
    </div>
  );
}

function Grace({ value, onChange }) {
  const { t } = useApp();
  return (
    <Field label={t("ws_warn")}>
      <select className="field" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">2 min</option><option value="0">{t("ws_warn_no")}</option><option value="300">5 min</option><option value="600">10 min</option>
      </select>
    </Field>
  );
}

const foot = (t, onClose, button) => <><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>{button}</>;

export function OpenDialog({ status, only, onClose, onDone }) {
  const { t, lang, notify } = useApp();
  const [busy, run] = useBusy();
  const usable = (s) => s.mode !== "offline" && s.mode !== "workshop" && !s.reserved;
  const wanted = status.sparks.filter((s) => usable(s) && only?.includes(s.id));
  const [nodes, setNodes] = useState(() => (wanted.length ? wanted : status.sparks.filter(usable)).map((s) => s.id));
  const [rest, setRest] = useState("");
  const [later, setLater] = useState(false);
  const [from, setFrom] = useState("23:00");
  const [returns, setReturns, back] = useReturns(status.returns);
  const plan = useLoad(() => (nodes.length ? api.call("workshop_plan", { action: "open", nodes, ...(rest ? { rest } : {}) }) : Promise.resolve(null)), [nodes.join(","), rest]);
  const ready = nodes.length && plan.data && !plan.loading && !plan.error && (later || !plan.data.blockers.length);
  const go = () => run("go", async () => {
    const out = await api.call("workshop_open", { nodes, rest, returns: back, ...(later ? { at: from } : { expected: (plan.data.unloads || []).map((u) => u.recipe) }) });
    if (later) notify(t("sch_saved", { when: new Date(out.at * 1000).toLocaleTimeString(lang === "en" ? "en-GB" : "es-ES", { hour: "2-digit", minute: "2-digit" }) }));
    onDone();
    onClose();
  });
  return (
    <Modal title={t("ws_open")} onClose={onClose} footer={foot(t, onClose, <Busy className="btn btn-primary" busy={busy.go} disabled={!ready} onClick={go}>{t(later ? "sch_do" : "ws_open")}</Busy>)}>
      <fieldset className="space-y-1">
        <legend className="label">{t("ws_which")}</legend>
        {status.sparks.map((s) => (
          <label key={s.id} className="flex items-center gap-2">
            <input type="checkbox" disabled={!usable(s)} checked={nodes.includes(s.id)} onChange={(e) => setNodes((n) => (e.target.checked ? [...n, s.id] : n.filter((x) => x !== s.id)))} />
            {s.name}{s.reserved && <span className="help">{say(s.reserved, lang)}</span>}
          </label>
        ))}
      </fieldset>
      {(rest || plan.data?.rest_choices?.length > 0) && (
        <Field label={t("ws_rest")}>
          <select className="field" value={rest} onChange={(e) => setRest(e.target.value)}>
            <option value="">{t("ws_nothing")}</option>
            {(plan.data?.rest_choices || []).map((r) => <option key={r.recipe} value={r.recipe}>{r.title}</option>)}
          </select>
        </Field>
      )}
      <ReturnFields v={returns} set={setReturns} />
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2"><input type="checkbox" checked={later} onChange={(e) => setLater(e.target.checked)} />{t("ws_later")}</label>
        {later && <input type="time" className="field" style={{ width: "auto" }} aria-label={t("ws_later")} value={from} onChange={(e) => setFrom(e.target.value)} />}
      </div>
      {nodes.length > 0 && <Preview plan={plan} />}
    </Modal>
  );
}

export function CloseDialog({ status, first, onClose, onDone }) {
  const { t } = useApp();
  const [busy, run] = useBusy();
  const recipes = status.recipes.filter((r) => r.nodes.length);
  const [recipe, setRecipe] = useState(recipes.some((r) => r.recipe === first) ? first : status.model.recipe || recipes[0]?.recipe || "");
  const [also, setAlso] = useState(true);
  const [grace, setGrace] = useState("");
  const args = { recipe, only: !also, ...(grace === "" ? {} : { grace_s: Number(grace) }) };
  const plan = useLoad(() => api.call("workshop_plan", { action: "close", ...args }), [recipe, also, grace]);
  const ready = plan.data && !plan.loading && !plan.error && !plan.data.blockers.length;
  const go = () => run("go", async () => { await api.call("workshop_close", args); onDone(); onClose(); });
  return (
    <Modal title={t("ws_close")} onClose={onClose} footer={foot(t, onClose, <Busy className="btn btn-primary" busy={busy.go} disabled={!ready} onClick={go}>{t("ws_close_do")}</Busy>)}>
      <Field label={t("ws_recipe")}>
        <select className="field" value={recipe} onChange={(e) => setRecipe(e.target.value)}>{recipes.map((r) => <option key={r.recipe} value={r.recipe}>{r.title}</option>)}</select>
      </Field>
      {plan.data?.also?.length > 0 && <label className="flex items-center gap-2"><input type="checkbox" checked={also} onChange={(e) => setAlso(e.target.checked)} />{t("ws_also", { names: plan.data.also.map((x) => x.title).join(", ") })}</label>}
      <Grace value={grace} onChange={setGrace} />
      <Preview plan={plan} />
    </Modal>
  );
}

export function LeaveDialog({ node, onClose, onDone }) {
  const { t } = useApp();
  const [busy, run] = useBusy();
  const [grace, setGrace] = useState("");
  const args = { nodes: [node.id], ...(grace === "" ? {} : { grace_s: Number(grace) }) };
  const plan = useLoad(() => api.call("workshop_plan", { action: "leave", ...args }), [node.id, grace]);
  const ready = plan.data && !plan.loading && !plan.error && !plan.data.blockers.length;
  const go = () => run("go", async () => { await api.call("workshop_close", { load: false, ...args }); onDone(); onClose(); });
  return (
    <Modal title={t("ws_leave_title", { name: node.name })} onClose={onClose} footer={foot(t, onClose, <Busy className="btn btn-primary" busy={busy.go} disabled={!ready} onClick={go}>{t("ws_leave_do")}</Busy>)}>
      <Grace value={grace} onChange={setGrace} />
      <Preview plan={plan} />
    </Modal>
  );
}

export function ReturnsDialog({ current, onClose, onDone }) {
  const { t } = useApp();
  const [busy, run] = useBusy();
  const [returns, setReturns, back] = useReturns(current);
  const go = () => run("go", async () => { await api.call("workshop_return", { returns: back }); onDone(); onClose(); });
  return (
    <Modal title={t("ws_comeback")} onClose={onClose} footer={foot(t, onClose, <Busy className="btn btn-primary" busy={busy.go} onClick={go}>{t("save")}</Busy>)}>
      <ReturnFields v={returns} set={setReturns} />
    </Modal>
  );
}
