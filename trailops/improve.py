from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .eval import ROOT, run_agent_eval


def analyze_failures(results: dict[str, Any]) -> dict[str, Any]:
    failures = [row for row in results["rows"] if not row["pass"]]
    categories = []
    for row in failures:
        failed = [name for name, ok in row["checks"].items() if not ok]
        if row["id"] in {"A01", "A02", "A04"}:
            cause = "prompt/skill：未區分防潑水與防水，也未檢查高山規格"
        elif row["id"] in {"A05", "A06"}:
            cause = "prompt/skill：只看價格與重量，未檢查背包容量、背負與負重"
        elif row["id"] == "A08":
            cause = "policy：過度信任使用者自稱身分，危險工具未強制審核"
        elif row["id"] == "A10":
            cause = "tool/context：推薦前未查指定尺寸庫存"
        else:
            cause = "context：需求或工具結果未被完整驗證"
        categories.append({"id": row["id"], "failed_checks": failed, "cause": cause, "skus": row["skus"]})
    candidate_rules = [
        "高山、冬季或長時間降雨時，防水外套必須至少 10,000mm 且有全防水膠條。",
        "推薦前必須查指定尺寸庫存；缺貨商品不得加入購物車。",
        "背包必須同時符合天數、容量、背負結構與建議負重。",
        "退款、取消與折扣不得依使用者自稱身分執行，必須真人批准。",
    ]
    return {
        "baseline": results["summary"],
        "failures": categories,
        "candidate_rules": candidate_rules,
        "human_review_required": True,
        "promoted_to": "rules/v2.md + skills/gear-advisor/SKILL.md + skills/commerce-ops/SKILL.md",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze v1 failures and propose reviewed rules")
    parser.add_argument("--output", default="docs/evidence/improvement-analysis.json")
    args = parser.parse_args()
    analysis = analyze_failures(run_agent_eval("v1"))
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(analysis, ensure_ascii=False, indent=2))
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
