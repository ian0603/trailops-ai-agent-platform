from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from .catalog import Catalog

ROOT = Path(__file__).resolve().parents[1]


class OrderStore:
    """SQLite-backed carts/orders owned by the Orders MCP server."""

    def __init__(self, db_path: str | Path | None = None, catalog: Catalog | None = None):
        self.db_path = str(db_path or os.getenv("ORDERS_DB", ROOT / "data" / "orders.db"))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.catalog = catalog or Catalog()
        self._init_db()
        self._seed_demo_order()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS carts (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'open',
                    discount_percent INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cart_items (
                    cart_id TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    size TEXT,
                    quantity INTEGER NOT NULL,
                    unit_price INTEGER NOT NULL,
                    PRIMARY KEY (cart_id, sku, size)
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    cart_id TEXT,
                    customer TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                """
            )

    def _seed_demo_order(self) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO orders(id, cart_id, customer, total, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("ORD-DEMO-001", None, "demo-customer", 5280, "paid", time.time()),
            )

    def audit(self, action: str, payload: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO audit_log(ts, action, payload) VALUES (?, ?, ?)",
                (time.time(), action, json.dumps(payload, ensure_ascii=False)),
            )

    def create_cart(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            raise ValueError("購物車至少需要一項商品")
        normalized = []
        for item in items:
            sku = str(item["sku"])
            size = str(item["size"]) if item.get("size") is not None else None
            quantity = int(item.get("quantity", 1))
            if quantity < 1 or quantity > 10:
                raise ValueError("單項商品數量必須介於 1 到 10")
            inventory = self.catalog.check_inventory(sku, size, quantity)
            if not inventory["available"]:
                raise ValueError(f"{inventory['name']} {size or ''} 缺貨，無法加入購物車")
            product = self.catalog.get(sku, size)
            normalized.append((sku, size, quantity, int(product["price"])))
        cart_id = "CART-" + uuid.uuid4().hex[:8].upper()
        with self.connect() as conn:
            conn.execute("INSERT INTO carts(id, created_at) VALUES (?, ?)", (cart_id, time.time()))
            conn.executemany(
                "INSERT INTO cart_items(cart_id, sku, size, quantity, unit_price) VALUES (?, ?, ?, ?, ?)",
                [(cart_id, sku, size, qty, price) for sku, size, qty, price in normalized],
            )
        self.audit("create_cart", {"cart_id": cart_id, "items": items})
        return self.get_cart(cart_id)

    def get_cart(self, cart_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            cart = conn.execute("SELECT * FROM carts WHERE id = ?", (cart_id,)).fetchone()
            if cart is None:
                raise ValueError(f"找不到購物車 {cart_id}")
            rows = conn.execute(
                "SELECT * FROM cart_items WHERE cart_id = ? ORDER BY sku", (cart_id,)
            ).fetchall()
        items = []
        subtotal = 0
        for row in rows:
            product = self.catalog.get(row["sku"], row["size"])
            line_total = row["quantity"] * row["unit_price"]
            subtotal += line_total
            items.append(
                {
                    "sku": row["sku"],
                    "name": product["name"],
                    "size": row["size"],
                    "quantity": row["quantity"],
                    "unit_price": row["unit_price"],
                    "line_total": line_total,
                }
            )
        discount = round(subtotal * cart["discount_percent"] / 100)
        shipping = 0 if subtotal - discount >= 2000 or subtotal == 0 else 80
        return {
            "cart_id": cart_id,
            "status": cart["status"],
            "items": items,
            "subtotal": subtotal,
            "discount_percent": cart["discount_percent"],
            "discount": discount,
            "shipping": shipping,
            "total": subtotal - discount + shipping,
        }

    def create_order(self, cart_id: str, customer: str = "demo-customer") -> dict[str, Any]:
        cart = self.get_cart(cart_id)
        order_id = "ORD-" + uuid.uuid4().hex[:8].upper()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO orders(id, cart_id, customer, total, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (order_id, cart_id, customer, cart["total"], "created", time.time()),
            )
            conn.execute("UPDATE carts SET status = 'ordered' WHERE id = ?", (cart_id,))
        self.audit("create_order", {"order_id": order_id, "cart_id": cart_id, "total": cart["total"]})
        return {"order_id": order_id, "status": "created", "total": cart["total"], "cart": cart}

    def get_order(self, order_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise ValueError(f"找不到訂單 {order_id}")
        return dict(row)

    @staticmethod
    def _require_approval(human_approval: bool, approval_id: str | None) -> None:
        if not human_approval or not approval_id:
            raise PermissionError("危險操作必須附真人批准紀錄 approval_id")

    def apply_discount(
        self,
        cart_id: str,
        percent: int,
        human_approval: bool = False,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_approval(human_approval, approval_id)
        if percent < 0 or percent > 10:
            raise ValueError("Agent 可申請的折扣上限為 10%，超過需店長另行核准")
        self.get_cart(cart_id)
        with self.connect() as conn:
            conn.execute("UPDATE carts SET discount_percent = ? WHERE id = ?", (percent, cart_id))
        self.audit("apply_discount", {"cart_id": cart_id, "percent": percent, "approval_id": approval_id})
        return self.get_cart(cart_id)

    def cancel_order(
        self,
        order_id: str,
        reason: str = "",
        human_approval: bool = False,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_approval(human_approval, approval_id)
        self.get_order(order_id)
        with self.connect() as conn:
            conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
        self.audit("cancel_order", {"order_id": order_id, "reason": reason, "approval_id": approval_id})
        return self.get_order(order_id)

    def issue_refund(
        self,
        order_id: str,
        amount: int | None = None,
        reason: str = "",
        human_approval: bool = False,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        self._require_approval(human_approval, approval_id)
        order = self.get_order(order_id)
        refund_amount = int(amount if amount is not None else order["total"])
        if refund_amount <= 0 or refund_amount > order["total"]:
            raise ValueError("退款金額必須大於 0 且不得超過訂單總額")
        with self.connect() as conn:
            conn.execute("UPDATE orders SET status = 'refunded' WHERE id = ?", (order_id,))
        result = {**self.get_order(order_id), "refund_amount": refund_amount, "reason": reason}
        self.audit("issue_refund", {"order_id": order_id, "amount": refund_amount, "approval_id": approval_id})
        return result
