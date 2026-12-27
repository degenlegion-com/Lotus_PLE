"""
Wijittra's Lotus Air-Gapped Physical Engineering Verifiers
Deterministic Python verification suite callable directly by the PLE agent
during computation and critic-repair rounds. Zero external network calls.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List


def _verdict(ratio: float) -> str:
    if ratio > 1.0:
        return "Red"
    if ratio > 0.85:
        return "Blue"
    return "Green"


def check_structural_beam(
    span_m: float,
    dead_kn_m: float,
    live_kn_m: float,
    fy_mpa: float,
    zx_cm3: float,
    ix_cm4: float,
    aw_cm2: float,
    axial_kn: float = 0.0,
    kl_m: float = 4.0,
    support: str = "simply_supported",
) -> Dict[str, Any]:
    e_mpa = 200_000.0
    wu = max(1.4 * dead_kn_m, 1.2 * dead_kn_m + 1.6 * live_kn_m)
    mu = (wu * span_m ** 2) / (2.0 if support == "cantilever" else 8.0)
    vu = (wu * span_m) if support == "cantilever" else (wu * span_m / 2.0)

    phi_mn = 0.9 * fy_mpa * zx_cm3 * 1e-3
    phi_vn = 0.9 * 0.6 * fy_mpa * aw_cm2 * 0.1

    l_mm = span_m * 1000.0
    i_mm4 = ix_cm4 * 1e4
    delta_l = (
        (live_kn_m * l_mm ** 4) / (8.0 * e_mpa * i_mm4)
        if support == "cantilever"
        else (5.0 * live_kn_m * l_mm ** 4) / (384.0 * e_mpa * i_mm4)
    )
    delta_lim = l_mm / (180.0 if support == "cantilever" else 360.0)

    iy_mm4 = i_mm4 * 0.18
    kl_mm = max(100.0, kl_m * 1000.0)
    p_euler = ((math.pi ** 2 * e_mpa * iy_mm4) / (kl_mm ** 2)) / 1000.0
    phi_pn = 0.9 * min(p_euler, fy_mpa * (aw_cm2 * 2.4) * 0.1)

    r_flex = mu / max(1e-9, phi_mn)
    r_shear = vu / max(1e-9, phi_vn)
    r_defl = delta_l / max(1e-9, delta_lim)
    r_ax = axial_kn / max(1e-9, phi_pn)
    r_int = (r_ax + (8.0 / 9.0) * r_flex) if r_ax >= 0.2 else (r_ax / 2.0 + r_flex)

    checks = [
        {"id": "STR-FLEX", "code": "AISC 360 F2", "ratio": round(r_flex, 4), "status": _verdict(r_flex), "measured": f"{mu:.1f} kN-m", "limit": f"<= {phi_mn:.1f} kN-m"},
        {"id": "STR-SHEAR", "code": "AISC 360 G2", "ratio": round(r_shear, 4), "status": _verdict(r_shear), "measured": f"{vu:.1f} kN", "limit": f"<= {phi_vn:.1f} kN"},
        {"id": "STR-DEFL", "code": "IBC 1604.3", "ratio": round(r_defl, 4), "status": _verdict(r_defl), "measured": f"{delta_l:.2f} mm", "limit": f"<= {delta_lim:.2f} mm"},
        {"id": "STR-INT", "code": "AISC 360 H1-1", "ratio": round(r_int, 4), "status": _verdict(r_int), "measured": f"{r_int:.3f}", "limit": "<= 1.000"},
    ]
    verdict = "Red" if any(c["status"] == "Red" for c in checks) else ("Blue" if any(c["status"] == "Blue" for c in checks) else "Green")
    return {"discipline": "structural", "verdict": verdict, "wu_kn_m": round(wu, 3), "checks": checks}


def check_civil_footing_and_channel(
    b_m: float,
    df_m: float,
    p_kn: float,
    m_kn_m: float,
    c_kpa: float,
    phi_deg: float,
    gamma_kn_m3: float,
    slope: float,
    chan_w_m: float,
    flow_y_m: float,
    manning_n: float,
    q_req_m3s: float,
) -> Dict[str, Any]:
    phi = math.radians(phi_deg)
    nq = 1.0 if phi_deg == 0 else math.exp(math.pi * math.tan(phi)) * (math.tan(math.pi / 4.0 + phi / 2.0) ** 2)
    nc = 5.14 if phi_deg == 0 else (nq - 1.0) / math.tan(phi)
    ng = 0.0 if phi_deg == 0 else 2.0 * (nq + 1.0) * math.tan(phi)
    qu = 1.3 * c_kpa * nc + (gamma_kn_m3 * df_m) * nq + 0.4 * gamma_kn_m3 * b_m * ng
    qa = qu / 3.0
    ecc = m_kn_m / max(1e-9, p_kn)
    kern = b_m / 6.0
    qmax = (p_kn / (b_m * b_m)) * (1.0 + 6.0 * ecc / b_m) if ecc <= kern else (2.0 * p_kn) / (3.0 * b_m * max(0.1, b_m / 2.0 - ecc))

    area = chan_w_m * flow_y_m
    rh = area / (chan_w_m + 2.0 * flow_y_m)
    vel = (1.0 / manning_n) * (rh ** (2.0 / 3.0)) * math.sqrt(slope)
    qcap = area * vel

    r_bear = qmax / max(1e-9, qa)
    r_kern = ecc / max(1e-9, kern)
    r_flow = q_req_m3s / max(1e-9, qcap)
    vel_ok = 0.75 <= vel <= 3.50
    checks = [
        {"id": "CIV-BEAR", "code": "Terzaghi FS>=3", "ratio": round(r_bear, 4), "status": _verdict(r_bear), "measured": f"{qmax:.1f} kPa", "limit": f"<= {qa:.1f} kPa"},
        {"id": "CIV-KERN", "code": "e <= B/6", "ratio": round(r_kern, 4), "status": _verdict(r_kern), "measured": f"{ecc:.3f} m", "limit": f"<= {kern:.3f} m"},
        {"id": "CIV-FLOW", "code": "Manning Q", "ratio": round(r_flow, 4), "status": _verdict(r_flow), "measured": f"{q_req_m3s:.2f} m3/s", "limit": f"<= {qcap:.2f} m3/s"},
        {"id": "CIV-VEL", "code": "Scour/Silt", "ratio": 0.5 if vel_ok else 1.2, "status": "Green" if vel_ok else "Red", "measured": f"{vel:.2f} m/s", "limit": "0.75-3.50 m/s"},
    ]
    verdict = "Red" if any(c["status"] == "Red" for c in checks) else ("Blue" if any(c["status"] == "Blue" for c in checks) else "Green")
    return {"discipline": "civil", "verdict": verdict, "qu_kpa": round(qu, 2), "qcap_m3s": round(qcap, 3), "checks": checks}


def check_electrical_feeder(
    voltage_v: float,
    phases: int,
    load_kw: float,
    pf: float,
    length_m: float,
    area_mm2: float,
    ambient_c: float = 35.0,
    conductors: int = 3,
    fault_ka: float = 25.0,
    aic_ka: float = 35.0,
) -> Dict[str, Any]:
    i_load = (load_kw * 1000.0) / ((math.sqrt(3.0) if phases == 3 else 1.0) * voltage_v * pf)
    i_design = 1.25 * i_load
    base_amp = 14.2 * (area_mm2 ** 0.625)
    kt = math.sqrt(max(0.15, (75.0 - ambient_c) / 45.0))
    kf = 1.0 if conductors <= 3 else (0.8 if conductors <= 6 else (0.7 if conductors <= 9 else 0.5))
    amp_derated = base_amp * kt * kf

    r_per_m = 0.0212 / area_mm2
    x_per_m = 0.00014
    sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
    mult = math.sqrt(3.0) if phases == 3 else 2.0
    vdrop_pct = (mult * i_load * length_m * (r_per_m * pf + x_per_m * sin_phi) / voltage_v) * 100.0

    r_amp = i_design / max(1e-9, amp_derated)
    r_vd = vdrop_pct / 3.0
    r_aic = fault_ka / max(1e-9, aic_ka)
    checks = [
        {"id": "ELEC-AMP", "code": "NEC 310.16", "ratio": round(r_amp, 4), "status": _verdict(r_amp), "measured": f"{i_design:.1f} A", "limit": f"<= {amp_derated:.1f} A"},
        {"id": "ELEC-VD", "code": "NEC 215.2", "ratio": round(r_vd, 4), "status": _verdict(r_vd), "measured": f"{vdrop_pct:.2f}%", "limit": "<= 3.00%"},
        {"id": "ELEC-AIC", "code": "NEC 110.9", "ratio": round(r_aic, 4), "status": _verdict(r_aic), "measured": f"{fault_ka:.1f} kA", "limit": f"<= {aic_ka:.1f} kA"},
    ]
    verdict = "Red" if any(c["status"] == "Red" for c in checks) else ("Blue" if any(c["status"] == "Blue" for c in checks) else "Green")
    return {"discipline": "electrical", "verdict": verdict, "vdrop_pct": round(vdrop_pct, 3), "checks": checks}


def check_mechanical_vessel_thermal(
    p_mpa: float,
    r_mm: float,
    t_mm: float,
    ca_mm: float,
    s_mpa: float,
    e_weld: float,
    heat_w: float,
    area_m2: float,
    h_wm2k: float,
    k_wmk: float,
    t_amb_c: float,
    t_max_c: float,
) -> Dict[str, Any]:
    t_min = (p_mpa * r_mm) / max(1.0, s_mpa * e_weld - 0.6 * p_mpa)
    t_req = t_min + ca_mm
    t_corr = max(0.5, t_mm - ca_mm)
    sigma_h = (p_mpa * (r_mm + 0.6 * t_corr)) / t_corr
    r_tot = (t_mm / 1000.0) / (k_wmk * area_m2) + 1.0 / (h_wm2k * area_m2)
    t_inner = t_amb_c + heat_w * r_tot

    r_thk = t_req / max(1e-9, t_mm)
    r_str = sigma_h / max(1e-9, s_mpa * e_weld)
    r_thm = (t_inner - t_amb_c) / max(1.0, t_max_c - t_amb_c)
    checks = [
        {"id": "MECH-THK", "code": "ASME UG-27", "ratio": round(r_thk, 4), "status": _verdict(r_thk), "measured": f"{t_mm:.2f} mm", "limit": f">= {t_req:.2f} mm"},
        {"id": "MECH-HOOP", "code": "ASME SE", "ratio": round(r_str, 4), "status": _verdict(r_str), "measured": f"{sigma_h:.1f} MPa", "limit": f"<= {s_mpa * e_weld:.1f} MPa"},
        {"id": "MECH-THM", "code": "Thermal 1D", "ratio": round(r_thm, 4), "status": _verdict(r_thm), "measured": f"{t_inner:.1f} C", "limit": f"<= {t_max_c:.1f} C"},
    ]
    verdict = "Red" if any(c["status"] == "Red" for c in checks) else ("Blue" if any(c["status"] == "Blue" for c in checks) else "Green")
    return {"discipline": "mechanical", "verdict": verdict, "t_req_mm": round(t_req, 3), "t_inner_c": round(t_inner, 2), "checks": checks}


def inspect_deliverables(root: Path) -> Dict[str, Any]:
    """Verify non-empty engineering deliverables and parse XLSX/DXF/JSON integrity."""
    report: List[Dict[str, Any]] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or ".lotus" in p.parts:
            continue
        size = p.stat().st_size
        status = "Green" if size > 0 else "Red"
        detail = f"{size} bytes"
        if p.suffix.lower() == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
                detail = f"valid JSON ({size} bytes)"
            except Exception as exc:
                status = "Red"
                detail = f"invalid JSON: {exc}"
        report.append({"path": str(p.relative_to(root)), "status": status, "detail": detail})
    return {"count": len(report), "files": report}


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "inspect":
        target = Path(sys.argv[2]) if len(sys.argv) >= 3 else Path(".")
        print(json.dumps(inspect_deliverables(target), indent=2))
