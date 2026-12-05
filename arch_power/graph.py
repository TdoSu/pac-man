"""Algorithms operate on plain adjacency mappings, independent of collection/storage."""
from collections import deque
import math


def reverse_graph(graph):
    reverse = {n: set() for n in graph}
    for source, targets in graph.items():
        for target in targets:
            reverse[target].add(source)
    return reverse


def distances(graph, source):
    result, queue = {source: 0}, deque([source])
    while queue:
        current = queue.popleft()
        for neighbor in graph[current]:
            if neighbor not in result:
                result[neighbor] = result[current] + 1
                queue.append(neighbor)
    result.pop(source)
    return result


def representative_path(graph, source, target):
    queue, previous = deque([source]), {source: None}
    while queue:
        current = queue.popleft()
        if current == target:
            path = []
            while current is not None:
                path.append(current)
                current = previous[current]
            return path[::-1]
        for neighbor in sorted(graph[current]):
            if neighbor not in previous:
                previous[neighbor] = current
                queue.append(neighbor)
    return []


def pagerank(graph, personalization=None, damping=0.85, tolerance=1e-12, max_iterations=1000):
    if not 0 <= damping < 1:
        raise ValueError("damping must be in [0, 1)")
    if not graph:
        return {}, 0
    weights = {n: float((personalization or {}).get(n, 1)) for n in graph}
    if any(not math.isfinite(v) or v < 0 for v in weights.values()) or sum(weights.values()) <= 0:
        raise ValueError("personalization must be finite, nonnegative, and have positive total")
    total = sum(weights.values())
    teleport = {n: v / total for n, v in weights.items()}
    scores = teleport.copy()
    for iteration in range(1, max_iterations + 1):
        dangling = sum(scores[n] for n, edges in graph.items() if not edges)
        updated = {n: (1 - damping + damping * dangling) * teleport[n] for n in graph}
        for source, targets in graph.items():
            if targets:
                share = damping * scores[source] / len(targets)
                for target in targets:
                    updated[target] += share
        error = sum(abs(updated[n] - scores[n]) for n in graph)
        scores = updated
        if error < tolerance:
            return scores, iteration
    raise RuntimeError("PageRank did not converge")


def metrics(graph, explicit, personalization=None):
    reverse = reverse_graph(graph)
    rank, iterations = pagerank(graph, personalization)
    rows = {}
    explicit = set(explicit) & graph.keys()
    for name in graph:
        affected = distances(reverse, name)
        forward = distances(graph, name)
        rows[name] = dict(package_count=1, direct_dependencies=len(graph[name]),
                          direct_reverse=len(reverse[name] - {name}),
                          indirect_reverse=len(affected), pagerank=rank[name],
                          explicit_coverage=len(explicit & (affected.keys() | {name})) / len(explicit) if explicit else 0,
                          dependency_depth=max(forward.values(), default=0),
                          potential_removal_impact=len(affected))
    return rows, iterations
