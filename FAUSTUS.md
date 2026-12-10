# Prometheus en Faustus

Prometheus muestra el estado de las Sparks y sus servidores de modelos. Las herramientas de Faustus consultan las mismas incidencias que aparecen en Equipo e Historial.

- `alerts` devuelve las incidencias abiertas e históricas, con indicación de caídas previstas y el seguimiento existente.
- `incident_review` guarda una nota y el estado de revisión con el identificador de `alerts`. La revisión se conserva al recuperarse el equipo o el servidor.

- `family_related(uri)` busca elementos de otras aplicaciones a partir del título guardado de una Spark, receta o incidencia. Las fichas abren los resultados a través del Hub.

- `incident_publish(incident_id)` envía la nota guardada a la memoria central como procedimiento. Devuelve su dirección y el estado de publicación. La dirección del procedimiento abre el detalle original.
