// The Sparks as a workshop: unload the model, leave them to heavy work, and bring the model back.
import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { gib } from "../format.js";
import { Bar, Busy, Chip, ErrorBox, Spinner, useBusy, useLoad } from "../components/ui.jsx";
import Scheduled, { whenText } from "../components/Scheduled.jsx";
import WorkshopTasks from "../components/WorkshopTasks.jsx";
import { CloseDialog, LeaveDialog, OpenDialog, ReturnsDialog, say, span } from "../components/workshop-dialogs.jsx";

const TONE = { model: "chip-accent", workshop: "chip-accent", loading: "chip-amber", unloading: "chip-amber", preparing: "chip-amber", closing: "chip-amber", offline: "chip-danger" };

// Between two jobs: the piece it is on, how the last one ended and how long it has been without another; after ten minutes that stands out.
function resting(w, t, lang) {
  const x = w.last, how = x && [x.step, x.state === "done" ? t("ws_did", { time: span(x.seconds || 0, t) }) : x.state === "failed" ? t("ws_went_bad", { why: say(x.error, lang) }) : t("ws_dropped")].filter(Boolean).join(", ");
  const wait = t(w.late ? "ws_idle" : "ws_between", { time: span(w.waiting_s, t) });
  return <>{x ? `${x.piece}: ${how} · ` : ""}{w.late ? <b>{wait}</b> : wait}</>;
}

export default function Taller({ query }) {
  const { t, lang, version, changed } = useApp();
  const [busy, run] = useBusy();
  const load = useLoad(() => api.call("workshop_status", {}), [version]);
  const [dialog, setDialog] = useState(null);
  const st = load.data;
  const running = st?.operation?.state === "running";
  const lively = running || !!st?.tasks?.active?.length;
  const { reload } = load;
  useEffect(() => {
    const id = setInterval(() => { if (!document.hidden) reload(); }, lively ? 2000 : 5000);
    return () => clearInterval(id);
  }, [reload, lively]);
  const done = useCallback(() => { reload(); changed(); }, [reload, changed]);

  // #/taller?go=open&nodes=a,b and ?go=close&recipe=x arrive with their window already open
  const go = query.get("go");
  const loaded = !!st;
  useEffect(() => {
    if (!go || !loaded) return;
    setDialog(go === "close" ? { kind: "close", first: query.get("recipe") || "" } : { kind: "open", only: (query.get("nodes") || "").split(",").filter(Boolean) });
    window.history.replaceState(null, "", "#/taller");
  }, [go, loaded, query]);

  if (!st) return load.error ? <ErrorBox error={load.error} onRetry={reload} /> : <p className="help"><Spinner /> {t("loading")}</p>;
  const op = st.operation;
  const now = op?.steps?.find((s) => s.state === "running");
  const on = st.sparks.filter((s) => s.mode !== "offline");
  const shop = st.sparks.filter((s) => s.mode === "workshop");
  const canOpen = on.some((s) => s.mode !== "workshop" && !s.reserved);
  const canClose = on.length > 0 && st.model.state !== "running" && (st.model.recipe || shop.length > 0) && st.recipes.some((r) => r.nodes.length);
  const back = st.returns;
  const backText = !back ? t("ws_back_none") : [
    back.at ? t("ws_back_at", { time: whenText(back.at, lang) }) : "", back.idle ? t("ws_back_idle", { n: Math.round(back.idle_min) }) : "", back.demand ? t("ws_back_demand") : "",
  ].filter(Boolean).join(" · ");
  const close = () => setDialog(null);
  return (
    <div className="space-y-6">
      <header className="page-head">
        <div className="min-w-0">
          <h1>{t("nav_workshop")}</h1>
          <p className="help">{t("ws_help")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {running ? <Busy busy={busy.cancel} onClick={() => run("cancel", async () => { await api.call("workshop_cancel", {}); done(); })}>{t("cancel")}</Busy> : <>
            {canClose && <button type="button" className="btn" onClick={() => setDialog({ kind: "close" })}>{t("ws_close")}</button>}
            {canOpen && <button type="button" className="btn btn-primary" onClick={() => setDialog({ kind: "open" })}>{t("ws_open")}</button>}
          </>}
        </div>
      </header>

      {running && (
        <div className="panel space-y-2" role="status">
          <b>{t(`ws_op_${op.kind}`, { names: op.names.join(", ") })}</b>
          <Bar value={op.progress || 0} alarm={false} />
          <p className="help">{[say(now?.detail, lang) || say(now?.name, lang), op.left_s != null ? t("ws_left", { time: span(op.left_s, t) }) : ""].filter(Boolean).join(" · ")}</p>
        </div>
      )}
      {op && ["failed", "interrupted"].includes(op.state) && <div className="banner banner-danger">{t("ws_failed")}{op.error ? `: ${say(op.error, lang)}` : ""}</div>}

      {(shop.length > 0 || back) && (
        <div className="panel flex flex-wrap items-center gap-2">
          <span className="flex-1 min-w-0">{backText}</span>
          <button type="button" className="btn btn-sm" onClick={() => setDialog({ kind: "returns" })}>{t("ws_change")}</button>
        </div>
      )}
      {st.demand && !st.sparks.some((s) => s.mode === "model") && <div className="banner banner-warn">{t("ws_asked", { who: st.demand.by })}</div>}

      <div className="panel p-0 divide-list">
        {st.sparks.map((s) => (
          <div key={s.id} className="row-item flex-wrap">
            <div className="min-w-0 flex-1" style={{ flexBasis: 220 }}>
              <b>{s.name}</b>
              <div className="help break-anywhere">
                {[s.model?.title, s.memory?.total ? `${gib(s.memory.used, lang)} / ${gib(s.memory.total, lang)}` : "", s.reserved ? say(s.reserved, lang) : "", s.cpu != null && s.mode !== "offline" ? `CPU ${Math.round(s.cpu)} %` : "", s.gpu != null && s.mode !== "offline" ? `GPU ${Math.round(s.gpu)} %` : "", ...s.doing.slice(0, 4).map((d) => (d.step ? `${d.piece}, ${d.step}` : d.name))].filter(Boolean).join(" · ")}
              </div>
              {s.mode === "workshop" && s.work && !s.work.running && s.work.waiting_s != null && <div className="help break-anywhere">{resting(s.work, t, lang)}</div>}
            </div>
            <Chip className={TONE[s.mode] || ""}>{t(`ws_m_${s.mode}`)}</Chip>
            {s.mode === "workshop" && !running && <button type="button" className="btn btn-sm" onClick={() => setDialog({ kind: "leave", node: s })}>{t("ws_leave_do")}</button>}
          </div>
        ))}
      </div>

      <Scheduled only="open" />
      <WorkshopTasks status={st} onDone={done} />

      {dialog?.kind === "open" && <OpenDialog status={st} only={dialog.only} onClose={close} onDone={done} />}
      {dialog?.kind === "close" && <CloseDialog status={st} first={dialog.first} onClose={close} onDone={done} />}
      {dialog?.kind === "leave" && <LeaveDialog node={dialog.node} onClose={close} onDone={done} />}
      {dialog?.kind === "returns" && <ReturnsDialog current={st.returns} onClose={close} onDone={done} />}
    </div>
  );
}
