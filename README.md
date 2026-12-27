# lotus-ple-harness — Wijittra's Lotus PLE Engineering Harness (Public Competition Export)

Built by **Wijittra Lotus Engineering** for **Google - Agent Harness on Physical-Engineering's Last Exam (PLE)**.

## Included Public Competition Components
- `submission.yaml` — Official PLE manifest targeting `google-cloud/gemini-3.8-flash` (`{src}` + `/opt/harness/venv`).
- `requirements.txt` — Standard open-source Python scientific, spreadsheet, CAD, and WebSocket dependencies.
- `lotus_engineering_verifiers.py` — Air-gapped deterministic physical-engineering verifiers for Structural (AISC 360), Civil/Geotech (Terzaghi + Manning), Electrical (NEC 2023), and Mechanical/Thermal (ASME BPVC Sec. VIII).
- `constraint_ledger.py` — Persistent `Green / Blue / Red / Black` epistemic constraint ledger & SHA-256 digest.
- `lotus_client.py` — Thin authorized HTTP/MCP client for the private Wijittra's Lotus Verification API (configured solely via `LOTUS_API_URL` and `LOTUS_API_KEY` env vars when online), with automatic deterministic offline gate fallback inside air-gapped PLE containers.
- `harness.py` — 5-stage engineering loop with MCP hooks, Lotus API hooks, Critic-Repair Gate (4 repair rounds), and $8 Pareto cost ceiling.
- `serve.py` — Persistent WebSocket server (`ws://0.0.0.0:$PORT`) implementing `docs/protocol.md`.
- `smoke_test.py` — Self-contained offline acceptance test for all 4 engineering verifiers, ledger, critic-repair gate, and IP boundary verification.

## Public vs. Private IP Boundary
This repository is strictly a **public competition harness**. It contains **no** proprietary Wijittra's Lotus engine source code, executable archives, private research documents, internal traces, or API credentials. All proprietary Lotus computation remains private behind the authorized Wijittra's Lotus API.

The competition server and smoke test disable the remote Lotus client even if Lotus variables are inherited. The optional online client remains available for separate use outside the competition. The model endpoint and task protocol are provided by the evaluator. Local checks do not certify a design or establish a competition score.

## Reproducible Quickstart (GitHub Codespaces / Cloud VM with Docker)
```bash
unset LOTUS_API_URL LOTUS_API_KEY
python3 -B smoke_test.py
HARNESS_DIR="$(pwd)"
git clone https://github.com/google-research/ple.git ../ple
cd ../ple
uv run python -m kit check "$HARNESS_DIR"
```
