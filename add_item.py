#!/usr/bin/env python3
"""
Anade un articulo nuevo a config.json de forma interactiva.

- Si la URL es de uniqlo.com y tiene talla/color seleccionados en la URL
  (colorDisplayCode / sizeDisplayCode), detecta esos datos automaticamente.
- Para cualquier otra tienda, se guarda como articulo "generic": el script
  principal intentara extraer el precio via datos estructurados (JSON-LD)
  o Open Graph. Si falla, se puede anadir a mano un "price_regex" en
  config.json (ver README.md).

Uso:
    python3 add_item.py
"""
import json
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse, parse_qs

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


def slugify(text):
    text = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    slug = re.sub(r"[\s_-]+", "-", text)[:40]
    return slug or secrets.token_hex(3)


def parse_uniqlo(url):
    m = re.search(r"/products/([A-Za-z0-9]+-\d+)/", url)
    if not m:
        return None
    product_code = m.group(1)
    qs = parse_qs(urlparse(url).query)
    color = qs.get("colorDisplayCode", [None])[0]
    size = qs.get("sizeDisplayCode", [None])[0]
    pld = qs.get("pldDisplayCode", [None])[0]
    if not (color and size):
        return None
    item = {"site": "uniqlo", "product_code": product_code, "color_code": color, "size_code": size}
    if pld:
        item["pld_code"] = pld
    return item


def main():
    print("=== Anadir articulo a PriceWatch ===")
    url = input("URL del producto (con talla/color ya seleccionados si aplica): ").strip()
    name = input("Nombre para identificarlo (ej. 'Jersey punto Zara, talla M'): ").strip()
    target_raw = input("Precio objetivo en EUR (avisa si baja a este precio o menos): ").strip()
    target = float(target_raw.replace(",", "."))

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {
        "notifications": {"ntfy_topic": "", "macos_notification": True},
        "items": [],
    }

    item = None
    if "uniqlo.com" in url:
        item = parse_uniqlo(url)
        if item is None:
            print(
                "Aviso: es una URL de Uniqlo pero no lleva talla/color en la URL "
                "(colorDisplayCode/sizeDisplayCode). Elige la talla en la web antes "
                "de copiar el enlace, o se guardara como generico (menos fiable)."
            )
    if item is None:
        item = {"site": "generic"}

    base_id = slugify(name)
    existing_ids = {it["id"] for it in config.get("items", [])}
    item_id = base_id
    n = 2
    while item_id in existing_ids:
        item_id = f"{base_id}-{n}"
        n += 1

    item.update(
        {
            "id": item_id,
            "name": name,
            "url": url,
            "target_price": target,
            "currency": "EUR",
            "active": True,
        }
    )
    config.setdefault("items", []).append(item)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nAnadido: {item['name']}  (id: {item_id}, tipo: {item['site']}, objetivo: {target:.2f} EUR)")
    print("Puedes probarlo ya con: python3 check_prices.py -v")


if __name__ == "__main__":
    main()
