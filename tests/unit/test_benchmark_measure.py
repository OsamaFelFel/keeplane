"""Measuring several models and a pair: the helpers and the two workflows.

Nothing here needs a key, a model, Docker or the network: the provider's list is
given as data, and the runs are driven with a stand-in that writes reports.
"""

import argparse
import http.server
import json
import threading
import re
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from components.cli import benchmark_run
from components.cli import knowledge_backtest as kb
from tests.real_tasks import live_setup, measure

ROOT = Path(__file__).resolve().parents[2]
FULL_WORKFLOW = (ROOT / ".github/workflows/benchmark.yml").read_text()
# The measure job; the usage-after job is tested apart.
WORKFLOW = FULL_WORKFLOW.split("\n  usage-after:")[0]
USAGE_AFTER = FULL_WORKFLOW.split("\n  usage-after:")[1]
BACKTEST = (ROOT / ".github/workflows/knowledge-backtest.yml").read_text()

LISTING = [
    {
        "id": "amazon/ergo-1.0",
        "pricing": {
            "prompt": "0.0000008",
            "completion": "0.0000032",
            "input_cache_read": "0.0000002",
        },
    },
    {
        "id": "qwen/qwen3-coder-next",
        "pricing": {
            "prompt": "0.00000022",
            "completion": "0.0000011",
            "input_cache_read": "0.00000002",
            "input_cache_write": "0.00000022",
        },
    },
    {"id": "meta/muse-ember-1.1:free", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "odd/no-price", "pricing": {"prompt": "0.000001"}},
    {"id": "odd/negative", "pricing": {"prompt": "-1", "completion": "-1"}},
    {
        "id": "odd/by-length",
        "pricing": {
            "prompt": "0.000001",
            "completion": "0.000002",
            "overrides": [{"min_prompt_tokens": 1, "prompt": "0.000002"}],
        },
    },
    {"id": "odd/bare", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
]
MODELS = (
    "ergo=openrouter:amazon/ergo-1.0 qwen=openrouter:qwen/qwen3-coder-next "
    "claude-haiku-4-5=anthropic:claude-haiku-4-5"
)


def report(finished, planned, cost, seconds=100.0, calls=10, failed=1, stopped=None,
           not_run=0, refused=None, kind=None, model=None, tokens=1):
    return {
        "planned_tasks": planned,
        "stopped": stopped,
        "provider_refused": refused,
        "stop_kind": kind or ("provider" if refused else None),
        "refused_model": model,
        "totals": {
            "input_tokens": tokens,
            "tasks": planned,
            "not_run": not_run,
            "ran": planned - not_run,
            "finished": finished,
            "cost_usd": None if cost is None else str(cost),
            "cost_per_finished_usd": (
                str(Decimal(cost) / finished) if cost is not None and finished else None
            ),
            "seconds": seconds,
            "tool_calls": calls,
            "failed_tool_calls": failed,
            "failed_share": round(failed / calls, 3) if calls else None,
        },
    }


class ParsingTests(unittest.TestCase):
    def test_models_split_into_id_provider_and_the_providers_own_name(self):
        self.assertEqual(
            measure.parse_models(MODELS + " muse=openrouter:meta/muse-ember-1.1:free"),
            [
                ("ergo", "openrouter", "amazon/ergo-1.0"),
                ("qwen", "openrouter", "qwen/qwen3-coder-next"),
                ("claude-haiku-4-5", "anthropic", "claude-haiku-4-5"),
                ("muse", "openrouter", "meta/muse-ember-1.1:free"),
            ],
        )

    def test_bad_model_inputs_are_refused_before_anything_is_paid(self):
        for bad in (
            "",
            "   ",
            "ergo",
            "ergo=amazon/ergo-1.0",
            "ergo=other:x",
            "Ergo=openrouter:a/b",
            "-x=openrouter:a/b",
            "x=openrouter:",
            "x=openrouter:a/{env:KEY}",
            "x=openrouter:{file:/etc/passwd}",
            "x=openrouter:a b",
            "a=openrouter:m a=openrouter:n",
            "a=openrouter:m b=openrouter:m",
            "c=anthropic:claude-haiku-4-5",
            " ".join(f"m{n}=openrouter:p/m{n}" for n in range(9)),
        ):
            with self.assertRaises(measure.Refused, msg=bad):
                measure.parse_models(bad)

    def test_a_pair_names_two_different_listed_models(self):
        models = measure.parse_models(MODELS)
        self.assertIsNone(measure.parse_pair("", models))
        self.assertEqual(
            measure.parse_pair("duo=ergo:claude-haiku-4-5", models),
            ("duo", "ergo", "claude-haiku-4-5"),
        )
        for bad in (
            "duo",
            "duo=ergo",
            "duo=ergo:ergo",
            "duo=ergo:missing",
            "Duo=ergo:qwen",
            "=ergo:qwen",
            "duo=ergo:qwen:x",
        ):
            with self.assertRaises(measure.Refused, msg=bad):
                measure.parse_pair(bad, models)

    def test_the_limits_have_defaults_and_hard_maximums(self):
        self.assertEqual(measure.parse_limit("", Decimal(2), Decimal(5), "x"), 2)
        self.assertEqual(
            measure.parse_limit("4.5", Decimal(2), Decimal(5), "x"), Decimal("4.5")
        )
        for bad in ("0", "-1", "5.01", "abc", "NaN", "inf", "1e3"):
            with self.assertRaises(measure.Refused, msg=bad):
                measure.parse_limit(bad, Decimal(2), Decimal(5), "x")
        plan = measure.build_plan(MODELS, "", "", "", LISTING, "2026-12-13")
        self.assertEqual((plan["max_usd_per_model"], plan["max_total_usd"]), ("2", "6"))
        with self.assertRaises(measure.Refused):
            measure.build_plan(MODELS, "", "", "15.01", LISTING, "2026-12-13")
        measure.build_plan(MODELS, "", "5", "15", LISTING, "2026-12-13")


class RatesTests(unittest.TestCase):
    def test_per_token_prices_become_dollars_per_million_dated_with_a_source(self):
        rates = measure.rates_for(LISTING, "amazon/ergo-1.0", "2026-12-13")
        self.assertEqual(
            rates,
            {
                "input": "0.8000",
                "output": "3.2000",
                "cache_read": "0.2000",
                "date": "2026-12-13",
                "source": "openrouter /models",
            },
        )
        full = measure.rates_for(LISTING, "qwen/qwen3-coder-next", "2026-12-13")
        self.assertEqual(
            (full["input"], full["cache_read"], full["cache_write"]),
            ("0.2200", "0.0200", "0.2200"),
        )

    def test_the_rates_are_ones_the_connection_route_accepts(self):
        # The route takes at most 4 places and no negative number.
        for name in (
            "amazon/ergo-1.0",
            "qwen/qwen3-coder-next",
            "meta/muse-ember-1.1:free",
        ):
            for key, value in measure.rates_for(LISTING, name, "2026-12-13").items():
                if key not in ("date", "source"):
                    self.assertEqual(
                        Decimal(value), Decimal(value).quantize(Decimal("0.0001"))
                    )
                    self.assertGreaterEqual(Decimal(value), 0)

    def test_a_free_model_has_rates_of_zero_even_when_the_list_omits_it(self):
        for listing in (LISTING, []):
            rates = measure.rates_for(listing, "meta/muse-ember-1.1:free", "2026-12-13")
            self.assertEqual((rates["input"], rates["output"]), ("0.0000", "0.0000"))

    def test_a_model_without_a_usable_price_is_refused(self):
        for name in ("not/listed", "odd/no-price", "odd/negative", "odd/by-length"):
            with self.assertRaises(measure.Refused, msg=name):
                measure.rates_for(LISTING, name, "2026-12-13")

    def test_the_plan_prices_openrouter_models_and_leaves_anthropic_to_the_shipped_list(
        self,
    ):
        plan = measure.build_plan(
            MODELS,
            "duo=ergo:claude-haiku-4-5",
            "",
            "",
            LISTING,
            "2026-12-13",
            pairs_supported=True,
        )
        rates = {m["id"]: m["rates"] for m in plan["models"]}
        self.assertEqual(rates["ergo"]["input"], "0.8000")
        self.assertIsNone(rates["claude-haiku-4-5"])
        self.assertEqual(
            plan["pair"],
            {"name": "duo", "executor": "ergo", "advisor": "claude-haiku-4-5"},
        )

    def test_only_https_addresses_are_read_and_a_failure_says_only_its_kind(self):
        for bad in (
            "http://openrouter.ai/api/v1",
            "https://user:pw@x.test/v1",
            "https://x.test/v1?a=1",
            "ftp://x.test",
            "https://x.test/{env:A}",
        ):
            with self.assertRaises(measure.Refused):
                measure.check_https(bad)
        self.assertEqual(
            measure.check_https("https://openrouter.ai/api/v1/"),
            "https://openrouter.ai/api/v1",
        )
        with mock.patch.object(
            measure, "build_opener", side_effect=OSError("sk-secret-key leaked here")
        ):
            with self.assertRaises(measure.Refused) as caught:
                measure.fetch_json("https://openrouter.ai/api/v1/models")
        self.assertIn("OSError", str(caught.exception))
        self.assertNotIn("sk-secret", str(caught.exception))

    def test_the_key_is_read_from_a_private_file_into_the_header_not_the_address(self):
        seen = {}

        def fake(request, timeout):
            seen["headers"] = dict(request.header_items())
            seen["url"] = request.full_url
            handle = mock.MagicMock()
            handle.__enter__.return_value.read.return_value = (
                b'{"data": {"usage": 1.5}}'
            )
            return handle

        opener = mock.Mock()
        opener.open = fake

        with tempfile.TemporaryDirectory() as scratch:
            header = Path(scratch) / "header"
            header.write_text("Authorization: Bearer sk-test-123456\n")
            with mock.patch.object(measure, "build_opener", return_value=opener):
                answer = measure.fetch_json("https://openrouter.ai/api/v1/key", header)
        self.assertEqual(answer, {"data": {"usage": 1.5}})
        self.assertEqual(seen["headers"]["Authorization"], "Bearer sk-test-123456")
        self.assertNotIn("sk-test", seen["url"])

    def test_bx_08_a_redirect_is_refused_and_the_key_never_reaches_its_target(self):
        seen = {"target": [], "first": []}

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen["target"].append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        target = http.server.HTTPServer(("127.0.0.1", 0), Target)
        address = "http://127.0.0.1:%d/stolen" % target.server_port

        class First(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen["first"].append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", address)
                self.end_headers()

            def log_message(self, *args):
                pass

        first = http.server.HTTPServer(("127.0.0.1", 0), First)
        for server in (target, first):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(
            lambda: [(x.shutdown(), x.server_close()) for x in (target, first)]
        )
        with tempfile.TemporaryDirectory() as scratch:
            header = Path(scratch) / "header"
            header.write_text("Authorization: Bearer sk-test-123456\n")
            # The local test servers speak plain http; the https rule is tested apart.
            with mock.patch.object(measure, "check_https", lambda url: url):
                for header_file in (header, None):
                    with self.assertRaises(measure.Refused) as caught:
                        measure.fetch_json(
                            "http://127.0.0.1:%d/key" % first.server_port, header_file
                        )
                    self.assertIn("HTTPError", str(caught.exception))
                    self.assertNotIn("sk-test", str(caught.exception))
        self.assertEqual(seen["first"], ["Bearer sk-test-123456", None])
        self.assertEqual(seen["target"], [])

    def test_a_cache_read_rate_alone_prices_cache_write_at_the_input_rate(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "list.json"
            row = {
                "model": "m",
                "input_per_million": "0.8000",
                "output_per_million": "3.2000",
                "cache_read_per_million": "0.2000",
            }
            path.write_text(json.dumps({"date": "2026-12-13", "prices": [row]}))
            prices = kb.Prices(path)
            prices.require_cache_rates("m")
            self.assertEqual(prices.rows["m"]["write"], Decimal("0.8000"))
            row.pop("cache_read_per_million")
            path.write_text(json.dumps({"date": "2026-12-13", "prices": [row]}))
            with self.assertRaises(kb.BacktestError):
                kb.Prices(path).require_cache_rates("m")

    def test_the_usage_figures_are_numbers_only(self):
        document = {
            "data": {
                "usage": 3.25,
                "usage_daily": 1,
                "limit": None,
                "limit_remaining": "sk-leak",
                "label": "sk-leak-1234",
            }
        }
        self.assertEqual(
            measure.usage_numbers(document),
            {"usage": 3.25, "limit": None},
        )
        self.assertEqual(
            measure.usage_numbers("junk"),
            dict.fromkeys(("usage", "limit")),
        )
        text = measure.usage_lines({"usage": 3.25}, {"usage": 4.0})
        self.assertIn(
            "Change in the key's usage since this run started; it includes any run in "
            "another lane at the same time: 0.75.",
            text,
        )
        self.assertNotIn("Used by this run", text)
        self.assertNotIn("sk-", text)

    def test_the_backtest_price_list_has_the_models_own_rates(self):
        plan = measure.build_plan(
            "qwen=openrouter:qwen/qwen3-coder-next", "", "", "", LISTING, "2026-12-13"
        )
        with tempfile.TemporaryDirectory() as scratch:
            plan_file, out = Path(scratch) / "plan.json", Path(scratch) / "list.json"
            plan_file.write_text(json.dumps(plan))
            measure.main(
                [
                    "price-list",
                    "--plan",
                    str(plan_file),
                    "--model",
                    "qwen",
                    "--out",
                    str(out),
                ]
            )
            row = json.loads(out.read_text())["prices"][0]
            self.assertEqual(
                (
                    row["model"],
                    row["input_per_million"],
                    row["cache_write_per_million"],
                ),
                ("qwen", "0.2200", "0.2200"),
            )
            self.assertEqual(
                measure.main(
                    ["price-list", "--plan", str(plan_file), "--model", "nope"]
                ),
                1,
            )

    def test_the_backtest_list_fills_a_cache_price_only_where_none_is_charged(self):
        plan = measure.build_plan(
            "ergo=openrouter:amazon/ergo-1.0 muse=openrouter:meta/muse-ember-1.1:free "
            "bare=openrouter:odd/bare",
            "",
            "",
            "",
            LISTING,
            "2026-12-13",
        )
        rows = {}
        with tempfile.TemporaryDirectory() as scratch:
            plan_file = Path(scratch) / "plan.json"
            plan_file.write_text(json.dumps(plan))
            for name in ("ergo", "muse", "bare"):
                out = Path(scratch) / (name + ".json")
                measure.main(
                    [
                        "price-list",
                        "--plan",
                        str(plan_file),
                        "--model",
                        name,
                        "--out",
                        str(out),
                    ]
                )
                rows[name] = json.loads(out.read_text())["prices"][0]
        # A cache read is listed and no write price: written tokens bill as input, and it says so.
        self.assertEqual(
            (
                rows["ergo"]["cache_read_per_million"],
                rows["ergo"]["cache_write_per_million"],
            ),
            ("0.2000", None),
        )
        self.assertEqual(
            (
                rows["muse"]["cache_read_per_million"],
                rows["muse"]["cache_write_per_million"],
            ),
            ("0.0000", "0.0000"),
        )
        # No cache price at all for a paid model: nothing is invented.
        self.assertIsNone(rows["bare"]["cache_read_per_million"])
        self.assertIsNone(rows["bare"]["cache_write_per_million"])


class PlanCommandTests(unittest.TestCase):
    def test_it_writes_the_plan_and_what_the_workflow_passes_on(self):
        with tempfile.TemporaryDirectory() as scratch:
            keys = Path(scratch)
            (keys / "or.key").write_text("x")
            (keys / "an.key").write_text("x")
            out, outputs = keys / "out", keys / "outputs"
            with (
                mock.patch.object(
                    measure, "fetch_json", return_value={"data": LISTING}
                ),
                mock.patch("builtins.print"),
            ):
                code = measure.main(
                    [
                        "plan",
                        "--models",
                        MODELS,
                        "--pair",
                        "duo=ergo:claude-haiku-4-5",
                        "--pairs-supported",
                        "true",
                        "--out",
                        str(out),
                        "--openrouter-key-file",
                        str(keys / "or.key"),
                        "--anthropic-key-file",
                        str(keys / "an.key"),
                        "--github-output",
                        str(outputs),
                    ]
                )
            self.assertEqual(code, 0)
            lines = dict(
                line.split("=", 1) for line in outputs.read_text().splitlines()
            )
            self.assertEqual(lines["anthropic_args"], "--model claude-haiku-4-5")
            self.assertEqual(lines["has_connection"], "true")
            self.assertEqual(lines["pair_arg"], "--pair duo=ergo:claude-haiku-4-5")
            names = [
                m["name"]
                for m in json.loads((out / "connection-models.json").read_text())
            ]
            self.assertEqual(names, ["ergo", "qwen"])

    def test_a_pair_is_not_passed_on_when_the_command_has_no_pair_option(self):
        with tempfile.TemporaryDirectory() as scratch:
            outputs = Path(scratch) / "outputs"
            with (
                mock.patch.object(
                    measure, "fetch_json", return_value={"data": LISTING}
                ),
                mock.patch("builtins.print"),
            ):
                measure.main(
                    [
                        "plan",
                        "--models",
                        "ergo=openrouter:amazon/ergo-1.0 qwen=openrouter:qwen/qwen3-coder-next",
                        "--pair",
                        "duo=ergo:qwen",
                        "--skip-key-check",
                        "--out",
                        scratch,
                        "--github-output",
                        str(outputs),
                    ]
                )
            self.assertIn("pair_arg=\n", outputs.read_text())

    def test_a_model_whose_provider_has_no_key_is_refused_with_no_listing_of_the_key(
        self,
    ):
        with tempfile.TemporaryDirectory() as scratch:
            with (
                mock.patch.object(
                    measure, "fetch_json", return_value={"data": LISTING}
                ),
                mock.patch("builtins.print"),
                mock.patch("sys.stderr"),
            ):
                code = measure.main(["plan", "--models", MODELS, "--out", scratch])
            self.assertEqual(code, 1)
            self.assertFalse((Path(scratch) / "plan.json").exists())


class RunTests(unittest.TestCase):
    def options(self, scratch):
        return argparse.Namespace(out=scratch)

    def plan(self, models=MODELS, pair="", per="2", total="6", pairs=True):
        return measure.build_plan(
            models, pair, per, total, LISTING, "2026-12-13", pairs
        )

    def runner(self, reports, calls):
        def run_one(options, model, pair, limit, report_file):
            calls.append((model, pair, limit))
            answer = reports.get(pair or model)
            if isinstance(answer, tuple):  # (exit code, error text) with no report
                return answer
            report_file.write_text(json.dumps(answer))
            return 0, ""

        return run_one

    def test_models_run_one_after_another_each_inside_its_own_limit(self):
        calls = []
        reports = {
            "ergo": report(3, 5, "1.5"),
            "qwen": report(2, 5, "0.4"),
            "claude-haiku-4-5": report(4, 5, "1.0"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, failed = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual([c[0] for c in calls], ["ergo", "qwen", "claude-haiku-4-5"])
        self.assertEqual([c[2] for c in calls], [2, 2, 2])
        self.assertEqual(spent, Decimal("2.9"))
        self.assertFalse(failed)
        self.assertEqual([r["status"] for r in rows], ["ran"] * 3)

    def test_a_provider_refusal_stops_the_later_units_on_its_connection_only(self):
        calls = []
        reports = {
            "ergo": report(0, 5, "0.1", not_run=5, refused=402,
                           stopped="Stopped: the provider refused the request (HTTP 402)"),
            "qwen": report(3, 5, "0.4"),
            "claude-haiku-4-5": report(4, 5, "1.0"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, _, failed = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        # qwen shares ergo's connection and is not started; the Anthropic model carries on.
        self.assertEqual([c[0] for c in calls], ["ergo", "claude-haiku-4-5"])
        self.assertEqual([r["status"] for r in rows], ["ran", "skipped", "ran"])
        self.assertIn("HTTP 402", rows[1]["stopped"])
        self.assertIn("not run", rows[1]["stopped"])
        self.assertFalse(failed)

    def test_a_refusal_with_nothing_used_does_not_charge_the_whole_limit(self):
        calls = []
        reports = {
            "ergo": report(0, 5, None, not_run=5, refused=402, tokens=0),
            "qwen": report(1, 5, "0.4"),
            "claude-haiku-4-5": report(1, 5, "0.1"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            _, spent, _ = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        # ergo used nothing and qwen shares its connection: only haiku's 0.1 is spent,
        # not ergo's whole limit of 2.
        self.assertEqual(spent, Decimal("0.1"))

    def test_an_expired_sign_in_stops_every_later_unit(self):
        calls = []
        reports = {
            "ergo": report(0, 5, "0.1", not_run=5, kind="sign_in"),
            "qwen": report(3, 5, "0.4"),
            "claude-haiku-4-5": report(4, 5, "1.0"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, _, _ = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual([c[0] for c in calls], ["ergo"])
        self.assertTrue(all("sign-in expired" in r["stopped"] for r in rows[1:]))

    def test_a_model_the_project_does_not_allow_stops_only_that_model(self):
        calls = []
        reports = {
            "ergo": report(0, 5, "0", not_run=5, kind="not_allowed"),
            "qwen": report(3, 5, "0.4"),
            "claude-haiku-4-5": report(4, 5, "1.0"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, _, _ = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual([c[0] for c in calls], ["ergo", "qwen", "claude-haiku-4-5"])

    def test_a_pair_is_skipped_when_either_models_connection_was_refused(self):
        calls = []
        plan = self.plan(pair="duo=qwen:claude-haiku-4-5")
        reports = {
            "ergo": report(3, 5, "0.4"),
            "qwen": report(3, 5, "0.4"),
            "claude-haiku-4-5": report(0, 5, "0.1", not_run=5, refused=403,
                                       model="claude-haiku-4-5"),
            "duo": report(3, 5, "0.4"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, _, _ = measure.run_plan(
                plan, self.options(scratch), self.runner(reports, calls), pair_ok=True
            )
        self.assertNotIn("duo", [c[1] for c in calls])
        self.assertIn("HTTP 403", rows[-1]["stopped"])

    def test_one_task_not_run_is_worded_in_the_singular(self):
        rows = [
            measure.row_from_report("ergo", "x", report(2, 5, "0.1", not_run=1, refused=403)),
            measure.row_from_report("pair duo", "y", report(3, 5, "0.5")),
            measure.row_from_report("claude-haiku-4-5", "z", report(3, 5, "0.9")),
        ]
        lines = measure.answers(rows, ("duo", "ergo", "claude-haiku-4-5"))
        self.assertTrue(all("not judged: 1 task was not run" in line for line in lines))

    def test_a_table_counts_only_the_tasks_that_ran(self):
        rows = [measure.row_from_report("ergo", "x", report(2, 5, "0.1", not_run=3, refused=403))]
        text = measure.table(rows)
        self.assertIn("2/2 that ran, 3 not run", text)

    def test_the_pair_is_not_judged_when_either_side_has_tasks_not_run(self):
        rows = [
            measure.row_from_report("ergo", "x", report(2, 5, "0.1", not_run=3, refused=403)),
            measure.row_from_report("pair duo", "y", report(3, 5, "0.5")),
            measure.row_from_report("claude-haiku-4-5", "z", report(3, 5, "0.9")),
        ]
        lines = measure.answers(rows, ("duo", "ergo", "claude-haiku-4-5"))
        self.assertEqual(len(lines), 2)
        self.assertTrue(all("not judged: 3 tasks were not run" in line for line in lines))
        rows[0] = measure.row_from_report("ergo", "x", report(2, 5, "0.1"))
        self.assertTrue(all("not judged" not in line for line in
                            measure.answers(rows, ("duo", "ergo", "claude-haiku-4-5"))))

    def test_no_new_model_starts_once_the_runs_limit_is_reached(self):
        calls = []
        reports = {m: report(1, 5, "2") for m in ("ergo", "qwen", "claude-haiku-4-5")}
        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, _ = measure.run_plan(
                self.plan(total="4"), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual([c[0] for c in calls], ["ergo", "qwen"])
        self.assertEqual(spent, 4)
        self.assertEqual(rows[2]["status"], "skipped")
        self.assertIn("limit", rows[2]["stopped"])

    def test_a_model_is_given_only_what_is_left_of_the_runs_limit(self):
        calls = []
        reports = {
            "ergo": report(1, 5, "1.6"),
            "qwen": report(1, 5, "0.1"),
            "claude-haiku-4-5": report(1, 5, "0.1"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            measure.run_plan(
                self.plan(total="2.5"),
                self.options(scratch),
                self.runner(reports, calls),
            )
        self.assertEqual(
            [c[2] for c in calls], [2, Decimal("0.9000"), Decimal("0.8000")]
        )

    def test_a_run_with_no_cost_counts_its_whole_limit_and_a_refusal_counts_nothing(
        self,
    ):
        calls = []
        reports = {
            "ergo": (1, ""),
            "qwen": (2, "refused"),
            "claude-haiku-4-5": report(1, 5, "0.5"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, failed = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual(spent, Decimal("2.5"))
        self.assertTrue(failed)
        self.assertEqual([r["status"] for r in rows], ["no report", "refused", "ran"])

    def test_an_unknown_cost_in_a_report_counts_the_models_whole_limit(self):
        calls = []
        reports = {
            "ergo": report(1, 5, None),
            "qwen": report(1, 5, "0"),
            "claude-haiku-4-5": report(1, 5, "0"),
        }
        with tempfile.TemporaryDirectory() as scratch:
            _, spent, _ = measure.run_plan(
                self.plan(), self.options(scratch), self.runner(reports, calls)
            )
        self.assertEqual(spent, 2)

    def test_a_pair_runs_after_the_models_with_the_executor_as_its_model(self):
        calls = []
        reports = {
            "ergo": report(2, 5, "0.5"),
            "qwen": report(1, 5, "0.2"),
            "claude-haiku-4-5": report(3, 5, "1.2"),
            "duo": report(4, 5, "0.9"),
        }
        plan = self.plan(pair="duo=ergo:claude-haiku-4-5")
        with tempfile.TemporaryDirectory() as scratch:
            rows, _, _ = measure.run_plan(
                plan, self.options(scratch), self.runner(reports, calls), pair_ok=True
            )
        self.assertEqual(calls[-1][:2], ("ergo", "duo"))
        self.assertEqual(rows[-1]["label"], "pair duo")

    def test_a_pair_is_not_run_when_the_command_or_the_server_has_no_pairs(self):
        for pairs, ok in ((False, True), (True, False)):
            calls = []
            plan = self.plan(pair="duo=ergo:claude-haiku-4-5", pairs=pairs)
            reports = {
                m: report(1, 5, "0.1") for m in ("ergo", "qwen", "claude-haiku-4-5")
            }
            with tempfile.TemporaryDirectory() as scratch:
                rows, _, _ = measure.run_plan(
                    plan, self.options(scratch), self.runner(reports, calls), pair_ok=ok
                )
            self.assertEqual(len(calls), 3)
            self.assertEqual(rows[-1]["stopped"], measure.PAIR_NOT_RUN)

    def test_the_commands_own_refusal_of_pairs_is_reported_as_not_available(self):
        calls = []
        reports = {
            "ergo": report(1, 5, "0.1"),
            "qwen": report(1, 5, "0.1"),
            "claude-haiku-4-5": report(1, 5, "0.1"),
            "duo": (2, "pairs are not available on this server"),
        }
        plan = self.plan(pair="duo=ergo:claude-haiku-4-5")
        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, failed = measure.run_plan(
                plan, self.options(scratch), self.runner(reports, calls), pair_ok=True
            )
        self.assertEqual(rows[-1]["stopped"], measure.PAIR_NOT_RUN)
        self.assertEqual(spent, Decimal("0.3"))
        self.assertFalse(failed)

    def test_the_benchmark_command_gets_the_limit_the_model_and_the_pair(self):
        options = argparse.Namespace(
            benchmark=["bench"],
            keeplane=["keeplane"],
            out="/o",
            timeout=600,
            score_timeout=180,
            python="py",
            tasks=None,
            developer_home=Path("/h"),
            sandbox_users=True,
            keep_privileges=False,
        )
        environment = {
            "PATH": "/bin",
            "LIVE_OPENAI_COMPATIBLE_API_KEY": "sk-x" * 5,
            "GITHUB_TOKEN": "t" * 20,
            "PYTHONPATH": ".",
        }
        with (
            mock.patch.object(measure.subprocess, "run") as ran,
            mock.patch.dict("os.environ", environment, clear=True),
        ):
            ran.return_value = mock.Mock(returncode=0, stderr="")
            measure.execute(options, "ergo", "duo", Decimal("1.5"), Path("/o/x.json"))
        command, env = ran.call_args[0][0], ran.call_args[1]["env"]
        self.assertEqual(command[command.index("--model") + 1], "ergo")
        self.assertEqual(command[command.index("--max-usd") + 1], "1.5")
        self.assertEqual(command[command.index("--pair") + 1], "duo")
        self.assertIn("--sandbox-users", command)
        self.assertEqual(env, {"PATH": "/bin", "PYTHONDONTWRITEBYTECODE": "1"})


class TaskCapTests(unittest.TestCase):
    def test_the_per_task_cap_is_optional_checked_and_at_most_the_models_limit(self):
        plan = measure.build_plan(MODELS, "", "", "", LISTING, "2026-12-13")
        self.assertIsNone(plan["max_usd_per_task"])
        plan = measure.build_plan(
            MODELS, "", "3", "6", LISTING, "2026-12-13", per_task_text="0.75"
        )
        self.assertEqual(plan["max_usd_per_task"], "0.75")
        for bad in ("0", "-1", "3.01", "abc", "NaN", "{env:X}"):
            with self.assertRaises(measure.Refused, msg=bad):
                measure.build_plan(
                    MODELS, "", "3", "6", LISTING, "2026-12-13", per_task_text=bad
                )

    def test_the_cap_reaches_the_benchmark_command_only_when_given(self):
        base = dict(
            benchmark=["bench"], keeplane=["keeplane"], out="/o", timeout=600,
            score_timeout=180, python="py", tasks=None, developer_home=None,
            sandbox_users=False, keep_privileges=False, max_usd="1.5", pair=None,
        )
        from tests.real_tasks import run as task_run

        plain = task_run.benchmark_command(argparse.Namespace(**base), "ergo", Path("/o/x.json"))
        self.assertNotIn("--max-task-usd", plain)
        capped = task_run.benchmark_command(
            argparse.Namespace(**base, max_task_usd="0.75"), "ergo", Path("/o/x.json")
        )
        self.assertEqual(capped[capped.index("--max-task-usd") + 1], "0.75")
        with mock.patch.object(measure.subprocess, "run") as ran:
            ran.return_value = mock.Mock(returncode=0, stderr="")
            measure.execute(
                argparse.Namespace(**base, max_task_usd="0.75"),
                "ergo", None, Decimal("1.1"), Path("/o/x.json"),
            )
        command = ran.call_args[0][0]
        self.assertEqual(command[command.index("--max-task-usd") + 1], "0.75")
        self.assertEqual(command[command.index("--max-usd") + 1], "1.1")

    def test_the_next_model_gets_what_is_left_of_the_run_as_its_limit(self):
        # The run that spent $5.53 on limits of $1.95 and $3.90: after the first model's
        # $2.80 only $1.10 is left, and that is the limit the second benchmark run gets
        # (its tasks are then each capped at what is left of it).
        plan = measure.build_plan(
            MODELS, "", "1.95", "3.90", LISTING, "2026-12-13", per_task_text="1"
        )
        self.assertEqual(plan["max_total_usd"], "3.90")
        self.assertEqual(
            measure.usable_limit(Decimal("1.95"), Decimal("3.90"), Decimal("2.80")),
            Decimal("1.10"),
        )
        self.assertEqual(
            measure.usable_limit(Decimal("1.95"), Decimal("3.90"), Decimal("0")),
            Decimal("1.95"),
        )

    def test_a_capped_row_and_the_report_line(self):
        document = report(1, 5, "0.9")
        document["totals"]["cost_capped"] = 2
        row = measure.row_from_report("ergo", "amazon/ergo-1.0", document)
        self.assertEqual(row["cost_capped"], 2)
        text = measure.report_text([row], None, Decimal(2), Decimal(6), Decimal("0.9"))
        self.assertIn("Tasks stopped at their cost cap", text)
        self.assertIn("in flight", text)
        quiet = measure.row_from_report("ergo", "amazon/ergo-1.0", report(1, 5, "0.9"))
        self.assertNotIn(
            "Tasks stopped at their cost cap",
            measure.report_text([quiet], None, Decimal(2), Decimal(6), Decimal("0.9")),
        )

    def test_the_workflow_takes_the_cap_as_an_optional_input_through_the_environment(self):
        code = WORKFLOW.split("jobs:")[0]
        task = code.split("      max_usd_per_task:\n")[1].split("\npermissions:")[0]
        self.assertRegex(task, r'required: false\n        default: ""\n        type: string')
        plan = WORKFLOW.split("- name: Check the inputs and read the rates")[1].split("- name:")[0]
        self.assertIn("PER_TASK: ${{ inputs.max_usd_per_task }}", plan)
        self.assertIn('--max-usd-per-task "$PER_TASK"', plan)
        self.assertNotIn("inputs.max_usd_per_task", WORKFLOW.split("jobs:")[1].replace(
            "PER_TASK: ${{ inputs.max_usd_per_task }}", ""))


class TaskListTests(unittest.TestCase):
    KNOWN = ["exclusion", "field-naming", "generic-types"]

    def test_a_good_list_is_kept_in_order_with_commas_or_spaces(self):
        self.assertEqual(
            measure.parse_tasks("generic-types, exclusion", self.KNOWN),
            ["generic-types", "exclusion"],
        )
        self.assertEqual(
            measure.parse_tasks("exclusion  field-naming,generic-types", self.KNOWN),
            ["exclusion", "field-naming", "generic-types"],
        )

    def test_empty_means_all(self):
        for text in ("", "   ", None, " , "):
            self.assertEqual(measure.parse_tasks(text, self.KNOWN), [])

    def test_an_unknown_id_is_refused_and_named(self):
        with self.assertRaises(measure.Refused) as caught:
            measure.parse_tasks("exclusion nope", self.KNOWN)
        self.assertIn("nope", str(caught.exception))

    def test_a_repeated_id_is_refused(self):
        with self.assertRaises(measure.Refused):
            measure.parse_tasks("exclusion,exclusion", self.KNOWN)

    def test_bad_characters_are_refused_without_echoing_them(self):
        for text in ("Exclusion", "a_b", "{env:X}", "x/../y", "$(id)", "a;b", "exclusion\u00e9"):
            with self.assertRaises(measure.Refused) as caught:
                measure.parse_tasks(text, self.KNOWN)
            self.assertNotIn(text.split()[0], str(caught.exception))

    def test_more_ids_than_the_suite_has_is_refused(self):
        with self.assertRaises(measure.Refused):
            measure.parse_tasks("a b c d", self.KNOWN)

    def test_the_suites_own_folders_give_the_known_ids(self):
        java = measure.suite_task_ids("ready-made-java")
        self.assertEqual(len(java), 8)
        self.assertIn("exclusion", java)
        self.assertEqual(len(measure.suite_task_ids("ready-made")), 5)
        for bad in ("nope", "../x", ""):
            with self.assertRaises(measure.Refused):
                measure.suite_task_ids(bad)

    def plan_args(self, scratch, *extra):
        return [
            "plan", "--models", "ergo=openrouter:amazon/ergo-1.0",
            "--skip-key-check", "--out", scratch,
            "--github-output", str(Path(scratch) / "outputs"), *extra,
        ]

    def run_plan_command(self, scratch, *extra):
        with (
            mock.patch.object(measure, "fetch_json", return_value={"data": LISTING}),
            mock.patch("builtins.print"),
            mock.patch("sys.stderr"),
        ):
            return measure.main(self.plan_args(scratch, *extra))

    def test_the_plan_keeps_the_chosen_tasks_for_the_run(self):
        with tempfile.TemporaryDirectory() as scratch:
            code = self.run_plan_command(
                scratch, "--suite", "ready-made-java", "--tasks", "exclusion generic-types"
            )
            self.assertEqual(code, 0)
            plan = json.loads((Path(scratch) / "plan.json").read_text())
            self.assertEqual(plan["tasks"], ["exclusion", "generic-types"])
            self.assertTrue(plan["partial"])
            self.assertIn(
                "tasks=exclusion,generic-types\n", (Path(scratch) / "outputs").read_text()
            )

    def test_no_tasks_is_all_and_an_unknown_id_writes_no_plan(self):
        with tempfile.TemporaryDirectory() as scratch:
            self.assertEqual(self.run_plan_command(scratch, "--suite", "ready-made"), 0)
            plan = json.loads((Path(scratch) / "plan.json").read_text())
            self.assertEqual((plan["tasks"], plan["partial"]), ([], False))
            self.assertIn("tasks=\n", (Path(scratch) / "outputs").read_text())
        with tempfile.TemporaryDirectory() as scratch:
            code = self.run_plan_command(
                scratch, "--suite", "ready-made", "--tasks", "exclusion"  # a Java task
            )
            self.assertEqual(code, 1)
            self.assertFalse((Path(scratch) / "plan.json").exists())

    def test_all_the_tasks_listed_is_not_a_partial_run(self):
        known = measure.suite_task_ids("ready-made")
        plan = measure.build_plan(
            "ergo=openrouter:amazon/ergo-1.0", "", "2", "6", LISTING, "2026-12-13",
            tasks_text=" ".join(known), known_tasks=known,
        )
        self.assertFalse(plan["partial"])

    def test_the_run_passes_the_plans_tasks_to_the_benchmark_command(self):
        seen = []

        def run_one(options, model, pair, limit, report_file):
            seen.append(options.tasks)
            report_file.write_text(json.dumps(report(1, 2, "0.1")))
            return 0, ""

        with tempfile.TemporaryDirectory() as scratch:
            plan_file = Path(scratch) / "plan.json"
            plan = measure.build_plan(
                "ergo=openrouter:amazon/ergo-1.0", "", "2", "6", LISTING, "2026-12-13",
                tasks_text="a-b c", known_tasks=["a-b", "c", "d"],
            )
            plan_file.write_text(json.dumps(plan))
            with (
                mock.patch.object(measure, "execute", run_one),
                mock.patch("builtins.print"),
            ):
                code = measure.main(
                    ["run", "--plan", str(plan_file), "--out", scratch + "/o",
                     "--suite", "ready-made-java"]
                )
            self.assertEqual(code, 0)
        self.assertEqual(seen, ["a-b,c"])

    def test_a_subset_report_names_the_tasks_and_keeps_its_sentences_true(self):
        rows = [measure.row_from_report("ergo", "p/ergo", report(2, 2, "0.5"))]
        text = measure.report_text(
            rows, None, Decimal(2), Decimal(6), Decimal("0.5"),
            "ready-made-java", ("exclusion", "field-naming"), True,
        )
        self.assertIn("Tasks run: only exclusion, field-naming.", text)
        self.assertIn("| 2/2 |", text)
        self.assertIn(measure.TOO_FEW, text)
        self.assertNotIn("too easy", text)  # two of eight finished says nothing of the tier
        full = measure.report_text(
            rows, None, Decimal(2), Decimal(6), Decimal("0.5"), "ready-made-java"
        )
        self.assertIn("too easy", full)
        self.assertNotIn("Tasks run", full)


class PairOnlyTests(unittest.TestCase):
    PAIR = "duo=ergo:claude-haiku-4-5"

    def plan(self, pair=PAIR, pairs=True, only=True):
        return measure.build_plan(
            MODELS, pair, "2", "6", LISTING, "2026-12-13", pairs, pair_only=only
        )

    def test_it_is_refused_without_a_pair(self):
        with self.assertRaises(measure.Refused) as caught:
            self.plan(pair="")
        self.assertIn("pair", str(caught.exception))

    def test_it_is_refused_when_pairs_are_not_available_before_any_request(self):
        with self.assertRaises(measure.Refused) as caught:
            self.plan(pairs=False)
        self.assertIn("no model was called", str(caught.exception))
        with tempfile.TemporaryDirectory() as scratch:
            with (
                mock.patch.object(measure, "fetch_json", return_value={"data": LISTING}),
                mock.patch("builtins.print"),
                mock.patch("sys.stderr"),
            ):
                code = measure.main(
                    ["plan", "--models", MODELS, "--pair", self.PAIR, "--pair-only", "yes",
                     "--pairs-supported", "false", "--skip-key-check", "--out", scratch]
                )
            self.assertEqual(code, 1)
            self.assertFalse((Path(scratch) / "plan.json").exists())

    def test_the_models_are_still_registered_but_only_the_pair_runs(self):
        plan = self.plan()
        self.assertTrue(plan["pair_only"])
        self.assertEqual(len(plan["models"]), 3)
        calls = []

        def run_one(options, model, pair, limit, report_file):
            calls.append((model, pair, limit))
            report_file.write_text(json.dumps(report(3, 5, "1.5")))
            return 0, ""

        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, failed = measure.run_plan(
                plan, argparse.Namespace(out=scratch), run_one, pair_ok=True
            )
        self.assertEqual(calls, [("ergo", "duo", Decimal("2.0000"))])
        self.assertEqual([r["label"] for r in rows], ["pair duo"])
        self.assertEqual((spent, failed), (Decimal("1.5"), False))

    def test_the_limits_still_apply_to_the_pair(self):
        plan = measure.build_plan(
            MODELS, self.PAIR, "1.5", "1", LISTING, "2026-12-13", True, pair_only=True
        )
        calls = []

        def run_one(options, model, pair, limit, report_file):
            calls.append(limit)
            report_file.write_text(json.dumps(report(1, 5, "0.4")))
            return 0, ""

        with tempfile.TemporaryDirectory() as scratch:
            measure.run_plan(plan, argparse.Namespace(out=scratch), run_one, pair_ok=True)
        self.assertEqual(calls, [Decimal("1.0000")])  # the run's limit is the lower one

    def test_a_pair_that_could_not_run_fails_the_run_not_a_silent_success(self):
        with tempfile.TemporaryDirectory() as scratch:
            rows, spent, failed = measure.run_plan(
                self.plan(), argparse.Namespace(out=scratch), lambda *a: (0, ""), pair_ok=False
            )
        self.assertEqual([r["status"] for r in rows], ["refused"])
        self.assertTrue(failed)
        self.assertEqual(spent, 0)

    def test_the_two_answers_say_the_members_were_not_run_and_invent_no_numbers(self):
        rows = [measure.row_from_report("pair duo", "ergo + claude-haiku-4-5", report(3, 5, "0.9"))]
        found = measure.answers(rows, ("duo", "ergo", "claude-haiku-4-5"), True)
        self.assertEqual(len(found), 2)
        for line in found:
            self.assertIn("the members were not run alone in this run", line)
            self.assertNotIn("**yes**", line)
            self.assertNotIn("**no**", line)
        text = measure.report_text(
            rows, ("duo", "ergo", "claude-haiku-4-5"), Decimal(2), Decimal(6), Decimal("0.9"),
            pair_only=True,
        )
        self.assertIn("Only the pair ran; no model was run alone", text)
        self.assertNotIn("not run: pairs not available", text)
        self.assertNotIn("| ergo |", text)  # the members are not rows, so no "not run" faults

    def test_a_pair_that_did_not_run_keeps_its_own_reason(self):
        rows = [measure.row_without_report("pair duo", "x", "refused", measure.PAIR_NOT_RUN)]
        found = measure.answers(rows, ("duo", "ergo", "claude-haiku-4-5"), True)
        self.assertIn("not run (pairs not available)", found[0])


class ReportTests(unittest.TestCase):
    def rows(
        self, pair_finished, executor_finished=2, pair_cost="0.9", advisor_cost="1.2"
    ):
        def ran(label, provider_model, rep):
            return measure.row_from_report(label, provider_model, rep)

        return [
            ran(
                "ergo",
                "amazon/ergo-1.0",
                report(executor_finished, 5, "0.5", seconds=120.5, calls=10, failed=3),
            ),
            ran("claude-haiku-4-5", "claude-haiku-4-5", report(3, 5, advisor_cost)),
            ran(
                "pair duo",
                "ergo + claude-haiku-4-5",
                report(pair_finished, 5, pair_cost),
            ),
        ]

    PAIR = ("duo", "ergo", "claude-haiku-4-5")

    def test_the_table_shows_the_columns_for_each_model(self):
        text = measure.table(self.rows(4))
        self.assertIn(
            "| Model | Provider model | Finished | Cost per finished task | Total cost "
            "| Seconds | Failed tool calls | Stopped |",
            text,
        )
        self.assertIn(
            "| ergo | amazon/ergo-1.0 | 2/5 | $0.2500 | $0.5000 | 120.5 | 30% (3 of 10) | no |",
            text,
        )

    def test_a_stopped_model_and_a_model_that_finished_nothing_say_so(self):
        rows = [
            measure.row_from_report(
                "a",
                "p/a",
                report(0, 5, "0.3", stopped="the model's tool calls fail | x"),
            ),
            measure.row_without_report(
                "b", "p/b", "skipped", "not started: the run's limit was reached"
            ),
        ]
        text = measure.table(rows)
        self.assertIn(
            "| a | p/a | 0/5 | none finished | $0.3000 | 100.0 | 10% (1 of 10) "
            "| the model's tool calls fail   x |",
            text,
        )
        self.assertIn(
            "| b | p/b | n/a | n/a | n/a | n/a | n/a | not started: the run's limit was reached |",
            text,
        )

    def test_a_free_model_costs_nothing_not_nothing_known(self):
        text = measure.table(
            [measure.row_from_report("m", "p/m:free", report(2, 5, "0"))]
        )
        self.assertIn("| m | p/m:free | 2/5 | $0.0000 | $0.0000 |", text)

    def test_the_two_yes_no_lines_are_answered_from_the_rows(self):
        lines = measure.answers(self.rows(4), self.PAIR)
        self.assertEqual(len(lines), 2)
        self.assertIn(
            "finish more tasks than its open executor alone? **yes**", lines[0]
        )
        self.assertIn(
            "cost less in total than its advisor model alone? **yes**", lines[1]
        )
        for line in lines:
            self.assertTrue(line.endswith("Five tasks are too few to judge."))
        lines = measure.answers(self.rows(2, pair_cost="1.3"), self.PAIR)
        self.assertIn("**no**", lines[0])
        self.assertIn("**no**", lines[1])

    def test_a_pair_that_did_not_run_gives_not_run_answers(self):
        rows = self.rows(4)[:2] + [
            measure.row_without_report(
                "pair duo", "ergo + claude-haiku-4-5", "refused", measure.PAIR_NOT_RUN
            )
        ]
        for line in measure.answers(rows, self.PAIR):
            self.assertIn("not run (pairs not available)", line)
            self.assertIn("too few to judge", line)

    def test_an_answer_needing_a_missing_row_or_cost_is_not_known(self):
        rows = self.rows(4)
        lines = measure.answers([rows[1], rows[2]], self.PAIR)
        self.assertIn("not known", lines[0])
        rows[1]["cost_usd"] = None
        self.assertIn("not known", measure.answers(rows, self.PAIR)[1])
        self.assertEqual(measure.answers(rows, None), [])

    def test_the_report_holds_the_table_the_pair_lines_and_the_limits(self):
        text = measure.report_text(
            self.rows(4), self.PAIR, Decimal(2), Decimal(6), Decimal("2.6")
        )
        self.assertIn(
            "Limit per model $2.0000; limit for the run $6.0000; the cost counted for the limit $2.6000",
            text,
        )
        self.assertIn("## The pair", text)
        self.assertEqual(text.count("too few to judge"), 3)

    def test_a_harder_tier_run_where_every_model_finished_everything_says_it_was_too_easy(self):
        rows = self.rows(4)
        for row in rows:
            row["status"], row["planned"], row["finished"] = "ran", 5, 5
        text = measure.report_text(
            rows, None, Decimal(2), Decimal(6), Decimal("2.6"), "ready-made-java"
        )
        self.assertIn("the tier was too easy for these models", text)
        rows[2]["finished"] = 4
        self.assertNotIn(
            "too easy",
            measure.report_text(
                rows, None, Decimal(2), Decimal(6), Decimal(1), "ready-made-java"
            ),
        )
        rows[2]["finished"] = 5
        self.assertNotIn(
            "too easy",
            measure.report_text(rows, None, Decimal(2), Decimal(6), Decimal(1)),
        )

    def test_the_run_command_writes_the_report_summary_and_one_json_per_run(self):
        plan = measure.build_plan(
            "ergo=openrouter:amazon/ergo-1.0", "", "", "", LISTING, "2026-12-13"
        )
        with (
            tempfile.TemporaryDirectory() as scratch,
            tempfile.TemporaryDirectory() as home,
        ):
            plan_file = Path(scratch) / "plan.json"
            plan_file.write_text(json.dumps(plan))

            def fake(options, model, pair, limit, report_file):
                report_file.write_text(json.dumps(report(1, 5, "0.2")))
                return 0, ""

            with (
                mock.patch.object(measure, "execute", fake),
                mock.patch("builtins.print"),
            ):
                code = measure.main(
                    [
                        "run",
                        "--plan",
                        str(plan_file),
                        "--out",
                        scratch,
                        "--developer-home",
                        home,
                    ]
                )
            self.assertEqual(code, 0)
            out = Path(scratch)
            self.assertTrue((out / "ergo.json").is_file())
            self.assertIn("| ergo |", (out / "report.md").read_text())
            self.assertEqual(
                json.loads((out / "summary.json").read_text())["spent_usd"], "0.2"
            )

    def test_the_run_command_passes_the_plans_task_cap_into_the_options(self):
        plan = measure.build_plan(
            "ergo=openrouter:amazon/ergo-1.0", "", "", "", LISTING, "2026-12-13",
            per_task_text="0.5",
        )
        seen = []
        with tempfile.TemporaryDirectory() as scratch:
            plan_file = Path(scratch) / "plan.json"
            plan_file.write_text(json.dumps(plan))

            def fake(options, model, pair, limit, report_file):
                seen.append(options.max_task_usd)
                report_file.write_text(json.dumps(report(1, 5, "0.2")))
                return 0, ""

            with mock.patch.object(measure, "execute", fake), mock.patch("builtins.print"):
                measure.main(["run", "--plan", str(plan_file), "--out", scratch,
                              "--developer-home", scratch])
        self.assertEqual(seen, ["0.5"])

    def test_the_results_must_be_outside_the_repository(self):
        self.assertEqual(
            measure.main(["run", "--plan", "x", "--out", str(ROOT / "test-results/x")]),
            1,
        )


class LiveSetupConnectionTests(unittest.TestCase):
    def options(self, **values):
        base = dict(
            connection_url="https://openrouter.ai/api/v1",
            connection_models=None,
            connection_key_file=None,
            model=None,
            pair=None,
        )
        base.update(values)
        return argparse.Namespace(**base)

    def test_a_connection_needs_https_a_key_file_and_valid_models(self):
        with tempfile.TemporaryDirectory() as scratch:
            models = Path(scratch) / "models.json"
            key = Path(scratch) / "key"
            models.write_text(
                json.dumps(
                    [
                        {
                            "name": "ergo",
                            "model": "amazon/ergo-1.0",
                            "rates": {"input": "1", "output": "2"},
                        }
                    ]
                )
            )
            self.assertEqual(
                len(
                    live_setup.read_connection_models(
                        self.options(connection_models=models, connection_key_file=key)
                    )
                ),
                1,
            )
            for bad in (
                {"connection_url": "http://openrouter.ai/api/v1"},
                {"connection_url": "https://u:p@openrouter.ai/v1"},
                {"connection_url": "https://openrouter.ai/v1?x=1"},
                {"connection_key_file": None},
            ):
                values = {
                    "connection_models": models,
                    "connection_key_file": key,
                    **bad,
                }
                with self.assertRaises(SystemExit, msg=str(bad)):
                    live_setup.read_connection_models(self.options(**values))
            for entry in (
                {"name": "Ergo", "model": "a/b", "rates": {}},
                {"name": "e", "model": "a/{env:K}", "rates": {}},
                {"name": "e", "model": "a/b", "rates": None},
            ):
                models.write_text(json.dumps([entry]))
                with self.assertRaises(SystemExit):
                    live_setup.read_connection_models(
                        self.options(connection_models=models, connection_key_file=key)
                    )
            models.write_text("[]")
            with self.assertRaises(SystemExit):
                live_setup.read_connection_models(
                    self.options(connection_models=models, connection_key_file=key)
                )

    def test_connection_options_without_a_connection_are_refused(self):
        self.assertEqual(
            live_setup.read_connection_models(self.options(connection_url=None)), []
        )
        with self.assertRaises(SystemExit):
            live_setup.read_connection_models(
                self.options(connection_url=None, connection_models="x")
            )

    def test_the_connection_then_each_model_with_its_rates_is_sent_and_a_key_never_echoed(
        self,
    ):
        sent = []

        class Admin:
            def fetch(self, path, payload=None, method=None):
                sent.append((path, payload, method))
                if path == "/api/connections":
                    return 201, {"id": "c-1"}, None
                return 200, {}, None

        with tempfile.TemporaryDirectory() as scratch:
            key = Path(scratch) / "key"
            key.write_text("sk-test-0123456789\n")
            state = {"models": [], "users": [], "pairs": [], "connection_names": []}
            options = self.options(
                connection_key_file=key, state=Path(scratch) / "state.json"
            )
            entries = [
                {
                    "name": "ergo",
                    "model": "amazon/ergo-1.0",
                    "rates": {"input": "0.8", "output": "3.2"},
                }
            ]
            live_setup.add_connection(Admin(), options, state, entries)
        self.assertEqual(sent[0][1]["kind"], "openai_compatible")
        self.assertEqual(sent[0][1]["key"], "sk-test-0123456789")
        self.assertEqual(
            sent[1][1],
            {
                "name": "ergo",
                "model": "amazon/ergo-1.0",
                "connection": "c-1",
                "approved_classes": ["Public"],
                "rates": entries[0]["rates"],
            },
        )
        self.assertEqual(state["models"], ["ergo"])
        self.assertEqual(len(state["connection_names"]), 1)

    def test_a_failed_add_does_not_print_the_key(self):
        class Admin:
            def fetch(self, path, payload=None, method=None):
                return 400, {"error": "bad key sk-test-0123456789"}, None

        with tempfile.TemporaryDirectory() as scratch:
            key = Path(scratch) / "key"
            key.write_text("sk-test-0123456789")
            state = {"models": [], "users": [], "pairs": [], "connection_names": []}
            options = self.options(
                connection_key_file=key, state=Path(scratch) / "state.json"
            )
            with self.assertRaises(SystemExit) as caught:
                live_setup.add_connection(Admin(), options, state, [])
        self.assertNotIn("sk-test-0123456789", str(caught.exception))

    def test_a_server_without_pairs_does_not_fail_the_setup(self):
        class Admin:
            def fetch(self, path, payload=None, method=None):
                return 404, None, None

        with tempfile.TemporaryDirectory() as scratch:
            status = Path(scratch) / "pair-status"
            state = {"models": [], "users": [], "pairs": [], "connection_names": []}
            options = self.options(
                pair="duo=ergo:qwen", pair_status=status, state=Path(scratch) / "s.json"
            )
            with mock.patch("sys.stderr"):
                live_setup.set_pair(Admin(), options, state)
            self.assertIn("not set", status.read_text())
            self.assertEqual(state["pairs"], ["duo"])

    def test_teardown_with_nothing_registered_is_clean_and_old_state_files_still_load(
        self,
    ):
        with tempfile.TemporaryDirectory() as scratch:
            state = Path(scratch) / "state.json"
            state.write_text('{"models": [], "users": []}')
            self.assertEqual(live_setup.load_state(state)["pairs"], [])
            self.assertTrue(live_setup.teardown(state))
            self.assertTrue(live_setup.teardown(Path(scratch) / "missing.json"))


def first_step(text):
    """The step that reads the secrets (the pinned Java set-up steps come before it)."""
    return text.split("      - name: Find the provider keys", 1)[1].split(
        "      - uses: actions/checkout", 1
    )[0]


class BenchmarkWorkflowTests(unittest.TestCase):
    def test_it_starts_only_by_hand_with_the_four_inputs(self):
        trigger = WORKFLOW.split("jobs:")[0]
        code = "\n".join(
            ln for ln in trigger.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertIn("workflow_dispatch:", code)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, code)
        for name in ("models:", "pair:", "max_usd_per_model:", "max_total_usd:"):
            self.assertIn("      " + name, code)
        self.assertIn("permissions:\n  contents: read", code)
        self.assertIn("timeout-minutes: 150", WORKFLOW)
        self.assertIn(
            "concurrency:\n  group: benchmark-${{ inputs.lane }}\n  cancel-in-progress: false",
            WORKFLOW,
        )
        lane = WORKFLOW.split("      lane:\n")[1].split("      max_usd_per_model:")[0]
        self.assertIn("type: choice", lane)
        self.assertIn("default: main", lane)
        for option in ("main", "b", "c"):
            self.assertIn("          - " + option + "\n", lane)
        self.assertIn("OPENROUTER_BASE_URL: https://openrouter.ai/api/v1", WORKFLOW)

    def test_the_tasks_and_pair_only_inputs_are_checked_in_the_plan_step_and_reach_it_by_env(self):
        code = WORKFLOW.split("jobs:")[0]
        tasks = code.split("      tasks:\n")[1].split("      pair_only:")[0]
        self.assertRegex(tasks, r'default: ""\n        type: string')
        pair_only = code.split("      pair_only:\n")[1].split("      lane:")[0]
        self.assertIn("type: choice", pair_only)
        self.assertRegex(pair_only, r'default: "no"')
        self.assertRegex(pair_only, r'- "no"\n          - "yes"')
        plan = WORKFLOW.split("- name: Check the inputs and read the rates")[1].split("- name:")[0]
        for env in ("REQUESTED_TASKS: ${{ inputs.tasks }}", "PAIR_ONLY: ${{ inputs.pair_only }}",
                    "SUITE: ${{ inputs.suite }}"):
            self.assertIn(env, plan)
        self.assertIn('--suite "$SUITE" --tasks "$REQUESTED_TASKS" --pair-only "$PAIR_ONLY"', plan)
        run = WORKFLOW.split("- name: Run the models")[1].split("- name: Show")[0]
        self.assertIn("TASKS: ${{ steps.plan.outputs.tasks }}", run)
        self.assertIn("-e SUITE -e TASKS", run)
        self.assertIn('task_args="--tasks $TASKS"', run)
        self.assertIn("$junit_args $task_args", run)

    def test_the_limits_default_to_two_and_six(self):
        self.assertRegex(
            WORKFLOW,
            r'max_usd_per_model:[^\n]*\n(?:        [^\n]*\n)*?        default: "2"',
        )
        self.assertRegex(
            WORKFLOW,
            r'max_total_usd:[^\n]*\n(?:        [^\n]*\n)*?        default: "6"',
        )

    def test_each_secret_is_mapped_once_in_the_first_step_masked_and_filed(self):
        for name in ("LIVE_OPENAI_COMPATIBLE_API_KEY", "LIVE_ANTHROPIC_API_KEY"):
            self.assertEqual(WORKFLOW.count("secrets." + name), 1)
            self.assertIn("secrets." + name, first_step(WORKFLOW))
        first = first_step(WORKFLOW)
        self.assertEqual(first.count("::add-mask::"), 2)
        self.assertEqual(first.count("chmod 600"), 2)
        self.assertEqual(WORKFLOW.count("${{ secrets."), 2)

    def test_the_java_tier_sets_up_a_pinned_jdk_and_a_checked_jar_before_any_secret(self):
        before = WORKFLOW.split("      - name: Find the provider keys")[0]
        steps = before.split("    steps:\n")[1].split("# The only step")[0]
        self.assertRegex(
            steps, r"uses: actions/setup-java@[0-9a-f]{40} # v\d+(\.\d+)*\n"
        )
        self.assertIn("inputs.suite == 'ready-made-java'", steps)
        self.assertIn("sha256sum --check --strict", steps)
        self.assertIn("--proto '=https'", steps)
        self.assertNotIn("secrets.", steps)
        self.assertNotRegex(steps, r"LIVE_[A-Z_]*KEY")
        self.assertIn(f"JUNIT_JAR_SHA256: {benchmark_run.JUNIT_JAR_SHA256}", WORKFLOW)
        self.assertEqual(
            sorted(
                re.findall(
                    r"^\s+- (ready-made(?:-java)?)$", WORKFLOW.split("        options:\n")[1], re.M
                )
            ),
            ["ready-made", "ready-made-java"],
        )
        run_step = WORKFLOW.split("- name: Run the models")[1].split("- name: Show")[0]
        self.assertIn("--suite ready-made-java --junit-jar /root/junit-console.jar --timeout 900 --score-timeout 600", run_step)
        self.assertIn("junit-console.jar:/root/junit-console.jar:ro", run_step)

    def test_no_key_value_is_in_a_command_line_or_a_later_environment(self):
        later = WORKFLOW.split("      - uses: actions/checkout", 1)[1]
        self.assertNotIn("${{ secrets.", later)
        self.assertNotRegex(later, r"LIVE_[A-Z_]*KEY")
        self.assertNotRegex(later, r"(?i)bearer \$")
        self.assertNotIn("curl", later.split("Download and check")[0])

    def test_the_task_run_gets_no_key_and_the_upload_holds_no_key_file(self):
        run_step = WORKFLOW.split("- name: Run the models")[1].split("- name: Record")[
            0
        ]
        for text in ("KEY", "HEADER", "secrets.", "docker.sock"):
            self.assertNotIn(text, run_step)
        self.assertIn("--sandbox-users", run_step)
        self.assertIn("/root/src:ro", run_step)
        self.assertIn("chmod 0700 /root", run_step)
        upload = WORKFLOW.split("          path: ${{ runner.temp }}/benchmark-upload")[1].split("retention-days")[0]
        self.assertIn("collect.py", WORKFLOW)
        for text in (".key", ".header", "state.json"):
            self.assertNotIn(text, upload)
        self.assertIn("retention-days: 30", WORKFLOW)

    def test_the_key_files_go_before_the_tasks_and_the_header_stays_for_the_usage_only(
        self,
    ):
        setup = WORKFLOW.split("- name: Add the models and sign a developer in")[
            1
        ].split("- name:")[0]
        self.assertIn(
            'rm -f "$OPENROUTER_KEY_FILE" "$ANTHROPIC_KEY_FILE" "$OPENROUTER_HEADER_FILE"',
            setup,
        )
        self.assertLess(
            WORKFLOW.index("Record the OpenRouter key's usage before"),
            WORKFLOW.index("Start the Docker preview"),
        )
        self.assertNotIn("usage after", WORKFLOW)
        self.assertIn("timeout-minutes: 150", WORKFLOW)
        self.assertIn(
            'rm -f "$RUNNER_TEMP/openrouter.key" "$RUNNER_TEMP/openrouter.header"',
            WORKFLOW,
        )

    def test_the_connection_pair_and_models_are_always_removed_before_the_preview_stops(
        self,
    ):
        step = WORKFLOW.split(
            "- name: Remove the pair, models, developer and connection"
        )[1].split("- name:")[0]
        self.assertIn("always()", step)
        self.assertIn("--teardown", step)
        self.assertLess(
            WORKFLOW.index("Remove the pair, models"),
            WORKFLOW.index("Stop the disposable"),
        )

    def test_the_pair_runs_only_if_the_command_lists_pair(self):
        step = WORKFLOW.split("- name: Check the inputs and read the rates")[1].split(
            "- name:"
        )[0]
        self.assertIn("benchmark run --help", step)
        self.assertIn("grep -q -e '--pair'", step)
        # The plan's output is piped to the summary: a refusal must still fail the step.
        self.assertIn("set -euo pipefail", step)
        self.assertIn("--pairs-supported", step)

    def test_the_preview_must_say_it_is_in_real_provider_mode(self):
        start = WORKFLOW.split("- name: Start the Docker preview")[1].split("- name:")[
            0
        ]
        self.assertIn("grep -qi 'real provider'", start)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", start)

    def test_inputs_reach_scripts_through_the_environment_not_the_script_text(self):
        for script in re.findall(r"run: \|\n((?:          .*\n|\n)+)", WORKFLOW):
            self.assertNotIn("${{ inputs.", script)


class UsageAfterJobTests(unittest.TestCase):
    def test_a_second_job_reads_the_keys_usage_after_the_run(self):
        self.assertIn("needs: benchmark", USAGE_AFTER)
        self.assertIn("always()", USAGE_AFTER.split("runs-on:")[0])
        self.assertIn("permissions:\n      contents: read", USAGE_AFTER)
        self.assertIn(
            "usage_before: ${{ steps.usage_before.outputs.numbers }}", FULL_WORKFLOW
        )
        self.assertIn(
            "USAGE_BEFORE: ${{ needs.benchmark.outputs.usage_before }}", USAGE_AFTER
        )
        self.assertIn("--after", USAGE_AFTER)
        self.assertIn('>> "$GITHUB_STEP_SUMMARY"', USAGE_AFTER)

    def test_its_first_step_is_the_only_one_that_sees_the_secret_and_the_file_is_removed(
        self,
    ):
        self.assertEqual(USAGE_AFTER.count("${{ secrets."), 1)
        self.assertEqual(
            FULL_WORKFLOW.count("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY"), 2
        )
        first = USAGE_AFTER.split("      - uses: actions/checkout")[0]
        self.assertIn("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY", first)
        self.assertIn("::add-mask::", first)
        self.assertIn("chmod 600", first)
        self.assertNotIn("curl", USAGE_AFTER)
        self.assertGreaterEqual(USAGE_AFTER.count("rm -f"), 2)
        self.assertEqual(FULL_WORKFLOW.count("permissions:"), 2)

    def test_only_the_usage_and_limit_numbers_are_passed_on(self):
        self.assertIn("jq -c '{usage, limit}'", WORKFLOW)


class BacktestWorkflowTests(unittest.TestCase):
    def test_it_takes_a_provider_and_a_provider_model_and_keeps_the_limit_rule(self):
        for name in ("provider:", "provider_model:", "max_total_usd:", "cases:"):
            self.assertIn("      " + name, BACKTEST)
        self.assertRegex(
            BACKTEST, r"provider:\n(?:        .*\n)*?        default: anthropic"
        )
        self.assertIn("- openrouter", BACKTEST)
        # The case job, and the two jobs that read the key's usage before and after.
        self.assertEqual(BACKTEST.count("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY"), 3)
        self.assertEqual(BACKTEST.count("secrets.LIVE_ANTHROPIC_API_KEY"), 1)
        self.assertEqual(BACKTEST.count("secrets."), 4)

    def test_the_keys_are_read_in_each_jobs_first_step_only(self):
        job = BACKTEST.split("\n  backtest:\n")[1].split("\n  key-after:\n")[0]
        first = job.split("      - uses: actions/checkout", 1)[0]
        self.assertIn("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY", first)
        self.assertIn("::add-mask::", first)
        self.assertIn("chmod 600", first)
        self.assertNotIn("secrets.", job.split("      - uses: actions/checkout", 1)[1])

    def job(self, name):
        text = BACKTEST.split(f"\n  {name}:\n")[1]
        return re.split(r"\n  [a-z-]+:\n", text)[0]

    def test_the_keys_usage_is_read_before_any_paid_job_and_after_all_of_them(self):
        before, after, run = self.job("key-before"), self.job("key-after"), self.job("backtest")
        self.assertIn("inputs.provider == 'openrouter'", before.split("runs-on:")[0])
        self.assertIn("needs: [plan, key-before]", run)
        self.assertIn("needs.key-before.result != 'failure'", run)
        self.assertIn("needs: [plan, key-before, backtest]", after)
        self.assertIn("always()", after.split("runs-on:")[0])
        self.assertIn("needs.key-before.outputs.numbers != ''", after.split("runs-on:")[0])
        # The build and both case jobs are in the one job that every reading brackets.
        self.assertLess(BACKTEST.index("\n  key-before:\n"), BACKTEST.index("\n  backtest:\n"))
        self.assertLess(BACKTEST.index("\n  backtest:\n"), BACKTEST.index("\n  key-after:\n"))

    def test_the_reading_jobs_see_the_secret_only_in_their_first_step(self):
        for name in ("key-before", "key-after"):
            job = self.job(name)
            self.assertEqual(job.count("${{ secrets."), 1)
            self.assertIn("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY", job)
            self.assertNotIn("LIVE_ANTHROPIC", job)
            steps = job.split("    steps:\n")[1]
            first = steps.split("      - uses: actions/checkout", 1)[0]
            self.assertIn("secrets.LIVE_OPENAI_COMPATIBLE_API_KEY", first)
            self.assertIn("::add-mask::", first)
            self.assertIn("umask 077", first)
            self.assertIn("chmod 600", first)
            self.assertIn("exit 0", first)  # a missing secret skips, never fails
            self.assertNotIn("secrets.", steps.split("      - uses: actions/checkout", 1)[1])
            # Only the pinned checkout may come before the first step that reads the key.
            self.assertNotIn("uses:", first)
            self.assertNotIn("curl", job)
            self.assertNotRegex(job, r"(?i)bearer \$")
            self.assertIn("if: always()", job.split("Remove the key file")[1].split("run:")[0])
            self.assertRegex(job, r"rm -f \"\$OPENROUTER_HEADER_FILE\"|rm -f \"\$RUNNER_TEMP/openrouter.header\"")

    def test_the_numbers_are_kept_apart_from_the_keys_of_earlier_runs(self):
        after = self.job("key-after")
        self.assertIn("name: key-usage-${{ github.run_id }}", after)
        self.assertNotIn("name: backtest-key", after)
        self.assertIn("key-usage.json", after)
        self.assertIn("jq -c '{usage, limit}'", after)
        self.assertIn(">> \"$GITHUB_STEP_SUMMARY\"", after)
        for name in ("key-before", "key-after"):
            self.assertNotIn("${{ inputs.", self.job(name).split("    steps:\n")[1])

    def test_a_connection_model_is_set_up_with_a_key_file_path_never_a_value(self):
        step = BACKTEST.split("- name: Add the model and sign a developer in")[1].split(
            "- name:"
        )[0]
        self.assertIn('--connection-key-file "$RUNNER_TEMP/openrouter.key"', step)
        self.assertIn("--connection-url", step)
        self.assertIn(
            'rm -f "$RUNNER_TEMP/anthropic.key" "$RUNNER_TEMP/openrouter.key"', step
        )
        self.assertNotIn("LIVE_", step)

    def test_every_price_list_use_follows_the_models_own_rates(self):
        # Every use takes the job's own file: the plan's argument, the kept-run check,
        # the build, the case container's mounted copy and the report.
        self.assertEqual(BACKTEST.count("--price-list"), 5)
        self.assertEqual(BACKTEST.count('--price-list "$PRICE_LIST_FILE"'), 2)
        fetch = BACKTEST.split("- name: Fetch the kept run")[1].split("- name:")[0]
        self.assertIn('--price-list "$PRICE_LIST_FILE"', fetch)
        self.assertEqual(
            BACKTEST.count("list-prices.json"), 2
        )  # only the shipped fallback
        self.assertIn('--price-list "$PRICE_LIST_FILE"', BACKTEST)
        self.assertIn("--price-list /root/price-list.json", BACKTEST)


# ADR 035 section 9: the key's own spend change beside Keeplane's provider-charge total.
def test_bm_m_the_charge_total_sums_reports_and_counts_those_without(tmp_path):
    from tests.real_tasks import measure

    def write(name, floor, charged, counted):
        (tmp_path / name).write_text(json.dumps({
            "format": 1, "suite": {"id": "s"},
            "totals": {"provider_charge_floor_usd": floor, "provider_charge_requests": charged,
                       "counted_requests": counted}}))

    write("ergo.json", "0.40", 5, 5)
    write("glm.json", "0.10", 3, 3)
    write("claude.json", None, 0, 4)
    (tmp_path / "plan.json").write_text("{}")
    found = measure.charge_total(tmp_path)
    assert found == {"provider_charge_usd": "0.50", "reports": 3, "without": 1,
                     "charged": 8, "requests": 8, "complete": True}
    write("glm.json", "0.10", 2, 3)
    assert measure.charge_total(tmp_path)["complete"] is False
    assert measure.charge_total(tmp_path / "none")["provider_charge_usd"] is None


def test_bm_m_the_key_spend_is_shown_beside_the_total_with_the_flag():
    from tests.real_tasks import measure

    charge = {"provider_charge_usd": "0.50", "reports": 3, "without": 1,
              "charged": 8, "requests": 8, "complete": True}
    agree = "\n".join(measure.charge_lines(0.52, charge))
    assert "$0.5000" in agree and "Flag" not in agree and "8 of 8 requests charged" in agree
    differ = "\n".join(measure.charge_lines(2.02, charge))
    assert "Flag: the key's spend change $2.0200 and Keeplane's total $0.5000" in differ
    floor = "\n".join(measure.charge_lines(2.02, {**charge, "complete": False, "charged": 6}))
    assert "Flag" not in floor and "6 of 8 requests charged" in floor and "$0.5000+" in floor
    assert "nothing is compared" in "\n".join(measure.charge_lines(1, None))
    text = measure.usage_lines({"usage": 1.0, "limit": 100}, {"usage": 3.02, "limit": 100}, charge)
    assert "Flag:" in text
