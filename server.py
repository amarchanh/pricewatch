#!/usr/bin/env python3
"""
PriceWatch - panel local editable
-----------------------------------
Servidor local (solo accesible desde este Mac, 127.0.0.1) para ver el
estado de los artículos vigilados y añadir/eliminar artículos desde el
navegador, sin tocar config.json a mano ni usar el Terminal.

No se lanza solo: lo arrancas cuando quieras gestionar la lista y lo
paras con Ctrl+C. No hace falta tenerlo corriendo para que las
comprobaciones de launchd (2 veces al día) sigan funcionando; eso lo
hace check_prices.py de forma independiente.

Uso:
    python3 server.py            # arranca en http://127.0.0.1:8765
    python3 server.py --port 9000
"""
import sys
import html as html_lib
import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse, quote, unquote
from pathlib import Path

_REFRESH_LOCK = threading.Lock()
_FLASH = {"msg": None, "kind": "ok", "ts": 0.0}  # mensaje de un solo uso, vive en el servidor
_FLASH_LOCK = threading.Lock()


def set_flash(msg, kind="ok"):
    with _FLASH_LOCK:
        _FLASH.update(msg=msg, kind=kind, ts=time.time())


def pop_flash():
    """Devuelve (msg, kind) una sola vez y solo si es reciente (2 min)."""
    with _FLASH_LOCK:
        msg, kind, ts = _FLASH["msg"], _FLASH["kind"], _FLASH["ts"]
        _FLASH["msg"] = None
    return (msg, kind) if msg and time.time() - ts < 120 else (None, "ok")
REFRESH_REQ_PATH = Path(__file__).resolve().parent / "browser_refresh.json"
STALE_SECONDS = 10 * 3600  # la extension refresca los sitios delegados si llevan mas de 10 h sin dato

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_prices import (  # noqa: E402
    load_json, save_json, render_dashboard, run as run_check, CONFIG_PATH, STATE_PATH,
    BASE_DIR,
)
import check_prices as CP  # noqa: E402  (se accede por modulo para que el reload de abajo aplique)
from add_item import parse_uniqlo, slugify  # noqa: E402

DEFAULT_CONFIG = {"notifications": {"ntfy_topic": "", "macos_notification": True}, "items": []}


STALE_HOURS = 36


def sparkline(history, w=84, h=24):
    pts = [seg["p"] for seg in history][-30:]
    if len(pts) < 2:
        return '<span class="site">sin variación</span>'
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1
    n = len(pts)
    xy = [(round(i * (w - 4) / (n - 1) + 2, 1), round(h - 3 - (p - lo) / span * (h - 6), 1)) for i, p in enumerate(pts)]
    path = "M" + " L".join(f"{x},{y}" for x, y in xy)
    lx, ly = xy[-1]
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" aria-hidden="true">'
            f'<path d="{path}" fill="none" stroke="#8fa08a" stroke-width="1.6" stroke-linejoin="round"/>'
            f'<circle cx="{lx}" cy="{ly}" r="2.4" fill="#c9707a"/></svg>')


def history_tooltip(history):
    lines = []
    for seg in history[-10:]:
        try:
            when = datetime.fromisoformat(seg["from"]).strftime("%d/%m %H:%M")
        except (ValueError, KeyError):
            when = "?"
        lines.append(f"{when}  {seg['p']:.2f} €")
    return "&#10;".join(lines)


def render_page(flash=None, flash_kind="ok"):
    config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
    state = load_json(STATE_PATH, {})
    items = config.get("items", [])

    rows = []
    for item in items:
        st = state.get(item["id"], {})
        price = st.get("last_price")
        target = item.get("target_price")
        checked = st.get("last_checked", "—")
        on_offer = price is not None and target is not None and price <= target
        history = st.get("history") or CP._seeded_history(st)
        stats = CP.price_stats(history)
        drop_pct = CP.drop_threshold(config, item)
        usual = stats["usual"]
        dropped = bool(drop_pct and price is not None and usual and price <= usual * (1 - drop_pct / 100))
        if history:
            hist_html = (f'<td title="{history_tooltip(history)}">{sparkline(history)}'
                         f'<div class="site" style="text-transform:none">hab. {usual:.2f} € · mín {stats["min"]:.2f} €</div></td>')
        else:
            hist_html = "<td>—</td>"
        stale_html = ""
        try:
            if checked != "—" and (datetime.now() - datetime.fromisoformat(checked)).total_seconds() > STALE_HOURS * 3600:
                stale_html = '<span class="stale">desactualizado</span>'
        except ValueError:
            pass
        price_txt = f"{price:.2f} €" if price is not None else "—"
        target_txt = f"{target:.2f} €" if target is not None else "—"
        status_html = (
            '<span class="badge badge-offer">✓ en objetivo</span>' if on_offer
            else ('<span class="badge badge-unknown">sin datos aún</span>' if price is None
                  else (f'<span class="badge badge-drop">↓ −{(1 - price / usual) * 100:.0f} % vs habitual</span>' if dropped
                        else '<span class="badge badge-wait">por encima</span>'))
        )
        name = html_lib.escape(item.get("name", item.get("id", "")))
        url = html_lib.escape(item.get("url", "#"))
        site = html_lib.escape(item.get("site", "generic"))
        item_id = html_lib.escape(item["id"])
        target_value = f"{target:.2f}" if target is not None else ""
        rows.append(f"""
        <tr>
          <td><a href="{url}" target="_blank">{name}</a><div class="site">{site}</div></td>
          <td class="num">{price_txt}</td>
          {hist_html}
          <td class="num">
            <form method="post" action="/edit" class="inline-edit">
              <input type="hidden" name="id" value="{item_id}">
              <input type="number" name="target_price" step="0.01" min="0" value="{target_value}" class="edit-input" required>
              <button type="submit" class="btn btn-save">Guardar</button>
            </form>
          </td>
          <td>{status_html}</td>
          <td class="checked">{checked.replace("T", " ")}{stale_html}</td>
          <td>
            <form method="post" action="/delete" onsubmit="return confirm('¿Eliminar «{name}» de la lista?');">
              <input type="hidden" name="id" value="{item_id}">
              <button type="submit" class="btn btn-danger">Eliminar</button>
            </form>
          </td>
        </tr>""")

    last_checks = [s.get("last_checked") for s in state.values() if s.get("last_checked")]
    last_checked_txt = max(last_checks).replace("T", " ") if last_checks else "—"

    notif = config.get("notifications", {})
    topic = notif.get("ntfy_topic")
    macos_on = notif.get("macos_notification", True)
    channels_txt = html_lib.escape(
        ("Móvil: ntfy.sh/" + topic if topic else "Móvil: desactivado (sin ntfy_topic)")
        + " · macOS: " + ("activado" if macos_on else "desactivado")
    )
    drop_value = f"{CP.drop_threshold(config, {}):g}"
    macos_checked = "checked" if macos_on else ""

    flash_html = ""
    if flash:
        flash_html = f'<div class="flash flash-{flash_kind}">{html_lib.escape(flash)}</div>'

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PriceWatch — gestionar artículos</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon.ico">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<style>
  :root {{
    --bg: #faf6f0; --card: #ffffff; --text: #2f2a24; --muted: #8a8073;
    --sage: #8fa08a; --pink: #e3b9bb; --border: #ece3d6;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 32px 20px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
  .wrap {{ max-width: 1040px; margin: 0 auto; }}
  .brand {{ color: inherit; font-weight: inherit; text-decoration: none; }}
  .brand:hover {{ text-decoration: none; opacity: .8; }}
  h1 {{ font-family: Georgia, "Times New Roman", serif; font-style: italic; font-size: 28px; margin: 0 0 4px; }}
  .subtitle {{ color: var(--muted); font-size: 14px; margin-bottom: 24px; }}
  table {{ width: 100%; border-collapse: collapse; background: var(--card); border-radius: 14px; overflow: hidden; border: 1px solid var(--border); margin-bottom: 32px; }}
  th {{ text-align: left; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); padding: 12px 16px; border-bottom: 1px solid var(--border); }}
  td {{ padding: 14px 16px; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: middle; }}
  tr:last-child td {{ border-bottom: none; }}
  a {{ color: var(--text); text-decoration: none; font-weight: 500; }}
  a:hover {{ text-decoration: underline; }}
  .site {{ font-size: 11px; color: var(--muted); text-transform: capitalize; margin-top: 2px; }}
  .num {{ font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .checked {{ color: var(--muted); font-size: 12px; white-space: nowrap; }}
  .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
  .badge-offer {{ background: color-mix(in srgb, var(--sage) 25%, white); color: #3f5c3a; }}
  .badge-wait {{ background: #f1ede4; color: var(--muted); }}
  .badge-drop {{ background: #e8efe6; color: #3f5c3a; border: 1px solid #cfdccb; }}
  .stale {{ display: block; color: #a15761; font-size: 11px; }}
  .badge-unknown {{ background: color-mix(in srgb, var(--pink) 30%, white); color: #8a4a4f; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 20px 24px; margin-bottom: 24px; }}
  .card h2 {{ font-size: 15px; margin: 0 0 14px; }}
  .field {{ margin-bottom: 12px; }}
  label {{ display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
  input[type=text], input[type=url], input[type=number] {{
    width: 100%; padding: 9px 11px; border: 1px solid var(--border); border-radius: 8px;
    font-size: 14px; font-family: inherit; background: #fffdf9;
  }}
  .row2 {{ display: flex; gap: 12px; }}
  .row2 > div {{ flex: 1; }}
  .btn {{ border: none; border-radius: 8px; padding: 9px 16px; font-size: 13px; font-weight: 600; cursor: pointer; }}
  .btn-primary {{ background: var(--sage); color: white; }}
  .btn-danger {{ background: transparent; color: #a15761; border: 1px solid #e6c9cc; padding: 6px 12px; font-size: 12px; }}
  .btn-danger:hover {{ background: #fbeef0; }}
  .inline-edit {{ display: flex; align-items: center; gap: 6px; }}
  .edit-input {{ width: 72px; padding: 5px 7px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; font-family: inherit; background: #fffdf9; }}
  .btn-save {{ background: transparent; border: 1px solid var(--border); color: var(--text); padding: 5px 10px; font-size: 12px; }}
  .btn-save:hover {{ background: #f1ede4; }}
  .hint {{ font-size: 12px; color: var(--muted); margin-top: 6px; }}
  .toolbar {{ display: flex; align-items: center; gap: 14px; margin-bottom: 14px; }}
  .toolbar .hint {{ margin-top: 0; }}
  .btn:disabled {{ opacity: .6; cursor: wait; }}
  .flash {{ padding: 10px 16px; border-radius: 10px; font-size: 13px; margin-bottom: 20px; }}
  .flash-ok {{ background: color-mix(in srgb, var(--sage) 20%, white); color: #3f5c3a; }}
  .flash-error {{ background: color-mix(in srgb, var(--pink) 25%, white); color: #8a4a4f; }}
  footer {{ font-size: 12px; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <h1><a class="brand" href="/" title="Recargar PriceWatch"><img src="/favicon.svg" alt="" width="30" height="30" style="vertical-align:-6px;margin-right:10px">PriceWatch</a></h1>
  <div class="subtitle">Gestión de artículos vigilados — datos de la última comprobación (no consulta Uniqlo al cargar esta página)</div>
  {flash_html}

  <div class="toolbar">
    <form method="post" action="/refresh" onsubmit="var b=this.querySelector('button');b.disabled=true;b.textContent='Actualizando… (puede tardar unos segundos)';">
      <button type="submit" class="btn btn-primary">Actualizar precios ahora</button>
    </form>
    <span class="hint">Última comprobación: {last_checked_txt}</span>
  </div>

  <table>
    <thead><tr><th>Artículo</th><th>Precio actual</th><th>Histórico</th><th>Objetivo</th><th>Estado</th><th>Últ. comprobación</th><th></th></tr></thead>
    <tbody>
      {''.join(rows) if rows else '<tr><td colspan="7">No hay artículos todavía. Añade el primero abajo.</td></tr>'}
    </tbody>
  </table>

  <div class="card">
    <h2>Avisos</h2>
    <div class="hint" style="margin:0 0 12px">{channels_txt}</div>
    <form method="post" action="/settings">
      <div class="row2">
        <div class="field">
          <label>Avisar también cuando un artículo baje un … % respecto a su precio habitual o al anterior, aunque no llegue al objetivo (0 = solo al llegar al objetivo)</label>
          <input type="number" name="drop_percent" min="0" max="90" step="1" value="{drop_value}">
        </div>
        <div class="field">
          <label>Notificación nativa de macOS</label>
          <label style="display:flex;align-items:center;gap:8px;color:var(--text);font-size:14px;margin-top:10px"><input type="checkbox" name="macos" {macos_checked}> activada</label>
        </div>
      </div>
      <button type="submit" class="btn btn-primary">Guardar</button>
    </form>
    <form method="post" action="/test-notify" style="margin-top:12px">
      <button type="submit" class="btn btn-save">Enviar notificación de prueba</button>
    </form>
  </div>

  <div class="card">
    <h2>Añadir artículo</h2>
    <form method="post" action="/add">
      <div class="field">
        <label>URL del producto (si es de Uniqlo, con la talla/color ya seleccionados en la propia URL)</label>
        <input type="url" name="url" required placeholder="https://www.uniqlo.com/es/es/products/...">
      </div>
      <div class="row2">
        <div class="field">
          <label>Nombre</label>
          <input type="text" name="name" required placeholder="p. ej. Jersey punto Zara, talla M">
        </div>
        <div class="field">
          <label>Precio objetivo (€)</label>
          <input type="number" name="target_price" step="0.01" min="0" required placeholder="19.90">
        </div>
      </div>
      <button type="submit" class="btn btn-primary">Añadir a la lista</button>
      <div class="hint">Avisa cuando el precio sea igual o menor que el objetivo. Para otras tiendas se intenta detectar el precio automáticamente (JSON-LD / Open Graph).</div>
    </form>
  </div>

  <footer>Las comprobaciones automáticas (9:00 y 21:00; se cambian con «schedule» en config.json) las hace este mismo servidor mientras esté en marcha; si el Mac estaba dormido, se recuperan al despertar. Puedes cerrar esta ventana: el servidor sigue en segundo plano hasta que ejecutes ./stop_server.sh.</footer>
</div>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "PriceWatch/1.0"

    def log_message(self, fmt, *args):
        pass  # silencia el log por defecto de http.server en la consola

    # --- API de la extension de Chrome (solo acepta peticiones con Origin chrome-extension://;
    # una pagina web normal no puede falsificar esa cabecera) ---
    def _is_extension(self):
        return (self.headers.get("Origin") or "").startswith("chrome-extension://")

    def _send_json(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _api_jobs(self):
        """Articulos de sitios delegados en Chrome que toca actualizar."""
        config = load_json(CONFIG_PATH, {"items": []})
        state = load_json(STATE_PATH, {})
        requested = load_json(REFRESH_REQ_PATH, {}).get("requested_at", 0)
        threshold = max(requested, time.time() - STALE_SECONDS)
        hosts = set(CP.browser_hosts())
        jobs = []
        for it in config.get("items", []):
            if not it.get("active", True) or CP.item_host(it) not in hosts:
                continue
            last = state.get(it["id"], {}).get("last_checked")
            try:
                last_ts = time.mktime(time.strptime(last, "%Y-%m-%dT%H:%M:%S")) if last else 0
            except ValueError:
                last_ts = 0
            if last_ts < threshold:
                jobs.append({"id": it["id"], "url": it["url"], "name": it.get("name", "")})
        self._send_json({"jobs": jobs})

    def _api_page(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            item_id, html_text = data["id"], data["html"]
        except Exception:
            self._send_json({"ok": False, "error": "peticion invalida"}, 400)
            return
        config = load_json(CONFIG_PATH, {"items": []})
        item = next((i for i in config.get("items", []) if i.get("id") == item_id), None)
        if not item or CP.item_host(item) not in set(CP.browser_hosts()):
            self._send_json({"ok": False, "error": "articulo desconocido"}, 404)
            return
        try:
            price, on_sale = CP.extract_generic_price(item, html_text=html_text)
        except Exception as e:
            CP.log(f"  x {item.get('name', item_id)}: la extension de Chrome envio la pagina pero no se pudo extraer el precio -> {e}")
            self._send_json({"ok": False, "error": str(e)}, 422)
            return
        CP.record_price(config, item, price, on_sale)
        CP.render_dashboard(config, load_json(STATE_PATH, {}))
        self._send_json({"ok": True, "price": price})

    ICON_ROUTES = {
        "/favicon.svg": ("pricewatch.svg", "image/svg+xml"),
        "/favicon.ico": ("icon-32.png", "image/png"),
        "/apple-touch-icon.png": ("icon-180.png", "image/png"),
    }

    def _send_icon(self, name, ctype):
        try:
            data = (BASE_DIR / "icons" / name).read_bytes()
        except OSError:
            self._send_html("<h1>404</h1>", status=404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, body, status=200):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location="/"):
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()

    def _redirect_flash(self, msg, kind="ok"):
        set_flash(msg, kind)
        self._redirect("/")

    def _read_form(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        parsed = parse_qs(raw)
        return {k: v[0] for k, v in parsed.items()}

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in self.ICON_ROUTES:
            self._send_icon(*self.ICON_ROUTES[parsed.path])
        elif parsed.path == "/api/jobs":
            if not self._is_extension():
                self._send_json({"error": "solo la extension de Chrome"}, 403)
            else:
                self._api_jobs()
        elif parsed.path in ("/", ""):
            msg, kind = pop_flash()
            self._send_html(render_page(flash=msg, flash_kind=kind))
        else:
            self._send_html("<h1>404</h1>", status=404)

    def do_POST(self):
        if self.path == "/add":
            self._handle_add()
        elif self.path == "/delete":
            self._handle_delete()
        elif self.path == "/edit":
            self._handle_edit()
        elif self.path == "/refresh":
            self._handle_refresh()
        elif self.path == "/settings":
            self._handle_settings()
        elif self.path == "/test-notify":
            self._handle_test_notify()
        elif self.path == "/api/page":
            if not self._is_extension():
                self._send_json({"error": "solo la extension de Chrome"}, 403)
            else:
                self._api_page()
        else:
            self._send_html("<h1>404</h1>", status=404)

    def _handle_add(self):
        fields = self._read_form()
        url = (fields.get("url") or "").strip()
        name = (fields.get("name") or "").strip()
        target_raw = (fields.get("target_price") or "").strip()
        try:
            target = float(target_raw.replace(",", "."))
        except ValueError:
            target = None

        if not url or not name or target is None:
            self._redirect("/")
            return

        config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
        item = None
        if "uniqlo.com" in url:
            item = parse_uniqlo(url)
        if item is None:
            item = {"site": "generic"}

        base_id = slugify(name)
        existing_ids = {it["id"] for it in config.get("items", [])}
        item_id = base_id
        n = 2
        while item_id in existing_ids:
            item_id = f"{base_id}-{n}"
            n += 1

        item.update({
            "id": item_id,
            "name": name,
            "url": url,
            "target_price": target,
            "currency": "EUR",
            "active": True,
        })
        config.setdefault("items", []).append(item)
        save_json(CONFIG_PATH, config)

        state = load_json(STATE_PATH, {})
        render_dashboard(config, state)  # mantiene dashboard.html sincronizado

        self._redirect_flash(f"Añadido: {name}")

    def _handle_delete(self):
        fields = self._read_form()
        item_id = fields.get("id")
        if not item_id:
            self._redirect("/")
            return

        config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
        removed = next((it for it in config.get("items", []) if it["id"] == item_id), None)
        config["items"] = [it for it in config.get("items", []) if it["id"] != item_id]
        save_json(CONFIG_PATH, config)

        state = load_json(STATE_PATH, {})
        state.pop(item_id, None)
        save_json(STATE_PATH, state)
        render_dashboard(config, state)

        if removed:
            self._redirect_flash(f"Eliminado: {removed.get('name', item_id)}")
        else:
            self._redirect("/")

    def _handle_edit(self):
        fields = self._read_form()
        item_id = fields.get("id")
        target_raw = (fields.get("target_price") or "").strip()
        try:
            target = float(target_raw.replace(",", "."))
            if target < 0:
                raise ValueError
        except ValueError:
            self._redirect_flash("Precio objetivo no válido, no se ha guardado.", kind="error")
            return

        config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
        match = next((it for it in config.get("items", []) if it["id"] == item_id), None)
        if not match:
            self._redirect_flash("No se ha encontrado ese artículo.", kind="error")
            return

        match["target_price"] = target
        save_json(CONFIG_PATH, config)

        state = load_json(STATE_PATH, {})
        render_dashboard(config, state)

        self._redirect_flash(f"Objetivo de «{match.get('name', item_id)}» actualizado a {target:.2f} €")

    def _handle_settings(self):
        fields = self._read_form()
        try:
            pct = float((fields.get("drop_percent") or "0").replace(",", "."))
            if not 0 <= pct <= 90:
                raise ValueError
        except ValueError:
            self._redirect_flash("El porcentaje de bajada debe ser un número entre 0 y 90.", kind="error")
            return
        config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
        notif = config.setdefault("notifications", {})
        notif["drop_percent"] = pct
        notif["macos_notification"] = "macos" in fields
        save_json(CONFIG_PATH, config)
        msg = ("Aviso de bajada desactivado (solo se avisa al llegar al objetivo)." if pct == 0
               else f"Se avisará también cuando un artículo baje un {pct:g} % respecto a su precio habitual o al anterior.")
        self._redirect_flash(msg + (" macOS: " + ("activado." if notif["macos_notification"] else "desactivado.")))

    def _handle_test_notify(self):
        importlib.reload(CP)
        config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
        res = CP.send_test_notification(config)
        names = {"ntfy": "móvil", "macos": "macOS"}
        parts = [f"{names[k]}: " + ("desactivado" if v is None else ("OK" if v else "FALLO")) for k, v in res.items()]
        ok = CP.notify_delivered(res) and False not in res.values()
        self._redirect_flash("Notificación de prueba — " + " · ".join(parts)
                             + ("" if ok else " (detalles en logs/pricewatch.log)"), kind="ok" if ok else "error")

    def _handle_refresh(self):
        # Una sola actualizacion a la vez; el panel sigue respondiendo mientras tanto.
        if not _REFRESH_LOCK.acquire(blocking=False):
            self._redirect_flash("Ya hay una actualización en curso; espera a que termine y recarga.", kind="error")
            return
        save_json(REFRESH_REQ_PATH, {"requested_at": time.time()})
        try:
            # recarga check_prices para aplicar cambios del script sin reiniciar el panel
            import importlib
            importlib.reload(CP)
            summary = CP.run()
        except Exception as e:
            self._redirect_flash(f"Error al actualizar los precios: {e}", kind="error")
            return
        finally:
            _REFRESH_LOCK.release()

        ok, errors, alerts = summary["ok"], summary["errors"], summary["alerts"]
        delegated = summary.get("delegated", 0)
        if ok + errors + delegated == 0:
            self._redirect_flash("No hay artículos activos que actualizar.", kind="error")
        elif ok == 0 and delegated == 0:
            self._redirect_flash(
                f"No se ha podido actualizar ningún precio ({errors} con error). Revisa logs/pricewatch.log.",
                kind="error",
            )
        else:
            msg = f"Precios actualizados: {ok} correctos"
            if errors:
                msg += f", {errors} con error (ver logs/pricewatch.log)"
            if alerts:
                msg += f" · {alerts} aviso(s) enviado(s)"
            if delegated:
                msg += (f" · {delegated} se actualizan desde la extensión de Chrome "
                        "(tarda ~1 min; recarga la página)")
            self._redirect_flash(msg, kind="error" if errors else "ok")


LAST_AUTO_RUN_PATH = BASE_DIR / "last_auto_run.json"
DEFAULT_SCHEDULE = ["09:00", "21:00"]


def latest_due(now, times):
    """Instante programado mas reciente que ya ha pasado (o None si no hay horas validas)."""
    cands = []
    for t in times:
        try:
            hh, mm = (int(x) for x in str(t).split(":"))
            d = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            continue
        if d > now:
            d -= timedelta(days=1)
        cands.append(d)
    return max(cands) if cands else None


def scheduler_loop():
    """
    Comprobacion automatica dentro del propio servidor (sin launchd ni procesos
    extra). Se ejecuta si desde la ultima hora programada no ha habido ninguna
    pasada automatica; asi, si el Mac estaba dormido, se recupera al despertar.
    """
    while True:
        try:
            config = load_json(CONFIG_PATH, dict(DEFAULT_CONFIG))
            due = latest_due(datetime.now(), config.get("schedule") or DEFAULT_SCHEDULE)
            last = load_json(LAST_AUTO_RUN_PATH, {}).get("last_run")
            last_dt = datetime.fromisoformat(last) if last else None
            if due and (last_dt is None or last_dt < due) and _REFRESH_LOCK.acquire(blocking=False):
                try:
                    save_json(LAST_AUTO_RUN_PATH, {"last_run": datetime.now().isoformat(timespec="seconds")})
                    save_json(REFRESH_REQ_PATH, {"requested_at": time.time()})
                    CP.log("Comprobación programada (servidor).")
                    importlib.reload(CP)
                    CP.run()
                finally:
                    _REFRESH_LOCK.release()
        except Exception as e:
            CP.log(f"  aviso: fallo en la comprobación programada: {e}")
        time.sleep(60)


def main():
    parser = argparse.ArgumentParser(description="PriceWatch: panel local editable")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="no abrir el navegador al arrancar (para el arranque automático)")
    args = parser.parse_args()

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        server.daemon_threads = True
    except OSError as e:
        print(f"No se ha podido arrancar en el puerto {args.port}: {e}", flush=True)
        print("Prueba con otro puerto, por ejemplo: python3 server.py --port 8766", flush=True)
        sys.exit(1)

    url = f"http://127.0.0.1:{args.port}/"
    print(f"PriceWatch escuchando en {url}  (Ctrl+C para parar)", flush=True)
    if not args.no_open:
        print("Si el navegador no la abre solo, entra a esa dirección a mano.", flush=True)
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=scheduler_loop, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nParando servidor...", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
