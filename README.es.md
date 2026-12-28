# Prometheus's Hoard

Gestiona un pequeño clúster de ordenadores NVIDIA DGX Spark desde un PC con Windows: estado en vivo, archivos, modelos, recetas y energía de cada Spark en una sola ventana.

![Sparks](docs/screens/equipo.png)

## Qué es

En **Modelos → Comparar recetas**, filtra por nombre, tipo de servicio, Spark y contexto mínimo en tokens. Puedes limitar la lista a recetas en marcha o listas para cargar. Cada tarjeta indica la memoria necesaria por Spark y las peticiones en curso y en cola en los servidores afectados. Pulsa **Actualizar** para repetir la consulta o abre la receta para comprobar la carga.

Desde **Sirviendo** puedes copiar la dirección de familia de un servidor y abrir su historial de incidencias. Busca por nombre, error o nota y filtra las que queden por revisar. El detalle muestra los avisos de GPU próximos a la incidencia. El borrador se conserva al navegar dentro de la aplicación y se pierde al recargar o cerrar la pestaña. Si la revisión cambia en otra sesión, comprueba la versión guardada antes de continuar con el borrador.

Cada Spark aparece como una unidad en un explorador de archivos. Su GPU, CPU, memoria unificada, energía, discos y red están en un panel en vivo, los modelos de sus discos se listan y descargan, los modelos se cargan y descargan mediante recetas, y cada Spark puede bloquearse, suspenderse, apagarse, reiniciarse o despertarse desde la misma ventana.

Es una app de la familia Hoard. Puedes abrirla por separado o desde el Hoard Hub. Publica los puntos de acceso de los modelos en marcha para Faustus y ofrece sus herramientas a los clientes MCP.

## Qué hace

**Estado del clúster**
- **Sparks**: la portada. Las cifras del clúster, lo programado (cambiar la hora, cancelar, reintentar), el calor, las incidencias y una tarjeta por Spark con GPU, CPU, memoria unificada, red CX7, disco y los modelos que sirve. Cada tarjeta abre su historial, sus archivos y su escritorio y bloquea, suspende, reinicia o apaga la Spark. La página de una Spark tiene gráficas grandes, uso por núcleo, procesos, contenedores, servidores de inferencia detectados e interfaces de red.
- **Red entre las Sparks**: consulta manual del estado, la velocidad y la MTU de cada interfaz en las métricas en caché, con las direcciones de destino detectadas en cada sentido de un par. Comprobar la conectividad o medir el caudal requiere una prueba aparte.
- **Historial**: muestras por minuto conservadas 90 días por defecto. Las gráficas muestran uso de GPU, memoria unificada, temperatura y consumo de 1 h a 30 días para todas las Spark o una, con cursor de lectura, huecos y caídas. La API devuelve también el historial de CPU. El resumen muestra la energía por Spark en kWh y, si se fija un precio, el coste.
- **Avisos**: los fallos repetidos de una Spark o de la comprobación de salud de un modelo abren una incidencia tras un plazo configurable (90 segundos por defecto). Las incidencias activas aparecen en un aviso y el Historial recoge las caídas con su inicio y duración. Con el Hub conectado, la app publica eventos y puede enviar notificaciones. Si apagas, reinicias o suspendes una Spark desde la app, la caída queda marcada como esperada. Desde los avisos o el Historial se puede abrir la incidencia y comparar las métricas por Spark antes, durante y después de la caída. Se muestran las incidencias simultáneas de las mismas Sparks y se distingue la recuperación de la pérdida de seguimiento. En la portada se puede abrir una incidencia, guardar una nota de seguimiento y marcarla como revisada. La revisión sigue en Históricas cuando la Spark o el servidor se recupera. Guardar y publicar nota la envía a la memoria central como procedimiento y su dirección de familia vuelve a la incidencia.
- **Calor**: una respuesta para los trabajos largos a partir de la temperatura de GPU de las Sparks (`thermal_status`, `GET /api/thermal`): `go`, `slow` (desde 88 °C, o si la GPU baja el reloj por calor: un trabajo cada vez) o `pause` (desde 92 °C: no lanzar nada). Vuelve a `go` tras dos minutos a 82 °C o menos. Las tres temperaturas son ajustes. Una Spark caliente abre una incidencia; la app nunca para un servidor ni un trabajo por su cuenta.
- **Errores de GPU**: por defecto, la app lee cada minuto los mensajes nuevos del kernel de las Spark habilitadas y guarda los avisos de Xid de NVIDIA, reinicio completo del chip y fallos de GSP, que señala en la portada y enumera en Sirviendo. Las notificaciones del Hub son configurables. El seguimiento se limita a avisar de los errores.

**Servicio de modelos**
- **Sirviendo**: cifras en vivo de los servidores de inferencia en marcha que publican métricas de vLLM, SGLang o llama.cpp: tokens por segundo de generación y de lectura del prompt con gráfica de diez minutos, peticiones en curso y en espera, uso de la caché KV, tokens por paso y aceptación de la decodificación especulativa, mediana y percentil 95 del tiempo hasta el primer token y entre tokens, avisos de expulsiones, tokens servidos hasta ahora y la URL base lista para copiar.
- **Chat para Faustus y los Hoards** en Sirviendo muestra la receta predeterminada, su disponibilidad y el primer servidor de chat que se ofrece. Permite copiar la URL y el nombre del modelo, actualizar la consulta y elegir otra receta de chat en Ajustes. Cada aplicación puede tener su propia preferencia. La API y la herramienta `endpoints` devuelven esta información en `chat`.
- **Reparto de peticiones** en Sirviendo: una sola URL compatible con OpenAI, `<esta app>/router/v1`, para cada modelo que sirve más de un servidor (varias Sparks, o una Spark y un llama.cpp, vLLM u Ollama del PC). Cada petición va a la réplica con menos puntos: tres por petición en cola, uno por petición en curso o ya enviada por el reparto, hasta dos por la caché KV llena y hasta uno y medio por la GPU ocupada. Si una réplica no responde o contesta 5xx antes de enviar nada, la siguiente atiende la petición y la que falló se salta 30 segundos. El panel muestra las réplicas de cada modelo con sus puntos y motivos, las peticiones enviadas y fallidas y las últimas decisiones. Los servidores fuera de las Sparks se añaden en **Réplicas fuera de las Sparks** (nombre, URL base `/v1`, nombres de modelo y, si hace falta, el nombre que espera el servidor). Con **Anunciar a Faustus y los Hoards** en *Solo con 2 réplicas o más* (lo predeterminado), `GET /api/endpoints` pone el reparto primero para esos modelos y Faustus y la familia lo usan sin cambiar nada. La tool `router_pick` da el mejor endpoint para un modelo y `router_status` la tabla de reparto.
- **Cola del modelo**: una sola dirección (puerto 8887) delante del modelo de chat por defecto para Faustus, el Hub, las apps y los agentes; el catálogo ya la da. Una persona entra al momento; lo de fondo se pausa y sigue desde la misma palabra; dos peticiones iguales comparten respuesta; a cada una se le dice su puesto y el tiempo; se cuenta lo que gasta al día cada app y cada función, y lo que se ha conservado de ello, y a cualquiera se le puede bajar el ritmo, dejarla para la noche o pararla. Con el modelo descargado, a quien está esperando se le dice al momento y lo demás espera. Véase [la cola del modelo](docs/QUEUE.md).
- **Clientes** de cada servidor, obtenidos del registro de accesos del contenedor y, en este PC, de la tabla de conexiones del sistema operativo, con nombres que puedes editar.
- **Velocidad**: una medición que inicias de forma explícita (pide confirmación antes) y que se ejecuta con 1, 8, 16 y 64 flujos concurrentes con prompts únicos e informa de tokens por segundo agregados y por flujo, p50 y p95 del primer token y peticiones fallidas. Se conservan los últimos 20 resultados por servidor y **Comparar mediciones** compara dos tarjetas guardadas nivel a nivel.
- **Capacidad**: el contexto que acepta el servidor, el pool KV en tokens y lo que la receta registró como verificado.

**Taller** (su propio apartado en el menú)
- Una Spark sirve el modelo o es un **taller**: manos libres para agentes y trabajo pesado. Pasar a taller dice quién está usando el modelo, lo descarga y prepara la máquina; volver avisa, para lo que quede, libera la memoria, carga la misma receta y comprueba que contesta; si había varios modelos, vuelven todos. El taller de una sola Spark también se puede cerrar sin cargar nada. Se puede dejar programado para una hora. Puede volver sola a una hora, al acabar el trabajo o en cuanto alguien pida el modelo, y también puede haber taller en unas y otro modelo en las demás.
- De cada Spark en taller se ve la CPU, la GPU y la memoria, en qué pieza está, cómo acabó su último trabajo y cuánto lleva sin otro. A los diez minutos lo resalta: ya no es alguien mirando un resultado, está desatendida.
- **Trabajos pesados** en cola, sin agente: malla 3D desde una imagen, imágenes, transcripción, vídeo con el codificador de la GPU, render con Blender, laminado, entrenar un adaptador para un modelo de lenguaje y guiones propios, con su avance, sus ficheros y cancelar. La primera vez se instalan solos. Véase [taller](docs/WORKSHOP.md).

**A una hora**
- Cualquier receta se carga o se descarga cuando digas («07:00», dentro de dos horas, un día concreto), con la opción de descargar antes lo que use esas Sparks. Si son taller, primero avisa y lo cierra. Se puede cambiar la hora o cancelar. **Programar** está en la tarjeta de cada receta, en Modelos.
- Se guarda y sigue tras reiniciar la app. Lo que no se puede hacer todavía (una Spark apagada, memoria aún ocupada) se reintenta cada minuto durante 45 minutos; después se avisa y queda en la portada con Reintentar.

**Archivos y modelos**
- **Archivos**: un explorador con cada Spark como unidad: barra de direcciones, historial, búsqueda, vistas de detalles e iconos, archivos ocultos, vista previa de texto, JSON, PDF, imágenes, vídeo y audio, edición de archivos de texto, subida arrastrando, descarga, creación de carpetas y archivos, cambio de nombre, cortar/copiar/pegar, propiedades y una papelera por Spark con restauración. El explorador limita la edición de archivos a la carpeta personal del usuario SSH. Los envíos a otras Spark usan CX7 cuando está disponible y la LAN en los demás casos.
- **Modelos**: lo que está cargado ahora con su URL compatible con OpenAI; recetas con Cargar, Descargar y Reiniciar; modelos de cada disco con tamaño, arquitectura, cuantización y contexto; descargas desde Hugging Face con patrones de archivos opcionales y acceso a modelos restringidos desde Ajustes; copias reanudables con rsync entre Spark por CX7 o por la LAN, con carpeta de destino opcional. Puedes seguir el progreso de los trabajos, filtrarlos por Spark y estado, abrir sus detalles y registros o cancelar un trabajo en curso.
- **Recetas**: una carpeta con `recipe.json` y los scripts que arrancan y paran un servidor (`start.sh`, `stop.sh`, y opcionalmente `health.sh` y `logs.sh`). **Comprobar carga** muestra la memoria libre y la que falta en cada Spark, identifica las recetas y servidores externos que entran en conflicto y avisa si afecta al chat predeterminado. Usa las últimas mediciones disponibles sin reservar recursos. Cargar copia la carpeta a cada Spark que usa, la arranca como trabajo desacoplado y espera a que la cabeza responda en su puerto; los conflictos con otra receta cargada se indican y se puede descargar la otra antes. Dos recetas pueden servir el mismo nombre de modelo en las mismas Sparks y el mismo puerto (dos checkpoints de un modelo): solo aparece en marcha la que se cargó, y cargar la otra la sustituye. Las recetas medidas muestran tokens de entrada, velocidad de generación, tiempo hasta el primer token y resultados de recuperación a partir de sus datos registrados.
- **Recuperación**: tras recibir un aviso de un problema estructural, la app puede recargar una receta gestionada si cada una de las dos pruebas canarias concluye con un fallo estructural confirmado y las métricas nuevas muestran que el servidor está libre. La recarga se coordina con el bloqueo del modelo principal y una reserva del Hub. Véase [recuperación](docs/recovery.md).

**Sin nadie en casa**
- **La vigilancia**: pregunta de verdad a cada servicio de la familia y al modelo, reinicia lo que se cuelga, vuelve a cargar el modelo cuando no contesta o escribe sin sentido y lo levanta todo tras un corte de luz. Llama al móvil solo cuando hace falta alguien, con el botón para hacerlo, y fuera de casa manda una línea al día. Su página se abre con el botón **Vigilancia** de Historial, desde Ajustes o en `/vigilancia`. Detalle en [la vigilancia](docs/HOUSE.md).
- **Freno contra el calor**: un programa pequeño dentro de cada Spark baja sus relojes a medida que se calienta la placa y, en el último escalón, pausa el trabajo pesado del taller antes de que la máquina se apague sola.
- **Relevo**: si la Spark de Faustus se apaga y nadie puede pulsar su botón, a los diez minutos sigue otra con una copia de hace segundos, y al volver la primera trae lo escrito mientras tanto. También van el Hub y sus apps si están de viaje en ella. Nunca hay dos a la vez: antes de arrancar, cada una pregunta a las demás quién manda. Se ensaya sin tocar nada de verdad y se puede pasar de una a otra a propósito. Detalle en [el relevo](docs/RELAY.md). En **Copias** se les da además una dirección propia a las de relevo, con un enlace que aceptas una vez, para que el móvil entre mientras la primera esté apagada.
- **Copia de cada noche**: los datos de las apps que viven en una Spark van a otra, solo lo que ha cambiado, y cada copia se comprueba rehaciendo sus bases de datos. Una app vuelve a cualquiera de las últimas noches y lo que había queda al lado.
- **El PC de casa** (`house_pc`): si tiene Tesla's Hoard, una Spark comprueba cada minuto que se puede entrar, también que su pantalla sale en vídeo, avisa al móvil cuando no, lo enciende por la red si tiene cable y le deja órdenes firmadas para arrancar otra vez su control remoto o Windows.
- **Antes de irte** (`house_ready`): lo que tiene que cumplirse para marcharse, medido en ese momento, y qué hacer con lo que no.

**Energía y escritorio**
- Bloquear, suspender, apagar y reiniciar una Spark o todas. Para encender se usa wake-on-LAN con la MAC cableada aprendida mientras la Spark estaba encendida. Antes de suspender, apagar o reiniciar, la app intenta descargar los despliegues afectados por defecto.
- **Escritorio**: desde la página de una Spark, abre y maneja su sesión XFCE en una pantalla virtual por VNC, también desde el navegador del móvil. El cliente noVNC integrado permite pantalla completa, cambio de resolución y portapapeles de texto e imágenes en ambos sentidos si el navegador da acceso. La instalación es un trabajo que pide confirmación. Puedes arrastrar archivos al visor para subirlos a la Spark. La sesión se para tras 30 minutos sin nadie conectado por defecto.

**Puntos de acceso para otros programas**
- `GET /api/health` identifica el servicio y `GET /api/overview` devuelve el estado en vivo del clúster. `GET /api/endpoints` lista los servidores de inferencia en marcha, con la receta de chat configurada como predeterminada primero cuando está disponible. `GET /api/serving` devuelve las cifras del servicio y sus clientes. `GET /api/history` y `GET /api/alerts` exponen el historial de métricas y las incidencias.

## Cómo se ejecuta

Usa Python 3.11 o posterior.

Windows:

```powershell
git clone https://github.com/Luissalet/PrometheusHoard.git
cd PrometheusHoard
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
venv\Scripts\python -m prometheus_hoard   # http://127.0.0.1:5205
```

Linux y macOS:

```sh
git clone https://github.com/Luissalet/PrometheusHoard.git
cd PrometheusHoard
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
venv/bin/python -m prometheus_hoard   # http://127.0.0.1:5205
```

Abre la URL que aparece al arrancar. El lanzador escucha en la dirección local por defecto y abre el navegador con `--browser`. Usa `--no-browser` o `HOARD_NO_BROWSER=1` para evitar que se abra. La interfaz se muestra inicialmente en castellano de España y guarda tu elección entre castellano e inglés. Puedes instalarla desde un navegador compatible.

La app lee la configuración SSH del equipo donde se ejecuta (`~/.ssh/config` y sus directivas `Include`). En Ajustes cada Spark puede tener otra dirección o un servidor de salto. Las utilidades remotas usan `python3` en la Spark. Si el Hub ha trasladado Prometheus a una Spark, devuélvelo al PC desde el Hub antes de iniciarlo allí.

| Ajuste | Qué controla |
| --- | --- |
| `PROMETHEUS_PORT` / `--port` | Puerto preferido (5205 por defecto). Si otro servicio lo ocupa, se elige un puerto libre salvo que esté activado `PORT_STRICT=1`. |
| `PROMETHEUS_DATA_DIR` / `--data-dir` | Ajustes y estado de la app. En una copia del repositorio usa `data/` por defecto. |
| `PROMETHEUS_ALLOWED_HOSTS` / `--host` | Hosts adicionales admitidos en las peticiones (separados por comas) y, por separado, la dirección de escucha. |
| `PROMETHEUS_SSH_DIR` | Directorio de configuración SSH. Por defecto, `~/.ssh`. |
| `PROMETHEUS_RECIPES_DIR` | Carpeta inicial de recetas mientras no se haya guardado otra en Ajustes. |
| `PROMETHEUS_FAKE=1` | Clúster simulado de tres Spark con ajustes nuevos, sin SSH. Usa un directorio de datos aparte para la demo: guarda allí sus archivos y cambia el ajuste de la carpeta de recetas. |

## Conexión con Faustus y la familia Hoard

**Direcciones de familia.** `faustus-plugin.json` declara `x-family.open`, de modo que la paleta y la búsqueda del Hub abren el elemento exacto: `hoard://prometheus/job/<id>` abre el detalle del trabajo (`/#/modelos?s=jobs&job=<id>`), `hoard://prometheus/node/<id>` la página de la Spark (`/#/spark/<id>`), `hoard://prometheus/history/<id>` su historial (`/#/historial/<id>`) y `hoard://prometheus/incident/<id>` la incidencia en la portada; `hoard://prometheus/procedure/<id>`, la dirección de una nota de incidencia publicada, abre esa misma incidencia. Las recetas, los escritorios remotos y los archivos y carpetas también tienen dirección. El detalle de una Spark, receta o incidencia muestra elementos relacionados de la memoria central. Las direcciones en notas de recetas y registros de trabajos se pueden abrir a través del Hub.

- **En la familia**: `x-family.materials` declara Sparks, recetas, modelos en marcha, incidencias y lo programado. Se ven con Espacio, se buscan con Ctrl K y se exportan desde cualquier app: la receta entera en Markdown, las últimas 24 horas de una Spark en CSV, lo programado como cita de calendario. Un archivo de otra app se copia a una Spark (`~/Recibidos`) y un texto se guarda como nota de una incidencia.
- **Propuestas**: los cambios de un agente en una receta (sus campos y sus scripts) o en la nota de una incidencia pueden esperar aparte; se ven en su sitio y se conservan, se descartan o se deshacen uno a uno. Cargar un modelo como propuesta no lo carga hasta que se conserva.
- **MCP**: `python mcp_server.py` ejecuta el puente por stdio para las herramientas de la app. `faustus-plugin.json` lo describe para Faustus y el Hoard Hub. El puente lee el catálogo en `GET /api/agent/tools` y llama a `POST /api/agent/call` con el token Bearer de la app. Usa `PROMETHEUS_URL` para otra URL local y `PROMETHEUS_TOKEN_FILE` o `PROMETHEUS_TOKEN` para cambiar el origen del token. Para una instancia aislada, da al puente el mismo `PROMETHEUS_DATA_DIR` y ajusta `PROMETHEUS_PORT` o `PROMETHEUS_URL` al servidor. Con `PROMETHEUS_BRIDGE_AUTOSTART=0` la app debe estar ya en marcha.
- **Confirmación**: se exige `confirm=true` para los borrados permanentes, vaciar la papelera, borrar un modelo, apagar, reiniciar, suspender, ejecutar comandos de shell, instalar el escritorio y empezar una medición de velocidad.
- **Grupos de herramientas**:

| Área | Herramientas |
| --- | --- |
| Estado | `sparks_overview`, `spark_status`, `spark_history`, `metrics_history`, `alerts`, `thermal_status`, `xid_events`, `fabric_status`, `endpoints` |
| Incidencias y familia | `incident_context` (métricas y caídas simultáneas), `incident_review` (guarda la nota de seguimiento y la marca de revisada), `incident_publish` (envía la nota guardada a la memoria central como procedimiento), `family_related` (elementos relacionados con una Spark, receta o incidencia guardada) |
| Servicio | `serving_stats`, `router_pick`, `router_status`, `client_name_set`, `speed_card`, `speed_card_run` |
| Despliegues | `deploy_options`, `deploy_preview`, `deploy_start`, `deploy_stop`, `deploy_restart`, `deployments`, `deploy_logs`, `deploy_report_issue`, `deploy_recovery_status`, `recipes_list`, `recipe_write` |
| A una hora | `plans_list`, `deploy_at`, `plan_change`, `plan_cancel`, `plan_retry` |
| Taller | `workshop_status`, `workshop_plan`, `workshop_open`, `workshop_close`, `workshop_return`, `workshop_cancel`, `workshop_need_model`, `workshop_hold`, `workshop_release`, `workshop_kinds`, `workshop_task_start`, `workshop_tasks`, `workshop_task_get`, `workshop_task_cancel`, `workshop_task_retry`, `workshop_task_remove` |
| Cola del modelo | `model_queue`, `model_spend`, `model_pace`, `model_cancel`, `model_served` |
| Modelos y trabajos | `models_list`, `model_download`, `model_copy`, `model_delete`, `jobs_list`, `job_get`, `job_cancel`, `hf_token_set` |
| Archivos | `files_list`, `files_search`, `file_info`, `file_read`, `file_write`, `file_rename`, `files_copy`, `files_move`, `files_transfer`, `file_receive`, `files_delete`, `folder_create`, `trash_list`, `trash_restore`, `trash_empty` |
| Energía y escritorio | `power`, `spark_exec`, `desktop_status`, `desktop_start`, `desktop_stop`, `desktop_install`, `desktop_clipboard_get`, `desktop_clipboard_set` |
| Vigilancia | `house_status`, `house_act`, `house_ready`, `house_hold`, `house_reload_model`, `house_copy_now`, `house_copies`, `house_restore`, `house_boot_copy`, `house_install`, `house_uninstall`, `house_phone_test`, `house_phone_seen`, `house_pc`, `house_pc_order` |
| Ajustes | `settings_get`, `settings_set` |

- **Copiloto**: un botón flotante de Faustus abre el asistente en un panel lateral. Se le informa de la Spark, los despliegues y los ajustes abiertos y de los campos sin guardar (nunca se envían el token del hub de modelos ni el contenido de los archivos); la vista se recarga en el sitio tras cada turno y los ajustes envían solo los campos que cambiaste (`nodes_patch`, `nodes_remove`).
- **Hub**: la app publica `prometheus.alert.spark_down`, `prometheus.alert.spark_up`, `prometheus.alert.server_down`, `prometheus.alert.server_up`, `prometheus.alert.spark_hot` y `prometheus.alert.spark_cool`. La recuperación gestionada usa una reserva del Hub. Usa `HOARD_HUB_URL` para indicar un Hub concreto.
- **Memoria central**: el bloque `x-knowledge` del manifiesto dice a la memoria central de la familia qué sabe esta app: escribe `procedure` (notas de incidencia publicadas), emite los eventos `prometheus.alert.*`, `prometheus.job.done` y `prometheus.node.online`/`offline`, y su catálogo puede leer la tabla `minutes` de `history.sqlite3`. Ver docs/KNOWLEDGE.md del Hub.
- **Skills**: el manifiesto solicita `cluster-model-serving`, `deployment-patterns`, `docker-patterns` y `performance-optimization`. Cuando hay skills disponibles, el puente las ofrece como prompts y añade `skills_list`, `skill_read`, `skills_library` y `skills_assign`. Si la app sirve la biblioteca de skills, también ofrece `skills_refresh` por HTTP y MCP. `HOARD_SKILLS=0` desactiva la biblioteca y `HOARD_COPILOT=0` desactiva el copiloto.

## Límites

- Un servidor arrancado fuera de una receta no se puede descargar desde aquí: su Spark no pasa a taller hasta que se pare donde se arrancó.
- Lo programado lo hace esta app: a esa hora tiene que estar en marcha. Si estaba parada, lo hace al arrancar.
- Las cifras en vivo del servicio proceden de las métricas de vLLM, SGLang o llama.cpp. Los servidores sin esas métricas aparecen con un estado que indica por qué no hay cifras. Se guardan unos 15 minutos de muestras en memoria, así que las gráficas empiezan vacías tras reiniciar.
- Una dirección de cliente representa un dispositivo. Los programas de otros ordenadores comparten la entrada de su dispositivo y las peticiones que pasan por un proxy aparecen bajo la dirección del proxy. Los totales de tokens proceden de los contadores muestreados del servidor y se conservan al reiniciar la app.
- La medición de velocidad compite con cualquier otro uso del modelo, y un servidor que rechaza `ignore_eos` puede terminar algunos flujos antes.
- El escritorio remoto es una sesión VNC propia, no la consola de la Spark: sin aceleración 3D ni audio, y lo que haya abierto se cierra al pararlo. Instalarlo requiere `sudo` sin contraseña para `apt-get`.
- Apagar, reiniciar y suspender requieren `sudo` sin contraseña (o una regla polkit) en las Spark; wake-on-LAN requiere tenerlo activado en el firmware.
- Las recetas ejecutan sus propios scripts de preparación. El explorador descarga archivos individuales.

## Estructura del proyecto

| Ruta | Contenido |
| --- | --- |
| `prometheus_hoard/` | Servidor Python: clúster, archivos, modelos, recetas, servicio, tarjeta de velocidad, historial, avisos, escritorio, energía, herramientas del agente |
| `prometheus_hoard/static/` | Interfaz compilada (código en `client/`) |
| `mcp_server.py` | Puente MCP por stdio |
| `prometheus_hoard/modelq/` | La cola del modelo |
| `docs/` | Arquitectura, cola del modelo, taller, recuperación, capturas |
| `tests/` | Suite de pytest |

Para las pruebas del servidor, instala las dependencias de desarrollo de Python con `python -m pip install -e ".[dev]"`. La compilación de la interfaz usa las dependencias de desarrollo de `package.json`. Para desarrollar la interfaz, `npm run client` la sirve en `VITE_PORT` (5173 por defecto) y reenvía las peticiones de la API a `PROMETHEUS_PORT` (o a `PORT` y, en su defecto, a 5205).

```
python -m pytest           # backend, contra el clúster inventado
npx vite build             # interfaz en prometheus_hoard/static
```

Véase [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

<details>
<summary>Pantallas</summary>

![Taller](docs/screens/taller.png)
![Sirviendo](docs/screens/sirviendo.png)
![Archivos](docs/screens/archivos.png)
![Modelos](docs/screens/modelos.png)
</details>

Licencia MIT.

La sonda de solo lectura `prometheus_link_health` admite una llamada HTTP autenticada sin argumentos y devuelve el ID y el estado de la app sin consultar datos del clúster ni usar SSH.
