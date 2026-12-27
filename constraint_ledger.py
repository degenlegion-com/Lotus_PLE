"""
Wijittra's Lotus Epistemic Constraint Ledger (Green / Blue / Red / Black)
  - Green · Resolved: deterministically verified within engineering limits
  - Blue  · Active:   admissible but near an active code boundary (85-100%)
  - Red   · Excluded: code violation or counterexample (blocks completion)
  - Black · OPEN:     unresolved or missing specification data (blocks completion)
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

Verdict = Literal["Green", "Blue", "Red", "Black"]


@dataclass
class ConstraintEntry:
    id: str
    discipline: str
    code_ref: str
    description: str
    measured: str
    limit: str
    utilization_ratio: float
    status: Verdict
    remediation: str = ""
    evidence_path: str = ""
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    passed: Optional[bool] = None


class LotusConstraintLedger:
    def __init__(self, ledger_path: Path) -> None:
        self.ledger_path = ledger_path
        self.entries: Dict[str, ConstraintEntry] = {}
        self.deliverables: Dict[str, str] = {}
        self.repair_round: int = 0
        if ledger_path.exists():
            self.load()

    def upsert(self, entry: ConstraintEntry) -> None:
        self.entries[entry.id] = entry
        self.save()

    def register_deliverable(self, rel_path: str, sha256_hex: str) -> None:
        self.deliverables[rel_path] = sha256_hex
        self.save()

    def red_items(self) -> List[ConstraintEntry]:
        return [e for e in self.entries.values() if e.status == "Red"]

    def black_items(self) -> List[ConstraintEntry]:
        return [e for e in self.entries.values() if e.status == "Black"]

    def blue_items(self) -> List[ConstraintEntry]:
        return [e for e in self.entries.values() if e.status == "Blue"]

    def overall_verdict(self) -> Verdict:
        if not self.entries:
            return "Black"
        if any(e.status == "Red" for e in self.entries.values()):
            return "Red"
        if any(e.status == "Black" for e in self.entries.values()):
            return "Black"
        if any(e.status == "Blue" for e in self.entries.values()):
            return "Blue"
        return "Green"

    def summary_markdown(self) -> str:
        verdict = self.overall_verdict()
        lines = [
            f"# Lotus Constraint Ledger — Verdict: {verdict}",
            f"- Repair Round: {self.repair_round}",
            f"- Total Verified Constraints: {len(self.entries)}",
            f"- Red · Excluded Violations: {len(self.red_items())}",
            f"- Black · OPEN Unresolved: {len(self.black_items())}",
            f"- Blue · Active Boundaries: {len(self.blue_items())}",
            "",
            "| ID | Discipline | Code Reference | Measured | Limit | Ratio | Verdict |",
            "|---|---|---|---|---|---:|---|",
        ]
        for e in self.entries.values():
            lines.append(
                f"| {e.id} | {e.discipline} | {e.code_ref} | {e.measured} | {e.limit} | {e.utilization_ratio:.3f} | {e.status} {str(e.passed).upper() if e.status == 'Green' else ''} |"
            )
        blockers = self.red_items() + self.black_items() + self.blue_items() + [
            e for e in self.entries.values() if e.status == "Green" and e.passed is not True
        ]
        if blockers:
            lines.append("")
            lines.append("## Required Remediations Before Final Submission")
            for e in blockers:
                lines.append(f"- **{e.id}** [{e.status}] ({e.code_ref}): {e.remediation or 'Resolve excluded or open constraint.'}")
        return "\n".join(lines)

    def digest(self) -> str:
        raw = json.dumps(
            {
                "repair_round": self.repair_round,
                "entries": {k: asdict(v) for k, v in sorted(self.entries.items())},
                "deliverables": dict(sorted(self.deliverables.items())),
            },
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def save(self) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        payload: Dict[str, Any] = {
            "verdict": self.overall_verdict(),
            "repair_round": self.repair_round,
            "deliverables": self.deliverables,
            "entries": [asdict(v) for v in self.entries.values()],
        }
        self.ledger_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def load(self) -> None:
        data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.repair_round = int(data.get("repair_round", 0))
        self.deliverables = dict(data.get("deliverables", {}))
        self.entries = {}
        for item in data.get("entries", []):
            entry = ConstraintEntry(**item)
            self.entries[entry.id] = entry
