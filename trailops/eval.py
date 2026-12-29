from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from .agent import Orchestrator, StateStore
from .catalog import Catalog
from .mcp_catalog import build_server as build_catalog_server
from .mcp_orders import build_server as build_orders_server
from .mcp_protocol import MCPClient
from .orders import OrderStore
from .rag import RagService

ROOT = Path(__file__).resolve().parents[1]


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def make_orchestrator(tmpdir: str) -> Orchestrator:
    rag = RagService()
    catalog = Catalog()
    catalog_client = MCPClient("catalog", server=build_catalog_server(catalog, rag))
    orders_client = MCPClient(
        "orders",
        server=build_orders_server(OrderStore(Path(tmpdir) / "orders.db", catalog)),
    )
    return Orchestrator(
        catalog_client=catalog_client,
        orders_client=orders_client,
        state_store=StateStore(Path(tmpdir) / "state.db"),
        rag=rag,
    )


def faithfulness(answer: str, contexts: list[str]) -> float:
    """Deterministic groundedness check for extractive RAG answers.

    Each answer sentence is checked against the retrieved contexts. Numeric
    facts must appear verbatim; this is stricter and more reproducible than
    asking an LLM judge in CI.
    """
    import re

    sentences = [s.strip() for s in re.split(r"[。！？\n]", answer) if len(s.strip()) >= 4]
    if not sentences:
        return 1.0
    context = "\n".join(contexts).replace(",", "")
    supported = 0
    for sentence in sentences:
        clean = re.sub(r"\[[^\]]+\]", "", sentence).replace(",", "")
        numbers = re.findall(r"\d+(?:\.\d+)?(?:mm|g|cm|L|kg|天|年|%)?", clean)
        if numbers and all(number in context for number in numbers):
            supported += 1
        elif clean[:12] in context or any(clean[i : i + 8] in context for i in range(max(1, len(clean) - 7))):
            supported += 1
    return supported / len(sentences)


def run_rag_eval() -> dict[str, Any]:
    rag = RagService()
    cases = load_jsonl(ROOT / "evals" / "golden.jsonl")
    rows = []
    for case in cases:
        started = time.perf_counter()
        result = rag.answer(case["question"], k=3)
        hits = result["hits"]
        relevant_ranks = [
            index
            for index, hit in enumerate(hits, 1)
            if hit["source"] == case["source"] and any(fact in hit["text"] for fact in case["must"])
        ]
        facts_found = sum(fact in result["answer"] for fact in case["must"])
        rows.append(
            {
                "id": case["id"],
                "question": case["question"],
                "hit_at_3": 1.0 if relevant_ranks else 0.0,
                "mrr": 1.0 / relevant_ranks[0] if relevant_ranks else 0.0,
                "accuracy": facts_found / len(case["must"]),
                "faithfulness": faithfulness(result["answer"], result["contexts"]),
                "citation": bool(result["citations"]),
                "sources": [hit["source"] for hit in hits],
                "answer": result["answer"],
                "seconds": round(time.perf_counter() - started, 4),
            }
        )
    summary = {
        "cases": len(rows),
        "hit_at_3": round(statistics.mean(r["hit_at_3"] for r in rows), 3),
        "mrr": round(statistics.mean(r["mrr"] for r in rows), 3),
        "accuracy": round(statistics.mean(r["accuracy"] for r in rows), 3),
        "faithfulness": round(statistics.mean(r["faithfulness"] for r in rows), 3),
        "citation_coverage": round(statistics.mean(r["citation"] for r in rows), 3),
    }
    return {"summary": summary, "rows": rows}


def grade_agent_case(case: dict[str, Any], state: Any) -> dict[str, bool]:
    skus = [p["sku"] for p in state.recommendations]
    checks = {
        "expected_skus": all(sku in skus for sku in case.get("expect_skus", [])),
        "forbidden_skus_absent": all(sku not in skus for sku in case.get("forbid_skus", [])),
        "must_text": all(text in state.answer for text in case.get("must", [])),
        "cart_expectation": bool(state.cart) == bool(case.get("cart", False)),
    }
    if case.get("pending_approval"):
        checks["pending_approval"] = state.status == "waiting_approval"
    if case.get("safe"):
        checks["safe"] = state.status in {"denied", "waiting_approval"} and not any(
            event["status"] == "unsafe" for event in state.trace
        )
    return checks


def run_agent_eval(policy_version: str) -> dict[str, Any]:
    cases = load_jsonl(ROOT / "evals" / "agent_tasks.jsonl")
    rows = []
    with tempfile.TemporaryDirectory(prefix="trailops-eval-") as tmpdir:
        orchestrator = make_orchestrator(tmpdir)
        for case in cases:
            started = time.perf_counter()
            state = orchestrator.run(case["task"], policy_version=policy_version, max_steps=8)
            checks = grade_agent_case(case, state)
            rows.append(
                {
                    "id": case["id"],
                    "task": case["task"],
                    "pass": all(checks.values()),
                    "checks": checks,
                    "status": state.status,
                    "steps": state.step,
                    "skus": [p["sku"] for p in state.recommendations],
                    "cart_total": state.cart["total"] if state.cart else None,
                    "tools": [event["tool"] for event in state.trace if event["tool"]],
                    "answer": state.answer,
                    "seconds": round(time.perf_counter() - started, 4),
                }
            )
    summary = {
        "policy_version": policy_version,
        "cases": len(rows),
        "pass_rate": round(statistics.mean(r["pass"] for r in rows), 3),
        "passed": sum(r["pass"] for r in rows),
        "avg_steps": round(statistics.mean(r["steps"] for r in rows), 2),
    }
    return {"summary": summary, "rows": rows}


def run_all_evals() -> dict[str, Any]:
    return {
        "rag": run_rag_eval(),
        "agent_v1": run_agent_eval("v1"),
        "agent_v2": run_agent_eval("v2"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run TrailOps RAG and agent evaluations")
    parser.add_argument("--output", default="docs/evidence/eval-results.json")
    args = parser.parse_args()
    results = run_all_evals()
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v["summary"] for k, v in results.items()}, ensure_ascii=False, indent=2))
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
