import { useServed } from "../components/served.jsx";

/** The watch page, the same one a notice on the phone opens at /vigilancia. */
export default function Vigilancia({ query }) {
  return useServed("house", { query }).page;
}
