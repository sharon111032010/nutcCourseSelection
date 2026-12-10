"""Play delivered videos to completion in Chromium; inspect animated GIF frames.

Run: uv run --offline --no-sync python -m report_tools.playback_review artifacts/final-report/RUN_ID
Requires previously installed Python Playwright, matching Chromium and ffprobe.
Creates playback-report.json only if it does not already exist. The reviewer must
also inspect screenshots/key frames and complete manual-review.md separately.
"""

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def gif_details(file):
    output = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_entries", "stream=width,height,duration,nb_read_frames",
         "-of", "json", str(file)], text=True)
    stream = json.loads(output)["streams"][0]
    if int(stream["nb_read_frames"]) < 2:
        raise ValueError(f"not an animated GIF: {file}")
    return stream


def review(run):
    run = Path(run).resolve(strict=True)
    if run.parent != ROOT / "artifacts/final-report":
        raise ValueError("run must be a direct child of artifacts/final-report")
    report_file = run / "playback-report.json"
    if report_file.exists():
        raise FileExistsError(report_file)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    items = manifest["media"]["items"]
    if not {"full-backup", "planner", "history", "analysis"}.issubset(items):
        raise ValueError("required media is missing")
    records = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            for name, entry in sorted(items.items()):
                video = run / entry["mp4"]
                if not video.is_file():
                    raise FileNotFoundError(video)
                page.goto(video.as_uri(), wait_until="domcontentloaded")
                properties = page.evaluate(
                    """async () => {
                      const media = document.querySelector('video');
                      if (!media) throw new Error('browser video player missing');
                      await media.play();
                      return {duration: media.duration, width: media.videoWidth,
                              height: media.videoHeight};
                    }""")
                page.wait_for_function(
                    "() => document.querySelector('video')?.ended === true",
                    timeout=int((properties["duration"] + 25) * 1000))
                ended = page.locator("video").evaluate("(v) => v.ended && v.currentTime >= v.duration - .2")
                if not ended:
                    raise ValueError(f"browser did not play to end: {video}")
                item = {"file": str(video.relative_to(run)),
                        "browser_played_to_end": True, **properties}
                if entry.get("gif"):
                    gif = run / entry["gif"]
                    item["gif"] = str(gif.relative_to(run))
                    item["gif_frames"] = gif_details(gif)
                records.append(item)
        finally:
            browser.close()
    report = {"run_id": run.name, "reviewed_at": datetime.now(timezone.utc).isoformat(),
              "method": "Chromium HTML5 media playback to ended, ffprobe animated GIF count",
              "media": records}
    with report_file.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    args = parser.parse_args()
    result = review(args.run)
    print(json.dumps({"run_id": result["run_id"], "played": len(result["media"])},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
