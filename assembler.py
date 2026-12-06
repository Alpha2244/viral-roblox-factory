#!/usr/bin/env python3
"""Stage 3 - fit each AI clip to its voiceover, concat, burn word-by-word captions, save to videos/.
Never makes still-image/zoompan fallbacks: missing clips are covered by reversing a neighbouring REAL clip."""
import datetime, json, os, pathlib, re, shutil, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT / "work"
SEG = WORK / "segments"
VIDEOS = ROOT / "videos"
OUT_W, OUT_H, FPS = 720, 1280, 30
MARGIN_V = int(os.getenv("CAPTION_MARGIN_V", "85"))
FONT = os.getenv("CAPTION_FONT", "DejaVu Sans")


def log(*a):
    print("[assembler]", *a, flush=True)


def run(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])
    return r


def dur(p):
    try:
        return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=nw=1:nk=1", str(p)], 30).stdout.strip())
    except Exception:
        return 0.0


def find_clips():
    clips = {}
    for p in (WORK / "kaggle_out").rglob("shot_*.mp4"):
        m = re.search(r"shot_(\d+)", p.name)
        if m and dur(p) > 0.3:
            clips[int(m.group(1))] = p
    return clips


def make_segment(shot, clip, reverse):
    out = SEG / f"seg_{shot['id']:02d}.mp4"
    d = max(1.0, float(shot["duration"]))
    cd = max(0.3, dur(clip))
    f = min(max(d / cd, 1.0), 1.6)  # slow down a short clip up to 1.6x, then hold last frame for the rest
    vf = ("reverse," if reverse else "") + (
        f"setpts=PTS*{f:.3f},scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={OUT_W}:{OUT_H},fps={FPS},tpad=stop_mode=clone:stop_duration={d:.2f},trim=duration={d:.3f},"
        f"setpts=PTS-STARTPTS,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip)]
    audio = shot.get("audio_file")
    if audio and pathlib.Path(audio).exists():
        cmd += ["-i", audio, "-filter_complex", f"[0:v]{vf}[v];[1:a]aresample=44100,apad[a]"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-filter_complex", f"[0:v]{vf}[v];[1:a]anull[a]"]
    cmd += ["-map", "[v]", "-map", "[a]", "-t", f"{d:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-ac", "2", str(out)]
    run(cmd)
    return out


def ass_time(t):
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def build_ass(shots, path):
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {OUT_W}\nPlayResY: {OUT_H}\nWrapStyle: 2\n\n"
            "[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
            "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            f"Style: Pop,{FONT},74,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,7,2,2,40,40,{MARGIN_V},1\n\n"
            "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
    lines, t0, gi = [], 0.0, 0
    for s in shots:
        d = float(s["duration"])
        words = re.sub(r"[^\w' !?.,-]", "", s["narration"]).upper().split()
        groups, i = [], 0
        while i < len(words):
            if i + 1 < len(words) and len(words[i]) + len(words[i + 1]) <= 9:
                groups.append(" ".join(words[i:i + 2]))
                i += 2
            else:
                groups.append(words[i])
                i += 1
        weights = [len(g) + 2 for g in groups] or [1]
        tot, cur = sum(weights), t0
        for g, w in zip(groups, weights):
            seg = d * 0.96 * w / tot
            colour = "&H0000FFFF&" if gi % 2 == 0 else "&H00FFFFFF&"
            lines.append(f"Dialogue: 0,{ass_time(cur)},{ass_time(cur + seg)},Pop,,0,0,0,,"
                         f"{{\\c{colour}\\fscx70\\fscy70\\t(0,90,\\fscx100\\fscy100)}}{g}")
            cur += seg
            gi += 1
        t0 += d
    pathlib.Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def burn(src, ass, dst):
    enc = ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "copy",
           "-movflags", "+faststart"]
    a = str(ass).replace("\\", "/").replace(":", "\\:")
    for name, vf in (("ass", f"ass='{a}'"), ("subtitles", f"subtitles='{a}'")):
        try:
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", vf, *enc, str(dst)])
            log("captions burned via", name)
            return True
        except Exception as e:
            log(f"caption burn via {name} failed: {e}")
    shutil.copy(src, dst)
    log("WARNING: shipping WITHOUT captions")
    return False


def main():
    bp = json.loads((WORK / "blueprint.json").read_text(encoding="utf-8"))
    shots = bp["shots"]
    clips = find_clips()
    if not clips:
        log("no real AI clips found - refusing to publish a still-image video")
        sys.exit(1)
    log(f"{len(clips)}/{len(shots)} real clips available")
    shutil.rmtree(SEG, ignore_errors=True)
    SEG.mkdir(parents=True)
    segs, used, ids = [], [], sorted(clips)
    for s in shots:
        reverse, clip = False, clips.get(s["id"])
        if clip is None:  # cover the gap with the nearest real clip, played backwards
            near = min(ids, key=lambda i: abs(i - s["id"]))
            clip, reverse = clips[near], True
            log(f"shot {s['id']} missing -> reversed clip of shot {near}")
        try:
            segs.append(make_segment(s, clip, reverse))
            used.append(s)
        except Exception as e:
            log(f"shot {s['id']} segment failed, skipped: {e}")
    if len(segs) < 3:
        log("too few segments")
        sys.exit(1)
    lst = WORK / "concat.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    joined = WORK / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    ass = WORK / "captions.ass"
    build_ass(used, ass)
    final = WORK / "final.mp4"
    burn(joined, ass, final)
    VIDEOS.mkdir(exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9]+", "_", bp.get("title", "Roblox_Story")).strip("_")[:40] or "Roblox_Story"
    dest = VIDEOS / f"{datetime.datetime.utcnow():%Y%m%d_%H%M}_{safe}.mp4"
    shutil.copy(final, dest)
    log(f"DONE -> {dest} ({dur(dest):.1f}s)")


if __name__ == "__main__":
    main()
