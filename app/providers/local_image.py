"""Pictures from the sd-server of stable-diffusion.cpp (Vulkan) with FLUX.2 klein."""
import asyncio
import base64
import json
import time

import httpx

from ..config import Config
from .base import Picture, ProviderError

# Includes waiting in the server's queue (it draws one picture at a time).
DEADLINE = 15 * 60
POLL = 3.0


class LocalImage:
    name = "local"
    model = "flux2-klein-4b"
    print_size = "1008x672"

    def __init__(self, config: Config):
        self.url = config.local_image_url.rstrip("/")
        # A server offering several models draws with whatever was used last, unless the request names one.
        self.selection = config.local_image_model

    async def draw(self, prompt: str, references: list[bytes], size: str, fmt: str) -> Picture:
        width, height = map(int, size.split("x"))
        body = {"prompt": prompt, "width": width, "height": height, "seed": -1, "output_format": fmt,
                "output_compression": 92,
                "sample_params": {"sample_steps": 4, "sample_method": "euler", "guidance": {"txt_cfg": 1.0}},
                "ref_images": [base64.b64encode(r).decode() for r in references]}
        if self.selection:
            try:
                body["model"] = json.loads(self.selection)
            except ValueError as e:
                raise ProviderError("api", f"LOCAL_IMAGE_MODEL is not valid JSON: {e}") from e
        try:
            async with httpx.AsyncClient(base_url=self.url, timeout=60.0) as client:
                r = await client.post("/sdcpp/v1/img_gen", json=body)
                if r.status_code != 202:
                    raise ProviderError("api", f"sd-server {r.status_code}: {r.text[:300]}")
                job = f"/sdcpp/v1/jobs/{r.json()['id']}"
                deadline = time.monotonic() + DEADLINE
                while time.monotonic() < deadline:
                    await asyncio.sleep(POLL)
                    r = await client.get(job)
                    r.raise_for_status()
                    state = r.json()
                    if state["status"] == "completed":
                        return Picture(base64.b64decode(state["result"]["images"][0]["b64_json"]), {})
                    if state["status"] in ("failed", "cancelled"):
                        raise ProviderError("api", f"sd-server: {state.get('error') or state['status']}")
                await client.post(f"{job}/cancel")
                raise ProviderError("timeout", "sd-server: picture not finished in time.")
        except httpx.HTTPError as e:
            raise ProviderError("api", f"sd-server unreachable: {e!r}") from e
