import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { ctx, num, shortTime } from "../format.js";
import { useContextProvider } from "./hooks.js";
import { Chip, ErrorBox, Section, useLoad } from "./ui.jsx";

export const servingHref = (key) => "#/sirviendo?recipe=" + encodeURIComponent(key);
export const recipeHref = (key) => "#/modelos?s=recipes&recipe=" + encodeURIComponent(key);
export const historyHref = (key) => "#/?server=" + encodeURIComponent(key);

export function ServerLinks({ name, live }) {
  const { t } = useApp();
  return <>
    {live && <a className="btn btn-sm" href={servingHref(name)}>{t("nav_serving")}</a>}
    <a className="btn btn-sm" href={historyHref(name)}>{t("incident_incidents")}</a>
  </>;
}

export function Activity({ data }) {
  const { t } = useApp();
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    setExpired(false);
    if (!data.activity?.length) return;
    const timer = setTimeout(() => setExpired(true), 20000);
    return () => clearTimeout(timer);
  }, [data]);
  return data.activity?.map(({ recipe, running, waiting }) => (
    <p key={recipe} className="help break-anywhere">
      <a className="btn-link" href={servingHref(recipe)}>{t("nav_serving")} · {recipe}</a>
      {" · "}{expired ? t("compare_expired") : running == null && waiting == null ? t("compare_unknown") :
        t("compare_counts", { running: running ?? "?", waiting: waiting ?? "?" })}
    </p>
  ));
}

const defaults = { search: "", kind: "", node: "", min_context: "", available_only: false };

export default function DeploymentOptions() {
  const { t, lang, version } = useApp();
  const [revision, setRevision] = useState(0);
  const [filters, setFilters] = useState(defaults);
  const { data, loading, error } = useLoad(() => api.call("deploy_options"), [revision, version]);
  const refresh = () => setRevision((value) => value + 1);
  const field = (name) => ({
    value: filters[name], onChange: (event) => setFilters({ ...filters, [name]: event.target.value }),
  });
  const rows = data?.options || [];
  const nodes = new Map(rows.flatMap((r) => r.nodes.map((n) => [n.id, n.name])));
  const kinds = [...new Set(rows.map((r) => r.kind))];
  const matches = rows.filter((r) =>
    (!filters.kind || r.kind === filters.kind) &&
    (!filters.node || r.nodes.some((n) => n.id === filters.node)) &&
    (!filters.available_only || ["ready", "running"].includes(r.status)) &&
    (r.max_model_len || 0) >= Number(filters.min_context) &&
    (r.title + " " + r.recipe).toLowerCase().includes(filters.search.trim().toLowerCase()));
  useContextProvider(() => data && !loading && !error ? {
    kind: "deploy-options", object_id: "compare", title: t("compare"), dirty: false,
    fields: { ...filters, min_context: Number(filters.min_context), checked: data.checked, recipes: matches.map((r) => r.recipe) },
  } : null);

  return (
    <Section id="compare" title={t("compare")} actions={
      <button className="btn btn-sm" type="button" disabled={loading} onClick={refresh}>{t("refresh")}</button>
    }>
      <div className="panel space-y-3">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label>{t("search")}<input className="field mt-1" type="search" {...field("search")} /></label>
          <label>{t("compare_kind")}<select className="field mt-1" {...field("kind")}>
            <option value="">{t("jobs_all")}</option>
            {kinds.map((kind) => <option key={kind}>{kind}</option>)}
          </select></label>
          <label>Spark<select className="field mt-1" {...field("node")}>
            <option value="">{t("power_all")}</option>
            {[...nodes].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select></label>
          <label>{t("compare_context")}<input className="field mt-1" type="number" min="0" step="1" {...field("min_context")} /></label>
        </div>
        <div className="flex items-center flex-wrap gap-3">
          <label className="flex gap-2 items-center min-h-11">
            <input type="checkbox" checked={filters.available_only}
              onChange={(e) => setFilters({ ...filters, available_only: e.target.checked })} />
            {t("compare_available")}
          </label>
          <button type="button" className="btn btn-sm" onClick={() => setFilters(defaults)}>{t("compare_clear")}</button>
          <span className="help" role="status">{loading ? t("loading") : !error &&
            t("compare_results", { n: matches.length, total: rows.length, time: shortTime(data.checked, lang) })}</span>
        </div>
        <p className="help">{t("preview_note")}</p>
      </div>
      <ErrorBox error={error} onRetry={refresh} />
      {!error && !loading && (!matches.length ? <p className="help">{t("compare_empty")}</p> :
        <div className="grid gap-3 lg:grid-cols-2">
          {matches.map((r) => (
            <article key={r.recipe} className="panel min-w-0 space-y-2 break-anywhere">
              <h3><a className="btn-link" href={recipeHref(r.recipe)}>{r.title || r.recipe}</a></h3>
              <p className="help">{r.recipe} · {r.kind} · {t("context")} {ctx(r.max_model_len, lang)}</p>
              <div className="flex flex-wrap gap-1">
                {r.preferred && <Chip className="chip-accent">{t("default_endpoint")}</Chip>}
                {r.nodes.map((n) => <Chip key={n.id} className={!n.online ? "chip-danger" : ""}>
                  {n.name}{!n.online ? " · " + t("preview_offline_node") :
                    r.status !== "running" && n.shortfall_bytes > 0 &&
                    " · " + t("preview_deficit", { value: num(Math.ceil(n.shortfall_bytes / 1e8) / 10, 1, lang) + " GB" })}
                </Chip>)}
              </div>
              <p className="help">{t("memory_per_spark")} · {r.memory_gb ? r.memory_gb + " GB" : t("sv_no_data")}</p>
              <strong className="block">{t("preview_" + r.status)}</strong>
              {r.preferred_conflict && <p className="banner banner-warn">{t("preview_preferred", { name: r.preferred_conflict })}</p>}
              {r.external_conflicts.length > 0 && <p className="banner banner-warn">{t("preview_external", { names: r.external_conflicts.join(", ") })}</p>}
              <Activity data={r} />
            </article>
          ))}
        </div>)}
    </Section>
  );
}
