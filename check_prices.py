#!/usr/bin/env python3
"""
PriceWatch - Monitor de precios de Uniqlo (y otras tiendas)
-------------------------------------------------------------
Comprueba el precio actual de los articulos definidos en config.json
y envia un aviso (push via ntfy.io y/o notificacion nativa de macOS)
cuando el precio cae por debajo (o igual) del precio objetivo, evitando
repetir el aviso mientras el precio no mejore mas. Tambien genera un
pequeño panel HTML (dashboard.html) con el estado de todos los articulos.

Sin dependencias externas: solo biblioteca estandar de Python 3.

Uso:
    python3 check_prices.py          # comprobacion normal (la usa launchd)
    python3 check_prices.py -v       # comprobacion con mas detalle en el log
    python3 check_prices.py --report # solo regenera dashboard.html, sin red
    python3 check_prices.py --test-notify  # envia un aviso de prueba por los canales activos
    python3 check_prices.py --probe URL  # diagnostico: que metodo de descarga funciona con esa web
"""
import json
import re
import shutil
import subprocess
import time
import threading
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
import argparse
import html as html_lib
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "state.json"
LOG_DIR = BASE_DIR / "logs"
DASHBOARD_PATH = BASE_DIR / "dashboard.html"
LOG_DIR.mkdir(exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_DIR / "pricewatch.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_json(path, default):
    if not path.exists():
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


_COOKIES = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_COOKIES))
_LAST_HIT = {}


def _pace(url, gap=2.0):
    """Evita ráfagas contra el mismo host (los antibots lo penalizan)."""
    host = urllib.parse.urlparse(url).netloc
    wait = gap - (time.time() - _LAST_HIT.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _LAST_HIT[host] = time.time()


def _fetch_urllib(url, timeout=20):
    _pace(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "es-ES,es;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with _OPENER.open(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


BROWSER_HOSTS_PATH = BASE_DIR / "browser_hosts.json"
STATE_LOCK = globals().get("STATE_LOCK") or threading.Lock()  # se conserva al recargar el modulo


class BrowserManaged(RuntimeError):
    """El sitio bloquea a Python: el precio lo trae la extension de Chrome."""


def browser_hosts():
    v = load_json(BROWSER_HOSTS_PATH, [])
    return v if isinstance(v, list) else []


def add_browser_host(host):
    hosts = browser_hosts()
    if host not in hosts:
        hosts.append(host)
        save_json(BROWSER_HOSTS_PATH, hosts)


def item_host(item):
    return urllib.parse.urlparse(item.get("url", "")).netloc


def _hint(e):
    """Pistas del bloqueo (Cloudflare indica el tipo en cf-mitigated / el titulo)."""
    try:
        h = e.headers
        bits = []
        if h.get("cf-mitigated"):
            bits.append("cf-mitigated=" + h.get("cf-mitigated"))
        if h.get("server"):
            bits.append("server=" + h.get("server"))
        body = e.read(4000).decode("utf-8", "replace")
        m = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
        if m:
            bits.append("titulo=" + " ".join(m.group(1).split())[:60])
        return " [" + ", ".join(bits) + "]" if bits else ""
    except Exception:
        return ""


def fetch(url, timeout=20):
    """
    Descarga con urllib (ligero). Si la web lo bloquea (403/429/503, tipicamente
    Cloudflare), reintenta una vez y, si sigue bloqueado, DELEGA ese sitio en la
    extension de Chrome (browser_hosts.json): Python no vuelve a tocarlo, asi no
    se empeora el bloqueo y el precio lo trae el navegador real.
    """
    host = urllib.parse.urlparse(url).netloc
    if host in browser_hosts():
        raise BrowserManaged(f"{host} se actualiza desde la extension de Chrome")
    errors = []
    for pause in (0, 5):
        if pause:
            time.sleep(pause)
        try:
            return _fetch_urllib(url, timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429, 503):
                raise
            errors.append(f"HTTP {e.code}{_hint(e)}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"sin conexion con {host}: {e.reason}")
    add_browser_host(host)
    raise BrowserManaged(
        f"{host} bloquea las peticiones de Python ({'; '.join(errors)}); "
        "se delega en la extension de Chrome"
    )


def probe(url):
    """Diagnostico: descarga con urllib una vez y muestra el precio detectado."""
    print(f"Probando {url}\n")
    try:
        body = _fetch_urllib(url)
        print(f"  urllib: OK ({len(body)} bytes)")
    except urllib.error.HTTPError as e:
        print(f"  urllib: HTTP {e.code}{_hint(e)}")
        print("\nLa web bloquea a Python; este sitio se gestiona con la extension de Chrome.")
        return
    except Exception as e:
        print(f"  urllib: FALLO -> {e}")
        return
    try:
        price, _ = extract_generic_price({"url": url}, html_text=body)
        print(f"\nPrecio detectado: {price:.2f}")
    except Exception as e:
        print(f"\nDescarga OK pero precio no detectado -> {e}")


def extract_balanced_json(text, start_idx):
    """Devuelve el primer objeto JSON balanceado {...} desde start_idx."""
    i = text.index("{", start_idx)
    depth = 0
    in_str = False
    esc = False
    start = i
    while i < len(text):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        i += 1
    return None


def extract_uniqlo_price(item):
    """
    La ficha de producto de Uniqlo incrusta todo su estado inicial (precio,
    tallas, colores...) en un bloque `window.__PRELOADED_STATE__ = {...}`
    dentro del HTML servido por el servidor, asi que no hace falta un
    navegador: una peticion HTTP normal ya trae el precio.
    """
    html_text = fetch(item["url"])
    marker = "window.__PRELOADED_STATE__ = "
    idx = html_text.find(marker)
    if idx == -1:
        raise ValueError(
            "no se ha encontrado __PRELOADED_STATE__ en la pagina "
            "(puede que Uniqlo haya cambiado su web)"
        )
    json_str = extract_balanced_json(html_text, idx + len(marker))
    state = json.loads(json_str)
    pdp_entity = state.get("entity", {}).get("pdpEntity", {})
    product_code = item["product_code"]
    match_key = next((k for k in pdp_entity if k.startswith(product_code)), None)
    if not match_key:
        raise ValueError(f"no se ha encontrado el producto {product_code}")
    product = pdp_entity[match_key]["product"]
    prices = product["prices"]
    on_sale = bool(prices.get("promo"))
    price = prices["promo"]["value"] if on_sale else prices["base"]["value"]
    return float(price), on_sale


def extract_generic_price(item, html_text=None):
    """
    Para tiendas que no sean Uniqlo: intenta primero un regex manual (si se
    definio uno al anadir el articulo), luego datos estructurados
    schema.org/Product (JSON-LD) y por ultimo metaetiquetas Open Graph de
    precio. Cubre la mayoria de tiendas online razonablemente modernas.
    """
    if html_text is None:
        html_text = fetch(item["url"])

    if item.get("price_regex"):
        m = re.search(item["price_regex"], html_text)
        if m:
            return float(m.group(1).replace(",", ".")), None

    for m in re.finditer(
        r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', html_text, re.S
    ):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        candidates = data if isinstance(data, list) else [data]
        for c in candidates:
            if not isinstance(c, dict):
                continue
            offers = c.get("offers")
            if isinstance(offers, dict) and "price" in offers:
                return float(str(offers["price"]).replace(",", ".")), None
            if isinstance(offers, list):
                for o in offers:
                    if isinstance(o, dict) and "price" in o:
                        return float(str(o["price"]).replace(",", ".")), None

    m = re.search(
        r'<meta[^>]+property="(?:product:price:amount|og:price:amount)"[^>]+content="([\d.,]+)"',
        html_text,
    )
    if m:
        return float(m.group(1).replace(",", ".")), None

    raise ValueError(
        "no se ha podido extraer el precio automaticamente de esta pagina "
        "(anade 'price_regex' en config.json para este articulo)"
    )


def check_item(item):
    if item.get("site") == "uniqlo":
        return extract_uniqlo_price(item)
    return extract_generic_price(item)


def notify_ntfy(topic, title, message, url=None, priority=3, tags=None, server="https://ntfy.sh"):
    """
    Push al movil con ntfy. Usa la API JSON (UTF-8 en el cuerpo) en lugar de
    cabeceras HTTP, que solo admiten latin-1 y rompian con tildes o emojis.
    Devuelve True si el servidor confirma la publicacion, False si falla.
    """
    payload = {"topic": topic, "title": title, "message": message, "priority": priority}
    if tags:
        payload["tags"] = tags
    if url:
        payload["click"] = url
    req = urllib.request.Request(
        server.rstrip("/") + "/",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        if resp.status == 200 and body.get("id"):
            return True
        log(f"  aviso: ntfy respondio de forma inesperada: {str(body)[:120]}")
    except urllib.error.HTTPError as e:
        log(f"  aviso: ntfy rechazo el mensaje (HTTP {e.code}): {e.read(200).decode('utf-8', 'replace')}")
    except Exception as e:
        log(f"  aviso: fallo enviando notificacion push: {e}")
    return False


def notify_macos(title, message):
    """
    Notificacion nativa de macOS. El texto se pasa como argumentos de osascript
    (no incrustado en el script), asi las comillas, barras y tildes del nombre
    del articulo no pueden romper el AppleScript. Devuelve True si osascript
    termina bien.
    """
    script = (
        "on run argv\n"
        'display notification (item 1 of argv) with title (item 2 of argv) sound name "Glass"\n'
        "end run"
    )
    try:
        res = subprocess.run(
            ["osascript", "-e", script, message, title],
            capture_output=True, timeout=15,
        )
        if res.returncode == 0:
            return True
        log(f"  aviso: osascript fallo ({res.returncode}): {res.stderr.decode('utf-8', 'replace').strip()[:150]}")
    except Exception as e:
        log(f"  aviso: fallo enviando notificacion macOS: {e}")
    return False


def notify(config, title, message, url=None, priority=3, tags=None):
    """
    Envia por todos los canales activos. Devuelve {canal: True|False|None}
    (None = canal desactivado). Ver notify_delivered().
    """
    channels = config.get("notifications", {})
    result = {"ntfy": None, "macos": None}
    if channels.get("ntfy_topic"):
        result["ntfy"] = notify_ntfy(
            channels["ntfy_topic"], title, message, url, priority, tags,
            channels.get("ntfy_server") or "https://ntfy.sh",
        )
    if channels.get("macos_notification", True):
        result["macos"] = notify_macos(title, message)
    return result


def notify_delivered(result):
    """True si al menos un canal confirmo la entrega (o no hay ningun canal activo)."""
    return any(v is True for v in result.values()) or all(v is None for v in result.values())


def send_test_notification(config):
    res = notify(
        config, "PriceWatch · Prueba",
        "Si ves este aviso, las notificaciones funcionan.",
        priority=3, tags=["white_check_mark"],
    )
    return res


def render_dashboard(config, state):
    items = config.get("items", [])
    rows = []
    n_offer = 0
    for item in items:
        st = state.get(item["id"], {})
        price = st.get("last_price")
        target = item.get("target_price")
        checked = st.get("last_checked", "—")
        on_offer = price is not None and target is not None and price <= target
        if on_offer:
            n_offer += 1
        if price is None:
            status_html = '<span class="badge badge-unknown">sin datos aún</span>'
        elif on_offer:
            status_html = '<span class="badge badge-offer">✓ en objetivo</span>'
        else:
            status_html = '<span class="badge badge-wait">por encima</span>'
        name = html_lib.escape(item.get("name", item.get("id", "")))
        url = html_lib.escape(item.get("url", "#"))
        site = html_lib.escape(item.get("site", "generic"))
        price_txt = f"{price:.2f} €" if price is not None else "—"
        target_txt = f"{target:.2f} €" if target is not None else "—"
        active = item.get("active", True)
        row_class = "" if active else "row-inactive"
        rows.append(f"""
        <tr class="{row_class}">
          <td><a href="{url}" target="_blank">{name}</a><div class="site">{site}{' · inactivo' if not active else ''}</div></td>
          <td class="num">{price_txt}</td>
          <td class="num">{target_txt}</td>
          <td>{status_html}</td>
          <td class="checked">{checked}</td>
        </tr>""")

    generated = datetime.now().strftime("%d/%m/%Y %H:%M")
    html_doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PriceWatch — artículos vigilados</title>
<link rel="icon" type="image/svg+xml" href="icons/pricewatch.svg">
<link rel="apple-touch-icon" href="icons/icon-180.png">
<style>
  :root {{
    --bg: #faf6f0; --card: #ffffff; --text: #2f2a24; --muted: #8a8073;
    --sage: #8fa08a; --pink: #e3b9bb; --border: #ece3d6;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 32px 20px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }}
  .wrap {{ max-width: 900px; margin: 0 auto; }}
  h1 {{ font-family: Georgia, "Times New Roman", serif; font-style: italic; font-size: 28px; margin: 0 0 4px; }}
  .subtitle {{ color: var(--muted); font-size: 14px; margin-bottom: 24px; }}
  .summary {{ display: flex; gap: 12px; margin-bottom: 24px; flex-wrap: wrap; }}
  .stat {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px 20px; }}
  .stat .n {{ font-size: 24px; font-weight: 600; }}
  .stat .l {{ font-size: 12px; color: var(--muted); }}
  table {{ width: 100%; border-collapse: collapse; background: var(--card); border-radius: 14px; overflow: hidden; border: 1px solid var(--border); }}
  th {{ text-align: left; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); padding: 12px 16px; border-bottom: 1px solid var(--border); }}
  td {{ padding: 14px 16px; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  tr.row-inactive {{ opacity: .45; }}
  a {{ color: var(--text); text-decoration: none; font-weight: 500; }}
  a:hover {{ text-decoration: underline; }}
  .site {{ font-size: 11px; color: var(--muted); text-transform: capitalize; margin-top: 2px; }}
  .num {{ font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .checked {{ color: var(--muted); font-size: 12px; white-space: nowrap; }}
  .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
  .badge-offer {{ background: color-mix(in srgb, var(--sage) 25%, white); color: #3f5c3a; }}
  .badge-wait {{ background: #f1ede4; color: var(--muted); }}
  .badge-unknown {{ background: color-mix(in srgb, var(--pink) 30%, white); color: #8a4a4f; }}
  footer {{ margin-top: 20px; font-size: 12px; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <h1><a href="" onclick="location.reload();return false" title="Recargar" style="color:inherit;text-decoration:none"><img src="icons/pricewatch.svg" alt="" width="30" height="30" style="vertical-align:-6px;margin-right:10px">PriceWatch</a></h1>
  <div class="subtitle">Actualizado el {generated}</div>
  <div class="summary">
    <div class="stat"><div class="n">{len(items)}</div><div class="l">artículos vigilados</div></div>
    <div class="stat"><div class="n">{n_offer}</div><div class="l">en objetivo ahora</div></div>
  </div>
  <table>
    <thead>
      <tr><th>Artículo</th><th>Precio actual</th><th>Objetivo</th><th>Estado</th><th>Última comprobación</th></tr>
    </thead>
    <tbody>
      {''.join(rows) if rows else '<tr><td colspan="5">No hay artículos configurados todavía.</td></tr>'}
    </tbody>
  </table>
  <footer>Generado por check_prices.py · edita config.json o usa add_item.py para cambiar la lista</footer>
</div>
</body>
</html>
"""
    DASHBOARD_PATH.write_text(html_doc, encoding="utf-8")


HISTORY_MAX = 300
DEFAULT_DROP_PERCENT = 10


def _seeded_history(entry):
    """Historico del articulo; si aun no existe, se siembra con el ultimo precio conocido."""
    h = entry.get("history")
    if h:
        return h
    if entry.get("last_price") is not None and entry.get("last_checked"):
        t = entry["last_checked"]
        return [{"p": entry["last_price"], "from": t, "to": t}]
    return []


def update_history(entry, price, now_iso):
    """
    Historico en segmentos {p, from, to}: cada cambio de precio abre un segmento
    y las comprobaciones con el mismo precio solo amplian el final. Asi ocupa
    poco y permite saber cuanto tiempo ha estado el articulo a cada precio.
    """
    h = _seeded_history(entry)
    price = round(price, 2)
    if h and abs(h[-1]["p"] - price) < 0.005:
        h[-1]["to"] = now_iso
    else:
        h.append({"p": price, "from": now_iso, "to": now_iso})
    del h[:-HISTORY_MAX]
    entry["history"] = h
    return h


def usual_price(history):
    """Precio 'habitual': aquel en el que el articulo ha pasado mas tiempo (empate: el mas alto)."""
    dwell = {}
    for seg in history:
        try:
            secs = (datetime.fromisoformat(seg["to"]) - datetime.fromisoformat(seg["from"])).total_seconds()
        except (ValueError, KeyError):
            secs = 0
        dwell[seg["p"]] = dwell.get(seg["p"], 0) + max(secs, 3600)  # cada tramo cuenta al menos 1 h
    if not dwell:
        return None
    return max(dwell, key=lambda p: (dwell[p], p))


def price_stats(history):
    if not history:
        return {"usual": None, "min": None, "max": None, "changes": 0}
    prices = [seg["p"] for seg in history]
    return {"usual": usual_price(history), "min": min(prices), "max": max(prices), "changes": len(history) - 1}


def drop_threshold(config, item):
    """Porcentaje de bajada que dispara el aviso (0 o null = desactivado)."""
    pct = item.get("drop_percent", config.get("notifications", {}).get("drop_percent", DEFAULT_DROP_PERCENT))
    try:
        return max(float(pct or 0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def record_price(config, item, price, on_sale=None, verbose=False):
    """
    Guarda un precio nuevo en state.json (con candado, porque lo llaman tanto
    la comprobacion como la API de la extension de Chrome), actualiza el
    historico y envia el aviso que corresponda:

      - objetivo: precio <= objetivo (y mejor que el ultimo aviso de objetivo);
      - bajada:   precio un X % por debajo del precio habitual o del anterior
                  (X = drop_percent, 10 por defecto), aunque no llegue al objetivo.

    Los marcadores anti-repeticion solo se guardan si algun canal confirma la
    entrega: si el aviso falla, se reintenta en la siguiente comprobacion.
    Devuelve True si se ha entregado un aviso.
    """
    name = item.get("name", item.get("url"))
    item_id = item["id"]
    target = item.get("target_price")
    drop_pct = drop_threshold(config, item)
    estado = " (en oferta)" if on_sale else ""
    if target is not None:
        log(f"  {name}: {price:.2f} EUR{estado} (objetivo: {target:.2f} EUR)")
    else:
        log(f"  {name}: {price:.2f} EUR{estado} (sin objetivo definido)")

    delivered = False
    with STATE_LOCK:
        state = load_json(STATE_PATH, {})
        entry = state.setdefault(item_id, {})
        prev_price = entry.get("last_price")
        usual = usual_price(_seeded_history(entry))  # antes de anadir el precio nuevo

        entry["last_price"] = price
        entry["last_checked"] = datetime.now().isoformat(timespec="seconds")
        update_history(entry, price, entry["last_checked"])

        # --- aviso de objetivo ---
        target_hit = target is not None and price <= target
        already_t = entry.get("notified_at_price")
        send_target = target_hit and (already_t is None or price < already_t)
        if not target_hit:
            entry.pop("notified_at_price", None)

        # --- aviso de bajada ---
        send_drop = False
        ref_txt = None
        if drop_pct:
            k = 1 - drop_pct / 100
            vs_usual = usual is not None and price <= usual * k
            vs_prev = prev_price is not None and price <= prev_price * k
            drop_hit = vs_usual or vs_prev
            already_d = entry.get("drop_notified_price")
            # tras un aviso, otro solo si baja otro 5 % mas
            send_drop = drop_hit and (already_d is None or price <= already_d * 0.95)
            if not drop_hit:
                entry.pop("drop_notified_price", None)
            if drop_hit:
                ref, label = (usual, "habitual") if vs_usual else (prev_price, "antes")
                ref_txt = f"{label} {ref:.2f} € (−{(1 - price / ref) * 100:.0f} %)"

        if send_target or send_drop:
            reasons = []
            if send_target:
                reasons.append(f"objetivo {target:.2f} €")
            if ref_txt and (send_drop or send_target):
                reasons.append(ref_txt)
            title = "PriceWatch · Objetivo alcanzado" if send_target else "PriceWatch · Bajada de precio"
            body = f"{name}\n{price:.2f} €" + (" · en oferta" if on_sale else "")
            if reasons:
                body += "\n" + " · ".join(reasons)
            log(f"  -> {'Objetivo alcanzado' if send_target else 'Bajada de precio'}: {name} a {price:.2f} EUR. Enviando aviso...")
            res = notify(
                config, title, body, url=item.get("url"),
                priority=4 if send_target else 3,
                tags=["moneybag"] if send_target else ["chart_with_downwards_trend"],
            )
            delivered = notify_delivered(res)
            if delivered:
                if send_target:
                    entry["notified_at_price"] = price
                if send_drop or (send_target and ref_txt):
                    entry["drop_notified_price"] = price
            else:
                log("  !! Ningun canal confirmo la entrega; se reintentara en la proxima comprobacion.")
        elif verbose and (target_hit or (drop_pct and ref_txt)):
            log("     (ya se avisó de este precio o uno mejor)")
        save_json(STATE_PATH, state)
    return delivered


def run(verbose=False, report_only=False):
    config = load_json(CONFIG_PATH, {"items": [], "notifications": {}})

    if report_only:
        render_dashboard(config, load_json(STATE_PATH, {}))
        log(f"Panel regenerado en {DASHBOARD_PATH.name} (sin comprobar precios).")
        return

    items = [it for it in config.get("items", []) if it.get("active", True)]
    log(f"Comprobando {len(items)} articulo(s)...")
    ok = errors = alerts = delegated = 0

    for item in items:
        name = item.get("name", item.get("url"))
        try:
            price, on_sale = check_item(item)
        except BrowserManaged as e:
            log(f"  ~ {name}: {e}")
            delegated += 1
            continue
        except Exception as e:
            log(f"  x {name}: error al comprobar precio -> {e}")
            errors += 1
            continue
        ok += 1
        if record_price(config, item, price, on_sale, verbose):
            alerts += 1

    state = load_json(STATE_PATH, {})
    render_dashboard(config, state)
    log("Comprobación completada.\n")
    return {"ok": ok, "errors": errors, "alerts": alerts, "delegated": delegated}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PriceWatch: monitor de precios")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--report", action="store_true", help="solo regenerar dashboard.html, sin comprobar precios")
    parser.add_argument("--test-notify", action="store_true", help="envia una notificacion de prueba por los canales activos")
    parser.add_argument("--probe", metavar="URL", help="diagnostico: prueba urllib y curl contra una URL y muestra el precio detectado")
    args = parser.parse_args()
    if args.test_notify:
        r = send_test_notification(load_json(CONFIG_PATH, {}))
        names = {"ntfy": "movil (ntfy)", "macos": "macOS"}
        for k, v in r.items():
            print(f"  {names[k]}: {'desactivado' if v is None else ('OK' if v else 'FALLO (ver logs/pricewatch.log)')}")
    elif args.probe:
        probe(args.probe)
    else:
        run(verbose=args.verbose, report_only=args.report)
