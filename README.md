# Bot de Telegram: compras y ventas de Wallapop y Vinted

Le mandas un audio («he vendido en Vinted unas Nike talla 42 por 35 €, envío 3,50») y el bot:

1. Transcribe el audio con Whisper (OpenAI).
2. Saca los datos con GPT: compra/venta, plataforma, artículo, precio, envío, comisión, fecha, comprador/vendedor y notas. Entiende «ayer» o «el lunes», y varias operaciones en un mismo audio.
3. Te enseña lo que ha entendido con botones **✅ Guardar / ❌ Cancelar**.
4. Lo apunta en una hoja de Google Sheets, con una columna **Neto** (lo que ganas o gastas de verdad).

También acepta mensajes de texto.

## Stock y beneficio por artículo

- Cada **compra** recibe un número: **#1, #2, #3…** El bot te lo dice al guardarla.
- Al **vender**, di el número: *«He vendido la 7 en Vinted por 230, envío 3,50»*.
  Si no lo dices, el bot busca en tu stock lo que se parece y te deja elegir con botones.
- El bot te dice el **beneficio de ese artículo**: lo que te quedó de la venta (sin envío ni comisión) menos lo que te costó.
- **Lotes:** si compras una Switch con 3 juegos (#7) y vendes cosas por separado, enlaza cada venta a la #7 y el beneficio se va sumando.
- Las compras que ya tenías apuntadas reciben un número automáticamente.

| Comando | Qué hace |
|---|---|
| `/stock` | Lo que tienes sin vender, con su número y lo que te costó |
| `/beneficios` | Beneficio de cada artículo vendido este mes (`/beneficios 2026-09`, `/beneficios todo`) |
| `/resumen` | Ventas, compras, beneficio de artículos vendidos y valor del stock |
| `/ultimas` | Últimas 10 operaciones |
| `/deshacer` | Borra lo último que guardaste |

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

El bot crea solo la pestaña «Movimientos» con sus columnas.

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

## Columnas de la hoja

| Columna | Qué guarda |
|---|---|
| ID | Identificador interno (para /deshacer) |
| Fecha | Fecha de la operación (AAAA-MM-DD) |
| Tipo | compra / venta |
| Plataforma | Wallapop / Vinted / Otra |
| Artículo, Precio, Envío, Comisión | Lo que dijiste |
| Neto | Venta: precio − envío − comisión. Compra: −(precio + envío + comisión) |
| Contraparte, Notas | Datos extra |
| Registrado, Texto original | Cuándo se apuntó y la transcripción literal |
| Ref | Compra: su número. Venta: el número de la compra de la que sale |
| Estado | Solo en compras: en stock / vendido |
| Ingresos venta, Beneficio | Solo en compras vendidas: lo que sacaste y lo que ganaste |

Si cambias a mano la Ref de una venta, el bot recalcula los beneficios la próxima vez que guardes algo o uses `/stock`.

Puedes corregir a mano cualquier celda: `/resumen` lee siempre lo que haya en la hoja.

## Ajustes opcionales
- `AUTO_CONFIRM=true`: guarda sin preguntar; si se equivoca, usas `/deshacer`.
- `LLM_MODEL` / `TRANSCRIBE_MODEL`: para cambiar de modelo (por ejemplo `gpt-4o-mini-transcribe` para transcribir).
