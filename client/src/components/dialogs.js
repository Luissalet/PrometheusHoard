// Any page, the row menus and Ctrl K open the same dialogs; <Dialogs/> (Plans.jsx) shows them.
const NAME = "prometheus:dialog";
export const openDialog = (name, props = {}) => window.dispatchEvent(new CustomEvent(NAME, { detail: { name, props } }));
export function onDialog(fn) {
  const on = (event) => fn(event.detail.name, event.detail.props);
  window.addEventListener(NAME, on);
  return () => window.removeEventListener(NAME, on);
}
