#!/usr/bin/env python3
"""Stage 2 - push work/blueprint.json to a Kaggle GPU kernel, wait, download clips to work/kaggle_out/.
Uses a unique RUN_ID marker file so a stale 'complete' status from a previous run is never mistaken for this run."""
import base64, json, os, pathlib, shutil, subprocess, sys, time, uuid

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT / "work"
KDIR = WORK / "kernel"
OUTDIR = WORK / "kaggle_out"
SLUG = os.getenv("KAGGLE_KERNEL_SLUG", "viral-roblox-renderer")
USER = os.getenv("KAGGLE_USERNAME", "").strip()
MAX_WAIT = int(os.getenv("KAGGLE_MAX_WAIT_MIN", "290")) * 60
RUN_ID = uuid.uuid4().hex[:12]
REF = f"{USER}/{SLUG}"


def log(*a):
    print("[kaggle]", *a, flush=True)


def kg(*args, timeout=900):
    try:
        r = subprocess.run(["kaggle", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, str(e)


def build_kernel():
    bp = json.loads((WORK / "blueprint.json").read_text(encoding="utf-8"))
    slim = {"negative_prompt": bp["negative_prompt"],
            "settings": {"width": int(os.getenv("CLIP_W", 384)), "height": int(os.getenv("CLIP_H", 672)),
                         "steps": int(os.getenv("LTX_STEPS", 16)), "budget_seconds": 16000,
                         "model": os.getenv("LTX_MODEL", "Lightricks/LTX-Video")},
            "shots": [{k: s[k] for k in ("id", "continuity", "final_prompt", "keyframe_prompt", "num_frames", "duration")}
                      for s in bp["shots"]]}
    b64 = base64.b64encode(json.dumps(slim).encode()).decode()
    cands = [ROOT / "kaggle" / "renderer_template.py", ROOT / "renderer_template.py",
             ROOT / "renderer_template", ROOT / "renderer_template.txt"]
    tpl = next((c for c in cands if c.exists()), None)
    if tpl is None:
        log("renderer template not found; looked for:", [str(c.relative_to(ROOT)) for c in cands])
        sys.exit(6)
    src = tpl.read_text(encoding="utf-8")
    src = src.replace("__RUN_ID__", RUN_ID).replace("__BLUEPRINT_B64__", b64)
    shutil.rmtree(KDIR, ignore_errors=True)
    KDIR.mkdir(parents=True)
    (KDIR / "renderer.py").write_text(src, encoding="utf-8")
    meta = {"id": REF, "title": SLUG.replace("-", " ").title(), "code_file": "renderer.py", "language": "python",
            "kernel_type": "script", "is_private": "true", "enable_gpu": "true", "enable_tpu": "false",
            "enable_internet": "true", "dataset_sources": [], "competition_sources": [], "kernel_sources": [],
            "model_sources": []}
    (KDIR / "kernel-metadata.json").write_text(json.dumps(meta, indent=2))


def push():
    accel = os.getenv("KAGGLE_ACCELERATOR", "").strip()  # optional, e.g. NvidiaTeslaT4 (needs a recent kaggle CLI)
    for attempt in range(1, 4):
        args = ["kernels", "push", "-p", str(KDIR)] + (["--accelerator", accel] if accel else [])
        code, out = kg(*args)
        log(f"push attempt {attempt}: {out.strip()[-1800:]}")
        if code == 0 and "error" not in out.lower():
            return True
        if accel and "accelerator" in out.lower():
            accel = ""  # older CLI: retry without the flag
        time.sleep(30 * attempt)
    return False


def status():
    _, out = kg("kernels", "status", REF, timeout=120)
    t = out.lower()
    for k in ("complete", "error", "cancel", "running", "queued"):
        if k in t:
            return k
    return "unknown"


def fetch():
    shutil.rmtree(OUTDIR, ignore_errors=True)
    OUTDIR.mkdir(parents=True)
    kg("kernels", "output", REF, "-p", str(OUTDIR), timeout=1800)
    for kind in ("ok", "failed"):
        if (OUTDIR / f"run_{RUN_ID}.{kind}").exists():
            return kind
    return None


def tail_logs():
    for p in OUTDIR.glob("*.log"):
        try:
            log("---- kernel log tail ----\n" + p.read_text(errors="ignore")[-2500:])
        except Exception:
            pass


def main():
    for k in ("KAGGLE_KEY", "KAGGLE_API_TOKEN"):  # empty secrets must not shadow the real one
        if not os.environ.get(k):
            os.environ.pop(k, None)
    if not USER or not (os.getenv("KAGGLE_KEY") or os.getenv("KAGGLE_API_TOKEN")):
        log("KAGGLE_USERNAME and KAGGLE_KEY (or KAGGLE_API_TOKEN) secrets are required")
        sys.exit(2)
    build_kernel()
    if not push():
        log("could not push kernel (check phone verification / secrets)")
        sys.exit(3)
    log(f"pushed {REF}, run id {RUN_ID}; waiting for GPU kernel...")
    deadline, stale, marker = time.time() + MAX_WAIT, 0, None
    time.sleep(60)
    while time.time() < deadline:
        st = status()
        log("status:", st, f"({int((deadline - time.time()) / 60)} min left)")
        if st in ("complete", "error", "cancel"):
            marker = fetch()
            if marker:
                break
            stale += 1  # old version's status or output not published yet
            if stale > 12:
                break
        time.sleep(60)
    if marker is None:
        tail_logs()
        log("kernel did not finish with this run's marker")
        sys.exit(4)
    report = {}
    try:
        report = json.loads((OUTDIR / "report.json").read_text())
    except Exception:
        pass
    clips = sorted(OUTDIR.rglob("shot_*.mp4"))
    log(f"marker={marker}, clips downloaded={len(clips)}, report={json.dumps(report)[:800]}")
    if marker == "failed" or not clips:
        tail_logs()
        if len(clips) < 3:
            sys.exit(5)


if __name__ == "__main__":
    main()
