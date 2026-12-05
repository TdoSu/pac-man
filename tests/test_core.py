import json
import math
import tempfile
import unittest
from pathlib import Path
from arch_power.alpm import StoredMatcher
from arch_power.analysis import analyze
from arch_power.dependencies import adjacency, parse_dependency, resolve
from arch_power.graph import distances, metrics, pagerank, representative_path, reverse_graph
from arch_power.models import Package
from arch_power.scoring import METRICS, PRESETS, score_metrics

ROOT = Path(__file__).resolve().parents[1]


def fixture():
    data = json.loads((ROOT / "examples/fixture.json").read_text())
    return [Package(**dict(base=p["name"], repository="fixture-official", origin="official_match") | p)
            for p in data["packages"]]


class GraphTests(unittest.TestCase):
    def test_diamond_paths_not_double_counted(self):
        graph = {"app": {"left", "right"}, "left": {"base"}, "right": {"base"}, "base": set()}
        rows, _ = metrics(graph, {"app"})
        self.assertEqual(rows["base"]["direct_reverse"], 2)
        self.assertEqual(rows["base"]["indirect_reverse"], 3)
        self.assertEqual(rows["app"]["dependency_depth"], 2)
        self.assertEqual(rows["base"]["explicit_coverage"], 1)
        self.assertEqual(representative_path(graph, "app", "base"), ["app", "left", "base"])

    def test_cycle_and_self_excluded(self):
        graph = {"a": {"b", "a"}, "b": {"a", "c"}, "c": set(), "d": set()}
        rows, _ = metrics(graph, {"a", "d"})
        self.assertEqual(rows["a"]["indirect_reverse"], 1)
        self.assertEqual(rows["c"]["indirect_reverse"], 2)
        self.assertEqual(rows["a"]["direct_reverse"], 1)
        self.assertEqual(rows["a"]["dependency_depth"], 2)
        self.assertEqual(rows["c"]["explicit_coverage"], .5)
        self.assertEqual(distances(reverse_graph(graph), "a"), {"b": 1})

    def test_known_pagerank_and_dangling_mass(self):
        ranks, _ = pagerank({"app": {"base"}, "base": set()})
        self.assertAlmostEqual(ranks["app"], 1/2.85, places=10)
        self.assertAlmostEqual(ranks["base"], 1.85/2.85, places=10)
        self.assertAlmostEqual(sum(ranks.values()), 1)
        cycle, _ = pagerank({"a": {"b"}, "b": {"a"}})
        self.assertEqual(cycle, {"a": .5, "b": .5})

    def test_personalization_and_empty_graph(self):
        graph = {"a": set(), "b": set()}
        scores, _ = pagerank(graph, {"a": 3, "b": 1})
        self.assertAlmostEqual(scores["a"], .75)
        self.assertEqual(pagerank({}), ({}, 0))
        for bad in ({"a": -1}, {"a": math.nan}, {"a": 0, "b": 0}):
            with self.assertRaises(ValueError):
                pagerank(graph, bad)
        with self.assertRaises(RuntimeError):
            pagerank({"a": {"b"}, "b": set()}, max_iterations=1)


class ResolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.matcher = StoredMatcher()
        except RuntimeError as exc:
            raise unittest.SkipTest(str(exc))

    def test_constraints_epoch_and_versioned_provides(self):
        p = Package("implementation", "100-1", provides=["api=2:1.5-3", "unversioned"])
        for spec in ("implementation>=100", "api>=2:1.0", "api<3:0", "unversioned"):
            self.assertTrue(self.matcher.matches(p, spec), spec)
        for spec in ("api>=3:0", "api=2:1.5-4", "unversioned>=1", "missing"):
            self.assertFalse(self.matcher.matches(p, spec), spec)
        self.assertEqual(parse_dependency("api>=2:1.0"), ("api", ">=", "2:1.0"))

    def test_provider_choice_boundary_unresolved_and_split_packages(self):
        packages = fixture()
        deps = resolve(packages, self.matcher)
        ambiguous = next(d for d in deps if d["spec"].startswith("renderer"))
        self.assertEqual(ambiguous["candidates"], ["render-a", "render-b"])
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual(next(d for d in deps if d["spec"] == "outside")["status"], "boundary")
        self.assertEqual(next(d for d in deps if d["spec"] == "missing-api")["status"], "unresolved")
        graph = adjacency(packages, deps)
        self.assertNotIn("cycle-a", graph["workbench"])
        self.assertIn("cycle-a", adjacency(packages, deps, True)["workbench"])
        self.assertNotIn("outside", graph)
        self.assertIn("editor", graph)
        self.assertIn("terminal", graph)
        raw, _ = metrics(graph, {"workbench"})
        self.assertEqual(raw["foundation"]["indirect_reverse"], 5)

    def test_optional_description_keeps_epoch(self):
        p = Package("a", "1", origin="official_match", optional_dependencies=["api>=2:1.0: needs graphics"])
        provider = Package("provider", "1", origin="official_match", provides=["api=2:2.0"])
        row = resolve([p, provider], self.matcher)[0]
        self.assertEqual(row["spec"], "api>=2:1.0")
        self.assertEqual(row["eligible"], ["provider"])

    def test_invalid_and_duplicate_declarations(self):
        p = Package("a", "1", origin="official_match", dependencies=["bad >>>", "a", "a"])
        rows = resolve([p], self.matcher)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["status"], "invalid")
        graph = adjacency([p], rows)
        self.assertEqual(graph["a"], {"a"})

    def test_real_fixture_analysis_and_usage_validation(self):
        packages = fixture()
        deps = resolve(packages, self.matcher)
        config, summary, scores = analyze(packages, deps)
        self.assertEqual(summary["included"], 8)
        self.assertEqual(summary["excluded"], 1)
        self.assertEqual(summary["ambiguous"], 1)
        self.assertEqual(summary["boundaries"], 1)
        self.assertEqual(summary["unresolved"], 1)
        self.assertEqual(scores["foundation"]["raw"]["direct_reverse"], 3)
        _, _, personalized = analyze(packages, deps, preset="Personal Usage", usage={"workbench": 5})
        self.assertGreater(personalized["workbench"]["raw"]["pagerank"], scores["workbench"]["raw"]["pagerank"])
        with self.assertRaises(ValueError):
            analyze(packages, deps, usage={"outside": 4})
        with self.assertRaises(ValueError):
            analyze(packages, deps, explicit_boost=float("inf"))


class ScoringTests(unittest.TestCase):
    def test_raw_normalized_and_terms_conserved(self):
        rows = {"a": dict(zip(METRICS, (1, 2, 4, .8))), "b": dict(zip(METRICS, (1, 0, 2, .2)))}
        result = score_metrics(rows)
        self.assertEqual(result["a"]["score"], 1)
        self.assertEqual(result["b"]["normalized"]["indirect_reverse"], .5)
        self.assertAlmostEqual(result["b"]["score"], .15+.3*.5+.35*.25)
        for name in rows:
            self.assertAlmostEqual(sum(result[name]["terms"].values()), result[name]["score"])
        count = score_metrics(rows, PRESETS["Package Count"])
        self.assertEqual(count["a"]["score"], count["b"]["score"])

    def test_zero_metrics_and_invalid_weights(self):
        zero = score_metrics({"a": dict.fromkeys(METRICS, 0)})
        self.assertEqual(zero["a"]["score"], 0)
        for bad in ({}, dict.fromkeys(METRICS, 0), dict.fromkeys(METRICS, -1), dict.fromkeys(METRICS, math.nan)):
            with self.assertRaises(ValueError):
                score_metrics({}, bad)


if __name__ == "__main__":
    unittest.main()
