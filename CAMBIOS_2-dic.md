# Versión 2-dic: qué trae y cómo instalarla

## Qué cambió
**Pantallas (producción = tema oscuro, QA = tema claro con «Versión : <sha>»)**
- Menú: Meta del mes (pantalla de entrada para todos), Indicadores, Datos (Metas / Usuarios / Nómina / Gastos recurrentes) y Revisión.
- Perfiles: `admin` todo; `user` Meta del mes + Indicadores; `invitado` solo Meta del mes (el servidor tampoco le entrega más datos).
- Metas: formulario por mes, meta estándar y eliminación de metas de un mes.

**Engrane «Sistema» (solo administrador, último ícono del menú)**
- *Salud del sistema* (por omisión): estado general, servicios (tablero, receptor, lectura), registros por revisar, Telegram y lectura, pagos automáticos, respaldos, disco, base de datos, configuración activa (sin claves) y visor de registros con filtros. Se actualiza solo cada 20 s. Solo lectura.
- *Acerca de*: horas en línea, fecha de publicación, versión (sha), fecha y hora del paquete, descripción y diagrama de la arquitectura con Telegram y Claude, leyenda «Ricardo españa powered by Claude pro» y botón «Manual de usuario» (abre `manual.pdf` de la carpeta de datos; desactivado si no existe).
- Los tres servicios escriben registros en `/datos/logs/` (claves tapadas, 14 días). Variables nuevas, todas opcionales: `LOGS_ARCHIVO`, `LOG_DIAS`, `LOG_MAX_MB`; `FECHA_IMAGEN` la pone el workflow.

**DNS de los contenedores (`resolv.conf`) automático**
- El `docker-compose.yml` del repo trae el paso de un solo uso `dns-inicial`: crea `<datos>/resolv.conf` (con `127.0.0.11`, `1.1.1.1` y `8.8.8.8`) **solo si no existe**, y el receptor y la lectura lo montan como `/etc/resolv.conf`. Si ya tienes el tuyo, no lo toca. Si en su lugar había una carpeta vacía con ese nombre (la que crea Docker cuando el archivo falta), la cambia por el archivo. Para otra red se edita el archivo (README, «DNS de los contenedores»).

**Servidor**
- Usuarios con turno, nombre de Telegram, nómina semanal, día de pago y bono.
- Gastos recurrentes (diario, semanal, quincenal, mensual, bimensual, trimestral, anual).
- Proceso diario de pagos (6:00): nómina, bono «Meta del mes» y gastos recurrentes, sin revisar y en verde; sin duplicados ni retroactivos; reintenta 7 días y avisa a operaciones al 3.er intento fallido. Corre igual en QA y producción; `PAGOS_AUTOMATICOS=false` lo apagaría (no se define: por omisión está encendido).
- Recordatorios del cierre (15:30/16:00 y 23:00/23:30): `RECORDATORIOS_AUTOMATICOS` (por omisión `true`, sin cambios); en `false` el bot no manda ninguno. No se define, existe por si algún día se quieren apagar.
- Excel de respaldo con todas las tablas nuevas; el arranque con base vacía lee ese mismo formato (y sigue leyendo el anterior).

**Telegram más rápido**
- Solo el cierre espera 1 minuto (desde que llegó su última imagen). Gastos, texto, voz y fotos de gasto se atienden al instante; cada imagen se clasifica al llegar (cierre / gasto / otra).

## Qué debes hacer
0. Para que funcione el botón «Manual de usuario», pon tu archivo `manual.pdf` en la carpeta de datos (la que montas en `/datos`). Es opcional.
1. Sube el contenido a GitHub. **Estos archivos empiezan con punto o están en carpetas con punto y la web no los sube: hay que ponerlos a mano:** `.github/workflows/publicar-imagen.yml` (cambió: ahora pasa a la imagen la versión y la fecha de publicación; sin él, «Acerca de» muestra la fecha de publicación vacía) y `.env.example` (ya no lleva `TG_TURNOS_PERSONAL`).
2. Espera a que GitHub publique las dos imágenes y haz `docker compose pull && docker compose up -d`.
   - Si usas el `docker-compose.yml` del repo, el `resolv.conf` se crea solo en una instalación nueva. Tus compose propios (con rutas absolutas) siguen funcionando igual; para adoptar el paso nuevo copia de este compose el servicio `dns-inicial` y los `depends_on` del receptor y la lectura. Con tu archivo actual, comprueba que la lectura resuelve al tablero: `docker exec lector-ia python -c "import socket; print(socket.gethostbyname('tablero'))"` (si falla, pon `nameserver 127.0.0.11` como primera línea de tu `resolv.conf`).
3. **QA**: en el servicio `tablero` pon solo `AMBIENTE: "qa"` (ver `docker-compose.qa.yml` de la entrega). Producción no necesita nada. El proceso de pagos queda encendido también en QA.
4. Quita `TG_TURNOS_PERSONAL` de tus compose; el turno de cada persona se captura en Datos > Nómina (usuario, nombre de Telegram y turno).
5. Captura en Datos > Nómina la nómina, el día de pago y el bono de cada persona **antes** de que corra el proceso diario en producción.
6. La base existente se actualiza sola al arrancar (nuevas columnas y tablas).

## Pruebas hechas aquí
Unitarias (sobre el zip desempacado): tablero/API 55, config 23, pagos 19, Telegram 69, IA 229, monitor 12, engrane/registros/Acerca de 30 y DNS inicial 9; todas pasan. Navegador real (97 comprobaciones): administrador, usuario, invitado, QA/producción, nómina, gastos recurrentes, Metas, Revisión, engrane (Salud del sistema y Acerca de) y celular (sin desplazamiento horizontal).

## Lo que no se pudo probar aquí (se mide en el NAS)
- Latencia real de Whisper y de Claude (aquí se simulan).
- Los latidos reales de los tres contenedores en el engrane y la fecha de publicación real (`FECHA_IMAGEN`, que solo existe cuando GitHub compila la imagen).
- Que el `healthcheck` se herede de la imagen sin `command:`/`healthcheck:` en el compose (`docker inspect`).
- El paso `dns-inicial` con Docker real: aquí se validó el compose (`docker compose config`, los cuatro perfiles) y el módulo con pruebas, pero no hay servidor Docker.
- La compilación arm64 de `Dockerfile.ia` (en x86 no aplica).
- Límites: la detección de tema en texto libre sin `@gasto` es por patrones; una foto con `@gasto` en el chat de cierres sigue redirigiéndose a operaciones.
