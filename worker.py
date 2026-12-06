#!/usr/bin/env python3
"""Generate one image/video shot; every hosted generation path has a local fallback."""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"


def run(cmd: list[str], timeout: int = 300) -> bool:
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        return True
    except Exception as exc:
        print(f"[worker] command failed ({cmd[0]}): {exc}", file=sys.stderr)
        return False


def image_valid(path: Path) -> bool:
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            im.verify()
        return path.exists() and path.stat().st_size > 1000
    except Exception:
        return False


def hf_image(prompt: str, target: Path) -> bool:
    """Try direct Hugging Face model routes with rotating HF tokens."""
    tokens = [x.strip() for x in os.getenv("HF_TOKENS", "").split(",") if x.strip()]
    if not tokens:
        return False
    try:
        import requests  # type: ignore
        start = int(os.getenv("GITHUB_RUN_NUMBER", "0")) % len(tokens)
        random.Random(os.getenv("GITHUB_RUN_ID", "local")).shuffle(tokens)
        tokens = tokens[start:] + tokens[:start]
        endpoints = (
            ("black-forest-labs/FLUX.1-schnell", "https://huggingface.co/black-forest-labs/FLUX.1-schnell"),
            ("stabilityai/stable-diffusion-xl-base-1.0", "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0"),
        )
        for model, endpoint in endpoints:
            for token in tokens:
                try:
                    response = requests.post(endpoint, headers={"Authorization": f"Bearer {token}", "Accept": "image/png"},
                                             json={"inputs": prompt, "parameters": {"width": 576, "height": 1024}}, timeout=120)
                    if response.ok and response.headers.get("content-type", "").startswith("image/"):
                        target.write_bytes(response.content)
                        if image_valid(target):
                            return True
                    else:
                        print(f"[worker] HF {model} direct endpoint returned {response.status_code}", file=sys.stderr)
                except Exception as exc:
                    print(f"[worker] HF {model} token attempt failed: {exc}", file=sys.stderr)
    except Exception as exc:
        print(f"[worker] requests/HF unavailable: {exc}", file=sys.stderr)
    return False


def pollinations_image(prompt: str, target: Path) -> bool:
    url = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt, safe="") + "?width=576&height=1024&nologo=true"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "roblox-shorts-generator/1.0"})
        with urllib.request.urlopen(req, timeout=120) as response:
            data = response.read()
        if len(data) > 1000:
            target.write_bytes(data)
            if image_valid(target):
                return True
    except Exception as exc:
        print(f"[worker] Pollinations image fallback: {exc}", file=sys.stderr)
    return False


def pillow_image(prompt: str, target: Path, shot_id: str) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
        seed = sum(ord(c) for c in prompt + shot_id)
        rng = random.Random(seed)
        colors = [(22, 126, 201), (113, 48, 177), (18, 147, 103), (216, 112, 34)]
        im = Image.new("RGB", (576, 1024), colors[seed % len(colors)])
        draw = ImageDraw.Draw(im)
        for _ in range(10):
            x, y = rng.randrange(-80, 576), rng.randrange(120, 1000)
            color = (rng.randrange(80, 255), rng.randrange(80, 255), rng.randrange(80, 255))
            draw.rectangle((x, y, x + rng.randrange(60, 180), y + rng.randrange(50, 150)), fill=color, outline="white", width=4)
        cx = 288
        draw.rectangle((cx-60, 380, cx+60, 500), fill=(255, 197, 50), outline="white", width=5)
        draw.rectangle((cx-80, 505, cx+80, 720), fill=(20, 220, 230), outline="white", width=5)
        draw.rectangle((cx-78, 720, cx-10, 880), fill=(40, 35, 75))
        draw.rectangle((cx+10, 720, cx+78, 880), fill=(40, 35, 75))
        draw.ellipse((cx-35, 425, cx-15, 445), fill="black")
        draw.ellipse((cx+15, 425, cx+35, 445), fill="black")
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
        except Exception:
            font = ImageFont.load_default()
        draw.rounded_rectangle((24, 35, 552, 125), radius=18, fill=(0, 0, 0))
        draw.text((40, 60), "ROBLOX FACTORY", font=font, fill=(255, 220, 0))
        im.save(target, format="PNG")
        return image_valid(target)
    except Exception as exc:
        print(f"[worker] Pillow fallback unavailable: {exc}", file=sys.stderr)
        return False


def generate_image(shot: dict, target: Path) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    prompt = shot["visual_prompt"]
    if hf_image(prompt, target):
        return True
    if pollinations_image(prompt, target):
        return True
    return pillow_image(prompt, target, str(shot["id"]))


def animate_with_gradio(shot: dict, image: Path, output: Path, duration: float) -> bool:
    try:
        from gradio_client import Client, handle_file  # type: ignore
    except Exception as exc:
        print(f"[worker] gradio_client unavailable: {exc}", file=sys.stderr)
        return False
    for model in ("Lightricks/ltx-video-distilled", "Lightricks/LTX-Video"):
        try:
            client = Client(model, verbose=False)
            result = client.predict(prompt=shot["visual_prompt"], image=handle_file(str(image)),
                                    video_length=min(5, max(2, int(round(duration)))), api_name="/generate")
            candidate = result[0] if isinstance(result, (list, tuple)) else result
            if isinstance(candidate, dict):
                candidate = candidate.get("video") or candidate.get("path")
            path = Path(str(candidate)) if candidate else None
            if path and path.exists() and path.stat().st_size > 1000:
                shutil.copyfile(path, output)
                return True
        except Exception as exc:
            print(f"[worker] Gradio {model} fallback: {exc}", file=sys.stderr)
    return False


def audio_source(shot: dict) -> Path | None:
    path = ROOT / shot.get("audio_file", "")
    if path.exists() and path.stat().st_size:
        return path
    wav = path.with_suffix(".wav")
    return wav if wav.exists() and wav.stat().st_size else None


def build_clip(shot: dict, image: Path, target: Path) -> bool:
    if not image.exists() or image.stat().st_size <= 1000 or not image_valid(image):
        raise RuntimeError(f"Input PNG is missing, invalid, or <=1000 bytes: {image}")
    duration = max(1.0, min(15.0, float(shot.get("duration_seconds") or 3.0)))
    audio = audio_source(shot)
    tmp_video = target.with_name(target.stem + ".video.mp4")
    tmp_video.parent.mkdir(parents=True, exist_ok=True)
    generated = False
    if shot.get("use_ai_video"):
        generated = animate_with_gradio(shot, image, tmp_video, duration)
    if not generated:
        # 2.5D zoompan fallback; the image was validated immediately above.
        vf = ("scale=1152:2048,"
              "zoompan=z='min(zoom+0.0015,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=150:s=576x1024:fps=25")
        if not run(["ffmpeg", "-y", "-loop", "1", "-i", str(image), "-vf", vf, "-t", str(duration),
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(tmp_video)], timeout=180):
            return False
    if audio:
        cmd = ["ffmpeg", "-y", "-i", str(tmp_video), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
               "-t", str(duration), "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(target)]
        if not run(cmd, timeout=120):
            # Keep the valid motion video if audio decoding/muxing is unavailable.
            shutil.copyfile(tmp_video, target)
    else:
        shutil.copyfile(tmp_video, target)
    tmp_video.unlink(missing_ok=True)
    return target.exists() and target.stat().st_size > 1000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shot-id", default=os.getenv("SHOT_ID"))
    args = parser.parse_args()
    if not args.shot_id:
        parser.error("--shot-id is required")
    blueprint_path = WORK / "blueprint.json"
    if not blueprint_path.exists():
        raise SystemExit("work/blueprint.json missing; download the director artifact first")
    blueprint = json.loads(blueprint_path.read_text(encoding="utf-8"))
    shot = next((s for s in blueprint["shots"] if str(s["id"]) == str(args.shot_id)), None)
    if shot is None:
        raise SystemExit(f"shot {args.shot_id} not found in blueprint")
    images = WORK / "images"
    images.mkdir(parents=True, exist_ok=True)
    image = images / f"shot_{shot['id']}.png"
    if not generate_image(shot, image):
        raise SystemExit("All image backends failed, including Pillow fallback")
    if not image.exists() or image.stat().st_size <= 1000:
        raise SystemExit(f"Generated PNG is missing or <=1000 bytes: {image}")
    output = WORK / "shots" / f"final_{shot['id']}.mp4"
    if not build_clip(shot, image, output):
        raise SystemExit("Could not produce a valid shot clip")
    print(f"Created {output}")


if __name__ == "__main__":
    main()
