# Variables de entorno: valores por omisión y diccionario de datos

Este documento lista todas las variables de cada servicio del proyecto. Sirve para saber **qué hay que escribir en el compose y qué no**.

## Cómo leerlo

- **Una variable vacía** (`X: ${X:-}`, `X: ""`) **es lo mismo que una variable que no existe**: vale su valor por omisión.
- **¿Se puede omitir?** «Sí» = tiene valor por omisión (o se crea sola) y solo se escribe en el compose si quieres otro valor. «No» = no hay valor posible por omisión y siempre se debe especificar.
- Los valores por omisión viven dentro de la imagen y del código, no en el compose. Cambiar el compose no los cambia; solo los sustituye para ese servicio.
- Qué proceso corre cada contenedor lo decide **`SERVICIO`** (ver más abajo). El compose de ejemplo (`docker-compose.yml`) ya viene reducido a lo obligatorio.

## Los tres servicios (y un paso de un solo uso)

| Servicio | Imagen | `SERVICIO` | Proceso que arranca | Chequeo de salud (ya viene en la imagen) |
|---|---|---|---|---|
| Tablero | normal (`gimnasio-tablero`) | `tablero` (por omisión de la imagen) | `python servidor.py` | responde `/salud` en su puerto |
| Receptor de Telegram | normal (la misma) | **`telegram`** (hay que escribirlo) | `python -m lector_tg` | su latido tiene menos de 3 min |
| Lector con Claude | `-ia` (`gimnasio-tablero-ia`) | `ia` (por omisión de la imagen) | `python -m lector_ia --vivo` | su latido tiene menos de 15 min |
| DNS inicial (un solo uso) | normal (la misma) | **`dns`** (el compose ya lo trae como `dns-inicial`) | `python dns_inicial.py`: crea `<datos>/resolv.conf` si no existe y termina | no aplica (termina al acabar) |

Chequeo de todas las imágenes (se puede sustituir declarando `healthcheck:` en el compose): cada **60 s**, espera de **10 s**, **3** reintentos, **120 s** de margen de arranque. Para apagarlo: `healthcheck: { disable: true }`. Para cambiar un solo valor se declara solo ese (`healthcheck: { start_period: 300s }`) y los demás se heredan de la imagen. (Docker documenta que un campo sin valor hereda el de la imagen; la primera vez conviene comprobarlo con `docker inspect <contenedor>`.)

Un `command:` escrito en el compose sustituye al proceso de `SERVICIO`.

**`resolv.conf` (DNS del receptor y de la lectura).** El compose monta `<datos>/resolv.conf` como `/etc/resolv.conf` del receptor y de la lectura con Claude, y el paso `dns-inicial` lo crea la primera vez si falta (Docker, en cambio, crearía una *carpeta* con ese nombre y el contenedor no arrancaría). Si el archivo ya existe no se toca. No lleva variables: se edita el archivo. Ver README, «DNS de los contenedores».

---

## 1. Variables del `.env` / compose (no entran al contenedor)

Las lee `docker compose` para armar los servicios.

| Variable | Valor por omisión | ¿Se puede omitir? | Qué hace |
|---|---|---|---|
| `IMAGEN` | ninguno | **No** | Imagen del tablero y del receptor (`ghcr.io/usuario/gimnasio-tablero:etiqueta`). |
| `IMAGEN_IA` | ninguno | **No** (solo si usas el lector con Claude) | Imagen `-ia`. |
| `DATOS_RUTA_HOST` | ninguno | **No** | Carpeta del servidor que se monta en `/datos` de todos los servicios. |
| `PUERTO` | `8080` | Sí | Puerto del servidor donde se abre el tablero (se publica hacia el 8080 del contenedor). |
| `PUID` / `PGID` | `1007` / `1007` | Sí | Usuario y grupo con que corren los contenedores; deben poder escribir en `DATOS_RUTA_HOST`. |
| `TG_FOTOS_RUTA_HOST` | ninguno | Sí | Solo si las fotos van a otro disco: esa carpeta se monta en `/fotos`. |
| `MONITOR_PUSH_URL_TABLERO`, `_RECEPTOR`, `_LECTOR_IA` | vacías | Sí | Direcciones *push* del monitor; el compose las pasa como `MONITOR_PUSH_URL` de cada servicio. |

---

## 2. Tablero (`SERVICIO=tablero`)

| Variable | Valor por omisión | ¿Se puede omitir? | Qué hace |
|---|---|---|---|
| `SERVICIO` | `tablero` | Sí | Ver «Los tres servicios». |
| `DB_DIR` | `/datos` | Sí (no se cambia) | Carpeta de datos dentro del contenedor. |
| `DB_FILE` | `kpis.db` | Sí | Nombre del archivo de la base dentro de `DB_DIR`. |
| `EXCEL_INICIAL` | `Data_Base.xlsx` | Sí | Excel con el que se llena la base **solo si está vacía**. Un nombre suelto se busca en `DB_DIR`; una ruta absoluta se respeta. Si el archivo no existe, la base arranca vacía. |
| `PORT` | `8080` | Sí (no se cambia) | Puerto interno. El compose publica `PUERTO` hacia el 8080. |
| `COOKIE_SECURE` | **`true`** | Sí | Marca la cookie de sesión como `Secure`: el navegador solo la manda por HTTPS (o `localhost`). Con `http://IP:puerto` hay que poner `false` o no se puede iniciar sesión. |
| `COOKIE_NOMBRE` | `sesion_gimnasio` | Sí | Nombre de la cookie. Distinto en cada instalación que se abra desde el mismo nombre de servidor (las cookies no distinguen puertos). |
| `SESSION_MINUTOS` | `30` | Sí | Sesión deslizante: minutos que dura desde la última acción de la persona. Acepta decimales (`0.5`). Reemplaza a `SESSION_HORAS`, que ya no se usa (si aparece, el log lo avisa). |
| `SESSION_SECRET` | **se crea sola** | Sí | Clave con la que se firman las sesiones. Si no se define, el tablero crea una de 32 bytes aleatorios y la guarda en `DB_DIR/secretos/session_secret` (no se muestra en el log). |
| `API_TOKEN_ESCRITURA` | **se crea sola** | Sí | Clave de la API para cargar y consultar. Si no se define se crea, se guarda en `DB_DIR/secretos/api_token_escritura` y se muestra en el log **solo esa primera vez**. |
| `API_TOKEN_LECTURA` | **se crea sola** | Sí | Clave de la API solo para consultar. Mismo trato, archivo `api_token_lectura`. |
| `RESPALDO_HORAS` | `24` | Sí | Cada cuántas horas se respalda (`0` = sin respaldos). |
| `RESPALDOS_CONSERVAR` | `14` | Sí | Cuántos respaldos se conservan. |
| `TZ` | `America/Mexico_City` | Sí | Zona horaria del contenedor (fechas de respaldos, «hoy», advertencias de fechas). |
| `AMBIENTE` | `produccion` | Sí | `qa` = tema claro, pestaña «QA - Tablero Financiero» y etiqueta de versión. Cualquier otro valor es producción (tema oscuro). |
| `VERSION_IMAGEN` | la fija la imagen (sha corto del commit) | Sí | Versión que QA muestra como «Versión : …». Sin ella, QA muestra solo «QA :». No se define a mano. |
| `FECHA_IMAGEN` | la fija la imagen (fecha UTC de la publicación) | Sí | Fecha de publicación de la imagen que muestra «Acerca de» (engrane). La pone el workflow de GitHub; no se define a mano. |
| `LOGS_ARCHIVO` | `true` | Sí | El log, además de `docker logs`, se guarda en `DB_DIR/logs/` (un archivo por día y servicio) para la pantalla «Salud del sistema». `false` lo apaga, y con él las marcas de inicio de «horas en línea». Aplica a los tres servicios. |
| `LOG_DIAS` | `14` | Sí | Cuántos días se conservan los archivos de log; los más viejos se borran solos. Aplica a los tres servicios. |
| `LOG_MAX_MB` | `8` | Sí | Tope de cada archivo diario de log; al llegar se anota un aviso y ese día ya no se escribe más (sigue en `docker logs`). |
| `PAGOS_AUTOMATICOS` | `true` | Sí | Nómina, bonos y gastos recurrentes se registran solos cada día. **No se define** (ni en QA): existe solo para apagar el proceso con `false` en un caso extraordinario. |
| `PAGOS_HORA` | `6` | Sí | Hora local (puede llevar decimales, `6.5` = 6:30) a la que corre el proceso diario de pagos. También corre una vez al arrancar. |
| `PAGOS_FORMA_NOMINA` | `efectivo` | Sí | Cómo se registran la nómina y el bono: `efectivo` o `electronico`. |
| `MONITOR_PUSH_URL` | vacía (sin avisos) | Sí | Dirección *push* del monitor (Uptime Kuma). |
| `MONITOR_PUSH_SEG` | `60` (mínimo 10) | Sí | Cada cuántos segundos se avisa que sigue sano. |

**Archivos que el sistema espera en `DB_DIR` (no son variables):** `manual.pdf`, siempre con ese nombre y en la carpeta de datos (la del volumen `/datos`), lo abre el botón «Manual de usuario» de Acerca de; si no está, el botón aparece deshabilitado. No se configura su ubicación.

**Claves creadas solas.** Solo las crea el servicio `tablero` (nunca los lectores). Una clave definida en el compose manda sobre el archivo. Para cambiar una creada sola: borra su archivo en `DB_DIR/secretos/` y reinicia. Si una se pega en un chat o se copia a otro lado, cámbiala así.

---

## 3. Receptor de Telegram (`SERVICIO=telegram`)

| Variable | Valor por omisión | ¿Se puede omitir? | Qué hace |
|---|---|---|---|
| `SERVICIO` | `tablero` (la imagen es la del tablero) | **No**: debe valer `telegram` | Hace que esta imagen arranque el receptor. |
| `TG_TOKEN` | ninguno | **No** | Token del bot **de este ambiente**. Sin él, el receptor no arranca. |
| `TG_CHATS` | vacío | **No** en operación (vacío solo sirve la primera vez, para descubrir los ids) | Chats que se atienden: `id=alias:tipo,tipo;id=alias:tipo`. Todo lo que llegue de otro chat se descarta. |
| `TG_TURNOS_PERSONAL` | vacío | Sí | **Opcional, solo respaldo.** El turno de cada persona se captura en el tablero (Datos > Nómina) y esa tabla manda. Aquí (`Jeremy=M;Rodolfo=V`) solo se pone lo que no esté en la tabla. |
| `TG_AMBIENTE` | `produccion` | Sí | `qa` = una hora vale un día (retención y avisos) y turnos por marca J/R. Cualquier otro texto se toma como producción, con aviso. |
| `TG_CONSERVAR_DIAS` | `1` | Sí | Días que se guarda una foto ya procesada. |
| `TG_CONSERVAR_MENSAJES_DIAS` | `30` | Sí | Días que se guarda el texto de un mensaje. |
| `TG_FOTOS_MAX_MB` | `1024` | Sí | Tope de espacio de fotos; al pasarlo se borran las procesadas más viejas. |
| `TG_ALERTA_HORAS` | `TG_CONSERVAR_DIAS` × 24 (24 h) | Sí | Horas sin registrar un cierre o gasto antes de avisar en operaciones. |
| `TG_ALERTAS_ALIAS` | `operaciones` | Sí | Alias (en `TG_CHATS`) del chat donde se publican las alertas. |
| `TG_VENTANA_MIN` | `1` | Sí | Minutos máximos entre mensajes para que cuenten como un mismo reporte. |
| `TG_QA_SIMULAR_LECTURA` | apagado | Sí | Solo QA: `1` finge que la lectura con Claude está viva. |
| `TG_FOTOS_DIR` | `DB_DIR/telegram/fotos` | Sí | Dónde se guardan las fotos; `/fotos` si van a otro disco. **Debe ser igual en el lector con Claude.** |
| `TG_API_URL` | `https://api.telegram.org` | Sí | Dirección de la API de Telegram (solo cambia en pruebas). |
| `DB_DIR` | `/datos` | Sí (no se cambia) | Carpeta de datos. |
| `TZ` | `America/Mexico_City` | Sí | Zona horaria (turnos, horarios de recordatorio). |
| `MONITOR_PUSH_URL`, `MONITOR_PUSH_SEG` | vacía; 60 | Sí | Igual que en el tablero. |

---

## 4. Lector con Claude (`SERVICIO=ia`)

| Variable | Valor por omisión | ¿Se puede omitir? | Qué hace |
|---|---|---|---|
| `SERVICIO` | `ia` (la imagen `-ia`) | Sí | Ver «Los tres servicios». |
| `CLAUDE_CODE_OAUTH_TOKEN` | ninguno | **No** | Token de la suscripción de Claude (`claude setup-token`). Sin él no puede leer fotos. |
| `TG_CHATS` | vacío | **No** | **Los mismos que el receptor**: aquí dicen qué tipo de mensaje procesa cada chat y a qué chat responder. |
| `TG_TURNOS_PERSONAL` | vacío | Sí | Opcional; igual que el receptor. |
| `TG_AMBIENTE` | `produccion` | Sí | Igual que el receptor (debe coincidir). |
| `TG_VENTANA_MIN` | `1` | Sí | Igual que el receptor. |
| `TG_ALERTAS_ALIAS` | `operaciones` | Sí | Chat donde avisa errores de lectura. |
| `TG_FOTOS_DIR` | `DB_DIR/telegram/fotos` | Sí | Igual que el receptor (mismas fotos). |
| `IA_MODO` | **`real`** | Sí | `real` registra por la API; `sombra` solo calcula y guarda en `lector_ia/sombra.jsonl` (pruebas). |
| `API_URL` | `http://tablero:8080` | Sí | Dónde está el tablero (el nombre del servicio del compose). |
| `API_TOKEN` (o `API_TOKEN_ESCRITURA`) | la clave que guardó el tablero en `DB_DIR/secretos/api_token_escritura` | Sí | Clave de escritura. Si no se define, espera hasta 2 min a que el tablero la cree. Una definida aquí manda. |
| `HOME` | `DB_DIR/lector_ia/home` | Sí | Dónde Claude Code guarda su configuración. Se fija solo cuando el `HOME` del contenedor no se puede escribir. |
| `IA_MODELO` | vacío (el que Claude Code use) | Sí | Modelo de Claude (por ejemplo `sonnet`). |
| `IA_EJECUTABLE` | `claude` | Sí | Comando de Claude Code. |
| `IA_ESPERA_SEG` | `60` | Sí | Segundos desde que llegó la última imagen de un cierre para darlo por completo y leerlo. Es lo único que espera: gastos, texto, voz y clasificación de fotos se atienden enseguida. |
| `IA_RAPIDO_SEG` | `0.4` | Sí | Cada cuántos segundos se revisan gastos, voz y fotos nuevos. |
| `IA_MODELO_RAPIDO` | vacío (= `IA_MODELO`) | Sí | Modelo de Claude para lo rápido (gastos y clasificar fotos). |
| `IA_CLASIFICAR_IMAGENES` | `si` | Sí | Claude mira cada foto del chat de cierres al llegar y descarta gastos y otros temas; ante la duda la deja pasar como cierre. |
| `IA_ACLARACION_QUIETUD_SEG` | `20` | Sí | Segundos sin mensajes del autor para dar por terminada una aclaración. |
| `GASTO_QUIETUD_SEG` | `0` | Sí | Espera antes de seguir con un gasto (0 = la siguiente pregunta sale enseguida). |
| `IA_INTERVALO_SEG` | `5` | Sí | Cada cuántos segundos revisa si hay algo nuevo. |
| `RECORDATORIOS_AUTOMATICOS` | `true` | Sí | Recordatorios del cierre que falta (M: 15:30 y 16:00; V: 23:00 y 23:30; sábado 14:30/15:00 y 19:30/20:00). `true` = sin cambios; `false` = el bot no manda ninguno. **No se define**: existe solo para apagarlos. |
| `IA_RECORDATORIOS` | `si` | Sí | Nombre anterior de lo mismo: si dice `no`, también apaga los recordatorios. Usa `RECORDATORIOS_AUTOMATICOS`. |
| `IA_ACLARACIONES` | `si` | Sí | Preguntas al autor antes de dejar un cierre en rojo. |
| `IA_GASTOS` | `si` | Sí | Gastos con el bot (`@gasto`, `@gasto detalle`, foto de ticket). |
| `IA_BOTONES` | `si` | Sí | Botones en las preguntas de gastos (`no` = opciones numeradas). |
| `GASTO_RAPIDOS` | `2 x agua;1 x agua;papel de baño` | Sí | Botones del `@gasto` a secas, separados por `;`. |
| `IA_VOZ` | `si` | Sí | Entiende notas de voz con Whisper. |
| `IA_VOZ_MODELO` | `base` | Sí | Modelo de Whisper (`tiny`, `base`, `small`, `medium`). |
| `IA_VOZ_IDIOMA` | `es` | Sí | Idioma de las notas de voz. |
| `DB_DIR` | `/datos` | Sí (no se cambia) | Carpeta de datos. |
| `TZ` | `America/Mexico_City` | Sí | Zona horaria. |
| `MONITOR_PUSH_URL`, `MONITOR_PUSH_SEG` | vacía; 60 | Sí | Igual que en el tablero. |

Los valores `si`/`no` aceptan también `1`/`0`, `true`/`false` y `on`/`off`.

---

## 5. Lo que siempre se debe escribir

| Dónde | Variable | Por qué no puede tener valor por omisión |
|---|---|---|
| `.env` | `IMAGEN`, `DATOS_RUTA_HOST` | Dependen de tu usuario de GitHub y de tu servidor. |
| `.env` | `IMAGEN_IA` | Igual (solo si usas el lector con Claude). |
| Receptor | `SERVICIO: telegram` | La imagen es la del tablero; es lo único que lo distingue. |
| Receptor | `TG_TOKEN` | Secreto de cada bot y de cada ambiente. |
| Receptor y lector con Claude | `TG_CHATS` | Son los ids de tus grupos. |
| Lector con Claude | `CLAUDE_CODE_OAUTH_TOKEN` | Secreto de tu suscripción. |
| Tablero (mientras entres por HTTP) | `COOKIE_SECURE: "false"` | El valor por omisión (`true`) exige HTTPS. |
| QA | `TG_AMBIENTE: qa` (receptor y lector con Claude) | El valor por omisión es producción. |
| Instalaciones que comparten nombre de servidor | `COOKIE_NOMBRE` distinto | Para que QA y producción no cierren la sesión del otro. |

El resto puede quedar fuera del compose.

---

## 6. Cambios respecto a versiones anteriores

| Antes | Ahora |
|---|---|
| `SESSION_HORAS` (12 h fijas) | `SESSION_MINUTOS` (30 min, desde la última actividad). `SESSION_HORAS` se ignora y se avisa en el log. |
| `COOKIE_SECURE` valía `false` | Vale `true`. Si tu compose ya lo escribía, no cambia nada; si lo quitas, necesitas HTTPS. |
| `IA_MODO` valía `sombra` | Vale `real`. |
| `SESSION_SECRET` y `API_TOKEN_*` vacíos = sin firma estable / API apagada | Se crean solas y se guardan en `DB_DIR/secretos/`. |
| `EXCEL_ARCHIVO`, `DB_ARCHIVO` (nombres del `.env`) | `EXCEL_INICIAL`, `DB_FILE` (nombres dentro del contenedor, con el mismo valor por omisión). |
| `command:` y `healthcheck:` en cada servicio | Los pone la imagen según `SERVICIO`. |
| `HOME`, `TZ`, `DB_DIR`, límites y modos en el compose | Dentro de la imagen y del código. |

Los compose que ya escriben `command:` y `healthcheck:` siguen funcionando, porque lo escrito en el compose manda sobre la imagen. Las imágenes ya publicadas (por ejemplo `sha-f461d62`) no traen `SERVICIO`: hasta usar una imagen nueva, conserva esas líneas.

---

## 7. Diccionario de datos

Función de cada variable en cada servicio. «—» = el servicio no la usa.

| Variable | Tablero | Receptor de Telegram | Lector con Claude |
|---|---|---|---|
| `SERVICIO` | Elige `python servidor.py` y su chequeo de salud. | Elige `python -m lector_tg` y su chequeo de salud. | Elige `python -m lector_ia --vivo` y su chequeo de salud. |
| `DB_DIR` | Carpeta de la base, respaldos y claves (`secretos/`). | Carpeta de `telegram/` (mensajes, fotos, latido). | Carpeta de `telegram/` (los mismos mensajes), `lector_ia/` (lecturas guardadas, Whisper, `home`) y `secretos/` (la clave de la API). |
| `DB_FILE` | Nombre del archivo SQLite. | — | — |
| `EXCEL_INICIAL` | Excel con el que se llena la base vacía. | — | — |
| `PORT` | Puerto donde escucha. | — | — |
| `COOKIE_SECURE` | Añade `Secure` a la cookie de sesión. | — | — |
| `COOKIE_NOMBRE` | Nombre de la cookie. | — | — |
| `SESSION_MINUTOS` | Inactividad máxima de una sesión. | — | — |
| `SESSION_SECRET` | Firma las sesiones. | — | — |
| `API_TOKEN_ESCRITURA` | Clave que la API exige para cargar y consultar. | — | La lee de `secretos/` (o la recibe en `API_TOKEN`) para registrar cierres y gastos. |
| `API_TOKEN` | — | — | Clave de escritura recibida directamente (manda sobre el archivo). |
| `API_TOKEN_LECTURA` | Clave de la API solo para consultar. | — | — |
| `API_URL` | — | — | Dirección del tablero. |
| `RESPALDO_HORAS`, `RESPALDOS_CONSERVAR` | Frecuencia y cantidad de respaldos. | — | — |
| `TZ` | «Hoy», fechas de respaldos y advertencias. | Horas de turno y de retención. | Horas de turno, recordatorios y fechas de los registros. |
| `TG_TOKEN` | — | Identifica al bot ante Telegram. | — |
| `TG_API_URL` | — | Dirección de Telegram. | — |
| `TG_CHATS` | — | Lista permitida de chats y qué tipos procesa cada uno. | A qué chats responde y qué tipo de mensaje es cada uno. |
| `TG_TURNOS_PERSONAL` | — | Turno por persona (reportes y avisos). | Turno de cada cierre. |
| `TG_AMBIENTE` | — | Modo QA o producción (tiempos y marcas de turno). | Mismo modo, para interpretar turnos igual. |
| `TG_VENTANA_MIN` | — | Agrupa mensajes en reportes. | Mismo agrupamiento. |
| `TG_CONSERVAR_DIAS`, `TG_CONSERVAR_MENSAJES_DIAS`, `TG_FOTOS_MAX_MB` | — | Limpieza de fotos y mensajes. | — |
| `TG_ALERTA_HORAS` | — | Antigüedad a partir de la cual avisa que algo no se registró. | — |
| `TG_ALERTAS_ALIAS` | — | Chat de alertas del receptor. | Chat donde avisa errores de lectura. |
| `TG_QA_SIMULAR_LECTURA` | — | Finge la lectura viva en QA. | — |
| `TG_FOTOS_DIR` | — | Dónde guarda las fotos. | Dónde las lee. |
| `CLAUDE_CODE_OAUTH_TOKEN` | — | — | Credencial de Claude Code. |
| `HOME` | — | — | Configuración de Claude Code. |
| `IA_MODO` | — | — | Registrar de verdad o solo simular. |
| `IA_MODELO`, `IA_EJECUTABLE` | — | — | Modelo y comando de Claude. |
| `IA_ESPERA_SEG`, `IA_INTERVALO_SEG` | — | — | Tiempos de lectura. |
| `RECORDATORIOS_AUTOMATICOS`, `IA_RECORDATORIOS`, `IA_ACLARACIONES`, `IA_GASTOS`, `IA_BOTONES`, `GASTO_RAPIDOS` | — | — | Interruptores y textos de las funciones del bot. |
| `IA_VOZ`, `IA_VOZ_MODELO`, `IA_VOZ_IDIOMA` | — | — | Transcripción de notas de voz. |
| `MONITOR_PUSH_URL`, `MONITOR_PUSH_SEG` | Aviso de que sigue sano. | Aviso de que sigue sano. | Aviso de que sigue sano. |
