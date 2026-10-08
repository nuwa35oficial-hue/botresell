# Bot de Telegram: compras y ventas de Wallapop y Vinted

Le mandas un audio («he vendido en Vinted unas Nike talla 42 por 35 €») y el bot:

1. Transcribe el audio con Whisper (OpenAI).
2. Saca los datos con GPT: compra/venta, artículo, precio, fecha, plataforma (si la dices; si no, «Indefinido», sin preguntarte) y notas. **El precio que dices es el final** (ya incluye envío y comisiones). Entiende «ayer» o «el lunes», y varias operaciones en un mismo audio.
3. Te enseña lo que ha entendido con botones **✅ Guardar / ❌ Cancelar**.
4. Lo apunta en Google Sheets con **una fila por artículo**: al vender, rellena la misma fila de la compra y calcula el beneficio.

También acepta mensajes de texto.

## Stock y beneficio por artículo

- Cada **compra** recibe un número: **#1, #2, #3…** El bot te lo dice al guardarla.
- Al **vender**, di el número: *«He vendido la 7 en Vinted por 230»*.
  Si no lo dices, el bot busca en tu stock lo que se parece y te deja elegir con botones.
- **Lotes con varias cosas:** al comprar, di lo que trae (*«Switch con Mario Kart, Zelda y 4 juegos más por 250»*; si no dices nombres, salen «Juego 1, Juego 2…»). En **Notas** queda *«Falta por vender: …»*. Al vender parte (*«he vendido la 7, la Switch con 2 juegos, por 150»*), el bot te enseña la lista con botones ✅/⬜ para marcar lo vendido, y actualiza Notas con lo que queda y un historial (*«Vendido 2026-10-09: … (150 €)»*). Cuando no queda nada, el lote pasa a «vendido». También puedes escribir a mano en Notas *«Falta por vender: a, b, c»* en un artículo antiguo y el bot lo usará.
- La venta **no crea una fila nueva**: se apunta en la fila de esa compra (fecha, plataforma y precio de venta, beneficio), que pasa a «vendido».
- El bot te dice el **beneficio de ese artículo**: precio de venta − precio de compra.
- Si vendes algo que nunca apuntaste como compra, se crea una fila «venta sin compra».
- **Lotes vendidos por partes:** si compras una Switch con 3 juegos (#7) y vendes primero la consola, dilo: *«vendo la Switch de la 7, me quedan los juegos»*. La fila queda en **«venta parcial»**, sigue en `/stock` y el bot te dice cuánto llevas recuperado. Con lo último que vendas (*«he vendido los juegos que me quedaban de la 7»*) pasa a **«vendido»** con el beneficio final. Si el bot no lo pilla bien, antes de guardar tienes el botón **🔁 queda algo por vender / ya está todo vendido**.
- La primera vez, el bot crea la pestaña **«Artículos»** y pasa ahí lo que tuvieras en «Movimientos» (la pestaña antigua no se toca; puedes borrarla cuando veas que todo está bien).

| Comando | Qué hace |
|---|---|
| `/stock` | Lo que tienes sin vender, con su número y lo que te costó |
| `/beneficios` | Beneficio de cada artículo vendido este mes (`/beneficios 2026-09`, `/beneficios todo`) |
| `/resumen` | Ventas, compras, beneficio de artículos vendidos y valor del stock |
| `/ultimas` | Últimos 10 artículos apuntados o modificados |
| `/deshacer` | Deshace lo último que guardaste (también devuelve a «en stock» una venta) |

---

## Configuración (unos 20 minutos, solo una vez)

### 1. Crear el bot en Telegram
1. En Telegram, abre **@BotFather** y escribe `/newbot`.
2. Elige un nombre y un usuario (tiene que acabar en `bot`).
3. Copia el **token**: es `TELEGRAM_BOT_TOKEN`.

### 2. Clave de OpenAI
1. Entra en https://platform.openai.com/api-keys y crea una clave: es `OPENAI_API_KEY`.
2. En *Billing*, añade algo de saldo (con 5 € tienes para muchos meses: cada audio cuesta una fracción de céntimo).

### 3. Google Sheets (cuenta de servicio)
1. Entra en https://console.cloud.google.com y crea un proyecto (por ejemplo «bot-ventas»).
2. En *APIs y servicios → Biblioteca*, activa **Google Sheets API** y **Google Drive API**.
3. En *APIs y servicios → Credenciales → Crear credenciales → Cuenta de servicio*, ponle un nombre y créala.
4. Entra en la cuenta de servicio y ve a *Claves → Agregar clave → JSON*. Se descarga un archivo `.json`.
5. Crea una hoja nueva en Google Sheets y **compártela** (botón Compartir) con el email de la cuenta de servicio (`...@...iam.gserviceaccount.com`) como **Editor**.
6. Copia el ID de la hoja de su URL: `https://docs.google.com/spreadsheets/d/`**`ESTE_ID`**`/edit`. Es `SPREADSHEET_ID`.

El bot crea solo la pestaña «Artículos» con sus columnas.

### 4. Tu ID de Telegram
Arranca el bot una primera vez y escríbele `/start`: te dirá tu ID. Ponlo en `ALLOWED_USER_IDS` para que **solo tú** puedas usarlo. Si no lo pones, cualquiera que encuentre el bot podría escribir en tu hoja.

---

## Desplegarlo en la nube (24 h)

### Opción A: Railway (la más sencilla)
1. Sube esta carpeta a un repositorio **privado** de GitHub. El `.gitignore` ya deja fuera `.env` y `credentials.json`.
2. En https://railway.app, ve a *New Project → Deploy from GitHub repo*. Detecta el `Dockerfile` solo.
3. En *Variables*, añade las de `.env.example`. En `GOOGLE_CREDENTIALS_JSON` pega **todo el contenido** del archivo JSON de Google.
4. Despliega. En los logs debe salir «Bot en marcha».

### Opción B: Render
Crea un **Background Worker** (no un Web Service) desde el repositorio, con entorno Docker, y añade las mismas variables.

### Opción C: VPS propio
```bash
docker build -t bot-ventas .
docker run -d --restart=always --env-file .env --name bot-ventas bot-ventas
```
(En el `.env`, pon `GOOGLE_CREDENTIALS_JSON` en una sola línea.)

### Probarlo antes en tu PC
```bash
pip install -r requirements.txt
cp .env.example .env        # rellénalo; deja credentials.json junto a bot.py
export $(grep -v '^#' .env | xargs) && python bot.py
```

> ⚠️ Ejecuta el bot en **un solo sitio a la vez**. Si lo tienes encendido en el PC y en la nube, Telegram da error de «Conflict».

---

## Columnas de la hoja (pestaña «Artículos», una fila por artículo)

| Columna | Qué guarda |
|---|---|
| ID | Identificador interno (para /deshacer) |
| Ref | Número del artículo (#1, #2…) |
| Estado | en stock / venta parcial / vendido / venta sin compra |
| Artículo | Descripción |
| Fecha, Plataforma y Precio compra | Datos de la compra (plataforma «Indefinido» si no la dices) |
| Fecha, Plataforma y Precio venta | Datos de la venta (si vendes un lote por partes, el precio se va sumando) |
| Beneficio | Precio venta − precio compra |
| Notas | Detalles extra (talla, estado, lote…) |
| Registrado, Actualizado, Textos | Cuándo se creó y se modificó la fila, y lo que dijiste en los audios |

### Aspecto de la hoja
Al arrancar, el bot le da formato a la pestaña «Artículos»:
- Cabecera fija, con la parte de **compra en azul** y la de **venta en verde**, y botones de filtro para ordenar y filtrar.
- Cada fila se colorea según su estado: **azul** en stock, **amarillo** venta parcial, **verde** vendido, **gris** venta sin compra.
- Beneficio en **verde** si ganas y en **rojo** si pierdes. Los precios salen en euros.
- Estado con desplegable, por si lo cambias a mano.
- Las columnas técnicas (ID, Registrado, Actualizado, Textos) quedan **ocultas**. Para verlas, pulsa las flechitas que aparecen entre las letras de las columnas.

Si alguna vez prefieres que no toque el formato, añade la variable `FORMAT_SHEET=false` en Railway. (Ojo: cada vez que arranca, el bot vuelve a poner sus colores y borra otras reglas de «formato condicional» de esa pestaña.)

Puedes corregir a mano cualquier celda (si cambias un precio, ajusta también el Beneficio): `/stock`, `/beneficios` y `/resumen` leen siempre lo que haya en la hoja.

## Ajustes opcionales
- `AUTO_CONFIRM=true`: guarda sin preguntar; si se equivoca, usas `/deshacer`.
- `TRANSCRIBE_MODEL`: modelo que pasa el audio a texto. Por defecto `gpt-4o-transcribe` (el que mejor entiende el español); si tu cuenta no lo tiene, el bot usa `whisper-1` solo.
- `VOCABULARIO`: palabras que dices mucho y que el bot oye mal (marcas, juegos, modelos…), separadas por comas. Ejemplo: `Pokémon Escarlata, Zelda Tears of the Kingdom, Steam Deck`. El bot ya conoce Wallapop, Vinted, Switch, PS5… y los nombres de lo que tienes en stock.
- `LLM_MODEL`: modelo que saca los datos del texto (por defecto `gpt-4o-mini`; si no encuentra nada, reintenta con `gpt-4o`).
- Si el bot oye mal un audio, toca la transcripción en el mensaje para copiarla, corrígela y mándala como texto.
