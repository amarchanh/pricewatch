# PriceWatch

Monitor de precios para artículos de Uniqlo (y, opcionalmente, de cualquier
otra tienda online) con una talla/variante concreta. Avisa cuando el precio
cae por debajo del umbral que definas, por push al móvil y/o notificación
nativa de macOS. Sin dependencias externas: solo Python 3 (biblioteca
estándar), igual que Panel.

## Por qué existe

Uniqlo no tiene ninguna función de aviso por bajada de precio: el botón
"Notificarme" de la lista de deseos solo avisa cuando un artículo agotado
**vuelve a haber stock**, nada relacionado con el precio. Esto lo sustituye.

## Cómo funciona

`check_prices.py` lee `config.json`, comprueba el precio actual de cada
artículo y, si es igual o menor que su `target_price`, envía un aviso.
No vuelve a avisar del mismo artículo hasta que el precio suba de nuevo por
encima del objetivo (para no repetir el aviso en cada comprobación).

- **Uniqlo**: el precio se lee directamente del HTML que sirve el
  servidor (bloque `window.__PRELOADED_STATE__`), sin necesidad de
  navegador. Es rápido y ligero, pero si Uniqlo rediseña la web puede
  dejar de funcionar — si eso pasa, el log lo dirá claramente.
- **Otras tiendas**: intenta extraer el precio de datos estructurados
  estándar (JSON-LD `schema.org/Product` o metaetiquetas Open Graph de
  precio), que usan la mayoría de tiendas modernas. Si una tienda en
  concreto no funciona así, se le puede añadir un `price_regex` manual
  (ver más abajo).

## Primer uso

1. **Prueba manual** (desde el Terminal de tu Mac, no desde este entorno):

   ```bash
   cd "<carpeta-de-PriceWatch>"
   python3 check_prices.py -v
   ```

   Debería listar los 6 artículos de tu wishlist actual con su precio.
   Si ves errores de conexión (403, timeout...) puede que Uniqlo esté
   bloqueando la petición por no parecer un navegador real; avísame y lo
   ajustamos (por ejemplo, cambiando la frecuencia o añadiendo más
   cabeceras).

2. **Configura el aviso push (ntfy.io)**:
   - Instala la app **ntfy** gratuita: [iOS](https://apps.apple.com/app/ntfy/id1625396347) / [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy)
   - Dentro de la app, suscríbete al tema: `<tu-tema-ntfy>`
   - No hace falta cuenta ni configuración adicional. Ese nombre de tema
     actúa como "contraseña": cualquiera que lo conozca podría suscribirse,
     así que no lo compartas públicamente. Si prefieres cambiarlo, edita
     `ntfy_topic` en `config.json` y vuelve a suscribirte en la app.

3. **Instala la comprobación automática (dos veces al día, 09:00 y 21:00)**:

   ```bash
   cp "<carpeta-de-PriceWatch>/com.antonio.pricewatch.plist" ~/Library/LaunchAgents/
   launchctl load -w ~/Library/LaunchAgents/com.antonio.pricewatch.plist
   ```

   Para comprobar que quedó cargado: `launchctl list | grep pricewatch`

   Nota: si el Mac mini está dormido a la hora programada, launchd
   ejecutará la comprobación en cuanto se despierte, no la salta sin más
   (pero si estuviera completamente apagado, esa comprobación sí se
   perderá).

## Añadir artículos nuevos (de Uniqlo o de cualquier otra web)

```bash
cd "<carpeta-de-PriceWatch>"
python3 add_item.py
```

Te pedirá la URL, un nombre y el precio objetivo:

- Si es un enlace de Uniqlo **con la talla y el color ya seleccionados**
  en la propia URL (así son los que copias desde la ficha de producto o
  desde tu lista de deseos), detecta automáticamente talla/color/producto.
- Si es de otra tienda, se guarda en modo genérico. Pruébalo con
  `python3 check_prices.py -v`; si no consigue extraer el precio, edita
  a mano ese artículo en `config.json` y añade un campo `"price_regex"`
  con una expresión regular que capture el precio en el HTML de esa
  página (un grupo de captura con el número, p. ej. `"price_regex":
  "precio-actual\">([0-9,.]+)\\s*€"`).

## Añadir, editar o eliminar artículos desde el panel

Además de `add_item.py` por terminal, hay un panel web local para
gestionar la lista con formulario y botones.

**Arranque automático (recomendado):** igual que la comprobación de
precios, el panel puede quedar siempre disponible en
`http://127.0.0.1:8765/` desde que enciendes el Mac:

```bash
cp "<carpeta-de-PriceWatch>/com.antonio.pricewatch-server.plist" ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.antonio.pricewatch-server.plist
launchctl enable gui/$(id -u)/com.antonio.pricewatch-server
launchctl kickstart -k gui/$(id -u)/com.antonio.pricewatch-server
```

(Se usa `bootstrap` en vez del `load` clásico porque en macOS moderno
`load` falla a veces con `Input/output error` sin más explicación,
sobre todo con `RunAtLoad`; `bootstrap` es el reemplazo recomendado por
Apple y da errores más claros si algo falla.)

Comprobar que está corriendo: `launchctl list | grep pricewatch-server`
(o simplemente abre `http://127.0.0.1:8765/` en el navegador). Con
`KeepAlive`, si el proceso se cae se reinicia solo. No abre el
navegador automáticamente al arrancar así (usa `--no-open`), para no
abrir pestañas por sorpresa cada vez que enciendes el Mac.

**Arranque manual, en segundo plano (sin bloquear la terminal):**

```bash
cd "<carpeta-de-PriceWatch>"
./start_server.sh          # arranca en el puerto 8765 y te devuelve la terminal
./start_server.sh 8766     # o en otro puerto si lo prefieres
./stop_server.sh           # para pararlo
```

`start_server.sh` no duplica el proceso si ya está corriendo, y guarda
su log en `logs/server.out.log` / `logs/server.err.log`. Dura hasta que
lo pares o reinicies el Mac (no sobrevive a un reinicio; para eso hace
falta el arranque automático de arriba).

**Arranque manual, en primer plano** (la terminal se queda ocupada
mostrando el log en vivo, útil para depurar):

```bash
cd "<carpeta-de-PriceWatch>"
python3 server.py
```

Este sí abre automáticamente `http://127.0.0.1:8765/` en el navegador
(si no, ábrelo a mano). Desde ahí puedes:

- **Añadir**: pega la URL del producto (con talla/color ya seleccionados
  si es de Uniqlo), ponle un nombre y el precio objetivo.
- **Actualizar precios ahora**: el botón de arriba consulta en ese momento
  la web de cada artículo activo (tarda unos segundos), actualiza la tabla
  y, si algún precio está en objetivo y aún no se había avisado, envía
  el aviso igual que la comprobación programada.
- **Editar el precio objetivo**: el propio campo "Objetivo" de cada fila
  es editable — cambia el número y pulsa "Guardar".
- **Eliminar**: botón "Eliminar" en cada fila (pide confirmación).

Cada acción muestra un aviso de confirmación arriba del todo.

Los cambios se guardan directamente en `config.json` (y `dashboard.html`
se actualiza al momento). El servidor solo escucha en este mismo Mac
(127.0.0.1), nadie más en la red puede acceder. No hace falta tenerlo
arrancado para que las comprobaciones programadas sigan funcionando —
solo lo necesitas mientras gestionas la lista. Páralo con Ctrl+C en el
Terminal cuando termines.

## Avisos, histórico de precios y comprobación automática

**Qué avisa.** Hay dos tipos de aviso, por móvil (ntfy) y por macOS:

- **Objetivo alcanzado:** el precio es igual o menor que tu precio objetivo (prioridad alta en ntfy).
- **Bajada de precio:** el precio cae un X % respecto al precio *habitual* del artículo o respecto a la comprobación anterior, aunque no llegue al objetivo. X es 10 por defecto; se cambia en la tarjeta «Avisos» del panel (0 lo desactiva) o por artículo con `"drop_percent"` en `config.json`. Tras un aviso de bajada no se repite hasta que baje otro 5 % más o el precio vuelva a subir.

Si un artículo cumple las dos condiciones a la vez, llega un único aviso con ambos datos.

**Histórico.** `state.json` guarda por artículo los tramos de precio (`history`: precio, desde, hasta; máx. 300). El **precio habitual** es aquel en el que el artículo ha pasado más tiempo. El panel muestra una minigráfica con el habitual y el mínimo, y un tooltip con los últimos cambios; el estado pasa a «↓ −X % vs habitual» cuando hay bajada.

**Entrega fiable.** Los marcadores anti-repetición solo se guardan si algún canal confirma la entrega; si falla (sin red, ntfy caído…), se reintenta en la siguiente comprobación y queda anotado en `logs/pricewatch.log`. Pruébalo con el botón «Enviar notificación de prueba» del panel o con `python3 check_prices.py --test-notify`.

Notas del canal macOS: sale desde `osascript`, así que la primera vez hay que permitir las notificaciones de «Editor de Scripts» (Ajustes del Sistema → Notificaciones) y, si lanzas el servidor desde Terminal, el permiso de Automatización que pida macOS. El tema de ntfy.sh es público para quien lo conozca: el sufijo aleatorio de `ntfy_topic` es la única protección, no lo compartas.

**Comprobación automática.** La hace el propio servidor del panel (sin launchd ni procesos extra) a las 09:00 y 21:00 (`"schedule": ["09:00", "21:00"]` en `config.json` para cambiarlo). Si el Mac estaba dormido o el servidor apagado a esa hora, se recupera en cuanto vuelva. Mientras el servidor no esté en marcha no se comprueba nada. Si usas también el `.plist` de launchd de las comprobaciones, se ejecutarían dos veces: usa uno solo.

El mensaje de resultado de «Actualizar precios ahora» ya no viaja por la URL ni por la cabecera `Location`: el servidor lo guarda y se muestra una sola vez al volver al panel. El logo/título de PriceWatch recarga la página.

## Publicar el panel en GitHub Pages (cifrado)

GitHub Pages solo sirve archivos estáticos y el repositorio es público, así que **un login que compara usuario y contraseña en JavaScript no protege nada**, aunque se ofusquen: los datos estarían en la página para quien mire el código. Por eso el panel se **cifra** y no se protege con una contraseña «de adorno»:

- `site_builder.py` deriva una clave de **usuario + contraseña** (PBKDF2-SHA256, 600 000 iteraciones) y cifra el panel de solo lectura con AES-256-CTR + HMAC-SHA256. Solo usa la biblioteca estándar de Python.
- En el repositorio solo hay texto cifrado y una sal aleatoria (`docs/index.html`): ni el usuario, ni la contraseña, ni ningún hash que comparar. Sin las credenciales correctas el navegador no puede descifrar nada; con ellas, la propia página descifra y muestra el panel. Nada se envía a ningún servidor.
- No se publica `config.json`, `state.json`, los logs ni el tema de ntfy (`.gitignore` + comprobaciones de `publish.sh`, que aborta si algo privado fuese a subirse).

**Publicar o actualizar** (desde la carpeta del proyecto, en tu Mac):

```bash
./publish.sh               # pide usuario y contraseña, cifra, hace commit y push
./publish.sh --remember    # además guarda la CLAVE derivada (no la contraseña) en .site_key
                           # (ignorado por git, permisos 600) y ya no pregunta más
python3 site_builder.py --forget   # borra .site_key
```

La primera vez crea el repositorio público `amarchanh/pricewatch` y activa Pages (rama `main`, carpeta `/docs`); necesita GitHub CLI (`brew install gh` y `gh auth login`). Sin `gh`, el script te guía para crearlo a mano. El panel queda en `https://amarchanh.github.io/pricewatch/`.

**Importante sobre la seguridad.** El texto cifrado es público, así que cualquiera puede intentar adivinar la contraseña *sin conexión*. La protección real es la longitud de la contraseña: usa una frase larga (el script exige 12 caracteres o más). Si cambias la contraseña, vuelve a ejecutar `./publish.sh` (sin `.site_key`). La página es de solo lectura: añadir, editar o actualizar artículos sigue haciéndose en el panel local, y luego se republica.

## Webs que bloquean a Python (Cloudflare) · extensión de Chrome

Algunas tiendas (p. ej. motocard.com) están detrás de Cloudflare y responden a Python con un reto («Just a moment…» / «Attention Required!») aunque tu Chrome entre sin problema. Ni `curl` ni Chrome headless lo superan, así que esos sitios los actualiza **tu propio Chrome** mediante una extensión mínima (`chrome_extension/`).

**Cómo funciona**

1. `check_prices.py` descarga con `urllib`. Si una web da 403/429/503 dos veces, la anota en `browser_hosts.json` y **no vuelve a tocarla desde Python** (insistir solo empeora el bloqueo). `motocard.com` ya viene anotada.
2. La extensión pregunta cada minuto al panel (`127.0.0.1:8765/api/jobs`) qué artículos de esos sitios hay que actualizar: los que llevan más de 10 h sin dato o los que pides con el botón «Actualizar precios ahora».
3. Para cada uno descarga la página con tu Chrome (tus cookies, huella real); si hubiera reto, abre la pestaña un momento en segundo plano. Le pasa el HTML al panel, que extrae el precio y envía los avisos igual que con Uniqlo.
4. Si el panel está apagado o Chrome cerrado, no hace nada; al volver, actualiza lo pendiente. El panel solo acepta esas peticiones si llevan el origen de una extensión de Chrome (una web cualquiera no puede falsificarlo).

**Instalación (una vez)**

1. En Chrome abre `chrome://extensions` y activa «Modo desarrollador» (arriba a la derecha).
2. Pulsa «Cargar descomprimida» y elige la carpeta `chrome_extension` de PriceWatch.
3. Acepta los permisos (acceso a `127.0.0.1:8765` y a las tiendas).

Para delegar otra tienda a mano, añade su host a `browser_hosts.json` (p. ej. `["www.motocard.com", "www.otra.com"]`); para devolverla a Python, quítalo de la lista.

El panel recarga `check_prices.py` en cada «Actualizar precios ahora», pero los cambios de `server.py` requieren `./stop_server.sh && ./start_server.sh`.

Diagnóstico de una URL con Python: `python3 check_prices.py --probe "<url>"`.

## Ajustar precios objetivo o desactivar un artículo

Edita `config.json` a mano:

- `target_price`: precio a partir del cual avisa (igual o menos).
- `active`: ponlo en `false` para dejar de vigilar un artículo sin
  borrarlo.

## Archivos

- `check_prices.py` — script principal (lo ejecuta launchd)
- `add_item.py` — asistente para añadir artículos
- `config.json` — tus artículos vigilados y ajustes de notificación
- `state.json` — se genera solo; último precio, histórico de precios y marcadores de aviso
- `last_auto_run.json`, `browser_refresh.json`, `browser_hosts.json` — control de la comprobación automática y de la extensión de Chrome
- `logs/pricewatch.log` — historial de cada comprobación
- `com.antonio.pricewatch.plist` (local, no va al repositorio) — trabajo de launchd para las comprobaciones de precio (9:00 y 21:00)
- `com.antonio.pricewatch-server.plist` (local, no va al repositorio) — trabajo de launchd para el panel web, siempre disponible (pendiente de depurar un error de carga)
- `start_server.sh` / `stop_server.sh` — arrancar/parar el panel en segundo plano sin usar launchd

## Ver el estado (panel)

Cada vez que se ejecuta la comprobación (manual o por launchd) se regenera
`dashboard.html`: una tabla con todos los artículos, su precio actual,
el objetivo, si está en oferta y cuándo se comprobó por última vez.
Ábrelo con doble clic o desde el Terminal:

```bash
open "<carpeta-de-PriceWatch>/dashboard.html"
```

Si quieres verlo actualizado sin esperar a la próxima comprobación
programada pero sin gastar peticiones de más, puedes regenerarlo solo con
los últimos datos guardados (no vuelve a consultar Uniqlo):

```bash
python3 check_prices.py --report
```

## Desinstalar

```bash
launchctl unload ~/Library/LaunchAgents/com.antonio.pricewatch.plist
rm ~/Library/LaunchAgents/com.antonio.pricewatch.plist

# si también instalaste el panel con arranque automático:
launchctl bootout gui/$(id -u)/com.antonio.pricewatch-server
rm ~/Library/LaunchAgents/com.antonio.pricewatch-server.plist
```
