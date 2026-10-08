"""Guardado y consulta de operaciones en Google Sheets, con stock y beneficio por artículo.

Cada COMPRA recibe un número de referencia (Ref: 1, 2, 3...).
Cada VENTA puede ir enlazada a la Ref de la compra de la que sale.
El beneficio de un artículo = suma del neto de sus ventas - lo que costó la compra.
(Si vendes un lote por partes, enlaza cada venta a la misma Ref y se acumulan.)
"""
import json
import os
import uuid
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread

TZ = ZoneInfo(os.getenv("TZ", "Europe/Madrid"))
HOJA = os.getenv("SHEET_TAB", "Movimientos")
CABECERA = [
    "ID", "Fecha", "Tipo", "Plataforma", "Artículo", "Precio", "Envío",
    "Comisión", "Neto", "Contraparte", "Notas", "Registrado", "Texto original",
    # columnas de stock (N..Q)
    "Ref", "Estado", "Ingresos venta", "Beneficio",
]
COL_REF = "N"
COL_FIN = "Q"

_ws = None


def _hoja():
    """Abre (y crea/actualiza si hace falta) la pestaña de movimientos."""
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
    if ws.row_values(1) != CABECERA:
        ws.update(range_name="A1", values=[CABECERA])
        ws.freeze(rows=1)
    _ws = ws
    return ws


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


def neto(op: dict) -> float:
    """Venta: lo que te queda. Compra: lo que te cuesta (negativo)."""
    extras = (op.get("envio") or 0) + (op.get("comision") or 0)
    if op["tipo"] == "venta":
        return round(op["precio"] - extras, 2)
    return round(-(op["precio"] + extras), 2)


def _leer():
    ws = _hoja()
    return ws, ws.get_all_records(value_render_option="UNFORMATTED_VALUE")


# ---------- cálculo de stock y beneficios (sin tocar la hoja) ----------

def calcular(filas: list[dict]):
    """Devuelve (items, columnas N..Q para cada fila, ref por ID)."""
    usados = [r for f in filas if f.get("Tipo") == "compra" and (r := _ref(f.get("Ref"))) is not None]
    siguiente = max(usados, default=0) + 1

    items, refs = {}, []
    for f in filas:
        r = _ref(f.get("Ref"))
        if f.get("Tipo") == "compra":
            if r is None or r in items:  # compra sin número (p. ej. antigua): se le asigna uno
                r = siguiente
                siguiente += 1
            items[r] = {
                "ref": r, "articulo": str(f.get("Artículo", "")), "plataforma": str(f.get("Plataforma", "")),
                "fecha": str(f.get("Fecha", "")), "coste": round(-_num(f.get("Neto")), 2),
                "ingresos": 0.0, "n_ventas": 0, "fecha_venta": "",
            }
        refs.append(r)

    for f, r in zip(filas, refs):
        if f.get("Tipo") == "venta" and r in items:
            it = items[r]
            it["ingresos"] = round(it["ingresos"] + _num(f.get("Neto")), 2)
            it["n_ventas"] += 1
            it["fecha_venta"] = max(it["fecha_venta"], str(f.get("Fecha", "")))

    for it in items.values():
        it["vendido"] = it["n_ventas"] > 0
        it["beneficio"] = round(it["ingresos"] - it["coste"], 2) if it["vendido"] else None

    columnas = []
    for f, r in zip(filas, refs):
        if f.get("Tipo") == "compra":
            it = items[r]
            columnas.append([r, "vendido" if it["vendido"] else "en stock",
                             it["ingresos"] if it["vendido"] else "",
                             it["beneficio"] if it["vendido"] else ""])
        else:
            columnas.append([r if r is not None else "", "", "", ""])

    ref_por_id = {str(f.get("ID")): r for f, r in zip(filas, refs)}
    return items, columnas, ref_por_id


def recalcular():
    """Recalcula Ref/Estado/Ingresos/Beneficio y los escribe en la hoja."""
    ws, filas = _leer()
    items, columnas, ref_por_id = calcular(filas)
    if filas:
        ws.update(range_name=f"{COL_REF}2:{COL_FIN}{len(filas) + 1}", values=columnas,
                  value_input_option="RAW")
    return items, ref_por_id


# ---------- operaciones ----------

def guardar(ops: list[dict], texto_original: str):
    """Guarda las operaciones. Devuelve (ids, items, ref_por_id)."""
    ws = _hoja()
    registrado = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    filas, ids = [], []
    for op in ops:
        id_ = uuid.uuid4().hex[:8]
        ids.append(id_)
        ref = op.get("ref") if op["tipo"] == "venta" else None
        filas.append([
            id_, op["fecha"], op["tipo"], op["plataforma"], op["articulo"],
            op["precio"], op.get("envio") or 0, op.get("comision") or 0, neto(op),
            op.get("contraparte") or "", op.get("notas") or "", registrado, texto_original,
            ref if ref else "", "", "", "",
        ])
    # RAW: los números se guardan como números y la fecha como texto AAAA-MM-DD
    ws.append_rows(filas, value_input_option="RAW", table_range="A1")
    items, ref_por_id = recalcular()
    return ids, items, ref_por_id


def borrar(ids: list[str]) -> int:
    ws = _hoja()
    columna = ws.col_values(1)
    filas = sorted((i + 1 for i, v in enumerate(columna) if v in ids), reverse=True)
    for f in filas:
        ws.delete_rows(f)
    recalcular()
    return len(filas)


def inventario() -> dict:
    """Todos los artículos comprados (vendidos y en stock), por Ref."""
    items, _ = recalcular()
    return items


def resumen(prefijo: str) -> dict:
    """prefijo: 'AAAA-MM' para un mes, 'AAAA' para un año, '' para todo."""
    _, filas = _leer()
    return calcular_resumen(filas, prefijo)


def calcular_resumen(filas: list[dict], prefijo: str) -> dict:
    r = {"compras": 0.0, "ventas": 0.0, "n_compras": 0, "n_ventas": 0,
         "por_plataforma": defaultdict(float)}
    for f in filas:
        if not str(f.get("Fecha", "")).startswith(prefijo):
            continue
        n = _num(f.get("Neto"))
        if f.get("Tipo") == "venta":
            r["ventas"] += n
            r["n_ventas"] += 1
        elif f.get("Tipo") == "compra":
            r["compras"] += -n
            r["n_compras"] += 1
        r["por_plataforma"][f.get("Plataforma") or "Otra"] += n
    r["beneficio"] = round(r["ventas"] - r["compras"], 2)

    items, _, _ = calcular(filas)
    vendidos = [it for it in items.values() if it["vendido"] and it["fecha_venta"].startswith(prefijo)]
    r["articulos_vendidos"] = len(vendidos)
    r["beneficio_articulos"] = round(sum(it["beneficio"] for it in vendidos), 2)
    r["en_stock"] = sum(1 for it in items.values() if not it["vendido"])
    r["valor_stock"] = round(sum(it["coste"] for it in items.values() if not it["vendido"]), 2)
    return r


def beneficios(prefijo: str) -> list[dict]:
    _, filas = _leer()
    items, _, _ = calcular(filas)
    vendidos = [it for it in items.values() if it["vendido"] and it["fecha_venta"].startswith(prefijo)]
    return sorted(vendidos, key=lambda it: (it["fecha_venta"], it["ref"]))


def ultimas(n: int = 10) -> list[dict]:
    _, filas = _leer()
    return filas[-n:]
