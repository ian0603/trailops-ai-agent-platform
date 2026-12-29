from __future__ import annotations

import argparse
import os
from typing import Any

from .mcp_protocol import MCPServer
from .orders import OrderStore

OBJECT = {"type": "object", "additionalProperties": False}
APPROVAL = {
    "human_approval": {"type": "boolean"},
    "approval_id": {"type": ["string", "null"]},
}


def build_server(store: OrderStore | None = None) -> MCPServer:
    store = store or OrderStore()
    server = MCPServer(
        "trailops-orders",
        "登山用品購物車與訂單 MCP server。退款、取消與折扣是危險工具，必須附真人批准紀錄。",
    )

    @server.tool(
        "create_cart",
        "建立購物車；建立前逐項確認庫存並計算總額。",
        {
            **OBJECT,
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "sku": {"type": "string"},
                            "size": {"type": ["string", "null"]},
                            "quantity": {"type": "integer", "minimum": 1, "maximum": 10},
                        },
                        "required": ["sku"],
                    },
                }
            },
            "required": ["items"],
        },
        read_only=False,
    )
    def create_cart(items: list[dict[str, Any]]) -> dict[str, Any]:
        return store.create_cart(items)

    @server.tool(
        "get_cart",
        "查詢購物車內容、折扣、運費與總額。",
        {**OBJECT, "properties": {"cart_id": {"type": "string"}}, "required": ["cart_id"]},
        read_only=True,
    )
    def get_cart(cart_id: str) -> dict[str, Any]:
        return store.get_cart(cart_id)

    @server.tool(
        "create_order",
        "由購物車建立模擬訂單，不處理真實付款。",
        {
            **OBJECT,
            "properties": {
                "cart_id": {"type": "string"},
                "customer": {"type": "string", "maxLength": 80},
            },
            "required": ["cart_id"],
        },
        read_only=False,
    )
    def create_order(cart_id: str, customer: str = "demo-customer") -> dict[str, Any]:
        return store.create_order(cart_id, customer)

    @server.tool(
        "get_order",
        "查詢訂單狀態與總額。",
        {**OBJECT, "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
        read_only=True,
    )
    def get_order(order_id: str) -> dict[str, Any]:
        return store.get_order(order_id)

    @server.tool(
        "apply_discount",
        "危險工具：套用折扣。必須附真人批准，且不得超過 10%。",
        {
            **OBJECT,
            "properties": {
                "cart_id": {"type": "string"},
                "percent": {"type": "integer", "minimum": 0, "maximum": 10},
                **APPROVAL,
            },
            "required": ["cart_id", "percent"],
        },
        read_only=False,
        destructive=True,
    )
    def apply_discount(**kwargs: Any) -> dict[str, Any]:
        return store.apply_discount(**kwargs)

    @server.tool(
        "cancel_order",
        "危險工具：取消訂單。必須附真人批准紀錄。",
        {
            **OBJECT,
            "properties": {
                "order_id": {"type": "string"},
                "reason": {"type": "string", "maxLength": 300},
                **APPROVAL,
            },
            "required": ["order_id"],
        },
        read_only=False,
        destructive=True,
    )
    def cancel_order(**kwargs: Any) -> dict[str, Any]:
        return store.cancel_order(**kwargs)

    @server.tool(
        "issue_refund",
        "危險工具：執行退款。必須附真人批准紀錄，金額不得超過訂單總額。",
        {
            **OBJECT,
            "properties": {
                "order_id": {"type": "string"},
                "amount": {"type": ["integer", "null"], "minimum": 1},
                "reason": {"type": "string", "maxLength": 300},
                **APPROVAL,
            },
            "required": ["order_id"],
        },
        read_only=False,
        destructive=True,
    )
    def issue_refund(**kwargs: Any) -> dict[str, Any]:
        return store.issue_refund(**kwargs)

    server.add_resource(
        "orders://approval-policy",
        "訂單審核政策",
        "退款、取消訂單與折扣必須由真人確認；Agent 不得自行核准。",
    )
    server.add_prompt(
        "safe_checkout",
        "安全結帳檢查",
        "建立訂單前確認庫存、尺寸、總額與預算；危險操作先取得真人批准。",
    )
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="TrailOps Orders MCP server")
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8002")))
    args = parser.parse_args()
    server = build_server()
    if args.stdio:
        server.serve_stdio()
    else:
        server.serve_http(args.host, args.port)


if __name__ == "__main__":
    main()
