"""Create two independently verified delivery archives from a finalized report run.

Run: uv run --offline --no-sync python -m report_tools.package_release artifacts/final-report/RUN_ID
The packages/ destination must not already exist. Neither the source SQLite nor
earlier report runs are modified or included.
"""

import argparse
import hashlib
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = Path("data/demo_release/demo-20261210-b")
SITE_ITEMS = ("README.md", "backend", "frontend", "scripts", "report_tools",
              "tests", "docs", "pyproject.toml", "uv.lock", "pytest.ini", ".gitignore")


def sha256(path):
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def exclude_generated(tarinfo):
    components = Path(tarinfo.name).parts
    if ("__pycache__" in components or ".pytest_cache" in components or
            ".venv" in components or "packages" in components or
            tarinfo.name.endswith((".pyc", ".pyo", ".DS_Store"))):
        return None
    return tarinfo


def create(run):
    run = Path(run).resolve(strict=True)
    if run.parent != ROOT / "artifacts/final-report":
        raise ValueError("run must be one direct subdirectory of artifacts/final-report")
    browser_manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    if (browser_manifest.get("failure") or not browser_manifest.get("database_unchanged") or
            browser_manifest.get("finalized") is not True or
            browser_manifest.get("manual_review", {}).get("status") != "reviewed_pass"):
        raise ValueError("browser acceptance and manual media review must be finalized")
    for item in browser_manifest.get("artifact_files", []):
        file = (run / item["path"]).resolve(strict=True)
        if not file.is_relative_to(run) or not file.is_file() or sha256(file) != item["sha256"]:
            raise ValueError(f"report evidence changed after finalization: {item['path']}")
    metrics = json.loads((run / "charts/results.json").read_text(encoding="utf-8"))
    demo = ROOT / DEMO
    if (metrics["snapshot_count"], metrics["observation_count"]) != (31, 121964):
        raise ValueError("results scope differs from 31 published snapshots")
    if (metrics["database_sha256"] != sha256(demo / "course_cache.db") or
            browser_manifest["real_database"]["sha256_after"] != metrics["database_sha256"]):
        raise ValueError("browser, charts and database checksums differ")
    packages = run / "packages"
    packages.mkdir(exist_ok=False)
    site = packages / "nutc-site.tar.gz"
    data = packages / "nutc-demo-data.tar.gz"
    with tarfile.open(site, "w:gz") as archive:
        for name in SITE_ITEMS:
            source = ROOT / name
            if not source.exists():
                raise FileNotFoundError(source)
            archive.add(source, arcname=name, filter=exclude_generated)
        archive.add(run, arcname=str(run.relative_to(ROOT)), filter=exclude_generated)
    with tarfile.open(data, "w:gz") as archive:
        archive.add(demo, arcname=str(DEMO), filter=exclude_generated)
    records = []
    for path in (site, data):
        records.append({"file": path.name, "sha256": sha256(path), "bytes": path.stat().st_size})
    (packages / "SHA256SUMS").write_text(
        "".join(f'{item["sha256"]}  {item["file"]}\n' for item in records), encoding="utf-8")
    (packages / "manifest.json").write_text(
        json.dumps({"format": "nutc-demo-delivery-v1", "run_id": run.name,
                    "data_sha256": metrics["database_sha256"], "archives": records},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (packages / "README.md").write_text(
        "# 展示交付包\n\n在本目錄執行 `sha256sum -c SHA256SUMS`，然後：\n\n"
        "```bash\nmkdir nutc-course-demo\n"
        "tar -xzf nutc-site.tar.gz -C nutc-course-demo\n"
        "tar -xzf nutc-demo-data.tar.gz -C nutc-course-demo\n"
        "cd nutc-course-demo\n"
        "uv sync --locked --python 3.13\n"
        "uv run --offline --no-sync python -B -m scripts.demo_release "
        "--verify-existing data/demo_release/demo-20261210-b\n"
        "NUTC_HISTORY_REVIEWS= NUTC_COURSE_DB=data/demo_release/demo-20261210-b/course_cache.db "
        "uv run --offline --no-sync python -m backend.app\n"
        "```\n\n網址：`http://127.0.0.1:5050/`；Ctrl+C 停止。"
        "部署、驗收及截圖／圖表重產命令：`nutc-course-demo/docs/"
        "deployment-from-zero.md`、`acceptance-report.md`、`report-assets.md`；"
        "站點根目錄的 `README.md` 有文件索引；本目錄的 "
        "`verification-report.md` 記最後封包的獨立還原驗收。首次安裝套件可能需要網路，"
        "安裝後展示不聯絡學校。大型資料庫僅在資料包，禁止把報表 "
        "CSV 當成 SQLite 備份。\n", encoding="utf-8")
    return {"directory": str(packages.relative_to(ROOT)), "archives": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="artifacts/final-report/<final-run-id>")
    args = parser.parse_args()
    print(json.dumps(create(args.run), ensure_ascii=False))


if __name__ == "__main__":
    main()
