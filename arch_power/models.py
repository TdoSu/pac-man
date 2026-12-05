from dataclasses import asdict, dataclass, field


@dataclass
class Package:
    name: str
    version: str
    base: str = ""
    repository: str | None = None
    description: str = ""
    url: str = ""
    packager: str = ""
    install_date: int = 0
    reason: int = 0
    size: int = 0
    arch: str = ""
    dependencies: list[str] = field(default_factory=list)
    optional_dependencies: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    origin: str = "unknown"
    evidence: str = ""
    raw: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)
