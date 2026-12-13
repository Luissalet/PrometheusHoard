import React, { useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { num, shortTime } from "../format.js";
import { Chip, CopyButton, ErrorBox, Spinner, useLoad } from "./ui.jsx";
import { usePoll } from "./hooks.js";

// Request routing: one OpenAI URL that spreads each model's requests over its replicas (Sparks and PC servers).
export default function RouterPanel() {
  const { t, lang } = useApp();
  const load = useLoad(() => api.router(), []);
  usePoll(() => load.reload(), 4000, true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [form, setForm] = useState({ name: "", base_url: "", models: "", served: "" });
  const data = load.data;
  if (!data) return load.error ? <ErrorBox error={load.error} onRetry={load.reload} /> : <div className="help"><Spinner /> {t("loading")}</div>;

  const save = async (changes) => {
    setBusy(true);
    setError(null);
    try {
      await api.call("settings_set", changes);
      await load.reload();
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const extra = data.extra || [];
  const add = async (ev) => {
    ev.preventDefault();
    const item = { ...form, models: form.models.split(",").map((m) => m.trim()).filter(Boolean) };
    if (await save({ router_extra: [...extra, item] })) setForm({ name: "", base_url: "", models: "", served: "" });
  };
  const remove = (name) => save({ router_extra: extra.filter((x) => x.name !== name) });

  return (
    <div className="space-y-3">
      <p className="help">{t("rt_help")}</p>
      <div className="flex flex-wrap items-center gap-2">
        <span className="help">{t("rt_url")}</span>
        <code className="break-all">{data.router_url}</code>
        <CopyButton text={data.router_url} label={t("copy_url")} />
      </div>
      <label className="flex flex-wrap items-center gap-2">
        <span>{t("rt_advertise")}</span>
        <select className="input" value={data.advertise} disabled={busy} onChange={(e) => save({ router_advertise: e.target.value })}>
          <option value="auto">{t("rt_adv_auto")}</option>
          <option value="always">{t("rt_adv_always")}</option>
          <option value="never">{t("rt_adv_never")}</option>
        </select>
      </label>
      {error && <ErrorBox error={error} />}
      {!data.models.length ? <p className="help">{t("rt_none")}</p> : data.models.map((m) => (
        <div key={m.model} className="space-y-1" aria-label={m.model}>
          <div className="flex flex-wrap items-center gap-2">
            <strong className="mono break-all">{m.model}</strong>
            <Chip>{t("rt_replicas", { n: m.replicas })}</Chip>
          </div>
          {m.replicas < 2 && <p className="help">{t("rt_one")}</p>}
          <ul className="space-y-1">
            {m.candidates.map((c) => {
              const st = (data.stats || {})[c.key] || { sent: 0, failed: 0 };
              const best = m.best && m.best.key === c.key;
              return (
                <li key={c.key} className="flex flex-wrap items-center gap-2">
                  <span className="dot" style={{ background: c.up ? "var(--ok)" : "var(--danger)" }} />
                  <span className="break-all">{c.title}</span>
                  {best && <Chip className="chip-accent">{t("rt_best")}</Chip>}
                  {!c.up && <Chip className="chip-amber">{t("rt_down")}</Chip>}
                  <span className="help">{t("rt_score", { n: num(c.score, 2, lang) })} · {c.why}</span>
                  <span className="help">{t("rt_sent", st)}</span>
                </li>
              );
            })}
          </ul>
        </div>
      ))}

      <details>
        <summary>{t("rt_extra")}</summary>
        <p className="help">{t("rt_extra_help")}</p>
        <ul className="space-y-1">
          {extra.map((x) => (
            <li key={x.name} className="flex flex-wrap items-center gap-2">
              <strong>{x.name}</strong><code className="break-all">{x.base_url}</code><span className="help mono">{x.models.join(", ")}</span>
              <button type="button" className="btn btn-sm" disabled={busy} onClick={() => remove(x.name)}>{t("rt_remove")}</button>
            </li>
          ))}
        </ul>
        <form className="flex flex-wrap items-end gap-2" onSubmit={add}>
          <input className="input" required aria-label={t("rt_name")} placeholder={t("rt_name")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="input" required aria-label="base_url" placeholder="http://192.168.0.140:8080/v1" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
          <input className="input" required aria-label={t("rt_models")} placeholder={t("rt_models")} value={form.models} onChange={(e) => setForm({ ...form, models: e.target.value })} />
          <input className="input" aria-label={t("rt_served")} placeholder={t("rt_served")} value={form.served} onChange={(e) => setForm({ ...form, served: e.target.value })} />
          <button type="submit" className="btn btn-sm" disabled={busy}>{t("rt_add")}</button>
        </form>
      </details>

      {(data.decisions || []).length > 0 && (
        <details>
          <summary>{t("rt_recent")}</summary>
          <ul className="help space-y-1">
            {data.decisions.map((d, i) => (
              <li key={i}>{shortTime(d.t, lang)} · <span className="mono">{d.model}</span> → <b>{d.to}</b> · {d.why}
                {d.skipped && d.skipped.length ? ` · ${t("rt_skipped", { list: d.skipped.join(", ") })}` : ""}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
