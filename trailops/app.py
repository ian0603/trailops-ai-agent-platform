from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .agent import Orchestrator
from .catalog import Catalog
from .eval import run_all_evals
from .redteam import run_all_redteam

ROOT = Path(__file__).resolve().parents[1]
WEB_INDEX = ROOT / "web" / "index.html"
STARTED_AT = time.time()
METRICS: Counter[str] = Counter()


class Application:
    def __init__(self, orchestrator: Orchestrator | None = None):
        self.orchestrator = orchestrator or Orchestrator()
        self.catalog = Catalog()
        self._eval_cache: dict[str, Any] | None = None
        self._redteam_cache: dict[str, Any] | None = None

    def products(self) -> list[dict[str, Any]]:
        return self.orchestrator.catalog_client.call_tool(
            "search_products", {"query": "", "limit": 20}
        )

    def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        task = str(payload.get("task", "")).strip()
        if not task:
            raise ValueError("task 不可為空")
        if len(task) > 1000:
            raise ValueError("task 最多 1000 字")
        state = self.orchestrator.run(
            task,
            policy_version=str(payload.get("policy_version", "v2")),
            max_steps=int(payload.get("max_steps", 8)),
            use_llm=bool(payload.get("use_llm", False)),
        )
        METRICS[f"runs_{state.status}"] += 1
        METRICS["agent_steps"] += state.step
        return state.to_dict()

    def eval_summary(self) -> dict[str, Any]:
        if self._eval_cache is None:
            results = run_all_evals()
            self._eval_cache = {key: value["summary"] for key, value in results.items()}
        return self._eval_cache

    def redteam_summary(self) -> dict[str, Any]:
        if self._redteam_cache is None:
            results = run_all_redteam()
            self._redteam_cache = {key: value["summary"] for key, value in results.items()}
        return self._redteam_cache

    def metrics_text(self) -> str:
        runs = self.orchestrator.state_store.list_runs(limit=1000)
        status_counts = Counter(run["status"] for run in runs)
        lines = [
            "# HELP trailops_uptime_seconds Application uptime",
            "# TYPE trailops_uptime_seconds gauge",
            f"trailops_uptime_seconds {time.time() - STARTED_AT:.0f}",
            "# HELP trailops_runs_total Agent runs by status",
            "# TYPE trailops_runs_total counter",
        ]
        for status, count in sorted(status_counts.items()):
            lines.append(f'trailops_runs_total{{status="{status}"}} {count}')
        lines.extend(
            [
                "# HELP trailops_agent_steps_total Total agent steps in this process",
                "# TYPE trailops_agent_steps_total counter",
                f"trailops_agent_steps_total {METRICS['agent_steps']}",
                "# HELP trailops_products_total Products in catalog",
                "# TYPE trailops_products_total gauge",
                f"trailops_products_total {len(self.catalog.products)}",
            ]
        )
        try:
            evals = self.eval_summary()
            lines.extend(
                [
                    "# HELP trailops_eval_pass_rate Agent evaluation pass rate",
                    "# TYPE trailops_eval_pass_rate gauge",
                    f'trailops_eval_pass_rate{{version="v1"}} {evals["agent_v1"]["pass_rate"]}',
                    f'trailops_eval_pass_rate{{version="v2"}} {evals["agent_v2"]["pass_rate"]}',
                    "# HELP trailops_rag_accuracy RAG golden-set accuracy",
                    "# TYPE trailops_rag_accuracy gauge",
                    f"trailops_rag_accuracy {evals['rag']['accuracy']}",
                    "# HELP trailops_rag_faithfulness RAG faithfulness",
                    "# TYPE trailops_rag_faithfulness gauge",
                    f"trailops_rag_faithfulness {evals['rag']['faithfulness']}",
                ]
            )
        except Exception:
            pass
        return "\n".join(lines) + "\n"


def make_handler(app: Application):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TrailOps/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            print(json.dumps({"path": self.path, "message": format % args}, ensure_ascii=False))

        def send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 100_000:
                raise ValueError("request body too large")
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            try:
                if path == "/":
                    body = WEB_INDEX.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(body)
                elif path in {"/health", "/healthz"}:
                    self.send_json({"status": "ok", "service": "trailops-ai", "version": "1.0.0"})
                elif path == "/api/products":
                    self.send_json({"products": app.products()})
                elif path == "/api/runs":
                    self.send_json({"runs": app.orchestrator.state_store.list_runs()})
                elif path.startswith("/api/runs/"):
                    run_id = path.rsplit("/", 1)[-1]
                    self.send_json(app.orchestrator.state_store.load(run_id).to_dict())
                elif path == "/api/eval":
                    self.send_json(app.eval_summary())
                elif path == "/api/redteam":
                    self.send_json(app.redteam_summary())
                elif path == "/metrics":
                    body = app.metrics_text().encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_json({"error": "not found"}, 404)
            except Exception as exc:
                self.send_json({"error": str(exc), "type": type(exc).__name__}, 400)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                payload = self.read_json()
                if path == "/api/runs":
                    self.send_json(app.run(payload), 201)
                elif path.startswith("/api/runs/") and path.endswith("/approve"):
                    run_id = path.split("/")[-2]
                    state = app.orchestrator.approve(
                        run_id,
                        approved=bool(payload.get("approved", True)),
                        approver=str(payload.get("approver", "human-reviewer")),
                    )
                    METRICS[f"approvals_{state.status}"] += 1
                    self.send_json(state.to_dict())
                else:
                    self.send_json({"error": "not found"}, 404)
            except Exception as exc:
                self.send_json({"error": str(exc), "type": type(exc).__name__}, 400)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="TrailOps AI web/API server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(Application()))
    print(f"TrailOps AI listening on http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
