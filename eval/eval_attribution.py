"""Read-only acceptance checks against data/seed.sql; no LLM/API calls.

Run: backend/.venv/Scripts/python.exe eval/eval_attribution.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.graph import run_pipeline
from app.db.connection import execute_query


async def main() -> None:
    cases = []
    for region in ("华东", "华南", "华北", "华西", "全国"):
        state = await run_pipeline(f"2026年10月{region} GMV 为什么下降？按类目和渠道拆开看")
        report = state.get("attribution")
        assert report, state.get("answer")
        # An independent order-only aggregate verifies the report's two period totals.
        scope = "" if region == "全国" else f" AND r.name = '{region}'"
        _, reference = await execute_query(
            "SELECT SUM(o.total_amount) FILTER (WHERE o.order_date < DATE '2026-10-01'), "
            "SUM(o.total_amount) FILTER (WHERE o.order_date >= DATE '2026-10-01') "
            "FROM orders o JOIN regions r ON r.id = o.region_id "
            "WHERE o.order_date >= DATE '2026-09-01' AND o.order_date < DATE '2026-11-01' "
            "AND o.status <> 'cancelled'" + scope
        )
        assert abs(report["baseline"] - float(reference[0][0])) < 0.01
        assert abs(report["current"] - float(reference[0][1])) < 0.01
        for dimension in report["dimensions"].values():
            assert abs(sum(row["delta"] for row in dimension) - report["delta"]) < 0.01
            if report["delta"]:
                assert abs(sum(row["contribution_pct"] for row in dimension) - 100) < 1e-6
        if region == "华东":
            assert report["delta"] < 0
            assert report["dimensions"]["category"][0]["name"] == "数码"
            assert report["dimensions"]["channel"][0]["name"] == "APP"
            assert {s["kind"] for s in report["signals"]} == {"inventory", "traffic"}
        if report["delta"] >= 0:
            assert "下降前提不成立" in state["answer"]
        cases.append({"region": region, "passed": True, "change_pct": report["change_pct"], "report": report})
    output = ROOT / "eval" / "results" / "attribution_acceptance.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"dataset": "data/seed.sql", "cases": cases}, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
    print(json.dumps({"passed": len(cases), "total": len(cases), "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
