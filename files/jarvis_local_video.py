"""
Jarvis FREE video engine: runs LTX-Video (open source, by Lightricks) on your own NVIDIA graphics card.
No account, no cost, unlimited videos. Jarvis starts this script; it talks back with lines like:
    PROGRESS <percent or -1> <message>
    DONE <path to mp4>
    ERROR <message>

Usage:
    python jarvis_local_video.py job.json          make a video
    python jarvis_local_video.py --download HFDIR  just download the model (used by the installer)
    python jarvis_local_video.py --check           report the graphics card
"""

import json
import os
import sys
import threading
import time

MODEL = "Lightricks/LTX-Video-0.9.5"
MODEL_FILES = ["model_index.json", "scheduler/*", "text_encoder/*", "tokenizer/*", "transformer/*", "vae/*"]
NEGATIVE = ("worst quality, low quality, inconsistent motion, blurry, jittery, distorted, deformed, "
            "watermark, text, logo, flicker")
SIZES = {   # (width, height); both must be divisible by 32
    "fast":   {"16:9": (704, 416), "9:16": (416, 704), "1:1": (512, 512)},
    "better": {"16:9": (768, 512), "9:16": (512, 768), "1:1": (640, 640)},
}


_print_lock = threading.Lock()


def say(kind, *parts):
    with _print_lock:                      # one line at a time, even from the download watcher
        sys.stdout.write(" ".join(str(x) for x in (kind,) + parts) + "\n")
        sys.stdout.flush()


def folder_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def download(hf_home):
    os.environ["HF_HOME"] = hf_home
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    from huggingface_hub import snapshot_download
    done = {"v": False}

    def watch():
        while not done["v"]:
            gb = folder_size(hf_home) / 1e9
            say("PROGRESS", -1, f"Downloading the free video model: {gb:.1f} GB so far (first time only, about 20 GB)")
            time.sleep(4)
    threading.Thread(target=watch, daemon=True).start()
    try:
        return snapshot_download(MODEL, allow_patterns=MODEL_FILES)
    finally:
        done["v"] = True


def check():
    import torch
    if not torch.cuda.is_available():
        say("ERROR", "PyTorch can't see an NVIDIA graphics card.")
        return
    p = torch.cuda.get_device_properties(0)
    say("DONE", f"{p.name} | {p.total_memory / 1e9:.1f} GB")


def make(job_file):
    with open(job_file, encoding="utf-8") as f:
        job = json.load(f)
    hf_home = job["hf_home"]
    os.environ["HF_HOME"] = hf_home

    say("PROGRESS", 1, "Waking up the graphics card...")
    import torch
    if not torch.cuda.is_available():
        say("ERROR", "No NVIDIA graphics card found, so the free video engine can't run on this PC.")
        return
    vram = torch.cuda.get_device_properties(0).total_memory / 1e9

    local = download(hf_home)
    say("PROGRESS", 3, "Loading the video model into memory (this takes a minute)...")
    from diffusers import LTXConditionPipeline
    from diffusers.pipelines.ltx.pipeline_ltx_condition import LTXVideoCondition
    from diffusers.utils import export_to_video
    from PIL import Image

    pipe = LTXConditionPipeline.from_pretrained(local, torch_dtype=torch.bfloat16)
    if vram < 20:
        pipe.enable_model_cpu_offload()          # fits 8-16 GB cards by moving parts in and out
    else:
        pipe.to("cuda")
    pipe.vae.enable_tiling()

    quality = job.get("quality", "fast")
    if vram < 10:
        quality = "fast"
    width, height = SIZES[quality].get(job.get("aspect", "16:9"), SIZES[quality]["16:9"])
    max_sec = 5 if vram < 12 else 7 if vram < 20 else 10
    seconds = max(2, min(float(job.get("seconds", 5)), max_sec))
    fps = 24
    num_frames = int(round(seconds * fps / 8.0)) * 8 + 1   # must be 8k+1
    steps = int(job.get("steps", 30))

    conditions = []
    for path, role in job.get("images", []):
        try:
            img = Image.open(path).convert("RGB").resize((width, height))
        except Exception:
            continue
        if role == "start":
            conditions.append(LTXVideoCondition(image=img, frame_index=0))
        elif role == "end":
            conditions.append(LTXVideoCondition(image=img, frame_index=num_frames - 1))

    def on_step(pipeline, i, t, kwargs):
        say("PROGRESS", 5 + int(90 * (i + 1) / steps), f"Rendering step {i + 1} of {steps}")
        return kwargs

    say("PROGRESS", 5, f"Rendering {seconds:g} seconds at {width}x{height}...")
    gen = torch.Generator("cpu").manual_seed(int(job.get("seed", int(time.time()) % 100000)))
    frames = pipe(
        conditions=conditions or None,
        prompt=job["prompt"],
        negative_prompt=NEGATIVE,
        width=width, height=height,
        num_frames=num_frames, frame_rate=fps,
        num_inference_steps=steps,
        guidance_scale=3.0,
        decode_timestep=0.05, decode_noise_scale=0.025,
        generator=gen,
        callback_on_step_end=on_step,
    ).frames[0]
    say("PROGRESS", 97, "Saving your video...")
    export_to_video(frames, job["out"], fps=fps)
    say("DONE", job["out"])


if __name__ == "__main__":
    try:
        if len(sys.argv) >= 3 and sys.argv[1] == "--download":
            download(sys.argv[2])
            say("DONE", "downloaded")
        elif len(sys.argv) >= 2 and sys.argv[1] == "--check":
            check()
        else:
            make(sys.argv[1])
    except Exception as e:
        msg = str(e)
        if "out of memory" in msg.lower() or "CUDA out of memory" in msg:
            msg = "The graphics card ran out of memory. Try Fast quality, a shorter video, or close games first."
        say("ERROR", msg.replace("\n", " ")[:300])
        sys.exit(1)
