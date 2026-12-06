#!/usr/bin/env python3
"""Assemble portrait shot clips, generate two-word captions, and render a final short."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
SHOTS = WORK / "shots"
VIDEOS = ROOT / "videos"


def command(args: list[str], timeout: int = 900) -> bool:
    try:
        subprocess.run(args, check=True, capture_output=True, timeout=timeout)
        return True
    except Exception as exc:
        print(f"[assembler] {args[0]} failed: {exc}", file=sys.stderr)
        return False


def probe(path: Path) -> float:
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)], capture_output=True, text=True, check=True, timeout=20)
        return max(0.1, float(result.stdout.strip()))
    except Exception:
        return 3.0


def srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def captions(blueprint: dict, ordered: list[Path], target: Path) -> None:
    lines, index, cursor = [], 1, 0.0
    for shot, clip in zip(blueprint["shots"], ordered):
        words = re.findall(r"\S+", str(shot.get("narration", "")))
        if not words:
            cursor += probe(clip)
            continue
        duration = probe(clip)
        groups = [words[i:i + 2] for i in range(0, len(words), 2)]
        span = duration / max(1, len(groups))
        for i, group in enumerate(groups):
            start, end = cursor + i * span, cursor + (i + 1) * span
            text = " ".join(group).replace("--", "—").replace("&", "and")
            lines.extend([str(index), f"{srt_time(start)} --> {srt_time(end)}", text, ""])
            index += 1
        cursor += duration
    target.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    blueprint_path = WORK / "blueprint.json"
    if not blueprint_path.exists():
        raise SystemExit("work/blueprint.json is missing")
    blueprint = json.loads(blueprint_path.read_text(encoding="utf-8"))
    ordered = [SHOTS / f"final_{shot['id']}.mp4" for shot in blueprint["shots"]]
    missing = [str(p) for p in ordered if not p.exists() or p.stat().st_size < 1000]
    if missing:
        raise SystemExit("Missing shot clips: " + ", ".join(missing))
    VIDEOS.mkdir(parents=True, exist_ok=True)
    concat_file = WORK / "concat.txt"
    concat_file.write_text("\n".join("file '" + str(p.resolve()).replace("'", "'\\''") + "'" for p in ordered) + "\n", encoding="utf-8")
    clean = WORK / "clean.mp4"
    if not command(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", "-movflags", "+faststart", str(clean)]):
        # Re-encode concat fallback handles mismatched clip encoders/parameters.
        if not command(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-vf", "scale=576:1024:force_original_aspect_ratio=decrease,pad=576:1024:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(clean)]):
            raise SystemExit("Both stream-copy and re-encoded concatenation failed")
    srt = WORK / "captions.srt"
    captions(blueprint, ordered, srt)
    title = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(blueprint.get("title", "roblox_short"))).strip("_")[:60] or "roblox_short"
    output = VIDEOS / f"{title}.mp4"
    # Burn bold yellow, centered two-word captions; if subtitles/filter support is absent, publish clean video.
    escaped = str(srt.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    style = "FontName=DejaVu Sans,FontSize=23,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=1,Bold=1,Alignment=2,MarginV=105"
    if not command(["ffmpeg", "-y", "-i", str(clean), "-vf", f"subtitles='{escaped}':force_style='{style}'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "copy", "-movflags", "+faststart", str(output)]):
        clean_output = VIDEOS / f"{title}_clean.mp4"
        if not command(["ffmpeg", "-y", "-i", str(clean), "-c", "copy", "-movflags", "+faststart", str(clean_output)]):
            raise SystemExit("Caption burn and clean-copy fallback both failed")
        output = clean_output
    print(f"Final video: {output}")


if __name__ == "__main__":
    main()
