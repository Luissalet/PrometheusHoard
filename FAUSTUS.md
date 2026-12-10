# Prometheus en Faustus

Prometheus muestra el estado de las Sparks y sus servidores de modelos. Las herramientas de Faustus consultan las mismas incidencias que aparecen en Equipo e Historial.

- `alerts` devuelve las incidencias abiertas e hist?ricas, con indicaci?n de ca?das previstas y el seguimiento existente.
- `incident_review` guarda una nota y el estado de revisi?n con el identificador de `alerts`. La revisi?n se conserva al recuperarse el equipo o el servidor.

- `family_related(uri)` busca elementos de otras aplicaciones a partir del t?tulo guardado de una Spark, receta o incidencia. Las fichas abren los resultados a trav?s del Hub.

- `incident_publish(incident_id)` env?a la nota guardada a la memoria central como procedimiento. Devuelve su direcci?n y el estado de publicaci?n. La direcci?n del procedimiento abre el detalle original.
