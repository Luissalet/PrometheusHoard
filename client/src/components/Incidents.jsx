import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { clock, num, shortTime } from "../format.js";
import { FamilyCopy, FamilyRelated, useFamilyArrival } from "./Family.jsx";
import { Busy, Chip, ErrorBox, Section, useLoad } from "./ui.jsx";

export const incidentHref = (id) => '#/?incident=' + encodeURIComponent(id);

export default function Incidents() {
  const { t, lang, route, ov, version } = useApp();
  const id = route.query.get("incident");
  const [past, setPast] = useState(false);
  const [limit, setLimit] = useState(12);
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
    setLimit(12);
    if (id) window.location.hash = "#/";
  }

  return (
    <Section id="incidents" title={t("incident_incidents")} count={load.data && visible.length}
      actions={
        <>
          <button type="button" className="btn btn-sm min-h-11" aria-pressed={!showPast} onClick={() => selectFilter(false)}>{t("incident_open")}</button>
          <button type="button" className="btn btn-sm min-h-11" aria-pressed={showPast} onClick={() => selectFilter(true)}>{t("incident_past")}</button>
        </>
      }>
      {load.loading && <p role="status" className="help">{t("loading")}</p>}
      <ErrorBox error={load.error} onRetry={load.reload} />
      {load.data?.enabled === false && <p className="help">{t("incident_monitoring_off")}</p>}
      {load.data && !load.error && id && !selected && <p role="status" className="help">{t("incident_missing")}</p>}
      {selected && <IncidentDetail key={selected.id} item={selected} titleRef={titleRef} onSaved={load.reload} />}
      {load.data && (visible.length ? (<>
        <ul className="panel p-0 divide-list">
          {visible.slice(0, limit).map((item) => (
            <li key={item.id}>
              <a className="row-item flex-wrap min-h-11" href={incidentHref(item.id)} aria-current={id === item.id ? "location" : undefined}>
                <span className="min-w-0 flex-1 break-anywhere">{item.name}</span>
                <span className="help num">{clock(item.started, lang)}</span>
                <Chip>{t(item.expected ? "incident_expected" : item.review?.reviewed ? "incident_checked" : "incident_unchecked")}</Chip>
              </a>
            </li>
          ))}
        </ul>
        {visible.length > limit && (
          <button type="button" className="btn btn-sm min-h-11" onClick={() => setLimit(limit + 12)}>{t("incident_more")}</button>
        )}
      </>) : <p className="help">{t(showPast ? "incident_none_past" : "incident_none_open")}</p>)}
    </Section>
  );
}

const measures = [
  ["gpu_max", "incident_gpu", "%"], ["mem_avg", "incident_memory", "%"],
  ["temp_max", "incident_temp", "°C"], ["power_max", "incident_power", "W"],
];

function IncidentContext({ item }) {
  const { t, lang, nodeName } = useApp();
  const [revision, setRevision] = useState(0);
  const { data, loading, error } = useLoad(() => api.call("incident_context", { incident_id: item.id }),
    [item.id, item.ended, revision]);
  const refresh = () => setRevision((value) => value + 1);
  if (loading) return <p className="help" role="status">{t("loading")}</p>;
  if (error) return <ErrorBox error={error} onRetry={refresh} />;
  return (
    <section className="space-y-2" aria-label={t("incident_context")}>
      <div className="flex items-center flex-wrap gap-2">
        <h3>{t("incident_context")}</h3>
        <span className="help">{shortTime(data.as_of, lang)}</span>
        <button type="button" className="btn btn-sm" onClick={refresh}>{t("refresh")}</button>
      </div>
      {data.overlaps.length > 0 && (
        <div className="space-y-1">
          <p className="help">{t("incident_overlaps")}</p>
          {data.overlaps.map((other) => (
            <a key={other.id} className="block btn-link break-anywhere" href={incidentHref(other.id)}>
              {other.name} · {clock(other.started, lang)}{other.expected && ` · ${t("incident_expected")}`}
            </a>
          ))}
        </div>
      )}
      <p className="help">{t(data.nodes.length ? "incident_window" : "incident_no_nodes")}</p>
      <div className="grid gap-3 lg:grid-cols-2">
        {data.nodes.map((id) => (
          <table key={id} className="incident-stats">
            <caption className="text-left font-semibold break-anywhere">{nodeName(id)}</caption>
            <thead><tr>
              <th scope="col">{t("incident_metric")}</th>
              {data.periods.map((p) => <th scope="col" key={p.phase}>{t(`incident_${p.phase}`)}</th>)}
            </tr></thead>
            <tbody>
              <tr><th scope="row">{t("incident_minutes")}</th>
                {data.periods.map(({ phase, stats }) => <td key={phase}>{stats[id].minutes}/{stats[id].minutes_total}</td>)}
              </tr>
              {measures.map(([field, label, unit]) => (
                <tr key={field}>
                  <th scope="row">{t(label)}</th>
                  {data.periods.map(({ phase, stats }) => {
                    const value = stats[id][field];
                    return <td key={phase}>{value == null ? "—" : `${num(value, 1, lang)} ${unit}`}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </div>
    </section>
  );
}

function IncidentDetail({ item, titleRef, onSaved }) {
  const { t, lang } = useApp();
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
        <h3 ref={titleRef} tabIndex={-1} className="min-w-0 break-anywhere">{item.name}</h3>
        <Chip>{t(!item.ended ? "incident_open_state" : item.note === "gone" ? "incident_gone" : "hist_inc_closed")}</Chip>
        {item.expected && <Chip>{t("incident_expected")}</Chip>}
        <FamilyCopy kind="incident" id={item.id} />
        <span ref={relatedTrigger} />
      </header>
      <dl className="flex flex-wrap gap-x-4 gap-y-1 help">
        <div><dt className="inline">{t("incident_starts")} </dt><dd className="inline num">{clock(item.started, lang)}</dd></div>
        {item.ended && <div><dt className="inline">{t("incident_ends")} </dt><dd className="inline num">{clock(item.ended, lang)}</dd></div>}
      </dl>
      {item.base_url && <div className="mono help break-anywhere">{item.base_url}</div>}
      {item.note === "gone" && <p className="help">{t("hist_inc_gone")}</p>}
      {item.error && <p className="help break-anywhere">{item.error}</p>}
      {node && (
        <div className="flex flex-wrap gap-2">
          <a className="btn btn-sm min-h-11" href={'#/spark/' + node}>{t("incident_spark")}</a>
          <a className="btn btn-sm min-h-11" href={'#/historial/' + node}>{t("incident_history")}</a>
        </div>
      )}
      <IncidentContext item={item} />
      <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); save("save"); }} aria-label={t("incident_follow_up")}>
        <label className="block">
          {t("incident_note")}
          <textarea className="field block mt-1" rows={3} value={note} disabled={Boolean(busy)}
            onChange={(event) => { setNote(event.target.value); setSaved(false); setPublication(null); }} />
        </label>
        <label className="flex w-fit min-h-11 items-center gap-2">
          <input type="checkbox" checked={reviewed} disabled={Boolean(busy)}
            onChange={(event) => { setReviewed(event.target.checked); setSaved(false); setPublication(null); }} />
          {t("incident_check")}
        </label>
        <div className="flex flex-wrap gap-2">
          <Busy busy={busy === "save"} disabled={Boolean(busy)} className="btn btn-primary min-h-11" type="submit">{t("incident_save")}</Busy>
          <Busy busy={busy === "publish"} disabled={Boolean(busy) || !note.trim()} className="btn min-h-11" onClick={() => save("publish")}>
            {t("incident_publish")}
          </Busy>
        </div>
        <ErrorBox error={error} />
        {saved && !publication && <p className="help" role="status">{t("incident_saved")}</p>}
        {publication && (
          <div className="flex flex-wrap items-center gap-2" role="status">
            <p className="help">{t(publication.ok ? "incident_published" : publication.queued ? "incident_queued" : "incident_publish_failed")}</p>
            {publication.ok && <FamilyCopy address={publication.uri} />}
          </div>
        )}
      </form>
      <FamilyRelated kind="incident" id={item.id} title={item.name} indicator={relatedTrigger} />
    </article>
  );
}
