import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { ErrorBox, Spinner } from "./ui.jsx";

/** A page this app serves ready made at /<name>/ui.js, which the Hub mounts too: it is not part of this build. `view.current` is what its mount() answers. */
export function useServed(name, options = {}) {
  const { t, lang } = useApp();
  const place = useRef(null), view = useRef(null);
  const [error, setError] = useState(null);
  const [ready, setReady] = useState(false);
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    let gone = false;
    setError(null);
    if (!document.getElementById(`${name}-css`)) document.head.append(Object.assign(document.createElement("link"), { id: `${name}-css`, rel: "stylesheet", href: `/${name}/ui.css` }));
    const file = `/${name}/ui.js`;
    import(/* @vite-ignore */ turn ? `${file}?${turn}` : file).then(({ mount }) => {
      if (gone) return;
      view.current = mount(place.current, { lang, call: api.call, ...options });
      setReady(true);
    }).catch((cause) => { if (!gone) setError(cause); });
    return () => { gone = true; view.current?.close(); view.current = null; setReady(false); };
  }, [turn]);
  useEffect(() => { view.current?.setLang(lang); }, [lang]);
  const page = (
    <>
      {error ? <ErrorBox error={error} onRetry={() => setTurn(turn + 1)} /> : !ready && <div className="flex items-center gap-2 help" role="status"><Spinner /> {t("loading")}</div>}
      <div ref={place} className={`servida servida-${name}`} />
    </>
  );
  return { view, page };
}
