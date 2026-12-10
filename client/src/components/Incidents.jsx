import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { clock } from "../format.js";
import { incidentText } from "../incident-i18n.js";
import { FamilyCopy, FamilyRelated, useFamilyArrival } from "./Family.jsx";
import { Busy, Chip, ErrorBox, Section, useLoad } from "./ui.jsx";

const incidentHref = (id) => '#/?incident=' + encodeURIComponent(id);

export default function Incidents() {
  const { t, lang, route, ov, version } = useApp();
  const copy = (key) => incidentText(lang, key);
  const id = route.query.get("incident");
  const [past, setPast] = useState(false);
  const activeIds = (ov?.alerts?.active || []).map((item) => item.id).join(",");
  const load = useLoad(() => api.call("alerts", { hours: 24 * 730, limit: 500 }), [activeIds, version]);
  const items = load.data?.incidents || [];
  const selected = id && items.find((item) => item.id === id);
  const showPast = selected ? Boolean(selected.ended) : past;
  const visible = items.filter((item) => Boolean(item.ended) === showPast);
  const fromFamily = route.query.get("from") === "family";
  const titleRef = useFamilyArrival(fromFamily, selected?.name, selected?.id);

  useEffect(() => {
    if (fromFamily || !selected || !titleRef.current) return;
    titleRef.current.focus({ preventScroll: true });
    titleRef.current.scrollIntoView({ block: "nearest" });
  }, [selected?.id, fromFamily, titleRef]);

  function selectFilter(value) {
    setPast(value);
    if (id) window.location.hash = "#/";
  }

  return (
    <Section id="incidents" title={copy("incidents")} count={load.data?.active.length}
      actions={
        <>
          <button type="button" className="btn btn-sm min-h-11" aria-pressed={!showPast} onClick={() => selectFilter(false)}>{copy("open")}</button>
          <button type="button" className="btn btn-sm min-h-11" aria-pressed={showPast} onClick={() => selectFilter(true)}>{copy("past")}</button>
        </>
      }>
      {load.loading && <p role="status" className="help">{t("loading")}</p>}
      <ErrorBox error={load.error} onRetry={load.reload} />
      {load.data?.enabled === false && <p className="help">{copy("monitoringOff")}</p>}
      {load.data && !load.error && id && !selected && <p role="status" className="help">{copy("missing")}</p>}
      {selected && <IncidentDetail key={selected.id} item={selected} titleRef={titleRef} onSaved={load.reload} />}
      {load.data && (visible.length ? (
        <ul className="panel p-0 divide-list">
          {visible.map((item) => (
            <li key={item.id}>
              <a className="row-item flex-wrap min-h-11" href={incidentHref(item.id)} aria-current={id === item.id ? "location" : undefined}>
                <span className="min-w-0 flex-1 wrap-anywhere">{item.name}</span>
                <span className="help num">{clock(item.started, lang)}</span>
                <Chip>{copy(item.expected ? "expected" : item.review?.reviewed ? "checked" : "unchecked")}</Chip>
              </a>
            </li>
          ))}
        </ul>
      ) : <p className="help">{copy(showPast ? "nonePast" : "noneOpen")}</p>)}
    </Section>
  );
}

function IncidentDetail({ item, titleRef, onSaved }) {
  const { lang } = useApp();
  const copy = (key) => incidentText(lang, key);
  const [reviewed, setReviewed] = useState(item.review?.reviewed ?? false);
  const [note, setNote] = useState(item.review?.note ?? "");
  const [busy, setBusy] = useState(null);
  const [publication, setPublication] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const node = item.node && encodeURIComponent(item.node);
  const relatedTrigger = useRef(null);

  async function save(action) {
    setBusy(action);
    setError(null);
    setSaved(false);
    setPublication(null);
    try {
      await api.call("incident_review", { incident_id: item.id, reviewed, note });
      setSaved(true);
      await onSaved();
      if (action === "publish") setPublication(await api.call("incident_publish", { incident_id: item.id }));
    } catch (issue) {
      setError(issue);
    } finally {
      setBusy(null);
    }
  }

  return (
    <article className="panel space-y-3">
      <header className="flex flex-wrap items-center gap-2">
        <h3 ref={titleRef} tabIndex={-1} className="min-w-0 wrap-anywhere">{item.name}</h3>
        <Chip>{copy(item.ended ? "closedState" : "openState")}</Chip>
        {item.expected && <Chip>{copy("expected")}</Chip>}
        <FamilyCopy kind="incident" id={item.id} />
        <span ref={relatedTrigger} />
      </header>
      <dl className="flex flex-wrap gap-x-4 gap-y-1 help">
        <div><dt className="inline">{copy("starts")} </dt><dd className="inline num">{clock(item.started, lang)}</dd></div>
        {item.ended && <div><dt className="inline">{copy("ends")} </dt><dd className="inline num">{clock(item.ended, lang)}</dd></div>}
      </dl>
      {item.error && <p className="help wrap-anywhere">{item.error}</p>}
      {node && (
        <div className="flex flex-wrap gap-2">
          <a className="btn btn-sm min-h-11" href={'#/spark/' + node}>{copy("spark")}</a>
          <a className="btn btn-sm min-h-11" href={'#/historial/' + node}>{copy("history")}</a>
        </div>
      )}
      <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); save("save"); }} aria-label={copy("followUp")}>
        <label className="block">
          {copy("note")}
          <textarea className="field block mt-1" rows={3} value={note} disabled={Boolean(busy)}
            onChange={(event) => { setNote(event.target.value); setSaved(false); setPublication(null); }} />
        </label>
        <label className="flex w-fit min-h-11 items-center gap-2">
          <input type="checkbox" checked={reviewed} disabled={Boolean(busy)}
            onChange={(event) => { setReviewed(event.target.checked); setSaved(false); setPublication(null); }} />
          {copy("check")}
        </label>
        <div className="flex flex-wrap gap-2">
          <Busy busy={busy === "save"} disabled={Boolean(busy)} className="btn btn-primary min-h-11" type="submit">{copy("save")}</Busy>
          <Busy busy={busy === "publish"} disabled={Boolean(busy) || !note.trim()} className="btn min-h-11" onClick={() => save("publish")}>
            {copy("publish")}
          </Busy>
        </div>
        <ErrorBox error={error} />
        {saved && !publication && <p className="help" role="status">{copy("saved")}</p>}
        {publication && (
          <div className="flex flex-wrap items-center gap-2" role="status">
            <p className="help">{copy(publication.ok ? "published" : publication.queued ? "queued" : "publishFailed")}</p>
            {publication.ok && <FamilyCopy address={publication.uri} />}
          </div>
        )}
      </form>
      <FamilyRelated kind="incident" id={item.id} title={item.name} indicator={relatedTrigger} />
    </article>
  );
}
