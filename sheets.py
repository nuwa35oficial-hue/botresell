"""Google Sheets: UNA FILA POR ARTÍCULO.

- Una compra crea una fila nueva con su número (Ref #1, #2...).
- Una venta enlazada a una compra NO crea fila: rellena las columnas de venta de esa misma fila
  y calcula el beneficio. (Si vendes un lote por partes, las ventas se van sumando en la fila.)
- Una venta que no viene de ninguna compra apuntada crea una fila con solo la parte de venta.
- Los precios son los que dices en el audio (ya incluyen envío y comisiones).
  Beneficio = precio de venta - precio de compra.
"""
import json
import logging
import os
import re
import uuid
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread

import estilo

TZ = ZoneInfo(os.getenv("TZ", "Europe/Madrid"))
HOJA = os.getenv("INVENTORY_TAB", "Artículos")
HOJA_ANTIGUA = os.getenv("SHEET_TAB", "Movimientos")  # formato antiguo (una fila por operación), solo para migrar

CABECERA = [
    "ID", "Ref", "Estado", "Artículo",
    "Fecha compra", "Plataforma compra", "Precio compra",
    "Fecha venta", "Plataforma venta", "Precio venta",
    "Beneficio", "Notas", "Registrado", "Actualizado", "Textos",
]
ULTIMA_COL = chr(ord("A") + len(CABECERA) - 1)

EN_STOCK, PARCIAL, VENDIDO, SIN_COMPRA = "en stock", "venta parcial", "vendido", "venta sin compra"

_ws = None
log = logging.getLogger("sheets")


# ---------- utilidades ----------

def _num(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return 0.0


def _ref(v):
    if v in (None, ""):
        return None
    try:
        return int(float(str(v).replace("#", "").strip()))
    except ValueError:
        return None


def _ahora() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


FALTA = "Falta por vender:"


def leer_pendientes(notas) -> list[str] | None:
    """Lee de las Notas la lista «Falta por vender: a, b, c». None si el artículo no es un lote con lista."""
    for seg in str(notas or "").split(" | "):
        seg = seg.strip()
        if seg.lower().startswith(FALTA.lower()):
            resto = seg.split(":", 1)[1].strip()
            if resto.lower() in ("", "nada", "-"):
                return []
            return [x.strip() for x in resto.split(",") if x.strip()]
    return None


def poner_pendientes(notas, lista: list[str]) -> str:
    """Escribe (o quita, si no queda nada) «Falta por vender: ...» al principio de las Notas."""
    segs = [s.strip() for s in str(notas or "").split(" | ")
            if s.strip() and not s.strip().lower().startswith(FALTA.lower())]
    if lista:
        segs.insert(0, f"{FALTA} " + ", ".join(x.replace(",", " ") for x in lista))
    return " | ".join(segs)


def _juntar(viejo, nuevo, sep=", ") -> str:
    viejo, nuevo = str(viejo or "").strip(), str(nuevo or "").strip()
    if not nuevo or nuevo in viejo.split(sep):
        return viejo
    return f"{viejo}{sep}{nuevo}" if viejo else nuevo


# ---------- construcción de filas (sin tocar la hoja) ----------

def fila_compra(op: dict, ref: int, texto: str, ts: str) -> dict:
    notas = op.get("notas") or ""
    contenido = [c for c in (op.get("contenido") or []) if str(c).strip()]
    if len(contenido) >= 2:  # lote: se apunta todo lo que trae para ir tachando
        notas = poner_pendientes(notas, contenido)
    return {
        "ID": uuid.uuid4().hex[:8], "Ref": ref, "Estado": EN_STOCK, "Artículo": op["articulo"],
        "Fecha compra": op["fecha"], "Plataforma compra": op["plataforma"], "Precio compra": op["precio"],
        "Fecha venta": "", "Plataforma venta": "", "Precio venta": "", "Beneficio": "",
        "Notas": notas, "Registrado": ts, "Actualizado": ts, "Textos": texto,
    }


def fila_venta_suelta(op: dict, texto: str, ts: str) -> dict:
    return {
        "ID": uuid.uuid4().hex[:8], "Ref": "", "Estado": SIN_COMPRA, "Artículo": op["articulo"],
        "Fecha compra": "", "Plataforma compra": "", "Precio compra": "",
        "Fecha venta": op["fecha"], "Plataforma venta": op["plataforma"], "Precio venta": op["precio"],
        "Beneficio": "",
        "Notas": op.get("notas") or "", "Registrado": ts, "Actualizado": ts, "Textos": texto,
    }


def sumar_venta(fila: dict, op: dict, texto: str, ts: str) -> dict:
    """Devuelve la fila de la compra con la venta añadida (acumula si ya tenía ventas)."""
    f = dict(fila)
    venta = round(_num(f.get("Precio venta")) + op["precio"], 2)
    notas = _juntar(f.get("Notas"), op.get("notas"), " | ")
    if op.get("quedan") is not None:  # lote con lista: se tacha lo vendido
        estado = PARCIAL if op["quedan"] else VENDIDO
        if op.get("vendidos_lote"):
            notas = _juntar(notas, f"Vendido {op['fecha']}: {', '.join(op['vendidos_lote'])} ({op['precio']:g} €)", " | ")
        notas = poner_pendientes(notas, op["quedan"])
    else:
        estado = PARCIAL if op.get("parcial") else VENDIDO
    f.update({
        "Estado": estado,
        "Fecha venta": max(str(f.get("Fecha venta") or ""), op["fecha"]),
        "Plataforma venta": _juntar(f.get("Plataforma venta"), op["plataforma"]),
        "Precio venta": venta,
        "Beneficio": round(venta - _num(f.get("Precio compra")), 2),
        "Notas": notas,
        "Actualizado": ts, "Textos": _juntar(f.get("Textos"), texto, " | "),
    })
    return f


def _a_lista(f: dict) -> list:
    return [f.get(c, "") for c in CABECERA]


# ---------- acceso a la hoja ----------

def _es_id(v) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{8}", str(v or "")))


def _valores(ws) -> list[list]:
    return ws.get_values(value_render_option="UNFORMATTED_VALUE")


def _sin_vacias_final(fila: list) -> list:
    fila = list(fila)
    while fila and fila[-1] in ("", None):
        fila.pop()
    return fila


def _a_dicts(cabecera: list, filas: list[list], primera_fila: int = 2) -> list[dict]:
    """Convierte filas en diccionarios usando la cabecera dada (sin fallar por cabeceras raras)."""
    salida = []
    for i, fila in enumerate(filas):
        if not any(v not in ("", None) for v in fila):
            continue
        d = {c: (fila[j] if j < len(fila) else "") for j, c in enumerate(cabecera) if c}
        d["_fila"] = primera_fila + i
        salida.append(d)
    return salida


def _escribir_filas(ws, desde: int, filas: list[list]) -> None:
    """Escribe filas a partir de la fila `desde` (sin usar «append», que puede pisar la cabecera)."""
    if not filas:
        return
    hasta = desde + len(filas) - 1
    if hasta > ws.row_count:
        ws.add_rows(hasta - ws.row_count + 100)
    ws.update(range_name=f"A{desde}:{ULTIMA_COL}{hasta}", values=filas, value_input_option="RAW")
    estilo.formato_filas(ws, CABECERA, desde, hasta)


def _reparar_cabecera(libro, ws) -> None:
    valores = _valores(ws)
    primera = _sin_vacias_final(valores[0]) if valores else []
    if primera == CABECERA:
        return
    if not primera:
        # fila 1 vacía: se pone la cabecera; si no había nada más, se traen los datos antiguos
        ws.update(range_name="A1", values=[CABECERA], value_input_option="RAW")
        if not any(any(v not in ("", None) for v in f) for f in valores[1:]):
            _migrar(libro, ws)
        log.warning("Cabecera vacía: repuesta")
    elif _es_id(primera[0]):
        # alguien (o algo) escribió un artículo en la fila 1: se inserta la cabecera encima, sin perder nada
        ws.insert_row(CABECERA, index=1, value_input_option="RAW")
        log.warning("Había un artículo en la fila de la cabecera: cabecera insertada encima")
    elif "ID" in primera and "Ref" in primera:
        # versión anterior del bot (otras columnas): se recolocan los datos por nombre de columna
        viejas = _a_dicts(primera, valores[1:])
        nuevas = [CABECERA] + [_a_lista(adaptar_fila(f)) for f in viejas if f.get("ID")]
        ws.clear()
        if ws.col_count > len(CABECERA):  # quitar columnas que sobran (vendedor, comprador, gastos...)
            ws.delete_columns(len(CABECERA) + 1, ws.col_count)
        _escribir_filas(ws, 1, nuevas)
        log.warning("Hoja adaptada a las columnas nuevas")
    else:
        ws.update(range_name="A1", values=[CABECERA], value_input_option="RAW")
        log.warning("Cabecera desconocida %s: reemplazada", primera[:5])


def _hoja():
    global _ws
    if _ws is not None:
        return _ws
    creds = os.getenv("GOOGLE_CREDENTIALS_JSON")
    if creds:
        gc = gspread.service_account_from_dict(json.loads(creds))
    else:
        gc = gspread.service_account(filename=os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json"))
    libro = gc.open_by_key(os.environ["SPREADSHEET_ID"])
    try:
        ws = libro.worksheet(HOJA)
    except gspread.WorksheetNotFound:
        ws = libro.add_worksheet(title=HOJA, rows=1000, cols=len(CABECERA))
    if ws.col_count < len(CABECERA):
        ws.add_cols(len(CABECERA) - ws.col_count)
    _reparar_cabecera(libro, ws)
    if os.getenv("FORMAT_SHEET", "true").lower() not in ("0", "false", "no"):
        estilo.aplicar(ws, CABECERA)
    _ws = ws
    return ws


def adaptar_fila(f: dict) -> dict:
    """Convierte una fila de la versión anterior (con gastos de envío/comisión) a las columnas nuevas.
    Se usa el coste total y el ingreso neto como precios, para que el beneficio no cambie."""
    g = {c: f.get(c, "") for c in CABECERA}
    for c in ("Plataforma compra", "Plataforma venta"):
        if g[c] == "Otra":
            g[c] = "Indefinido"
    for c in ("Precio compra", "Precio venta", "Beneficio"):  # siempre números, para que salga el €
        if g[c] not in ("", None):
            g[c] = round(_num(g[c]), 2)
    if _ref(g["Ref"]) is not None:
        g["Ref"] = _ref(g["Ref"])
    if "Coste total" in f and f.get("Precio compra") != "":
        g["Precio compra"] = round(_num(f.get("Coste total")), 2)
    if "Ingreso neto" in f and f.get("Precio venta") != "":
        g["Precio venta"] = round(_num(f.get("Ingreso neto")), 2)
    if g["Precio compra"] != "" and g["Precio venta"] != "":
        g["Beneficio"] = round(_num(g["Precio venta"]) - _num(g["Precio compra"]), 2)
    return g


def _migrar(libro, ws):
    try:
        vieja = libro.worksheet(HOJA_ANTIGUA)
    except gspread.WorksheetNotFound:
        return
    valores = _valores(vieja)
    if not valores:
        return
    filas = convertir_antiguas(_a_dicts(valores[0], valores[1:]))
    _escribir_filas(ws, 2, [_a_lista(f) for f in filas])


def convertir_antiguas(antiguas: list[dict]) -> list[dict]:
    """Pasa el formato más antiguo (una fila por compra y otra por venta) al nuevo (una por artículo)."""
    def op_de(f):
        return {"tipo": f.get("Tipo"), "articulo": str(f.get("Artículo", "")), "fecha": str(f.get("Fecha", "")),
                "plataforma": str(f.get("Plataforma", "")), "precio": abs(_num(f.get("Neto"))),
                "notas": f.get("Notas") or None}

    usados = [r for f in antiguas if f.get("Tipo") == "compra" and (r := _ref(f.get("Ref"))) is not None]
    siguiente = max(usados, default=0) + 1
    por_ref, salida = {}, []
    for f in antiguas:
        if f.get("Tipo") != "compra":
            continue
        r = _ref(f.get("Ref"))
        if r is None or r in por_ref:
            r, siguiente = siguiente, siguiente + 1
        nueva = fila_compra(op_de(f), r, str(f.get("Texto original", "")), str(f.get("Registrado", "")))
        por_ref[r] = nueva
        salida.append(nueva)
    for f in antiguas:
        if f.get("Tipo") != "venta":
            continue
        r, ts, txt = _ref(f.get("Ref")), str(f.get("Registrado", "")), str(f.get("Texto original", ""))
        if r in por_ref:
            actual = sumar_venta(por_ref[r], op_de(f), txt, ts)
            salida[salida.index(por_ref[r])] = actual
            por_ref[r] = actual
        else:
            salida.append(fila_venta_suelta(op_de(f), txt, ts))
    return salida


def _leer():
    """Lee la hoja. Si la fila 1 no es la cabecera (alguien la tocó), la repara antes de seguir."""
    global _ws
    ws = _hoja()
    valores = _valores(ws)
    if not valores or _sin_vacias_final(valores[0]) != CABECERA:
        _reparar_cabecera(ws.spreadsheet, ws)
        valores = _valores(ws)
    filas = _a_dicts(CABECERA, valores[1:])
    ws._total_filas = len(valores)  # para saber dónde añadir
    return ws, filas


def _item(f: dict) -> dict:
    vendido = f.get("Estado") == VENDIDO
    con_ventas = f.get("Estado") in (VENDIDO, PARCIAL)
    return {
        "ref": _ref(f.get("Ref")), "articulo": str(f.get("Artículo", "")),
        "plataforma": str(f.get("Plataforma compra", "")), "fecha": str(f.get("Fecha compra", "")),
        "coste": round(_num(f.get("Precio compra")), 2), "vendido": vendido,
        "parcial": f.get("Estado") == PARCIAL,
        "ingresos": round(_num(f.get("Precio venta")), 2) if con_ventas else 0.0,
        "beneficio": round(_num(f.get("Beneficio")), 2) if con_ventas else None,
        "fecha_venta": str(f.get("Fecha venta", "")),
        "pendientes": leer_pendientes(f.get("Notas")),
    }


def _items(filas: list[dict]) -> dict:
    return {r: _item(f) for f in filas if (r := _ref(f.get("Ref"))) is not None}


# ---------- operaciones ----------

def guardar(ops: list[dict], texto_original: str):
    """Aplica las operaciones. Devuelve (cambios para deshacer, items, ref de cada op)."""
    ws, filas = _leer()
    por_ref = {r: f for f in filas if (r := _ref(f.get("Ref"))) is not None}
    siguiente = max(por_ref, default=0) + 1
    ts = _ahora()
    nuevas, cambios, refs = [], [], []

    for op in ops:
        if op["tipo"] == "compra":
            f = fila_compra(op, siguiente, texto_original, ts)
            nuevas.append(f)
            por_ref[siguiente] = f
            refs.append(siguiente)
            siguiente += 1
        elif op.get("ref") in por_ref:
            r = op["ref"]
            antes = por_ref[r]
            despues = sumar_venta(antes, op, texto_original, ts)
            if "_fila" in antes:  # fila que ya estaba en la hoja: se modifica en su sitio
                cambios.append(("editada", antes["ID"], _a_lista(antes)))
                ws.update(range_name=f"A{antes['_fila']}:{ULTIMA_COL}{antes['_fila']}",
                          values=[_a_lista(despues)], value_input_option="RAW")
                estilo.formato_filas(ws, CABECERA, antes["_fila"], antes["_fila"])
                despues["_fila"] = antes["_fila"]
            else:  # comprada y vendida en el mismo mensaje
                nuevas[nuevas.index(antes)] = despues
            por_ref[r] = despues
            refs.append(r)
        else:
            nuevas.append(fila_venta_suelta(op, texto_original, ts))
            refs.append(None)

    if nuevas:
        _escribir_filas(ws, ws._total_filas + 1, [_a_lista(f) for f in nuevas])
        cambios += [("nueva", f["ID"], None) for f in nuevas]

    items = {r: _item(f) for r, f in por_ref.items()}
    return cambios, items, refs


def deshacer(cambios: list) -> int:
    """Revierte lo último guardado: restaura las filas editadas y borra las nuevas."""
    ws = _hoja()
    ids = ws.col_values(1)
    fila_de = {v: i + 1 for i, v in enumerate(ids)}
    for tipo, id_, antes in cambios:
        if tipo == "editada" and id_ in fila_de:
            n = fila_de[id_]
            ws.update(range_name=f"A{n}:{ULTIMA_COL}{n}", values=[antes], value_input_option="RAW")
    borrar = sorted((fila_de[id_] for tipo, id_, _ in cambios if tipo == "nueva" and id_ in fila_de), reverse=True)
    for n in borrar:
        ws.delete_rows(n)
    return len(cambios)


def inventario() -> dict:
    """Todos los artículos comprados (vendidos y en stock), por Ref."""
    _, filas = _leer()
    return _items(filas)


def resumen(prefijo: str) -> dict:
    """prefijo: 'AAAA-MM' para un mes, 'AAAA' para un año, '' para todo."""
    _, filas = _leer()
    return calcular_resumen(filas, prefijo)


def calcular_resumen(filas: list[dict], prefijo: str) -> dict:
    r = {"compras": 0.0, "ventas": 0.0, "n_compras": 0, "n_ventas": 0, "por_plataforma": defaultdict(float),
         "articulos_vendidos": 0, "beneficio_articulos": 0.0, "en_stock": 0, "valor_stock": 0.0}
    for f in filas:
        if f.get("Fecha compra") and str(f["Fecha compra"]).startswith(prefijo):
            coste = _num(f.get("Precio compra"))
            r["compras"] += coste
            r["n_compras"] += 1
            r["por_plataforma"][f.get("Plataforma compra") or "Indefinido"] -= coste
        if f.get("Fecha venta") and str(f["Fecha venta"]).startswith(prefijo):
            venta = _num(f.get("Precio venta"))
            r["ventas"] += venta
            r["n_ventas"] += 1
            r["por_plataforma"][f.get("Plataforma venta") or "Indefinido"] += venta
            if f.get("Estado") == VENDIDO:
                r["articulos_vendidos"] += 1
                r["beneficio_articulos"] += _num(f.get("Beneficio"))
        if f.get("Estado") == EN_STOCK:
            r["en_stock"] += 1
            r["valor_stock"] += _num(f.get("Precio compra"))
        elif f.get("Estado") == PARCIAL:  # lo que aún falta por recuperar de ese lote
            r["en_stock"] += 1
            r["valor_stock"] += max(0.0, _num(f.get("Precio compra")) - _num(f.get("Precio venta")))
    for k in ("compras", "ventas", "beneficio_articulos", "valor_stock"):
        r[k] = round(r[k], 2)
    r["beneficio"] = round(r["ventas"] - r["compras"], 2)
    return r


def beneficios(prefijo: str) -> list[dict]:
    _, filas = _leer()
    vendidos = [it for it in _items(filas).values() if it["vendido"] and it["fecha_venta"].startswith(prefijo)]
    return sorted(vendidos, key=lambda it: (it["fecha_venta"], it["ref"]))


def ultimas(n: int = 10) -> list[dict]:
    _, filas = _leer()
    return sorted(filas, key=lambda f: str(f.get("Actualizado", "")))[-n:]
