"""
PLE WebSocket Harness Server (docs/protocol.md compliant)
Listens on 0.0.0.0:$PORT, accepts a single evaluator WebSocket session per task,
handles exec/read/write request-response framing, cancel frames (10s flush),
and cleanly emits final done/error frames.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent))

import websockets
from websockets.asyncio.server import ServerConnection, serve

from harness import LotusPleHarness

logging.basicConfig(level=logging.INFO, format="%(asctime)s [lotus-ple] %(levelname)s %(message)s")
logger = logging.getLogger("lotus-ple")


async def handle_session(ws: ServerConnection) -> None:
    raw_init = await ws.recv()
    init_msg = json.loads(raw_init)
    if init_msg.get("type") != "task" or init_msg.get("protocol") != 1:
        await ws.send(json.dumps({"type": "error", "message": f"Expected initial task frame, got {init_msg.get('type')}"}))
        return

    logger.info("Accepted PLE task session=%s workdir=%s", init_msg.get("session"), init_msg.get("workdir"))
    pending: Dict[str, asyncio.Future[Dict[str, Any]]] = {}
    harness_ref: Dict[str, LotusPleHarness] = {}

    async def send_request(frame: Dict[str, Any]) -> Dict[str, Any]:
        req_id = str(frame["id"])
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Dict[str, Any]] = loop.create_future()
        pending[req_id] = fut
        await ws.send(json.dumps(frame))
        return await fut

    async def reader_loop() -> None:
        async for raw in ws:
            msg = json.loads(raw)
            msg_type = msg.get("type")
            if msg_type == "cancel":
                logger.warning("Received cancel frame reason=%s; flushing gracefully", msg.get("reason"))
                if "active" in harness_ref:
                    harness_ref["active"].mark_cancelled()
                for fut in list(pending.values()):
                    if not fut.done():
                        fut.set_result({"ok": False, "cancelled": True})
                return
            req_id = msg.get("id")
            if msg_type == "result" and req_id and req_id in pending and not pending[req_id].done():
                pending.pop(req_id).set_result(msg)

    harness = LotusPleHarness(init_msg, send_request, offline_lotus=True)
    harness_ref["active"] = harness
    reader_task = asyncio.create_task(reader_loop())

    try:
        run_task = asyncio.create_task(harness.run())
        done, _ = await asyncio.wait((reader_task, run_task), return_when=asyncio.FIRST_COMPLETED)
        if reader_task in done:
            await reader_task
            if harness.cancelled:
                # Acknowledge the evaluator timeout without approving a result.
                run_task.cancel()
                await ws.send(json.dumps({
                    "type": "done", "session": init_msg.get("session"),
                    "final_message": "Cancelled. Work is incomplete and unverified.",
                    "cancelled": True, "authorized_to_execute": False,
                }))
                return
            await ws.send(json.dumps({"type": "error", "message": "Task interrupted before verification."}))
            return
        summary = await run_task
        if not harness.finish_authorized:
            raise RuntimeError("PLE stopped before verified completion.")
        await ws.send(
            json.dumps(
                {
                    "type": "done",
                    "final_message": summary,
                    "session": init_msg.get("session"),
                    "message": summary,
                    "summary": summary,
                    "ledger_verdict": harness.ledger.overall_verdict(),
                    "ledger_digest": harness.ledger.digest(),
                    "verification_returned_value": (
                        harness.last_verification_reply.returned_value if harness.last_verification_reply else None
                    ),
                    "verification_receipt": (
                        harness.last_verification_reply.receipt if harness.last_verification_reply else None
                    ),
                }
            )
        )
    except Exception as exc:
        logger.exception("Harness execution failed")
        await ws.send(json.dumps({"type": "error", "session": init_msg.get("session"), "message": str(exc)}))
    finally:
        reader_task.cancel()
        run_task.cancel()
        await asyncio.gather(reader_task, run_task, return_exceptions=True)


async def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    host = os.environ.get("HOST", "0.0.0.0")
    logger.info("Starting Wijittra's Lotus PLE Harness WebSocket server on ws://%s:%d", host, port)
    async with serve(handle_session, host, port, ping_interval=None, max_size=16 * 1024 * 1024):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
