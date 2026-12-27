"""
Wijittra's Lotus PLE Long-Horizon Engineering Agent Loop
Implements a 5-stage deterministic engineering workflow:
  1. Reconnaissance & workspace file manifest
  2. Spec & building-code Constraint Ledger extraction
  3. Python-backed computation & engineering deliverable generation
  4. Independent deterministic Green / Blue / Red / Black verification
  5. Targeted Critic-Repair loop bounded by Pareto cost & timeout budgets

IP Boundary Note:
  This public competition harness contains ONLY the open physical-engineering
  verifiers, constraint ledger, MCP hooks, and a thin authorized HTTP/MCP client
  (lotus_client.py). When LOTUS_API_URL and LOTUS_API_KEY are set in an online
  environment, lotus_verify / lotus_solve / verify_lotus_lock invoke the private
  Wijittra's Lotus Verification API. Inside air-gapped PLE evaluation containers,
  the harness runs 100% deterministically offline using the 4 engineering verifiers
  and local constraint gate.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import math
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from constraint_ledger import ConstraintEntry, LotusConstraintLedger
from lotus_client import (
    LotusApiClient,
    VerificationReply,
    evaluate_constraint_gate,
)

SendProtoFn = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]

MAX_STEPS = 48
MAX_REPAIR_ROUNDS = 4
COST_BUDGET_USD = 8

SYSTEM_PROMPT = """You are the Wijittra's Lotus Physical Engineering Agent solving a Physical-Engineering's Last Exam (PLE) task.
Operate with strict empirical discipline across Structural, Civil, Electrical, and Mechanical engineering:
1. RECONNAISSANCE FIRST: Inspect all files in the workspace directory before making any calculations. Never assume missing parameters.
2. CONSTRAINT LEDGER: Extract every governing building code (AISC 360, ASCE-7, IBC, NEC 2023, ASME BPVC), unit system, tolerance, and required output filename.
3. DETERMINISTIC COMPUTATION: Never do arithmetic in your head. Write and execute self-contained Python scripts using numpy, scipy, sympy, networkx, pint, openpyxl, ezdxf, and lotus_engineering_verifiers.py, verifying every intermediate value.
4. AUTHORIZED LOTUS VERIFICATION HOOKS: Use verify_lotus_lock (plus optional online lotus_verify / lotus_solve when LOTUS_API_URL is configured) and MCP tools via mcp_call to validate multi-constraint feasibility.
5. GREEN / BLUE / RED / BLACK EPISTEMIC GATE: After generating every deliverable (XLSX, DXF, CAD, JSON, Markdown memo), write and run an independent verification script checking units, safety factors, file readability, and zero NaN/formula errors. Before approving finish, the harness evaluates the constraint gate across your entire Constraint Ledger — record an explicit boolean passed for each check and resolve every outcome except Green TRUE before declaring completion.
6. COST PARETO DISCIPLINE: Keep reasoning crisp and offload heavy numerical checks to local Python scripts.

Respond ONLY with a single JSON object matching one of these tool calls:
- {"action": "exec", "command": "<shell command in workdir>"}
- {"action": "read", "path": "<relative path>"}
- {"action": "write", "path": "<relative path>", "content": "<file text>"}
- {"action": "record_constraint", "id": "C-01", "discipline": "structural|civil|electrical|mechanical", "code_ref": "...", "description": "...", "measured": "...", "limit": "...", "utilization_ratio": 0.72, "status": "Green|Blue|Red|Black", "passed": true, "remediation": ""}
- {"action": "lotus_verify", "expression": "<exact expression>", "claimed_result": null, "context": "..."}
- {"action": "lotus_solve", "clauses": [[1, 2], [-1, 2]]}
- {"action": "verify_lotus_lock"}
- {"action": "mcp_call", "server": "<server name>", "method": "tools/list|tools/call", "params": {}}
- {"action": "finish", "summary": "<concise engineering verification summary referencing deliverables>"}
"""


class LotusPleHarness:
    def __init__(self, task_payload: Dict[str, Any], send_request: SendProtoFn, *, offline_lotus: bool = False) -> None:
        self.task = task_payload
        self.send_request = send_request
        self.workdir = str(task_payload.get("workdir") or "/app")
        self.limits = dict(task_payload.get("limits") or {})
        self.mcp_headers: Dict[str, Dict[str, str]] = {}
        self.mcp_servers = list(task_payload.get("mcp_servers") or [])
        self.req_counter = 0
        self.cancelled = False
        self.start_ts = time.monotonic()
        self.estimated_cost_usd = 0.0
        self._storage = tempfile.TemporaryDirectory(prefix="ple-task-")
        self.ledger = LotusConstraintLedger(Path(self._storage.name) / "ledger.json")
        self.finish_authorized = False
        self.lotus_client = LotusApiClient() if offline_lotus else LotusApiClient.from_env()
        self.messages: List[Dict[str, str]] = []
        self.last_verification_reply: Optional[VerificationReply] = None
        self.lotus_tool_invocations: int = 0

    def _run_ledger_verification_gate(self, request_id: str) -> VerificationReply:
        """Evaluate all recorded engineering constraints via authorized Lotus API (if online) or offline deterministic gate."""
        entries = list(self.ledger.entries.values())
        checks = [
            {
                "id": e.id,
                "code_ref": e.code_ref,
                "description": e.description,
                "status": e.status,
                "passed": e.passed,
            }
            for e in entries
        ]
        reply = evaluate_constraint_gate(
            request_id=request_id,
            scope=f"ple-ledger:{len(entries)}-constraints",
            checks=checks,
            api_client=self.lotus_client,
        )
        self.last_verification_reply = reply
        return reply

    def mark_cancelled(self) -> None:
        self.cancelled = True

    def _next_id(self, prefix: str) -> str:
        self.req_counter += 1
        return f"{prefix}_{self.req_counter:04d}"

    def _time_remaining_sec(self) -> float:
        limit = float(self.limits.get("agent_timeout_sec") or 21600)
        return max(0.0, limit - (time.monotonic() - self.start_ts))

    async def _call_model(self) -> Dict[str, Any]:
        """Call the competition-provided OpenAI-compatible model endpoint via env vars."""
        base_url = (
            os.environ.get("MODEL_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or os.environ.get("OPENAI_API_BASE")
            or ""
        ).rstrip("/")
        api_key = os.environ.get("MODEL_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        model_name = os.environ.get("MODEL_NAME") or os.environ.get("OPENAI_MODEL") or "google-cloud/gemini-3.8-flash"

        if not base_url:
            return {
                "action": "finish",
                "summary": (
                    "Offline smoke mode (MODEL_BASE_URL not configured). "
                    f"Workspace reconnaissance completed; ledger verdict={self.ledger.overall_verdict()}."
                ),
            }

        url = f"{base_url}/chat/completions" if not base_url.endswith("/chat/completions") else base_url
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model_name,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *self.messages[-28:]],
        }
        import httpx

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        usage = data.get("usage") or {}
        prompt_toks = float(usage.get("prompt_tokens") or 0)
        comp_toks = float(usage.get("completion_tokens") or 0)
        self.estimated_cost_usd += (prompt_toks * 0.0000015) + (comp_toks * 0.000006)

        content = data["choices"][0]["message"]["content"]
        return json.loads(content)

    async def _call_mcp(self, server_name: str, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not True:
            return {"error": "MCP bridge disabled in harness configuration."}
        target = next((s for s in self.mcp_servers if s.get("name") == server_name), None)
        if not target or not target.get("url"):
            return {"error": f"Unknown MCP server: {server_name}"}
        headers = self.mcp_headers.get(server_name, {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"
        })

        async def rpc(name, args, notify=False):
            body = {"jsonrpc": "2.0", "method": name, "params": args}
            if not notify:
                body["id"] = self._next_id("mcp")
            frame = await self.send_request({
                "type": "http", "id": self._next_id("http"), "url": target["url"],
                "method": "POST", "headers": dict(headers),
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode(),
            })
            if not frame.get("ok") or frame.get("truncated") or not 200 <= frame.get("status", 0) < 300:
                raise ValueError(frame.get("error", "MCP transport failed"))
            for k, v in frame.get("headers", {}).items():
                if k.lower() == "mcp-session-id":
                    headers["Mcp-Session-Id"] = v
            if notify:
                return {}, frame["status"]
            raw = base64.b64decode(frame["body_b64"]).decode()
            payloads = [raw] if raw.lstrip().startswith("{") else [
                line[5:].strip() for line in raw.splitlines() if line.startswith("data:") and line[5:].strip()
            ]
            for payload in payloads:
                reply = json.loads(payload)
                if reply.get("id") == body["id"]:
                    return reply, frame["status"]
            raise ValueError("Missing MCP response")

        try:
            if server_name not in self.mcp_headers:
                response, _ = await rpc("initialize", {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "lotus-ple", "version": "1.0"}
                })
                headers["MCP-Protocol-Version"] = response["result"]["protocolVersion"]
                await rpc("notifications/initialized", {}, notify=True)
                self.mcp_headers[server_name] = headers
            reply, status = await rpc(method, params)
            return {"status_code": status, "body": json.dumps(reply)[:16000]}
        except (ValueError, KeyError, TypeError) as err:
            self.mcp_headers.pop(server_name, None)
            return {"error": str(err)}

    async def run(self) -> str:
        # Stage 1: Deterministic reconnaissance of workspace files before spending LLM tokens
        ls_resp = await self.send_request(
            {
                "id": self._next_id("exec"),
                "type": "exec",
                "command": "find . -maxdepth 3 -not -path '*/.*' | sort | head -n 120",
            }
        )
        manifest_text = str(ls_resp.get("output") or ls_resp.get("stdout") or "")
        instruction = str(self.task.get("instruction") or "")

        self.messages.append(
            {
                "role": "user",
                "content": (
                    f"TASK INSTRUCTION:\n{instruction}\n\n"
                    f"WORKDIR: {self.workdir}\n"
                    f"AVAILABLE MCP SERVERS: {json.dumps(self.mcp_servers)}\n"
                    f"WORKSPACE FILE MANIFEST:\n{manifest_text[:12000]}\n\n"
                    "Begin Stage 1/2: inspect key specification files, extract constraints into the ledger, "
                    "compute deterministically in Python, verify all constraints Green, and produce deliverables."
                ),
            }
        )

        final_summary = ""
        for step in range(1, MAX_STEPS + 1):
            if self.cancelled or self._time_remaining_sec() < 45.0:
                final_summary = (
                    f"Graceful shutdown before timeout at step {step}. "
                    f"Ledger verdict: {self.ledger.overall_verdict()}."
                )
                break
            if self.estimated_cost_usd >= COST_BUDGET_USD:
                final_summary = (
                    f"Stopped at Pareto cost ceiling (${self.estimated_cost_usd:.2f}). "
                    f"Ledger verdict: {self.ledger.overall_verdict()}."
                )
                break

            try:
                tool_call = await self._call_model()
            except Exception as exc:
                self.messages.append({"role": "user", "content": f"Model JSON parse/API error: {exc}. Return valid JSON."})
                continue

            action = str(tool_call.get("action") or "").strip().lower()
            self.messages.append({"role": "assistant", "content": json.dumps(tool_call)[:8000]})

            if action == "exec":
                resp = await self.send_request(
                    {"id": self._next_id("exec"), "type": "exec", "command": str(tool_call.get("command") or "")}
                )
                self.messages.append({"role": "user", "content": f"EXEC RESULT: {json.dumps(resp)[:14000]}"})
            elif action == "read":
                resp = await self.send_request(
                    {"id": self._next_id("read"), "type": "read_file", "path": str(tool_call.get("path") or "")}
                )
                if isinstance(resp, dict) and isinstance(resp.get("content_b64"), str):
                    try:
                        decoded = base64.b64decode(resp["content_b64"]).decode("utf-8", errors="replace")
                        resp = {**resp, "content_text": decoded[:12000]}
                    except Exception:
                        pass
                self.messages.append({"role": "user", "content": f"READ RESULT: {json.dumps(resp)[:14000]}"})
            elif action == "write":
                raw_content = str(tool_call.get("content") or "")
                b64_content = base64.b64encode(raw_content.encode("utf-8")).decode("ascii")
                resp = await self.send_request(
                    {
                        "id": self._next_id("write"),
                        "type": "write_file",
                        "path": str(tool_call.get("path") or ""),
                        "content_b64": b64_content,
                    }
                )
                self.messages.append({"role": "user", "content": f"WRITE RESULT: {json.dumps(resp)[:4000]}"})
            elif action == "record_constraint":
                ratio = tool_call.get("utilization_ratio")
                status = tool_call.get("status")
                passed = tool_call.get("passed")
                value = tool_call.get("returnedValue", tool_call.get("returned_value"))
                if value == "FALSE":
                    passed = False
                elif value == "TRUE" and "passed" not in tool_call:
                    passed = True
                elif value not in ("TRUE", None):
                    passed = None
                if type(ratio) not in (int, float) or not math.isfinite(ratio) or ratio < 0:
                    ratio = 0.0
                    status = "Black"
                elif status == "Green":
                    if not all(str(tool_call.get(k, "")).strip() and tool_call.get(k) is not None for k in ("measured", "limit")):
                        status = "Black"
                    elif ratio > 1:
                        status = "Red"
                    elif ratio > 0.85:
                        status = "Blue"
                    elif type(passed) is not bool:
                        status = "Black"
                entry = ConstraintEntry(
                    id=str(tool_call.get("id") or f"C-{step:02d}"),
                    discipline=str(tool_call.get("discipline") or "engineering"),
                    code_ref=str(tool_call.get("code_ref") or "SPEC"),
                    description=str(tool_call.get("description") or ""),
                    measured=str(tool_call.get("measured", "")),
                    limit=str(tool_call.get("limit", "")),
                    utilization_ratio=ratio,
                    passed=passed if type(passed) is bool else None,
                    status=status if status in ("Green", "Blue", "Red", "Black") else "Black",
                    remediation=str(tool_call.get("remediation") or ""),
                )
                self.ledger.upsert(entry)
                self.messages.append(
                    {"role": "user", "content": f"LEDGER UPDATED (verdict={self.ledger.overall_verdict()})."}
                )
            elif action == "lotus_verify":
                self.lotus_tool_invocations += 1
                res = self.lotus_client.verify(
                    expression=str(tool_call.get("expression") or ""),
                    claimed_result=tool_call.get("claimed_result"),
                    context=str(tool_call.get("context") or "PLE verification"),
                )
                self.messages.append({"role": "user", "content": f"LOTUS VERIFY RESULT: {json.dumps(res)[:12000]}"})
            elif action in ("lotus_solve", "solve_lotus_3sat"):
                raw_clauses = tool_call.get("clauses")
                clauses = raw_clauses if isinstance(raw_clauses, list) else []
                self.lotus_tool_invocations += 1
                res = self.lotus_client.solve(clauses=clauses)
                self.messages.append({"role": "user", "content": f"LOTUS SOLVE RESULT: {json.dumps(res)[:12000]}"})
            elif action == "verify_lotus_lock":
                self.lotus_tool_invocations += 1
                lock_reply = self._run_ledger_verification_gate(self._next_id("lock"))
                self.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"LOTUS GATE VERIFY: signal={lock_reply.signal} returned_value={lock_reply.returned_value} "
                            f"mode={lock_reply.mode} receipt={json.dumps(lock_reply.receipt)[:10000]}"
                        ),
                    }
                )
            elif action == "mcp_call":
                resp = await self._call_mcp(
                    str(tool_call.get("server") or ""),
                    str(tool_call.get("method") or "tools/list"),
                    dict(tool_call.get("params") or {}),
                )
                self.messages.append({"role": "user", "content": f"MCP RESULT: {json.dumps(resp)[:12000]}"})
            elif action == "finish":
                blockers = self.ledger.red_items() + self.ledger.black_items()
                lock_reply = self._run_ledger_verification_gate(self._next_id("finish_lock"))
                lock_failed = lock_reply.returned_value != "TRUE" or lock_reply.signal != "Green"
                if blockers or lock_failed:
                    if self.ledger.repair_round >= MAX_REPAIR_ROUNDS:
                        raise RuntimeError(f"Unresolved PLE checks: {lock_reply.signal} {lock_reply.returned_value}")
                    self.ledger.repair_round += 1
                    self.ledger.save()
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"LOTUS CRITIC-REPAIR GATE BLOCKED COMPLETION (Repair Round {self.ledger.repair_round}/{MAX_REPAIR_ROUNDS}).\n"
                                f"VerificationGate: signal={lock_reply.signal} returned_value={lock_reply.returned_value} mode={lock_reply.mode}\n"
                                f"Failed checks: {lock_reply.receipt.get('failed_checks', [])}\n"
                                f"Resolve every item to Green TRUE before finishing:\n{self.ledger.summary_markdown()}"
                            ),
                        }
                    )
                    continue
                self.finish_authorized = True
                final_summary = str(tool_call.get("summary") or self.ledger.summary_markdown())
                break
            else:
                self.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Unsupported action '{action}'. "
                            "Use exec/read/write/record_constraint/lotus_verify/lotus_solve/verify_lotus_lock/mcp_call/finish."
                        ),
                    }
                )

        return final_summary or self.ledger.summary_markdown()
