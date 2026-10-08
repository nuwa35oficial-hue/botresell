"""Da formato a la pestaña «Artículos»: colores, euros, estados, filtros y columnas técnicas ocultas.
Se aplica cada vez que arranca el bot (borra y vuelve a poner sus reglas, así no se duplican)."""
import logging
import os

log = logging.getLogger("estilo")


def _rgb(hexa: str) -> dict:
    hexa = hexa.lstrip("#")
    return {"red": int(hexa[0:2], 16) / 255, "green": int(hexa[2:4], 16) / 255, "blue": int(hexa[4:6], 16) / 255}


# Paleta
OSCURO = "#1F2937"
COMPRA = "#1E40AF"
VENTA = "#047857"
BLANCO = "#FFFFFF"
ESTADOS = {  # texto del estado -> color suave de la fila
    "en stock": "#E8F0FE",
    "venta parcial": "#FEF3C7",
    "vendido": "#E6F4EA",
    "venta sin compra": "#F1F3F4",
}
POSITIVO_TXT, POSITIVO_BG = "#137333", "#CEEAD6"
NEGATIVO_TXT, NEGATIVO_BG = "#B3261E", "#FAD2CF"

EUR = '#,##0.00 "€"'
EUR_SIGNO = '+#,##0.00 "€";-#,##0.00 "€";0.00 "€"'

# (columna, ancho en px, alineación)  -> índice = posición en la cabecera
ANCHOS = {
    "ID": 80, "Ref": 60, "Estado": 150, "Artículo": 300,
    "Fecha compra": 105, "Plataforma compra": 115, "Precio compra": 115,
    "Fecha venta": 105, "Plataforma venta": 115, "Precio venta": 115,
    "Beneficio": 115, "Notas": 240,
    "Registrado": 135, "Actualizado": 135, "Textos": 300,
}
CENTRADAS = ["Ref", "Estado", "Fecha compra", "Plataforma compra", "Fecha venta", "Plataforma venta"]
OCULTAS = ["ID", "Registrado", "Actualizado", "Textos"]


def peticiones_numeros(sheet_id: int, cabecera: list[str], r0: int = 1, r1: int | None = None) -> list[dict]:
    """Formato de euros en precios y beneficio, y Ref como #1, para las filas r0..r1 (índices de la API)."""
    col = {nombre: i for i, nombre in enumerate(cabecera)}
    formatos = {
        "Precio compra": ({"numberFormat": {"type": "NUMBER", "pattern": EUR}}, "userEnteredFormat.numberFormat"),
        "Precio venta": ({"numberFormat": {"type": "NUMBER", "pattern": EUR}}, "userEnteredFormat.numberFormat"),
        "Beneficio": ({"numberFormat": {"type": "NUMBER", "pattern": EUR_SIGNO}, "textFormat": {"bold": True}},
                      "userEnteredFormat(numberFormat,textFormat.bold)"),
        "Ref": ({"numberFormat": {"type": "NUMBER", "pattern": '"#"0'}, "textFormat": {"bold": True}},
                "userEnteredFormat(numberFormat,textFormat.bold)"),
    }
    req = []
    for nombre, (fmt, campos) in formatos.items():
        if nombre not in col:
            continue
        rango = {"sheetId": sheet_id, "startRowIndex": r0,
                 "startColumnIndex": col[nombre], "endColumnIndex": col[nombre] + 1}
        if r1 is not None:
            rango["endRowIndex"] = r1
        req.append({"repeatCell": {"range": rango, "cell": {"userEnteredFormat": fmt}, "fields": campos}})
    return req


def formato_filas(ws, cabecera: list[str], desde: int, hasta: int) -> None:
    """Pone euros en las filas recién escritas (desde/hasta = números de fila de la hoja, 1 = cabecera)."""
    if os.getenv("FORMAT_SHEET", "true").lower() in ("0", "false", "no"):
        return
    try:
        ws.spreadsheet.batch_update({"requests": peticiones_numeros(ws.id, cabecera, max(desde - 1, 1), hasta)})
    except Exception as e:  # noqa: BLE001
        log.warning("No se pudo poner el formato de euros en las filas %s-%s: %s", desde, hasta, e)


def peticiones(sheet_id: int, cabecera: list[str], filas: int, reglas_existentes: int) -> list[dict]:
    col = {nombre: i for i, nombre in enumerate(cabecera)}
    ncols = len(cabecera)

    def rango(c0=0, c1=None, r0=1, r1=None):
        g = {"sheetId": sheet_id, "startRowIndex": r0, "startColumnIndex": c0, "endColumnIndex": c1 or ncols}
        if r1 is not None:
            g["endRowIndex"] = r1
        return g

    def columna(nombre, r0=1):
        return rango(col[nombre], col[nombre] + 1, r0)

    def letra(nombre):
        return chr(ord("A") + col[nombre])

    req = []

    # 1) quitar las reglas de color que pusimos la vez anterior
    req += [{"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": 0}} for _ in range(reglas_existentes)]

    # 2) pestaña: fila 1 fija y color de pestaña
    req.append({"updateSheetProperties": {
        "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1},
                       "tabColorStyle": {"rgbColor": _rgb(VENTA)}},
        "fields": "gridProperties.frozenRowCount,tabColorStyle"}})

    # 3) cuerpo: letra, alineación vertical y altura de filas
    req.append({"repeatCell": {
        "range": rango(),
        "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE", "wrapStrategy": "CLIP",
                                       "textFormat": {"fontFamily": "Roboto", "fontSize": 10}}},
        "fields": "userEnteredFormat(verticalAlignment,wrapStrategy,textFormat)"}})
    req.append({"updateDimensionProperties": {
        "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 1, "endIndex": max(filas, 2)},
        "properties": {"pixelSize": 28}, "fields": "pixelSize"}})

    # 4) cabecera: oscura, con la zona de compra en azul y la de venta en verde
    def cabecera_color(c0, c1, color):
        return {"repeatCell": {
            "range": rango(c0, c1, 0, 1),
            "cell": {"userEnteredFormat": {
                "backgroundColor": _rgb(color), "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",
                "wrapStrategy": "WRAP",
                "textFormat": {"foregroundColor": _rgb(BLANCO), "bold": True, "fontFamily": "Roboto", "fontSize": 10}}},
            "fields": "userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,wrapStrategy,textFormat)"}}
    req.append(cabecera_color(0, ncols, OSCURO))
    req.append(cabecera_color(col["Fecha compra"], col["Precio compra"] + 1, COMPRA))
    req.append(cabecera_color(col["Fecha venta"], col["Precio venta"] + 1, VENTA))
    req.append({"updateDimensionProperties": {
        "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 0, "endIndex": 1},
        "properties": {"pixelSize": 40}, "fields": "pixelSize"}})

    # 5) anchos de columna y columnas técnicas ocultas
    for nombre, ancho in ANCHOS.items():
        if nombre in col:
            req.append({"updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": col[nombre], "endIndex": col[nombre] + 1},
                "properties": {"pixelSize": ancho, "hiddenByUser": nombre in OCULTAS},
                "fields": "pixelSize,hiddenByUser"}})

    # 6) los euros y la Ref van aparte (peticiones_numeros) para que se apliquen aunque falle otra cosa
    for nombre in CENTRADAS:
        req.append({"repeatCell": {"range": columna(nombre),
                                   "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER"}},
                                   "fields": "userEnteredFormat.horizontalAlignment"}})
    req.append({"repeatCell": {"range": columna("Artículo"),
                               "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                               "fields": "userEnteredFormat.textFormat.bold"}})

    # 7) desplegable en Estado (por si lo cambias a mano)
    req.append({"setDataValidation": {
        "range": columna("Estado"),
        "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": e} for e in ESTADOS]},
                 "showCustomUi": True, "strict": False}}})

    # 8) colores condicionales: beneficio verde/rojo (van primero para que manden) y fila según estado
    reglas = [
        (columna("Beneficio"), {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "0"}]},
         {"backgroundColor": _rgb(POSITIVO_BG), "textFormat": {"foregroundColor": _rgb(POSITIVO_TXT), "bold": True}}),
        (columna("Beneficio"), {"type": "NUMBER_LESS", "values": [{"userEnteredValue": "0"}]},
         {"backgroundColor": _rgb(NEGATIVO_BG), "textFormat": {"foregroundColor": _rgb(NEGATIVO_TXT), "bold": True}}),
    ]
    c_estado = letra("Estado")
    for estado, color in ESTADOS.items():
        reglas.append((rango(), {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": f'=${c_estado}2="{estado}"'}]},
                       {"backgroundColor": _rgb(color)}))
    for i, (r, cond, fmt) in enumerate(reglas):
        req.append({"addConditionalFormatRule": {"index": i, "rule": {
            "ranges": [r], "booleanRule": {"condition": cond, "format": fmt}}}})

    # 9) línea bajo la cabecera y botones de filtro
    req.append({"updateBorders": {"range": rango(0, ncols, 0, 1),
                                  "bottom": {"style": "SOLID_MEDIUM", "color": _rgb(OSCURO)}}})
    req.append({"setBasicFilter": {"filter": {"range": rango(0, ncols, 0)}}})
    return req


def aplicar(ws, cabecera: list[str]) -> None:
    """Aplica el formato. Si algo falla, el bot sigue funcionando igual (solo se avisa en los logs)."""
    try:
        meta = ws.spreadsheet.fetch_sheet_metadata(
            params={"fields": "sheets(properties(sheetId),conditionalFormats)"})
        existentes = 0
        for hoja in meta.get("sheets", []):
            if hoja["properties"]["sheetId"] == ws.id:
                existentes = len(hoja.get("conditionalFormats", []))
    except Exception as e:  # noqa: BLE001
        log.warning("No se pudieron leer las reglas de formato: %s", e)
        existentes = 0
    # primero los euros (lo más importante), luego el resto del diseño, cada uno por su lado
    for nombre, reqs in (("euros", peticiones_numeros(ws.id, cabecera)),
                         ("diseño", peticiones(ws.id, cabecera, ws.row_count, existentes))):
        try:
            ws.spreadsheet.batch_update({"requests": reqs})
            log.info("Formato de la hoja aplicado (%s)", nombre)
        except Exception as e:  # noqa: BLE001
            log.warning("No se pudo aplicar el formato (%s): %s", nombre, e)
