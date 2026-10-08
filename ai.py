"""Transcripción (Whisper) y extracción de datos (GPT) con OpenAI."""
import json
import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from openai import AsyncOpenAI

log = logging.getLogger("ia")
client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])

TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "whisper-1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_RESPALDO = os.getenv("LLM_FALLBACK_MODEL", "gpt-4o")
TZ = ZoneInfo(os.getenv("TZ", "Europe/Madrid"))

NUM_O_NULL = {"type": ["number", "null"]}
STR_O_NULL = {"type": ["string", "null"]}

SCHEMA = {
    "name": "operaciones",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["operaciones", "aclaracion"],
        "properties": {
            "operaciones": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "tipo", "plataforma", "articulo", "precio", "fecha", "notas", "ref", "parcial",
                    ],
                    "properties": {
                        "tipo": {"type": "string", "enum": ["compra", "venta"]},
                        "plataforma": {"type": "string", "enum": ["Wallapop", "Vinted", "Indefinido"]},
                        "articulo": {"type": "string"},
                        "precio": {"type": "number"},
                        "fecha": {"type": "string"},
                        "notas": STR_O_NULL,
                        "ref": {"type": ["integer", "null"]},
                        "parcial": {"type": "boolean"},
                    },
                },
            },
            "aclaracion": STR_O_NULL,
        },
    },
}

PROMPT = """Eres un asistente que registra compras y ventas de segunda mano en Wallapop y Vinted.
Hoy es {hoy} ({dia_semana}). Extrae TODAS las operaciones que el usuario menciona.

Reglas:
- tipo: "venta" si el usuario vende/ha vendido; "compra" si compra/ha comprado.
- plataforma: Wallapop o Vinted solo si el usuario lo dice ("walla" = Wallapop). Si no lo dice, "Indefinido".
- articulo: descripción breve y clara (marca, modelo, talla si la dice).
- precio: importe en euros tal como lo dice el usuario. Ya incluye envío y comisiones: no sumes ni restes nada.
- fecha: formato AAAA-MM-DD. Interpreta "ayer", "el lunes", etc. respecto a hoy. Si no se dice, hoy.
- notas: cualquier otro detalle útil (estado, talla, lote...); si no, null.
- ref: SOLO en ventas, el número del artículo comprado que se vende (ver STOCK abajo).
  Si el usuario dice un número ("la 7", "la número 7", "la referencia 7", "#7"), pon ese número.
  Si no dice número pero la descripción encaja claramente con UN SOLO artículo del STOCK, pon su número.
  Si encajan varios, ninguno o tienes dudas, null. En compras, siempre null.
- parcial: SOLO en ventas. true si el usuario vende solo una parte de un lote y le queda algo por vender
  (p. ej. "vendo la Switch de la 7, me quedan los juegos", "he vendido uno de los juegos de la 7", "solo la consola").
  false si lo vende todo, si dice que es lo último que quedaba, o si no indica nada. En compras, false.
- NUNCA preguntes por la plataforma, la fecha, el comprador ni el vendedor: si faltan, usa los valores por defecto.
- Solo si falta el precio o no se entiende si es compra o venta, no inventes: deja "operaciones" vacío
  y escribe en "aclaracion" una pregunta corta. Si todo está claro, "aclaracion" = null.
- Si el mensaje no tiene nada que ver con compras/ventas, operaciones vacío y aclaracion explicando qué necesitas.
- Si el usuario dice "he comprado", "compré", "pillé", "me he hecho con"... ES UNA COMPRA y hay que registrarla.
  Si dice "he vendido", "vendí", "me han comprado"... ES UNA VENTA. Ante la duda, registra la operación.

Ejemplos (entrada -> lo que hay que sacar):
- "he comprado una nintendo switch por 200 euros con dos juegos mario odyssey y mario kart 8"
  -> compra · Indefinido · articulo "Nintendo Switch + Mario Odyssey + Mario Kart 8" · precio 200 · notas "lote con 2 juegos"
- "compré en walla unas jordan talla 43 a 60 pavos" -> compra · Wallapop · "Jordan talla 43" · 60
- "he vendido la 3 por 50 en vinted" -> venta · Vinted · ref 3 · precio 50 · parcial false
- "vendo la switch de la 7 por 120, me quedan los juegos" -> venta · Indefinido · ref 7 · precio 120 · parcial true

STOCK (artículos comprados aún sin vender del todo; "venta parcial" = ya vendió parte del lote):
{stock}"""

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


async def transcribir(audio: bytes, nombre: str = "audio.ogg") -> str:
    r = await client.audio.transcriptions.create(
        model=TRANSCRIBE_MODEL,
        file=(nombre, audio),
        language="es",
    )
    return r.text.strip()


async def extraer(texto: str, stock: str = "") -> dict:
    """Saca las operaciones. Si la IA no encuentra nada en un mensaje que claramente es una compra/venta,
    lo reintenta con un modelo más potente y, como último recurso, con unas reglas sencillas."""
    datos = await _extraer_ia(texto, stock, LLM_MODEL)
    log.info("Texto: %r -> IA (%s): %s", texto, LLM_MODEL, datos)
    if datos.get("operaciones") or not parece_operacion(texto):
        return datos
    if LLM_RESPALDO and LLM_RESPALDO != LLM_MODEL:
        datos = await _extraer_ia(texto, stock, LLM_RESPALDO)
        log.info("Reintento con %s: %s", LLM_RESPALDO, datos)
        if datos.get("operaciones"):
            return datos
    op = extraer_basico(texto)
    if op:
        log.info("Usando reglas básicas: %s", op)
        return {"operaciones": [op], "aclaracion": None}
    return datos


VERBO_COMPRA = r"(compr[eéoa]|comprad[oa]|pill[eéoa]|pillad[oa])"
VERBO_VENTA = r"(vend[iíoe]|vendid[oa]|me han comprado)"
PRECIO = r"(\d+(?:[.,]\d{1,2})?)\s*(?:€|euros?|eur\b|pavos|napos)"


def parece_operacion(texto: str) -> bool:
    t = texto.lower()
    return bool(re.search(VERBO_COMPRA + "|" + VERBO_VENTA, t)) and bool(re.search(r"\d", t))


def extraer_basico(texto: str) -> dict | None:
    """Plan C sin IA: 'he comprado X por 200 euros' -> compra de X a 200 €."""
    t = texto.strip()
    tl = t.lower()
    es_venta = re.search(VERBO_VENTA, tl)
    es_compra = re.search(VERBO_COMPRA, tl)
    if not (es_venta or es_compra):
        return None
    m = (re.search(r"(?:\b(?:por|a)\s+)?" + PRECIO, tl)
         or re.search(r"\b(?:por|a)\s+(\d+(?:[.,]\d{1,2})?)", tl))
    if not m:
        return None
    precio = float(m.group(1).replace(",", "."))
    articulo = t[:m.start()] + " " + t[m.end():]
    verbo = VERBO_VENTA if es_venta else VERBO_COMPRA
    articulo = re.sub(r"(?i)^\s*(yo\s+)?(he|hemos|acabo de|me he)?\s*" + verbo + r"\w*\s*", "", articulo)
    articulo = re.sub(r"(?i)\b(en|por|de)\s+(wallapop|walla|vinted)\b", " ", articulo)
    articulo = re.sub(r"(?i)^\s*(un|una|unos|unas|el|la|los|las)\s+", "", articulo.strip())
    articulo = re.sub(r"\s{2,}", " ", articulo).strip(" ,.")
    plataforma = "Wallapop" if re.search(r"walla", tl) else "Vinted" if "vinted" in tl else "Indefinido"
    return {"tipo": "venta" if es_venta else "compra", "plataforma": plataforma,
            "articulo": articulo[:1].upper() + articulo[1:] if articulo else "Artículo sin descripción",
            "precio": precio, "fecha": datetime.now(TZ).strftime("%Y-%m-%d"), "notas": None,
            "ref": None, "parcial": False}


async def _extraer_ia(texto: str, stock: str, modelo: str) -> dict:
    ahora = datetime.now(TZ)
    r = await client.chat.completions.create(
        model=modelo,
        temperature=0,
        response_format={"type": "json_schema", "json_schema": SCHEMA},
        messages=[
            {"role": "system", "content": PROMPT.format(
                hoy=ahora.strftime("%Y-%m-%d"), dia_semana=DIAS[ahora.weekday()],
                stock=stock or "(vacío)")},
            {"role": "user", "content": texto},
        ],
    )
    return json.loads(r.choices[0].message.content)
