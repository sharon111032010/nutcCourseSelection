"""Link real-browser evidence and independently computed charts in one manifest.

Run only after reviewing media and marking manual-review.md:
uv run --offline --no-sync python -m report_tools.finalize_assets artifacts/final-report/RUN_ID
Refuses to overwrite a previously finalized run or a failed acceptance run.
"""

import argparse
import hashlib
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHART_SLIDES = {
    "occupancy-ranking": [3, 8],
    "time-distribution": [3, 9],
    "course-structure": [3, 10],
    "general-education-fields": [3, 10],
}


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def png_dimensions(path):
    header = path.read_bytes()[:24]
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"invalid PNG: {path}")
    return list(struct.unpack(">II", header[16:24]))


def finalize(run):
    run = Path(run).resolve(strict=True)
    if run.parent != ROOT / "artifacts/final-report":
        raise ValueError("run must be a direct subdirectory of artifacts/final-report")
    manifest_path = run / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("finalized") or manifest.get("failure") or not manifest.get("database_unchanged"):
        raise ValueError("already finalized or failed acceptance")
    playback_file = run / "playback-report.json"
    if not playback_file.is_file():
        raise ValueError("videos have not passed Chromium playback review")
    playback = json.loads(playback_file.read_text(encoding="utf-8"))
    if {item["file"] for item in playback.get("media", [])} != {
            item["mp4"] for item in manifest["media"]["items"].values()} or not all(
                item["browser_played_to_end"] for item in playback.get("media", [])):
        raise ValueError("incomplete playback review")
    review = (run / "manual-review.md").read_text(encoding="utf-8")
    if "[ ]" in review or "結果：通過" not in review:
        raise ValueError("manual review not completed or not passed")
    charts = run / "charts"
    results = json.loads((charts / "results.json").read_text(encoding="utf-8"))
    checksum = results["database_sha256"]
    if (results["snapshot_count"], results["observation_count"]) != (31, 121964):
        raise ValueError("wrong snapshot or observation count")
    if manifest["real_database"]["sha256_after"] != checksum:
        raise ValueError("browser and charts used different SQLite databases")
    items = manifest["media"]["items"]
    if (items["full-backup"]["duration_seconds"] < 60 or
            items["full-backup"]["dimensions"] != [1920, 1080]):
        raise ValueError("full backup is too short or not presentation-resolution")
    for clip in ("planner", "history", "analysis"):
        entry = items[clip]
        gif = run / entry["gif"]
        if (not 15 <= entry["duration_seconds"] <= 40 or
                entry["dimensions"] != [1920, 1080] or not gif.is_file()):
            raise ValueError(f"{clip} clip is missing or outside the acceptance range")
    artifacts = []
    for stem, slides in CHART_SLIDES.items():
        for extension in (".svg", ".png"):
            file = charts / (stem + extension)
            if not file.is_file():
                raise FileNotFoundError(file)
            artifacts.append({"file": str(file.relative_to(run)), "sha256": sha256(file),
                              "purpose": stem, "feature": "proposal_analysis",
                              "slides": slides, "semester": results["selected_semester"],
                              "database_sha256": checksum,
                              "dimensions": png_dimensions(file) if extension == ".png" else "vector",
                              "command": "uv run --offline --no-sync python -m report_tools.export_results "
                              "data/demo_release/demo-20261210-b/course_cache.db NEW_EMPTY_DIR 1151"})
    for name in ("results.json", "semester-counts.csv", "occupancy-ranking.csv",
                 "time-distribution.csv", "structure.csv"):
        file = charts / name
        artifacts.append({"file": str(file.relative_to(run)), "sha256": sha256(file),
                          "purpose": "recomputable_chart_data", "slides": [4, 8, 9, 10],
                          "database_sha256": checksum})
    manifest["charts"] = {"status": "exported_and_reviewed", "items": artifacts,
                          "results": "charts/results.json",
                          "source_db_sha256": checksum,
                          "producer_sha256": sha256(ROOT / "report_tools/export_results.py"),
                          "selected_semester": results["selected_semester"]}
    manifest["real_database"]["portable_path"] = (
        "data/demo_release/demo-20261210-b/course_cache.db")
    manifest["real_database"]["path"] = manifest["real_database"]["portable_path"]
    manifest["manual_review"]["status"] = "reviewed_pass"
    manifest["finalized"] = True
    acceptance = {
        "result": "browser_and_media_passed",
        "scope": "Real browser, SQLite, chart/data alignment and reviewed media; "
                 "clean archive installation is recorded separately in docs/acceptance-report.md.",
        "run_id": run.name,
        "tested_base_url": manifest.get("tested_base_url"),
        "tested_urls": manifest.get("tested_urls"),
        "command": manifest["command"],
        "database": {"relative_path": manifest["real_database"]["portable_path"],
                     "sha256": checksum},
        "snapshots": manifest.get("api_coverage", {}).get("course_snapshot_counts"),
        "program": manifest["program"],
        "network_policy": manifest.get("network_policy"),
        "browser": manifest.get("viewports"),
        "clips": {key: {"duration_seconds": value["duration_seconds"],
                        "dimensions": value["dimensions"],
                        "original": value["original"], "mp4": value["mp4"],
                        "gif": value.get("gif")}
                  for key, value in manifest["media"]["items"].items()},
        "manual_review": "manual-review.md",
        "browser_playback": "playback-report.json",
        "charts": manifest["charts"],
    }
    with (run / "acceptance.json").open("x", encoding="utf-8") as output:
        json.dump(acceptance, output, ensure_ascii=False, indent=2)
        output.write("\n")
    manifest["artifact_files"] = [
        {"path": str(file.relative_to(run)), "size_bytes": file.stat().st_size,
         "sha256": sha256(file)}
        for file in sorted(run.rglob("*"))
        if file.is_file() and file != manifest_path and "packages" not in file.relative_to(run).parts
    ]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    return {"run": run.name, "charts": len(artifacts), "database_sha256": checksum}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    args = parser.parse_args()
    print(json.dumps(finalize(args.run), ensure_ascii=False))


if __name__ == "__main__":
    main()
