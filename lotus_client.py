"""
Public Thin Client Adapter for the Authorized Wijittra's Lotus Verification API
and Offline Air-Gapped PLE Constraint Gate.

IP & Security Notice:
  - Contains ZERO proprietary Lotus engine source code, archives, or internal schemas.
  - Reads optional LOTUS_API_URL and LOTUS_API_KEY solely from environment variables.
  - Inside air-gapped PLE competition evaluation containers (where external network
    access is disabled), automatically operates in deterministic offline mode using
    the public 4-discipline engineering verifiers and 4-color constraint gate.
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional

SignalColor = Literal["Green", "Red", "Blue", "Black"]


@dataclass
class VerificationReply:
    request_id: str
    scope: str
    signal: SignalColor
    returned_value: Literal["TRUE", "FALSE", "NO", "PENDING", "OPEN"]
    mode: Literal["remote_lotus_api", "offline_deterministic_gate"]
    receipt: Dict[str, Any]

    @property
    def authorized_to_execute(self) -> bool:
        return self.signal == "Green" and self.returned_value == "TRUE"


class LotusApiClient:
    """Thin zero-dependency HTTP/MCP client for the authorized private Wijittra's Lotus API."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        brand: str = "natom",
        timeout_sec: float = 15.0,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.brand = brand
        self.timeout_sec = timeout_sec

    @classmethod
    def from_env(cls) -> "LotusApiClient":
        return cls(
            base_url=os.environ.get("LOTUS_API_URL", ""),
            api_key=os.environ.get("LOTUS_API_KEY", ""),
            brand=os.environ.get("LOTUS_BRAND", "natom"),
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.base_url.startswith(("http://", "https://")))

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "lotus-ple-harness/1.0",
            "X-Lotus-Brand": self.brand,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _post_json(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.configured:
            return {
                "ok": False,
                "mode": "offline_airgapped",
                "lotusColor": "black",
                "returnedValue": "OPEN",
                "note": "LOTUS_API_URL not configured (air-gapped competition mode). Use local engineering verifiers.",
            }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{endpoint}",
            data=data,
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            return {
                "ok": False,
                "mode": "offline_fallback",
                "lotusColor": "black",
                "returnedValue": "OPEN",
                "error": str(exc),
            }

    def verify(
        self,
        *,
        expression: str = "",
        claimed_result: Any = None,
        context: str = "PLE engineering check",
        clauses: Optional[List[List[int]]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"context": context}
        if expression:
            payload["expression"] = expression
        if claimed_result is not None:
            payload["claimedResult"] = claimed_result
        if clauses:
            payload["clauses"] = clauses
        return self._post_json("/api/v1/firewall/verify", payload)

    def solve(self, *, clauses: List[List[int]], context: str = "PLE constraint solve") -> Dict[str, Any]:
        return self._post_json("/api/v1/lotus/solve", {"context": context, "clauses": clauses})

    def call_mcp(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self._post_json(
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments or {}},
            },
        )


def evaluate_constraint_gate(
    *,
    request_id: str,
    scope: str,
    checks: List[Dict[str, Any]],
    api_client: Optional[LotusApiClient] = None,
) -> VerificationReply:
    """
    Canonical 4-color engineering constraint gate:
      - Only nonempty, unanimously affirmative Green checks may finish.
      - Any Red violation -> Red · NO (blocked; repair required)
      - Any Black unknown (and no Red) -> Black · OPEN (blocked; resolve missing data)
    If an authorized LotusApiClient is configured and reachable, also attaches a
    server-issued cryptographic receipt from POST /api/v1/firewall/verify.
    """
    failed_red, open_black, pending, refuted = [], [], [], []
    for c in checks:
        key = str(c.get("id", ""))
        status = c.get("status")
        if status == "Red":
            failed_red.append(key)
        elif status == "Blue":
            pending.append(key)
        elif status != "Green":
            open_black.append(key)
        elif c.get("passed") is False or c.get("returnedValue") == "FALSE":
            refuted.append(key)
        elif c.get("passed") is not True or c.get("returnedValue", "TRUE") != "TRUE":
            open_black.append(key)
    canonical_digest = hashlib.sha256(json.dumps(checks, sort_keys=True).encode("utf-8")).hexdigest()

    remote_receipt: Optional[Dict[str, Any]] = None
    if api_client is not None and api_client.configured and checks:
        n = len(checks)
        lock_var = n + 1
        clauses: List[List[int]] = []
        for idx, chk in enumerate(checks, start=1):
            passed = chk.get("status") == "Green" and chk.get("passed") is True and chk.get("returnedValue", "TRUE") == "TRUE"
            clauses.append([idx] if passed else [-idx])
            clauses.append([-lock_var, idx])
        clauses.append([lock_var])
        resp = api_client.verify(context=f"PLE gate {scope}", clauses=clauses)
        if resp.get("ok") is True and resp.get("receiptSha256"):
            remote_receipt = {
                "receiptSha256": resp.get("receiptSha256"),
                "receiptUrl": resp.get("receiptUrl"),
                "lotusColor": resp.get("lotusColor"),
                "returnedValue": resp.get("returnedValue"),
            }

    receipt: Dict[str, Any] = {
        "checks_evaluated": len(checks),
        "failed_checks": failed_red + refuted,
        "pending_checks": pending,
        "unresolved_checks": open_black,
        "checks_digest_sha256": canonical_digest,
    }
    if remote_receipt is not None:
        receipt["remote_lotus_receipt"] = remote_receipt

    mode: Literal["remote_lotus_api", "offline_deterministic_gate"] = (
        "remote_lotus_api" if remote_receipt is not None else "offline_deterministic_gate"
    )

    if failed_red:
        return VerificationReply(
            request_id=request_id,
            scope=scope,
            signal="Red",
            returned_value="NO",
            mode=mode,
            receipt=receipt,
        )
    if not checks or open_black:
        return VerificationReply(
            request_id=request_id,
            scope=scope,
            signal="Black",
            returned_value="OPEN",
            mode=mode,
            receipt=receipt,
        )
    if refuted:
        return VerificationReply(request_id, scope, "Green", "FALSE", mode, receipt)
    if pending:
        return VerificationReply(request_id, scope, "Blue", "PENDING", mode, receipt)
    if remote_receipt and (remote_receipt["lotusColor"] != "green" or remote_receipt["returnedValue"] != "TRUE"):
        return VerificationReply(request_id, scope, "Black", "OPEN", mode, receipt)
    return VerificationReply(
        request_id=request_id,
        scope=scope,
        signal="Green",
        returned_value="TRUE",
        mode=mode,
        receipt=receipt,
    )
