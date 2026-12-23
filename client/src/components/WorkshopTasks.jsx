// The heavy work of the workshop: ask for one, follow it, take its files.
import React, { useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { bytes, rel } from "../format.js";
import { Bar, Busy, Chip, ErrorBox, Field, ICONS, Icon, Modal, Section, Spinner, useBusy, useLoad } from "./ui.jsx";
import { say } from "./workshop-dialogs.jsx";

const FINAL = ["done", "failed", "cancelled"];

async function upload(file) {
  const form = new FormData();
  form.append("files", file, file.name);
  const response = await fetch("/api/workshop/files", { method: "POST", body: form });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.files) throw new Error(data.error || `Error ${response.status}`);
  return data.files[0].upload;
}

function NewTask({ sparks, onClose, onDone }) {
  const { t, lang, notify } = useApp();
  const [busy, run] = useBusy();
  const kinds = useLoad(() => api.call("workshop_kinds", {}), []);
  const usable = (kinds.data?.kinds || []).filter((k) => k.status !== "no");
  const [kindId, setKind] = useState("");
  const [values, setValues] = useState({});
  const [files, setFiles] = useState([]);
  const [paths, setPaths] = useState("");
  const [node, setNode] = useState("");
  const kind = usable.find((k) => k.id === kindId) || usable[0];
  const inputs = kind?.inputs || { max: 0 };
  const shown = (kind?.params || []).filter((p) => p.type !== "json");
  const value = (p) => values[p.id] ?? p.default ?? (p.type === "bool" ? false : "");
  const given = paths.split("\n").map((x) => x.trim()).filter(Boolean);
  const lacks = !kind || shown.some((p) => p.required && !String(value(p)).trim()) || files.length + given.length < (inputs.min || 0);
  const go = () => run("go", async () => {
    const params = {};
    for (const p of shown) {
      const v = value(p);
      if (p.type === "bool") params[p.id] = !!v;
      else if (String(v).trim() === "") continue;
      else if (p.type === "int" || p.type === "number") params[p.id] = Number(String(v).replace(",", "."));
      else params[p.id] = p.type === "choice" ? p.choices.find((c) => String(c.value) === String(v))?.value : v;
    }
    const sent = [];
    for (const f of files) sent.push(await upload(f));
    await api.call("workshop_task_start", { kind: kind.id, params, inputs: [...sent, ...given], node });
    notify(t("ws_queued"));
    onDone();
    onClose();
  });
  const field = (p) => {
    const set = (v) => setValues((old) => ({ ...old, [p.id]: v }));
    const name = say(p.name, lang), hint = p.hint ? say(p.hint, lang) : undefined;
    if (p.type === "bool") return <label key={p.id} className="flex items-center gap-2"><input type="checkbox" checked={!!value(p)} onChange={(e) => set(e.target.checked)} />{name}</label>;
    return (
      <Field key={p.id} label={name} hint={hint}>
        {p.type === "choice" ? <select className="field" value={String(value(p))} onChange={(e) => set(e.target.value)}>{p.choices.map((c) => <option key={c.value} value={String(c.value)}>{say(c, lang) || c.value}</option>)}</select>
          : p.lines ? <textarea className="field" rows={p.lines} value={value(p)} onChange={(e) => set(e.target.value)} />
            : <input className="field" inputMode={p.type === "text" ? undefined : "decimal"} value={value(p)} onChange={(e) => set(e.target.value)} />}
      </Field>
    );
  };
  return (
    <Modal title={t("ws_new_task")} onClose={onClose}
      footer={<><button type="button" className="btn" onClick={onClose}>{t("cancel")}</button><Busy className="btn btn-primary" busy={busy.go} disabled={lacks} onClick={go}>{t("ws_start")}</Busy></>}>
      <ErrorBox error={kinds.error} onRetry={kinds.reload} />
      {!kind ? <p className="help"><Spinner /> {t("loading")}</p> : (
        <>
          <Field label={t("ws_kind")} hint={say(kind.gives, lang)}>
            <select className="field" value={kind.id} onChange={(e) => { setKind(e.target.value); setValues({}); setFiles([]); }}>{usable.map((k) => <option key={k.id} value={k.id}>{say(k.name, lang)}</option>)}</select>
          </Field>
          {inputs.max > 0 && <Field label={say(inputs.label, lang)}><input key={kind.id} type="file" className="field" multiple={inputs.max > 1} accept={inputs.accept?.join(",")} onChange={(e) => setFiles([...e.target.files].slice(0, inputs.max))} /></Field>}
          {shown.filter((p) => !p.advanced).map(field)}
          <details>
            <summary>{t("ws_more")}</summary>
            <div className="space-y-3 pt-2">
              {shown.filter((p) => p.advanced).map(field)}
              <Field label={t("ws_where")}>
                <select className="field" value={node} onChange={(e) => setNode(e.target.value)}><option value="">{t("ws_anywhere")}</option>{sparks.filter((s) => !s.reserved).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
              </Field>
              {inputs.max > 0 && <Field label={t("ws_paths")}><textarea className="field" rows="2" placeholder="spark2:~/work/part.glb" value={paths} onChange={(e) => setPaths(e.target.value)} /></Field>}
            </div>
          </details>
        </>
      )}
    </Modal>
  );
}

function TaskRow({ task: x, onDone }) {
  const { t, lang, notify, confirm } = useApp();
  const [busy, run] = useBusy();
  const [open, setOpen] = useState(false);
  const detail = useLoad(() => (open ? api.call("workshop_task_get", { task: x.id }) : Promise.resolve(null)), [open, x.state]);
  const act = (name) => run(name, async () => { await api.call(name, { task: x.id }); if (name === "workshop_task_retry") notify(t("ws_queued")); onDone(); });
  const remove = async () => {
    if (await confirm({ title: x.title, message: t("ws_remove_msg"), confirmLabel: t("ws_delete"), danger: true })) await act("workshop_task_remove");
  };
  const note = x.state === "queued" ? say(x.waiting, lang) : x.state === "failed" ? say(x.error, lang) : x.state === "done" ? say(x.result?.summary, lang) : say(x.step, lang);
  const files = (x.outputs || []).filter((f) => !/\.log$/.test(f.name));
  return (
    <div className="row-item flex-wrap" data-hoard-thing={`hoard://prometheus/workshop-task/${x.id}`}>
      <div className="min-w-0 flex-1" style={{ flexBasis: 220 }}>
        <div className="break-anywhere">{x.title}</div>
        <div className="help break-anywhere">{[say(x.kind_name, lang), x.node_name, x.finished ? rel(x.finished, lang) : "", note].filter(Boolean).join(" · ")}</div>
        {(x.state === "running" || x.state === "sending") && <Bar value={x.progress || 0} alarm={false} thin />}
      </div>
      <Chip className={x.state === "failed" ? "chip-danger" : x.state === "done" ? "chip-accent" : FINAL.includes(x.state) ? "" : "chip-amber"}>{t(`ws_t_${x.state}`)}</Chip>
      <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen(!open)}>{t("ws_details")}</button>
      {FINAL.includes(x.state) ? <>
        <Busy className="btn btn-sm" busy={busy.workshop_task_retry} onClick={() => act("workshop_task_retry")}>{t("ws_again")}</Busy>
        <Busy className="btn btn-sm btn-danger" busy={busy.workshop_task_remove} onClick={remove}>{t("ws_delete")}</Busy>
      </> : <Busy className="btn btn-sm" busy={busy.workshop_task_cancel} onClick={() => act("workshop_task_cancel")}>{t("cancel")}</Busy>}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2 w-full">
          {files.slice(0, 40).map((f) => <a key={f.name} className="btn btn-sm" href={f.url} download={f.name.split("/").pop()}><Icon d={ICONS.download} size={13} />{f.name} · {bytes(f.size, lang)}</a>)}
        </div>
      )}
      {open && (
        <div className="w-full">
          <ErrorBox error={detail.error} onRetry={detail.reload} />
          {detail.data && <pre className="mono help" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{(detail.data.log || "").split("\n").filter((l) => !l.startsWith("@@")).slice(-14).join("\n") || t("ws_no_log")}</pre>}
        </div>
      )}
    </div>
  );
}

export default function WorkshopTasks({ status, onDone }) {
  const { t } = useApp();
  const [adding, setAdding] = useState(false);
  const work = status.tasks || { active: [], recent: [] };
  const rows = [...work.active, ...work.recent];
  return (
    <Section id="sec-tasks" title={t("ws_tasks")} count={rows.length || undefined} actions={<button type="button" className="btn btn-sm" onClick={() => setAdding(true)}><Icon d={ICONS.plus} size={13} />{t("ws_new_task")}</button>}>
      {rows.length ? <div className="panel p-0 divide-list">{rows.map((x) => <TaskRow key={x.id} task={x} onDone={onDone} />)}</div> : <p className="help panel">{t("ws_no_tasks")}</p>}
      {adding && <NewTask sparks={status.sparks} onClose={() => setAdding(false)} onDone={onDone} />}
    </Section>
  );
}
