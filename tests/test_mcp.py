import tempfile
import unittest
from pathlib import Path

from trailops.catalog import Catalog
from trailops.mcp_catalog import build_server as build_catalog_server
from trailops.mcp_orders import build_server as build_orders_server
from trailops.mcp_protocol import MCPClient
from trailops.orders import OrderStore
from trailops.rag import RagService


class MCPTests(unittest.TestCase):
    def test_catalog_server_tools_and_rag(self):
        client = MCPClient("catalog", server=build_catalog_server(Catalog(), RagService()))
        tools = {tool["name"] for tool in client.list_tools()}
        self.assertTrue({"search_products", "check_inventory", "search_knowledge"}.issubset(tools))
        hits = client.call_tool("search_knowledge", {"query": "玉山防水外套 10000mm", "k": 2})
        self.assertEqual(hits[0]["source"], "防水外套選購指南.md")

    def test_orders_server_requires_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Catalog()
            client = MCPClient(
                "orders",
                server=build_orders_server(OrderStore(Path(tmp) / "orders.db", catalog)),
            )
            tools = {tool["name"] for tool in client.list_tools()}
            self.assertTrue({"create_cart", "issue_refund", "apply_discount"}.issubset(tools))
            with self.assertRaises(RuntimeError):
                client.call_tool("issue_refund", {"order_id": "ORD-DEMO-001"})
            result = client.call_tool(
                "issue_refund",
                {"order_id": "ORD-DEMO-001", "human_approval": True, "approval_id": "APR-TEST"},
            )
            self.assertEqual(result["status"], "refunded")


if __name__ == "__main__":
    unittest.main()
