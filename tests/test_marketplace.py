"""Integration tests for the Marketplace server.

Run: python -m unittest discover -s tests -v
"""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server as srv  # noqa: E402


class MarketplaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data_path = Path(cls.tmp.name) / "data.json"
        srv.STORE = srv.Marketplace(cls.data_path, seed=True)
        cls.httpd = srv.make_server(0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        empty = Path(self.tmp.name) / "fresh.json"
        (self.tmp.name and empty).unlink(missing_ok=True)
        srv.STORE = srv.Marketplace(empty, seed=False)

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        conn.request(method, path, payload, headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, (json.loads(raw) if raw else None)

    def make_product(self, **overrides):
        body = {
            "title": "Widget", "price_cents": 4999, "category": "electronics",
            "condition": "new", "seller": "acme", "stock": 3, "description": "A fine widget",
        }
        body.update(overrides)
        status, product = self.call("POST", "/api/products", body)
        self.assertEqual(status, 201, product)
        return product

    # -- catalogue ---------------------------------------------------------
    def test_seed_catalogue_present_in_fresh_store_class(self):
        fresh = srv.Marketplace(Path(self.tmp.name) / "seeded.json")
        listing = fresh.list()
        self.assertEqual(len(listing), len(srv.SEED_PRODUCTS))

    def test_create_and_get(self):
        product = self.make_product()
        status, fetched = self.call("GET", f"/api/products/{product['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["title"], "Widget")
        status, _ = self.call("GET", "/api/products/missing")
        self.assertEqual(status, 404)

    def test_validation_rejects_bad_listings(self):
        bad_bodies = [
            {"title": ""},
            {"price_cents": 0},
            {"price_cents": -10},
            {"price_cents": "lots"},
            {"category": "spaceships"},
            {"condition": "shiny"},
            {"seller": ""},
            {"stock": -2},
        ]
        base = {"title": "X", "price_cents": 100, "category": "home",
                "condition": "new", "seller": "s", "stock": 1}
        for bad in bad_bodies:
            body = {**base, **bad}
            status, _ = self.call("POST", "/api/products", body)
            self.assertEqual(status, 400, body)

    def test_search_filter_and_sort(self):
        self.make_product(title="Red Bicycle", price_cents=90000, category="sports")
        self.make_product(title="Blue Bicycle Bell", price_cents=1200, category="sports")
        self.make_product(title="Red Book", price_cents=2500, category="books")

        _, data = self.call("GET", "/api/products?q=bicycle")
        self.assertEqual(len(data["products"]), 2)
        _, data = self.call("GET", "/api/products?category=books")
        self.assertEqual([p["title"] for p in data["products"]], ["Red Book"])
        _, data = self.call("GET", "/api/products?max_price_cents=3000")
        self.assertEqual(len(data["products"]), 2)
        _, data = self.call("GET", "/api/products?sort=price-asc")
        prices = [p["price_cents"] for p in data["products"]]
        self.assertEqual(prices, sorted(prices))

    def test_update_and_delete(self):
        product = self.make_product()
        status, updated = self.call("PATCH", f"/api/products/{product['id']}", {"price_cents": 3999, "stock": 7})
        self.assertEqual(status, 200)
        self.assertEqual(updated["price_cents"], 3999)
        self.assertEqual(updated["stock"], 7)
        status, _ = self.call("DELETE", f"/api/products/{product['id']}")
        self.assertEqual(status, 204)
        status, _ = self.call("GET", f"/api/products/{product['id']}")
        self.assertEqual(status, 404)

    # -- purchasing ----------------------------------------------------------
    def test_buy_decrements_stock_and_creates_order(self):
        product = self.make_product(stock=3, price_cents=1000)
        status, order = self.call("POST", f"/api/products/{product['id']}/buy",
                                  {"quantity": 2, "buyer": "tama"})
        self.assertEqual(status, 201)
        self.assertEqual(order["total_cents"], 2000)
        self.assertEqual(order["buyer"], "tama")
        _, after = self.call("GET", f"/api/products/{product['id']}")
        self.assertEqual(after["stock"], 1)
        _, orders = self.call("GET", "/api/orders")
        self.assertEqual(len(orders["orders"]), 1)

    def test_oversell_is_rejected(self):
        product = self.make_product(stock=1)
        status, _ = self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 2})
        self.assertEqual(status, 409)
        status, order = self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 1})
        self.assertEqual(status, 201)
        # Now sold out: any further purchase must fail without going negative.
        status, _ = self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 1})
        self.assertEqual(status, 409)
        _, after = self.call("GET", f"/api/products/{product['id']}")
        self.assertEqual(after["stock"], 0)

    def test_buy_errors(self):
        status, _ = self.call("POST", "/api/products/nope/buy", {"quantity": 1})
        self.assertEqual(status, 404)
        product = self.make_product()
        status, _ = self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 0})
        self.assertEqual(status, 400)

    def test_stats_and_persistence(self):
        product = self.make_product(price_cents=2000, category="books", stock=2)
        self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 1, "buyer": "b"})
        self.call("POST", f"/api/products/{product['id']}/buy", {"quantity": 1, "buyer": "b"})
        status, stats = self.call("GET", "/api/stats")
        self.assertEqual(stats["orders"], 2)
        self.assertEqual(stats["revenue_cents"], 4000)
        self.assertEqual(stats["sold_out"], 1)
        self.assertEqual(stats["by_category"].get("books"), 1)

        reloaded = srv.Marketplace(srv.STORE.path, seed=False)
        self.assertEqual(len(reloaded.list_orders()), 2)
        self.assertEqual(reloaded.get(product["id"])["stock"], 0)


if __name__ == "__main__":
    unittest.main()
