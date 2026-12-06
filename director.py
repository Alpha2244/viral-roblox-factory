#!/usr/bin/env python3
"""Stage 1 - Showrunner.
Vault ingest -> LLM blueprint cascade -> voiceover cascade -> work/blueprint.json
Every external call is wrapped; the worst case is a built-in emergency blueprint + silent audio."""
import asyncio, datetime, json, math, os, pathlib, random, re, shutil, subprocess, sys, time
import requests

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT / "work"
AUDIO = WORK / "audio"
VIDEOS = ROOT / "videos"
for d in (WORK, AUDIO, VIDEOS):
    d.mkdir(parents=True, exist_ok=True)

VAULT_REPO = os.getenv("VAULT_REPO", "Alpha2244/craftee-reference-vault")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
# Names are configurable because model names change. Anything not listed is auto-discovered via ListModels.
GEMINI_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_MODELS", "gemini-3.8-flash,gemini-3.5-flash-lite,gemini-4-hydrogen").split(",") if m.strip()]
MAX_SHOTS = int(os.getenv("MAX_SHOTS") or 0)

STYLE = ("3D blocky Roblox voxel game render, chunky cube avatars, bright saturated colors, "
         "smooth plastic textures, game camera")
NEG = ("realistic human, photorealistic skin, anime, 2D flat illustration, cartoon drawing, "
       "text, watermark, blurry, distorted, static, low quality")


def log(*a):
    print("[director]", *a, flush=True)


# ---------------------------------------------------------------- vault
def _read_json(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def load_vault():
    out = {"corpus": None, "bible": None}
    names = {"corpus": "master_script_corpus.json", "bible": "visual_bible.json"}
    repo_dir = WORK / "vault_repo"
    try:
        shutil.rmtree(repo_dir, ignore_errors=True)
        subprocess.run(["git", "clone", "--depth", "1", f"https://github.com/{VAULT_REPO}.git", str(repo_dir)],
                       check=True, timeout=180, capture_output=True)
        for k, n in names.items():
            for p in (repo_dir / "vault" / n, repo_dir / n):
                if p.exists():
                    out[k] = _read_json(p)
                    break
        log("vault cloned:", {k: v is not None for k, v in out.items()})
    except Exception as e:
        log("vault clone failed:", e)
    for k, n in names.items():  # raw.githubusercontent fallback
        if out[k] is None:
            for branch in ("main", "master"):
                try:
                    r = requests.get(f"https://raw.githubusercontent.com/{VAULT_REPO}/{branch}/vault/{n}", timeout=60)
                    if r.status_code == 200:
                        out[k] = r.json()
                        log("vault raw fallback ok:", n)
                        break
                except Exception as e:
                    log("vault raw fallback failed:", n, e)
    return out


def digest(obj, budget):
    """Compact, schema-agnostic digest of a JSON blob (random sample so each run sees different examples)."""
    if obj is None:
        return "(unavailable)"
    try:
        if isinstance(obj, list):
            items = random.sample(obj, min(len(obj), 8))
        elif isinstance(obj, dict):
            keys = list(obj.keys())
            random.shuffle(keys)
            items = [{k: obj[k]} for k in keys[:8]]
        else:
            items = [obj]
        txt = "\n".join(json.dumps(i, ensure_ascii=False)[:budget // 6] for i in items)
        return txt[:budget]
    except Exception:
        return str(obj)[:budget]


def past_titles():
    return [p.stem.split("_", 2)[-1] for p in VIDEOS.glob("*.mp4")][-60:]


# ---------------------------------------------------------------- LLM cascade
def extract_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        s, e = text.find("{"), text.rfind("}")
        if s != -1 and e > s:
            return json.loads(text[s:e + 1])
        raise ValueError("no JSON in LLM reply")


def gemini_call(prompt, model):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.95, "responseMimeType": "application/json"}}
    for attempt in range(2):
        r = requests.post(url, params={"key": GEMINI_KEY}, json=body, timeout=150)
        if r.status_code == 429 and attempt == 0:
            time.sleep(25)
            continue
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def gemini_discover():
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         params={"key": GEMINI_KEY, "pageSize": 200}, timeout=30)
        r.raise_for_status()
        names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in m["name"]
                 and not any(x in m["name"] for x in ("image", "tts", "live", "audio", "thinking"))]
        return sorted(names, reverse=True)
    except Exception as e:
        log("model discovery failed:", e)
        return []


def pollinations_call(prompt):
    r = requests.post("https://text.pollinations.ai/openai", timeout=150, json={
        "model": "openai", "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def build_prompt(vault, avoid):
    return f"""You are the showrunner of a viral Roblox / Craftee-style vertical short (35-45 seconds total).
Copy the HOOK FORMULAS, FAST PACING and TWIST STRUCTURE shown in the reference material, but invent a NEW story.

REFERENCE SCRIPTS (sampled from a vault of ~70 viral reels):
{digest(vault.get('corpus'), 6000)}

VISUAL BIBLE:
{digest(vault.get('bible'), 3000)}

DO NOT reuse these past titles/topics: {json.dumps(avoid)}

Return ONLY one JSON object:
{{
 "title": "short catchy title, <= 6 words",
 "characters": [{{"name": "Noob", "look": "<=20 words: blocky avatar, hair, hoodie/outfit, colors"}}],
 "locations": {{"LOC1": "<=20 words blocky Roblox environment", "LOC2": "..."}},
 "shots": [
  {{"location": "LOC1", "characters": ["Noob"], "continuity": "NEW_SCENE or SAME_SCENE",
    "action": "<=25 words of visible MOVEMENT (running, jumping, reacting, facial expression)",
    "camera": "e.g. fast tracking shot / low angle / close-up", "narration": "4-8 punchy words, spoken in ~2 seconds"}}
 ]
}}
Rules: exactly 14-18 shots; shot 1 is a hook that creates a question in <3s; each narration ~1.5-3s spoken;
2-3 characters max; 2-4 locations; use SAME_SCENE only when the shot continues in the same place directly
after the previous shot; end on a twist or loop-back. Everything must be a 3D blocky Roblox/voxel game world
(no realistic humans, no anime, no 2D)."""


def normalize(raw):
    chars = {c["name"]: c["look"] for c in raw.get("characters", [])
             if isinstance(c, dict) and c.get("name") and c.get("look")}
    locs = {str(k): str(v) for k, v in (raw.get("locations") or {}).items()}
    src = raw.get("shots") or []
    if len(src) < 8 or not chars or not locs:
        raise ValueError("blueprint too thin")
    shots, prev = [], None
    for i, s in enumerate(src[:18]):
        loc = s.get("location") if s.get("location") in locs else (prev or next(iter(locs)))
        cont = "SAME_SCENE" if str(s.get("continuity", "")).upper().startswith("SAME") else "NEW_SCENE"
        if i == 0 or loc != prev:
            cont = "NEW_SCENE"
        names = [n for n in (s.get("characters") or []) if n in chars] or [next(iter(chars))]
        action = str(s.get("action", "")).strip() or "character runs forward, excited"
        cam = str(s.get("camera", "")).strip() or "tracking shot"
        who = " ".join(f"{n}: {chars[n]}." for n in names)
        prompt = f"{STYLE}. {action}. {who} Setting: {locs[loc]}. Camera: {cam}."
        keyframe = f"{STYLE}, {', '.join(chars[n] for n in names)}, {locs[loc]}, {cam}, game screenshot"
        shots.append({"id": i + 1, "location": loc, "continuity": cont, "characters": names,
                      "narration": str(s.get("narration", "")).strip() or "Wait for it.",
                      "final_prompt": prompt[:480], "keyframe_prompt": keyframe[:480]})
        prev = loc
    return {"title": re.sub(r"[^A-Za-z0-9 ]", "", str(raw.get("title", "Roblox Story")))[:48].strip() or "Roblox Story",
            "characters": chars, "locations": locs, "shots": shots}


EMERGENCY = [  # (narration, action, continuity)
    ("This noob found a secret door.", "noob avatar sprints toward a glowing door, wide eyes", "NEW_SCENE"),
    ("Nobody was supposed to open it.", "noob reaches out and slowly pushes the door, camera pushes in", "SAME_SCENE"),
    ("Inside? A giant golden obby.", "noob jumps through the door into a huge golden obstacle course", "NEW_SCENE"),
    ("He had ten seconds to finish.", "noob runs and leaps across floating platforms, panicked face", "SAME_SCENE"),
    ("The lava started rising fast.", "red lava rises quickly behind noob as he sprints", "SAME_SCENE"),
    ("A pro player appeared beside him.", "pro avatar in black hoodie lands next to noob, smirking", "NEW_SCENE"),
    ("Race me or lose your skin.", "pro avatar points at noob, noob gulps, determined look", "SAME_SCENE"),
    ("They both jumped at once.", "both avatars leap off a ledge side by side, camera tracks", "SAME_SCENE"),
    ("Noob slipped on a banana.", "noob slips on a cube banana and spins through the air", "SAME_SCENE"),
    ("But the banana was a trap.", "pro avatar steps on the banana and flies backwards, shocked", "SAME_SCENE"),
    ("Noob grabbed the final flag.", "noob grabs a glowing flag at the top of a tower, triumphant", "NEW_SCENE"),
    ("The flag turned him golden.", "noob transforms into a shining golden avatar, light burst", "SAME_SCENE"),
    ("Pro begged to be his friend.", "pro avatar kneels with clasped hands, noob laughing", "SAME_SCENE"),
    ("Noob said... try again tomorrow.", "noob winks at camera and teleports away in sparkles", "SAME_SCENE"),
]


def emergency_blueprint():
    raw = {"title": "Noob Golden Obby",
           "characters": [{"name": "Noob", "look": "blocky avatar, yellow skin, messy brown hair, blue shirt"},
                          {"name": "Pro", "look": "blocky avatar, black hoodie, silver spiky hair, red sunglasses"}],
           "locations": {"LOC1": "bright blocky Roblox baseplate with a glowing door", "LOC2": "golden floating obby over a lava sea",
                         "LOC3": "tall blocky tower top at sunset"},
           "shots": [{"location": "LOC1" if i < 2 else "LOC3" if i >= 10 else "LOC2",
                      "characters": ["Noob"] if i not in (5, 6, 7, 9, 12) else ["Noob", "Pro"],
                      "continuity": c, "action": a, "camera": "fast tracking shot", "narration": n}
                     for i, (n, a, c) in enumerate(EMERGENCY)]}
    return normalize(raw)


def make_blueprint(vault):
    prompt = build_prompt(vault, past_titles())
    attempts = []
    if GEMINI_KEY:
        tried = list(GEMINI_MODELS)
        attempts += [("gemini", m) for m in tried]
        attempts += [("gemini", m) for m in gemini_discover() if m not in tried][:3]
    attempts.append(("pollinations", "openai"))
    for kind, model in attempts:
        for n in range(2):
            try:
                txt = gemini_call(prompt, model) if kind == "gemini" else pollinations_call(prompt)
                bp = normalize(extract_json(txt))
                bp["llm"] = f"{kind}:{model}"
                log("blueprint from", bp["llm"], "-", len(bp["shots"]), "shots")
                return bp
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else 0
                log(f"{kind}:{model} HTTP {code}")
                if code in (400, 401, 403, 404):
                    break  # unknown model / bad key: don't retry
            except Exception as e:
                log(f"{kind}:{model} attempt {n + 1} failed: {e}")
    log("ALL LLMs failed -> emergency blueprint")
    bp = emergency_blueprint()
    bp["llm"] = "emergency"
    return bp


# ---------------------------------------------------------------- voiceover cascade
_eleven_dead = False


def ffprobe_dur(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=nw=1:nk=1", str(p)], capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def tts_eleven(text, out):
    global _eleven_dead
    key, voice = os.getenv("ELEVENLABS_API_KEY"), os.getenv("ELEVENLABS_VOICE_ID")
    if _eleven_dead or not key or not voice:
        raise RuntimeError("elevenlabs unavailable")
    for model in ("eleven_turbo_v2_5", "eleven_multilingual_v2"):
        r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}", timeout=60,
                          headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
                          json={"text": text, "model_id": model,
                                "voice_settings": {"stability": 0.4, "similarity_boost": 0.8, "style": 0.5}})
        if r.status_code in (401, 402, 403):
            _eleven_dead = True
            raise RuntimeError(f"elevenlabs {r.status_code} (disabled for this run)")
        if r.status_code == 200 and len(r.content) > 1000:
            pathlib.Path(out).write_bytes(r.content)
            return
    raise RuntimeError("elevenlabs failed")


def tts_edge(text, out):
    import edge_tts
    asyncio.run(edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="+22%").save(str(out)))
    if pathlib.Path(out).stat().st_size < 1000:
        raise RuntimeError("edge-tts empty")


def tts_gtts(text, out):
    from gtts import gTTS
    tmp = str(out) + ".raw.mp3"
    gTTS(text=text, lang="en").save(tmp)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-filter:a", "atempo=1.3", str(out)], check=True, timeout=60)


def tts_silent(text, out):
    dur = max(1.5, min(3.0, len(text.split()) * 0.34))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                    "-t", f"{dur:.2f}", "-q:a", "9", str(out)], check=True, timeout=60)


def voice_shot(shot):
    out = AUDIO / f"shot_{shot['id']:02d}.mp3"
    for name, fn in (("elevenlabs", tts_eleven), ("edge-tts", tts_edge), ("gtts", tts_gtts), ("silent", tts_silent)):
        try:
            fn(shot["narration"], out)
            d = ffprobe_dur(out)
            if d <= 0.2:
                raise RuntimeError("zero duration")
            if d > 3.5:  # keep viral pacing
                fast = AUDIO / f"fast_{out.name}"
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-filter:a",
                                f"atempo={min(1.4, d / 3.2):.3f}", str(fast)], check=True, timeout=60)
                fast.replace(out)
                d = ffprobe_dur(out)
            shot.update(audio_file=str(out), audio_engine=name, duration=round(d, 3))
            return
        except Exception as e:
            log(f"shot {shot['id']} TTS {name} failed: {e}")
    shot.update(audio_file=None, audio_engine="none", duration=2.0)


# ---------------------------------------------------------------- main
def main():
    vault = load_vault()
    bp = make_blueprint(vault)
    if MAX_SHOTS:
        bp["shots"] = bp["shots"][:MAX_SHOTS]
    for s in bp["shots"]:
        voice_shot(s)
        s["num_frames"] = int(max(25, min(int(os.getenv("FRAMES_MAX", "49")), 8 * math.ceil((s["duration"] + 0.3) * 24 / 8) + 1)))
    bp["negative_prompt"] = NEG
    bp["created"] = datetime.datetime.utcnow().isoformat()
    bp["total_duration"] = round(sum(s["duration"] for s in bp["shots"]), 2)
    (WORK / "blueprint.json").write_text(json.dumps(bp, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"blueprint written: '{bp['title']}', {len(bp['shots'])} shots, {bp['total_duration']}s of voiceover")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # last-resort: never die without trying the emergency path
        log("FATAL in main:", e)
        sys.exit(1)
