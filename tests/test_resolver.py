#!/usr/bin/env python3
"""Fixture tests for shared/scripts/resolve-models.py.

Every case runs the resolver as the maintainer does, through its command line,
inside a temporary copy of the kit's layout, so no case can touch the
repository's own `models.json`. The live path is exercised against a local HTTP
server and a stand-in `opencode` on the PATH; no case reaches the network.
"""
from __future__ import annotations

import copy
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "shared" / "scripts" / "resolve-models.py"
COMMITTED_REQUIREMENTS = ROOT / "shared" / "roles" / "requirements.json"
COMMITTED_AGENTS = ROOT / "shared" / "roles" / "agents.json"
COMMITTED_MODELS = ROOT / "shared" / "roles" / "models.json"

REQUIREMENTS = {
    "common": {
        "tools": True,
        "min_context": 200000,
        "excluded_variants": [":batch", ":free"],
        "required_scores": ["intelligence"],
    },
    "runtimes": {
        "claude": {
            "ceilings": {"low": 10, "medium": 20, "high": None},
            "roles": {
                "execute": {"rule": "satisfice", "index": "coding_agent", "floor": 73},
                "verify": {"rule": "maximise", "index": "intelligence"},
            },
        },
        "opencode": {
            "ceilings": {"low": 5, "medium": 20, "high": None},
            "roles": {
                "execute": {"rule": "satisfice", "index": "coding_agent", "floor": 73},
                "plan": {"rule": "maximise", "index": "intelligence", "ceilings": {"medium": 6}},
                "verify": {"rule": "maximise", "index": "intelligence"},
            },
        },
    },
}

AGENTS = {
    "claude--execute": {"runtime": "claude", "name": "execute", "role": "execute",
                        "src": "claude/agents/{budget}/execute.md", "blocks": []},
    "claude--verify": {"runtime": "claude", "name": "verify", "role": "verify",
                       "src": "claude/agents/{budget}/verify.md", "blocks": []},
    "opencode--execute": {"runtime": "opencode", "name": "execute", "role": "execute",
                          "src": "opencode/agents/{budget}/execute.md", "blocks": []},
    "opencode--plan": {"runtime": "opencode", "name": "plan", "role": "plan",
                       "src": "opencode/agents/{budget}/plan.md", "blocks": []},
    "opencode--verify": {"runtime": "opencode", "name": "verify", "role": "verify",
                         "src": "opencode/agents/{budget}/verify.md", "blocks": []},
}
BUDGETS = ("low", "medium", "high")

# (catalogue id, $ per million output tokens, intelligence, coding_agent)
#
# What the rules make of this world:
#   claude   low $10   verify mid-2 (40)       execute mid-2 (71, below the floor)
#   claude   med $20   verify big-3.1 (55)     execute mid-2 (71, below the floor)
#   claude   high      verify big-3.1 (55)     execute huge-4 (78, $25)
#   opencode low $5    verify pricier-coder    plan pricier-coder   execute cheap-coder
#   opencode med $20   verify big-3.1          plan agent-max       execute cheap-coder
#   opencode high      verify big-3.1          plan big-3.1       execute cheap-coder
BASE = [
    ("anthropic/claude-small-1", 4, 30, 60),
    ("anthropic/claude-mid-2", 10, 40, 71),
    ("anthropic/claude-big-3.1", 20, 55, None),
    ("anthropic/claude-huge-4", 25, 50, 78),
    ("vendor/cheap-coder", 2, 35, 74),
    ("vendor/pricier-coder", 4, 45, 80),
    ("vendor/agent-max", 6, 49, None),
]


def per_token(dollars_per_million: float) -> str:
    return format(Decimal(str(dollars_per_million)) / Decimal(10) ** 6, "f")


def entry(model: str, price: float, intelligence=99, coding_agent=99, *,
          context: int = 200000, tools: bool = True) -> dict:
    params = ["max_tokens", "temperature"] + (["tools", "tool_choice"] if tools else [])
    return {
        "id": model,
        "context_length": context,
        "pricing": {"prompt": per_token(price / 5), "completion": per_token(price)},
        "supported_parameters": params,
        "benchmarks": {"artificial_analysis": {
            "intelligence_index": intelligence,
            "coding_agent_index": coding_agent,
        }},
    }


def world(rows=BASE) -> list:
    return [entry(*row) for row in rows]

class Kit:
    """A temporary copy of the kit's layout, holding only what the resolver reads."""

    def __init__(self, base: Path, requirements: dict = REQUIREMENTS, agents: dict = AGENTS,
                 models: dict | None = None) -> None:
        """`models` gives an agent's current model, one for every budget or a
        dict per budget; an agent it does not name runs `old-model`."""
        self.root = base / "kit"
        (self.root / "shared" / "scripts").mkdir(parents=True)
        (self.root / "shared" / "roles").mkdir(parents=True)
        shutil.copy(RESOLVER, self.root / "shared" / "scripts" / "resolve-models.py")
        self.write_json("shared/roles/requirements.json", requirements)
        self.write_json("shared/roles/agents.json", agents)
        for agent in agents.values():
            model = (models or {}).get(f"{agent['runtime']}--{agent['name']}", "old-model")
            for budget in BUDGETS:
                current = model[budget] if isinstance(model, dict) else model
                path = self.root / agent["src"].format(budget=budget)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"---\ndescription: test\nmodel: {current}\n---\n\nbody\n",
                                encoding="utf-8")
        self.models = self.root / "shared" / "roles" / "models.json"

    def write_json(self, rel: str, data) -> None:
        (self.root / rel).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def run(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        base_env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
        return subprocess.run(
            [sys.executable, str(self.root / "shared" / "scripts" / "resolve-models.py"), *args],
            capture_output=True, text=True, env=base_env | (env or {}), timeout=120)

    def selection(self) -> dict:
        return json.loads(self.models.read_text(encoding="utf-8"))


def write_fixture(where: Path, catalogue: list, *,
                  reachable: list[str] | None = None, read_at: str | None = None) -> Path:
    where.mkdir(parents=True, exist_ok=True)
    (where / "models.json").write_text(json.dumps({"data": catalogue}), encoding="utf-8")
    if reachable is not None:
        (where / "opencode-models.txt").write_text("\n".join(reachable) + "\n", encoding="utf-8")
    if read_at is not None:
        (where / "read-at.txt").write_text(read_at + "\n", encoding="utf-8")
    return where


def picks(selection: dict, runtime: str, role: str) -> dict:
    """Each budget's chosen catalogue id for one role."""
    return {budget: outcome["roles"][role]["catalogue_id"]
            for budget, outcome in selection["runtimes"][runtime].items()}


class ResolverCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def resolve(self, rows=BASE, *, extra_catalogue=(), reachable=None,
                requirements=REQUIREMENTS) -> tuple[subprocess.CompletedProcess, dict | None]:
        catalogue = world(rows)
        catalogue += list(extra_catalogue)
        kit = Kit(self.base / f"k{len(list(self.base.iterdir()))}", requirements=requirements)
        fixture = write_fixture(kit.root.parent / "fixture", catalogue, reachable=reachable)
        run = kit.run("--fixture", str(fixture), "--apply")
        return run, (kit.selection() if kit.models.exists() else None)


class Rules(ResolverCase):
    def test_maximise_takes_the_best_score_at_or_under_the_ceiling(self) -> None:
        run, sel = self.resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        # $4 at a $5 ceiling, then the $20 model at exactly the $20 ceiling.
        self.assertEqual(picks(sel, "opencode", "verify"), {
            "low": "vendor/pricier-coder", "medium": "anthropic/claude-big-3.1",
            "high": "anthropic/claude-big-3.1"})
        self.assertEqual(picks(sel, "opencode", "plan"), {
            "low": "vendor/pricier-coder", "medium": "vendor/agent-max", "high": "anthropic/claude-big-3.1"})
        medium = sel["runtimes"]["opencode"]["medium"]
        self.assertEqual(medium["roles"]["plan"]["ceiling"], 6)
        self.assertNotIn("ceiling", medium["roles"]["verify"])
        self.assertIn("role ceiling $6", run.stdout)
        # $10 at exactly the $10 ceiling.
        self.assertEqual(picks(sel, "claude", "verify")["low"], "anthropic/claude-mid-2")

    def test_explicit_role_ceiling_respects_a_lower_runtime_ceiling(self) -> None:
        req = copy.deepcopy(REQUIREMENTS)
        req["runtimes"]["opencode"]["ceilings"]["medium"] = 5
        run, sel = self.resolve(requirements=req)
        self.assertEqual(run.returncode, 0, run.stderr)
        medium = sel["runtimes"]["opencode"]["medium"]
        plan = medium["roles"]["plan"]
        self.assertEqual(plan["catalogue_id"], "vendor/pricier-coder")
        self.assertEqual(plan["ceiling"], 6)
        self.assertEqual(plan["effective_ceiling"], 5)
        self.assertIn("role ceiling $6, effective ceiling $5", run.stdout)

    def test_satisfice_takes_the_cheapest_model_that_clears_the_floor(self) -> None:
        run, sel = self.resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        # cheap-coder (74, $2) clears 73; pricier-coder scores 80 and costs more.
        self.assertEqual(set(picks(sel, "opencode", "execute").values()), {"vendor/cheap-coder"})
        for outcome in sel["runtimes"]["opencode"].values():
            self.assertFalse(outcome["roles"]["execute"]["below_floor"])

    def test_a_score_equal_to_the_floor_clears_it(self) -> None:
        run, sel = self.resolve(BASE + [("vendor/exactly-floor", 1, 30, 73)])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(set(picks(sel, "opencode", "execute").values()), {"vendor/exactly-floor"})

    def test_below_the_floor_takes_the_best_score_and_says_so(self) -> None:
        run, sel = self.resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        claude = sel["runtimes"]["claude"]
        for budget in ("low", "medium"):
            execute = claude[budget]["roles"]["execute"]
            # mid-2 (71) rather than the cheaper small-1 (60): nothing clears 73.
            self.assertEqual(execute["catalogue_id"], "anthropic/claude-mid-2")
            self.assertTrue(execute["below_floor"])
        self.assertEqual(claude["high"]["roles"]["execute"]["catalogue_id"], "anthropic/claude-huge-4")
        self.assertFalse(claude["high"]["roles"]["execute"]["below_floor"])
        self.assertIn("below the floor of 73", run.stdout)

    def test_an_empty_role_raises_the_runtime_ceiling_without_raising_the_role_cap(self) -> None:
        rows = [
            ("vendor/fair-4", 4, 35, None),
            ("vendor/wise-6", 6, 52, None),
            ("anthropic/claude-mid-2", 25, 60, 74),
        ]
        run, sel = self.resolve(rows)
        self.assertEqual(run.returncode, 0, run.stderr)
        opencode = sel["runtimes"]["opencode"]
        for budget in ("low", "medium"):
            outcome = opencode[budget]
            self.assertEqual(outcome["raised_to"], 25)
            self.assertEqual(outcome["roles"]["verify"]["catalogue_id"], "anthropic/claude-mid-2")
            self.assertEqual(outcome["roles"]["execute"]["catalogue_id"], "anthropic/claude-mid-2")
        self.assertEqual(opencode["low"]["roles"]["plan"]["catalogue_id"], "anthropic/claude-mid-2")
        self.assertEqual(opencode["medium"]["roles"]["plan"]["catalogue_id"], "vendor/wise-6")
        self.assertIsNone(opencode["high"]["raised_to"])
        self.assertIn("opencode / low: ceiling $5, raised to $25", run.stdout)

class TieBreaks(ResolverCase):
    def test_maximise_tie_goes_to_the_cheaper_model(self) -> None:
        # Same intelligence; the cheaper one sorts last by name, so only the
        # price can choose it.
        extra = [("vendor/a-dear-genius", 3, 60, None), ("vendor/z-cheap-genius", 2, 60, None)]
        run, sel = self.resolve(BASE + extra)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(picks(sel, "opencode", "verify")["low"], "vendor/z-cheap-genius")

    def test_satisfice_tie_goes_to_the_higher_score(self) -> None:
        extra = [("vendor/a-coder-74", 1, 30, 74), ("vendor/z-coder-77", 1, 30, 77)]
        run, sel = self.resolve(BASE + extra)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(set(picks(sel, "opencode", "execute").values()), {"vendor/z-coder-77"})


class Exclusions(ResolverCase):
    """Each excluded model would win its role if it were a candidate."""

    def assert_never_chosen(self, catalogue: dict) -> None:
        run, sel = self.resolve(extra_catalogue=[catalogue])
        self.assertEqual(run.returncode, 0, run.stderr)
        chosen = {role["catalogue_id"] for rt in sel["runtimes"].values()
                  for outcome in rt.values() for role in outcome["roles"].values()}
        self.assertNotIn(catalogue["id"], chosen)

    def test_a_model_without_tools(self) -> None:
        self.assert_never_chosen(entry("vendor/genius", 1, tools=False))

    def test_a_model_with_short_context(self) -> None:
        self.assert_never_chosen(entry("vendor/genius", 1, context=199999))

    def test_exactly_the_minimum_context_is_enough(self) -> None:
        run, sel = self.resolve(extra_catalogue=[entry("vendor/genius", 1, context=200000)])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(picks(sel, "opencode", "verify")["low"], "vendor/genius")

    def test_batch_and_free_variants(self) -> None:
        for variant in ("vendor/genius:free", "vendor/genius:batch"):
            with self.subTest(variant=variant):
                self.assert_never_chosen(entry(variant, 1))

    def test_a_model_without_a_score_on_the_role_index(self) -> None:
        run, sel = self.resolve(extra_catalogue=[entry("vendor/no-coding", 0.5, 99, None)])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("vendor/no-coding", picks(sel, "opencode", "execute").values())
        self.assertEqual(picks(sel, "opencode", "verify")["low"], "vendor/no-coding")

    def test_a_model_without_an_intelligence_score(self) -> None:
        self.assert_never_chosen(entry("vendor/no-intelligence", 0.5, None, 99))

    def test_a_route_without_a_fixed_price(self) -> None:
        priceless = entry("vendor/genius", 1)
        priceless["pricing"]["completion"] = "-1"
        self.assert_never_chosen(priceless)

    def test_a_model_without_artificial_analysis_scores(self) -> None:
        unscored = entry("vendor/genius", 1)
        del unscored["benchmarks"]["artificial_analysis"]
        self.assert_never_chosen(unscored)

class Degrades(ResolverCase):
    """An unreadable source, or a role no model can fill, changes nothing."""

    SENTINEL = '{"kept": "byte for byte"}\n'

    def kit(self) -> Kit:
        kit = Kit(self.base / "kit-home")
        kit.models.write_text(self.SENTINEL, encoding="utf-8")
        return kit

    def assert_refused(self, run: subprocess.CompletedProcess, kit: Kit, says: str) -> None:
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn(says, run.stderr)
        self.assertIn("shared/roles/models.json is unchanged", run.stderr)
        self.assertEqual(kit.models.read_text(encoding="utf-8"), self.SENTINEL)

    def test_a_missing_or_broken_payload(self) -> None:
        kit = self.kit()
        fixture = write_fixture(self.base / "fx", world())
        (fixture / "models.json").unlink()
        self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit, "models.json")
        (fixture / "models.json").write_text("<html>502</html>", encoding="utf-8")
        self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit, "not JSON")
        for body in ('{"error": "unauthorized"}', '{"data": []}'):
            (fixture / "models.json").write_text(body, encoding="utf-8")
            self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit,
                                "its `data` list is missing or empty")

    def test_an_endpoint_that_errors(self) -> None:
        kit = self.kit()
        with Server({"/api/v1/models": (500, {"error": "boom"})}) as server:
            run = kit.run("--apply", env={"MRCALL_AI_KIT_OPENROUTER_API": server.api,
                                          "PATH": str(self.base)})
        self.assert_refused(run, kit, "HTTP 500")

    def test_opencode_models_that_fails(self) -> None:
        kit = self.kit()
        bin_dir = fake_opencode(self.base / "bin", exit_code=3)
        with Server({"/api/v1/models": (200, {"data": world()})}) as server:
            run = kit.run("--apply", env={"MRCALL_AI_KIT_OPENROUTER_API": server.api,
                                          "PATH": str(bin_dir)})
        self.assert_refused(run, kit, "`opencode models` exited 3")

    def test_a_partial_payload(self) -> None:
        kit = self.kit()
        catalogue = world()
        cases = [
            ({"data": catalogue, "links": {"next": "/api/v1/models?page=2"}}, "came in pages"),
            ({"data": catalogue, "total_count": len(catalogue) + 1},
             f"says it holds {len(catalogue) + 1} entries"),
        ]
        for catalogue_doc, says in cases:
            with self.subTest(says=says):
                fixture = self.base / "fx"
                fixture.mkdir(exist_ok=True)
                (fixture / "models.json").write_text(json.dumps(catalogue_doc), encoding="utf-8")
                self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit, says)

    def test_a_malformed_id_does_not_replace_the_selection(self) -> None:
        kit = self.kit()
        for invalid in ("anthropic/#invalid", "anthropic/true", "anthropic/null",
                        "anthropic/123", "vendor/bad/name", "vendor/bad:",
                        "~~vendor/model", "~vendor/#invalid"):
            with self.subTest(model=invalid):
                fixture = write_fixture(self.base / "fx", world() + [entry(invalid, 2)])
                self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit,
                                    "invalid")

    def test_a_role_with_no_candidate_at_any_price(self) -> None:
        kit = self.kit()
        rows = [(m, p, i, None) for m, p, i, _ in BASE]
        fixture = write_fixture(self.base / "fx", world(rows))
        self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit,
                            "claude: no candidate at any price for execute")

    def test_no_candidate_under_explicit_role_ceiling(self) -> None:
        kit = self.kit()
        rows = [(m, p, i, c) for m, p, i, c in BASE if p > 6]
        fixture = write_fixture(self.base / "fx", world(rows))
        self.assert_refused(kit.run("--fixture", str(fixture), "--apply"), kit,
                            "opencode.medium.plan: no candidate under role ceiling $6")

    def test_invalid_role_ceilings_are_config_errors(self) -> None:
        for ceilings in ({"unknown": 6}, {"medium": -1}, {"medium": True}, {"medium": None}):
            with self.subTest(ceilings=ceilings):
                req = copy.deepcopy(REQUIREMENTS)
                req["runtimes"]["opencode"]["roles"]["plan"]["ceilings"] = ceilings
                kit = Kit(self.base / f"k{len(list(self.base.iterdir()))}", requirements=req)
                kit.models.write_text(self.SENTINEL, encoding="utf-8")
                run = kit.run("--apply")
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("opencode.plan", run.stderr)
                self.assertEqual(kit.models.read_text(encoding="utf-8"), self.SENTINEL)

class Ids(ResolverCase):
    def test_each_runtime_gets_its_own_id(self) -> None:
        run, sel = self.resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        claude = sel["runtimes"]["claude"]["medium"]["roles"]["verify"]
        self.assertEqual(claude["catalogue_id"], "anthropic/claude-big-3.1")
        self.assertEqual(claude["model"], "claude-big-3-1")
        opencode = sel["runtimes"]["opencode"]["medium"]["roles"]["verify"]
        self.assertEqual(opencode["model"], "openrouter/anthropic/claude-big-3.1")

    def test_openrouter_variant_syntax_remains_eligible(self) -> None:
        variant = "vendor/model-2.1:thinking"
        run, sel = self.resolve(BASE + [(variant, 2, 99, 99)],
                                reachable=[f"openrouter/{row[0]}" for row in BASE]
                                + [f"openrouter/{variant}"])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(picks(sel, "opencode", "verify")["medium"], variant)

    def test_claude_code_is_offered_only_claude_models(self) -> None:
        run, sel = self.resolve(BASE + [("vendor/genius", 1, 99, 99)])
        self.assertEqual(run.returncode, 0, run.stderr)
        for outcome in sel["runtimes"]["claude"].values():
            for role in outcome["roles"].values():
                self.assertTrue(role["catalogue_id"].startswith("anthropic/"), role)
        self.assertEqual(picks(sel, "opencode", "verify")["low"], "vendor/genius")

    def test_opencode_is_offered_only_the_routes_opencode_lists(self) -> None:
        listed = [f"openrouter/{row[0]}" for row in BASE if row[0] != "anthropic/claude-big-3.1"]
        run, sel = self.resolve(reachable=["opencode/big-pickle", *listed])
        self.assertEqual(run.returncode, 0, run.stderr)
        # big-3.1 is not listed, so OpenCode's verify takes the next best, while
        # Claude Code, which never uses OpenCode's routes, keeps it.
        self.assertEqual(picks(sel, "opencode", "verify")["medium"], "vendor/agent-max")
        self.assertEqual(picks(sel, "claude", "verify")["medium"], "anthropic/claude-big-3.1")
        self.assertTrue(sel["opencode_models_checked"])
        self.assertIn("only those `opencode models` lists", run.stdout)

    def test_a_fixture_without_a_listing_leaves_the_routes_unchecked_and_says_so(self) -> None:
        run, sel = self.resolve()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(sel["opencode_models_checked"])
        self.assertIn("not checked, the fixture holds no opencode-models.txt", run.stdout)


class LivePath(ResolverCase):
    def test_the_catalogue_needs_no_key_and_a_saved_run_replays(self) -> None:
        kit = Kit(self.base / "live", models={"claude--verify": "claude-mid-2",
                                              "opencode--execute": "openrouter/vendor/cheap-coder"})
        catalogue = world()
        listed = [f"openrouter/{row[0]}" for row in BASE if row[0] != "anthropic/claude-big-3.1"]
        bin_dir = fake_opencode(self.base / "bin", listing=listed)
        saved = self.base / "saved"
        with Server({"/api/v1/models": (200, {"data": catalogue})}) as server:
            run = kit.run("--apply", "--save", str(saved),
                          env={"MRCALL_AI_KIT_OPENROUTER_API": server.api,
                               "PATH": str(bin_dir)})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(server.auth, {"/api/v1/models": None})
        live = kit.models.read_bytes()
        selection = json.loads(live)
        self.assertEqual(selection["as_of"]["catalogue"], (saved / "read-at.txt").read_text().strip())
        self.assertTrue(selection["opencode_models_checked"])
        self.assertEqual(picks(selection, "opencode", "verify")["medium"], "vendor/agent-max")
        self.assertEqual({p.name for p in saved.iterdir()}, {"models.json", "opencode-models.txt", "read-at.txt"})
        kit.models.unlink()
        replay = kit.run("--fixture", str(saved), "--apply", env={"PATH": str(self.base)})
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(kit.models.read_bytes(), live)

class LiveWithoutOpencode(ResolverCase):
    def test_the_routes_are_unchecked_and_that_is_said(self) -> None:
        kit = Kit(self.base / "no-opencode")
        catalogue = world()
        with Server({"/api/v1/models": (200, {"data": catalogue})}) as server:
            run = kit.run("--apply", env={"MRCALL_AI_KIT_OPENROUTER_API": server.api,
                                          "PATH": str(self.base)})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("not checked, opencode is not on the PATH", run.stdout)
        self.assertFalse(kit.selection()["opencode_models_checked"])


class InstalledRefresh(ResolverCase):
    DRIVER = """
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location('resolver', sys.argv[1])
resolver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolver)
try:
    selection, warnings = resolver.refresh_selection(json.load(sys.stdin), sys.argv[2] == '1')
except resolver.Refused as err:
    print(err, file=sys.stderr)
    sys.exit(1)
print(json.dumps({'selection': selection, 'warnings': warnings}))
"""

    def setUp(self) -> None:
        super().setUp()
        self.installed = self.base / "pa2s"
        self.installed.mkdir()
        self.script = self.installed / "resolve-models.py"
        shutil.copy(RESOLVER, self.script)
        (self.installed / "requirements.json").write_text(json.dumps(REQUIREMENTS), encoding="utf-8")
        (self.installed / "agents.json").write_text(json.dumps(AGENTS), encoding="utf-8")
        self.listed = [f"openrouter/{row[0]}" for row in BASE]
        self.bin = fake_opencode(self.base / "opencode-bin", listing=self.listed)

    def machine(self, previous, server: Server, *, path: Path | None = None,
                if_stale: bool = False) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
        return subprocess.run([sys.executable, "-B", "-c", self.DRIVER, str(self.script),
                               str(int(if_stale))], input=json.dumps(previous),
                              capture_output=True, text=True, timeout=120,
                              env=env | {"MRCALL_AI_KIT_OPENROUTER_API": server.api,
                                         "PATH": str(path or self.bin)})

    def initial(self) -> dict:
        with Server({"/api/v1/models": (200, {"data": world()})}) as server:
            run = self.machine(None, server)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(server.auth, {"/api/v1/models": None})
        return json.loads(run.stdout)["selection"]

    def test_installed_refresh_keeps_opencode_choice_when_listing_is_unavailable(self) -> None:
        old = self.initial()
        old["as_of"]["opencode"] = "2000-01-01T00:00:00Z"
        catalogue = world(BASE + [("anthropic/claude-new-5", 10, 99, 99)])
        failure = fake_opencode(self.base / "failing", exit_code=3)
        empty = fake_opencode(self.base / "empty")
        for path, reason in ((self.base, "not on the PATH"), (failure, "exited 3"),
                             (empty, "listed no model")):
            with self.subTest(reason=reason), Server({"/api/v1/models": (200, {"data": catalogue})}) as server:
                run = self.machine(old, server, path=path)
                self.assertEqual(run.returncode, 0, run.stderr)
                result = json.loads(run.stdout)
                now = result["selection"]
                self.assertIn(reason, result["warnings"][0])
                self.assertEqual(now["runtimes"]["opencode"], old["runtimes"]["opencode"])
                self.assertEqual(now["as_of"]["opencode"], old["as_of"]["opencode"])
                self.assertEqual(now["requirements_sha256"]["opencode"], old["requirements_sha256"]["opencode"])
                self.assertEqual(picks(now, "claude", "verify")["medium"], "anthropic/claude-new-5")
        self.assertFalse((self.installed / "models.json").exists())

    def test_fresh_runtimes_do_not_download_or_resolve_again(self) -> None:
        old = self.initial()
        with Server({}) as server:
            run = self.machine(old, server, path=self.base, if_stale=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(server.auth, {})
        self.assertEqual(json.loads(run.stdout), {"selection": old, "warnings": []})

    def test_openrouter_provider_alias_resolves_and_reuses_cached_id(self) -> None:
        alias = "~vendor/model-latest:tee"
        catalogue = world(BASE + [(alias, 2, 99, 99)])
        routes = fake_opencode(self.base / "alias-list",
                               listing=self.listed + [f"openrouter/{alias}"])
        with Server({"/api/v1/models": (200, {"data": catalogue})}) as server:
            run = self.machine(None, server, path=routes)
        self.assertEqual(run.returncode, 0, run.stderr)
        selected = json.loads(run.stdout)["selection"]
        pick = selected["runtimes"]["opencode"]["medium"]["roles"]["verify"]
        self.assertEqual(pick["model"], f"openrouter/{alias}")
        with Server({}) as server:
            cached = self.machine(selected, server, if_stale=True)
            self.assertEqual(cached.returncode, 0, cached.stderr)
            self.assertEqual(server.auth, {})
        self.assertEqual(json.loads(cached.stdout), {"selection": selected, "warnings": []})

    def test_stale_opencode_is_retried_without_rechoosing_fresh_claude(self) -> None:
        old = self.initial()
        old["as_of"]["opencode"] = "2000-01-01T00:00:00Z"
        with Server({}) as server:
            missing = self.machine(old, server, path=self.base, if_stale=True)
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertEqual(server.auth, {})
        self.assertEqual(json.loads(missing.stdout)["selection"], old)

        catalogue = world(BASE + [("anthropic/claude-new-5", 10, 99, 99), ("vendor/new", 2, 98, 99)])
        routes = fake_opencode(self.base / "new-list", listing=self.listed + ["openrouter/vendor/new"])
        with Server({"/api/v1/models": (200, {"data": catalogue})}) as server:
            run = self.machine(old, server, path=routes, if_stale=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        now = json.loads(run.stdout)["selection"]
        self.assertEqual(picks(now, "opencode", "verify")["medium"], "vendor/new")
        self.assertNotEqual(now["as_of"]["opencode"], old["as_of"]["opencode"])
        self.assertEqual(now["runtimes"]["claude"], old["runtimes"]["claude"])
        self.assertEqual(now["as_of"]["claude"], old["as_of"]["claude"])

    def test_requirements_change_invalidates_each_runtime_independently(self) -> None:
        old = self.initial()
        req = copy.deepcopy(REQUIREMENTS)
        req["runtimes"]["claude"]["ceilings"]["medium"] = 10
        (self.installed / "requirements.json").write_text(json.dumps(req), encoding="utf-8")
        with Server({"/api/v1/models": (200, {"data": world()})}) as server:
            run = self.machine(old, server, path=self.base, if_stale=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        now = json.loads(run.stdout)["selection"]
        self.assertEqual(picks(now, "claude", "verify")["medium"], "anthropic/claude-mid-2")
        self.assertNotEqual(now["requirements_sha256"]["claude"], old["requirements_sha256"]["claude"])
        self.assertEqual(now["requirements_sha256"]["opencode"], old["requirements_sha256"]["opencode"])

    def test_failed_catalogue_or_empty_role_does_not_return_a_selection(self) -> None:
        old = self.initial()
        rows = [(m, p, i, c) for m, p, i, c in BASE if p > 6]
        cases = [(500, {"error": "failed"}, "HTTP 500"),
                 (200, {"data": []}, "missing or empty"),
                 (200, {"data": world() + [entry("anthropic/#invalid", 2)]}, "invalid model id"),
                 (200, {"data": world() + [entry("anthropic/null", 2)]}, "invalid Claude model id"),
                 (200, {"data": world(rows)}, "no candidate under role ceiling $6")]
        for status, body, message in cases:
            with self.subTest(message=message), Server({"/api/v1/models": (status, body)}) as server:
                run = self.machine(old, server)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn(message, run.stderr)
                self.assertEqual(run.stdout, "")
        self.assertFalse((self.installed / "models.json").exists())

    def test_malformed_cached_runtime_id_is_refused_before_any_refresh(self) -> None:
        old = self.initial()
        for runtime, invalid in (("claude", "#invalid"), ("claude", "null"), ("claude", "True"),
                                 ("claude", "123"), ("opencode", "openrouter/vendor/#invalid"),
                                 ("opencode", "vendor/model")):
            with self.subTest(runtime=runtime, model=invalid), Server({}) as server:
                broken = copy.deepcopy(old)
                broken["runtimes"][runtime]["medium"]["roles"]["verify"]["model"] = invalid
                run = self.machine(broken, server, if_stale=True)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn("saved selection has invalid model", run.stderr)
                self.assertEqual(server.auth, {})
                self.assertEqual(run.stdout, "")

    def test_installed_apply_cannot_bypass_budget_refresh(self) -> None:
        run = subprocess.run([sys.executable, str(self.script), "--apply"],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("use ai-budget refresh", run.stderr)
        self.assertFalse((self.installed / "models.json").exists())


class Written(ResolverCase):
    def test_the_selection_is_readable_like_any_file_there(self) -> None:
        # mkstemp makes a file for its owner alone; models.json is not one.
        kit = Kit(self.base / "mode")
        catalogue = world()
        fixture = write_fixture(self.base / "fx", catalogue)
        self.assertEqual(kit.run("--fixture", str(fixture), "--apply").returncode, 0)
        reference = kit.models.with_name("reference")
        reference.write_text("", encoding="utf-8")
        self.assertEqual(kit.models.stat().st_mode & 0o777, reference.stat().st_mode & 0o777)


class Diff(ResolverCase):
    def test_a_run_without_apply_prints_the_change_and_writes_nothing(self) -> None:
        kit = Kit(self.base / "diff", models={"claude--verify": "claude-small-1",
                                              "opencode--execute": "openrouter/vendor/pricier-coder",
                                              "opencode--plan": "opencode/big-pickle"})
        before = '{"previous": "selection"}\n'
        kit.models.write_text(before, encoding="utf-8")
        catalogue = world()
        fixture = write_fixture(self.base / "fx", catalogue)
        run = kit.run("--fixture", str(fixture))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(kit.models.read_text(encoding="utf-8"), before)
        lines = run.stdout.splitlines()

        def row(runtime_budget: str, agent: str) -> list[str]:
            start = lines.index(next(l for l in lines if l.startswith(runtime_budget)))
            block = lines[start + 1:]
            block = block[:block.index("")] if "" in block else block
            return next(l for l in block if l.split()[1] == agent).split()

        # old model and its catalogue price, then the new model and its price
        self.assertEqual(row("claude / low", "verify")[3:7],
                         ["claude-small-1", "($4)", "->", "claude-mid-2"])
        self.assertEqual(row("claude / low", "verify")[7], "($10)")
        self.assertEqual(row("opencode / medium", "execute")[3:8],
                         ["openrouter/vendor/pricier-coder", "($4)", "->",
                          "openrouter/vendor/cheap-coder", "($2)"])
        # a route the catalogue does not price
        self.assertEqual(row("opencode / high", "plan")[3:5], ["opencode/big-pickle", "($?)"])
        self.assertIn("nothing written", run.stdout)

    def test_the_old_side_is_each_budget_own_rendering(self) -> None:
        kit = Kit(self.base / "per-budget", models={"opencode--verify": {
            "low": "openrouter/vendor/cheap-coder", "medium": "openrouter/vendor/agent-max",
            "high": "opencode/big-pickle"}})
        catalogue = world()
        fixture = write_fixture(self.base / "fx", catalogue)
        run = kit.run("--fixture", str(fixture))
        self.assertEqual(run.returncode, 0, run.stderr)
        olds, block = {}, None
        for line in run.stdout.splitlines():
            if " / " in line and not line.startswith(" "):
                block = line.split(":")[0]            # e.g. "opencode / low"
            elif block and block.startswith("opencode / ") and line.split()[1:2] == ["verify"]:
                olds[block.split(" / ")[1]] = line.split()[3]
        self.assertEqual(olds, {"low": "openrouter/vendor/cheap-coder",
                                "medium": "openrouter/vendor/agent-max", "high": "opencode/big-pickle"})


class VerifyNeverBelowExecute(ResolverCase):
    """AC7: in every budget and on both runtimes, verify's model scores at least
    as high as execute's on intelligence."""

    def assert_holds(self, selection: dict) -> None:
        for runtime, budgets in selection["runtimes"].items():
            for budget, outcome in budgets.items():
                roles = outcome["roles"]
                with self.subTest(runtime=runtime, budget=budget):
                    self.assertGreaterEqual(roles["verify"]["scores"]["intelligence"],
                                            roles["execute"]["scores"]["intelligence"])

    def test_on_fixtures(self) -> None:
        # The second world starves execute under $5 and offers it only a
        # smarter, dearer coder: every role must then choose under the raised
        # ceiling, or verify falls below execute.
        starved = [
            ("vendor/dim-1", 1, 20, None),
            ("vendor/fair-4", 4, 35, None),
            ("vendor/coder-6", 6, 60, 80),
            ("anthropic/claude-mid-2", 10, 40, 74),
        ]
        for rows in (BASE, starved):
            run, sel = self.resolve(rows)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assert_holds(sel)

    def test_on_the_committed_selection(self) -> None:
        self.assert_holds(json.loads(COMMITTED_MODELS.read_text(encoding="utf-8")))


class CommittedData(unittest.TestCase):
    def test_committed_manifest_resolves_through_cli_with_codex_agents(self) -> None:
        catalogue = world()
        with tempfile.TemporaryDirectory() as temporary:
            fixture = write_fixture(Path(temporary), catalogue)
            run = subprocess.run(
                [sys.executable, str(RESOLVER), "--fixture", str(fixture)],
                capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("agent models differ", run.stdout)
        self.assertNotIn("codex /", run.stdout)
        self.assertNotIn("agy /", run.stdout)

    def test_every_agent_role_is_resolved_and_no_other(self) -> None:
        # A role no agent plays would still take part in raising a ceiling.
        requirements = json.loads(COMMITTED_REQUIREMENTS.read_text(encoding="utf-8"))
        agents = json.loads(COMMITTED_AGENTS.read_text(encoding="utf-8")).values()
        for runtime, spec in requirements["runtimes"].items():
            played = {a["role"] for a in agents if a["runtime"] == runtime}
            self.assertEqual(set(spec["roles"]), played, runtime)
            self.assertEqual(list(spec["ceilings"]), ["low", "medium", "high"], runtime)

    def test_the_committed_selection_covers_every_runtime_budget_and_role(self) -> None:
        requirements = json.loads(COMMITTED_REQUIREMENTS.read_text(encoding="utf-8"))
        selection = json.loads(COMMITTED_MODELS.read_text(encoding="utf-8"))
        self.assertEqual(set(selection["runtimes"]), set(requirements["runtimes"]))
        for runtime, spec in requirements["runtimes"].items():
            self.assertEqual(list(selection["runtimes"][runtime]), list(spec["ceilings"]))
            for outcome in selection["runtimes"][runtime].values():
                self.assertEqual(set(outcome["roles"]), set(spec["roles"]))
        self.assertTrue(selection["as_of"]["catalogue"])


# ------------------------------------------------------------- helpers


def fake_opencode(bin_dir: Path, *, listing: list[str] = (), exit_code: int = 0) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "opencode"
    lines = "".join(f"echo '{m}'\n" for m in listing)
    script.write_text(f"#!/bin/sh\n[ \"$1\" = models ] || exit 64\n{lines}exit {exit_code}\n",
                      encoding="utf-8")
    script.chmod(0o755)
    return bin_dir


class Server:
    """A local stand-in for OpenRouter's catalogue endpoint, recording each
    request's Authorization header."""

    def __init__(self, routes: dict[str, tuple[int, dict]]) -> None:
        self.routes = routes
        self.auth: dict[str, str | None] = {}

    def __enter__(self) -> "Server":
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                server.auth[self.path] = self.headers.get("Authorization")
                status, body = server.routes.get(self.path, (404, {"error": "no route"}))
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.api = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    unittest.main()
