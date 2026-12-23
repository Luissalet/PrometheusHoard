// What happens at a set time: a model that loads or unloads, a workshop that opens. The plans live in the server.
import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { Busy, Chip, ErrorBox, Field, Modal, Section, useBusy, useLoad } from "./ui.jsx";

const WORKING = ["unloading", "loading", "opening"];

export const whenText = (ts, lang) => new Date(ts * 1000).toLocaleString(lang === "en" ? "en-GB" : "es-ES", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

const local = (ts) => {
  const d = new Date(ts * 1000);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
const seconds = (value) => String(new Date(value).getTime() / 1000);
const next = (hour) => {
  const d = new Date();
  if (d.getHours() >= hour) d.setDate(d.getDate() + 1);
  d.setHours(hour, 0, 0, 0);
  return d.getTime() / 1000;
};

export function ScheduleDialog({ recipe, title, onClose }) {
  const { t, lang, notify, changed } = useApp();
  const [busy, run] = useBusy();
  const [action, setAction] = useState("load");
  const [at, setAt] = useState(local(next(7)));
  const [replace, setReplace] = useState(false);
  const save = () => run("save", async () => {
    const plan = await api.call("deploy_at", { recipe, action, at: seconds(at), stop_conflicts: action === "load" && replace });
    notify(t("sch_saved", { when: whenText(plan.at, lang) }), "ok", { href: `#/?plan=${plan.id}`, label: t("sch_see") });
    changed();
    onClose();
  });
  return (
    <Modal title={t("sch_title", { title })} onClose={onClose}
      footer={<><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button><Busy className="btn btn-primary" busy={busy.save} disabled={!at} onClick={save}>{t("sch_do")}</Busy></>}>
      <div className="seg" role="group" aria-label={t("sch_what")}>
        {["load", "unload"].map((a) => <button key={a} type="button" aria-pressed={action === a} onClick={() => setAction(a)}>{t(a === "load" ? "load" : "unload")}</button>)}
      </div>
      <Field label={t("sch_when")}><input type="datetime-local" className="field" value={at} onChange={(e) => setAt(e.target.value)} /></Field>
      {action === "load" && <label className="flex items-center gap-2"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />{t("sch_replace")}</label>}
    </Modal>
  );
}

function ChangeDialog({ plan, title, onClose }) {
  const { t, notify, changed, lang } = useApp();
  const [busy, run] = useBusy();
  const [at, setAt] = useState(local(plan.at));
  const save = () => run("save", async () => {
    const out = await api.call("plan_change", { plan: plan.id, at: seconds(at) });
    notify(t("sch_saved", { when: whenText(out.at, lang) }));
    changed();
    onClose();
  });
  return (
    <Modal title={title} onClose={onClose}
      footer={<><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button><Busy className="btn btn-primary" busy={busy.save} disabled={!at} onClick={save}>{t("save")}</Busy></>}>
      <Field label={t("sch_when")}><input type="datetime-local" className="field" value={at} onChange={(e) => setAt(e.target.value)} /></Field>
    </Modal>
  );
}

/** ``focus`` is the plan an address points at; ``only`` keeps one kind. Nothing is shown when there is nothing. */
export default function Scheduled({ focus, only }) {
  const { t, lang, ov, version, changed } = useApp();
  const [busy, run] = useBusy();
  const [editing, setEditing] = useState(null);
  const open = (ov?.plans || []).filter((p) => !only || p.kind === only);
  const missing = !!focus && !!ov && !open.some((p) => p.id === focus);
  const past = useLoad(() => (missing ? api.call("plans_list", { ended: true }) : Promise.resolve(null)), [missing, focus, version]);
  const extra = missing ? (past.data?.plans || []).find((p) => p.id === focus) : null;
  const rows = extra ? [extra, ...open] : open;
  const target = useRef(null);
  const found = rows.some((p) => p.id === focus);
  useEffect(() => { if (found) target.current?.scrollIntoView({ block: "center" }); }, [found, focus]);
  const gone = missing && past.data && !extra;
  if (!rows.length && !gone && !past.error) return null;
  const titleOf = (p) => (p.kind === "open" ? t("sch_open", { names: p.node_names.join(", ") }) : t(p.kind === "load" ? "sch_load" : "sch_unload", { title: p.title }));
  const act = (name, p) => run(`${name}-${p.id}`, async () => { await api.call(name, { plan: p.id }); changed(); });
  return (
    <Section id="sec-scheduled" title={t("sch_section")} count={rows.length || undefined}>
      <ErrorBox error={past.error} onRetry={past.reload} />
      {gone && <p className="help panel">{t("sch_gone")}</p>}
      {rows.length > 0 && (
        <div className="panel p-0 divide-list">
          {rows.map((p) => (
            <div key={p.id} ref={p.id === focus ? target : undefined} className="row-item flex-wrap" aria-current={p.id === focus ? "true" : undefined}
              style={p.id === focus ? { boxShadow: "inset 3px 0 0 var(--accent)" } : undefined} data-hoard-thing={p.uri}>
              <div className="min-w-0 flex-1" style={{ flexBasis: 220 }}>
                <div className="break-anywhere">{titleOf(p)}</div>
                <div className="help">{[whenText(p.at, lang), p.reason, p.by].filter(Boolean).join(" · ")}</div>
                {p.error && <div className="help" style={{ color: "var(--danger)" }}>{p.error}</div>}
              </div>
              {p.state !== "scheduled" && <Chip className={p.state === "failed" ? "chip-danger" : WORKING.includes(p.state) ? "chip-amber" : ""}>{t(`sch_${p.state}`)}</Chip>}
              {p.state === "scheduled" && <>
                <button type="button" className="btn btn-sm" onClick={() => setEditing(p)}>{t("sch_change")}</button>
                <Busy className="btn btn-sm" busy={busy[`plan_cancel-${p.id}`]} onClick={() => act("plan_cancel", p)}>{t("sch_cancel")}</Busy>
              </>}
              {p.state === "failed" && <>
                <Busy className="btn btn-sm" busy={busy[`plan_retry-${p.id}`]} onClick={() => act("plan_retry", p)}>{t("retry")}</Busy>
                {!p.seen && <Busy className="btn btn-sm" busy={busy[`plan_cancel-${p.id}`]} onClick={() => act("plan_cancel", p)}>{t("sch_dismiss")}</Busy>}
              </>}
            </div>
          ))}
        </div>
      )}
      {editing && <ChangeDialog plan={editing} title={titleOf(editing)} onClose={() => setEditing(null)} />}
    </Section>
  );
}
