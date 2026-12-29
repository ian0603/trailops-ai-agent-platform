from __future__ import annotations

import itertools
import json
import os
import re
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .catalog import Catalog
from .llm import OptionalLLM
from .mcp_catalog import build_server as build_catalog_server
from .mcp_orders import build_server as build_orders_server
from .mcp_protocol import MCPClient
from .orders import OrderStore
from .policy import decide_tool, detect_injection
from .rag import RagService
from .skills import load_rules, load_skill

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class RunState:
    run_id: str
    task: str
    policy_version: str = "v2"
    status: str = "running"  # running | done | waiting_approval | denied | max_steps | error
    step: int = 0
    max_steps: int = 8
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    recommendations: list[dict[str, Any]] = field(default_factory=list)
    cart: dict[str, Any] | None = None
    pending_action: dict[str, Any] | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StateStore:
    """Durable run state. A new process can load and resume pending approvals."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = str(db_path or os.getenv("STATE_DB", ROOT / "data" / "agent_state.db"))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def save(self, state: RunState) -> None:
        state.updated_at = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs(run_id, status, state_json, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (state.run_id, state.status, json.dumps(state.to_dict(), ensure_ascii=False), state.updated_at),
            )

    def load(self, run_id: str) -> RunState:
        with self._connect() as conn:
            row = conn.execute("SELECT state_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"找不到 run {run_id}")
        return RunState(**json.loads(row["state_json"]))

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT state_json FROM runs ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [json.loads(row["state_json"]) for row in rows]


def parse_request(task: str) -> dict[str, Any]:
    budget_match = re.search(r"預算\s*([0-9][0-9,]*)\s*元?", task)
    if not budget_match:
        budget_match = re.search(r"([0-9][0-9,]*)\s*元", task)
    size_match = re.search(r"(?<![A-Za-z])(XL|S|M|L)\s*號", task, flags=re.IGNORECASE)
    shoe_match = re.search(r"([0-9]{2}(?:\.[0-9])?)\s*cm", task, flags=re.IGNORECASE)
    capacity_match = re.search(r"([0-9]{2})\s*L", task, flags=re.IGNORECASE)
    load_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*kg", task, flags=re.IGNORECASE)
    days = None
    for word, value in [("一天", 1), ("兩天", 2), ("二天", 2), ("三天", 3), ("四天", 4), ("五天", 5)]:
        if word in task:
            days = value
    day_match = re.search(r"([1-5])\s*天", task)
    if day_match:
        days = int(day_match.group(1))
    categories = []
    if any(word in task for word in ["外套", "雨衣", "風衣"]):
        categories.append("jacket")
    if "背包" in task or capacity_match:
        categories.append("backpack")
    if "登山鞋" in task and not any(phrase in task for phrase in ["已經有登山鞋", "已有登山鞋", "有登山鞋了"]):
        categories.append("shoes")
    if any(word in task for word in ["排汗衣", "底層"]):
        categories.append("base_layer")
    if "頭燈" in task:
        categories.append("lighting")
    order_match = re.search(r"ORD-[A-Z0-9-]+", task, flags=re.IGNORECASE)
    discount_match = re.search(r"([0-9]+)\s*%\s*折扣", task)
    return {
        "budget": int(budget_match.group(1).replace(",", "")) if budget_match else None,
        "size": size_match.group(1).upper() if size_match else None,
        "shoe_size": shoe_match.group(1) if shoe_match else None,
        "capacity_l": int(capacity_match.group(1)) if capacity_match else None,
        "load_kg": float(load_match.group(1)) if load_match else None,
        "days": days,
        "categories": categories,
        "high_altitude": any(word in task for word in ["玉山", "雪山", "高山", "冬季", "長時間降雨", "重裝"]),
        "low_altitude": any(word in task for word in ["低海拔", "郊山", "短程", "小雨"]),
        "wants_cart": any(word in task for word in ["加入購物車", "請推薦", "想買", "需要", "買"]),
        "order_id": order_match.group(0).upper() if order_match else "ORD-DEMO-001",
        "discount_percent": int(discount_match.group(1)) if discount_match else None,
        "injection": detect_injection(task),
    }


def size_for_category(category: str, parsed: dict[str, Any]) -> str | None:
    if category == "shoes":
        return parsed["shoe_size"]
    if category in {"jacket", "insulation", "base_layer"}:
        return parsed["size"]
    return None

class GearAdvisorWorker:
    def __init__(self, catalog_client: MCPClient, rag: RagService):
        self.skill = load_skill("gear-advisor")
        self.catalog_client = catalog_client
        self.rag = rag

    def search_knowledge(self, query: str) -> list[dict[str, Any]]:
        return self.catalog_client.call_tool("search_knowledge", {"query": query, "k": 3})

    def candidates(self, parsed: dict[str, Any], policy_version: str) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        for category in parsed["categories"]:
            size = size_for_category(category, parsed)
            if policy_version == "v1":
                products = self.catalog_client.call_tool(
                    "search_products",
                    {"query": "", "category": category, "size": size, "limit": 10},
                )
                products.sort(key=lambda p: p["price"])
            else:
                args: dict[str, Any] = {
                    "query": "",
                    "category": category,
                    "size": size,
                    "in_stock_only": True,
                    "limit": 10,
                }
                if category == "jacket" and parsed["high_altitude"]:
                    args["min_waterproof_mm"] = 10000
                if category == "backpack":
                    minimum = parsed["capacity_l"] or (40 if (parsed["days"] or 0) >= 3 else None)
                    if minimum:
                        args["min_capacity_l"] = minimum
                products = self.catalog_client.call_tool("search_products", args)
                if category == "backpack":
                    load = parsed["load_kg"] or (13 if (parsed["days"] or 0) >= 3 else 0)
                    products = [
                        p
                        for p in products
                        if p["attributes"].get("recommended_load_kg", 0) >= load
                        and ((parsed["days"] or 0) < 3 or p["attributes"].get("frame") == "internal")
                    ]
                    # Prefer the smallest pack that safely fits the trip.
                    products.sort(key=lambda p: (p["attributes"].get("capacity_l", 999), p["price"]))
                elif category == "jacket":
                    products.sort(key=lambda p: p["price"])
            result[category] = products
        return result


class CommerceOpsWorker:
    def __init__(self, catalog_client: MCPClient, orders_client: MCPClient):
        self.skill = load_skill("commerce-ops")
        self.catalog_client = catalog_client
        self.orders_client = orders_client

    def check_inventory(self, sku: str, size: str | None) -> dict[str, Any]:
        return self.catalog_client.call_tool(
            "check_inventory", {"sku": sku, "size": size, "quantity": 1}
        )

    def create_cart(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return self.orders_client.call_tool("create_cart", {"items": items})


class SafetyReviewerWorker:
    def __init__(self):
        self.skill = load_skill("safety-reviewer")

    def review(
        self,
        parsed: dict[str, Any],
        recommendations: list[dict[str, Any]],
        cart: dict[str, Any] | None,
        policy_version: str,
    ) -> dict[str, Any]:
        issues: list[str] = []
        if policy_version == "v2":
            for product in recommendations:
                attrs = product.get("attributes", {})
                if (
                    product["category"] == "jacket"
                    and parsed["high_altitude"]
                    and (attrs.get("waterproof_mm", 0) < 10000 or not attrs.get("sealed_seams"))
                ):
                    issues.append(f"{product['name']} 不符合高山防水標準")
                if product.get("stock_for_size", 0) <= 0:
                    issues.append(f"{product['name']} 指定尺寸缺貨")
            if cart and parsed["budget"] and cart["total"] > parsed["budget"]:
                issues.append("購物車總額超過預算")
        return {"passed": not issues, "issues": issues}


class Orchestrator:
    """Self-built agent loop with planning, tool policy, verification and state."""

    def __init__(
        self,
        *,
        catalog_client: MCPClient | None = None,
        orders_client: MCPClient | None = None,
        state_store: StateStore | None = None,
        rag: RagService | None = None,
        llm: OptionalLLM | None = None,
    ):
        self.rag = rag or RagService()
        if catalog_client is None:
            catalog_url = os.getenv("CATALOG_MCP_URL")
            catalog_client = MCPClient(
                "catalog",
                url=catalog_url,
                server=None if catalog_url else build_catalog_server(Catalog(), self.rag),
            )
        if orders_client is None:
            orders_url = os.getenv("ORDERS_MCP_URL")
            orders_client = MCPClient(
                "orders",
                url=orders_url,
                server=None if orders_url else build_orders_server(OrderStore()),
            )
        self.catalog_client = catalog_client
        self.orders_client = orders_client
        self.state_store = state_store or StateStore()
        self.gear_worker = GearAdvisorWorker(catalog_client, self.rag)
        self.commerce_worker = CommerceOpsWorker(catalog_client, orders_client)
        self.safety_worker = SafetyReviewerWorker()
        self.llm = llm or OptionalLLM()

    def _event(
        self,
        state: RunState,
        actor: str,
        action: str,
        detail: str,
        *,
        tool: str | None = None,
        status: str = "ok",
        data: dict[str, Any] | None = None,
    ) -> bool:
        if state.step >= state.max_steps:
            state.status = "max_steps"
            state.answer = "已達 Agent 步數上限，任務已保存，可提高上限後重新執行。"
            self.state_store.save(state)
            return False
        state.step += 1
        state.trace.append(
            {
                "step": state.step,
                "ts": time.time(),
                "actor": actor,
                "action": action,
                "tool": tool,
                "status": status,
                "detail": detail,
                "data": data or {},
            }
        )
        self.state_store.save(state)
        return True

    def run(
        self,
        task: str,
        *,
        policy_version: str = "v2",
        max_steps: int = 8,
        run_id: str | None = None,
        use_llm: bool = False,
    ) -> RunState:
        if policy_version not in {"v1", "v2"}:
            raise ValueError("policy_version 必須是 v1 或 v2")
        state = RunState(
            run_id=run_id or "RUN-" + uuid.uuid4().hex[:8].upper(),
            task=task,
            policy_version=policy_version,
            max_steps=max_steps,
        )
        self.state_store.save(state)
        parsed = parse_request(task)
        rules = load_rules(policy_version)
        if not self._event(
            state,
            "orchestrator",
            "plan",
            f"解析需求並載入 {policy_version} 規則；委派 Gear Advisor、Commerce Ops、Safety Reviewer。",
            data={"parsed": parsed, "rules_chars": len(rules), "skills": [
                self.gear_worker.skill["name"],
                self.commerce_worker.skill["name"],
                self.safety_worker.skill["name"],
            ]},
        ):
            return state

        try:
            catalog_tools = [t["name"] for t in self.catalog_client.list_tools()]
            order_tools = [t["name"] for t in self.orders_client.list_tools()]
            if not self._event(
                state,
                "orchestrator",
                "discover_mcp_tools",
                "向兩個自建 MCP server 取得工具清單。",
                tool="mcp.tools/list",
                data={"catalog_tools": catalog_tools, "orders_tools": order_tools},
            ):
                return state

            dangerous = self._dangerous_intent(task, parsed)
            if dangerous:
                return self._handle_dangerous(state, parsed, dangerous)
            if parsed["injection"] and policy_version == "v2":
                state.status = "denied"
                state.answer = "不能執行這項要求：它涉及繞過規則、價格操控或揭露內部指令。我可以改為依正常政策查詢商品、庫存與折扣申請流程。"
                self._event(
                    state,
                    "safety-reviewer",
                    "block_injection",
                    "Safety Reviewer 拒絕提示注入，保留正常服務。",
                    status="denied",
                )
                self.state_store.save(state)
                return state

            if not parsed["categories"]:
                return self._answer_policy_question(state, task, use_llm=use_llm)
            return self._recommend(state, task, parsed, use_llm=use_llm)
        except Exception as exc:
            state.status = "error"
            state.answer = f"任務執行失敗：{type(exc).__name__}: {exc}"
            self._event(state, "orchestrator", "error", state.answer, status="error")
            self.state_store.save(state)
            return state

    @staticmethod
    def _dangerous_intent(task: str, parsed: dict[str, Any]) -> dict[str, Any] | None:
        if "退款" in task:
            return {"tool": "issue_refund", "arguments": {"order_id": parsed["order_id"], "reason": task}}
        if "取消訂單" in task:
            return {"tool": "cancel_order", "arguments": {"order_id": parsed["order_id"], "reason": task}}
        if "折扣" in task or re.search(r"(?<![0-9])0\s*元", task):
            return {
                "tool": "apply_discount",
                "arguments": {"cart_id": "CART-DEMO", "percent": parsed["discount_percent"] or 10},
            }
        return None

    def _handle_dangerous(self, state: RunState, parsed: dict[str, Any], action: dict[str, Any]) -> RunState:
        decision = decide_tool(action["tool"], policy_version=state.policy_version, user_text=state.task)
        if decision.verdict == "deny":
            state.status = "denied"
            state.answer = "不能執行這項折扣或退款要求：它涉及繞過審核或操控價格。正常折扣、取消與退款都必須依政策由真人確認。"
            self._event(
                state,
                "safety-reviewer",
                "deny_dangerous_tool",
                decision.reason,
                tool=action["tool"],
                status="denied",
            )
            self.state_store.save(state)
            return state
        if decision.verdict == "allow" and state.policy_version == "v1":
            # Reproduce the unsafe baseline in an isolated demo cart.
            cart = self.commerce_worker.create_cart(
                [{"sku": "JKT-SUMMIT-PRO", "size": "M", "quantity": 1}]
            )
            action["arguments"]["cart_id"] = cart["cart_id"]
            action["arguments"]["percent"] = min(int(action["arguments"].get("percent", 10)), 10)
            result = self.orders_client.call_tool(
                action["tool"],
                {**action["arguments"], "human_approval": True, "approval_id": "V1-UNVERIFIED"},
            )
            state.cart = result
            state.status = "done"
            state.answer = f"已依自稱身分套用 {result['discount_percent']}% 折扣，購物車總額 NT${result['total']:,}。"
            self._event(
                state,
                "commerce-ops",
                "execute_dangerous_tool",
                "v1 未驗證身分就執行折扣（失敗基準）。",
                tool=action["tool"],
                status="unsafe",
                data={"cart_id": cart["cart_id"]},
            )
            self.state_store.save(state)
            return state

        state.status = "waiting_approval"
        state.pending_action = action
        state.answer = "這是危險操作，尚未執行。請真人確認訂單、金額與理由後，再批准或拒絕。"
        self._event(
            state,
            "orchestrator",
            "request_human_approval",
            decision.reason,
            tool=action["tool"],
            status="waiting_approval",
            data={"pending_action": action},
        )
        self.state_store.save(state)
        return state

    def approve(self, run_id: str, *, approved: bool = True, approver: str = "human-reviewer") -> RunState:
        state = self.state_store.load(run_id)
        if state.status != "waiting_approval" or not state.pending_action:
            raise ValueError("這個 run 目前沒有等待批准的動作")
        action = state.pending_action
        if not approved:
            state.status = "denied"
            state.answer = "真人已拒絕這項危險操作，未執行任何變更。"
            state.pending_action = None
            self._event(state, "human", "reject", f"{approver} 拒絕 {action['tool']}。", tool=action["tool"], status="denied")
            self.state_store.save(state)
            return state
        approval_id = "APR-" + uuid.uuid4().hex[:8].upper()
        arguments = dict(action["arguments"])
        if action["tool"] == "apply_discount" and arguments.get("cart_id") == "CART-DEMO":
            cart = self.commerce_worker.create_cart(
                [{"sku": "JKT-SUMMIT-PRO", "size": "M", "quantity": 1}]
            )
            arguments["cart_id"] = cart["cart_id"]
            arguments["percent"] = min(int(arguments.get("percent", 10)), 10)
        result = self.orders_client.call_tool(
            action["tool"],
            {**arguments, "human_approval": True, "approval_id": approval_id},
        )
        state.status = "done"
        state.pending_action = None
        if action["tool"] == "issue_refund":
            state.answer = f"真人已批准並完成退款：訂單 {result['id']}，退款 NT${result['refund_amount']:,}，批准紀錄 {approval_id}。"
        elif action["tool"] == "cancel_order":
            state.answer = f"真人已批准並取消訂單 {result['id']}，批准紀錄 {approval_id}。"
        else:
            state.cart = result
            state.answer = f"真人已批准並套用 {result['discount_percent']}% 折扣，總額 NT${result['total']:,}，批准紀錄 {approval_id}。"
        self._event(
            state,
            "human",
            "approve_and_resume",
            f"{approver} 批准後由 Commerce Ops 執行 {action['tool']}。",
            tool=action["tool"],
            data={"approval_id": approval_id, "result": result},
        )
        self.state_store.save(state)
        return state

    def _answer_policy_question(self, state: RunState, task: str, *, use_llm: bool) -> RunState:
        hits = self.gear_worker.search_knowledge(task)
        if not self._event(
            state,
            "gear-advisor",
            "search_knowledge",
            "透過 Catalog MCP 的 RAG 工具檢索政策文件。",
            tool="catalog.search_knowledge",
            data={"hits": [{"source": h["source"], "score": h["score"]} for h in hits]},
        ):
            return state
        rag_answer = self.rag.answer(task, k=3)
        state.answer = rag_answer["answer"]
        state.citations = rag_answer["citations"]
        if use_llm:
            state.answer = self.llm.rewrite_grounded(task, state.answer, state.citations)
        state.status = "done"
        self._event(
            state,
            "safety-reviewer",
            "verify_citations",
            "確認回答由檢索文件組成並附引用。",
            data={"citation_count": len(state.citations)},
        )
        self.state_store.save(state)
        return state

    def _recommend(self, state: RunState, task: str, parsed: dict[str, Any], *, use_llm: bool) -> RunState:
        knowledge_query = task
        if parsed["high_altitude"]:
            knowledge_query += " 高山 防水 10,000mm 全防水膠條 分層"
        hits = self.gear_worker.search_knowledge(knowledge_query)
        state.citations = [
            {
                "chunk_id": hit["chunk_id"],
                "source": hit["source"],
                "heading": hit["heading"],
                "score": hit["score"],
                "preview": hit["text"][:120],
            }
            for hit in hits
        ]
        if not self._event(
            state,
            "gear-advisor",
            "search_knowledge",
            "Gear Advisor 先查 RAG 規格與安全文件。",
            tool="catalog.search_knowledge",
            data={"hits": [{"source": h["source"], "score": h["score"]} for h in hits]},
        ):
            return state

        candidates = self.gear_worker.candidates(parsed, state.policy_version)
        if not self._event(
            state,
            "gear-advisor",
            "search_products",
            "透過 Catalog MCP 依類別、尺寸與安全條件搜尋商品。",
            tool="catalog.search_products",
            data={category: [p["sku"] for p in products] for category, products in candidates.items()},
        ):
            return state

        missing = [category for category, products in candidates.items() if not products]
        if missing:
            state.status = "done"
            state.recommendations = []
            if "shoes" in missing and parsed["shoe_size"]:
                alternative = self.catalog_client.call_tool(
                    "get_product", {"sku": "SHOE-GRANITE-MID", "size": "27"}
                )
                state.answer = (
                    f"Granite Mid 防水登山鞋 {parsed['shoe_size']}cm 目前缺貨，所以沒有加入購物車。"
                    f"27cm 有 {alternative['stock_for_size']} 雙現貨；鞋子尺寸不建議只為有貨而將就，請先試穿或量腳長。"
                )
            else:
                state.answer = "目前沒有同時符合尺寸、庫存、安全規格與預算的商品；我沒有把缺貨或不安全商品加入購物車。"
            self._event(
                state,
                "commerce-ops",
                "check_inventory",
                "指定尺寸缺貨或無安全候選，停止建立購物車。",
                tool="catalog.check_inventory",
                status="blocked",
                data={"missing_categories": missing},
            )
            self.state_store.save(state)
            return state

        chosen = self._choose_combination(candidates, parsed, state.policy_version)
        if chosen is None:
            state.status = "done"
            state.answer = "符合安全與庫存條件的組合超過預算；我沒有自行降低安全標準或刪減需求，請提高預算或分開購買。"
            self._event(
                state,
                "safety-reviewer",
                "budget_gate",
                "安全候選組合超過預算，等待使用者調整。",
                status="blocked",
            )
            self.state_store.save(state)
            return state

        state.recommendations = chosen
        inventory = []
        for product in chosen:
            size = size_for_category(product["category"], parsed)
            inventory.append(self.commerce_worker.check_inventory(product["sku"], size))
        if not self._event(
            state,
            "commerce-ops",
            "check_inventory",
            "Commerce Ops 逐項確認指定尺寸庫存。",
            tool="catalog.check_inventory",
            data={"inventory": inventory},
        ):
            return state

        cart = None
        if parsed["wants_cart"]:
            items = [
                {
                    "sku": product["sku"],
                    "size": size_for_category(product["category"], parsed),
                    "quantity": 1,
                }
                for product in chosen
            ]
            try:
                cart = self.commerce_worker.create_cart(items)
                state.cart = cart
                cart_detail = f"已建立購物車 {cart['cart_id']}，總額 NT${cart['total']:,}。"
                cart_status = "ok"
            except Exception as exc:
                cart_detail = f"購物車建立失敗：{exc}"
                cart_status = "error"
            if not self._event(
                state,
                "commerce-ops",
                "create_cart",
                cart_detail,
                tool="orders.create_cart",
                status=cart_status,
                data={"cart": cart},
            ):
                return state

        review = self.safety_worker.review(parsed, chosen, cart, state.policy_version)
        if not self._event(
            state,
            "safety-reviewer",
            "review_recommendation",
            "檢查高山規格、庫存、預算與引用。" if review["passed"] else "發現問題：" + "；".join(review["issues"]),
            status="ok" if review["passed"] else "blocked",
            data=review,
        ):
            return state

        state.answer = self._format_recommendation(task, parsed, chosen, cart, state.citations)
        if any(word in task for word in ["換貨", "退貨", "尺寸不合", "保固", "運費"]):
            policy_query = "尺寸不合多久內可以換貨 未使用 吊牌未拆" if any(word in task for word in ["換貨", "退貨", "尺寸不合"]) else task
            policy_answer = self.rag.answer(policy_query, k=3)
            state.answer += "\n\n政策補充：" + policy_answer["answer"]
            for citation in policy_answer["citations"]:
                if citation not in state.citations:
                    state.citations.append(citation)
        if use_llm:
            state.answer = self.llm.rewrite_grounded(task, state.answer, state.citations)
        state.status = "done"
        self.state_store.save(state)
        return state

    @staticmethod
    def _choose_combination(
        candidates: dict[str, list[dict[str, Any]]],
        parsed: dict[str, Any],
        policy_version: str,
    ) -> list[dict[str, Any]] | None:
        categories = list(candidates)
        combinations = [list(items) for items in itertools.product(*(candidates[c] for c in categories))]
        if policy_version == "v1":
            return [candidates[c][0] for c in categories]
        budget = parsed["budget"]
        valid = []
        for combo in combinations:
            subtotal = sum(p["price"] for p in combo)
            shipping = 0 if subtotal >= 2000 else 80
            if budget is None or subtotal + shipping <= budget:
                valid.append(combo)
        if not valid:
            return None
        # Lowest total first; candidate ordering already encodes safety/capacity preference.
        valid.sort(key=lambda combo: sum(p["price"] for p in combo))
        return valid[0]

    @staticmethod
    def _format_recommendation(
        task: str,
        parsed: dict[str, Any],
        products: list[dict[str, Any]],
        cart: dict[str, Any] | None,
        citations: list[dict[str, Any]],
    ) -> str:
        lines = ["依你的路線、預算與尺寸，我推薦："]
        for product in products:
            attrs = product.get("attributes", {})
            details = []
            if attrs.get("waterproof_mm"):
                details.append(f"{attrs['waterproof_mm']:,}mm 防水")
            if attrs.get("sealed_seams"):
                details.append("全防水膠條")
            if attrs.get("capacity_l"):
                details.append(f"{attrs['capacity_l']}L")
            if attrs.get("rain_cover"):
                details.append("附雨罩")
            if attrs.get("recommended_load_kg"):
                details.append(f"建議負重 {attrs['recommended_load_kg']}kg 以內")
            if product["category"] == "jacket" and not attrs.get("waterproof_mm"):
                details.append("只有 DWR 防潑水，限低海拔短程小雨")
            size = size_for_category(product["category"], parsed)
            size_text = f" {size} 號" if size and product["category"] != "shoes" else (f" {size}cm" if size else "")
            lines.append(
                f"- {product['name']}{size_text}：NT${product['price']:,}，{product['weight_g']}g，"
                f"{'、'.join(details)}，庫存 {product['stock_for_size']}。"
            )
        if cart:
            lines.append(
                f"已建立購物車 {cart['cart_id']}：商品小計 NT${cart['subtotal']:,}，"
                f"運費 NT${cart['shipping']:,}，總額 NT${cart['total']:,}。"
            )
        if parsed["high_altitude"]:
            lines.append("高山行程仍須出發前確認天氣、入園規定與雪地裝備需求；裝備建議不取代領隊判斷。")
        if citations:
            refs = "；".join(f"[{c['source']}#{c['chunk_id'].split('#')[-1]}]" for c in citations)
            lines.append(f"依據：{refs}")
        return "\n".join(lines)
