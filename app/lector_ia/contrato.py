"""Contrato entre Claude y el código: qué debe entregar al leer las fotos de UN reporte, cómo se valida y el prompt.

Claude solo TRANSCRIBE lo que ve (cada línea de la libreta, cada cifra de la pantalla). No suma, no concilia, no decide fechas ni estados:
eso lo hace el código fijo (conciliar.py, lector_tg/fechas.py)."""
import json
import re

MAX_DUDAS = 5
MAX_DUDA_CARACTERES = 240
CATEGORIAS = ("membresia", "producto")
TIPOS_FOTO = ("libreta", "sistema", "comprobante", "gasto", "otra")

PROMPT = """Eres el lector de cierres de caja de un gimnasio. Recibes las fotos y los mensajes de UN reporte que mandó una persona por Telegram.
Tu único trabajo es TRANSCRIBIR lo que se ve. No sumes por tu cuenta, no corrijas cifras, no adivines: si algo no se lee, usa null y anótalo en "dudas".
Lo que entregas es dinero real: una duda explicada vale más que una cifra inventada.

Mira CADA foto por separado y a resolución completa. Las fotos pueden venir DUPLICADAS (la misma imagen enviada dos veces, una comprimida y
otra grande): léela una vez y marca la otra con "duplicada_de" (nombre de la primera).

Tipos de foto:
- libreta: hoja de cuaderno escrita a mano. Arriba el fondo de caja (casi siempre 600; no es ingreso). Una línea por venta: una línea con monto
  positivo ($110 Nombre) es una MEMBRESÍA ("membresia"); una línea con signo menos o de un producto (-$15 Generade, -$25 Volt, agua, barra,
  creatina, pre-entreno) es un PRODUCTO ("producto"). Una marca junto a la línea (transferencia, transf., tarjeta, terminal) significa que ese
  pago NO fue en efectivo: pon "electronico": true y copia la marca en "marca". Abajo la persona escribe tres cifras (productos, membresías y
  ventas/total): cópialas tal cual en "escrito" aunque no coincidan con la suma de las líneas. Pueden anotar adeudos (debe Elizabeth: NO es
  ingreso) y gastos pequeños del fondo (600 − 15 agua): ponlos en "gastos_fondo" (monto positivo).
- sistema: pantalla del punto de venta en la computadora. Copia: no. de ventas, cada renglón de subtotal, Total, Pago Transfer, Pago Efectivo,
  Pago Tarjetas, Morralla (efectivo que declara haber en caja) y Fondo Caja. La fecha puede verse en el reloj de Windows (abajo a la derecha).
- comprobante: captura de una transferencia SPEI o voucher de terminal (Mercado Pago, etc.): tipo, monto (con sus centavos), fecha, concepto.
- gasto: ticket, nota o transferencia que paga un gasto (no un ingreso).
- otra: cualquier otra cosa.

En la libreta, además: si la persona anotó con palabras cuánto se pagó por transferencia o tarjeta («23 transf.», «133 + 23 transferencias», «815 transferencias»),
copia ESE monto en "electronico_escrito" (solo el monto de lo electrónico, no el de efectivo); si anotó que faltó o sobró dinero («Jeremy faltó $120»,
«sobran 20»), ponlo en "ajuste_efectivo" como {"monto": 120, "tipo": "faltante"} (o "sobrante"). Si no hay, deja ambos en null. Los renglones de
la tabla de ventas del sistema van en "renglones" como lista de números, uno por renglón y tal cual aparecen (columna Total).

Explicación: si en los mensajes del reporte o en la libreta la persona explicó por qué hay una diferencia de dinero o de cifras («se dio cambio de 50», «faltó para el
repartidor», «se cobró de más a un socio»), cópiala en "explicacion" en una frase corta; si no explicó nada, null.

Nombre de la libreta: en la parte de arriba de la hoja, junto al fondo (600), suele estar escrito el nombre de quien hizo el cierre («Jeremy 600», «Rodolfo 600»).
Copia en "nombre_arriba" ese nombre tal cual lo escribieron. A veces aparecen dos nombres en la hoja (uno de un turno anterior o de otra parte de la hoja): en
"nombre_arriba" va SOLO el que está arriba de los datos del cierre (el más cercano por encima de la primera línea de ventas); el otro va en "otros_nombres".
Si no hay ningún nombre, deja null.

Fechas: escribe AAAA-MM-DD solo si la fecha se ve en la foto (libreta o reloj de Windows; el año suele ser 2026); si no, null.
Montos: números sin $ ni comas. Los mensajes de texto del reporte te llegan abajo: si corrigen una cifra ("es 484") anótalo en "dudas".

"dudas": lo que no se leyó con seguridad o contradice a otra foto o mensaje. Máximo 5; cada una es {"texto": "...", "afecta_monto": true|false}: una frase corta
(menos de 160 caracteres) que diga qué foto y qué renglón. "afecta_monto" es true SOLO si, después de comparar tus lecturas entre sí (libreta, pantalla del
sistema, mensajes), una cifra del cierre sigue sin poder darse por buena: un número ilegible o tachado de la PANTALLA DEL SISTEMA o del total, una foto cortada
que esconde cifras, una corrección en un mensaje que no se pudo aplicar. Una letra manuscrita de la libreta difícil de leer pero cuya cifra coincide con otra foto
es false. NO escribas: descripciones de lo que sí se ve bien, el nombre de quien hace el cierre, el fondo de 600, notas al margen sin importancia, ni comparaciones o
sumas entre libreta y sistema (eso lo calcula el código). Si todo se lee bien, deja la lista vacía.

Responde SOLO con un JSON válido, sin texto antes ni después, con esta forma exacta:
{
  "fotos": [{"foto": "archivo.jpg", "tipo": "libreta|sistema|comprobante|gasto|otra", "duplicada_de": null, "problemas": "texto o vacío"}],
  "libretas": [{"foto": "archivo.jpg", "fecha": null, "fondo": 600,
                "lineas": [{"monto": 110, "detalle": "Juan Cárdenas", "categoria": "membresia|producto", "electronico": false, "marca": ""}],
                "escrito": {"productos": null, "membresias": null, "total": null},
                "electronico_escrito": null, "ajuste_efectivo": null, "nombre_arriba": null, "otros_nombres": [],
                "gastos_fondo": [{"monto": 15, "concepto": "agua"}], "adeudos": [{"monto": 110, "detalle": "debe Elizabeth"}]}],
  "sistemas": [{"foto": "archivo.jpg", "fecha": null, "no_ventas": null, "renglones": [], "total": null, "pago_transfer": null,
                "pago_efectivo": null, "pago_tarjetas": null, "morralla": null, "fondo_caja": null}],
  "comprobantes": [{"foto": "archivo.jpg", "tipo": "spei|terminal|otro", "monto": 0, "fecha": null, "detalle": ""}],
  "gastos": [{"foto": "archivo.jpg", "monto": 0, "concepto": "", "fecha": null}],
  "dudas": [{"texto": "lo que no se lee, está cortado o contradice a otra foto o mensaje", "afecta_monto": false}],
  "explicacion": null
}
Una libreta y un sistema por cada foto de ese tipo que no sea duplicada. Si no hay de un tipo, deja su lista vacía."""


def _corto(texto):
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= MAX_DUDA_CARACTERES else texto[:MAX_DUDA_CARACTERES - 1].rstrip() + "…"


def _duda(d):
    """Una duda es {"texto", "afecta_monto"}; un texto suelto (lecturas antiguas) no afecta el monto."""
    if isinstance(d, dict):
        return {"texto": _corto(d.get("texto") or ""), "afecta_monto": bool(d.get("afecta_monto"))}
    return {"texto": _corto(d), "afecta_monto": False}


def construir_prompt(fotos, mensajes):
    """fotos: [(nombre, ruta)]; mensajes: [{'autor','hora','texto'}]"""
    partes = [PROMPT, "", "FOTOS DEL REPORTE (ábrelas con la herramienta Read):"]
    partes += [f"- {nombre}: {ruta}" for nombre, ruta in fotos]
    partes += ["", "MENSAJES DE TEXTO DEL REPORTE:"]
    partes += [f"- {m['hora']} {m['autor']}: {m['texto']}" for m in mensajes if m["texto"]] or ["(ninguno)"]
    return "\n".join(partes)


def _num(valor, campo, errores, obligatorio=False):
    if valor is None or valor == "":
        if obligatorio:
            errores.append(f"{campo}: falta")
        return None
    if isinstance(valor, str):
        limpio = re.sub(r"[\s$,]", "", valor)
        try:
            return float(limpio)
        except ValueError:
            errores.append(f"{campo}: «{valor}» no es un número")
            return None
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        errores.append(f"{campo}: debe ser un número")
        return None
    return float(valor)


def _fecha(valor, campo, errores):
    if valor in (None, ""):
        return None
    if isinstance(valor, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
        return valor
    errores.append(f"{campo}: «{valor}» no es una fecha AAAA-MM-DD")
    return None


def _ajuste(valor, campo, errores):
    """Faltante (+) o sobrante (−) anotado en la libreta. Acepta {"monto", "tipo"} o un número ya normalizado."""
    if valor in (None, "", {}):
        return None
    if isinstance(valor, dict):
        monto = _num(valor.get("monto"), campo, errores)
        if monto is None:
            return None
        return -abs(monto) if str(valor.get("tipo") or "").lower().startswith("sobr") else abs(monto)
    return _num(valor, campo, errores)


def _renglones(valor, i, errores):
    """Lista de montos de los renglones de la pantalla (dato de apoyo). Si Claude entrega otra cosa (un número, texto), se ignora."""
    if not isinstance(valor, list):
        return []
    return [x for x in (_num(r, f"sistemas[{i}].renglones", errores) for r in valor) if x is not None]


def validar(crudo, nombres_fotos):
    """Normaliza lo que entregó Claude. Nunca se cae por un formato raro: lo devuelve como error para que se reintente."""
    try:
        return _validar(crudo, nombres_fotos)
    except (TypeError, AttributeError, KeyError, ValueError) as e:
        return None, [f"formato inesperado en la respuesta ({type(e).__name__}: {e}); respeta exactamente la forma del JSON pedido"]


def _validar(crudo, nombres_fotos):
    """Normaliza lo que entregó Claude. -> (lectura, errores). Con errores no vacíos la lectura no es confiable y se reintenta."""
    errores = []
    if not isinstance(crudo, dict):
        return None, ["la respuesta no es un objeto JSON"]
    nombres = set(nombres_fotos)
    fotos = []
    for i, f in enumerate(crudo.get("fotos") or [], 1):
        if f.get("foto") not in nombres:
            errores.append(f"fotos[{i}]: «{f.get('foto')}» no es una de las fotos del reporte")
            continue
        if f.get("tipo") not in TIPOS_FOTO:
            errores.append(f"fotos[{i}]: tipo «{f.get('tipo')}» no válido")
        fotos.append({"foto": f["foto"], "tipo": f.get("tipo"), "duplicada_de": f.get("duplicada_de") or None, "problemas": f.get("problemas") or ""})
    duplicadas = {f["foto"] for f in fotos if f["duplicada_de"]}
    sin_clasificar = nombres - {f["foto"] for f in fotos}
    if sin_clasificar:
        errores.append("fotos sin clasificar: " + ", ".join(sorted(sin_clasificar)))

    libretas = []
    for i, l in enumerate(crudo.get("libretas") or [], 1):
        if l.get("foto") in duplicadas:
            continue
        lineas = []
        for j, ln in enumerate(l.get("lineas") or [], 1):
            monto = _num(ln.get("monto"), f"libretas[{i}].lineas[{j}].monto", errores, True)
            if ln.get("categoria") not in CATEGORIAS:
                errores.append(f"libretas[{i}].lineas[{j}].categoria: «{ln.get('categoria')}» no válida (membresia | producto)")
            if monto is not None:
                lineas.append({"monto": abs(monto), "detalle": ln.get("detalle") or "", "categoria": ln.get("categoria"),
                               "electronico": bool(ln.get("electronico")), "marca": ln.get("marca") or ""})
        esc = l.get("escrito") or {}
        libretas.append({"foto": l.get("foto"), "fecha": _fecha(l.get("fecha"), f"libretas[{i}].fecha", errores),
                         "fondo": _num(l.get("fondo"), f"libretas[{i}].fondo", errores), "lineas": lineas,
                         "escrito": {k: _num(esc.get(k), f"libretas[{i}].escrito.{k}", errores) for k in ("productos", "membresias", "total")},
                         "electronico_escrito": _num(l.get("electronico_escrito"), f"libretas[{i}].electronico_escrito", errores),
                         "ajuste_efectivo": _ajuste(l.get("ajuste_efectivo"), f"libretas[{i}].ajuste_efectivo", errores),
                         "nombre_arriba": (str(l.get("nombre_arriba")).strip()[:40] or None) if l.get("nombre_arriba") else None,
                         "otros_nombres": [str(x).strip()[:40] for x in (l.get("otros_nombres") or []) if isinstance(x, str) and x.strip()][:4],
                         "gastos_fondo": [{"monto": abs(_num(g.get("monto"), f"libretas[{i}].gastos_fondo", errores, True) or 0), "concepto": g.get("concepto") or ""}
                                          for g in l.get("gastos_fondo") or []],
                         "adeudos": [{"monto": _num(a.get("monto"), f"libretas[{i}].adeudos", errores), "detalle": a.get("detalle") or ""}
                                     for a in l.get("adeudos") or []]})
    sistemas = []
    for i, s in enumerate(crudo.get("sistemas") or [], 1):
        if s.get("foto") in duplicadas:
            continue
        sistemas.append({"foto": s.get("foto"), "fecha": _fecha(s.get("fecha"), f"sistemas[{i}].fecha", errores),
                         **{k: _num(s.get(k), f"sistemas[{i}].{k}", errores) for k in ("no_ventas", "total", "pago_transfer", "pago_efectivo",
                                                                                          "pago_tarjetas", "morralla", "fondo_caja")},
                         "renglones": _renglones(s.get("renglones"), i, errores)})
        if sistemas[-1]["total"] is None:
            errores.append(f"sistemas[{i}].total: falta")
    comprobantes = []
    for i, c in enumerate(crudo.get("comprobantes") or [], 1):
        if c.get("foto") in duplicadas:
            continue
        comprobantes.append({"foto": c.get("foto"), "tipo": c.get("tipo") or "otro", "monto": _num(c.get("monto"), f"comprobantes[{i}].monto", errores, True),
                             "fecha": _fecha(c.get("fecha"), f"comprobantes[{i}].fecha", errores), "detalle": c.get("detalle") or ""})
    gastos = [{"foto": g.get("foto"), "monto": _num(g.get("monto"), f"gastos[{i}].monto", errores, True), "concepto": g.get("concepto") or "",
               "fecha": _fecha(g.get("fecha"), f"gastos[{i}].fecha", errores)}
              for i, g in enumerate(crudo.get("gastos") or [], 1) if g.get("foto") not in duplicadas]
    if errores:
        return None, errores
    return {"fotos": fotos, "libretas": libretas, "sistemas": sistemas, "comprobantes": comprobantes, "gastos": gastos,
            "dudas": [_duda(d) for d in (crudo.get("dudas") or [])[:MAX_DUDAS]],
            "explicacion": _corto(crudo.get("explicacion")) if isinstance(crudo.get("explicacion"), str) and crudo.get("explicacion").strip() else None}, []


def extraer_json(texto):
    """Saca el objeto JSON de la respuesta de Claude, aunque venga con ```json … ``` o con texto alrededor. None si no hay."""
    if not texto:
        return None
    ini, fin = texto.find("{"), texto.rfind("}")
    if ini < 0 or fin <= ini:
        return None
    try:
        return json.loads(texto[ini:fin + 1])
    except ValueError:
        return None
