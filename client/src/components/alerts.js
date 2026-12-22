import { rel } from "../format.js";

/** One outage in one line. */
export function alertLine(a, t, lang) {
  const since = rel(a.started, lang);
  if (a.kind === "heat") return t(a.level === "pause" ? "alert_heat_pause" : "alert_heat_slow", { name: a.name, temp: Math.round(a.peak_c || 0), since });
  return a.kind === "spark" ? t("alert_spark_down", { name: a.name, since }) : t("alert_server_down", { name: a.name, since });
}
