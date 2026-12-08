"""Marketplace — a listing/shopping app on the Python standard library only.

Sellers create listings; buyers search, filter and purchase. Purchases create
orders and decrement stock atomically under one lock. State persists to a
JSON file; a fresh install seeds a small catalogue so the shop is never empty.

Run:  python server.py            (port 8030, or $PORT)
Test: python -m unittest discover -s tests -v
"""

import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_FILE = ROOT / "data.json"

CATEGORIES = ["electronics", "home", "fashion", "books", "sports", "other"]
CONDITIONS = ["new", "like-new", "used", "refurbished"]

SEED_PRODUCTS = [
    ("ThinkPad X1 Carbon (2022)", 74900, "electronics", "refurbished", "techrewind", "16GB RAM, 512GB SSD, battery at 91%. Fresh thermal paste.", 3),
    ("Mechanical keyboard 75%", 8900, "electronics", "new", "keyforge", "Hot-swappable switches, PBT keycaps, tri-mode connectivity.", 24),
    ("Ergonomic desk chair", 21500, "home", "used", "officeoutlet", "Lumbar support, adjustable arms, minimal wear on the fabric.", 2),
    ("Desk lamp with wireless charger", 3400, "home", "new", "lumina", "Warm-to-cool colour temperature, 15W Qi charging base.", 41),
    ("Running shoes, size 43", 6200, "fashion", "like-new", "strideandsell", "Worn twice indoors only. Original box included.", 1),
    ("Denim jacket, medium", 2800, "fashion", "used", "retrothread", "Vintage wash, all buttons intact, from a smoke-free home.", 6),
    ("The Pragmatic Programmer (20th Anniv.)", 3900, "books", "like-new", "codebooks", "Hardcover, no markings, read once with care.", 8),
    ("Trail running backpack 20L", 5400, "sports", "new", "summitgear", "Hydration sleeve, rain cover, hip belt pockets.", 15),
    ("Adjustable dumbbell set 2x24kg", 12900, "sports", "used", "ironworks", "Dial-adjustable, both handles and stand included.", 2),
    ("Film camera, point & shoot", 9600, "electronics", "used", "analogarchive", "Fully serviced, new light seals, tested with a roll.", 1),
]


class Marketplace:
    """Thread-safe catalogue + orders, JSON-persisted."""

    def __init__(self, path: Path, seed: bool = True):
        self.path = path
        self.lock = threading.Lock()
        self.products: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self._load()
        if seed and not self.products and not self.path.exists():
            for title, price, cat, cond, seller, desc, stock in SEED_PRODUCTS:
                self._insert(title, price, cat, cond, seller, desc, stock)
            with self.lock:
                self._save_locked()

    # -- persistence -----------------------------------------------------
    def _load(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return
        for product in raw.get("products", []):
            self.products[product["id"]] = product
        for order in raw.get("orders", []):
            self.orders[order["id"]] = order

    def _save_locked(self):
        tmp = self.path.with_suffix(".json.tmp")
        payload = {
            "products": sorted(self.products.values(), key=lambda p: -p["created_at"]),
            "orders": sorted(self.orders.values(), key=lambda o: -o["created_at"]),
        }
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # -- products ----------------------------------------------------------
    def _insert(self, title, price_cents, category, condition, seller, description, stock):
        now = time.time()
        product = {
            "id": uuid.uuid4().hex,
            "title": title,
            "price_cents": price_cents,
            "category": category,
            "condition": condition,
            "seller": seller,
            "description": description,
            "stock": stock,
            "created_at": now,
            "updated_at": now,
        }
        self.products[product["id"]] = product
        return product

    def create(self, data: dict) -> dict:
        with self.lock:
            product = self._insert(
                data["title"], data["price_cents"], data["category"], data["condition"],
                data["seller"], data.get("description", ""), data["stock"],
            )
            self._save_locked()
            return dict(product)

    def get(self, product_id: str):
        with self.lock:
            product = self.products.get(product_id)
            return dict(product) if product else None

    def list(self, category=None, query=None, max_price_cents=None, in_stock_only=False,
             sort="newest") -> list[dict]:
        with self.lock:
            items = [dict(p) for p in self.products.values()]
        if category:
            items = [p for p in items if p["category"] == category]
        if query:
            needle = query.lower()
            items = [p for p in items if needle in p["title"].lower() or needle in p["description"].lower()]
        if max_price_cents is not None:
            items = [p for p in items if p["price_cents"] <= max_price_cents]
        if in_stock_only:
            items = [p for p in items if p["stock"] > 0]
        if sort == "price-asc":
            items.sort(key=lambda p: p["price_cents"])
        elif sort == "price-desc":
            items.sort(key=lambda p: -p["price_cents"])
        elif sort == "title":
            items.sort(key=lambda p: p["title"].lower())
        else:
            items.sort(key=lambda p: -p["created_at"])
        return items

    def update(self, product_id: str, fields: dict):
        with self.lock:
            product = self.products.get(product_id)
            if product is None:
                return None
            for key in ("title", "price_cents", "category", "condition", "description", "stock"):
                if key in fields:
                    product[key] = fields[key]
            product["updated_at"] = time.time()
            self._save_locked()
            return dict(product)

    def delete(self, product_id: str) -> bool:
        with self.lock:
            if product_id not in self.products:
                return False
            del self.products[product_id]
            self._save_locked()
            return True

    # -- orders --------------------------------------------------------------
    def buy(self, product_id: str, quantity: int, buyer: str):
        """Returns (order, error). error is (status, message) on failure."""
        with self.lock:
            product = self.products.get(product_id)
            if product is None:
                return None, (404, "product not found")
            if quantity < 1:
                return None, (400, "quantity must be at least 1")
            if quantity > product["stock"]:
                return None, (409, f"only {product['stock']} in stock")
            product["stock"] -= quantity
            product["updated_at"] = time.time()
            order = {
                "id": uuid.uuid4().hex,
                "product_id": product_id,
                "title": product["title"],
                "unit_price_cents": product["price_cents"],
                "quantity": quantity,
                "total_cents": product["price_cents"] * quantity,
                "buyer": buyer,
                "created_at": time.time(),
            }
            self.orders[order["id"]] = order
            self._save_locked()
            return dict(order), None

    def list_orders(self) -> list[dict]:
        with self.lock:
            return sorted((dict(o) for o in self.orders.values()), key=lambda o: -o["created_at"])

    def stats(self) -> dict:
        with self.lock:
            products = list(self.products.values())
            orders = list(self.orders.values())
        by_category = {}
        for product in products:
            by_category[product["category"]] = by_category.get(product["category"], 0) + 1
        return {
            "listings": len(products),
            "in_stock": sum(1 for p in products if p["stock"] > 0),
            "sold_out": sum(1 for p in products if p["stock"] == 0),
            "orders": len(orders),
            "revenue_cents": sum(o["total_cents"] for o in orders),
            "units_sold": sum(o["quantity"] for o in orders),
            "by_category": by_category,
        }


STORE = Marketplace(DATA_FILE)


def validate_listing(body: dict):
    """Returns (cleaned, error_message)."""
    if not isinstance(body, dict):
        return None, "JSON object body required"
    title = str(body.get("title", "")).strip()
    if not title or len(title) > 120:
        return None, "title is required (1-120 chars)"
    try:
        price = int(body.get("price_cents"))
    except (TypeError, ValueError):
        return None, "price_cents must be a positive integer"
    if price <= 0 or price > 10_000_000:
        return None, "price_cents out of range"
    category = body.get("category", "other")
    if category not in CATEGORIES:
        return None, f"category must be one of {CATEGORIES}"
    condition = body.get("condition", "used")
    if condition not in CONDITIONS:
        return None, f"condition must be one of {CONDITIONS}"
    seller = str(body.get("seller", "")).strip()
    if not seller or len(seller) > 40:
        return None, "seller is required (1-40 chars)"
    try:
        stock = int(body.get("stock", 1))
    except (TypeError, ValueError):
        return None, "stock must be a non-negative integer"
    if stock < 0 or stock > 100000:
        return None, "stock out of range"
    description = str(body.get("description", ""))[:1000]
    return {
        "title": title, "price_cents": price, "category": category,
        "condition": condition, "seller": seller, "description": description,
        "stock": stock,
    }, None


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Marketplace/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str):
        if not path.exists():
            self._send_json(404, {"error": "not found"})
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        if path == "/api/products":
            max_price = params.get("max_price_cents", [None])[0]
            try:
                max_price = int(max_price) if max_price is not None else None
            except ValueError:
                max_price = None
            items = STORE.list(
                category=params.get("category", [None])[0],
                query=params.get("q", [None])[0],
                max_price_cents=max_price,
                in_stock_only=params.get("in_stock", [""])[0] in ("1", "true"),
                sort=params.get("sort", ["newest"])[0],
            )
            self._send_json(200, {"products": items})
        elif path == "/api/orders":
            self._send_json(200, {"orders": STORE.list_orders()})
        elif path == "/api/stats":
            self._send_json(200, STORE.stats())
        elif path.startswith("/api/products/"):
            product = STORE.get(path[len("/api/products/"):])
            if product:
                self._send_json(200, product)
            else:
                self._send_json(404, {"error": "product not found"})
        elif path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        elif path == "/app.js":
            self._send_file(STATIC_DIR / "app.js", "text/javascript; charset=utf-8")
        elif path == "/style.css":
            self._send_file(STATIC_DIR / "style.css", "text/css; charset=utf-8")
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._body()
        if body is None:
            self._send_json(400, {"error": "invalid JSON body"})
            return
        if path == "/api/products":
            cleaned, error = validate_listing(body)
            if error:
                self._send_json(400, {"error": error})
                return
            self._send_json(201, STORE.create(cleaned))
        elif path.startswith("/api/products/") and path.endswith("/buy"):
            product_id = path[len("/api/products/"):-len("/buy")]
            try:
                quantity = int(body.get("quantity", 1))
            except (TypeError, ValueError):
                quantity = 0
            buyer = str(body.get("buyer", "anonymous")).strip()[:40] or "anonymous"
            order, error = STORE.buy(product_id, quantity, buyer)
            if error:
                self._send_json(error[0], {"error": error[1]})
            else:
                self._send_json(201, order)
        else:
            self._send_json(404, {"error": "not found"})

    def do_PATCH(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/products/"):
            self._send_json(404, {"error": "not found"})
            return
        body = self._body()
        if body is None:
            self._send_json(400, {"error": "invalid JSON body"})
            return
        fields = {}
        for key in ("title", "price_cents", "category", "condition", "description", "stock"):
            if key in body:
                fields[key] = body[key]
        product = STORE.update(path[len("/api/products/"):], fields)
        if product is None:
            self._send_json(404, {"error": "product not found"})
        else:
            self._send_json(200, product)

    def do_DELETE(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/products/"):
            self._send_json(404, {"error": "not found"})
            return
        if STORE.delete(path[len("/api/products/"):]):
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send_json(404, {"error": "product not found"})


def make_server(port: int) -> QuietServer:
    return QuietServer(("127.0.0.1", port), Handler)


def main():
    port = int(os.environ.get("PORT", "8030"))
    server = make_server(port)
    print(f"Marketplace on http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
