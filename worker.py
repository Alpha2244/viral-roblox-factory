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
from typing import Any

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


def hf_tokens() -> list[str]:
    tokens = [x.strip() for x in os.getenv("HF_TOKENS", "").split(",") if x.strip()]
    single = os.getenv("HF_TOKEN", "").strip()
    if single and single not in tokens:
        tokens.insert(0, single)
    if tokens:
        start = int(os.getenv("GITHUB_RUN_NUMBER", "0")) % len(tokens)
        random.Random(os.getenv("GITHUB_RUN_ID", "local")).shuffle(tokens)
        tokens = tokens[start:] + tokens[:start]
    return tokens


def hf_image(prompt: str, target: Path) -> bool:
    """Try direct Hugging Face model routes with rotating HF tokens."""
    tokens = hf_tokens()
    if not tokens:
        return False
    try:
        import requests  # type: ignore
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


def _save_video_result(result: Any, output: Path) -> bool:
    """Normalize common InferenceClient/Gradio video return values to a file."""
    if isinstance(result, (bytes, bytearray)):
        output.write_bytes(bytes(result))
    elif isinstance(result, dict):
        candidate = result.get("video") or result.get("path") or result.get("video_path")
        return _save_video_result(candidate, output) if candidate is not None else False
    elif isinstance(result, (list, tuple)):
        for item in result:
            if _save_video_result(item, output):
                return True
        return False
    elif isinstance(result, (str, Path)):
        source = Path(result)
        if source.exists() and source.is_file():
            shutil.copyfile(source, output)
        else:
            return False
    elif hasattr(result, "read"):
        output.write_bytes(result.read())
    else:
        return False
    return output.exists() and output.stat().st_size > 1000


def _tier_one_video(image_bytes: bytes, prompt: str, output: Path, token: str) -> list[str]:
    errors = []
    try:
        from huggingface_hub import InferenceClient  # type: ignore
    except Exception as exc:
        return [f"huggingface_hub unavailable: {exc}"]
    for model in ("Lightricks/LTX-Video", "Wan-AI/Wan2.1-I2V-14B-480P"):
        try:
            client = InferenceClient(token=token)
            result = client.image_to_video(image_bytes, prompt=prompt, model=model)
            if _save_video_result(result, output):
                return []
            errors.append(f"{model}: image_to_video returned no usable video")
        except Exception as exc:
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
    return errors


def _endpoint_specs(api: Any) -> list[tuple[str, list[Any]]]:
    """Extract endpoint names and ordered parameter metadata from Gradio API schemas."""
    found: list[tuple[str, list[Any]]] = []
    seen: set[tuple[str, int]] = set()

    def walk(node: Any, inherited_name: str = "") -> None:
        if isinstance(node, dict):
            name = str(node.get("api_name") or node.get("api_name_") or node.get("name") or node.get("endpoint") or inherited_name)
            params = node.get("parameters") or node.get("params") or node.get("inputs")
            if isinstance(params, list):
                key = (name, id(params))
                if key not in seen:
                    seen.add(key)
                    found.append((name, params))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value, str(key) if str(key).startswith("/") else name or str(key))
        elif isinstance(node, list):
            for item in node:
                walk(item, inherited_name)
    walk(api)
    return found


def _gradio_args(params: list[Any], image_ref: Any, prompt: str) -> list[Any] | None:
    args = []
    text_used = False
    image_used = False
    for index, param in enumerate(params):
        if not isinstance(param, dict):
            return None
        name = str(param.get("parameter_name") or param.get("name") or param.get("label") or "").lower()
        metadata = param.get("parameter_type") or param.get("type") or {}
        type_name = str(metadata.get("type") if isinstance(metadata, dict) else metadata).lower()
        default_present = param.get("parameter_has_default", "parameter_default" in param or "default" in param)
        default = param.get("parameter_default", param.get("default"))
        if any(word in name for word in ("image", "photo", "frame", "picture")) or "image" in type_name or "file" in type_name:
            args.append(image_ref)
            image_used = True
        elif any(word in name for word in ("prompt", "text", "description")) or "str" in type_name or "text" in type_name:
            args.append(prompt)
            text_used = True
        elif default_present:
            args.append(default)
        elif "bool" in type_name:
            args.append(False)
        elif "int" in type_name or "float" in type_name or "number" in type_name:
            args.append(3 if "duration" in name or "length" in name else 25 if "fps" in name else 0)
        elif not image_used:
            args.append(image_ref)
            image_used = True
        elif not text_used:
            args.append(prompt)
            text_used = True
        else:
            # Can't safely satisfy an unknown required input from this schema.
            return None
    return args if image_used else None


def _tier_two_video(image: Path, prompt: str, output: Path, token: str) -> list[str]:
    errors = []
    try:
        from gradio_client import Client, handle_file  # type: ignore
    except Exception as exc:
        return [f"gradio_client unavailable: {exc}"]
    for space in ("Wan-AI/Wan2.1-I2V-14B-480P", "Lightricks/LTX-Video"):
        try:
            try:
                client = Client(space, token=token, verbose=False)
            except TypeError:
                # Current gradio_client names this credential argument hf_token.
                client = Client(space, hf_token=token, verbose=False)
            api = client.view_api(return_format="dict")
            specs = _endpoint_specs(api)
            if not specs:
                raise RuntimeError("view_api returned no endpoint parameter schemas")
            image_ref = handle_file(str(image))
            endpoint_errors = []
            for api_name, params in specs:
                args = _gradio_args(params, image_ref, prompt)
                if args is None:
                    continue
                try:
                    result = client.predict(*args, api_name=api_name or None)
                    if _save_video_result(result, output):
                        return []
                    endpoint_errors.append(f"endpoint {api_name or '<default>'} returned no usable video")
                except Exception as exc:
                    endpoint_errors.append(f"endpoint {api_name or '<default>'}: {type(exc).__name__}: {exc}")
            raise RuntimeError("; ".join(endpoint_errors) if endpoint_errors else "no compatible image-conditioned endpoint")
        except Exception as exc:
            errors.append(f"{space}: {type(exc).__name__}: {exc}")
    return errors


def generate_ai_video(shot: dict, image: Path, output: Path) -> tuple[bool, str]:
    """Try authenticated inference first, then dynamically inspected Gradio Spaces."""
    errors = []
    try:
        image_bytes = image.read_bytes()
    except Exception as exc:
        return False, f"Unable to read input image {image}: {type(exc).__name__}: {exc}"
    tokens = hf_tokens()
    if not tokens:
        errors.append("No HF_TOKEN/HF_TOKENS credential configured")
    for token in tokens:
        tier_one_errors = _tier_one_video(image_bytes, shot["visual_prompt"], output, token)
        if output.exists() and output.stat().st_size > 1000:
            return True, ""
        errors.extend(tier_one_errors)
        tier_two_errors = _tier_two_video(image, shot["visual_prompt"], output, token)
        if output.exists() and output.stat().st_size > 1000:
            return True, ""
        errors.extend(tier_two_errors)
    return False, " | ".join(errors) if errors else "No AI video backend returned a valid video"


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
    ai_error = ""
    if shot.get("use_ai_video"):
        generated, ai_error = generate_ai_video(shot, image, tmp_video)
    if not generated:
        if shot.get("use_ai_video"):
            print(f"[AI Video Fallback Reason]: {ai_error}", file=sys.stderr)
        vf = ("scale=1152:2048,"
              "zoompan=z='min(zoom+0.0015,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=150:s=576x1024:fps=25")
        if not run(["ffmpeg", "-y", "-loop", "1", "-i", str(image), "-vf", vf, "-t", str(duration),
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(tmp_video)], timeout=240):
            return False
    if audio:
        cmd = ["ffmpeg", "-y", "-i", str(tmp_video), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
               "-t", str(duration), "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(target)]
        if not run(cmd, timeout=120):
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
