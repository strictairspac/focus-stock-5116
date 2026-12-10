"""题目场景回归：甲/乙单完整配片、准缺口、2000 片内存上限、并发与幂等。

对应任务叙述：

- 甲单 11–19 级、乙单 12–20 级，共用一副三孔托架（limit=3）；
- 架旁合格片标号 12、13、15、16、18、19，补进 10 张同款 12 级片后，
  旧配片被重复标号淹没，只覆盖 11–16；
- 修复后两单都必须能完整配出，并给出 11–20 内的准缺口；
- 2000 张同盘径片时取单（领域匹配）新增峰值内存不超过 2 MiB；
- 下架与取单并发仍可配片；生效后的新单避开已撤滤片；
- 同一下架单重试不重复下架。
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import tracemalloc
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.domain import orders
from app.domain.contracts import POLICY
from app.domain.engine import evaluate
from tests.support import CatalogCase, PUBLISHER, VIEWER

ROOT = Path(__file__).resolve().parents[1]

ORDER_A = {"low": 11, "high": 19, "tray": 65, "print_day": 50, "limit": 3}
ORDER_B = {"low": 12, "high": 20, "tray": 65, "print_day": 50, "limit": 3}

TWO_MIB = 2 * 1024 * 1024


class OrderScenarioPlanningTests(unittest.TestCase):
    def setUp(self):
        self.records = orders.story_records()

    def test_fixture_matches_the_story_counts(self):
        by_contrast = {}
        for row in self.records:
            by_contrast[row["contrast"]] = by_contrast.get(row["contrast"], 0) + 1
        self.assertEqual(len(self.records), 16)
        self.assertEqual(by_contrast, {12: 11, 13: 1, 15: 1, 16: 1, 18: 1, 19: 1})
        self.assertEqual(sum(1 for r in self.records if r["id"].startswith("P12-EXTRA-")), 10)
        self.assertTrue(all(r["tray"] == 65 and not r["inspection_hold"] for r in self.records))

    def test_order_a_is_fully_printable_with_12_15_18(self):
        result = evaluate(ORDER_A, self.records, POLICY, {})
        self.assertEqual(result["uncovered"], [])
        self.assertEqual(sorted(item["contrast"] for item in result["items"]), [12, 15, 18])
        self.assertEqual([item["id"] for item in result["items"] if item["contrast"] == 12], ["P12"])

    def test_order_b_is_fully_printable_with_13_16_19(self):
        result = evaluate(ORDER_B, self.records, POLICY, {})
        self.assertEqual(result["uncovered"], [])
        self.assertEqual(sorted(item["contrast"] for item in result["items"]), [13, 16, 19])

    def test_ten_extra_grade12_copies_cannot_shrink_coverage(self):
        # 即使补片质量排序更靠前、数量再多，按等级归组后覆盖结果不变。
        flooded = list(self.records)
        for index in range(1984):
            flooded.append(orders._record(f"FLOOD-12-{index:04d}", 12, "Selene", 90, index % 12))
        self.assertEqual(len(flooded), 2000)
        for query, levels in ((ORDER_A, [12, 15, 18]), (ORDER_B, [13, 16, 19])):
            with self.subTest(query=query):
                result = evaluate(query, flooded, POLICY, {})
                self.assertEqual(result["uncovered"], [])
                self.assertEqual(sorted(i["contrast"] for i in result["items"]), levels)

    def test_gap_list_in_11_to_20_is_accurate(self):
        report = orders.solve()
        self.assertTrue(report["orders"]["A"]["complete"])
        self.assertTrue(report["orders"]["B"]["complete"])
        # 排甲单（12/15/18）铺满 11–19，全段内唯一印不到 20；
        # 排乙单（13/16/19）铺满 12–20，全段内唯一印不到 11。
        self.assertEqual(report["orders"]["A"]["gap_in_11_20"], [20])
        self.assertEqual(report["orders"]["B"]["gap_in_11_20"], [11])
        self.assertEqual(report["answer"]["order_a_gap_in_11_20"], [20])
        self.assertEqual(report["answer"]["order_b_gap_in_11_20"], [11])
        # 库内六组标号的覆盖并集包含 11–20 全部等级，没有整体印不了的级。
        self.assertEqual(report["library_union_gap"], [])
        self.assertEqual(report["best_tray_load"]["uncovered"], [20])
        self.assertEqual(report["best_tray_load"]["selected_levels"], [12, 15, 18])

    def test_pick_order_peak_new_memory_with_2000_pieces_under_2mib(self):
        rows = list(self.records)
        for index in range(1984):
            rows.append(orders._record(f"MEM-12-{index:04d}", 12, "Selene", 90, index % 12))
        self.assertEqual(len(rows), 2000)
        tracemalloc.start(25)
        try:
            result_a = evaluate(ORDER_A, rows, POLICY, {})
            result_b = evaluate(ORDER_B, rows, POLICY, {})
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(result_a["uncovered"], [])
        self.assertEqual(result_b["uncovered"], [])
        self.assertLessEqual(peak, TWO_MIB, f"取单新增峰值内存 {peak} 字节超过 2 MiB")

    def test_plan_cli_prints_the_answer(self):
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as tmp:
            db = Path(tmp) / "catalog.sqlite3"
            env = {**os.environ, "PYTHONPATH": str(ROOT)}
            proc = subprocess.run(
                [sys.executable, "-m", "app", "--db", str(db), "plan"],
                capture_output=True, text=True, timeout=30, env=env, cwd=str(ROOT),
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["answer"]["order_a_plan_levels"], [12, 15, 18])
        self.assertEqual(report["answer"]["order_b_plan_levels"], [13, 16, 19])
        self.assertEqual(report["answer"]["order_a_gap_in_11_20"], [20])
        self.assertEqual(report["answer"]["order_b_gap_in_11_20"], [11])

    def test_plan_cli_reads_scenario_file(self):
        scenario = ROOT / "examples" / "orders-scenario.json"
        self.assertTrue(scenario.exists())
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as tmp:
            db = Path(tmp) / "catalog.sqlite3"
            env = {**os.environ, "PYTHONPATH": str(ROOT)}
            proc = subprocess.run(
                [sys.executable, "-m", "app", "--db", str(db), "plan", str(scenario)],
                capture_output=True, text=True, timeout=30, env=env, cwd=str(ROOT),
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["inventory"]["total_qualified"], 16)
        self.assertTrue(report["orders"]["A"]["complete"])
        self.assertTrue(report["orders"]["B"]["complete"])


class RetirementConcurrencyAndRetryTests(CatalogCase):
    def seed_story(self):
        generation = self.seed()
        events = [{"id": row["id"], "sequence": 1, "record": row}
                  for row in orders.story_records()]
        self.edit("ingest", {"events": events}, "ingest-story-scenario")
        self.edit("publish", {"revision": 1, "expected_generation": generation}, "publish-story-scenario")
        return self.catalog.status()["generation"]

    def retire_p19_payload(self, generation):
        return {
            "command": "retire_filter",
            "expected_generation": generation,
            "payload": {"filter": "P19", "revision": 1, "ticket": "OP-77"},
        }

    def test_new_order_after_retirement_avoids_held_filter_and_retry_is_idempotent(self):
        generation = self.seed_story()
        payload = self.retire_p19_payload(generation)
        first = self.edit("operate", payload, "retire-p19-key")
        self.assertEqual(first["changed"], ["P19"])
        self.assertEqual(first["response"]["held"], True)

        # 生效后的新乙单避开已撤的 19 级片：20 级失去唯一覆盖来源。
        after = self.catalog.search(VIEWER, ORDER_B)
        self.assertEqual(after["uncovered"], [20])
        self.assertNotIn("P19", [item["id"] for item in after["items"]])
        self.assertGreaterEqual(after["excluded"].get("hold", 0), 1)
        # 甲单不依赖 19 级，仍然完整。
        order_a = self.catalog.search(VIEWER, ORDER_A)
        self.assertEqual(order_a["uncovered"], [])
        self.assertEqual(sorted(i["contrast"] for i in order_a["items"]), [12, 15, 18])

        # 同一下架单、同一幂等键重试：读回原结果，不重复下架。
        retry = self.edit("operate", payload, "retire-p19-key")
        self.assertEqual(retry, first)
        events = self.catalog.events(PUBLISHER, after=0)
        operate_events = [event for event in events if event["action"] == "operate"]
        self.assertEqual(len(operate_events), 1)
        with self.catalog.store.transaction() as db:
            row = db.execute("SELECT sequence, body FROM documents WHERE id='P19'").fetchone()
            self.assertEqual(row["sequence"], 2)
            self.assertTrue(json.loads(row["body"])["inspection_hold"])
            request_count = db.execute(
                "SELECT COUNT(*) AS c FROM requests WHERE actor=? AND key=?",
                (PUBLISHER.name, "retire-p19-key"),
            ).fetchone()["c"]
            self.assertEqual(request_count, 1)

    def test_search_during_concurrent_retirement_always_matches(self):
        generation = self.seed_story()
        errors = []
        reads = [0]
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    result = self.catalog.search(VIEWER, ORDER_A)
                    if not isinstance(result.get("items"), list):
                        errors.append("bad result shape")
                    reads[0] += 1
                except Exception as error:  # noqa: BLE001 - 并发压测需收集全部异常
                    errors.append(repr(error))

        threads = [threading.Thread(target=reader, daemon=True) for _ in range(6)]
        for thread in threads:
            thread.start()
        try:
            # 给读者一点时间进入并发窗口，再执行下架。
            threading.Event().wait(0.15)
            result = self.edit("operate", self.retire_p19_payload(generation), "concurrent-retire")
            self.assertEqual(result["changed"], ["P19"])
            threading.Event().wait(0.35)
        finally:
            stop.set()
            for thread in threads:
                thread.join(5)
        self.assertFalse(errors, errors[:3])
        self.assertGreater(reads[0], 0)
        final_a = self.catalog.search(VIEWER, ORDER_A)
        self.assertEqual(final_a["uncovered"], [])

    def test_concurrent_identical_retire_retries_apply_once(self):
        generation = self.seed_story()
        workers = 4
        barrier = threading.Barrier(workers)
        payload = self.retire_p19_payload(generation)

        def retry(_index):
            barrier.wait(timeout=5)
            return self.edit("operate", payload, "shared-retire-key")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(retry, range(workers)))
        self.assertEqual(results, [results[0]] * workers)
        events = self.catalog.events(PUBLISHER, after=0)
        self.assertEqual(len([e for e in events if e["action"] == "operate"]), 1)
        with self.catalog.store.transaction() as db:
            row = db.execute("SELECT sequence FROM documents WHERE id='P19'").fetchone()
            self.assertEqual(row["sequence"], 2)


if __name__ == "__main__":
    unittest.main()
