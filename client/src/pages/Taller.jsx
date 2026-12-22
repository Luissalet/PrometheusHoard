import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { ErrorBox, Spinner } from "../components/ui.jsx";

const PAGE = "/workshop/ui.js";      // served by the app and shared with the Hub: not part of this build

/** The workshop page, mounted here. `?go=open&nodes=a,b` and `?go=close&recipe=x` arrive with their window already open. */
export default function Taller({ query }) {
  const { t, lang } = useApp();
  const place = useRef(null), page = useRef(null), wish = useRef(null);
  const [error, setError] = useState(null);
  const [ready, setReady] = useState(false);
  const [turn, setTurn] = useState(0);
  const go = query.get("go");
  const grant = () => {
    const w = wish.current;
    if (!w || !page.current?.state()) return;
    wish.current = null;
    if (w.go === "open") page.current.open(w.nodes);
    else if (w.go === "close") page.current.back(w.recipe);
    window.history.replaceState(null, "", "#/taller");
  };
  useEffect(() => {
    let gone = false;
    setError(null);
    if (!document.getElementById("taller-css")) {
      const css = Object.assign(document.createElement("link"), { id: "taller-css", rel: "stylesheet", href: "/workshop/ui.css" });
      document.head.append(css);
    }
    import(/* @vite-ignore */ turn ? `${PAGE}?${turn}` : PAGE).then(({ mount }) => {
      if (gone) return;
      page.current = mount(place.current, { lang, call: api.call, onState: () => setTimeout(grant) });
      setReady(true);
    }).catch((cause) => { if (!gone) setError(cause); });
    return () => { gone = true; page.current?.close(); page.current = null; setReady(false); };
  }, [turn]);
  useEffect(() => { page.current?.setLang(lang); }, [lang]);
  useEffect(() => {
    if (!go) return;
    wish.current = { go, nodes: (query.get("nodes") || "").split(",").filter(Boolean), recipe: query.get("recipe") || "" };
    grant();
  }, [go, query]);
  return (
    <>
      {error ? <ErrorBox error={error} onRetry={() => setTurn(turn + 1)} /> : !ready && <div className="flex items-center gap-2 help" role="status"><Spinner /> {t("loading")}</div>}
      <div ref={place} className="taller" />
    </>
  );
}
