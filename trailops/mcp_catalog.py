from __future__ import annotations

import argparse
import os
from typing import Any

from .catalog import Catalog
from .mcp_protocol import MCPServer
from .rag import RagService

OBJECT = {"type": "object", "additionalProperties": False}


def build_server(catalog: Catalog | None = None, rag: RagService | None = None) -> MCPServer:
    catalog = catalog or Catalog()
    rag = rag or RagService()
    server = MCPServer(
        "trailops-catalog",
        "登山用品商品、庫存與知識庫 MCP server。推薦前先查規格、政策與指定尺寸庫存。",
    )

    @server.tool(
        "search_products",
        "依關鍵字、類別、預算、尺寸、防水係數或容量搜尋登山用品。",
        {
            **OBJECT,
            "properties": {
                "query": {"type": "string", "maxLength": 200},
                "category": {"type": ["string", "null"]},
                "max_price": {"type": ["integer", "null"], "minimum": 0},
                "size": {"type": ["string", "null"]},
                "min_waterproof_mm": {"type": ["integer", "null"], "minimum": 0},
                "min_capacity_l": {"type": ["integer", "null"], "minimum": 0},
                "in_stock_only": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
        },
        read_only=True,
    )
    def search_products(**kwargs: Any) -> list[dict[str, Any]]:
        return catalog.search(**kwargs)

    @server.tool(
        "get_product",
        "取得單一商品的完整規格、價格與指定尺寸庫存。",
        {
            **OBJECT,
            "properties": {"sku": {"type": "string"}, "size": {"type": ["string", "null"]}},
            "required": ["sku"],
        },
        read_only=True,
    )
    def get_product(sku: str, size: str | None = None) -> dict[str, Any]:
        return catalog.get(sku, size)

    @server.tool(
        "check_inventory",
        "確認商品指定尺寸是否有足夠庫存。",
        {
            **OBJECT,
            "properties": {
                "sku": {"type": "string"},
                "size": {"type": ["string", "null"]},
                "quantity": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["sku"],
        },
        read_only=True,
    )
    def check_inventory(sku: str, size: str | None = None, quantity: int = 1) -> dict[str, Any]:
        return catalog.check_inventory(sku, size, quantity)

    @server.tool(
        "search_knowledge",
        "從向量知識庫檢索商品規格、尺寸、退換貨、保固與登山安全文件，並回傳引用。",
        {
            **OBJECT,
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 300},
                "k": {"type": "integer", "minimum": 1, "maximum": 8},
                "source": {"type": ["string", "null"]},
            },
            "required": ["query"],
        },
        read_only=True,
    )
    def search_knowledge(query: str, k: int = 3, source: str | None = None) -> list[dict[str, Any]]:
        return rag.search(query, k=k, source=source)

    server.add_resource(
        "catalog://policy-summary",
        "商店政策摘要",
        "退換貨 30 天；滿 NT$2,000 免運；退款、取消與折扣需真人確認。",
    )
    server.add_prompt(
        "grounded_recommendation",
        "附引用推薦登山裝備",
        "先查知識庫與庫存，再依海拔、季節、尺寸和預算推薦；每個關鍵規格附來源。",
    )
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="TrailOps Catalog MCP server")
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8001")))
    args = parser.parse_args()
    server = build_server()
    if args.stdio:
        server.serve_stdio()
    else:
        server.serve_http(args.host, args.port)


if __name__ == "__main__":
    main()
