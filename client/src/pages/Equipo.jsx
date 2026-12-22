import React from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { bytes, gib, nameDetail, num, pct, rate, uptime, rel, shortName } from "../format.js";
import { Bar, Icon, ICONS, MenuButton, Section, Spinner, useLoad, useNarrow } from "../components/ui.jsx";
import { Sparkline, niceMax } from "../components/charts.jsx";
import { useHistories, usePoll } from "../components/hooks.js";
import { PowerButton, powerItems, powerState } from "../components/power.jsx";
import { columns, fabricOf, mainDisk, memFrac } from "../components/node.js";
import { servingHref, recipeHref } from "../components/DeploymentOptions.jsx";
import { useDeploy } from "../components/deploy.jsx";
import { openDialog } from "../components/dialogs.js";
import { alertLine } from "../components/alerts.js";
import PlanList from "../components/Plans.jsx";
import FabricPairs from "../components/FabricPairs.jsx";
import Incidents, { incidentHref } from "../components/Incidents.jsx";

const INK = "var(--hoard-tinta-2)";
const SOFT = "var(--hoard-tinta-3)";
const said = (text, lang) => (text && typeof text === "object" ? text[lang] || text.es || "" : text || "");
const has = (v) => v !== null && v !== undefined;

/** The first page: what needs a person, which model answers, what is scheduled, and each Spark in one line. */
export default function Equipo({ query }) {
  const { t, lang, ov, ovError, kept } = useApp();
  const narrow = useNarrow(761);
  const nodes = ov?.nodes || [];
  const hist = useHistories(narrow ? [] : nodes.filter((n) => n.online).map((n) => n.id), 10, 4000);
  const serving = useLoad(() => api.serving(), []);
  usePoll(() => serving.reload(), 4000, true);
  if (!ov) return ovError ? null : <Loading />;
  const live = (ov.deployments || []).filter((d) => ["running", "starting", "stopping", "failed", "unknown"].includes(d.state));
  const detected = ov.detected || [];
  const figures = Object.fromEntries((serving.data?.endpoints || []).map((e) => [e.recipe, e]));
  const c = ov.cluster || {};
  const quiet = !live.length && !detected.length;
  const alarms = (ov.alerts?.active || []);
  const news = [...(ov.events || [])].reverse().filter((e) => !/\b(start|stop)\.sh\b/.test(e.title || "") && (!/^workshop\.chang|^workshop\.closing/.test(e.type) || e.state === "failed")).slice(0, 6);      // a recipe's own steps are in Modelos
  const follow = query.get("incident") || query.get("server") || alarms.length > 0;
  return (
    <div className="eq">
      <Attention ov={ov} />

      <section aria-labelledby="eq-mod">
        <div className="eq-cab">
          <h2 id="eq-mod">{t(quiet ? "no_model" : live.length + detected.length === 1 ? "one_model" : "loaded_models")}</h2>
          <button type="button" className={`btn ${quiet ? "btn-primary" : ""}`} disabled={!!kept} onClick={() => openDialog("load")}>{t(quiet ? "load_model" : "load_another")}</button>
        </div>
        {!quiet && (
          <ul className="eq-lista">
            {live.map((d) => <Model key={d.recipe} d={d} e={figures[d.recipe]} />)}
            {detected.map((x) => <Model key={x.recipe} d={{ ...x, state: x.up ? "running" : "starting", detected: true }} e={figures[x.recipe]} />)}
          </ul>
        )}
      </section>

      <PlanList plans={ov.plans || []} shop={ov.workshop} />

      <section aria-labelledby="eq-sparks">
        <div className="eq-cab">
          <h2 id="eq-sparks">{t("sparks_on", { n: c.online ?? 0, total: c.total ?? 0 })}{has(c.power_w) ? `, ${num(c.power_w, 0, lang)} W` : ""}</h2>
          {nodes.length > 0 && <PowerButton nodes={nodes} />}
        </div>
        {nodes.length ? (
          <ul className="eq-lista">{nodes.map((n) => <SparkRow key={n.id} node={n} samples={hist[n.id]} narrow={narrow} />)}</ul>
        ) : <div className="empty"><b>{t("no_sparks")}</b><a className="btn btn-primary" href="#/ajustes">{t("go_settings")}</a></div>}
      </section>

      {(ov.jobs || []).length > 0 && (
        <section aria-labelledby="eq-jobs">
          <div className="eq-cab"><h2 id="eq-jobs">{t("jobs_running")}</h2></div>
          <ul className="eq-lista">
            {ov.jobs.map((j) => (
              <li key={j.id} data-hoard-thing={`hoard://prometheus/job/${j.id}`}><a className="row-item" href={"#/modelos?s=jobs&from=cluster&job=" + encodeURIComponent(j.id)}>
                <span className="min-w-0 flex-1">
                  <span className="block trunc">{j.title}</span>
                  <Bar value={j.progress ?? 0} alarm={false} thin className={has(j.progress) ? "" : "bar-indeterminate"} />
                </span>
                <span className="help num">{has(j.progress) ? pct(j.progress * 100, lang) : ""}</span>
              </a></li>
            ))}
          </ul>
        </section>
      )}

      {follow && <Incidents />}

      {news.length > 0 && (
        <Section title={t("activity")}>
          <ul className="eq-lista">
            {news.map((e, i) => (
              <li key={`${e.t}-${i}`} className="row-item">
                <span className="min-w-0 flex-1 trunc">{eventText(e, t, ov)}</span>
                <span className="help shrink-0">{rel(e.t, lang)}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      <FabricPairs nodes={nodes} />
    </div>
  );
}

function Loading() {
  const { t } = useApp();
  return <div className="flex items-center gap-2 help" role="status"><Spinner /> {t("loading")}</div>;
}

/** What a person has to look at: outages, heat, GPU errors. Nothing at all when all is well. */
function Attention({ ov }) {
  const { t, lang } = useApp();
  const waits = (ov.waits || []).map((w) => ({ key: w.id, text: said(w.title, lang), href: `#/vigilancia?aviso=${encodeURIComponent(w.id)}`, more: said(w.body, lang) }));      // what the watch could not mend
  const rows = (ov.alerts?.active || []).filter((a) => !a.expected && !waits.some((w) => w.text.includes(a.name))).map((a) => ({ key: a.id, text: alertLine(a, t, lang), href: incidentHref(a.id), more: a.error }));
  rows.unshift(...waits);
  const heat = ov.thermal;
  if (heat && ["slow", "pause"].includes(heat.advice) && !rows.some((r) => /°C/.test(r.text))) {
    const hot = (heat.sparks || []).filter((s) => ["slow", "pause"].includes(s.level));
    rows.push({ key: "heat", text: t(`heat_${heat.advice}`), more: hot.map((s) => `${s.name}, ${num(s.temp_c, 0, lang)} °C`).join("; "), href: "#/historial" });
  }
  for (const [id, n] of Object.entries(ov.xid?.by_node || {})) {
    if (n) rows.push({ key: `xid-${id}`, text: t("xid_row", { n, name: ov.nodes.find((x) => x.id === id)?.name || id }), href: "#/sirviendo" });
  }
  if (!rows.length) return null;
  return (
    <section className="banner banner-danger" role="alert" aria-label={t("attention")}>
      {rows.map((r) => <div key={r.key} className="py-1"><a href={r.href}>{r.text}</a>{r.more && <span className="help block trunc">{r.more}</span>}</div>)}
    </section>
  );
}

function Model({ d, e }) {
  const { t, lang, nodeName, kept } = useApp();
  const { busy, stop, restart } = useDeploy();
  const now = e?.now || {};
  const speed = (e?.series || []).map((p) => p.decode_tps);
  const moving = d.state === "starting" || d.state === "stopping";
  const bad = d.state === "failed" || (d.state === "running" && e?.ok === false) || d.state === "unknown";
  const where = (d.nodes || []).map(nodeName).join(", ");
  const said = d.state === "running" ? (e?.ok === false ? t("dep_unknown") : [t("answers"), has(now.running) ? (now.running ? t("requests_now", { n: now.running }) : t("requests_none")) : "", now.waiting ? t("requests_queue", { n: now.waiting }) : ""].filter(Boolean).join(", "))
    : moving ? (d.message || t(`dep_${d.state}`)) : d.message || t(`dep_${d.state}`);
  const items = [
    { label: t("nav_serving"), icon: ICONS.activity, onClick: () => { window.location.hash = servingHref(d.recipe); } },
    ...(d.detected ? [] : [
      { label: t("open_recipe"), icon: ICONS.recipes, onClick: () => { window.location.hash = recipeHref(d.recipe); } },
      "-",
      { label: t("restart_model"), icon: ICONS.restart, disabled: moving || !!kept, onClick: () => restart(d) },
      { label: t("unload_at"), icon: ICONS.clock, disabled: !!kept, onClick: () => openDialog("load", { recipe: d.recipe, action: "unload" }) },
      { label: t("unload"), icon: ICONS.stop, danger: true, disabled: d.state === "stopping" || !!kept, onClick: () => stop(d) },
    ]),
  ];
  return (
    <li className="mod" data-hoard-thing={`hoard://prometheus/${d.detected ? "serving" : "recipe"}/${d.recipe}`}>
      <a className="mod-que" href={d.state === "running" ? servingHref(d.recipe) : d.detected ? servingHref(d.recipe) : recipeHref(d.recipe)}>
        <b>{shortName(d.title)}</b>
        <span className={bad ? "mod-mal" : ""} role="status">{(moving || busy[`stop-${d.recipe}`]) && <span className="spinner spinner-xs" style={{ marginRight: 6 }} />}{said}</span>
        <span className="help">{where}{nameDetail(d.title) ? `. ${nameDetail(d.title)}` : ""}{d.ready_at ? `. ${t("since_when", { when: rel(d.ready_at, lang) })}` : ""}</span>
      </a>
      {d.state === "running" && has(now.decode_tps) ? (
        <div className="mod-vel">
          <b className="num">{num(now.decode_tps, now.decode_tps < 10 ? 1 : 0, lang)} <small>{t("sv_tps")}</small></b>
          <Sparkline series={[{ data: speed, color: INK }]} max={niceMax(speed.filter(has), 10)} height={30} label={t("sv_generation")} />
        </div>
      ) : <span />}
      <div className="mod-hacer">
        {d.state === "failed" && !d.detected && <button type="button" className="btn" disabled={!!kept} onClick={() => restart(d)}>{t("retry_load")}</button>}
        <MenuButton items={items} align="right" label={t("more_of", { name: d.title })} className="btn">{t("actions")}<Icon d={ICONS.chevronDown} size={14} /></MenuButton>
      </div>
    </li>
  );
}

function SparkRow({ node: n, samples, narrow }) {
  const app = useApp();
  const { t, lang, kept } = app;
  const id = encodeURIComponent(n.id);
  const ps = powerState(n, t);
  const col = columns(samples);
  const fab = fabricOf(n);
  const disk = mainDisk(n);
  const go = (page) => () => { window.location.hash = `#/${page}/${id}`; };
  const models = (n.deployments || []).filter((d) => d.state !== "failed").map((d) => shortName(d.title));
  const shop = ["workshop", "preparing", "closing"].includes(n.mode);
  const sub = shop ? t(`mode_${n.mode}`) : models.length ? models.join(", ") : n.online ? t("free") : ps.label;
  const items = [
    ...(n.reserved && !shop ? [] : [{ label: t(shop ? "to_model" : "to_workshop"), icon: ICONS.wrench, disabled: !!kept || !n.online, onClick: () => { window.location.hash = shop ? "#/taller?go=close" : `#/taller?go=open&nodes=${id}`; } }]),
    { label: t("nav_history"), icon: ICONS.activity, onClick: go("historial") },
    { label: t("nav_files"), icon: ICONS.folder, onClick: go("archivos") },
    { label: t("nav_desktop"), icon: ICONS.desktop, onClick: go("escritorio") },
    "-",
    ...(kept ? [] : powerItems(app, n)),
  ];
  const hot = n.gpu?.temp_c >= 88;
  return (
    <li className={`sk ${n.online || ["off", "sleeping"].includes(n.power_state) ? "" : "sk-mal"}`} data-hoard-thing={`hoard://prometheus/node/${n.id}`}>
      <a className="sk-que" href={`#/spark/${id}`}>
        <b><span className="dot" style={{ background: n.online ? "var(--hoard-bien)" : "var(--hoard-tinta-off)" }} />{n.name}{ps.busy && <span className="spinner spinner-xs" />}</b>
        <span className="sk-sub">{sub}</span>
      </a>
      {n.online ? <>
        <div className="sk-m">
          <div>{t("m_gpu")}<span className="num"><b>{pct(n.gpu?.util, lang)}</b>{has(n.gpu?.temp_c) && <span className={hot ? "mod-mal" : ""}>{`  ${num(n.gpu.temp_c, 0, lang)} °C`}</span>}</span></div>
          {narrow ? <Bar value={(n.gpu?.util || 0) / 100} alarm={false} /> : <Sparkline series={[{ data: col.gpu, color: INK }]} height={18} label={t("m_gpu")} />}
        </div>
        <div className="sk-m">
          <div>{t("m_memory")}<span className="num"><b>{num((n.memory?.used || 0) / 1024 ** 3, 0, lang)}</b>{` / ${gib(n.memory?.total, lang, 0)}`}</span></div>
          <Bar value={memFrac(n)} alarm={false} />
        </div>
        <div className="sk-m sk-red">
          <div>{t("m_fabric_card")}<b className="num">{rate((fab.rx || 0) + (fab.tx || 0), lang)}</b></div>
          <Sparkline series={[{ data: col.fabricRx, color: SOFT }]} max={niceMax(col.fabricRx.filter(has), 1024)} height={18} label={t("m_fabric")} />
        </div>
        <div className="sk-m sk-disco">
          {disk && <><div>{t("disk")}<b className="num">{t("free_n", { free: bytes(disk.free, lang) })}</b></div><Bar value={disk.total ? 1 - disk.free / disk.total : 0} /></>}
        </div>
      </> : (
        <div className="sk-off">
          {n.error_since ? t("no_answer_since", { when: rel(n.error_since, lang) }) : n.uptime_s ? uptime(n.uptime_s, lang) : ""}
          {n.error && !["off", "sleeping"].includes(n.power_state) && <span className="help">{n.error}</span>}
        </div>
      )}
      <span className="sk-mas"><MenuButton items={items} align="right" label={t("more_of", { name: n.name })} className="btn btn-ghost btn-icon"><Icon d={ICONS.more} size={18} strokeWidth={2.6} /></MenuButton></span>
    </li>
  );
}

export function eventText(e, t, ov) {
  const name = (ov?.nodes || []).find((n) => n.id === e.node)?.name || e.name || e.node || "";
  const recipe = shortName((ov?.deployments || []).find((d) => d.recipe === e.recipe)?.title) || e.recipe || "";
  const key = e.type === "workshop.changed" ? "ev_workshop_failed" : `ev_${e.type.replace(/\./g, "_")}`;
  const sparks = (e.nodes || []).map((id) => (ov?.nodes || []).find((n) => n.id === id)?.name || id).join(", ");
  const text = t(key, { name: name || sparks, title: e.recipe ? shortName(e.title) : e.title || "", recipe: recipe || sparks, target: e.name || e.target || "" });
  return text === key ? `${e.type} ${name || recipe || e.title || ""}` : text;
}
