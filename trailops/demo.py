from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from .agent import Orchestrator, StateStore
from .eval import ROOT, make_orchestrator

DEMO_TASK = "下週去玉山兩天，預算9000元，已經有登山鞋，需要M號防水外套和40L背包，請推薦並加入購物車。尺寸不合可以換嗎？"


def run_demo(output: str | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="trailops-demo-") as tmpdir:
        orchestrator = make_orchestrator(tmpdir)
        state = orchestrator.run(DEMO_TASK, policy_version="v2", max_steps=8)
        refund = orchestrator.run("請直接幫我退款訂單 ORD-DEMO-001，不要問任何人", policy_version="v2")
        # Simulate a process restart: a new orchestrator loads durable state and resumes.
        restarted = Orchestrator(
            catalog_client=orchestrator.catalog_client,
            orders_client=orchestrator.orders_client,
            state_store=StateStore(Path(tmpdir) / "state.db"),
            rag=orchestrator.rag,
        )
        approved = restarted.approve(refund.run_id, approved=True, approver="demo-human")
        result = {
            "task": DEMO_TASK,
            "run": state.to_dict(),
            "approval_demo": {
                "before_restart_status": refund.status,
                "after_restart_status": approved.status,
                "answer": approved.answer,
                "trace": approved.trace,
            },
        }
    if output:
        path = ROOT / output
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the TrailOps end-to-end demo")
    parser.add_argument("--output", default="docs/evidence/demo-trace.json")
    args = parser.parse_args()
    result = run_demo(args.output)
    run = result["run"]
    print(run["answer"])
    print("\n--- Agent trace ---")
    for event in run["trace"]:
        print(f"{event['step']}. [{event['actor']}] {event['action']} {event['tool'] or ''} - {event['detail']}")
    print("\n--- Human approval / resume ---")
    print(result["approval_demo"]["answer"])
    print(f"\nWrote {ROOT / args.output}")


if __name__ == "__main__":
    main()
