"""Read desc files and cached sync archives; never extract archives or execute metadata."""
import hashlib
import tarfile
from pathlib import Path
from .models import Package

OFFICIAL_REPOS = ("core", "extra", "multilib", "core-testing", "extra-testing",
                  "multilib-testing", "core-staging", "extra-staging", "multilib-staging")


def parse_desc(text):
    result, key = {}, None
    for line in text.splitlines():
        if line.startswith("%") and line.endswith("%"):
            key = line.strip("%")
            result[key] = []
        elif line and key:
            result[key].append(line)
    return result


def first(data, key, default=""):
    values = data.get(key)
    return values[0] if values else default


def load_local(dbpath):
    directory = Path(dbpath) / "local"
    if not directory.is_dir():
        raise RuntimeError(f"local pacman database missing: {directory}")
    paths = sorted(directory.glob("*/desc"))
    if not paths:
        raise RuntimeError(f"no installed package records in {directory}")
    result = []
    for path in paths:
        data = parse_desc(path.read_text())
        if not first(data, "NAME") or not first(data, "VERSION"):
            raise RuntimeError(f"invalid local package record: {path}")
        result.append(Package(
            name=first(data, "NAME"), version=first(data, "VERSION"), base=first(data, "BASE"),
            description=first(data, "DESC"), url=first(data, "URL"), packager=first(data, "PACKAGER"),
            install_date=int(first(data, "INSTALLDATE", "0")), reason=int(first(data, "REASON", "0")),
            size=int(first(data, "SIZE", "0")), arch=first(data, "ARCH"),
            dependencies=data.get("DEPENDS", []), optional_dependencies=data.get("OPTDEPENDS", []),
            provides=data.get("PROVIDES", []), raw=data))
    if len({p.name for p in result}) != len(result):
        raise RuntimeError("duplicate local names; inconsistent pacman database")
    return result


def classify(packages, dbpath, repos=OFFICIAL_REPOS):
    """Local cache is a trust input; exact metadata match is NOT a signature audit."""
    index, sources = {}, []
    for repo in repos:
        path = Path(dbpath) / "sync" / f"{repo}.db"
        if not path.exists():
            continue
        sources.append(dict(repository=repo, path=str(path.resolve()),
                            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            mtime=path.stat().st_mtime))
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                if member.isfile() and member.name.endswith("/desc"):
                    if member.size > 2_000_000:
                        raise RuntimeError("oversized sync record")
                    data = parse_desc(archive.extractfile(member).read().decode())
                    index.setdefault(first(data, "NAME"), []).append((repo, data))
    for p in packages:
        p.origin, p.repository = "unknown", None
        choices = index.get(p.name, [])
        p.evidence = "no matching name in trusted official sync caches"
        if choices:
            p.evidence = "name exists in sync cache, installed metadata differs; origin unknown"
        for repo, data in choices:
            expected = (first(data, "VERSION"), first(data, "ARCH"), first(data, "PACKAGER"),
                        first(data, "BUILDDATE"), first(data, "ISIZE"))
            observed = (p.version, p.arch, p.packager, first(p.raw, "BUILDDATE"), str(p.size))
            if expected == observed and all(expected):
                p.repository, p.origin = repo, "official_match"
                p.evidence = "exact name/version/arch/packager/builddate/size match in trusted official sync cache"
                break
    return sources


def fingerprint(dbpath, repos):
    digest = hashlib.sha256()
    digest.update(("schema1|" + ",".join(repos)).encode())
    paths = sorted((Path(dbpath) / "local").glob("*/desc"))
    paths += [Path(dbpath) / "sync" / f"{r}.db" for r in repos]
    for path in paths:
        digest.update(str(path.resolve()).encode())
        digest.update(path.read_bytes() if path.exists() else b"MISSING")
    return digest.hexdigest()
