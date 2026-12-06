#!/usr/bin/env python3
"""Create a continuity-locked Shorts blueprint and per-shot voice tracks."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
AUDIO = WORK / "audio"
RAW_BASE = os.getenv("RAW_CONTENT_BASE", "https://raw.githubusercontent.com/Alpha2244/viral-roblox-factory/main")


def fetch_json(name: str, fallback: object) -> object:
    """Fetch corpus assets first; fall back to a checked-in file, then safe defaults."""
    url = os.getenv(name.upper().replace(".JSON", "_URL"), f"{RAW_BASE}/{name}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "roblox-shorts-generator/1.0"})
        with urllib.request.urlopen(req, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
            if isinstance(data, (dict, list)):
                return data
    except Exception as exc:
        print(f"[director] remote {name} unavailable: {exc}", file=sys.stderr)
    try:
        data = json.loads((ROOT / name).read_text(encoding="utf-8"))
        if isinstance(data, (dict, list)):
            return data
    except Exception as exc:
        print(f"[director] local {name} unavailable: {exc}", file=sys.stderr)
    return fallback


def gemini(prompt: str) -> object:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    errors = []
    for model in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
        try:
            body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                               "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}}).encode()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(key)}"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=90) as response:
                result = json.loads(response.read().decode())
            text = result["candidates"][0]["content"]["parts"][0]["text"]
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                raise ValueError("Gemini returned no JSON object")
            return json.loads(match.group(0))
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise RuntimeError("; ".join(errors))


def pollinations_json(prompt: str) -> object:
    url = "https://text.pollinations.ai/" + urllib.parse.quote(prompt, safe="") + "?json=true"
    req = urllib.request.Request(url, headers={"User-Agent": "roblox-shorts-generator/1.0"})
    with urllib.request.urlopen(req, timeout=90) as response:
        text = response.read().decode("utf-8")
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "choices" in data:
            text = data["choices"][0]["message"]["content"]
        elif isinstance(data, dict) and "text" in data:
            text = data["text"]
        elif isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("Pollinations returned no JSON object")
    return json.loads(match.group(0))


def local_blueprint(corpus: object, bible: object) -> dict:
    topic = "I found a secret Roblox base"
    if isinstance(corpus, dict):
        entries = corpus.get("scripts") or corpus.get("ideas") or corpus.get("stories")
        if isinstance(entries, list) and entries:
            item = entries[int(time.time()) % len(entries)]
            topic = str(item.get("title") or item.get("hook") or item)[:160] if isinstance(item, dict) else str(item)[:160]
    outfit = "bright cyan hoodie, purple cap, black Roblox-style pants, same outfit in every shot"
    location = "colorful Roblox block-world factory, same connected factory set"
    if isinstance(bible, dict):
        outfit = str(bible.get("character_outfit") or bible.get("outfit") or outfit)
        location = str(bible.get("location") or bible.get("world") or location)
    beats = [
        ("A weird alarm reveals a tiny hidden door", "I heard a strange alarm behind the factory wall."),
        ("The door opens into a secret conveyor", "And there was a conveyor hiding inside!"),
        ("A golden block rolls past the hero", "Then a golden block rolled right toward me."),
        ("The hero jumps onto the moving belt", "I jumped on before it disappeared."),
        ("The belt carries the hero downstairs", "It carried me below the whole factory."),
        ("A huge machine starts by itself", "The giant machine suddenly turned on."),
        ("Colorful blocks pour from the machine", "Blocks were pouring out everywhere."),
        ("One block has a glowing button", "But one block had a button on it."),
        ("The hero presses the glowing button", "I pressed it, and the floor started shaking."),
        ("A wall slides open to a bright room", "A secret room opened behind the machine!"),
        ("The room is packed with silly pets", "It was full of the funniest little pets."),
        ("A tiny pet rides on the hero's shoulder", "One tiny pet picked me as its owner."),
        ("The alarm returns and the door begins closing", "Wait—the alarm is back and the door is closing!"),
        ("The hero races back along the conveyor", "I sprinted back before it shut."),
        ("The hero reaches the factory just in time", "Made it! Nobody even saw me leave."),
        ("The hero gives a playful wink to camera", "Would you explore this secret factory?"),
    ]
    shots = []
    for i, (visual, narration) in enumerate(beats, 1):
        shots.append({"id": f"{i:02d}", "scene_id": "factory-secret", "continuity": "SAME_SCENE" if i <= 4 or i >= 13 else "NEW_SCENE" if i == 5 else "SAME_SCENE",
                      "location": location if i < 5 or i > 12 else "connected underground factory room, matching block-world style",
                      "character_outfit": outfit, "visual_prompt": f"Vertical 9:16 polished Roblox/Craftee-style 3D scene: {visual}. {outfit}. {location}. Consistent hero, colorful cinematic lighting, no text, no watermark.",
                      "narration": narration, "use_ai_video": i in (3, 6, 9, 13)})
    return {"title": topic, "aspect_ratio": "9:16", "shots": shots}


def normalize_blueprint(candidate: object, corpus: object, bible: object) -> dict:
    shots = candidate.get("shots") if isinstance(candidate, dict) else None
    if not isinstance(shots, list) or not 14 <= len(shots) <= 18:
        raise ValueError("Blueprint must contain 14–18 shots")
    local = local_blueprint(corpus, bible)
    default_outfit = local["shots"][0]["character_outfit"]
    default_location = local["shots"][0]["location"]
    clean = []
    locked_outfit = str(shots[0].get("character_outfit") or default_outfit) if isinstance(shots[0], dict) else default_outfit
    prior_scene = None
    for i, raw in enumerate(shots, 1):
        if not isinstance(raw, dict):
            raise ValueError("Invalid shot entry")
        visual = str(raw.get("visual_prompt") or raw.get("visual") or "A funny colorful Roblox factory moment")[:1200]
        narration = str(raw.get("narration") or raw.get("voiceover") or "Look what I found!")[:500]
        scene_id = str(raw.get("scene_id") or f"scene-{i:02d}")[:80]
        continuity = str(raw.get("continuity") or ("SAME_SCENE" if scene_id == prior_scene else "NEW_SCENE")).upper()
        if continuity not in ("SAME_SCENE", "NEW_SCENE"):
            continuity = "SAME_SCENE" if scene_id == prior_scene else "NEW_SCENE"
        # Outfit is deliberately locked across every shot to prevent character drift.
        clean.append({"id": f"{i:02d}", "scene_id": scene_id, "continuity": continuity,
                      "location": str(raw.get("location") or default_location)[:240],
                      "character_outfit": locked_outfit,
                      "visual_prompt": f"{visual}. Maintain identical hero and locked outfit: {locked_outfit}. Vertical 9:16, Roblox/Craftee-inspired blocky 3D, no text, no watermark.",
                      "narration": narration,
                      "use_ai_video": bool(raw.get("use_ai_video", False)), "duration_seconds": 0.0})
        prior_scene = scene_id
    return {"title": str(candidate.get("title") or "Roblox Secret Factory")[:160], "aspect_ratio": "9:16", "shots": clean}


def probe_duration(path: Path) -> float:
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)], capture_output=True, text=True, timeout=20, check=True)
        return max(1.0, float(result.stdout.strip()))
    except Exception:
        return 3.0


def synthesize(text: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    key, voice = os.getenv("ELEVENLABS_API_KEY", "").strip(), os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    if key and voice:
        try:
            body = json.dumps({"text": text, "model_id": "eleven_multilingual_v2", "voice_settings": {"stability": 0.48, "similarity_boost": 0.75}}).encode()
            req = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{urllib.parse.quote(voice)}", data=body,
                                         headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as response:
                target.write_bytes(response.read())
            if target.stat().st_size > 1000:
                return
        except Exception as exc:
            print(f"[director] ElevenLabs fallback: {exc}", file=sys.stderr)
    try:
        subprocess.run([sys.executable, "-m", "edge_tts", "--text", text, "--voice", os.getenv("EDGE_TTS_VOICE", "en-US-JennyNeural"), "--write-media", str(target)], check=True, timeout=60, capture_output=True)
        if target.exists() and target.stat().st_size > 1000:
            return
    except Exception as exc:
        print(f"[director] edge-tts fallback: {exc}", file=sys.stderr)
    try:
        from gtts import gTTS  # type: ignore
        gTTS(text=text, lang="en").save(str(target))
        if target.exists() and target.stat().st_size > 1000:
            return
    except Exception as exc:
        print(f"[director] gTTS fallback: {exc}", file=sys.stderr)
    duration = max(2.0, min(8.0, len(text.split()) / 2.5))
    silent = target.with_suffix(".wav")
    try:
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", str(duration), str(silent)], check=True, capture_output=True, timeout=30)
        # Use the silent WAV directly; worker/assembler support both formats.
    except Exception:
        silent.write_bytes(b"")
    target.with_suffix(".audio_path").write_text(silent.name, encoding="utf-8")


def main() -> None:
    WORK.mkdir(exist_ok=True)
    AUDIO.mkdir(parents=True, exist_ok=True)
    corpus = fetch_json("master_script_corpus.json", {"ideas": ["A hidden Roblox factory secret"]})
    bible = fetch_json("visual_bible.json", {})
    prompt = ("Create a viral, family-friendly Roblox/Craftee-inspired vertical 9:16 short blueprint as strict JSON. "
              "Return {title,shots:[{scene_id,continuity,location,character_outfit,visual_prompt,narration,use_ai_video}]}. "
              "Use 14 to 18 shots, strong 1-second hook, escalating visual jokes, clear ending/payoff. Keep the exact same named hero and outfit in every shot. "
              "Use SAME_SCENE when the camera remains in the same location and NEW_SCENE only for a real location change; preserve spatial continuity. "
              "Boolean use_ai_video on a few action shots only. Narration short, speakable, original, no copyrighted character names.\n"
              f"Script corpus: {json.dumps(corpus)[:12000]}\nVisual bible: {json.dumps(bible)[:8000]}")
    try:
        result = gemini(prompt)
    except Exception as exc:
        print(f"[director] Gemini unavailable; trying Pollinations: {exc}", file=sys.stderr)
        try:
            result = pollinations_json(prompt)
        except Exception as poll_exc:
            print(f"[director] Pollinations unavailable; using local blueprint: {poll_exc}", file=sys.stderr)
            result = local_blueprint(corpus, bible)
    try:
        blueprint = normalize_blueprint(result, corpus, bible)
    except Exception as exc:
        print(f"[director] invalid generated blueprint; using local fallback: {exc}", file=sys.stderr)
        blueprint = normalize_blueprint(local_blueprint(corpus, bible), corpus, bible)
    for shot in blueprint["shots"]:
        target = AUDIO / f"shot_{shot['id']}.mp3"
        synthesize(shot["narration"], target)
        marker = target.with_suffix(".audio_path")
        actual = AUDIO / marker.read_text().strip() if marker.exists() else target
        shot["audio_file"] = str(actual.relative_to(ROOT))
        shot["duration_seconds"] = round(probe_duration(actual), 3) if actual.exists() and actual.stat().st_size else max(2.0, len(shot["narration"].split()) / 2.5)
    output = WORK / "blueprint.json"
    output.write_text(json.dumps(blueprint, indent=2, ensure_ascii=False), encoding="utf-8")
    ids = json.dumps([shot["id"] for shot in blueprint["shots"]], separators=(",", ":"))
    github_output = os.getenv("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as handle:
            handle.write(f"shot_ids={ids}\n")
    print(f"Created {len(blueprint['shots'])} shots: {ids}")


if __name__ == "__main__":
    main()
