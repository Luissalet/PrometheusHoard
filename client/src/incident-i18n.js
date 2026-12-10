const COPY = {
  incidents: ["Incidencias", "Incidents"],
  open: ["Abiertas", "Open"],
  past: ["Hist?ricas", "Past"],
  noneOpen: ["No hay incidencias abiertas.", "No open incidents."],
  nonePast: ["No hay incidencias hist?ricas guardadas.", "No past incidents are saved."],
  monitoringOff: ["La detecci?n de incidencias est? desactivada.", "Incident detection is off."],
  missing: ["Esta incidencia ya no est? disponible.", "This incident is no longer available."],
  openState: ["Abierta", "Open"],
  closedState: ["Cerrada", "Closed"],
  expected: ["Prevista", "Expected"],
  checked: ["Revisada", "Reviewed"],
  unchecked: ["Pendiente de revisar", "Needs review"],
  starts: ["Inicio", "Started"],
  ends: ["Fin", "Ended"],
  spark: ["Ver Spark", "View Spark"],
  history: ["Ver historial", "View history"],
  followUp: ["Seguimiento", "Follow-up"],
  note: ["Nota de seguimiento", "Follow-up note"],
  check: ["Marcar como revisada", "Mark as reviewed"],
  save: ["Guardar seguimiento", "Save follow-up"],
  saved: ["Seguimiento guardado.", "Follow-up saved."],
  publish: ["Guardar y publicar nota", "Save and publish note"],
  published: ["Nota publicada en la memoria central.", "Note published to central memory."],
  queued: ["Publicaci?n pendiente. Puedes reintentar cuando vuelva la memoria central.", "Publication is pending. Retry when central memory is available."],
  publishFailed: ["La memoria central no ha podido guardar la nota.", "Central memory could not save the note."],
};

export function incidentText(lang, key) {
  return COPY[key][lang === "en" ? 1 : 0];
}
