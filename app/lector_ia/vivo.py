"""Ciclo en vivo de la lectura: toma los reportes que llegaron por Telegram, los lee con Claude, hace las cuentas y los registra en el tablero.

  reporte listo (unos segundos sin mensajes nuevos y fotos descargadas) -> lectura -> cierre(s) -> API  (o archivo `sombra.jsonl`)
  Un reporte agrupa los mensajes que llegan con menos de TG_VENTANA_MIN (1 min) entre uno y otro, pero ya no se espera ese tiempo para leerlo:
  se atiende en cuanto pasan IA_ESPERA_SEG (20 s) sin mensajes nuevos. Si después llega algo más del mismo reporte se atiende solo lo nuevo.

Modos (IA_MODO): «sombra» calcula y guarda lo que registraría en DB_DIR/lector_ia/sombra.jsonl sin tocar el tablero;
«real» (por omisión) lo manda a la API. Los errores se avisan en el chat de operaciones por la cola de salida del receptor (este programa no tiene el token del bot).
"""
import copy
import datetime
import json
import os
import sqlite3
import sys
import time

import config as CF
import secretos as SE
from lector_tg import almacen as AL
from lector_tg import grupos as GR

from . import aclarar as AC
from . import gastos as GA
from . import proceso as PR
from . import recordatorios as RE
from . import voz as VZ
from .api_kpis import ApiKpis, ErrorRed

REINTENTOS = (60, 300, 900)            # segundos de espera tras el 1.º, 2.º y 3.º intento fallido de leer un reporte
DIAS_BOLSA = 4                         # cuánto se guardan los avisos de pago esperando su cierre
DIAS_REVISAR = 3                       # cuánto hacia atrás se buscan reportes sin procesar


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


class Vivo:
    def __init__(self, almacen, chats, reglas, ejecutor, cache, modo="sombra", api=None, carpeta_sombra=None,
                 margen_seg=10, alias_alertas="operaciones", reloj=AL.ahora_utc, recordar=True, rng=None, aclarar=False, gastos=False,
                 espera_seg=None, botones=True, gasto_rapidos=None, voz=None):
        self.al, self.chats, self.reglas, self.ejecutor, self.cache = almacen, chats, reglas, ejecutor, cache
        self.espera_seg = espera_seg                                  # None = la ventana del reporte + margen (comportamiento anterior)
        self.botones, self.gasto_rapidos = botones, gasto_rapidos     # botones de Telegram en las preguntas de gastos; opciones rápidas de «@gasto»
        self.modo, self.api, self.margen, self.alias_alertas, self.reloj = modo, api, margen_seg, alias_alertas, reloj
        alias_cierres = next((c["alias"] for c in chats.values() if "cierre" in c["tipos"]), None)
        self.recordatorios = RE.Recordatorios(almacen, reglas.zona, alias_cierres, reglas.personal, rng) if recordar and alias_cierres else None
        self.aclaraciones = AC.Aclaraciones(almacen, chats, reglas.zona, reloj) if aclarar else None
        self.gastos = GA.Gastos(self) if gastos else None
        self.voz = VZ.Voz(self, voz) if voz is not None else None
        if self.aclaraciones:
            self.aclaraciones.voz_pendiente = self.voz_pendiente             # `voz`: algo con transcribir(ruta) -> (texto, seguridad), por ejemplo voz.Whisper
        self.sombra = os.path.join(carpeta_sombra or os.path.dirname(cache), "sombra.jsonl")
        if modo == "real" and api is None:
            raise ValueError("El modo real necesita la API del tablero (API_URL y API_TOKEN).")

    # ---------- estado que sobrevive a un reinicio
    def _estado(self, clave, defecto):
        v = self.al.estado_valor(clave)
        return json.loads(v) if v else defecto

    def _guardar(self, clave, valor):
        self.al.guardar_estado(clave, json.dumps(valor, ensure_ascii=False))

    def _bolsa(self, ahora):
        corte = (ahora - datetime.timedelta(days=DIAS_BOLSA)).date().isoformat()
        return [dict(x, fecha=datetime.date.fromisoformat(x["fecha"])) for x in self._estado("ia_bolsa", []) if x["fecha"] >= corte]

    def _guardar_bolsa(self, bolsa):
        self._guardar("ia_bolsa", [dict(x, fecha=str(x["fecha"])) for x in bolsa])

    # ---------- fechas de reloj que no sirven (pantallas de un lote fotografiadas el mismo día)
    def _sin_relojes(self, lectura):
        """Quita la fecha a las pantallas cuyo reloj ya se descartó en un lote anterior (al atender los cierres de uno en uno, cada una llega sola)."""
        malas = set(self._estado("ia_sin_reloj", []))
        for s in lectura["sistemas"] if malas else ():
            if s["foto"] in malas:
                s["fecha"] = None
        return lectura

    def _recordar_relojes(self, fotos):
        if fotos:
            self._guardar("ia_sin_reloj", sorted(set(self._estado("ia_sin_reloj", [])) | set(fotos))[-300:])

    # ---------- qué reportes están listos
    def reportes_listos(self, ahora):
        listos = []
        desde = AL.iso(ahora - datetime.timedelta(days=DIAS_REVISAR))
        for chat_id, c in self.chats.items():
            filas = self.al.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND enviado_utc>=? ORDER BY enviado_utc, message_id", (chat_id, desde)).fetchall()
            for g in GR.agrupar(filas, self.reglas.ventana_seg):
                ms = g["mensajes"]
                if all(m["procesado"] for m in ms):
                    continue
                if any(m["procesado"] for m in ms):                      # llegó algo tarde a un reporte ya atendido: se atiende solo lo nuevo
                    g = dict(g, mensajes=[m for m in ms if not m["procesado"]], id=min(m["message_id"] for m in ms if not m["procesado"]))
                    ms = g["mensajes"]
                ultimo = max(max(m["recibido_utc"], m["editado_utc"] or "") for m in ms)
                espera = self.espera_seg if self.espera_seg is not None else self.reglas.ventana_seg + self.margen
                if ultimo > AL.iso(ahora - datetime.timedelta(seconds=espera)):
                    continue                                              # todavía pueden llegar más mensajes de este reporte
                if any(m["file_id"] and not m["foto"] and not (m["foto_error"] or "").startswith(("grande", "purgada")) for m in ms):
                    continue                                              # una foto aún no se descarga
                if any(self.voz_pendiente(m) for m in ms):
                    continue                                              # una nota de voz aún no se transcribe
                listos.append((c, g))
        return listos

    def voz_pendiente(self, m):
        return bool(self.voz and self.voz.pendiente(m))

    # ---------- avisos
    def avisar(self, texto):
        self.al.encolar_salida(self.alias_alertas, texto)
        log("AVISO a operaciones: " + texto.replace("\n", " "))

    def decir(self, chat_id, texto, autor, responde_a, botones=None):
        return AC.decir(self.al, self.chats, chat_id, texto, autor, responde_a, botones)

    def _quien(self, g):
        m = g["mensajes"][0]
        return f"{m['usuario'] or '?'} ({m['enviado_local'][:16]})"

    # ---------- un reporte
    def _en_espera_por_error(self, g, ahora):
        fila = self.al.error_info(g["chat_id"], g["mensajes"][0]["message_id"])
        return bool(fila and (fila["estado"] == "error" or (fila["siguiente_utc"] and fila["siguiente_utc"] > AL.iso(ahora))))

    def atender(self, c, g, ahora):
        ms = g["mensajes"]
        if self._en_espera_por_error(g, ahora):
            return "espera"                                               # en error: solo un admin lo reenvía desde Revisión
        if self.gastos:
            libres = [m for m in ms if not self.gastos.es_pendiente(m)]       # un gasto que se está reintentando no se marca como procesado aquí
            if len(libres) != len(ms):
                if not libres:
                    return "espera"
                g = dict(g, mensajes=libres, id=g["id"] if g["id"] in {m["message_id"] for m in libres} else libres[0]["message_id"])
                ms = libres
        if "cierre" not in c["tipos"]:
            self.al.marcar_procesados(ms)                                 # los gastos y avisos de pago de otros chats llegan en una etapa posterior
            return "ignorado"
        if not any(m["adjunto"] == "photo" for m in ms):
            self.al.marcar_procesados(ms)
            return "sin_fotos"
        previa = PR.obtener_lectura(g, self.al, self.reglas.zona, self.ejecutor, self.cache)
        n_cierres = 1
        if previa[0] is not None and not previa[2]:
            self._sin_relojes(previa[0])
            partes = PR.partir(g, previa[0])                              # un lote con varios cierres: se atiende uno a la vez, el que llegó primero
            if partes:
                self._recordar_relojes([f for p in partes for f in p["sin_reloj"]])
                g, previa = partes[0]["grupo"], (partes[0]["lectura"], previa[1], None)
                ms = g["mensajes"]
                n_cierres = len(partes)
                if self._en_espera_por_error(g, ahora):
                    return "espera"
        conv = self.al.aclaracion(g["chat_id"], ms[0]["message_id"]) if self.aclaraciones else None
        if conv and conv["estado"] == "esperando":
            return "espera"                                               # el bot le preguntó algo al autor y espera su respuesta
        if n_cierres > 1:
            log(f"El lote de {self._quien(g)} trae {n_cierres} cierres; se atiende primero el de las fotos {', '.join('#' + str(m['message_id']) for m in ms if m['adjunto'] == 'photo')}.")

        bolsa = self._bolsa(ahora)
        notas, forzar = [], None
        if conv:                                                          # el autor ya contestó (o no contestó a tiempo): se vuelve a evaluar con eso
            previa, fallo = self._con_respuesta(g, conv, previa)
            if fallo:
                return self._fallo(g, ms, ahora, fallo)
            notas = self.aclaraciones.notas(conv)
            forzar = self._fecha_del_autor(conv, ahora)
        r = self._procesar(g, previa, bolsa, forzar, notas)
        if self.aclaraciones and r["tipo"] == "cierre":
            accion, r = self._decidir(g, r, conv, previa, bolsa, forzar, notas, ahora)
            if accion == "pregunta":
                return "pregunta"
        if r["tipo"] in ("error", "sin_lectura"):
            return self._fallo(g, ms, ahora, r["avisos"][0] if r["avisos"] else "error de lectura")
        if r["tipo"] == "otro":
            self.al.marcar_procesados(ms)
            return "otro"
        if r["tipo"] == "comprobantes":
            nuevos = PR.comprobantes_sueltos(g, r["lectura"], self.reglas.zona)
            self._guardar_bolsa(bolsa + nuevos)
            self.al.marcar_procesados(ms)
            log(f"Reporte de {self._quien(g)}: {len(nuevos)} aviso(s) de pago guardados para su cierre.")
            return "comprobantes"

        registros = [c2["registro"] for c2 in r["cierres"] if c2["estado_final"] != "rechazado"]
        rechazados = [c2 for c2 in r["cierres"] if c2["estado_final"] == "rechazado"]
        for c2 in rechazados:
            log(f"Reporte de {self._quien(g)}: cierre {c2['registro']['fecha']} {c2['registro']['turno']} rechazado (repetido).")
        resultado = self._registrar(g, registros)
        if resultado == "reintentar":
            return self._fallo(g, ms, ahora, "no hubo respuesta del tablero", registros=registros)
        if resultado.startswith("error:"):
            return self._fallo(g, ms, ahora, resultado[6:], definitivo=True, registros=registros)
        self._guardar_bolsa(bolsa)                                        # con las marcas de «usado»
        self._anotar_cierres(r["cierres"])
        self.al.marcar_procesados(ms)
        if conv:
            self._cerrar_conversacion(conv, r, ahora)
        self.al.error_quitar(g["chat_id"], ms[0]["message_id"])           # si estaba en la lista de errores, sale sola
        return resultado

    # ---------- aclaraciones con el autor (cierres que quedarían en rojo)
    def _procesar(self, g, previa, bolsa, forzar, notas, existentes=()):
        """procesar_reporte; con aclaraciones activas primero se ve (en una copia de la bolsa) qué cierres salen y se compara con lo ya registrado."""
        kw = dict(cache=self.cache, previa=previa, forzar_fechas=forzar, aclaraciones=notas)
        if self.aclaraciones is None:
            return PR.procesar_reporte(g, self.al, self.reglas, self.ejecutor, existentes, bolsa=bolsa, **kw)
        r0 = PR.procesar_reporte(g, self.al, self.reglas, self.ejecutor, existentes, bolsa=copy.deepcopy(bolsa), **kw)
        ex = self._existentes(r0) if r0["tipo"] == "cierre" and not existentes else existentes
        return PR.procesar_reporte(g, self.al, self.reglas, self.ejecutor, ex, bolsa=bolsa, **kw)

    def _existentes(self, r):
        """(fecha, turno, total) de lo que ya hay en el tablero (o, en modo sombra, de lo ya leído) para esas fechas, sin contar este mismo reporte."""
        propios = {c["registro"]["id_origen"] for c in r["cierres"]}
        filas = None
        if self.api is not None and hasattr(self.api, "consultar"):
            try:
                filas = []
                for mes in sorted({c["registro"]["fecha"][:7] for c in r["cierres"]}):
                    for f in self.api.consultar("ingresos", mes):
                        if f.get("id_origen") in propios:
                            continue
                        filas.append((str(f["fecha"]), f["turno"], sum(float(f.get(k) or 0) for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico"))))
            except ErrorRed:
                filas = None
        if filas is None:                                                  # sin API o sin respuesta: lo que este programa ya registró
            filas = []
            for x in self._estado("ia_cierres", []):
                p = x.split("|")
                if len(p) >= 4 and p[3] not in propios:
                    filas.append((p[0], p[1], float(p[2])))
        return filas

    def _con_respuesta(self, g, conv, previa):
        """Suma a la lectura del reporte las fotos nuevas que mandó el autor (sustituyen a las del mismo tipo). -> (previa, error|None)"""
        fotos = [dict(f) for f in self.aclaraciones.filas_reclamadas(conv) if f["adjunto"] == "photo"]
        if not fotos or previa[2]:
            return previa, None
        extra = {"id": f"{g['id']}a{max(f['message_id'] for f in fotos)}", "chat_id": g["chat_id"], "mensajes": fotos, "dueno": g["dueno"]}
        nueva, avisos, error = PR.obtener_lectura(extra, self.al, self.reglas.zona, self.ejecutor, self.cache)
        if error:
            return previa, error[1]
        if nueva is None:
            return previa, None
        return (PR.combinar_lecturas(previa[0], nueva), previa[1] + avisos, None), None

    def _fecha_del_autor(self, conv, ahora):
        d = conv["datos"]
        if not any(c in ("repetido_monto", "fecha_desconocida_repetido") for c in d["preguntados"]):
            return None
        textos = self.aclaraciones.textos_del_autor(conv)
        if (d.get("fecha_autor") or {}).get("textos") != textos:
            f = AC.fecha_del_autor(self.ejecutor, textos, ahora.astimezone(self.reglas.zona).date())
            d["fecha_autor"] = {"textos": textos, "fecha": str(f) if f else ""}
            self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], conv["estado"], conv["ronda"], d, ahora)
        f = d["fecha_autor"]["fecha"]
        return {d["cierre"]["clave"]: f} if f else None

    def _decidir(self, g, r, conv, previa, bolsa, forzar, notas, ahora):
        """-> (accion, r). accion «pregunta» si se le preguntó algo al autor (el reporte espera); None si se puede registrar r tal cual."""
        pend = AC.elegir_motivo(r["cierres"])
        if not pend:
            return None, r
        cierre, motivo = pend
        if conv is None:
            expl = (r["lectura"].get("explicacion") or "").strip()
            if motivo["codigo"] in AC.SE_EXPLICAN and expl:                # el reporte ya trae la explicación: se registra con ella
                nota = f"Explicación del autor en el reporte: «{expl[:AC.MAX_NOTA]}»"
                fresca = self._bolsa(ahora)                                # la corrida anterior ya marcó avisos como usados: se repite desde cero
                r2 = self._procesar(g, previa, fresca, forzar, notas + [nota])
                bolsa[:] = fresca
                return None, r2
        elif conv["estado"] == "vencida" or not conv["datos"].get("foto_en_ronda") or conv["ronda"] >= AC.MAX_RONDAS:
            return None, r                                                 # solo con fotos nuevas que siguen sin cuadrar se pregunta otra vez
        self.aclaraciones.preguntar(g, cierre, motivo, conv, ahora)
        log(f"Reporte de {self._quien(g)}: el cierre {cierre['fecha']} {cierre['turno']} quedaría en rojo ({motivo['codigo']}); se le preguntó al autor.")
        return "pregunta", r

    def _cerrar_conversacion(self, conv, r, ahora):
        d = conv["datos"]
        c = next((c for c in r["cierres"] if f"{c['pantalla'] or ''}|{c['libreta'] or ''}" == d["cierre"]["clave"]), None) or (r["cierres"][0] if r["cierres"] else None)
        self.aclaraciones.cerrar(conv, ahora)
        if c:
            self.aclaraciones.avisar_cierre(conv, {"turno": c["turno"], "fecha": c["fecha"]}, c["estado_final"], conv["estado"] == "vencida")

    # ---------- recordatorios del cierre que falta
    def _anotar_cierres(self, cierres):
        """Recuerda qué (fecha, turno) ya llegaron, aunque el tablero los haya rechazado por repetidos."""
        hoy = self.reloj().date()
        vistos = [x for x in self._estado("ia_cierres", []) if x.split("|")[0] >= str(hoy - datetime.timedelta(days=14))]
        vistos += [f"{c['registro']['fecha']}|{c['registro']['turno']}|{round(c['total'], 2)}|{c['registro']['id_origen']}" for c in cierres]
        self._guardar("ia_cierres", sorted(set(vistos)))

    def _cierre_recibido(self, fecha, turno):
        if (fecha, turno) in [tuple(x.split("|")[:2]) for x in self._estado("ia_cierres", [])]:
            return True
        inicio = datetime.datetime.combine(datetime.date.fromisoformat(fecha), datetime.time(0), self.reglas.zona).astimezone(datetime.timezone.utc)
        for chat_id, c in self.chats.items():                              # fotos de hoy que todavía se están leyendo o reintentando
            if "cierre" in c["tipos"] and self.al.con.execute("SELECT 1 FROM mensajes WHERE chat_id=? AND procesado=0 AND adjunto='photo' AND enviado_utc>=?",
                                                              (chat_id, AL.iso(inicio))).fetchone():
                return True
        if self.api is not None:                                           # lo capturado a mano o por la API también cuenta
            try:
                return any(f["fecha"] == fecha and f["turno"] == turno for f in self.api.consultar("ingresos", fecha[:7]))
            except ErrorRed:
                return True                                                # sin saber, mejor no regañar
        return False

    def recordar(self):
        if self.recordatorios:
            self.recordatorios.revisar(self.reloj(), self._cierre_recibido, log)

    # ---------- fallos
    def _fallo(self, g, ms, ahora, motivo, definitivo=False, registros=None):
        """Anota el fallo en la tabla de errores (la que ve el admin en Revisión): 4 intentos a 1, 5 y 15 min y después queda en error."""
        llave = (g["chat_id"], ms[0]["message_id"])
        previo = self.al.error_info(*llave)
        intentos = (previo["intentos"] if previo else 0) + 1
        registros = registros or []
        total = round(sum(r[k] for r in registros for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico")), 2) if registros else None
        datos = dict(tipo="cierre", personal=(ms[0]["usuario"] or "").split()[0] if (ms[0]["usuario"] or "").split() else "", total=total,
                     fecha=registros[0]["fecha"] if registros else GR._utc(ms[0]["enviado_utc"]).astimezone(self.reglas.zona).date().isoformat(),
                     detalle=json.dumps([{"fecha": r["fecha"], "turno": r["turno"], "total": round(sum(r[k] for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico")), 2)}
                                         for r in registros], ensure_ascii=False))
        if definitivo or intentos > len(REINTENTOS):
            self.al.marcar_error(g["chat_id"], ms[0]["message_id"], motivo)
            self.al.error_anotar(*llave, estado="error", intentos=intentos, motivo=motivo, ahora=ahora, **datos)
            self.avisar(f"No pude registrar el reporte de {self._quien(g)} (mensaje #{ms[0]['message_id']}): {motivo}. "
                        "Las fotos se conservan; un administrador puede reenviarlo desde Revisión (opción «error tablero»).")
            return "error"
        espera = REINTENTOS[intentos - 1]
        self.al.error_anotar(*llave, estado="reintentando", intentos=intentos, motivo=motivo, ahora=ahora,
                             siguiente=AL.iso(ahora + datetime.timedelta(seconds=espera)), **datos)
        log(f"Reporte de {self._quien(g)}: {motivo}; reintento en {espera} s (intento {intentos}).")
        return "reintento"

    def _aplicar_reenvios(self, ahora):
        """Un admin pulsó «Reenviar» en Revisión: contador en cero y se vuelve a intentar en esta vuelta."""
        for f in self.al.errores_por_reenviar():
            self.al.error_reiniciar(f["chat_id"], f["message_id"], ahora)
            if f["tipo"] == "gasto" and self.gastos:
                self.gastos.reiniciar(f["chat_id"], f["message_id"], ahora)
            log(f"Reenvío pedido desde Revisión para el reporte #{f['message_id']}: contador de intentos en cero.")

    def _registrar(self, g, registros):
        if not registros:
            return "sin_cierres"
        if self.modo == "sombra":
            os.makedirs(os.path.dirname(self.sombra), exist_ok=True)
            with open(self.sombra, "a", encoding="utf-8") as f:
                f.write(json.dumps({"hora": AL.iso(self.reloj()), "reporte": g["id"], "registros": registros}, ensure_ascii=False) + "\n")
            log(f"SOMBRA: {len(registros)} cierre(s) de {self._quien(g)}: " + ", ".join(f"{r['fecha']} {r['turno']} {r['estado']}" for r in registros))
            return "sombra"
        return self._registrar_cuerpo(g, [{k: v for k, v in r.items() if k != "tabla"} for r in registros])

    def _registrar_cuerpo(self, g, cuerpo):
        try:
            codigo, resp = self.api.agregar("ingresos", cuerpo)
        except ErrorRed as e:
            log(f"AVISO: el tablero no respondió ({e})")
            return "reintentar"
        if codigo == 200:
            log(f"Registrado: {resp.get('resumen')} ({self._quien(g)})")
            return "registrado"
        if codigo == 409:
            if len(cuerpo) > 1:                                           # el lote entra completo o no entra: se prueba uno por uno
                return self._uno_por_uno(g, cuerpo)
            log(f"El tablero no registró el cierre ({self._quien(g)}), ya existe o requiere revisión: {resp.get('error')}")
            return "repetido"
        if codigo >= 500 or codigo == 429:
            return "reintentar"
        return f"error:el tablero respondió {codigo}: {resp.get('error') or resp}"

    def _uno_por_uno(self, g, cuerpo):
        resultados = []
        for r in cuerpo:
            res = self._registrar_cuerpo(g, [r])
            if res == "reintentar":
                return "reintentar"
            resultados.append(res)
        return next((x for x in resultados if x.startswith("error:")), "registrado" if "registrado" in resultados else "repetido")

    # ---------- una vuelta
    def ciclo(self):
        ahora = self.reloj()
        self.al.latido_lectura(ahora)
        hechos = 0
        self._aplicar_reenvios(ahora)
        if self.voz:
            try:
                self.voz.ciclo(ahora)
            except Exception as e:
                log(f"ERROR en la transcripción de voz: {type(e).__name__}: {e}")
        if self.aclaraciones:
            try:
                self.aclaraciones.avanzar(ahora, log)
            except Exception as e:
                log(f"ERROR en las aclaraciones: {type(e).__name__}: {e}")
        if self.gastos:
            try:
                self.gastos.ciclo(ahora)
            except Exception as e:
                log(f"ERROR en los gastos: {type(e).__name__}: {e}")
        for c, g in self.reportes_listos(ahora):
            try:
                self.atender(c, g, ahora)
                hechos += 1
            except Exception as e:                                         # un reporte con problemas no detiene a los demás
                log(f"ERROR inesperado con el reporte de {self._quien(g)}: {type(e).__name__}: {e}")
                self.avisar(f"Error inesperado al leer el reporte de {self._quien(g)}: {type(e).__name__}: {e}")
                self.al.marcar_procesados(g["mensajes"])
        try:
            self.recordar()
        except Exception as e:
            log(f"ERROR en los recordatorios: {type(e).__name__}: {e}")
        return hechos


def salud(entorno=os.environ, maximo=900, ahora=None):
    """True si la lectura dio señales de vida (el latido de cada vuelta) en los últimos `maximo` segundos (15 min: una lectura larga con
    Claude puede tardar varios minutos). Es lo que revisa el healthcheck de Docker (`python -m lector_ia --salud`) y el aviso al monitor."""
    ruta = os.path.join(CF.texto("DB_DIR", "/datos", entorno), "telegram", "mensajes.db")
    try:
        con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=5)
        try:
            r = con.execute("SELECT valor FROM estado WHERE clave='lectura_viva'").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return False
    return bool(r) and r[0] >= AL.iso((ahora or AL.ahora_utc()) - datetime.timedelta(seconds=maximo))


def correr(entorno=os.environ, parar=lambda: False):
    from lector_tg import receptor
    import monitor
    from .ejecutor import ClaudeCLI
    db_dir = CF.texto("DB_DIR", "/datos", entorno)
    carpeta = os.path.join(db_dir, "telegram")
    al = AL.Almacen(carpeta, entorno.get("TG_FOTOS_DIR") or None)
    reglas = receptor.reglas_desde_entorno(entorno)
    chats = receptor.leer_chats(entorno.get("TG_CHATS", ""))
    modo = CF.texto("IA_MODO", "real", entorno).lower()
    if modo not in ("sombra", "real"):
        raise SystemExit("IA_MODO debe ser «sombra» o «real».")
    api = None
    if modo == "real":
        # la clave de escritura: la del compose (API_TOKEN o API_TOKEN_ESCRITURA) o, si no hay, la que el tablero guardó en DB_DIR/secretos
        token = CF.texto("API_TOKEN", "", entorno) or CF.texto("API_TOKEN_ESCRITURA", "", entorno) or SE.esperar(db_dir, "API_TOKEN_ESCRITURA", log=log)
        if not token:
            raise SystemExit("IA_MODO=real necesita la clave de escritura del tablero: defínela en API_TOKEN (o API_TOKEN_ESCRITURA), o arranca primero el tablero "
                             f"para que la cree en {SE.ruta(db_dir, 'API_TOKEN_ESCRITURA')}.")
        api = ApiKpis(CF.texto("API_URL", "http://tablero:8080", entorno), token)
    if os.environ.get("HOME"):
        os.makedirs(os.environ["HOME"], exist_ok=True)
    cache = os.path.join(db_dir, "lector_ia", "lecturas")
    ejecutor = ClaudeCLI(CF.texto("IA_EJECUTABLE", "claude", entorno), entorno.get("IA_MODELO") or None)
    recordar = (entorno.get("IA_RECORDATORIOS") or "si").strip().lower() not in ("no", "0", "false", "apagado")
    aclarar = (entorno.get("IA_ACLARACIONES") or "si").strip().lower() not in ("no", "0", "false", "apagado")
    gastos = (entorno.get("IA_GASTOS") or "si").strip().lower() not in ("no", "0", "false", "apagado")
    botones = (entorno.get("IA_BOTONES") or "si").strip().lower() not in ("no", "0", "false", "apagado")
    rapidos = [x.strip() for x in (entorno.get("GASTO_RAPIDOS") or "").split(";") if x.strip()] or None
    espera = float(entorno.get("IA_ESPERA_SEG") or 20)
    motor_voz = None
    if (entorno.get("IA_VOZ") or "si").strip().lower() not in ("no", "0", "false", "apagado"):
        if VZ.Whisper.instalado():
            motor_voz = VZ.Whisper(entorno.get("IA_VOZ_MODELO") or "small", os.path.join(db_dir, "lector_ia", "whisper"), entorno.get("IA_VOZ_IDIOMA") or "es")
            motor_voz.precalentar(log)
        else:
            log("AVISO: Whisper no está instalado en esta imagen; las notas de voz no se transcriben (se ignoran).")
    vivo = Vivo(al, chats, reglas, ejecutor, cache, modo, api, alias_alertas=entorno.get("TG_ALERTAS_ALIAS") or "operaciones", recordar=recordar, aclarar=aclarar, gastos=gastos,
                espera_seg=espera, botones=botones, gasto_rapidos=rapidos, voz=motor_voz)
    intervalo = float(entorno.get("IA_INTERVALO_SEG") or 5)
    monitor.iniciar(entorno, lambda: salud(entorno), log, parar=parar)
    log(f"Lectura en vivo: modo {modo.upper()}" + (" (no se toca el tablero; lo que registraría queda en lector_ia/sombra.jsonl)" if modo == "sombra" else f" -> {api.url}")
        + f". Chats: {', '.join(c['alias'] for c in chats.values()) or 'ninguno'}. Recordatorios del cierre que falta: {'sí' if recordar else 'no'}. Preguntas al autor cuando un cierre quedaría en rojo: {'sí' if aclarar else 'no'}. Gastos con el bot: {'sí' if gastos else 'no'}. Un reporte se lee cuando pasan {espera:g} s sin mensajes nuevos (los mensajes se agrupan si llegan con menos de {reglas.ventana_seg / 60:g} min entre sí). Botones en las preguntas de gastos: {'sí' if botones else 'no'}. Notas de voz: {'sí (' + motor_voz.modelo + ')' if motor_voz else 'no'}.")
    while not parar():
        try:
            vivo.ciclo()
        except Exception as e:
            log(f"ERROR en el ciclo de lectura: {type(e).__name__}: {e}")
        time.sleep(intervalo)


if __name__ == "__main__":
    correr()
