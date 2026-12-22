"""Measures the sd-server (stable-diffusion.cpp) directly over HTTP, without the app.
Usage: python tools/sdcpp_probe.py <URL> <out.png> <width> <height> "<prompt>" [reference image ...]"""
import base64
import os
import sys
import time
from pathlib import Path

import httpx

url, out, width, height, prompt, *refs = sys.argv[1:]
body = {"prompt": prompt, "width": int(width), "height": int(height), "seed": int(os.environ.get("SEED", "7")), "output_format": "png",
        "sample_params": {"sample_steps": 4, "sample_method": "euler", "guidance": {"txt_cfg": 1.0}},
        "ref_images": [base64.b64encode(Path(r).read_bytes()).decode() for r in refs]}

with httpx.Client(base_url=url, timeout=60) as c:
    started = time.monotonic()
    r = c.post("/sdcpp/v1/img_gen", json=body)
    if r.status_code != 202:
        sys.exit(f"{r.status_code}: {r.text[:1500]}")
    job = r.json()["id"]
    while True:
        time.sleep(3)
        state = c.get(f"/sdcpp/v1/jobs/{job}").json()
        if state["status"] in ("completed", "failed", "cancelled"):
            break
        if time.monotonic() - started > 570:
            sys.exit(f"not finished after 570 s, job {job}")
    if state["status"] != "completed":
        sys.exit(str(state.get("error")))
    Path(out).write_bytes(base64.b64decode(state["result"]["images"][0]["b64_json"]))
    print(f"{Path(out).name}: {time.monotonic() - started:.0f} s, {width}x{height}, {len(refs)} references")
