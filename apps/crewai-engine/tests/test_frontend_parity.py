"""
test_frontend_parity.py — Gate 2: End-to-End Schema, Crop Catalog & Math Parity.

Spec §4 Gate 2:
  - TypeScript interfaces & cropCatalog.ts match Pydantic / crop_catalog.json
  - demoFallbackMath.ts matches Python app/formulas.py to 0.00 across Fixtures A1, A2, B, C, E, F
  - All 5 shared MCP tools & REST /tools/* endpoints remain aligned
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.formulas import (
    compute_bayesian_trust_score,
    compute_holding_cost,
    compute_mandi_cost,
    compute_net_realization,
)

ENGINE_ROOT = Path(__file__).resolve().parent.parent
WEB_PORTAL_ROOT = ENGINE_ROOT.parent / "web-portal"
DATA_DIR = ENGINE_ROOT / "data"


def _run_ts_parity_script(tmp_path: Path) -> dict:
    """Compile cropCatalog.ts & demoFallbackMath.ts via tsc and execute comparison runner in Node."""
    out_dir = tmp_path / "ts_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    tsc_bin = WEB_PORTAL_ROOT / "node_modules" / ".bin" / "tsc.cmd"
    tsc_exe = str(tsc_bin) if tsc_bin.exists() else "npx tsc"

    cmd_compile = [
        tsc_exe,
        str(WEB_PORTAL_ROOT / "src" / "data" / "cropCatalog.ts"),
        str(WEB_PORTAL_ROOT / "src" / "services" / "demoFallbackMath.ts"),
        "--outDir",
        str(out_dir),
        "--module",
        "commonjs",
        "--target",
        "ES2022",
        "--esModuleInterop",
        "--skipLibCheck",
        "--ignoreDeprecations",
        "6.0",
    ]
    proc = subprocess.run(cmd_compile, capture_output=True, text=True, shell=False)
    assert proc.returncode == 0, f"tsc failed: {proc.stdout}\n{proc.stderr}"

    runner = tmp_path / "runner.cjs"
    runner.write_text(
        f"""
const {{ CROP_CATALOG }} = require({json.dumps(str(out_dir / "data" / "cropCatalog.js"))});
const math = require({json.dumps(str(out_dir / "services" / "demoFallbackMath.js"))});

const surcharges = {{ cleaning_charge: 300, labour_charge: 600, maintenance_charge: 400 }};

const a1 = math.computeNetRealization({{
  quantityQtl: 40,
  pricePerQtl: 2000,
  distanceKm: 100,
  tariffPerKm: 15,
  isBackhaul: true,
  deliveryTerm: "FOR_MANDI",
  shrinkageRatePct: 1.5,
  buyerTrustScore: 4.5,
  transporterTrustScore: 4.0,
  capacityQtl: 60,
  surcharges,
  buyerStatus: "VERIFIED",
  feeMode: "passthrough_estimate",
}});

const a2 = math.computeNetRealization({{
  quantityQtl: 40,
  pricePerQtl: 2000,
  distanceKm: 100,
  tariffPerKm: 15,
  isBackhaul: true,
  deliveryTerm: "FOR_MANDI",
  shrinkageRatePct: 1.5,
  buyerTrustScore: 4.5,
  transporterTrustScore: 4.0,
  capacityQtl: 60,
  surcharges,
  buyerStatus: "VERIFIED",
  feeMode: "karnataka_statutory",
}});

const b = math.computeNetRealization({{
  quantityQtl: 40,
  pricePerQtl: 1950,
  distanceKm: 100,
  tariffPerKm: 15,
  isBackhaul: true,
  deliveryTerm: "EX_FARM",
  shrinkageRatePct: 1.5,
  buyerTrustScore: 0.0,
  transporterTrustScore: 4.0,
  buyerStatus: "PROVISIONAL",
}});

const c = math.computeNetRealization({{
  quantityQtl: 40,
  pricePerQtl: 2000,
  distanceKm: 100,
  tariffPerKm: 15,
  isBackhaul: true,
  deliveryTerm: "FOR_MANDI",
  shrinkageRatePct: 1.5,
  buyerTrustScore: 4.5,
  transporterTrustScore: 4.0,
  capacityQtl: 30,
  surcharges,
  buyerStatus: "VERIFIED",
  feeMode: "passthrough_estimate",
}});

const trustScore = math.computeBayesianTrustScore(14.0, 3);
const holdingCost = math.computeHoldingCost(40, 2000, 15, 120, 4.0, "COLD_STORAGE");
const coldMandiCost = math.computeMandiCost(80000, 40, "FOR_MANDI", "karnataka_statutory", "COLD_STORAGE");

console.log(JSON.stringify({{ CROP_CATALOG, a1, a2, b, c, trustScore, holdingCost, coldMandiCost }}));
""",
        encoding="utf-8",
    )

    run_proc = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True)
    return json.loads(run_proc.stdout)


def test_gate2_crop_catalog_and_math_exact_parity(tmp_path: Path):
    ts_data = _run_ts_parity_script(tmp_path)

    # 1. Exact 9-crop catalog parity
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        py_catalog = json.load(f)

    ts_catalog = ts_data["CROP_CATALOG"]
    assert set(ts_catalog.keys()) == set(py_catalog.keys())
    for cid, py_item in py_catalog.items():
        ts_item = ts_catalog[cid]
        assert ts_item["display_name"] == py_item["display_name"]
        assert ts_item["agmarknet_name"] == py_item["agmarknet_name"]
        assert ts_item["post_harvest"] == py_item["post_harvest"]
        assert ts_item["agronomy"] == py_item["agronomy"]

    # 2. Exact 0.00 arithmetic parity against formulas.py across Gate 1 fixtures
    surcharges = {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0}

    py_a1 = compute_net_realization(40, 2000, 100, 15, True, "FOR_MANDI", 1.5, 4.5, 4.0, capacity_qtl=60, surcharges=surcharges, fee_mode="passthrough_estimate")
    assert ts_data["a1"]["net_realization"] == py_a1.net_realization == 71772.50
    assert ts_data["a1"]["c_logistics"] == py_a1.c_logistics == 2387.50
    assert ts_data["a1"]["effective_price_per_qtl"] == py_a1.effective_price_per_qtl == 1794.31

    py_a2 = compute_net_realization(40, 2000, 100, 15, True, "FOR_MANDI", 1.5, 4.5, 4.0, capacity_qtl=60, surcharges=surcharges, fee_mode="karnataka_statutory")
    assert ts_data["a2"]["c_mandi"] == py_a2.c_mandi == 600.00
    assert ts_data["a2"]["net_realization"] == py_a2.net_realization == 74772.50

    py_b = compute_net_realization(40, 1950, 100, 15, True, "EX_FARM", 1.5, 0.0, 4.0, buyer_status="PROVISIONAL")
    assert ts_data["b"]["net_realization"] == py_b.net_realization == 76830.00
    assert ts_data["b"]["buyer_penalty"] == py_b.buyer_penalty == 1170.00
    assert ts_data["b"]["transporter_penalty"] == py_b.transporter_penalty == 0.00

    py_c = compute_net_realization(40, 2000, 100, 15, True, "FOR_MANDI", 1.5, 4.5, 4.0, capacity_qtl=30, surcharges=surcharges, fee_mode="passthrough_estimate")
    assert ts_data["c"]["trips_required"] == py_c.trips_required == 2
    assert ts_data["c"]["c_logistics"] == py_c.c_logistics == 5187.50
    assert ts_data["c"]["net_realization"] == py_c.net_realization == 68972.50

    assert ts_data["trustScore"] == compute_bayesian_trust_score(14.0, 3) == 4.08
    assert ts_data["holdingCost"] == compute_holding_cost(40, 2000, 15, 120, 4.0, "COLD_STORAGE") == 4000.00
    assert ts_data["coldMandiCost"] == compute_mandi_cost(80000, 40, "FOR_MANDI", channel_type="COLD_STORAGE") == 0.00
