"""Transcripción (Whisper) y extracción de datos (GPT) con OpenAI."""
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from openai import AsyncOpenAI

client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])

TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "whisper-1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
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
                        "tipo", "plataforma", "articulo", "precio", "fecha", "contraparte", "notas", "ref", "parcial",
                    ],
                    "properties": {
                        "tipo": {"type": "string", "enum": ["compra", "venta"]},
                        "plataforma": {"type": "string", "enum": ["Wallapop", "Vinted", "Otra"]},
                        "articulo": {"type": "string"},
                        "precio": {"type": "number"},
                        "fecha": {"type": "string"},
                        "contraparte": STR_O_NULL,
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
- plataforma: Wallapop, Vinted u Otra (si dice "walla" = Wallapop). Si no la dice, usa "Otra".
- articulo: descripción breve y clara (marca, modelo, talla si la dice).
- precio: importe en euros tal como lo dice el usuario. Ya incluye envío y comisiones: no sumes ni restes nada.
- fecha: formato AAAA-MM-DD. Interpreta "ayer", "el lunes", etc. respecto a hoy. Si no se dice, hoy.
- contraparte: nombre/usuario del comprador o vendedor si lo dice; si no, null.
- notas: cualquier otro detalle útil (estado, talla, lote...); si no, null.
- ref: SOLO en ventas, el número del artículo comprado que se vende (ver STOCK abajo).
  Si el usuario dice un número ("la 7", "la número 7", "la referencia 7", "#7"), pon ese número.
  Si no dice número pero la descripción encaja claramente con UN SOLO artículo del STOCK, pon su número.
  Si encajan varios, ninguno o tienes dudas, null. En compras, siempre null.
- parcial: SOLO en ventas. true si el usuario vende solo una parte de un lote y le queda algo por vender
  (p. ej. "vendo la Switch de la 7, me quedan los juegos", "he vendido uno de los juegos de la 7", "solo la consola").
  false si lo vende todo, si dice que es lo último que quedaba, o si no indica nada. En compras, false.
- Si falta el precio o no se entiende si es compra o venta, no inventes: deja "operaciones" vacío
  y escribe en "aclaracion" una pregunta corta. Si todo está claro, "aclaracion" = null.
- Si el mensaje no tiene nada que ver con compras/ventas, operaciones vacío y aclaracion explicando qué necesitas.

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
    ahora = datetime.now(TZ)
    r = await client.chat.completions.create(
        model=LLM_MODEL,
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
