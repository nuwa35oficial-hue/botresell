"""Bot de Telegram: anota por voz (o texto) compras y ventas de Wallapop y Vinted en Google Sheets,
con número de stock por compra y beneficio por artículo."""
import asyncio
import html
import logging
import os
import re
import unicodedata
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
VACIAS = {"con", "por", "una", "uno", "unos", "unas", "los", "las", "del", "de", "el", "la", "y", "en", "para"}


def eur(x: float) -> str:
    return f"{x:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def eur_signo(x: float) -> str:
    return ("+" if x > 0 else "") + eur(x)


def autorizado(update: Update) -> bool:
    return not PERMITIDOS or (update.effective_user and update.effective_user.id in PERMITIDOS)


def _palabras(t: str) -> set[str]:
    t = unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()
    return {p for p in re.findall(r"[a-z0-9]+", t) if len(p) >= 3 and p not in VACIAS}


def candidatos(articulo: str, items: dict, maximo: int = 8) -> list[dict]:
    """Artículos en stock ordenados por parecido con la descripción de la venta."""
    stock = [it for it in items.values() if not it["vendido"]]
    clave = _palabras(articulo)
    puntuados = [(len(clave & _palabras(it["articulo"])), it) for it in stock]
    parecidos = [x for x in puntuados if x[0] > 0]
    lista = parecidos or puntuados
    lista.sort(key=lambda x: (-x[0], -x[1]["ref"]))
    return [it for _, it in lista[:maximo]]


def texto_stock(items: dict) -> str:
    stock = sorted((it for it in items.values() if not it["vendido"]), key=lambda it: it["ref"])
    return "\n".join(f"#{it['ref']} · {it['articulo']} ({it['plataforma']}, {it['fecha']}, coste {it['coste']} €"
                     + (f"; venta parcial, ya recuperado {it['ingresos']} €" if it["parcial"] else "") + ")"
                     + (f" · falta por vender: {', '.join(it['pendientes'])}" if it.get("pendientes") else "")
                     for it in stock[-150:])


def linea_lote(it: dict, parcial: bool, ingresos: float) -> str:
    """Cómo queda el artículo tras la venta: lote a medias o cerrado."""
    if parcial:
        falta = it["coste"] - ingresos
        estado = (f"faltan {eur(falta)} para cubrir el coste" if falta > 0
                  else f"ya ganas {eur_signo(-falta)}")
        return (f"\n   🟡 <b>Queda algo por vender</b>: sigue en /stock"
                f"\n   💶 Recuperado {eur(ingresos)} de {eur(it['coste'])} ({estado})")
    return f"\n   ✅ <b>Vendido todo</b>\n   📈 Beneficio: <b>{eur_signo(ingresos - it['coste'])}</b>"


def describir(op: dict, items: dict | None = None, ref_compra: int | None = None) -> str:
    cab = f"{EMOJI[op['tipo']]} <b>{op['tipo'].upper()}</b>"
    if ref_compra:
        cab += f" <b>#{ref_compra}</b>"
    plataforma = f" · {op['plataforma']}" if op.get("plataforma") not in (None, "", "Indefinido", "Otra") else ""
    linea = (f"{cab}{plataforma} · {op['fecha']}\n"
             f"   {html.escape(op['articulo'])} — <b>{eur(op['precio'])}</b>")
    if op.get("notas"):
        linea += f"\n   📝 {html.escape(op['notas'])}"
    if op["tipo"] == "compra" and len(op.get("contenido") or []) >= 2:
        linea += f"\n   🧩 Lote: {html.escape(', '.join(op['contenido']))}"
    if op.get("quedan") is not None and items is not None:
        vend = op.get("vendidos_lote") or []
        linea += f"\n   🧩 Vendes: <b>{html.escape(', '.join(vend)) if vend else '— (márcalo abajo)'}</b>"
        linea += f"\n   📦 Falta por vender: {html.escape(', '.join(op['quedan'])) if op['quedan'] else 'nada'}"
    if op["tipo"] == "venta" and items is not None:
        it = items.get(op.get("ref")) if op.get("ref") else None
        if it:
            ingresos = it["ingresos"] + op["precio"]
            linea += f"\n   ↪️ De la compra <b>#{it['ref']}</b> {html.escape(it['articulo'])} (coste {eur(it['coste'])})"
            if it["ingresos"]:
                linea += f"\n   ➕ Ya habías vendido parte de este lote por {eur(it['ingresos'])}"
            linea += linea_lote(it, op.get("parcial", False), ingresos)
        else:
            linea += "\n   ↪️ Sin compra asociada"
    return linea


# ---------- comandos ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await update.message.reply_html(
        "👋 Mándame un <b>audio</b> (o texto) con tus compras y ventas y las apunto en tu hoja.\n\n"
        "🛒 Cada <b>compra</b> recibe un número (#1, #2…).\n"
        "💰 Al <b>vender</b>, di el número (<i>«he vendido la 7 por 230 en Vinted»</i>) "
        "o descríbela y te pregunto cuál es. Te digo el beneficio de ese artículo.\n"
        "🧩 Si compras un lote, di lo que trae (<i>«Switch con Mario Kart, Zelda y 4 juegos más»</i>). "
        "Al vender parte, marcas lo vendido y en Notas queda lo que falta.\n\n"
        "Comandos:\n"
        "/stock — lo que tienes sin vender\n"
        "/beneficios — beneficio de cada artículo vendido este mes (o <code>/beneficios 2026</code>, <code>/beneficios todo</code>)\n"
        "/resumen — resumen del mes (o <code>/resumen 2026-09</code>, <code>/resumen todo</code>)\n"
        "/ultimas — últimos 10 artículos apuntados o modificados\n"
        "/deshacer — deshace lo último que guardaste\n\n"
        f"Tu ID de Telegram: <code>{uid}</code>"
    )


def _periodo(context) -> tuple[str, str]:
    arg = context.args[0] if context.args else datetime.now(TZ).strftime("%Y-%m")
    prefijo = "" if arg.lower() == "todo" else arg
    return prefijo, ("todo el histórico" if not prefijo else prefijo)


async def cmd_resumen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    prefijo, titulo = _periodo(context)
    r = await asyncio.to_thread(sheets.resumen, prefijo)
    plataformas = "\n".join(f"   {p}: {eur(v)}" for p, v in sorted(r["por_plataforma"].items())) or "   —"
    await update.message.reply_html(
        f"📊 <b>Resumen {titulo}</b>\n\n"
        f"💰 Ventas: {r['n_ventas']} → {eur(r['ventas'])}\n"
        f"🛒 Compras: {r['n_compras']} → {eur(r['compras'])}\n"
        f"💶 Caja (ventas − compras): {eur_signo(r['beneficio'])}\n\n"
        f"📈 <b>Beneficio de artículos vendidos: {eur_signo(r['beneficio_articulos'])}</b> "
        f"({r['articulos_vendidos']} artículos)\n"
        f"📦 En stock ahora: {r['en_stock']} artículos (costaron {eur(r['valor_stock'])})\n\n"
        f"Neto por plataforma:\n{plataformas}"
    )


async def cmd_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    items = await asyncio.to_thread(sheets.inventario)
    stock = sorted((it for it in items.values() if not it["vendido"]), key=lambda it: it["ref"])
    if not stock:
        await update.message.reply_text("📦 No tienes nada en stock.")
        return
    lineas = [f"<b>#{it['ref']}</b> {html.escape(it['articulo'])} · {eur(it['coste'])} · "
              f"{it['plataforma']} · {it['fecha']}"
              + (f"\n   🟡 venta parcial: ya recuperado {eur(it['ingresos'])}" if it["parcial"] else "")
              + (f"\n   📦 falta por vender: {html.escape(', '.join(it['pendientes']))}" if it.get("pendientes") else "")
              for it in stock]
    total = sum(max(0.0, it["coste"] - it["ingresos"]) for it in stock)
    texto = f"📦 <b>Stock ({len(stock)} artículos, {eur(total)} por recuperar)</b>\n\n" + "\n".join(lineas)
    for i in range(0, len(texto), 4000):
        await update.message.reply_html(texto[i:i + 4000])


async def cmd_beneficios(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    prefijo, titulo = _periodo(context)
    vendidos = await asyncio.to_thread(sheets.beneficios, prefijo)
    if not vendidos:
        await update.message.reply_text(f"No hay artículos vendidos en {titulo}.")
        return
    lineas = [f"<b>#{it['ref']}</b> {html.escape(it['articulo'])}\n"
              f"   {eur(it['coste'])} → {eur(it['ingresos'])} = <b>{eur_signo(it['beneficio'])}</b>"
              for it in vendidos]
    total = sum(it["beneficio"] for it in vendidos)
    texto = (f"📈 <b>Beneficios {titulo}</b>\n\n" + "\n".join(lineas) +
             f"\n\n<b>Total: {eur_signo(total)}</b> en {len(vendidos)} artículos")
    for i in range(0, len(texto), 4000):
        await update.message.reply_html(texto[i:i + 4000])


async def cmd_ultimas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    filas = await asyncio.to_thread(sheets.ultimas, 10)
    if not filas:
        await update.message.reply_text("Aún no hay nada apuntado.")
        return
    lineas = []
    for f in reversed(filas):
        ref = sheets._ref(f.get("Ref"))
        linea = f"{'#' + str(ref) + ' ' if ref else ''}<b>{html.escape(str(f.get('Artículo', '')))}</b> · {f.get('Estado', '')}"
        if f.get("Fecha compra"):
            linea += f"\n   🛒 {f['Fecha compra']} · {f.get('Plataforma compra', '')} · {eur(sheets._num(f.get('Precio compra')))}"
        if f.get("Fecha venta"):
            linea += f"\n   💰 {f['Fecha venta']} · {f.get('Plataforma venta', '')} · {eur(sheets._num(f.get('Precio venta')))}"
        if f.get("Estado") == sheets.VENDIDO:
            linea += f"\n   📈 {eur_signo(sheets._num(f.get('Beneficio')))}"
        lineas.append(linea)
    await update.message.reply_html("🧾 <b>Últimos artículos tocados</b>\n\n" + "\n\n".join(lineas))


async def cmd_deshacer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    cambios = context.user_data.get("ultimos_cambios")
    if not cambios:
        await update.message.reply_text("No tengo nada reciente que deshacer.")
        return
    await asyncio.to_thread(sheets.deshacer, cambios)
    context.user_data["ultimos_cambios"] = None
    await update.message.reply_text("↩️ Deshecho: la hoja ha vuelto a como estaba antes de lo último que guardaste.")


# ---------- flujo de una operación ----------

async def guardar_y_contar(context, pendiente: dict) -> str:
    cambios, items, refs = await asyncio.to_thread(sheets.guardar, pendiente["ops"], pendiente["texto"])
    context.user_data["ultimos_cambios"] = cambios
    bloques = []
    for op, ref in zip(pendiente["ops"], refs):
        if op["tipo"] == "compra":
            bloques.append(describir(op, ref_compra=ref))
        else:
            it = items.get(ref) if ref else None
            b = describir(op)
            if it:
                b += (f"\n   ↪️ Apuntada en la fila de la compra <b>#{it['ref']}</b> (coste {eur(it['coste'])})"
                      + linea_lote(it, it["parcial"], it["ingresos"]))
                if op.get("quedan") is not None:
                    b += (f"\n   📦 Falta por vender: <b>{html.escape(', '.join(op['quedan']))}</b>" if op["quedan"]
                          else "\n   🎉 Lote vendido entero")
            else:
                b += "\n   ↪️ Venta sin compra asociada (fila nueva)"
            bloques.append(b)
    return pendiente["cabecera"] + "✅ <b>Guardado</b>\n\n" + "\n\n".join(bloques) + "\n\n/deshacer si me he equivocado"


def preparar_lote(op: dict, pendientes: list[str]) -> None:
    """Decide qué cosas del lote se venden (según la IA, la primera vez) y calcula lo que queda."""
    if "sel" not in op:
        sel = set()
        for nombre in op.get("vendidos") or []:
            exacto = [j for j, p in enumerate(pendientes) if p.lower() == nombre.lower() and j not in sel]
            if exacto:
                sel.add(exacto[0])
                continue
            pal = _palabras(nombre)
            puntos = [(len(pal & _palabras(p)), j) for j, p in enumerate(pendientes) if j not in sel]
            mejor = max(puntos, default=(0, None))
            if mejor[0] > 0:
                sel.add(mejor[1])
        if not op.get("vendidos") and not op.get("parcial"):
            sel = set(range(len(pendientes)))  # «he vendido la 7» sin más: todo lo que quedaba
        op["sel"] = sorted(sel)
    op["vendidos_lote"] = [p for j, p in enumerate(pendientes) if j in op["sel"]]
    op["quedan"] = [p for j, p in enumerate(pendientes) if j not in op["sel"]]
    op["parcial"] = bool(op["quedan"])


async def siguiente_paso(context, clave: str, responder):
    """Pregunta qué compra se vende (si falta) o pide confirmación final."""
    pendiente = context.user_data["pendientes"][clave]
    ops, items = pendiente["ops"], pendiente["items"]

    sin_resolver = next((o for o in ops if o["tipo"] == "venta" and not o.get("ref") and not o.get("sin_ref")), None)
    if sin_resolver:
        opciones = candidatos(sin_resolver["articulo"], items)
        if opciones:
            filas = [[InlineKeyboardButton(f"#{it['ref']} {it['articulo'][:40]} ({it['coste']:g} €)",
                                           callback_data=f"v:{clave}:{it['ref']}")] for it in opciones]
            filas.append([InlineKeyboardButton("➖ No viene de ninguna compra apuntada", callback_data=f"v:{clave}:0")])
            filas.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"no:{clave}")])
            await responder(
                pendiente["cabecera"] + f"💰 Venta: <b>{html.escape(sin_resolver['articulo'])}</b> por "
                f"{eur(sin_resolver['precio'])}\n\n¿De qué compra sale?",
                InlineKeyboardMarkup(filas))
            return
        sin_resolver["sin_ref"] = True
        return await siguiente_paso(context, clave, responder)

    for o in ops:  # lotes con lista: qué se vende y qué queda
        it = items.get(o.get("ref")) if o["tipo"] == "venta" and o.get("ref") else None
        if it and it.get("pendientes"):
            preparar_lote(o, it["pendientes"])
        else:
            o.pop("quedan", None)
            o.pop("vendidos_lote", None)

    if AUTO_GUARDAR:
        context.user_data["pendientes"].pop(clave, None)
        await responder(await guardar_y_contar(context, pendiente), None)
        return

    resumen_ops = "\n\n".join(describir(o, items) for o in ops)
    aviso = f"\n\n⚠️ {html.escape(pendiente['aclaracion'])}" if pendiente.get("aclaracion") else ""
    filas = [[
        InlineKeyboardButton("✅ Guardar", callback_data=f"ok:{clave}"),
        InlineKeyboardButton("❌ Cancelar", callback_data=f"no:{clave}"),
    ]]
    for i, o in enumerate(ops):
        if o.get("quedan") is not None:  # lote con lista: un botón por cosa para marcar/desmarcar
            pend = items[o["ref"]]["pendientes"]
            botones_lote = [InlineKeyboardButton(("✅ " if j in o["sel"] else "⬜ ") + p[:28],
                                                 callback_data=f"c:{clave}:{i}:{j}") for j, p in enumerate(pend)]
            filas += [botones_lote[k:k + 2] for k in range(0, len(botones_lote), 2)]
            if not o["sel"]:
                aviso += "\n\n👇 Marca abajo lo que has vendido de este lote."
            continue
        if o["tipo"] == "venta" and o.get("ref"):  # permite corregir si el lote queda a medias o se cierra
            texto_boton = ("🔁 #{}: no, ya está todo vendido" if o.get("parcial")
                           else "🔁 #{}: queda algo por vender").format(o["ref"])
            filas.append([InlineKeyboardButton(texto_boton, callback_data=f"p:{clave}:{i}")])
    filas.append(filas.pop(0))  # Guardar / Cancelar al final, debajo de lo que se puede marcar
    botones = InlineKeyboardMarkup(filas)
    await responder(pendiente["cabecera"] + resumen_ops + aviso + "\n\n¿Lo guardo?", botones)


async def procesar(update: Update, context: ContextTypes.DEFAULT_TYPE, texto: str, cabecera: str = ""):
    items = await asyncio.to_thread(sheets.inventario)
    datos = await ai.extraer(texto, texto_stock(items))
    ops = datos.get("operaciones") or []
    if not ops:
        await update.message.reply_html(
            cabecera + "🤔 " + html.escape(datos.get("aclaracion") or "No he encontrado ninguna compra o venta."))
        return
    for op in ops:
        if op["tipo"] == "compra" or op.get("ref") not in items:
            op["ref"] = None  # descarta números inventados o de compras que no existen

    clave = uuid.uuid4().hex[:10]
    context.user_data.setdefault("pendientes", {})[clave] = {
        "ops": ops, "texto": texto, "cabecera": cabecera, "items": items, "aclaracion": datos.get("aclaracion"),
    }

    async def responder(txt, markup):
        await update.message.reply_html(txt, reply_markup=markup)

    await siguiente_paso(context, clave, responder)


async def on_voz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return
    media = update.message.voice or update.message.audio
    await update.message.chat.send_action("typing")
    archivo = await media.get_file()
    audio = bytes(await archivo.download_as_bytearray())
    nombre = "audio.ogg" if update.message.voice else (getattr(media, "file_name", None) or "audio.mp3")
    try:
        items = await asyncio.to_thread(sheets.inventario)
        nombres = [it["articulo"] for it in sorted(items.values(), key=lambda it: -it["ref"])
                   if not it["vendido"]][:30]
    except Exception:  # noqa: BLE001  (si falla la hoja, se transcribe igual)
        nombres = []
    texto = await ai.transcribir(audio, nombre, nombres)
    if not texto:
        await update.message.reply_text("No he entendido el audio, ¿lo repites?")
        return
    cabecera = (f"🎙️ <code>{html.escape(texto)}</code>\n"
                f"<i>¿Lo he oído mal? Toca el texto para copiarlo, corrígelo y mándamelo escrito.</i>\n\n")
    await procesar(update, context, texto, cabecera=cabecera)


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
    partes = q.data.split(":")
    accion, clave = partes[0], partes[1]
    pendientes = context.user_data.get("pendientes", {})
    pendiente = pendientes.get(clave)
    if not pendiente:
        await q.answer("Esto ya no está pendiente.")
        await q.edit_message_reply_markup(None)
        return

    async def responder(txt, markup):
        await q.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=markup)

    if accion == "no":
        pendientes.pop(clave, None)
        await q.answer("Cancelado")
        await q.edit_message_text(pendiente["cabecera"] + "❌ Cancelado", parse_mode=ParseMode.HTML)
        return

    if accion == "v":
        ref = int(partes[2])
        op = next(o for o in pendiente["ops"] if o["tipo"] == "venta" and not o.get("ref") and not o.get("sin_ref"))
        if ref:
            op["ref"] = ref
        else:
            op["sin_ref"] = True
        await q.answer()
        await siguiente_paso(context, clave, responder)
        return

    if accion == "c":
        op = pendiente["ops"][int(partes[2])]
        j = int(partes[3])
        op["sel"] = sorted(set(op.get("sel", [])) ^ {j})
        await q.answer()
        await siguiente_paso(context, clave, responder)
        return

    if accion == "p":
        op = pendiente["ops"][int(partes[2])]
        op["parcial"] = not op.get("parcial", False)
        await q.answer()
        await siguiente_paso(context, clave, responder)
        return

    if accion == "ok":
        pendientes.pop(clave, None)
        await q.answer("Guardando…")
        await responder(await guardar_y_contar(context, pendiente), None)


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
    app.add_handler(CommandHandler("stock", cmd_stock))
    app.add_handler(CommandHandler("beneficios", cmd_beneficios))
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
