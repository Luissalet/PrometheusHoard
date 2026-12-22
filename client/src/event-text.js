import { shortName, shortTime } from "./format.js";

/** One event of the feed, said as a person would. What has no phrase of its own is told by its title, never by the name of its type. */
export function eventText(e, t, ov, lang = "es") {
  const nodes = ov?.nodes || [];
  const nameOf = (id) => nodes.find((n) => n.id === id)?.name || id;
  const name = nodes.find((n) => n.id === e.node)?.name || e.name || e.node || "";
  const recipe = shortName((ov?.deployments || []).find((d) => d.recipe === e.recipe)?.title) || e.recipe || "";
  const sparks = (e.nodes || []).map(nameOf).join(", ");
  const own = (typeof e[lang] === "string" && e[lang]) || (typeof e.es === "string" && e.es) || "";
  if (own) return own;
  let key = `ev_${e.type.replace(/\./g, "_")}`;
  if (e.type === "workshop.changed") key = e.state === "failed" ? "ev_workshop_failed" : e.returns ? "ev_workshop_returns" : e.state === "cancelled" ? "ev_workshop_cancelled" : e.operation === "close" ? "ev_workshop_closed" : "ev_workshop_opened";
  else if (e.type === "workshop.changing" && e.operation === "close") key = "ev_workshop_loading";
  else if (e.type === "model.away") key = e.why === "loading" ? "ev_model_loading" : e.why === "down" ? "ev_model_down" : e.back_at ? "ev_model_away_until" : "ev_model_away";
  else if (e.type === "model.back" && e.waiting) key = "ev_model_back_n";
  else if (e.type === "model.pace") key = `ev_model_pace_${["slow", "night", "off"].includes(e.pace) ? e.pace : "normal"}`;
  const text = t(key, {
    name: name || sparks, title: (e.recipe ? shortName(e.title) : e.title) || "", recipe: recipe || sparks, target: e.name || e.target || "",
    at: e.back_at ? shortTime(e.back_at, lang).replace(/:\d\d$/, "") : "", n: e.waiting ?? "", what: [e.app, e.task].filter(Boolean).join(", "),
  });
  return text === key ? e.title || e.name || t("ev_other", { name: name || sparks || recipe }) : text;
}
