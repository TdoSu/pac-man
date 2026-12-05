from .dependencies import adjacency
from .graph import metrics
from .scoring import PRESETS, score_metrics


def analyze(packages, dependencies, include_optional=False, preset="Balanced", explicit_boost=1, usage=None):
    import math
    usage = usage or {}
    if not math.isfinite(explicit_boost) or explicit_boost <= 0:
        raise ValueError("explicit boost must be finite and positive")
    names = {p.name for p in packages if p.origin == "official_match"}
    if usage.keys() - names:
        raise ValueError(f"usage references excluded or unknown packages: {sorted(usage.keys() - names)}")
    if any(not math.isfinite(v) or v <= 0 for v in usage.values()):
        raise ValueError("usage values must be finite and positive")
    if preset == "Personal Usage" and explicit_boost == 1:
        explicit_boost = 3
    graph = adjacency(packages, dependencies, include_optional)
    explicit = {p.name for p in packages if p.reason == 0 and p.name in graph}
    personalization = {n: (explicit_boost if n in explicit else 1) * usage.get(n, 1) for n in graph}
    raw, iterations = metrics(graph, explicit, personalization)
    scores = score_metrics(raw, PRESETS[preset])
    active = [d for d in dependencies if d["kind"] == "runtime" or include_optional]
    summary = dict(installed=len(packages), included=len(graph), excluded=len(packages) - len(graph),
                   explicit=len(explicit), installed_explicit=sum(p.reason == 0 for p in packages),
                   edges=sum(len(v) for v in graph.values()), declarations=len(active),
                   unresolved=sum(d["status"] in ("unresolved", "invalid") for d in active),
                   boundaries=sum(bool(set(d["candidates"]) - set(d["eligible"])) for d in active),
                   ambiguous=sum(len(d["candidates"]) > 1 for d in active),
                   package_coverage=len(graph) / len(packages) if packages else 0,
                   dependency_coverage=sum(bool(d["eligible"]) for d in active) / len(active) if active else None,
                   pagerank_iterations=iterations, people_coverage=None, project_count=None)
    config = dict(include_optional=include_optional, preset=preset, weights=PRESETS[preset],
                  explicit_boost=explicit_boost, usage=usage, damping=.85,
                  normalization="raw/max; zero maximum maps to zero", resolver="libalpm",
                  ambiguous_policy="union of installed satisfiers; potential edges, not observed usage")
    return config, summary, scores
