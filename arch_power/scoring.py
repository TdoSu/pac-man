"""Explainable score model: raw metrics -> max scaling -> weighted mean."""
import math

METRICS = ("package_count", "direct_reverse", "indirect_reverse", "pagerank")
PRESETS = {
    "Package Count": dict(zip(METRICS, (1, 0, 0, 0))),
    "Dependency Impact": dict(zip(METRICS, (0, .35, .65, 0))),
    "PageRank": dict(zip(METRICS, (0, 0, 0, 1))),
    "Personal Usage": dict(zip(METRICS, (0, .15, .15, .7))),
    "Balanced": dict(zip(METRICS, (.15, .2, .3, .35))),
}


def score_metrics(rows, weights=None):
    weights = PRESETS["Balanced"] if weights is None else weights
    if set(weights) != set(METRICS):
        raise ValueError("weights must specify all four scoring metrics")
    if any(not math.isfinite(v) or v < 0 for v in weights.values()) or sum(weights.values()) <= 0:
        raise ValueError("weights must be finite, nonnegative, and have positive total")
    maxima = {key: max((row[key] for row in rows.values()), default=0) for key in METRICS}
    result = {}
    for name, raw in rows.items():
        normalized = {key: raw[key] / maxima[key] if maxima[key] else 0 for key in METRICS}
        terms = {key: normalized[key] * weights[key] / sum(weights.values()) for key in METRICS}
        result[name] = dict(raw=raw, normalized=normalized, terms=terms, score=sum(terms.values()))
    return result
