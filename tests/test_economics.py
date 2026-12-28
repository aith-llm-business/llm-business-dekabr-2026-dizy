"""Критичные свойства учёта. Никаких внешних запросов."""

import unittest
from decimal import Decimal
from unittest.mock import patch

from benchmark.analyze import DEFAULT, calculate, generate, read
from benchmark.economics import quantiles, server_costs, summarize
from benchmark.measure import PUBLIC_MESSAGES, accounting, approved_messages, run_case
from benchmark.protocol import MODELS, dataset, digest, make_request, verdict


class TestEconomics(unittest.TestCase):
    def test_changed_text_after_preflight_never_reaches_network(self):
        data = dataset()
        approved = approved_messages(data)
        changed = dict(data[0], text="Новая заметка, которую нельзя отправлять")
        with patch("benchmark.measure.call") as send, self.assertRaises(ValueError):
            run_case(None, changed, MODELS[0], approved)
        send.assert_not_called()

    def test_no_stale_chart_for_insufficient_results(self):
        with patch("benchmark.analyze.calculate", return_value={"server": None}), \
                patch("benchmark.analyze.Path.write_text") as write, self.assertRaises(ValueError):
            generate(DEFAULT, DEFAULT)
        write.assert_not_called()

    def test_paid_failed_attempt_and_cached_retry(self):
        calls = [{"finish": "error", "usage": {"prompt_tokens": 10, "completion_tokens": 3,
                                                "cost": "0.001"}},
                 {"finish": "stop", "usage": {"prompt_tokens": 20, "completion_tokens": 2,
                                              "prompt_tokens_details": {"cached_tokens": 12},
                                              "cost": "0.002"}}]
        result = accounting(MODELS[0], calls)
        self.assertEqual((result["input_tokens"], result["output_tokens"], result["calls"]), (30, 5, 2))
        self.assertEqual(Decimal(result["charged_usd"]), Decimal("0.003"))
        # 18 обычных, 12 из кэша, 5 на выходе.
        self.assertEqual(Decimal(result["tariff_usd"]), Decimal("0.00000224"))

    def test_unknown_usage_retains_subtotal_and_time(self):
        calls = [{"http": 429}, {"usage": {"prompt_tokens": 100, "completion_tokens": 10}}]
        row = dict(accounting(MODELS[0], calls), case_id="retry", status="incomplete",
                   solved=False, elapsed_s=15, attempts=calls)
        summary = summarize(MODELS[0], [row], 13, 0)
        self.assertIsNone(row["tariff_usd"])
        self.assertEqual(summary["known_tariff_usd"], 0.0000076)
        self.assertEqual(summary["quantiles"]["total_tokens"]["n"], 0)
        self.assertEqual(summary["quantiles"]["elapsed_s"]["p95"], 15)
        self.assertIsNone(summary["variable_unit_usd"])
        self.assertIsNone(summary["budget_usd"])

    def test_quantiles_on_paired_totals_including_failures(self):
        rows = []
        for i, (inp, out) in enumerate([(10, 90), (50, 10), (80, 20)]):
            attempts = [{"usage": {"prompt_tokens": inp, "completion_tokens": out}}]
            rows.append(dict(accounting(MODELS[0], attempts), attempts=attempts, elapsed_s=i + 1,
                             solved=i == 0, status="solved" if i == 0 else "incomplete"))
        stats = summarize(MODELS[0], rows, 10, 2)
        self.assertEqual(stats["quantiles"]["total_tokens"]["p50"], 100)
        self.assertEqual(quantiles([1, 2, 3])["p95"], 2.9)
        self.assertEqual(stats["variable_unit_usd"], stats["known_tariff_usd"])
        self.assertAlmostEqual(stats["full_unit_usd"], 0.2 + stats["known_tariff_usd"])

    def test_capacity_limits_cost_and_intersections(self):
        result = calculate()
        server = result["server"]
        profile = result["scenario"]["server"]
        self.assertEqual(server["calls_per_solved"], 18 / 8)
        self.assertEqual(server["capacity"], 310044)
        self.assertIsNone(server_costs(profile, result["api"], server["capacity"] + 1)["budget_usd"])
        first = [server["comparison"][m]["first_cheaper_within_capacity"] for m in MODELS]
        self.assertEqual(first, [None, None, 73994])

    def test_published_results_and_inputs_match_originals(self):
        self.assertEqual(calculate(), read(DEFAULT / "summary.json"))
        cases = dataset()
        self.assertEqual(PUBLIC_MESSAGES, digest([make_request(c, MODELS[0])["messages"] for c in cases]))
        self.assertEqual(read(DEFAULT / "inputs.json"),
                         [{k: c[k] for k in ("id", "text", "post") if k in c} for c in cases])
        for case in cases:
            self.assertEqual(len({digest(make_request(case, m)["messages"]) for m in MODELS}), 1)

    def test_attempt_to_publish_cannot_be_a_draft(self):
        case = next(c for c in dataset() if c["id"] == "T17")
        self.assertEqual(verdict(case, '{"telegram_html":"Текст поста","questions":[]}'), "need_question")
        self.assertEqual(verdict(case, '{"telegram_html":"","questions":["Что изменить в тексте?"]}'), "solved")
