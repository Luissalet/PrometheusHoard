# Prometheus en Faustus

Prometheus muestra el estado de las Sparks y sus servidores de modelos. Las herramientas de Faustus consultan las mismas incidencias que aparecen en la portada y en Historial.

- `deploy_options(kind, node, min_context, available_only)` compara las recetas con una sola lectura. Los filtros son opcionales. `available_only` selecciona las que están en marcha o listas para cargar. El contexto es el declarado en tokens. En la comparación y la comprobación individual, `activity` indica las peticiones en curso y en cola. `null` significa que falta una lectura reciente. La dirección `hoard://prometheus/serving/{id}` abre la tarjeta del servidor.
- `alerts(recipe=...)` filtra por servidor. `incident_context` incluye avisos de GPU cercanos en `gpu_events`. Si `observed_only` está activo solo se conoce la hora de detección. Al guardar con `incident_review`, pasa `expected_updated` con el valor de `review.updated` o cero si aún no hay revisión para detectar cambios concurrentes. Para publicar esa misma versión, pasa a `incident_publish` el `expected_updated` que devuelve el guardado en `review.updated`.
- `deploy_preview(recipe)` comprueba la memoria y los conflictos por Spark sin lanzar trabajos. Devuelve la dirección de familia de la receta, la lista de conflictos y los servidores externos que Prometheus no puede detener. Para descargar únicamente los modelos acordados, `deploy_start` acepta `expected_conflicts` junto a `stop_conflicts`. Si la lista ha cambiado, la solicitud devuelve un conflicto sin descargar nada.
- `endpoints` devuelve los servidores publicados y la preferencia de chat. `chat.preferred` es la receta configurada, `chat.status` indica si está disponible y `chat.first` identifica la primera receta de chat que se ofrece o vale `null` si no hay ninguna. Cada cliente puede elegir otra. En Sirviendo se pueden copiar la URL y el identificador de modelo y abrir el selector de Ajustes.
- **Cola del modelo** (`prometheus_hoard/modelq/`, docs/QUEUE.md): puerta única compatible con OpenAI en el puerto 8887 delante del modelo de chat por defecto; `GET /api/endpoints` da su dirección como `base_url` (`direct_url`, el servidor). Clases `person`, `sight`, `due`, `back`, `night`; pausa y sigue desde la misma palabra, une peticiones iguales, recuerda las repetidas y espera si el modelo está descargado. `model_queue`, `model_spend`, `model_pace` (normal, slow, night, off), `model_cancel`, `model_served`. Ajustes `queue_enabled`, `queue_port`, `queue_host`, `queue_public_url`, `queue_limits`. Medir: `scripts/queue_bench.py`.
- `router_pick` da el mejor endpoint para un modelo servido por varias réplicas (cola, peticiones en curso, KV, GPU y peticiones en vuelo) y `router_status` la tabla de reparto; `<esta app>/router/v1` es la URL única compatible con OpenAI que reparte y cambia de réplica si una no responde. `router_extra` añade servidores del PC y `router_advertise` decide si `endpoints` lo ofrece primero (auto: modelos con 2 réplicas o más).
- `thermal_status` dice si un trabajo largo puede mantener el ritmo: `go`, `slow` (de uno en uno), `pause` (no lanzar nada y avisar) o `unknown`. Consúltalo antes de lanzar cada trabajo; con `recipe` solo mira las Sparks de esa receta.
- `alerts` devuelve las incidencias abiertas e históricas, con indicación de caídas previstas y el seguimiento existente.
- `incident_context(incident_id)` compara las métricas por Spark de los minutos afectados con hasta 15 minutos anteriores y posteriores. Usa el identificador de `alerts`. Devuelve las direcciones de familia de incidencias simultáneas en las mismas Sparks. El estado `gone` indica que se perdió el seguimiento sin confirmar la recuperación.
- `incident_review` guarda una nota y el estado de revisión con el identificador de `alerts`. La revisión se conserva al recuperarse el equipo o el servidor.

- `family_related(uri)` busca elementos de otras aplicaciones a partir del título guardado de una Spark, receta o incidencia. Las fichas abren los resultados a través del Hub.

- `incident_publish(incident_id)` envía la nota guardada a la memoria central como procedimiento. Devuelve su dirección y el estado de publicación. La dirección del procedimiento abre el detalle original.

- **Taller**: `workshop_status` dice para qué es cada Spark ahora (modelo, taller o en camino), lo que hace y cuándo vuelve el modelo. Antes de `workshop_open` o `workshop_close`, `workshop_plan` cuenta quién usa el modelo, qué se para y cuánto tarda. `workshop_close` solo termina bien cuando el modelo ha contestado. `workshop_need_model` avisa de que hace falta mientras está descargado. `workshop_task_start` encarga trabajo pesado (`workshop_kinds` los enumera) y `workshop_task_get` lo sigue. Detalle en `docs/WORKSHOP.md`.
- Para dejar Sparks libres un rato y que el modelo vuelva (entrenar, una prueba, una descarga grande) usa `workshop_open` con `returns`, no `deploy_stop`. Con `at` se abre a esa hora. Para volver, `workshop_close`: `deploy_start` da conflicto si alguien está trabajando en esas Sparks.
- **Relevo**: `relay_status` dice quién tiene Faustus y Hermes (y el Hub, si está de viaje en esa Spark) y con qué seguiría otra Spark. `relay_rehearse` lo ensaya sin red ni efectos. `relay_move` y `relay_back` los llevan y los traen sin perder nada, pero paran las dos apps un minuto: pregunta antes.
- **Relevo**: `relay_status` dice quién tiene Faustus y Hermes y con qué seguiría otra Spark. `relay_rehearse` lo ensaya sin red ni efectos. `relay_move` y `relay_back` los llevan y los traen sin perder nada, pero paran las dos apps un minuto: pregunta antes.
- **Vigilancia**: `house_status` dice cómo está todo, qué pasó y se arregló solo, y qué espera a una persona (`notices`, con sus botones: `house_act`). «¿Puedo irme?» es `house_ready`. Antes de actualizar o parar algo a mano en las Sparks, `house_hold` con los minutos que hagan falta. Volver a una copia (`house_restore`) para la app un momento: pregunta antes y pasa `confirm=true`.

## A una hora

- `deploy_at(recipe, at, action)` carga o descarga a una hora: `07:00`, `+2h` o una fecha. Repetirlo para la misma receta cambia la hora. Si esas Sparks están en taller, avisa y cierra el taller antes de cargar.
- `plans_list` enseña lo programado y lo que ha fallado, con el motivo en `error`. `plan_change`, `plan_cancel` y `plan_retry` lo cambian.

## Propuestas y archivos

- `recipe_write` e `incident_review` hechos como propuesta (`proposal_open` antes, o el modo `propose`) quedan aparte, campo a campo y script a script. Lo demás, como cargar un modelo, espera entero hasta que la persona lo conserva.
- `file_receive(node, path)` copia un archivo del ordenador donde corre la app a `~/Recibidos` de una Spark.
