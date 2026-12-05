import re
from collections import defaultdict

DEPENDENCY = re.compile(r"^([^<>=\s]+)(?:(>=|<=|=|>|<)([^\s]+))?$")


def parse_dependency(text):
    match = DEPENDENCY.fullmatch(text.strip())
    if not match:
        raise ValueError(f"invalid dependency: {text!r}")
    return match.groups()


def resolve(packages, matcher):
    """Retain alternatives and excluded providers; unresolved never becomes a fake node."""
    index = defaultdict(set)
    by_name = {p.name: p for p in packages}
    for p in packages:
        index[p.name].add(p.name)
        for offer in p.provides:
            index[parse_dependency(offer)[0]].add(p.name)
    rows = []
    for p in packages:
        if p.origin != "official_match":
            continue
        for kind, declarations in (("runtime", p.dependencies), ("optional", p.optional_dependencies)):
            for declaration in dict.fromkeys(declarations):
                # Optional description separator is ': ', not epoch's ':'.
                spec = declaration.split(": ", 1)[0] if kind == "optional" else declaration
                try:
                    name, _, _ = parse_dependency(spec)
                    candidates = sorted(n for n in index[name] if matcher.matches(by_name[n], spec))
                    status = "resolved" if candidates else "unresolved"
                except ValueError:
                    candidates, status = [], "invalid"
                eligible = [n for n in candidates if by_name[n].origin == "official_match"]
                if candidates and not eligible:
                    status = "boundary"
                elif len(candidates) > 1:
                    status = "ambiguous"
                rows.append(dict(package=p.name, declaration=declaration, spec=spec, kind=kind,
                                 candidates=candidates, eligible=eligible, status=status))
    return rows


def adjacency(packages, dependencies, include_optional=False):
    graph = {p.name: set() for p in packages if p.origin == "official_match"}
    for row in dependencies:
        if row["kind"] == "runtime" or include_optional:
            graph[row["package"]].update(row["eligible"])
    return graph
