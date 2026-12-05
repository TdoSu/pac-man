"""Generate a clearly fictional package report, without reading system databases."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from arch_power.alpm import StoredMatcher
from arch_power.analysis import analyze
from arch_power.dependencies import resolve
from arch_power.models import Package
from arch_power.report import render


def main():
    data = json.loads((ROOT / "examples/fixture.json").read_text())
    packages = [Package(**(dict(base=p["name"], origin="official_match", repository="fixture") | p))
                for p in data["packages"]]
    dependencies = resolve(packages, StoredMatcher())
    config, summary, scores = analyze(packages, dependencies)
    snapshot = dict(id="FICTIONAL", collected_at="Fictional fixture — not local data",
                    metadata_json=json.dumps(dict(sync_sources=[])))
    output = ROOT / "reports/fixture.html"
    render(output, snapshot, packages, dependencies, dict(config=config, summary=summary, scores=scores))
    # Make fixture labeling as prominent as the UI demo, while keeping package metrics real.
    text = output.read_text().replace("<title>Who Powers My Arch?</title>", "<title>FICTIONAL fixture — Who Powers My Arch?</title>")
    text = text.replace("Phase 1 · 真实本地软件包数据。", "虚构包数据集 · 用于验证算法，并非本地安装情况。")
    text = text.replace("DATA.demo?'DEMO':'LOCAL'", "DATA.demo?'DEMO':'FIXTURE'")
    output.write_text(text)
    print(output)


if __name__ == "__main__":
    main()
