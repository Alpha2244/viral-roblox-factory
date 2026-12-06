# Runs INSIDE a Kaggle GPU kernel. kaggle_runner.py replaces the two placeholders below.
# Keyframes (NEW_SCENE): SDXL-Turbo -> animated with LTX-Video image-to-video.
# SAME_SCENE: the last frame of the previous clip is the start frame of the next clip.
import base64, gc, json, os, subprocess, sys, time, traceback

RUN_ID = "__RUN_ID__"
BP = json.loads(base64.b64decode("__BLUEPRINT_B64__").decode())
OUT = "/kaggle/working"
CLIPS = f"{OUT}/clips"
os.makedirs(CLIPS, exist_ok=True)
CFG = BP.get("settings", {})
W, H, FPS = CFG.get("width", 384), CFG.get("height", 672), 24
STEPS = CFG.get("steps", 16)
BUDGET = CFG.get("budget_seconds", 16000)
MODEL = CFG.get("model", "Lightricks/LTX-Video")
NEG = BP.get("negative_prompt", "blurry, distorted")
T0 = time.time()
report = {"run_id": RUN_ID, "clips": {}, "errors": []}


def finish(ok):
    report["ok"] = ok
    report["elapsed_s"] = round(time.time() - T0)
    with open(f"{OUT}/report.json", "w") as f:
        json.dump(report, f, indent=2)
    with open(f"{OUT}/run_{RUN_ID}.{'ok' if ok else 'failed'}", "w") as f:
        f.write(str(time.time()))


def note(msg):
    print(msg, flush=True)
    report["errors"].append(msg)


def main():
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "diffusers>=0.33.0", "transformers",
                    "accelerate", "sentencepiece", "imageio", "imageio-ffmpeg", "protobuf"], check=False)
    import numpy as np
    import torch
    from diffusers.utils import export_to_video

    report["gpus"] = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
    print("GPUs:", report["gpus"], flush=True)
    shots = BP["shots"]

    def free():
        gc.collect()
        torch.cuda.empty_cache()

    # ---- 1) keyframes for NEW_SCENE shots (SDXL-Turbo, small + fast); failure => T2V fallback later
    keyframes = {}
    try:
        from diffusers import AutoPipelineForText2Image
        sd = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", torch_dtype=torch.float16,
                                                       variant="fp16").to("cuda")
        for s in shots:
            if s["continuity"] != "NEW_SCENE":
                continue
            try:
                g = torch.Generator("cpu").manual_seed(1000 + s["id"])
                img = sd(prompt=s["keyframe_prompt"], negative_prompt=NEG, num_inference_steps=4, guidance_scale=0.0,
                         width=512, height=896, generator=g).images[0]
                keyframes[s["id"]] = img.resize((W, H))
            except Exception as e:
                note(f"keyframe {s['id']} failed: {e}")
        del sd
        free()
    except Exception as e:
        note(f"SDXL-Turbo unavailable, NEW_SCENE shots will use text-to-video: {e}")
    print("keyframes:", sorted(keyframes), flush=True)

    # ---- 2) LTX-Video
    from diffusers import LTXImageToVideoPipeline, LTXPipeline
    state = {"dtype": torch.float16}

    def load(dtype):
        i2v = LTXImageToVideoPipeline.from_pretrained(MODEL, torch_dtype=dtype)
        i2v.enable_model_cpu_offload()
        i2v.vae.enable_tiling()
        t2v = LTXPipeline(**i2v.components)
        return i2v, t2v

    i2v, t2v = load(state["dtype"])

    def valid(frames):
        a = np.asarray(frames[len(frames) // 2]).astype("float32")
        return bool(np.isfinite(a).all() and a.std() > 4 and a.mean() > 5)

    def generate(mode, shot, img, n_frames, steps):
        g = torch.Generator("cpu").manual_seed(2000 + shot["id"])
        kw = dict(prompt=shot["final_prompt"], negative_prompt=NEG, width=W, height=H, num_frames=n_frames,
                  num_inference_steps=steps, guidance_scale=3.0, frame_rate=FPS, generator=g)
        out = i2v(image=img, **kw) if mode == "i2v" else t2v(**kw)
        return out.frames[0]

    last_frame = None
    for s in shots:
        if time.time() - T0 > BUDGET:
            note(f"time budget hit, skipping shot {s['id']}+")
            break
        if s["continuity"] == "SAME_SCENE" and last_frame is not None:
            img, src = last_frame, "prev_last_frame"
        elif s["id"] in keyframes:
            img, src = keyframes[s["id"]], "keyframe"
        else:
            img, src = None, "t2v"
        n = s["num_frames"]
        plans = [("i2v" if img is not None else "t2v", n, STEPS), ("i2v" if img is not None else "t2v", min(n, 33), 12),
                 ("t2v", min(n, 25), 10)]
        done = False
        for mode, nf, st in plans:
            try:
                t = time.time()
                frames = generate(mode, s, img, nf, st)
                if not valid(frames) and state["dtype"] == torch.float16:
                    note("fp16 produced black/NaN frames -> reloading in bfloat16")
                    del i2v, t2v
                    free()
                    state["dtype"] = torch.bfloat16
                    i2v, t2v = load(state["dtype"])
                    frames = generate(mode, s, img, nf, st)
                if not valid(frames):
                    raise RuntimeError("invalid (black/flat) frames")
                path = f"{CLIPS}/shot_{s['id']:02d}.mp4"
                export_to_video(frames, path, fps=FPS)
                last_frame = frames[-1]
                report["clips"][s["id"]] = {"mode": mode, "source": src, "frames": nf, "steps": st,
                                            "seconds": round(time.time() - t)}
                print(f"shot {s['id']} ok ({mode}/{src}, {nf}f, {time.time() - t:.0f}s)", flush=True)
                done = True
                break
            except Exception as e:
                note(f"shot {s['id']} attempt {mode}/{nf}f/{st}st failed: {e}")
                free()
        if not done:
            last_frame = None

    ok = len(report["clips"]) >= max(1, int(0.6 * len(shots)))
    finish(ok)


try:
    main()
except Exception:
    note("FATAL: " + traceback.format_exc())
    finish(False)
