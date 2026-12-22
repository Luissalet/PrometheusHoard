import React from "react";
import { useApp } from "../context.js";
import { num } from "../format.js";
import { Chip, Section } from "./ui.jsx";

const TONE = { go: "chip-ok", slow: "chip-amber", pause: "chip-danger", unknown: "" };

/** What the GPU temperature of the Sparks allows a long run to do now, with the rule and the reading of each one. */
export default function Heat() {
  const { t, lang, ov } = useApp();
  const h = ov?.thermal;
  if (!h?.sparks?.length) return null;
  const c = (v) => (v == null ? "—" : `${num(v, 0, lang)} °C`);
  return (
    <Section title={t("heat_title")} actions={<Chip className={TONE[h.advice]}>{t(`heat_${h.advice}`)}</Chip>}>
      <div className="panel space-y-2">
        <p aria-live="polite">{t(`heat_${h.advice}_help`)}</p>
        <div className="flex flex-wrap gap-2">
          {h.sparks.map((s) => (
            <Chip key={s.id} className={TONE[s.level]}>{s.name}: {c(s.temp_c)}{s.throttled ? ` · ${t("heat_throttled")}` : ""}{s.peak_10min_c != null ? ` · ${t("heat_peak", { temp: c(s.peak_10min_c) })}` : ""}</Chip>
          ))}
        </div>
        <p className="help">{t("heat_rule", { slow: c(h.rule.slow_c), pause: c(h.rule.pause_c), resume: c(h.rule.resume_c) })}</p>
      </div>
    </Section>
  );
}
