"""
Offline Smoke Test for Wijittra's Lotus PLE Harness (IP-Safe Public Competition Export)
Validates:
  1. All 4 deterministic physical-engineering verifiers:
     - Structural (AISC 360)
     - Civil / Geotechnical (Terzaghi + Manning)
     - Electrical (NEC 2023)
     - Mechanical / Thermal (ASME BPVC Sec. VIII)
  2. Persistent Green / Blue / Red / Black Constraint Ledger & SHA-256 digest
  3. Thin authorized LotusApiClient offline air-gap behavior & constraint gate
  4. Async LotusPleHarness Critic-Repair Gate + MCP hooks + Lotus API actions
  5. IP disclosure safeguard: confirms zero proprietary engine files or archives exist in repo
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from constraint_ledger import ConstraintEntry, LotusConstraintLedger
from lotus_client import LotusApiClient, evaluate_constraint_gate
from lotus_engineering_verifiers import (
    check_civil_footing_and_channel,
    check_electrical_feeder,
    check_mechanical_vessel_thermal,
    check_structural_beam,
)


def main() -> None:
    # 1. Four physical-engineering discipline verifiers (Green pass + Red fail)
    s_ok = check_structural_beam(8.0, 14.0, 18.0, 345.0, 1640.0, 34500.0, 36.0, 180.0, 4.0)
    s_fail = check_structural_beam(14.0, 25.0, 30.0, 250.0, 450.0, 6000.0, 14.0, 500.0, 6.0)
    assert s_ok["verdict"] == "Green" and s_fail["verdict"] == "Red"

    c_ok = check_civil_footing_and_channel(2.6, 1.5, 1150.0, 240.0, 12.0, 32.0, 18.5, 0.003, 1.8, 0.9, 0.014, 2.4)
    c_fail = check_civil_footing_and_channel(1.2, 0.6, 2500.0, 900.0, 0.0, 26.0, 17.0, 0.001, 0.8, 0.5, 0.025, 5.0)
    assert c_ok["verdict"] == "Green" and c_fail["verdict"] == "Red"

    e_ok = check_electrical_feeder(480.0, 3, 110.0, 0.88, 95.0, 95.0, 35.0, 3, 28.0, 35.0)
    e_fail = check_electrical_feeder(208.0, 3, 120.0, 0.78, 180.0, 16.0, 45.0, 8, 42.0, 25.0)
    assert e_ok["verdict"] == "Green" and e_fail["verdict"] == "Red"

    m_ok = check_mechanical_vessel_thermal(2.4, 450.0, 16.0, 3.0, 138.0, 0.85, 18500.0, 4.2, 45.0, 45.0, 30.0, 150.0)
    m_fail = check_mechanical_vessel_thermal(8.5, 650.0, 8.0, 3.0, 138.0, 0.70, 95000.0, 1.5, 18.0, 15.0, 35.0, 110.0)
    assert m_ok["verdict"] == "Green" and m_fail["verdict"] == "Red"

    # 2. Constraint Ledger & SHA-256 Digest
    scratch = tempfile.TemporaryDirectory(prefix="ple-smoke-")
    ledger_file = Path(scratch.name) / "ledger.json"
    ledger_file.unlink(missing_ok=True)
    ledger = LotusConstraintLedger(ledger_file)
    ledger.upsert(
        ConstraintEntry(
            id="SMOKE-01",
            discipline="structural",
            code_ref="AISC 360 F2",
            description="Flexural check",
            measured="360 kN-m",
            limit="<= 441 kN-m",
            utilization_ratio=0.816,
            status="Green",
        )
    )
    assert ledger.overall_verdict() == "Green" and len(ledger.digest()) == 64
    ledger_file.unlink(missing_ok=True)

    # 3. Thin LotusApiClient & 4-Color Offline Constraint Gate
    offline_client = LotusApiClient(base_url="", api_key="")
    assert offline_client.configured is False
    airgap_res = offline_client.verify(expression="2 + 2", claimed_result=4)
    assert airgap_res["mode"] == "offline_airgapped" and airgap_res["returnedValue"] == "OPEN"

    gate_red = evaluate_constraint_gate(
        request_id="req-red",
        scope="smoke-red",
        checks=[{"id": "C1", "status": "Red", "passed": False}],
        api_client=offline_client,
    )
    gate_black = evaluate_constraint_gate(
        request_id="req-black",
        scope="smoke-black",
        checks=[{"id": "C1", "status": "Black", "passed": True}],
        api_client=offline_client,
    )
    gate_green = evaluate_constraint_gate(
        request_id="req-green",
        scope="smoke-green",
        checks=[{"id": "C1", "status": "Green", "passed": True}],
        api_client=offline_client,
    )
    assert gate_red.signal == "Red" and gate_red.returned_value == "NO"
    assert gate_black.signal == "Black" and gate_black.returned_value == "OPEN"
    assert gate_green.signal == "Green" and gate_green.returned_value == "TRUE"

    # 4. Async Critic-Repair Gate + MCP Hook + Lotus API Hooks
    async def test_critic_repair_gate() -> None:
        seen_requests = []

        async def mock_send(frame):
            seen_requests.append(frame)
            return {"ok": True, "output": "./spec.pdf\n./beam_loads.xlsx\n", "exit_code": 0}

        from harness import LotusPleHarness

        h = LotusPleHarness(
            {
                "session": "smoke-01",
                "workdir": "/app",
                "instruction": "Verify beam",
                "limits": {"agent_timeout_sec": 3600},
                "mcp_servers": [{"name": "cad-tools", "url": "http://127.0.0.1:9999/mcp"}],
            },
            mock_send, offline_lotus=True,
        )
        assert not h.lotus_client.configured
        scripted = iter([
            {"action": "lotus_verify", "expression": "360 / 441", "claimed_result": 0.8163},
            {"action": "lotus_solve", "clauses": [[1, 2], [-1, 2]]},
            {"action": "record_constraint", "id": "STR-FLEX", "discipline": "structural", "code_ref": "AISC 360 F2", "description": "Beam flexure", "measured": "510 kN-m", "limit": "<= 441 kN-m", "utilization_ratio": 1.156, "status": "Red", "remediation": "Upgrade to W18x65"},
            {"action": "verify_lotus_lock"},
            {"action": "finish", "summary": "Premature finish while Red (must be blocked)"},
            {"action": "record_constraint", "id": "STR-FLEX", "discipline": "structural", "code_ref": "AISC 360 F2", "description": "Beam flexure after W18x65", "measured": "364.8 kN-m", "limit": "<= 509.2 kN-m", "utilization_ratio": 0.716, "status": "Green", "passed": True},
            {"action": "finish", "summary": "All constraints verified Green after repair."},
        ])

        async def fake_model():
            return next(scripted)

        h._call_model = fake_model  # type: ignore[method-assign]
        summary = await h.run()
        assert h.ledger.repair_round == 1 and h.ledger.overall_verdict() == "Green"
        assert h.lotus_tool_invocations == 3
        assert h.last_verification_reply is not None and h.last_verification_reply.returned_value == "TRUE"
        assert "All constraints verified Green" in summary and len(seen_requests) >= 1

    asyncio.run(test_critic_repair_gate())

    # 5. IP Disclosure Guard: enforce strict public file allowlist and block archives/secrets
    here = Path(__file__).resolve().parent
    allowed_entries = {
        "submission.yaml",
        "requirements.txt",
        "lotus_client.py",
        "serve.py",
        "harness.py",
        "constraint_ledger.py",
        "lotus_engineering_verifiers.py",
        "smoke_test.py",
        "README.md",
        "MANIFEST.pqc.json",
        "__pycache__",
    }
    for name in allowed_entries - {"__pycache__", "MANIFEST.pqc.json"}:
        assert (here / name).is_file(), f"Missing required file {name}"
    if (here / "MANIFEST.pqc.json").exists():
        assert (here / "MANIFEST.pqc.json").is_file()
    cache = here / "__pycache__"
    if cache.exists():
        assert cache.is_dir() and all(
            item.is_file() and not item.is_symlink() and item.suffix == ".pyc" for item in cache.iterdir()
        ), "Unapproved bytecode cache entries"
    unexpected = [p.name for p in here.iterdir() if p.name not in allowed_entries and p.name != ".git"]
    assert not any(p.is_symlink() for p in here.iterdir())
    assert not unexpected, f"Unexpected unapproved artifacts in public PLE directory: {unexpected}"
    for ext in ("*.pyz", "*.zip", "*.sqlite", "*.sqlite-wal", "*.sqlite-shm", "*.pem", "*.key"):
        assert not list(here.rglob(ext)), f"Prohibited archive/key matching {ext} found in public PLE directory"

    print(json.dumps({
        "status": "ALL_SMOKE_TESTS_PASSED",
        "ip_boundary_verified": True,
        "disciplines": 4,
        "verifiers": ["structural_aisc360", "civil_terzaghi_manning", "electrical_nec2023", "mechanical_asme_bpvc"],
        "critic_repair_gate": True,
        "mcp_bridge_supported": True,
        "lotus_api_client_ready": True,
    }))


if __name__ == "__main__":
    main()
