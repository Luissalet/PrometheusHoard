import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApp } from "../context.js";
import { CopyButton } from "./ui.jsx";
import { familyAddress } from "../family-address.js";

const loadScript = (path) => import(/* @vite-ignore */ path);
const links = loadScript("/api/family/uri-links.js").catch(() => null);
const related = loadScript("/api/family/related.js").catch(() => null);

export function FamilyCopy({ kind, id, address }) {
  const { t } = useApp();
  return <CopyButton text={address || familyAddress(kind, id)} label={t("family_copy")} />;
}

export function useFamilyArrival(enabled, title, identity, announceSource = true) {
  const { t } = useApp();
  const target = useRef(null);
  const announce = useRef(null);
  announce.current = () => {
    const status = document.getElementById("family-arrival-status");
    if (status) status.textContent = t("family_arrived", { title });
  };

  useEffect(() => {
    const node = target.current;
    if (!enabled || !title || !node) return;
    let timer;
    const frame = requestAnimationFrame(() => {
      node.setAttribute("data-hoard-arrived", "");
      node.focus({ preventScroll: true });
      node.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
      if (announceSource) announce.current();
      timer = setTimeout(() => node.removeAttribute("data-hoard-arrived"), 4000);
    });
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      node.removeAttribute("data-hoard-arrived");
    };
  }, [enabled, title, identity, announceSource]);

  return target;
}

export function MissingFamilyItem({ back, label }) {
  const { t } = useApp();
  return <div className="space-y-2" role="status">
    <p>{t("family_missing")}</p>
    <a className="btn btn-sm" href={back}>{label}</a>
  </div>;
}

export function FamilyText({ text, className }) {
  const { lang } = useApp();
  return <hoard-links key={text} class={className} lang={lang}>{text}</hoard-links>;
}

export function FamilyRelated({ kind, id, title, indicator }) {
  const { lang, t } = useApp();
  const host = useRef(null);
  const [count, setCount] = useState(0);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const node = host.current;
    let active = true;
    let handle;
    let slow;
    const updateCount = () => {
      clearTimeout(slow);
      setCount(node.data?.items?.length || 0);
      if (node.state === "loading") {
        slow = setTimeout(() => {
          const status = node.shadowRoot?.querySelector(".live");
          if (status) status.textContent = t("family_slow");
        }, 2000);
      }
      if (node.state === "unavailable") {
        const note = node.shadowRoot?.querySelector(".note");
        if (note) note.textContent = t(node.data?.reason === "memory_unavailable" ? "family_stopped" : "family_unavailable");
      }
    };
    const open = async (event) => {
      if (event.button !== 0 && event.button !== 1) return;
      const link = event.composedPath().find((part) => part.matches?.("a[data-uri]"));
      if (!link) return;
      const item = node.data?.items?.find(({ uri }) => uri === link.dataset.uri);
      if (!item) return;
      event.preventDefault();
      event.stopPropagation();
      const module = await links;
      if (!active || !module) return;
      link.setAttribute("data-hoard-uri", item.uri);
      if (item.locator) link.setAttribute("data-hoard-locator", item.locator);
      handle ??= module.enhance(node, { lang });
      await handle.open(link, { tab: event.ctrlKey || event.metaKey || event.button === 1 });
    };
    related.then((module) => { if (active && !module) setUnavailable(true); });
    updateCount();
    node.addEventListener("hoard-related-state", updateCount);
    node.addEventListener("click", open, true);
    node.addEventListener("auxclick", open, true);
    return () => {
      active = false;
      clearTimeout(slow);
      node.removeEventListener("hoard-related-state", updateCount);
      node.removeEventListener("click", open, true);
      node.removeEventListener("auxclick", open, true);
      handle?.disconnect();
    };
  }, [lang, t, kind, id]);

  const relatedId = "family-related-" + kind + "-" + id;
  return <div className="family-related">
    <hoard-related ref={host} id={relatedId} tabIndex={-1} uri={familyAddress(kind, id)} item-title={title} lang={lang} limit="6" />
    {unavailable && <p className="help" role="status">{t("family_unavailable")}</p>}
    {count > 0 && indicator?.current && createPortal(
      <button className="btn-link" type="button" onClick={() => {
        host.current.focus({ preventScroll: true });
        host.current.scrollIntoView({ block: "center" });
      }}>{t("family_related_count", { count })}</button>, indicator.current
    )}
  </div>;
}
