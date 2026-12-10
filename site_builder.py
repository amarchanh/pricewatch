#!/usr/bin/env python3
"""
PriceWatch - generador del panel CIFRADO para GitHub Pages
-----------------------------------------------------------
GitHub Pages solo sirve archivos estaticos y cualquiera puede leer el repo,
asi que un "login" que compara usuario/contrasena en JavaScript (aunque se
ofusquen) no protege nada: los datos estan en la pagina. Este script hace lo
correcto: CIFRA el panel con una clave derivada de usuario + contrasena
(PBKDF2-SHA256, 600.000 iteraciones -> AES-256-CTR + HMAC-SHA256).

En el repo solo hay texto cifrado y una sal aleatoria: ni el usuario, ni la
contrasena, ni ningun hash comparable. Sin las credenciales correctas el
navegador no puede descifrar nada; con ellas, la propia pagina descifra y
muestra el panel de solo lectura. Todo es biblioteca estandar de Python 3.

Uso:
    python3 site_builder.py                 # pide usuario y contrasena
    python3 site_builder.py --remember      # guarda la CLAVE derivada (no la contrasena)
                                            # en .site_key (ignorado por git) para republicar sin teclear
    python3 site_builder.py --forget        # borra .site_key
    python3 site_builder.py --out docs      # carpeta de salida (por defecto docs/)
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import html as html_lib
import json
import os
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

PBKDF2_ITERATIONS = 600_000
MIN_PASSWORD_LEN = 12
KEY_PATH = BASE_DIR / ".site_key"
TEMPLATE_PATH = BASE_DIR / "site_template.html"
MAGIC = b"PWv1"

# ----------------------------------------------------------------------------
# AES-256 (solo cifrado de bloque) en Python puro, para no depender de nada.
# Se usa en modo CTR; el descifrado lo hace WebCrypto en el navegador.
# ----------------------------------------------------------------------------


def _build_sbox():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)          # p *= 3
        q ^= (q << 1) & 0xFF
        q ^= (q << 2) & 0xFF
        q ^= (q << 4) & 0xFF
        if q & 0x80:
            q ^= 0x09                                                    # q /= 3
        x = q ^ (((q << 1) | (q >> 7)) & 0xFF) ^ (((q << 2) | (q >> 6)) & 0xFF) \
            ^ (((q << 3) | (q >> 5)) & 0xFF) ^ (((q << 4) | (q >> 4)) & 0xFF)
        sbox[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    return sbox


_SBOX = _build_sbox()
_XT = [((b << 1) ^ 0x1B) & 0xFF if b & 0x80 else b << 1 for b in range(256)]  # xtime


def _expand_key(key):
    assert len(key) == 32
    nk, nr = 8, 14
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = [_SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _XT[rcon]
        elif i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(nr + 1)]


def _encrypt_block(rk, block):
    s = [b ^ k for b, k in zip(block, rk[0])]
    for r in range(1, 15):
        s = [_SBOX[b] for b in s]
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]               # ShiftRows
        if r < 14:                                                       # MixColumns
            m = []
            for c in range(0, 16, 4):
                a0, a1, a2, a3 = s[c:c + 4]
                m += [
                    _XT[a0] ^ _XT[a1] ^ a1 ^ a2 ^ a3,
                    a0 ^ _XT[a1] ^ _XT[a2] ^ a2 ^ a3,
                    a0 ^ a1 ^ _XT[a2] ^ _XT[a3] ^ a3,
                    _XT[a0] ^ a0 ^ a1 ^ a2 ^ _XT[a3],
                ]
            s = m
        s = [b ^ k for b, k in zip(s, rk[r])]
    return bytes(s)


def aes256_ctr(key, iv8, data):
    """AES-256-CTR con bloque de contador = iv(8 bytes) || contador(8 bytes, big-endian) desde 0."""
    rk = _expand_key(key)
    out = bytearray()
    for n in range(0, len(data), 16):
        ks = _encrypt_block(rk, iv8 + (n // 16).to_bytes(8, "big"))
        chunk = data[n:n + 16]
        out += bytes(a ^ b for a, b in zip(chunk, ks))
    return bytes(out)


# ----------------------------------------------------------------------------
# Derivacion de clave y cifrado
# ----------------------------------------------------------------------------


def _nfc(s):
    return unicodedata.normalize("NFC", s)


def derive_bits(user, password, salt, iterations=PBKDF2_ITERATIONS):
    """64 bytes: [0:32] clave AES, [32:64] clave HMAC. Mismo calculo que hace el navegador."""
    material = (_nfc(user.strip().lower()) + "\0" + _nfc(password)).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", material, salt, iterations, 64)


def encrypt_page(html_text, bits, salt, iterations=PBKDF2_ITERATIONS):
    iv = os.urandom(8)
    ct = aes256_ctr(bits[:32], iv, html_text.encode("utf-8"))
    mac = hmac.new(bits[32:], MAGIC + salt + iv + ct, hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return {"v": 1, "it": iterations, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct), "mac": b64(mac)}


# ----------------------------------------------------------------------------
# Panel publico (solo lectura)
# ----------------------------------------------------------------------------


def render_public_page(config, state):
    """HTML autonomo del panel de solo lectura. Es lo que se cifra."""
    from server import sparkline, history_tooltip  # reutiliza la minigrafica del panel local
    import check_prices as CP

    logo = (BASE_DIR / "icons" / "pricewatch.svg").read_text(encoding="utf-8")
    favicon = "data:image/svg+xml;base64," + base64.b64encode(logo.encode("utf-8")).decode("ascii")
    rows, checks = [], []
    for item in config.get("items", []):
        st = state.get(item["id"], {})
        price, target = st.get("last_price"), item.get("target_price")
        history = st.get("history") or CP._seeded_history(st)
        stats = CP.price_stats(history)
        usual = stats["usual"]
        pct = CP.drop_threshold(config, item)
        on_offer = price is not None and target is not None and price <= target
        dropped = bool(pct and price is not None and usual and price <= usual * (1 - pct / 100))
        if price is None:
            badge = '<span class="badge badge-unknown">sin datos</span>'
        elif on_offer:
            badge = '<span class="badge badge-offer">✓ en objetivo</span>'
        elif dropped:
            badge = f'<span class="badge badge-drop">↓ −{(1 - price / usual) * 100:.0f} % vs habitual</span>'
        else:
            badge = '<span class="badge badge-wait">por encima</span>'
        hist = "—"
        if history:
            hist = (f'<span title="{history_tooltip(history)}">{sparkline(history)}'
                    f'<div class="site">hab. {usual:.2f} € · mín {stats["min"]:.2f} €</div></span>')
        checked = st.get("last_checked", "")
        if checked:
            checks.append(checked)
        name = html_lib.escape(item.get("name", item["id"]))
        url = html_lib.escape(item.get("url", "#"), quote=True)
        rows.append(
            f'<tr><td><a href="{url}" target="_blank" rel="noopener noreferrer">{name}</a>'
            f'<div class="site">{html_lib.escape(item.get("site", "generic"))}</div></td>'
            f'<td class="num">{f"{price:.2f} €" if price is not None else "—"}</td>'
            f'<td>{hist}</td>'
            f'<td class="num">{f"{target:.2f} €" if target is not None else "—"}</td>'
            f'<td>{badge}</td>'
            f'<td class="checked">{html_lib.escape(checked.replace("T", " ") or "—")}</td></tr>'
        )
    last = max(checks).replace("T", " ") if checks else "—"
    published = datetime.now().strftime("%d/%m/%Y %H:%M")
    body = "".join(rows) or '<tr><td colspan="6">No hay artículos.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">
<title>PriceWatch</title><link rel="icon" href="{favicon}">
<style>
:root{{--bg:#faf6f0;--card:#fff;--text:#2f2a24;--muted:#8a8073;--sage:#8fa08a;--pink:#e3b9bb;--border:#ece3d6}}
*{{box-sizing:border-box}}body{{margin:0;padding:32px 20px;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
.wrap{{max-width:1040px;margin:0 auto}}h1{{font-family:Georgia,"Times New Roman",serif;font-style:italic;font-size:28px;margin:0 0 4px;display:flex;align-items:center;gap:10px}}
h1 svg{{width:30px;height:30px}}.subtitle{{color:var(--muted);font-size:14px;margin-bottom:20px}}
.bar{{display:flex;align-items:center;gap:14px;margin-bottom:14px;font-size:12px;color:var(--muted)}}
button{{border:1px solid var(--border);background:transparent;color:var(--text);border-radius:8px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer}}button:hover{{background:#f1ede4}}
table{{width:100%;border-collapse:collapse;background:var(--card);border-radius:14px;overflow:hidden;border:1px solid var(--border)}}
th{{text-align:left;font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);padding:12px 16px;border-bottom:1px solid var(--border)}}
td{{padding:14px 16px;border-bottom:1px solid var(--border);font-size:14px;vertical-align:middle}}tr:last-child td{{border-bottom:none}}
a{{color:var(--text);text-decoration:none;font-weight:500}}a:hover{{text-decoration:underline}}
.site{{font-size:11px;color:var(--muted);margin-top:2px}}.num{{font-variant-numeric:tabular-nums;white-space:nowrap}}.checked{{color:var(--muted);font-size:12px;white-space:nowrap}}
.badge{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}}
.badge-offer{{background:color-mix(in srgb,var(--sage) 25%,white);color:#3f5c3a}}.badge-wait{{background:#f1ede4;color:var(--muted)}}
.badge-drop{{background:#e8efe6;color:#3f5c3a;border:1px solid #cfdccb}}.badge-unknown{{background:color-mix(in srgb,var(--pink) 30%,white);color:#8a4a4f}}
footer{{font-size:12px;color:var(--muted);margin-top:18px}}
@media (max-width:760px){{table,thead,tbody,tr,td,th{{display:block}}thead{{display:none}}tr{{border-bottom:1px solid var(--border);padding:8px 0}}td{{border:none;padding:6px 16px}}}}
</style></head><body><div class="wrap">
<h1>{logo}PriceWatch</h1>
<div class="subtitle">Panel de solo lectura · copia publicada el {published}</div>
<div class="bar"><span>Última comprobación: {html_lib.escape(last)}</span><button type="button" onclick="pwRefresh(this)">Recargar precios ahora</button><button type="button" onclick="pwLogout()">Cerrar sesión</button></div>
<table><thead><tr><th>Artículo</th><th>Precio actual</th><th>Histórico</th><th>Objetivo</th><th>Estado</th><th>Últ. comprobación</th></tr></thead><tbody>{body}</tbody></table>
<footer>«Recargar precios ahora» muestra la última copia publicada. Para añadir o actualizar artículos usa el panel local y vuelve a ejecutar ./publish.sh.</footer>
</div></body></html>"""


# ----------------------------------------------------------------------------
# Credenciales
# ----------------------------------------------------------------------------


def check_password(user, password):
    if len(password) < MIN_PASSWORD_LEN:
        return f"La contraseña debe tener al menos {MIN_PASSWORD_LEN} caracteres (mejor una frase larga)."
    if password.lower() == user.strip().lower() or user.strip().lower() in password.lower():
        return "La contraseña no puede contener el usuario."
    if len(set(password)) < 5:
        return "La contraseña es demasiado repetitiva."
    return None


def ask_credentials():
    user = os.environ.get("PRICEWATCH_USER") or input("Usuario para entrar al panel: ").strip()
    if not user:
        sys.exit("El usuario no puede estar vacío.")
    env_pass = os.environ.get("PRICEWATCH_PASS")  # solo para automatizar; no la dejes en el historial del shell
    if env_pass:
        password = env_pass
    else:
        password = getpass.getpass("Contraseña (no se muestra): ")
        if getpass.getpass("Repite la contraseña: ") != password:
            sys.exit("Las contraseñas no coinciden.")
    problem = check_password(user, password)
    if problem:
        sys.exit(problem)
    return user, password


# ----------------------------------------------------------------------------
# Principal
# ----------------------------------------------------------------------------


def build(out_dir, remember=False, creds=None):
    from check_prices import load_json, CONFIG_PATH, STATE_PATH

    config = load_json(CONFIG_PATH, {"items": [], "notifications": {}})
    state = load_json(STATE_PATH, {})
    page = render_public_page(config, state)

    if KEY_PATH.exists() and creds is None:
        saved = json.loads(KEY_PATH.read_text())
        salt, bits, iters = bytes.fromhex(saved["salt"]), bytes.fromhex(saved["key"]), saved["it"]
        print("Usando la clave guardada en .site_key (no se piden credenciales).")
    else:
        user, password = creds or ask_credentials()
        salt, iters = os.urandom(16), PBKDF2_ITERATIONS
        print("Derivando la clave (PBKDF2, unos segundos)…")
        bits = derive_bits(user, password, salt, iters)
        if remember:
            KEY_PATH.write_text(json.dumps({"salt": salt.hex(), "key": bits.hex(), "it": iters}))
            os.chmod(KEY_PATH, 0o600)
            print("Clave guardada en .site_key (ignorada por git). Contiene la clave derivada, no la contraseña.")

    payload = encrypt_page(page, bits, salt, iters)
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    assert "__PAYLOAD__" in template
    site = template.replace("__PAYLOAD__", json.dumps(payload))

    # Comprobacion de seguridad: nada legible en el resultado.
    secrets = [it.get("name", "") for it in config.get("items", [])] + [it.get("url", "") for it in config.get("items", [])]
    secrets.append(config.get("notifications", {}).get("ntfy_topic", ""))
    leaked = [x for x in secrets if x and x in site]
    if leaked:
        sys.exit(f"ABORTADO: el resultado contiene datos en claro: {leaked[:2]}")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(site, encoding="utf-8")
    (out / ".nojekyll").write_text("")
    print(f"Panel cifrado generado en {out / 'index.html'} ({len(site) // 1024} KB, {len(config.get('items', []))} artículos).")
    return out / "index.html"


def main():
    ap = argparse.ArgumentParser(description="Genera el panel cifrado para GitHub Pages")
    ap.add_argument("--out", default=str(BASE_DIR / "docs"))
    ap.add_argument("--remember", action="store_true", help="guarda la clave derivada en .site_key")
    ap.add_argument("--forget", action="store_true", help="borra .site_key")
    args = ap.parse_args()
    if args.forget:
        if KEY_PATH.exists():
            KEY_PATH.write_bytes(b"\0" * KEY_PATH.stat().st_size)
            KEY_PATH.unlink()
        print(".site_key eliminado.")
        return
    build(args.out, remember=args.remember)


if __name__ == "__main__":
    main()
