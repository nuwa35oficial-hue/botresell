"""Bot de Telegram: anota por voz (o texto) compras y ventas de Wallapop y Vinted en Google Sheets."""
import asyncio
import html
import logging
import os
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters,
)

import ai
import sheets

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

TZ = ZoneInfo(os.getenv("TZ", "Europe/Madrid"))
PERMITIDOS = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
AUTO_GUARDAR = os.getenv("AUTO_CONFIRM", "false").lower() in ("1", "true", "si", "sí", "yes")
EMOJI = {"compra": "🛒", "venta": "💰"}


def eur(x: float) -> str:
    return f"{x:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def autorizado(update: Update) -> bool:
    return not PERMITIDOS or (update.effective_user and update.effective_user.id in PERMITIDOS)


def describir(op: dict) -> str:
    linea = (f"{EMOJI[op['tipo']]} <b>{op['tipo'].upper()}</b> · {op['plataforma']} · {op['fecha']}\n"
             f"   {html.escape(op['articulo'])} — <b>{eur(op['precio'])}</b>")
    extras = []
    if op.get("envio"):
        extras.append(f"envío {eur(op['envio'])}")
    if op.get("comision"):
        extras.append(f"comisión {eur(op['comision'])}")
    if extras:
        linea += f" ({', '.join(extras)})"
    linea += f"\n   Neto: {eur(sheets.neto(op))}"
    if op.get("contraparte"):
        linea += f" · {html.escape(op['contraparte'])}"
    if op.get("notas"):
        linea += f"\n   📝 {html.escape(op['notas'])}"
    return linea


# ---------- comandos ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await update.message.reply_html(
        "👋 Mándame un <b>audio</b> (o texto) con tus compras y ventas y las apunto en tu hoja.\n\n"
        "Ejemplos:\n"
        "• <i>«He vendido en Vinted unas Nike Air talla 42 por 35 euros, envío 3,50»</i>\n"
        "• <i>«Ayer compré en Wallapop un iPhone 12 por 180»</i>\n\n"
        "Comandos:\n"
        "/resumen — resumen del mes (o <code>/resumen 2026-09</code>, <code>/resumen 2026</code>, <code>/resumen todo</code>)\n"
        "/ultimas — últimas 10 operaciones\n"
        "/deshacer — borra lo último que guardaste\n\n"
        f"Tu ID de Telegram: <code>{uid}</code>"
    )


async def cmd_resumen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    arg = context.args[0] if context.args else datetime.now(TZ).strftime("%Y-%m")
    prefijo = "" if arg.lower() == "todo" else arg
    r = await asyncio.to_thread(sheets.resumen, prefijo)
    titulo = "todo el histórico" if not prefijo else prefijo
    plataformas = "\n".join(f"   {p}: {eur(v)}" for p, v in sorted(r["por_plataforma"].items())) or "   —"
    await update.message.reply_html(
        f"📊 <b>Resumen {titulo}</b>\n\n"
        f"💰 Ventas: {r['n_ventas']} → {eur(r['ventas'])}\n"
        f"🛒 Compras: {r['n_compras']} → {eur(r['compras'])}\n"
        f"📈 <b>Beneficio: {eur(r['beneficio'])}</b>\n\n"
        f"Neto por plataforma:\n{plataformas}"
    )


async def cmd_ultimas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    filas = await asyncio.to_thread(sheets.ultimas, 10)
    if not filas:
        await update.message.reply_text("Aún no hay operaciones.")
        return
    lineas = [f"{EMOJI.get(f['Tipo'], '•')} {f['Fecha']} · {f['Plataforma']} · "
              f"{html.escape(str(f['Artículo']))} · {eur(sheets._num(f['Neto']))}" for f in filas]
    await update.message.reply_html("🧾 <b>Últimas operaciones</b>\n\n" + "\n".join(lineas))


async def cmd_deshacer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    ids = context.user_data.get("ultimos_ids")
    if not ids:
        await update.message.reply_text("No tengo nada reciente que deshacer.")
        return
    n = await asyncio.to_thread(sheets.borrar, ids)
    context.user_data["ultimos_ids"] = None
    await update.message.reply_text(f"↩️ Borradas {n} operación(es).")


# ---------- mensajes ----------

async def procesar(update: Update, context: ContextTypes.DEFAULT_TYPE, texto: str, cabecera: str = ""):
    datos = await ai.extraer(texto)
    ops = datos.get("operaciones") or []
    if not ops:
        await update.message.reply_html(
            cabecera + "🤔 " + html.escape(datos.get("aclaracion") or "No he encontrado ninguna compra o venta."))
        return

    resumen_ops = "\n\n".join(describir(o) for o in ops)
    if AUTO_GUARDAR:
        ids = await asyncio.to_thread(sheets.guardar, ops, texto)
        context.user_data["ultimos_ids"] = ids
        await update.message.reply_html(cabecera + "✅ Guardado:\n\n" + resumen_ops + "\n\n/deshacer si me he equivocado")
        return

    clave = uuid.uuid4().hex[:10]
    context.user_data.setdefault("pendientes", {})[clave] = {"ops": ops, "texto": texto}
    botones = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Guardar", callback_data=f"ok:{clave}"),
        InlineKeyboardButton("❌ Cancelar", callback_data=f"no:{clave}"),
    ]])
    aviso = ""
    if datos.get("aclaracion"):
        aviso = "\n\n⚠️ " + html.escape(datos["aclaracion"])
    await update.message.reply_html(cabecera + resumen_ops + aviso + "\n\n¿Lo guardo?", reply_markup=botones)


async def on_voz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    media = update.message.voice or update.message.audio
    await update.message.chat.send_action("typing")
    archivo = await media.get_file()
    audio = bytes(await archivo.download_as_bytearray())
    nombre = "audio.ogg" if update.message.voice else (getattr(media, "file_name", None) or "audio.mp3")
    texto = await ai.transcribir(audio, nombre)
    if not texto:
        await update.message.reply_text("No he entendido el audio, ¿lo repites?")
        return
    await procesar(update, context, texto, cabecera=f"🎙️ <i>{html.escape(texto)}</i>\n\n")


async def on_texto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    await update.message.chat.send_action("typing")
    await procesar(update, context, update.message.text)


async def on_boton(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not autorizado(update):
        await q.answer()
        return
    accion, clave = q.data.split(":", 1)
    pendiente = context.user_data.get("pendientes", {}).pop(clave, None)
    if not pendiente:
        await q.answer("Esto ya no está pendiente.")
        await q.edit_message_reply_markup(None)
        return
    original = q.message.text_html
    if accion == "no":
        await q.answer("Cancelado")
        await q.edit_message_text(original.rsplit("\n\n", 1)[0] + "\n\n❌ Cancelado", parse_mode=ParseMode.HTML)
        return
    ids = await asyncio.to_thread(sheets.guardar, pendiente["ops"], pendiente["texto"])
    context.user_data["ultimos_ids"] = ids
    await q.answer("Guardado")
    await q.edit_message_text(original.rsplit("\n\n", 1)[0] + "\n\n✅ Guardado en la hoja", parse_mode=ParseMode.HTML)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Error procesando update", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(f"⚠️ Ha fallado algo: {context.error}")


def main():
    if not PERMITIDOS:
        log.warning("ALLOWED_USER_IDS vacío: CUALQUIERA podría usar el bot. Pon tu ID cuanto antes.")
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).build()
    app.add_handler(CommandHandler(["start", "help", "ayuda"], start))
    app.add_handler(CommandHandler("resumen", cmd_resumen))
    app.add_handler(CommandHandler("ultimas", cmd_ultimas))
    app.add_handler(CommandHandler("deshacer", cmd_deshacer))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voz))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_texto))
    app.add_handler(CallbackQueryHandler(on_boton))
    app.add_error_handler(on_error)
    log.info("Bot en marcha")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
