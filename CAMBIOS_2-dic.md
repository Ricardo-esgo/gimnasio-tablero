# Versión 2-dic: qué trae y cómo instalarla

## Qué cambió
**Pantallas (producción = tema oscuro, QA = tema claro con «Versión : <sha>»)**
- Menú: Meta del mes (pantalla de entrada para todos), Indicadores, Datos (Metas / Usuarios / Nómina / Gastos recurrentes) y Revisión.
- Perfiles: `admin` todo; `user` Meta del mes + Indicadores; `invitado` solo Meta del mes (el servidor tampoco le entrega más datos).
- Metas: formulario por mes, meta estándar y eliminación de metas de un mes.

**Servidor**
- Usuarios con turno, nombre de Telegram, nómina semanal, día de pago y bono.
- Gastos recurrentes (diario, semanal, quincenal, mensual, bimensual, trimestral, anual).
- Proceso diario de pagos (6:00): nómina, bono «Meta del mes» y gastos recurrentes, sin revisar y en verde; sin duplicados ni retroactivos; reintenta 7 días y avisa a operaciones al 3.er intento fallido. Corre igual en QA y producción; `PAGOS_AUTOMATICOS=false` lo apagaría (no se define: por omisión está encendido).
- Recordatorios del cierre (15:30/16:00 y 23:00/23:30): `RECORDATORIOS_AUTOMATICOS` (por omisión `true`, sin cambios); en `false` el bot no manda ninguno. No se define, existe por si algún día se quieren apagar.
- Excel de respaldo con todas las tablas nuevas; el arranque con base vacía lee ese mismo formato (y sigue leyendo el anterior).

**Telegram más rápido**
- Solo el cierre espera 1 minuto (desde que llegó su última imagen). Gastos, texto, voz y fotos de gasto se atienden al instante; cada imagen se clasifica al llegar (cierre / gasto / otra).

## Qué debes hacer
1. Sube el contenido a GitHub. **Estos archivos empiezan con punto o están en carpetas con punto y la web no los sube: hay que ponerlos a mano:** `.github/workflows/publicar-imagen.yml` (nuevo: pasa la versión a la imagen) y `.env.example` (ya no lleva `TG_TURNOS_PERSONAL`).
2. Espera a que GitHub publique las dos imágenes y haz `docker compose pull && docker compose up -d`.
3. **QA**: en el servicio `tablero` pon solo `AMBIENTE: "qa"` (ver `docker-compose.qa.yml` de la entrega). Producción no necesita nada. El proceso de pagos queda encendido también en QA.
4. Quita `TG_TURNOS_PERSONAL` de tus compose; el turno de cada persona se captura en Datos > Nómina (usuario, nombre de Telegram y turno).
5. Captura en Datos > Nómina la nómina, el día de pago y el bono de cada persona **antes** de que corra el proceso diario en producción.
6. La base existente se actualiza sola al arrancar (nuevas columnas y tablas).

## Pruebas hechas aquí
Unitarias: tablero/API 100 %, config 21, pagos 19, Telegram 69, IA 227, monitor 12. Navegador real (90 comprobaciones): administrador, usuario, invitado, QA/producción, nómina, gastos recurrentes, Metas, Revisión y celular (sin desplazamiento horizontal).

## Lo que no se pudo probar aquí (se mide en el NAS)
- Latencia real de Whisper y de Claude (aquí se simulan).
- Que el `healthcheck` se herede de la imagen sin `command:`/`healthcheck:` en el compose (`docker inspect`).
- La compilación arm64 de `Dockerfile.ia` (en x86 no aplica).
- Límites: la detección de tema en texto libre sin `@gasto` es por patrones; una foto con `@gasto` en el chat de cierres sigue redirigiéndose a operaciones.
