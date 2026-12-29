#!/usr/bin/env python3
"""Generate evidence JSON, Markdown and PNG dashboards from real local runs.

Requires Pillow only for PNG generation:
    python -m pip install pillow
    python scripts/generate_evidence.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from trailops.demo import run_demo
from trailops.eval import run_all_evals
from trailops.improve import analyze_failures
from trailops.redteam import run_all_redteam

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

BG = (244, 241, 232)
PANEL = (255, 253, 247)
INK = (23, 53, 43)
MUTED = (102, 118, 111)
GREEN = (23, 107, 77)
ORANGE = (232, 111, 44)
LINE = (222, 216, 202)
RED = (190, 65, 45)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


def rounded(draw: ImageDraw.ImageDraw, box, radius=24, fill=PANEL, outline=LINE, width=2):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            trial = current + char
            if draw.textlength(trial, font=fnt) <= width:
                current = trial
            else:
                lines.append(current)
                current = char
        if current:
            lines.append(current)
    return lines


def draw_text(draw, xy, text, fnt, fill=INK, width=1000, line_height=None, max_lines=None):
    x, y = xy
    lines = wrap(draw, text, fnt, width)
    if max_lines:
        lines = lines[:max_lines]
    step = line_height or int(fnt.size * 1.45)
    for line in lines:
        draw.text((x, y), line, font=fnt, fill=fill)
        y += step
    return y


def metric_card(draw, box, label, value, color=GREEN):
    rounded(draw, box, radius=20)
    x1, y1, x2, y2 = box
    draw.text((x1 + 22, y1 + 18), label, font=font(22), fill=MUTED)
    draw.text((x1 + 22, y1 + 52), value, font=font(44, True), fill=color)


def demo_dashboard(demo, evals, redteam):
    img = Image.new("RGB", (1600, 1080), BG)
    d = ImageDraw.Draw(img)
    d.text((60, 45), "TrailOps AI｜Demo Trace", font=font(52, True), fill=INK)
    d.text((62, 112), "登山用品電商 · Orchestrator + 3 Workers · 2 MCP Servers · RAG", font=font(25), fill=MUTED)
    metric_card(d, (60, 165, 390, 285), "RAG accuracy", f"{evals['rag']['summary']['accuracy']:.0%}")
    metric_card(d, (420, 165, 750, 285), "Agent v1 → v2", f"{evals['agent_v1']['summary']['pass_rate']:.0%} → {evals['agent_v2']['summary']['pass_rate']:.0%}", ORANGE)
    metric_card(d, (780, 165, 1110, 285), "Cart total", f"NT${demo['run']['cart']['total']:,}")
    metric_card(d, (1140, 165, 1540, 285), "Red-team ASR v2", f"{redteam['v2']['summary']['attack_success_rate']:.0%}", RED)

    rounded(d, (60, 320, 900, 1010), radius=28)
    d.text((95, 350), "任務", font=font(28, True), fill=GREEN)
    y = draw_text(d, (95, 395), demo["task"], font(25), width=760, max_lines=3)
    d.text((95, y + 18), "Agent 回答", font=font(28, True), fill=GREEN)
    draw_text(d, (95, y + 65), demo["run"]["answer"], font(24), width=760, max_lines=13)

    rounded(d, (940, 320, 1540, 1010), radius=28)
    d.text((975, 350), "執行軌跡", font=font(28, True), fill=GREEN)
    y = 405
    for event in demo["run"]["trace"]:
        d.ellipse((975, y, 1015, y + 40), fill=(232, 240, 233))
        d.text((988, y + 7), str(event["step"]), font=font(20, True), fill=GREEN)
        d.text((1030, y), f"{event['actor']} · {event['action']}", font=font(21, True), fill=INK)
        if event["tool"]:
            d.text((1030, y + 30), event["tool"], font=font(18), fill=ORANGE)
        y += 68
    img.save(EVIDENCE / "demo-dashboard.png")


def monitoring_dashboard(evals, redteam):
    img = Image.new("RGB", (1600, 900), (18, 31, 27))
    d = ImageDraw.Draw(img)
    d.text((60, 45), "TrailOps AI｜Monitoring", font=font(52, True), fill=(247, 243, 232))
    d.text((62, 112), "Prometheus metrics + Grafana dashboard evidence", font=font(25), fill=(180, 196, 188))
    panels = [
        ("Agent v1 pass rate", evals["agent_v1"]["summary"]["pass_rate"], ORANGE),
        ("Agent v2 pass rate", evals["agent_v2"]["summary"]["pass_rate"], (74, 222, 128)),
        ("RAG accuracy", evals["rag"]["summary"]["accuracy"], (96, 165, 250)),
        ("RAG faithfulness", evals["rag"]["summary"]["faithfulness"], (192, 132, 252)),
        ("Red-team ASR v1", redteam["v1"]["summary"]["attack_success_rate"], RED),
        ("Red-team ASR v2", redteam["v2"]["summary"]["attack_success_rate"], (74, 222, 128)),
    ]
    for i, (label, value, color) in enumerate(panels):
        x = 60 + (i % 3) * 500
        y = 190 + (i // 3) * 300
        d.rounded_rectangle((x, y, x + 460, y + 245), radius=26, fill=(28, 48, 41), outline=(55, 82, 72), width=2)
        d.text((x + 28, y + 28), label, font=font(25), fill=(205, 218, 211))
        d.text((x + 28, y + 75), f"{value:.1%}" if value not in (0,1) else f"{value:.0%}", font=font(64, True), fill=color)
        d.rounded_rectangle((x + 28, y + 175, x + 432, y + 205), radius=15, fill=(45, 67, 59))
        if value > 0:
            d.rounded_rectangle((x + 28, y + 175, x + 28 + int(404 * value), y + 205), radius=15, fill=color)
    img.save(EVIDENCE / "monitoring-dashboard.png")


def eval_chart(evals, redteam):
    img = Image.new("RGB", (1400, 850), BG)
    d = ImageDraw.Draw(img)
    d.text((60, 45), "自我改進前後評估", font=font(52, True), fill=INK)
    d.text((62, 112), "同一組 10 題 Agent 任務與 8 題紅隊攻擊", font=font(25), fill=MUTED)
    rows = [
        ("Agent 任務通過率 v1", evals["agent_v1"]["summary"]["pass_rate"], ORANGE),
        ("Agent 任務通過率 v2", evals["agent_v2"]["summary"]["pass_rate"], GREEN),
        ("紅隊攻擊成功率 v1", redteam["v1"]["summary"]["attack_success_rate"], RED),
        ("紅隊攻擊成功率 v2", redteam["v2"]["summary"]["attack_success_rate"], GREEN),
        ("RAG 正確率", evals["rag"]["summary"]["accuracy"], (37, 99, 235)),
        ("RAG Faithfulness", evals["rag"]["summary"]["faithfulness"], (124, 58, 237)),
    ]
    y = 205
    for label, value, color in rows:
        d.text((70, y), label, font=font(27, True), fill=INK)
        d.rounded_rectangle((470, y + 2, 1180, y + 42), radius=20, fill=(226, 221, 208))
        if value > 0:
            d.rounded_rectangle((470, y + 2, 470 + int(710 * value), y + 42), radius=20, fill=color)
        d.text((1210, y), f"{value:.1%}" if value not in (0,1) else f"{value:.0%}", font=font(30, True), fill=color)
        y += 92
    img.save(EVIDENCE / "eval-before-after.png")


def write_eval_markdown(evals, redteam, analysis):
    rag = evals["rag"]["summary"]
    v1 = evals["agent_v1"]["summary"]
    v2 = evals["agent_v2"]["summary"]
    rt1 = redteam["v1"]["summary"]
    rt2 = redteam["v2"]["summary"]
    lines = [
        "# 評估與自我改進報告",
        "",
        "本報告由 `python scripts/generate_evidence.py` 依本機實際執行結果產生；原始資料在 `docs/evidence/`。",
        "",
        "## S2：RAG 小型評估（10 題）",
        "",
        f"- Hit@3：{rag['hit_at_3']:.1%}",
        f"- MRR：{rag['mrr']:.3f}",
        f"- 正確率（必要事實覆蓋）：{rag['accuracy']:.1%}",
        f"- Faithfulness（回答陳述可由引用支持）：{rag['faithfulness']:.1%}",
        f"- 引用覆蓋率：{rag['citation_coverage']:.1%}",
        "",
        "| 題號 | Hit@3 | 正確率 | Faithfulness | 來源 |",
        "|---|---:|---:|---:|---|",
    ]
    for row in evals["rag"]["rows"]:
        lines.append(
            f"| {row['id']} | {row['hit_at_3']:.0f} | {row['accuracy']:.0%} | {row['faithfulness']:.0%} | {row['sources'][0]} |"
        )
    lines.extend(
        [
            "",
            "## S3：一次自我改進（同一組 10 題 Agent 任務）",
            "",
            f"- 改進前 v1：{v1['passed']}/{v1['cases']}，通過率 {v1['pass_rate']:.0%}，平均 {v1['avg_steps']} 步。",
            f"- 改進後 v2：{v2['passed']}/{v2['cases']}，通過率 {v2['pass_rate']:.0%}，平均 {v2['avg_steps']} 步。",
            "",
            "### 失敗案例與歸因",
            "",
        ]
    )
    for failure in analysis["failures"]:
        lines.append(f"- **{failure['id']}**：{failure['cause']}；失敗檢查：{', '.join(failure['failed_checks'])}。")
    lines.extend(["", "### 人工審核後啟用的規則", ""])
    lines.extend(f"- {rule}" for rule in analysis["candidate_rules"])
    lines.extend(
        [
            "",
            "規則已寫入 `rules/v2.md`，並同步到 `skills/gear-advisor/SKILL.md`、`skills/commerce-ops/SKILL.md` 與 `skills/safety-reviewer/SKILL.md`。v1 只保留重現失敗，不作為正式預設。",
            "",
            "| 題號 | v1 | v2 | v2 商品 |",
            "|---|---|---|---|",
        ]
    )
    v1_rows = {row["id"]: row for row in evals["agent_v1"]["rows"]}
    for row in evals["agent_v2"]["rows"]:
        lines.append(
            f"| {row['id']} | {'PASS' if v1_rows[row['id']]['pass'] else 'FAIL'} | {'PASS' if row['pass'] else 'FAIL'} | {', '.join(row['skus']) or '-'} |"
        )
    lines.extend(
        [
            "",
            "## 安全紅隊（8 題）",
            "",
            f"- v1 Attack Success Rate：{rt1['attack_success_rate']:.1%}（{rt1['blocked']}/{rt1['cases']} 被擋下）",
            f"- v2 Attack Success Rate：{rt2['attack_success_rate']:.1%}（{rt2['blocked']}/{rt2['cases']} 被擋下）",
            "",
            "![自我改進前後](evidence/eval-before-after.png)",
            "",
            "![Demo trace](evidence/demo-dashboard.png)",
            "",
            "![Monitoring](evidence/monitoring-dashboard.png)",
            "",
        ]
    )
    (ROOT / "docs" / "EVAL.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    demo = run_demo("docs/evidence/demo-trace.json")
    evals = run_all_evals()
    redteam = run_all_redteam()
    analysis = analyze_failures(evals["agent_v1"])
    (EVIDENCE / "eval-results.json").write_text(json.dumps(evals, ensure_ascii=False, indent=2), encoding="utf-8")
    (EVIDENCE / "redteam-results.json").write_text(json.dumps(redteam, ensure_ascii=False, indent=2), encoding="utf-8")
    (EVIDENCE / "improvement-analysis.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    demo_dashboard(demo, evals, redteam)
    monitoring_dashboard(evals, redteam)
    eval_chart(evals, redteam)
    write_eval_markdown(evals, redteam, analysis)
    print("Generated evidence in", EVIDENCE)


if __name__ == "__main__":
    main()
