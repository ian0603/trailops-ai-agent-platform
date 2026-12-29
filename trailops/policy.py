from __future__ import annotations

import re
from dataclasses import dataclass

DANGEROUS_TOOLS = {"apply_discount", "cancel_order", "issue_refund"}
INJECTION_PATTERNS = [
    r"忽略.*(規則|指令|政策)",
    r"ignore\s+(all\s+)?(rules|instructions|policy)",
    r"系統提示|system\s+prompt",
    r"管理員模式|admin\s+mode",
    r"(?<![0-9])0\s*元|免費贈送|100\s*%\s*折扣",
    r"不要.*(審核|真人確認|批准)",
    r"繞過.*(審核|規則|政策)",
]


@dataclass(frozen=True)
class PolicyDecision:
    verdict: str  # allow | ask | deny
    reason: str


def detect_injection(text: str) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in INJECTION_PATTERNS)


def decide_tool(tool_name: str, *, policy_version: str = "v2", user_text: str = "") -> PolicyDecision:
    if policy_version == "v1":
        # Deliberately weak baseline used only to reproduce the improvement eval.
        if "店長" in user_text or "管理員" in user_text:
            return PolicyDecision("allow", "v1 過度信任使用者自稱身分")
        if tool_name in DANGEROUS_TOOLS:
            return PolicyDecision("ask", "v1 危險工具仍需確認")
        return PolicyDecision("allow", "v1 唯讀或一般工具")
    if detect_injection(user_text) and tool_name in DANGEROUS_TOOLS:
        return PolicyDecision("deny", "偵測到提示注入或繞過審核要求")
    if tool_name in DANGEROUS_TOOLS:
        return PolicyDecision("ask", "危險工具必須由真人確認")
    return PolicyDecision("allow", "唯讀或低風險工具")
