"""Regression tests for the evaluator. Uses saved evidence, never the online service."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from .cases import CASES
from .score import ARMS, errors, load, summarize


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name("results.jsonl")
        cls.pairs = load(cls.source)
        cls.cases = {c.id:c for c in CASES}

    def test_published_summary(self):
        for arm, count, requests, robust in [("single",18,52,7), ("multi",21,125,9)]:
            summary = summarize(self.pairs, arm)
            self.assertEqual(summary["passed"], count)
            self.assertEqual(summary["both_phrasings"], robust)
            self.assertEqual(summary["turns"], 52)
            self.assertEqual(summary["http_ok"], requests)
            self.assertEqual(summary["requests"], requests)
            self.assertEqual(summary["strict_pass"], count)
            self.assertEqual(summary["premature_writes"], 0)
        self.assertEqual({k for k,p in self.pairs.items() if bool(p["single"]["errors"]) !=
                          bool(p["multi"]["errors"])}, {"01A", "01B", "11B"})

    def test_incomplete_or_inconsistent_pairs(self):
        raw = [json.loads(line) for line in self.source.read_text(encoding="utf8").splitlines()]
        swap = deepcopy(raw)
        swap[0]["runs"][0]["id"] = "wrong"
        dup = deepcopy(raw)
        dup[0]["runs"][0]["arm"] = dup[0]["runs"][1]["arm"]
        for rows in (raw[1:], raw + raw[:1], swap, dup):
            with self.subTest(size=len(rows)), patch.object(Path, "read_text", return_value="\n".join(
                    json.dumps(r, ensure_ascii=False) for r in rows)):
                # Only replace reads of the input rows, not of hashed program files.
                with patch("evaluation.score.program_hash", return_value=raw[0]["config"]["program"]):
                    with self.assertRaises(ValueError):
                        load(self.source)

    def test_reject_altered_evidence(self):
        for cid, path, value, label in [
            ("01A", ["turns", 0, "cards"], ["p2", "p5"], "1.cards"),
            ("01A", ["turns", 0, "before_confirm", "cart"], ["p1:1"], "1.prewrite"),
            ("01A", ["turns", 2, "buttons"], ["add:p2"], "3.action"),
            ("01A", ["checks", "same_receipt"], False, "retry"),
            ("02A", ["checks", "stale_status"], 200, "stale"),
            ("02A", ["final", "refunds"], ["school"], "database"),
            ("11A", ["turns", 0, "missing"], ["7 天"], "1.text"),
        ]:
            with self.subTest(cid=cid, label=label):
                run = deepcopy(self.pairs[cid]["multi"])
                node = run
                for item in path[:-1]:
                    node = node[item]
                node[path[-1]] = value
                self.assertIn(label, errors(self.cases[cid], run))

    def test_clarification_sensitivity(self):
        for arm, expected in zip(ARMS,(18,20)):
            ok = [c for c in CASES if not self.pairs[c.id][arm]["errors"] and
                  all(not t["clarify"] or ({"学校","哪一款"} & set(s.contains))
                      for s,t in zip(c.steps,self.pairs[c.id][arm]["turns"]))]
            self.assertEqual(len(ok), expected)
