import { useEffect, useRef } from "react";
import { useServed } from "../components/served.jsx";

/** The workshop page. `?go=open&nodes=a,b` and `?go=close&recipe=x` arrive with their window already open. */
export default function Taller({ query }) {
  const wish = useRef(null);
  const go = query.get("go");
  const { view, page } = useServed("workshop", { onState: () => setTimeout(grant) });
  function grant() {
    const w = wish.current;
    if (!w || !view.current?.state()) return;
    wish.current = null;
    if (w.go === "open") view.current.open(w.nodes);
    else if (w.go === "close") view.current.back(w.recipe);
    window.history.replaceState(null, "", "#/taller");
  }
  useEffect(() => {
    if (!go) return;
    wish.current = { go, nodes: (query.get("nodes") || "").split(",").filter(Boolean), recipe: query.get("recipe") || "" };
    grant();
  }, [go, query]);
  return page;
}
