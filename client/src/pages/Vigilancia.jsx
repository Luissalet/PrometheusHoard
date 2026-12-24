import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { ErrorBox, Spinner } from "../components/ui.jsx";

const STYLE = "/house/ui.css", SCRIPT = "/house/ui.js";

/** How everything is, what waits for a person, what has to be true before leaving and the copies: the page a notice on the phone opens at
    /vigilancia, served by the app and not part of this build. */
export default function Vigilancia({ query }) {
  const { t, lang } = useApp();
  const place = useRef(null), view = useRef(null);
  const [error, setError] = useState(null);
  const [ready, setReady] = useState(false);
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    let gone = false;
    setError(null);
    if (!document.getElementById("house-css")) document.head.append(Object.assign(document.createElement("link"), { id: "house-css", rel: "stylesheet", href: STYLE }));
    import(/* @vite-ignore */ turn ? `${SCRIPT}?${turn}` : SCRIPT).then(({ mount }) => {
      if (gone) return;
      view.current = mount(place.current, { lang, call: api.call, query });
      setReady(true);
    }).catch((cause) => { if (!gone) setError(cause); });
    return () => { gone = true; view.current?.close(); view.current = null; setReady(false); };
  }, [turn]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { view.current?.setLang(lang); }, [lang]);
  return (
    <>
      {error ? <ErrorBox error={error} onRetry={() => setTurn(turn + 1)} /> : !ready && <div className="flex items-center gap-2 help" role="status"><Spinner /> {t("loading")}</div>}
      <div ref={place} className="watch-page" />
    </>
  );
}
