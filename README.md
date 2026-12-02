# Tablero financiero del gimnasio (con base de datos)

Un solo contenedor con tres cosas: el **tablero** (Indicador de performance y Metas), la **base de datos SQLite** donde viven los cierres, gastos, metas y usuarios,
y una **API** para dar de alta cierres y gastos nuevos (la usará el lector de los chats). El Excel deja de ser la fuente: se usa una sola vez para llenar la base y después
se genera **un respaldo en Excel** cuando lo necesites.

## Qué guarda la base (`kpis.db`)

| Tabla | Columnas |
|---|---|
| `ingresos` (un registro por cierre) | fecha, turno, personal, mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente, **total** (la base lo calcula: suma de los cinco montos; el excedente puede ser negativo), **revisado** (0 = pendiente, 1 = aprobado), **estado** (semáforo de la situación: `verde` consistente, `amarillo` inconsistencia leve, `rojo` grave) |
| `egresos` | fecha, personal, tipo, concepto, efectivo, electronico, **total** (calculado), **revisado**, **estado** (igual que en ingresos) |
| `metas` | periodo (`estandar` o AAAA-MM), meta_ingresos, meta_socios, notas, lectura |
| `usuarios` | user, pass (SHA-256), perfil (`admin`, `user` o `invitado`), activo (1 o 0), y los datos de personal: turno (`M`/`V`), nombre_telegram, nomina (semanal), dia_pago (día de la semana) y bono |
| `gastos_recurrentes` | tipo, concepto, monto, forma_pago, periodicidad, dia_semana, primera_fecha, activo (gastos que el servidor registra solo) |
| `pagos_automaticos`, `ajustes` | apoyo del proceso diario: llave única de cada pago ya generado (evita duplicados) y la fecha de su última corrida |
| `bitacora`, `historial` | apoyo: de dónde vino cada registro cargado por la API (observaciones y mensajes de origen) y qué había antes de cada cambio hecho en pantalla |

Una base creada con una versión anterior se actualiza sola al arrancar (agrega `estado`, conserva el semáforo que ya traía la bitácora y deja anotada la versión del esquema).

Todos los registros cuentan para los indicadores, estén revisados o no. Lo revisado solo indica que ya lo aprobó un administrador.

## Quién ve qué

El menú es: **Meta del mes** (es la pantalla con la que entra cualquiera), **Indicadores**, **Datos**, **Revisión** y, solo para el administrador y al final, un **engrane** (sin nombre) con *Salud del sistema* y *Acerca de*.

| Perfil | Ve |
|---|---|
| `invitado` | Solo **Meta del mes**. El servidor no le entrega más: de los gastos recibe únicamente, por mes, si está completo y cuántos cierres faltan por revisar (sin categorías ni montos). |
| `user` | **Meta del mes** e **Indicadores** (solo lectura). |
| `admin` | Todo: además **Datos** (combo *Metas / Usuarios / Nómina / Gastos recurrentes*), **Revisión**, con el botón *Descargar respaldo en Excel* (a la izquierda de «Instrucciones»), y el **engrane** (Salud del sistema / Acerca de). |

**Ambiente.** Producción usa el tema oscuro. QA (`AMBIENTE=qa`) usa el tema claro, titula la pestaña «QA - Tablero Financiero» y muestra «Versión : <sha del commit>» (la fija la imagen: `VERSION_IMAGEN`; si no se conoce, solo «QA :»).

### Revisión
Combos **Tabla** («Cierre de caja» o «Gasto») y **Mes** (por omisión cierres de caja y el último mes). Cada fila termina con la palomita **Revisado**:

- **Color de la fila**: *revisado* siempre es verde claro, sin importar su semáforo. *Sin revisar* toma el color de su `estado`: verde = sin color, amarillo = amarillo claro, rojo = rojo tenue.
  La columna **Situación** escribe el estado con su nombre: verde = «consistente», amarillo = «inconsistente», rojo = «error» (en la base y la API se guardan como verde / amarillo / rojo; no depende solo del color) y, en amarillo o rojo, la observación del análisis aparece debajo de la fila.
  El `estado` lo fija la carga automática: en pantalla solo se muestra. Quitar o poner la revisión no lo cambia, y un registro capturado a mano nace `verde`.
- **Distribución**: el título «Revisión de registros» lleva a su derecha la etiqueta **Instrucciones** (plegada), que no se mueve; al abrirla, el texto aparece debajo del título. Las columnas miden lo que su dato necesita (sin repartir el sobrante) y ninguna celda se parte en dos renglones. Turno y Tipo llevan además campos sin la flecha de lista: la lista de sugerencias aparece al escribir (o con la flecha ↓ del teclado). La tabla tiene un alto máximo de ~20 renglones con scroll propio; el encabezado y el pie (conteo y suma) quedan fijos. Lo mismo aplica a Usuarios para las instrucciones.
- **Mostrar revisados** (casilla, marcada por omisión): muestra todo el mes. Desmarcada, oculta las filas ya revisadas y deja solo las no revisadas; el pie dice «N de M registros» y la suma sigue lo visible.
- **Aceptar consistentes** (acción de texto con una palomita ✓, junto a la casilla). A su derecha, en la misma barra, **Agregar cierre** / **Agregar gasto** con el mismo estilo de texto, sin palomita: marca como revisados y guarda, de un clic, todos los registros **verdes sin revisar** de la tabla y el mes que estás viendo.
  A cada uno se le hace lo mismo que al pulsar su Guardar con la palomita puesta, con los datos que tenga en pantalla (incluidos tus cambios sin guardar): si el servidor
  encuentra un error o una advertencia, ese registro **no se guarda**, conserva tus cambios y su motivo queda bajo la fila; al final aparece la alerta «No fue posible guardar todos debido a inconsistencias en sus datos».
  Si todos son consistentes se guardan sin alerta. Mientras corre, la pantalla se bloquea con cursor de espera. Los amarillos y rojos nunca se aceptan en masa.
- Revisado = solo lectura. Si le **quitas la palomita**, se guarda al instante, la fila se vuelve editable y aparece **Eliminar**.
- Una fila editable no se guarda hasta pulsar **Guardar**. En ingresos se editan turno, membresías, mercancías y excedente; el total se recalcula solo.
  La fecha y el personal se capturan solo al crear el registro.
- **Agregar cierre / Agregar gasto** pone una fila nueva al final. Mínimo: fecha, turno, personal y total distinto de 0 (puede ser negativo). Una fila nueva puede guardarse ya como revisada.
- Al guardar, el servidor revisa inconsistencias (ya existe un cierre de esa fecha y turno, fecha futura o de hace más de 400 días, montos negativos o muy altos, turno que no es M/V/TM/TD,
  personal o categoría nunca vistos, posible gasto duplicado). Si hay, muestra la lista y **tú decides** si guardar de todos modos.
- **Eliminar** pide confirmación y solo existe en filas sin revisar. Se borra de forma definitiva (queda copia de lo que había en `historial`).

### Regla de «mes completo»
- Un mes es **completo** cuando sus gastos incluyen **Nómina y Renta** y además **todos sus cierres de caja están revisados**. Si no, el resultado del mes y del año se muestran como *provisionales* (con nota que explica la causa).
- Los gastos sin revisar no entran en la regla; solo los cierres. `egresos_mensual` trae `cierres_sin_revisar` por mes (viene de `kpis.py`).

### Usuarios
- Un usuario **activo** no se edita: primero se **inactiva** (pide confirmación). Los usuarios **no se borran**, solo se inactivan.
- La contraseña **nunca se muestra**. En un usuario editable puedes escribir una nueva; al guardar pide escribirla otra vez y, si no coinciden, no se guarda.
  Se almacena como SHA-256. Mínimo 8 caracteres.
- Para activar a alguien deben estar completos nombre, perfil y contraseña. Un usuario inactivo sí puede guardarse incompleto.
- No puedes inactivar tu propio usuario ni dejar el sistema sin un administrador activo. Un usuario inactivado pierde el acceso en su siguiente consulta.
  Consecuencia: **un admin no puede cambiar su propia contraseña**; la cambia otro admin (por eso conviene tener dos).

Perfiles: `admin` ve todo, `user` ve Indicadores y Meta del mes, `invitado` solo Meta del mes.

### Metas
En **Datos > Metas**: un formulario para la meta de un mes, otro para la meta estándar y la lista de metas por mes. Un mes sin meta propia usa la estándar; si dejas un campo vacío, ese dato usa la estándar. La meta de un mes puede **eliminarse** (la estándar no).

### Nómina
**Datos > Nómina** lista los usuarios activos con los datos que usan la carga desde Telegram y el pago automático. Se pulsa *Editar* en una fila; *Guardar* se habilita al cambiar algo y *Cancelar* descarta; en ambos casos la fila vuelve a solo lectura.
- **Nombre Telegram**: cómo aparece la persona en el grupo (así se sabe quién reporta). **Turno**: vacío, `M` o `V` (decide el turno de los cierres que reporta).
- **Nómina semanal** y **Día de pago** (día de la semana): si hay nómina, el día es obligatorio. Los montos se guardan tal cual (por ejemplo 1470), sin redondeos.
- **Bono**: monto del bono «Meta del mes». Vacío = sin bono.

### Gastos recurrentes
**Datos > Gastos recurrentes**: gastos que no son de nómina y se repiten solos (renta, internet, garrafones, suscripciones…). Se agregan con Tipo, Concepto, Monto, Forma de pago (efectivo o electrónico) y Periodicidad: diario, semanal (pide el día de la semana), quincenal (cada 14 días), mensual, bimensual, trimestral o anual (piden la fecha de la primera vez, desde mañana). Si el día no existe en un mes se usa el último día de ese mes.
Con *Editar* se cambian tipo, concepto, monto, forma de pago, si está activo y la fecha de la próxima vez; la periodicidad no se cambia (se crea otro gasto). Un gasto inactivo deja de generarse. *Eliminar* lo borra de forma definitiva y pide confirmación: los gastos que ya generó se conservan.

### Pagos automáticos (proceso diario)
Dentro del servicio `tablero`, al arrancar y todos los días a `PAGOS_HORA` (6:00 hora de México), el servidor registra solo, como gastos **sin revisar y en verde** (se aprueban en Revisión):
- la **nómina** de cada usuario activo, el día de pago que tiene capturado;
- el **bono** «Meta del mes»: el primer sábado del mes, si los ingresos del mes anterior superaron la meta de ese mes (la propia o, si no la tiene, la estándar); espera mientras el mes anterior tenga cierres sin revisar;
- los **gastos recurrentes** que tocan ese día (a partir del día siguiente a su alta).
Es idempotente (cada pago tiene una llave única: no se duplica, y uno que borraste en Revisión no se vuelve a crear), no genera retroactivos (máximo los últimos 7 días desde la última corrida) y reintenta un pago fallido hasta 7 días; al tercer intento fallido avisa en el chat de operaciones. La nómina y el bono se registran en efectivo salvo que pongas `PAGOS_FORMA_NOMINA=electronico`. Corre igual en QA y en producción; `PAGOS_AUTOMATICOS=false` lo apaga (no hace falta definirla: por omisión está encendido).

## Engrane «Sistema» (solo administrador)
Último ícono del menú (un engrane, sin nombre). El servidor solo entrega su contenido a un administrador con sesión; para los demás perfiles ni aparece. Es de **solo lectura**: no cambia nada ni envía mensajes.

**Salud del sistema** (es la que se abre por omisión; se actualiza sola cada 20 s sin renovar la sesión):
- *Estado general* y *Servicios*: tablero, receptor de Telegram y lectura con Claude, con su último latido. Verde/amarillo/rojo según umbrales fijos (receptor 3 y 10 min; lectura 15 y 30 min).
- Tarjetas: registros por revisar (rojos y amarillos), Telegram y lectura (mensajes pendientes, cola de avisos), pagos automáticos, respaldos, disco y datos, base de datos y configuración activa (nunca muestra claves).
- *Registros (logs)*: los tres servicios escriben en `/datos/logs/<servicio>-AAAA-MM-DD.log`; se filtra por servicio, nivel, cantidad y texto. Las claves y tokens se tapan antes de escribirse. Se conservan 14 días (`LOG_DIAS`), con tope por día (`LOG_MAX_MB`); `LOGS_ARCHIVO=false` los apaga.

**Acerca de**: horas en línea, fecha de publicación de la imagen (`FECHA_IMAGEN`, la pone GitHub al compilar), sha de la versión, fecha y hora del paquete (`PAQUETE_FECHA` en `app/acerca.py`, que se actualiza en cada paquete), un párrafo y un diagrama de la arquitectura con los terceros (Telegram y Claude), la leyenda «Ricardo españa powered by Claude pro» y el botón **Manual de usuario**. El botón abre siempre `/datos/manual.pdf` (no se configura la ubicación ni el nombre); si el archivo no existe aparece desactivado.

## DNS de los contenedores (`resolv.conf`)
El receptor de Telegram y la lectura con Claude necesitan encontrar `api.telegram.org` y `api.anthropic.com` (y la lectura, además, al contenedor `tablero`). En algunos servidores (p. ej. un NAS con Tailscale) el DNS que Docker reparte no se puede leer o no llega a Internet y se nota así: **el receptor no llega a Telegram, la lectura no llega a Claude o al tablero, y en los registros aparecen errores de «name resolution» o «Temporary failure in name resolution»**, aunque haya Internet.

Por eso el compose monta `<carpeta de datos>/resolv.conf` como `/etc/resolv.conf` de esos dos servicios, y un paso de un solo uso (`dns-inicial`, se enciende solo con `--profile telegram` o `--profile ia`) **crea ese archivo la primera vez si no existe**. Nunca lo reescribe: si ya existe, el que vale es el tuyo. Si en su lugar hay una carpeta vacía con ese nombre (la que crea Docker cuando el archivo falta), la cambia por el archivo.

El contenido por omisión son tres líneas:
```
nameserver 127.0.0.11   # el DNS de Docker: resuelve los nombres de los contenedores («tablero») y consulta el DNS del servidor
nameserver 1.1.1.1      # respaldo público (Cloudflare)
nameserver 8.8.8.8      # respaldo público (Google)
```
Se consultan en orden. **Conserva la primera línea:** sin ella los contenedores ya no resuelven el nombre `tablero`.

**Si los componentes no se comunican en tu red**, edita `<carpeta de datos>/resolv.conf` según tu instalación (p. ej. el DNS de tu router o el de tu oficina) y haz `docker compose restart lector-telegram lector-ia`. Para comprobar que un contenedor resuelve: `docker exec lector-ia python -c "import socket; print(socket.gethostbyname('tablero'))"`. Si el paso `dns-inicial` termina con error (`docker logs dns-inicial`), el motivo viene escrito (casi siempre: la carpeta de datos no es escribible por el usuario `PUID:PGID`; es la misma condición que necesita la base).

## La API de carga (`/api/v1`)

Solo **agrega** registros nuevos y consulta. No modifica ni borra: eso se hace en la pantalla Revisión.
Cada petición lleva `Authorization: Bearer <API_TOKEN_ESCRITURA>` (o la de lectura, solo para consultar).

| Método y ruta | Qué hace |
|---|---|
| `POST /api/v1/ingresos` | Un cierre (objeto) o varios (lista, o `{"registros":[...]}`) |
| `POST /api/v1/egresos` | Un gasto o varios |
| `POST /api/v1/registros` | Lote mezclado (cada uno con `"tabla":"ingresos"` o `"egresos"`) |
| `GET /api/v1/ingresos?mes=AAAA-MM`, `/egresos?mes=`, `/bitacora`, `/estado` | Consultas |

Cierre: `fecha, turno, personal, mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente`
(+ opcionales `id_origen, estado (verde|amarillo|rojo; por omisión verde), observaciones, fuente`). `estado` se guarda en la propia fila y las consultas `GET /api/v1/ingresos` y `/egresos` lo devuelven. Gasto: `fecha, personal, tipo, concepto, efectivo, electronico` y `id_origen` obligatorio.

- **Todo o nada**: un lote con un error no escribe nada (422 con la lista de errores). Máximo 200 registros.
- **Idempotente**: reenviar el mismo `id_origen` con los mismos datos responde `sin_cambios`. Con otros datos, 409 (se corrige en Revisión).
  Si el registro se eliminó en Revisión, tampoco se vuelve a cargar (409). En ingresos, si no mandas `id_origen` se usa `fecha|turno`.
- **Un cierre por fecha y turno.** Si llega un cierre de una fecha y turno que ya existen: con el **mismo monto** (diferencia de 5 pesos o menos) es el mismo cierre mandado otra vez y la API lo **rechaza** (409); con un **monto distinto** (más de 5 pesos) lo **registra en rojo** con la explicación «cierre repetido con monto distinto», para no perder el dato, y se revisa en Revisión. Vale tanto contra lo ya guardado como dentro del mismo envío. En pantalla, en cambio, es una advertencia que puedes aceptar.
- Los registros cargados entran **sin revisar**. Si tienen advertencias (categoría nueva, posible duplicado, etc.) se cargan igual y quedan en **amarillo** con la observación (si ya venían en rojo, siguen en rojo).
- Campos desconocidos, `total` o `revisado` → 422. `PUT`, `PATCH` y `DELETE` → 405.
- Se bloquea 60 s una dirección tras 5 claves incorrectas.

Para probar sin escribir código: importa `pruebas_api/KPIs_API_v2.postman_collection.json` en Postman (variables `base_url`, `token_escritura`, `token_lectura`),
o corre `python3 pruebas_api/simular_dia.py http://IP-DEL-NAS:8080 TU_TOKEN`.

## Receptor de Telegram (lector_tg) y ambiente de pruebas (QA)

Servicio aparte, **dentro de la misma imagen**, que guarda lo que se escribe en los grupos de Telegram y puede escribir en ellos. Todavía **no interpreta** nada ni carga datos al tablero: eso viene después (lectura con Claude). Hoy:

- Sondea a Telegram (`getUpdates`) y guarda, solo de los chats permitidos, cada mensaje: texto, foto (o imagen enviada como archivo), autor, hora (UTC y de México), a qué mensaje responde, a qué álbum pertenece y si fue editado (la versión anterior queda en `ediciones`).
- Lo de cualquier otro chat **se descarta**; solo se anota en el registro el id y el nombre del chat para que puedas configurarlo.
- No pierde mensajes si se reinicia y no los duplica. Una foto que no baja se reintenta; las de más de 20 MB se marcan.
- Guarda en `DB_KPIS/telegram/`: `mensajes.db` (texto y datos, muy liviano) y las fotos. **Las fotos pueden ir a otro disco** con `TG_FOTOS_DIR` (por ejemplo un disco de datos de usuario) sin mover nada más.
- Limpieza (cada hora): la foto de un mensaje **ya procesado** se borra al día (`TG_CONSERVAR_DIAS`, 1 por omisión; vive entre 1 día y 1 día + 1 h). El texto del mensaje se guarda 30 días (`TG_CONSERVAR_MENSAJES_DIAS`; pesa casi nada) y queda marcada «purgada». Además hay un **tope de espacio** (`TG_FOTOS_MAX_MB`, 1024): si se pasa, se borran primero las procesadas más viejas.
- **Lo pendiente nunca se borra**, pero no debe tardar: si un cierre o gasto lleva más de 24 h (`TG_ALERTA_HORAS`) sin registrarse, el bot publica **un solo aviso** en el chat «operaciones» (`TG_ALERTAS_ALIAS`) con hora, grupo, autor, tipo, id del mensaje, un extracto del texto y el motivo del error si lo hay (máx. 10; el resto como «y N más»). Se repite cada 24 h mientras siga pendiente y se acaba cuando se registra.
- Los avisos y la regla «solo lo procesado» **solo funcionan con la lectura con Claude activa** (latido en los últimos 10 min). Sin ella (fase de pruebas de recepción) nada puede estar «procesado», así que se aplica solo la edad a todo y no se manda ningún aviso.
- **Turno de un reporte (solo M o V):** un *reporte* son los mensajes (fotos, textos, respuestas) que llegan con no más de 1 minuto entre uno y otro (`TG_VENTANA_MIN`); una edición pertenece al reporte de su mensaje. Pasado 1 minuto empieza otro reporte, que debe comenzar con un mensaje (o pie de foto) que diga «J » o «R » para saber de quién es. En **producción** el turno lo decide quién lo manda: su turno y su nombre de Telegram se capturan en el tablero (**Datos > Nómina**; se compara con el usuario, el nombre de Telegram, el @usuario o el id, tolerando variantes como «Jeremy Ruiz») y, si no hay coincidencia, la hora de llegada (21:30 a 23:30 = V, lo demás M). `TG_TURNOS_PERSONAL` (p. ej. `Jeremy=M;Rodolfo=V`) sigue existiendo solo como respaldo opcional: lo que diga la tabla de usuarios manda. En **QA** manda la marca: «J » = M, «R » = V.
- **Modo QA (`TG_AMBIENTE=qa`):** el tiempo corre 24 veces más rápido: una hora vale un día. La foto procesada dura 1 hora, el texto 30 horas, el aviso de pendientes sale a la hora y se repite cada hora, y la limpieza corre cada 2.5 minutos. Sin marca ni persona, los minutos 40 a 50 de cada hora cuentan como V. `TG_QA_SIMULAR_LECTURA=1` finge que la lectura con Claude está viva para probar el aviso en el chat de operaciones (mientras esté activo nada se borra, porque todo queda pendiente).
- **Probar sin Telegram, con un historial de WhatsApp:** `python -m lector_tg.importar_whatsapp chat.txt CARPETA_DE_FOTOS DESTINO` convierte la exportación del chat en mensajes con la misma estructura que deja el receptor (`DESTINO/telegram/mensajes.db` y sus fotos; las fotos seguidas del mismo autor y minuto quedan como álbum). El módulo que lee con Claude no distingue su origen. Revisa el resultado con `DB_DIR=DESTINO TG_CHATS="-1001=cierres:cierre,gasto,pago" TG_TURNOS_PERSONAL="Jeremy=M;Rodolfo=V" python -m lector_tg --grupos 50`. Límites: WhatsApp solo guarda la hora hasta el minuto, y no hay respuestas ni ediciones.
- **Fecha de cada cierre** (`lector_tg/fechas.py`, la usará la lectura con Claude): 1) la fecha de la pantalla de Windows; 2) si no trae, la anotada en la libreta; 3) si ninguna trae, el día en que llegó el mensaje (en amarillo). Cuando un reporte trae varios cierres (lotes de 3 días), cada foto de pantalla se empareja con su libreta por el monto del cierre. Solo puede haber un cierre por fecha y turno: el repetido con el mismo monto (±5 pesos) se rechaza; con monto distinto se registra en rojo y, si su fecha salió del día de llegada, la observación dice que no se conoce la fecha real.
- Para ver cómo quedaron los reportes: `docker exec lector-telegram python -m lector_tg --grupos 10`.
- Escribe con `enviar`: responde a un mensaje, menciona a la persona y respeta unos 20 mensajes por minuto por grupo.
- Turnos (`turnos.py`): un reporte de cierre que llega de 21:30 a 23:30 es **V**; cualquier otro horario es **M**. Un aviso de pago cae en el turno en servicio (M 6:00–15:00, V 15:00–23:00).

Variables: `TG_TOKEN` (token del bot de ese ambiente), `TG_CHATS` (`-100111=cierres:cierre,gasto,pago;-100222=operaciones:gasto`), `TG_CONSERVAR_DIAS`, `TG_CONSERVAR_MENSAJES_DIAS`, `TG_ALERTA_HORAS`, `TG_ALERTAS_ALIAS`, `TG_AMBIENTE`, `TG_TURNOS_PERSONAL`, `TG_QA_SIMULAR_LECTURA`, `TG_FOTOS_DIR`, `TG_FOTOS_MAX_MB`, `TG_API_URL` (solo para pruebas), `DB_DIR`, `TZ`.

**Cómo ponerlo a funcionar** (en este NAS de pruebas va en el mismo compose que el tablero y con las mismas rutas; el servicio `lector-telegram` ya viene en el `docker-compose.yml`, con el perfil `telegram`):
1. En @BotFather: `/setprivacy` → **Disable** para el bot, y agrégalo como administrador a los grupos.
2. En `.env`: `TG_TOKEN=` (el token del bot de ese ambiente; solo vive ahí) y, la primera vez, `TG_CHATS=` vacío.
3. `docker compose --profile telegram up -d`. Escribe algo en cada grupo y mira `docker logs lector-telegram`: aparece «Chat NO configurado: id=-100…».
4. Con esos ids llena `TG_CHATS` (`-100111=cierres:cierre,gasto,pago;-100222=operaciones:gasto`) y vuelve a levantar.
5. Para ver lo guardado: `docker exec lector-telegram python -m lector_tg --ver 20` (los últimos 20 mensajes, con su autor, hora, si responde a otro, álbum, si fue editado y si la foto bajó).

Fotos en otro disco: en `.env` pon `TG_FOTOS_RUTA_HOST=/ruta/del/hdd/telegram_fotos` y `TG_FOTOS_DIR=/fotos`.

Un mismo token no puede leerse desde dos lugares a la vez (Telegram responde «conflicto 409» y el receptor lo avisa en el registro): por eso producción y QA usan bots distintos. Pruebas: `cd app && python3 -m unittest test_tg` (contra un Telegram simulado).

## Lectura con Claude (lector_ia) — simulación

Claude **solo transcribe** cada foto (cada línea de la libreta, cada cifra de la pantalla); el código fijo hace las cuentas: `conciliar.py` (membresías, mercancías, electrónico, efectivo, excedente, semáforo), `lector_tg/fechas.py` (fecha del cierre y repetidos) y `proceso.py` (une todo y arma el registro `ingresos` para la API, con `id_origen` estable).

```
python -m lector_ia --simular CARPETA --leer guardadas|claude [--limite N] [--desde AAAA-MM-DD] [--mes AAAA-MM] [--contra Data_Base.xlsx] [--salida resultado.json]
```

No registra nada. `CARPETA` es la que contiene `telegram/mensajes.db` (DB_DIR o la que deja `importar_whatsapp`). Las lecturas se guardan en `CARPETA/lector_ia/lecturas` y se reutilizan (`--leer guardadas`); `--leer claude` usa Claude Code (`claude -p`) con `CLAUDE_CODE_OAUTH_TOKEN`. `--contra` compara cada cierre propuesto con lo capturado a mano en la hoja `Detalle Ingresos`.
Leer fotos de verdad requiere la imagen `…-ia` (`app/Dockerfile.ia`: la misma app + Node + Claude Code; se publica con el mismo workflow). Pasos:
1. Token de tu suscripción (una vez): `docker run -it --rm IMAGEN_IA claude setup-token`; va solo en `CLAUDE_CODE_OAUTH_TOKEN` del compose o del `.env`.
2. `docker compose --profile ia up -d` (servicio `lector-ia`, sin puertos).
3. `docker exec lector-ia python -m lector_ia --simular /datos/CARPETA --leer claude --limite 3 --contra /datos/Data_Base.xlsx`

### En vivo (`python -m lector_ia --vivo`, es lo que corre el servicio `lector-ia`)

Toma los reportes que `lector-telegram` va guardando y, cuando pasan `IA_ESPERA_SEG` segundos (60 por omisión) desde que llegó la última imagen de un cierre, y sus fotos y notas de voz ya están descargadas y transcritas, los lee con Claude, hace las cuentas y los registra.

**Rapidez: qué espera y qué no.** El bot debe sentirse ágil, así que **solo el cierre conserva su espera de 1 minuto** (para dejar que lleguen todas sus fotos; se cuenta desde que la imagen *llegó*, no desde que se terminó de analizar). Todo lo demás se atiende enseguida:
- **Gastos** (`@gasto` o `@"registrar gasto"`): salen de inmediato las preguntas y los menús, y la siguiente pregunta sale apenas se contesta la anterior.
- **Texto y voz**: se analizan al llegar (las notas de voz con Whisper). Si es un gasto va por la vía rápida; si no tiene que ver, se ignora.
- **Fotos**: cada imagen se analiza con Claude en cuanto llega. En el chat de **cierres**: un gasto u otro tema se ignora y una imagen de cierre solo se procesa cuando ya pasó el minuto desde que llegó. En el chat de **operaciones**: solo se procesan las imágenes de gasto (las de cierre y de otros temas se ignoran). Ante la duda, una imagen se deja pasar como cierre (es peor perder la foto de un cierre).
- Técnicamente: el receptor tiene un hilo propio para enviar (revisa la salida cada ~0.25 s, respetando los límites de Telegram), y el proceso de IA corre gastos, voz, imágenes y cierres en hilos separados. Variables: `IA_RAPIDO_SEG` (0.4), `IA_MODELO_RAPIDO`, `IA_CLASIFICAR_IMAGENES`, `IA_ACLARACION_QUIETUD_SEG` (20), `GASTO_QUIETUD_SEG` (0).
- `IA_MODO=sombra` (para probar): no toca el tablero; cada cierre que registraría se agrega a `lector_ia/sombra.jsonl` y se escribe en el registro (`docker logs lector-ia`). Sirve para compararlo con tu captura manual.
- `IA_MODO=real` (por omisión): lo manda por la API (`API_URL`, por omisión `http://tablero:8080`; la clave de escritura la toma sola de `<datos>/secretos/`, donde el tablero la guardó, salvo que la definas en `API_TOKEN`). Un repetido (409) no es error; si el tablero está apagado se reintenta.
- Si Claude falla se reintenta a 1, 5 y 15 min; si sigue fallando se avisa en el chat `operaciones` (la lectura no tiene el token del bot: pide el aviso por una cola y `lector-telegram` lo escribe) y el reporte queda pendiente con sus fotos.
- Los avisos de pago de un mensaje aparte se guardan unos días y se suman al cierre de su fecha y turno.
- **Turno de cada cierre, por niveles:** (1) el nombre escrito arriba de la libreta, junto al fondo (Jeremy = M, Rodolfo = V; tolera «jeremmy», «Jeremy Ruiz»; con dos nombres, el que está arriba de los datos); si no hay o no se reconoce, (2) QA: marca «J »/«R » o quien lo manda; producción: quien lo manda (Telegram); y (3) la hora de llegada (QA: minutos 40 a 50 = V; producción: 21:30 a 23:30 = V, lo demás M). Si el turno sale de la hora, o contradice a quien lo mandó, el cierre queda en amarillo con la nota.
- **Recordatorios** (`RECORDATORIOS_AUTOMATICOS`, por omisión `true`; `false` los apaga todos; el nombre anterior `IA_RECORDATORIOS=no` también los apaga): si falta el cierre del día, el bot escribe en el grupo de cierres. M: lunes a viernes 15:30 y 16:00, sábado 14:30 y 15:00. V: lunes a viernes 23:00 y 23:30, sábado 19:30 y 20:00. Domingo no. El primero usa una de 20 frases amables y el segundo una de 20 firmes (al azar, sin repetir las últimas 12). No avisa si el cierre ya llegó, si sus fotos se están leyendo o si ya está capturado en el tablero.

- **Preguntas al autor antes de dejar un cierre en rojo** (`IA_ACLARACIONES`, «no» las apaga): el bot responde al primer mensaje del reporte, mencionando a quien lo mandó, con una pregunta concreta según el motivo: falta la foto de la libreta o del sistema (la pide); la libreta no cuadra (pide corregirla y mandar la foto); las membresías superan al sistema o hay un excedente (pide la explicación, salvo que el reporte ya la traiga: entonces se registra con ella); cierre repetido con otro monto o fecha desconocida y repetida (pregunta de qué fecha es o qué pasó; si el autor dice la fecha, se usa esa). A los 20 min sin respuesta manda un recordatorio y a los 40 min registra el cierre en rojo con una nota. Cualquier respuesta (texto o foto, respondiendo al bot o escrita por el mismo autor) cuenta como respuesta y no se lee como un reporte nuevo. Si responde con fotos nuevas, sustituyen a la libreta o al sistema anteriores, se vuelve a validar todo y, solo si sigue sin cuadrar, se pregunta una segunda y última vez. Una respuesta de texto se registra tal cual en rojo con lo que dijo el autor en observaciones. Al terminar el bot avisa que ya quedó registrado. Todo queda guardado en `telegram/mensajes.db` (tabla `aclaraciones`), así que un reinicio no pierde conversaciones.

- **Gastos con el bot** (`IA_GASTOS`, «no» los apaga; el chat debe llevar el tipo `gasto` en `TG_CHATS`). Tres caminos, todos con la hora del mensaje como fecha y a nombre de quien lo mandó:
  - **Foto de un ticket**: en el chat de operaciones toda foto es un gasto, y en el de cierres toda foto es un cierre (una foto con `@gasto` en el de cierres recibe la indicación de mandarla a operaciones). Se lee al instante, sin esperar la ventana de 5 min. Claude lee tienda, fecha, artículos, total y forma de pago y propone tipo y concepto de los que ya hay en la base. Fecha = la del ticket y, si no se ve, la del mensaje. Si hay monto pero no forma de pago se toma efectivo; si no hay monto, se pregunta. Queda con «revisado = 0»: verde si todo se leyó claro o el autor lo contestó, amarillo si algo quedó sin aclarar o dudoso (el autor no contestó a tiempo).
  - **`@gasto` a secas**: al momento sale un formulario con botones: concepto (`2 x agua`, `1 x agua`, `papel de baño`, `Otro`; se cambian con `GASTO_RAPIDOS`) y luego el monto, que se escribe. Tipo «Insumos», efectivo, revisado 0, verde.
  - **`@gasto detalle`**: botones de tipo (los valores únicos de la tabla de gastos más los tipos base), concepto escrito, botones de forma de pago (Efectivo / Tarjeta / Transferencia) y monto escrito. Revisado 0, verde.
  - `@gasto 350 zorro efectivo` (con datos) sigue funcionando: Claude lo interpreta y solo pregunta lo que falte. Los botones solo los puede pulsar quien mandó el gasto; si alguien más los pulsa, el bot le avisa que la pregunta es de otra persona. Con `IA_BOTONES=no` las mismas preguntas salen con opciones numeradas por texto. Recordatorio a los 20 min y a los 40 min se registra en amarillo con lo que haya (tipo «Por clasificar» si faltó; sin monto no se puede registrar y se avisa en operaciones). Un gasto cuyo registro falla se reintenta a 1, 5 y 15 min y después aparece en Revisión → «error tablero» (con Reenviar), igual que los cierres.
- **Varios cierres en un mismo lote de fotos**: si en un mismo lote llegan, por ejemplo, 2 libretas y 2 pantallas del sistema, el lector las empareja por el monto más cercano (la pantalla con la libreta cuyo total se parece más), atiende el cierre que llegó primero con el flujo normal (pregunta al autor si hace falta → registro) y después el siguiente, uno a la vez. Cada cierre toma su fecha de su propia libreta; si dos pantallas muestran el mismo reloj de Windows, ese reloj no se usa para ninguno; y un cierre sin ninguna fecha visible toma el día en que llegó y queda en amarillo (no hereda la fecha del otro). El lector procesa un lote cuando lleva `IA_ESPERA_SEG` segundos (60 por omisión) desde que llegó su última imagen, revisando cada `IA_INTERVALO_SEG` (5).
- **Salud y avisos a un monitor.** Los tres servicios traen el `healthcheck` dentro de la imagen (60 s / 10 s / 3 reintentos / 120 s de arranque; `docker ps` los marca `healthy` o `unhealthy`): el tablero consulta `/salud`, el receptor mira su propio latido y el lector con Claude mira que haya dado señales de vida en los últimos 15 min (`python -m lector_ia --salud`; termina con 0 si está sano). Además, cada servicio puede avisar por sí solo a un monitor externo (por ejemplo un monitor tipo *push* de Uptime Kuma) con `MONITOR_PUSH_URL` en cada servicio (en el compose de ejemplo se llena desde `MONITOR_PUSH_URL_TABLERO`, `MONITOR_PUSH_URL_RECEPTOR` y `MONITOR_PUSH_URL_LECTOR_IA` del `.env`; vacía = no se avisa; `MONITOR_PUSH_SEG`, 60 por omisión, es cada cuánto). El aviso es una petición saliente y solo se manda mientras el servicio está sano: si se traba, se cae o el servidor se apaga, los avisos se detienen y el monitor da la alarma al vencer su plazo (pon en el monitor un plazo mayor, p. ej. 150 s). No se abre ningún puerto y la dirección, que lleva una clave, nunca se escribe en el log. Si el monitor no responde, se anota una vez y se sigue intentando.
- **Notas de voz** (`IA_VOZ`, «no» las apaga): se transcriben con Whisper (`faster-whisper`, modelo `IA_VOZ_MODELO`, «base» por omisión) dentro del contenedor `-ia`; el audio no sale de tu NAS. La primera vez que arranca el lector baja el modelo (~500 MB) a `lector_ia/whisper` dentro de la carpeta de datos y lo conserva; mientras carga, las notas esperan. La transcripción pasa a ser el texto del mensaje, así que sirve en todos lados: como respuesta a una aclaración de un cierre, para responder las preguntas del gasto (concepto, monto), como explicación dentro de un lote de fotos y como inicio de gasto: una nota que empieza con «gasto» o «arroba gasto» se toma como `@gasto`. Si Whisper no entiende (silencio, ruido, poca seguridad) el bot le pide al autor que la repita o la escriba; si falla tres veces se avisa en el grupo de operaciones. Corre en CPU: una nota de 10 s tarda unos segundos con «small».
- **Reportes que no se pudieron registrar:** quedan en la tabla `registro_errores` (dentro de `telegram/mensajes.db`) con su número de intentos. Un admin los ve en **Revisión → Tabla: Error tablero** (se actualiza cada 10 s), con **Reenviar** por reporte o **Reenviar todo**: reinicia el contador y la lectura lo intenta en su siguiente vuelta (unos 20 s). Al registrarse sale de la lista.
- Mensajes de chats que no son de cierres (gastos, por ahora) se marcan como atendidos sin leerlos: los gastos son una etapa posterior.

## Respaldos y Excel

- Al arrancar y cada `RESPALDO_HORAS` (24) horas se guardan en `respaldos/` (dentro de tu carpeta de datos) una copia consistente `kpis-FECHA.db`
  y un Excel `kpis-FECHA.xlsx`; se conservan los últimos `RESPALDOS_CONSERVAR` (14) de cada uno.
- El Excel es **una hoja por tabla, tal cual están en la base** (mismos nombres de tabla y de columna, valores sin convertir, `total` incluido; las columnas DATE salen como fechas).
  Es dinámico: si más adelante agregas o renombras columnas o tablas, el respaldo las sigue sin tocar el código.
- El Excel lleva **todas las tablas**, incluidas las nuevas: `gastos_recurrentes`, `pagos_automaticos`, `ajustes` y, en `usuarios`, turno, nombre de Telegram, nómina, día de pago y bono.
- El botón del tablero descarga el Excel **sin la hoja de usuarios** (no entregan contraseñas al navegador). Los del disco sí la llevan: guarda esa carpeta como lo que es, información sensible.
- Para volver a un respaldo: detén el contenedor, borra `kpis.db`, `kpis.db-wal` y `kpis.db-shm`, copia el `.db` del respaldo como `kpis.db` y arranca.

## Pasar del Excel a la base (primera vez)

1. En la carpeta de datos (`DB_KPIS`) deja tu `Data_Base.xlsx` (el original no se modifica nunca).
2. La carpeta debe poder **escribirse** por el usuario del contenedor. Por SSH: `chown -R 1007:1007 /ruta/DB_KPIS` (o ajusta `PUID`/`PGID`).
3. En `.env`: `DATOS_RUTA_HOST` (antes `EXCEL_RUTA_HOST`) y el resto como en `.env.example`. Las claves de la API y de la sesión se crean solas la primera vez (ver «Variables de entorno»).
4. Publica la imagen (ver abajo) y arranca: `docker compose pull && docker compose up -d`.
5. Con la base vacía, el contenedor la llena solo desde el Excel y deja el informe en `docker compose logs tablero`: cierres, gastos y metas importados,
   cierres que sumaban 0 (se omiten) y las filas cuyo Total no cuadraba. **Los usuarios conservan su contraseña**; Ricardo queda `admin` y los demás `user`.
6. Entra y compara el tablero contra el que ya tenías. Con tus datos actuales, la comparación contra el lector del Excel dio lo mismo salvo tres diferencias esperadas:
   - Las Consultas (\$70 del 2026-01-24, turno M) ahora cuentan como **membresías** (antes eran "Otros ingresos").
   - Un cierre (2026-04-13 V) traía un Total de \$129 más que Efectivo + Electrónico; ahora el total se calcula y esa diferencia desaparece.
   - Ya no existen filas sueltas de excedente: el excedente va dentro de cada cierre.
   Además, Columna1, Columna2 y la hoja EDO FINANCIERO no se importan (los KPIs hacen esos cálculos).

**Dos formatos de Excel.** El arranque (y `importar.py`) detecta solo cuál es por los nombres de las hojas:
- **Formato respaldo** (el que genera el respaldo diario: una hoja por tabla con los mismos nombres de columna): se carga todo tal cual, con sus id, revisado, estado y los datos de nómina de los usuarios. Una hoja o columna que falte (respaldo de una versión anterior) toma su valor por omisión; una que sobre se ignora y queda en el informe. Es todo o nada: si una fila no cumple las reglas, no se carga nada y el error dice hoja y fila.
- **Formato anterior** (hojas «Detalle Ingresos», «Detalle Egresos», «Metas» y «Usuarios»): la conversión descrita arriba.
Así, un respaldo `kpis-FECHA.xlsx` sirve para arrancar una base nueva.

Para volver a cargar desde el Excel (borra lo que haya en la base, previo respaldo): `docker exec -it tablero-gimnasio python importar.py /datos/Data_Base.xlsx /datos/kpis.db --reemplazar`.

## Despliegue: GitHub → imagen → servidor

El flujo es el de siempre: subes el código a GitHub, GitHub Actions compila la imagen y la publica en ghcr.io, y el servidor solo la descarga con `docker compose`.

1. Sube estos archivos a tu repositorio (`git add . && git commit && git push`). El `.gitignore` excluye `.env`, los Excel y las bases `.db`: ni tus claves ni tus datos se suben.
2. Espera a que termine la acción **Publicar imagen** (pestaña Actions).
3. En el servidor, en la carpeta de Compose, deja `docker-compose.yml` y tu `.env` (a partir de `.env.example`) y ejecuta `docker compose pull && docker compose up -d`.
4. Abre `http://IP-DEL-SERVIDOR:8080`.
5. Versiones fijas: `git tag v2.0.0 && git push origin v2.0.0` y usa `IMAGEN=ghcr.io/tu-usuario/gimnasio-tablero:2.0.0` para poder regresar a una anterior.

Probar en tu computadora sin GitHub: `docker compose -f docker-compose.yml -f docker-compose.local.yml up --build`.

## Variables de entorno y valores por omisión

La lista completa, con el valor por omisión de cada variable, cuáles se pueden omitir y su significado en cada servicio, está en **`VARIABLES.md`**. El resumen:

- **Casi todo tiene valor por omisión dentro de la imagen**, así que el compose solo declara lo que no puede adivinar: imagen, carpeta de datos, puerto, y los secretos propios de cada ambiente (token del bot, token de Claude, `TG_CHATS`). Una variable vacía (`X: ${X:-}`) es lo mismo que una que no existe.
- **`SERVICIO` decide qué corre cada contenedor** (`tablero`, `telegram` o `ia`), tanto el proceso (`command`) como el chequeo de salud. La imagen normal arranca `tablero` y la `-ia` arranca `ia`; el receptor usa la imagen normal con `SERVICIO: telegram`. Un `command:` o `healthcheck:` escrito en el compose manda sobre el de la imagen; `healthcheck: {disable: true}` lo apaga y declarar solo un campo (`start_period: 300s`) cambia ese y deja los demás.
- **Claves que se crean solas** (`SESSION_SECRET`, `API_TOKEN_ESCRITURA`, `API_TOKEN_LECTURA`): si no las defines, el tablero crea una de 32 bytes aleatorios la primera vez y la guarda en `<datos>/secretos/` (solo legible por el usuario del contenedor). Las de la API se muestran en el log solo esa vez; la de sesión no se muestra. El lector con Claude lee la de escritura de ese mismo archivo. Una clave definida en el compose manda sobre el archivo.
- **Sesión deslizante** (`SESSION_MINUTOS`, 30 por omisión): la sesión se renueva con cada acción de la persona y se cierra tras ese tiempo de inactividad. Las actualizaciones automáticas de la pantalla no cuentan como actividad. `SESSION_HORAS` ya no existe.
- **`COOKIE_SECURE` vale `true` por omisión**: la sesión solo funciona por HTTPS (o desde `localhost`). Mientras entres por `http://IP:puerto` define `COOKIE_SECURE: "false"` en el compose del tablero.

## Seguridad

- Los datos solo se entregan a quien tiene sesión; el usuario se vuelve a comprobar contra la base en cada consulta. Las funciones de administración se validan en el servidor, no solo se esconden en la pantalla.
- Sesión en cookie firmada, `HttpOnly` y `SameSite=Strict`; las operaciones que envían datos exigen contenido JSON. Cinco intentos fallidos de login desde una dirección la bloquean un minuto.
- La API usa claves distintas a las contraseñas y se bloquea tras claves incorrectas. No expongas el puerto a Internet: úsalo en tu red o por Tailscale. Si abres el tablero fuera, ponle delante un proxy con HTTPS (con `COOKIE_SECURE` en `true`, que ya es el valor por omisión).
- El hash SHA-256 sin sal de una contraseña corta se puede adivinar si alguien obtiene la base. Usa contraseñas largas y distintas.
- Cada alta, cambio y eliminación hecha en pantalla o por API queda en la tabla `historial` con usuario, hora y lo que había antes.

## Mantenimiento

- Mensajes: `docker compose logs -f tablero` (o, como administrador, el engrane > Salud del sistema > Registros). Salud: `http://IP:8080/salud`. Actualizar: `docker compose pull && docker compose up -d`.
- La base usa el modo WAL: junto a `kpis.db` verás `kpis.db-wal` y `kpis.db-shm`. Son normales; no los borres con el contenedor encendido.
- Pruebas: `cd app && python -m unittest test_v2 -v` (reglas, API, usuarios, exportación, concurrencia, equivalencia con el lector del Excel) y, con el servidor encendido, `node test_e2e.js` (navegador real).

## Límites conocidos

- Un administrador no cambia su propia contraseña (lo hace otro admin).
- No hay pantalla para borrar metas ni usuarios (a propósito).
- El tablero no distingue revisado de no revisado en los indicadores.
- Los cierres con más de un personal en el Excel viejo se importaron con el personal que más filas tenía.

## Estructura

```
docker-compose.yml           el que se usa en el servidor (descarga la imagen)
docker-compose.local.yml     solo para compilar y probar en tu computadora
.env.example
.github/workflows/publicar-imagen.yml
pruebas_api/                 colección de Postman y simulador de un día de carga
test_e2e.js                  prueba con navegador real
app/
  servidor.py     servidor HTTP: tablero, sesiones por perfil, pantallas admin, API, respaldos
  bd.py           esquema SQLite, conexión, respaldo
  datos.py        reglas: validación, advertencias, edición/bloqueo, usuarios, metas, alta por API
  kpis.py         lee de la base lo que usa el tablero
  importar.py     carga inicial desde el Excel
  exportar.py     respaldo en Excel genérico (una hoja por tabla)
  lector_excel.py solo lo usa importar.py
  generar_hash.py ayuda para crear un SHA-256 de contraseña (ya no hace falta para uso normal)
  web/            el tablero (HTML, CSS, JS y d3), admin.js (Revisión, Usuarios, Metas) y sistema.js (engrane)
  logs.py         registros en /datos/logs (con claves tapadas) y marcas de arranque
  salud_sistema.py lecturas de salud para el engrane (solo lectura)
  acerca.py       datos de «Acerca de»; aquí se estampa PAQUETE_FECHA en cada paquete
  acerca_arquitectura.svg  diagrama de arquitectura
  dns_inicial.py  paso de un solo uso (SERVICIO=dns): crea <datos>/resolv.conf si falta
  lector_tg/      receptor de Telegram, reportes, turnos, fechas e importador de WhatsApp
  lector_ia/      lectura con Claude: contrato, ejecutor, conciliación y simulación
  test_v2.py      pruebas del tablero (test_tg.py: Telegram; test_ia.py: lectura; test_sistema.py: engrane; test_dns.py: DNS inicial)
```

## Cambiar el ícono de la pestaña
El ícono sale de tres archivos en `app/web/`: `favicon.svg` (el principal), `favicon-32.png` y `apple-touch-icon.png` (180×180 px). Reemplázalos conservando el nombre, haz commit y espera la imagen nueva.
Si el navegador no lo cambia, recarga con Ctrl+F5.
