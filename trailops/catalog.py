from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PRODUCTS = ROOT / "data" / "products.json"


def load_products(path: str | Path | None = None) -> list[dict[str, Any]]:
    product_path = Path(path or os.getenv("PRODUCTS_PATH", DEFAULT_PRODUCTS))
    data = json.loads(product_path.read_text(encoding="utf-8"))
    return data["products"]


def stock_for(product: dict[str, Any], size: str | None = None) -> int:
    sizes = product.get("sizes")
    if isinstance(sizes, dict):
        if size is not None:
            return int(sizes.get(str(size), 0))
        return sum(int(v) for v in sizes.values())
    return int(product.get("stock", 0))


def public_product(product: dict[str, Any], size: str | None = None) -> dict[str, Any]:
    result = dict(product)
    result["stock_for_size"] = stock_for(product, size)
    result["requested_size"] = size
    return result


class Catalog:
    """Product catalog owned by the Catalog MCP server."""

    def __init__(self, products: list[dict[str, Any]] | None = None):
        self.products = products if products is not None else load_products()
        self.by_sku = {p["sku"]: p for p in self.products}

    def search(
        self,
        query: str = "",
        category: str | None = None,
        max_price: int | None = None,
        size: str | None = None,
        min_waterproof_mm: int | None = None,
        min_capacity_l: int | None = None,
        in_stock_only: bool = False,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        terms = [t.lower() for t in query.replace("，", " ").split() if t.strip()]
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for product in self.products:
            if category and product["category"] != category:
                continue
            if max_price is not None and product["price"] > max_price:
                continue
            attrs = product.get("attributes", {})
            if min_waterproof_mm is not None and attrs.get("waterproof_mm", 0) < min_waterproof_mm:
                continue
            if min_capacity_l is not None and attrs.get("capacity_l", 0) < min_capacity_l:
                continue
            if in_stock_only and stock_for(product, size) <= 0:
                continue
            haystack = " ".join(
                [product["sku"], product["name"], product["category"], product["description"], *product.get("tags", [])]
            ).lower()
            score = sum(3 if term in product["name"].lower() else 1 for term in terms if term in haystack)
            if query and score == 0 and not category:
                continue
            scored.append((score, -product["price"], product))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [public_product(p, size) for _, _, p in scored[: max(1, min(limit, 20))]]

    def get(self, sku: str, size: str | None = None) -> dict[str, Any]:
        if sku not in self.by_sku:
            raise ValueError(f"找不到商品 {sku}")
        return public_product(self.by_sku[sku], size)

    def check_inventory(self, sku: str, size: str | None = None, quantity: int = 1) -> dict[str, Any]:
        product = self.get(sku, size)
        stock = product["stock_for_size"]
        return {
            "sku": sku,
            "name": product["name"],
            "size": size,
            "stock": stock,
            "quantity": quantity,
            "available": stock >= quantity,
        }
