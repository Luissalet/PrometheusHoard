# Prometheus en Faustus

Prometheus muestra el estado de las Sparks y sus servidores de modelos. Las herramientas de Faustus consultan las mismas incidencias que aparecen en Equipo e Historial.

- `deploy_options(kind, node, min_context, available_only)` compara las recetas con una sola lectura. Los filtros son opcionales. `available_only` selecciona las que están en marcha o listas para cargar. El contexto es el declarado en tokens. En la comparación y la comprobación individual, `activity` indica las peticiones en curso y en cola. `null` significa que falta una lectura reciente. La dirección `hoard://prometheus/serving/{id}` abre la tarjeta del servidor.
- `alerts(recipe=...)` filtra por servidor. `incident_context` incluye avisos de GPU cercanos en `gpu_events`. Si `observed_only` está activo solo se conoce la hora de detección. Al guardar con `incident_review`, pasa `expected_updated` con el valor de `review.updated` o cero si aún no hay revisión para detectar cambios concurrentes. Para publicar esa misma versión, pasa a `incident_publish` el `expected_updated` que devuelve el guardado en `review.updated`.
- `deploy_preview(recipe)` comprueba la memoria y los conflictos por Spark sin lanzar trabajos. Devuelve la dirección de familia de la receta, la lista de conflictos y los servidores externos que Prometheus no puede detener. Para descargar únicamente los modelos acordados, `deploy_start` acepta `expected_conflicts` junto a `stop_conflicts`. Si la lista ha cambiado, la solicitud devuelve un conflicto sin descargar nada.
- `endpoints` devuelve los servidores publicados y la preferencia de chat. `chat.preferred` es la receta configurada, `chat.status` indica si está disponible y `chat.first` identifica la primera receta de chat que se ofrece o vale `null` si no hay ninguna. Cada cliente puede elegir otra. En Sirviendo se pueden copiar la URL y el identificador de modelo y abrir el selector de Ajustes.
- `alerts` devuelve las incidencias abiertas e históricas, con indicación de caídas previstas y el seguimiento existente.
- `incident_context(incident_id)` compara las métricas por Spark de los minutos afectados con hasta 15 minutos anteriores y posteriores. Usa el identificador de `alerts`. Devuelve las direcciones de familia de incidencias simultáneas en las mismas Sparks. El estado `gone` indica que se perdió el seguimiento sin confirmar la recuperación.
- `incident_review` guarda una nota y el estado de revisión con el identificador de `alerts`. La revisión se conserva al recuperarse el equipo o el servidor.

- `family_related(uri)` busca elementos de otras aplicaciones a partir del título guardado de una Spark, receta o incidencia. Las fichas abren los resultados a través del Hub.

- `incident_publish(incident_id)` envía la nota guardada a la memoria central como procedimiento. Devuelve su dirección y el estado de publicación. La dirección del procedimiento abre el detalle original.
