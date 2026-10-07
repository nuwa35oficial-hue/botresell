"""Guardado y consulta de operaciones en Google Sheets."""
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
]

_ws = None


def _hoja():
    """Abre (y crea si hace falta) la pestaña de movimientos."""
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
    if ws.row_values(1) != CABECERA:
        ws.update(range_name="A1", values=[CABECERA])
        ws.freeze(rows=1)
    _ws = ws
    return ws


def neto(op: dict) -> float:
    """Venta: lo que te queda. Compra: lo que te cuesta (negativo)."""
    extras = (op.get("envio") or 0) + (op.get("comision") or 0)
    if op["tipo"] == "venta":
        return round(op["precio"] - extras, 2)
    return round(-(op["precio"] + extras), 2)


def guardar(ops: list[dict], texto_original: str) -> list[str]:
    ws = _hoja()
    registrado = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    filas, ids = [], []
    for op in ops:
        id_ = uuid.uuid4().hex[:8]
        ids.append(id_)
        filas.append([
            id_, op["fecha"], op["tipo"], op["plataforma"], op["articulo"],
            op["precio"], op.get("envio") or 0, op.get("comision") or 0, neto(op),
            op.get("contraparte") or "", op.get("notas") or "", registrado, texto_original,
        ])
    # RAW: los números se guardan como números y la fecha como texto AAAA-MM-DD
    ws.append_rows(filas, value_input_option="RAW")
    return ids


def borrar(ids: list[str]) -> int:
    ws = _hoja()
    columna = ws.col_values(1)
    filas = sorted((i + 1 for i, v in enumerate(columna) if v in ids), reverse=True)
    for f in filas:
        ws.delete_rows(f)
    return len(filas)


def _num(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return 0.0


def resumen(prefijo: str) -> dict:
    """prefijo: 'AAAA-MM' para un mes, 'AAAA' para un año, '' para todo."""
    filas = _hoja().get_all_records(value_render_option="UNFORMATTED_VALUE")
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
    return r


def ultimas(n: int = 10) -> list[dict]:
    filas = _hoja().get_all_records(value_render_option="UNFORMATTED_VALUE")
    return filas[-n:]
