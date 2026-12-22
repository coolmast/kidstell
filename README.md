# KidsTell – the Story Castle

A voice-first web app (PWA) for children who cannot read yet: they tell an idea, the app writes the
next part of the story, reads it aloud and draws a picture for it. Meant for your home network only.

Available in English and German (`APP_LANGUAGE`).

## What it does

- Tell a story by voice or start by tapping a picture; continue it any time from the bookshelf
- Listen to one part or the whole story, with pause, continue and stop, and a visible playing indicator
- "Try it differently" writes a new version of the last part (nothing is overwritten)
- Character sheets with a reference picture keep characters recognizable
- One illustration per part (watercolor or colored pencil), drawn in the background
- A printable coloring page, drawn when a child taps for it
- Parents' area (hold the gear for 3 seconds, then PIN) to choose providers and drawing style
- No delete function, neither in the UI nor in the API. Voice recordings can optionally expire.
- No telemetry, no external CDNs.

## Quick start

    cp .env.example .env    # set APP_LANGUAGE, API keys and PARENT_PIN
    docker compose up -d --build

The app listens on port 8765 (plain HTTP). Browsers only allow the microphone over **HTTPS**, so put
a TLS reverse proxy in front of it (`deploy/k3s-dev-ingress.yaml` is an example for Traefik with client
certificates) or try it on the same machine via `http://localhost:8765`.

The app itself has **no login**. Anyone who can reach port 8765 can use it, also past a proxy that
asks for authentication. Do not expose it to the internet.

`GET /api/health` shows providers that are not set up. The app never switches to another provider on
its own. A choice made in the parents' area takes precedence over `.env`.

## Providers

| Building block | Online | Local |
|---|---|---|
| Speech to text | OpenAI | not built yet |
| Story | Anthropic, OpenAI | not built yet |
| Read aloud | OpenAI | not built yet |
| Pictures | OpenAI | stable-diffusion.cpp |

**What leaves your network:** recordings of the children's voices go to OpenAI (transcription), the
story text to Anthropic or OpenAI (writing) and to OpenAI (reading aloud). With online pictures, the
scene descriptions and reference pictures go to OpenAI too.

## Local pictures

Uses `sd-server` from [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) with
FLUX.2 klein 4B. Tested with the Vulkan build on a Radeon 780M iGPU (ROCm crashed there): about 30 s
per picture without and 70 s with two reference characters, about 50 s for a coloring page.

Model files (all three are published under Apache 2.0, checked in December 2026; Black Forest Labs
states this for the FLUX.2 autoencoder, not the whole `flux2-dev` repository it is linked from):

- [flux-2-klein-4b-Q8_0.gguf](https://huggingface.co/leejet/FLUX.2-klein-4B-GGUF)
- [Qwen3-4B-Q4_K_M.gguf](https://huggingface.co/unsloth/Qwen3-4B-GGUF)
- [flux2-vae.safetensors](https://huggingface.co/Comfy-Org/flux2-dev/tree/main/split_files/vae)

`deploy/sdcpp.service` runs it as a systemd service. Then set `LOCAL_IMAGE_URL` in `.env`.

## Online picture costs

With `gpt-image-2.6-flare` (quality low, 1008×672), measured in December 2026: about $0.033 per part,
$0.02 per new character and $0.033 per coloring page. Prices can change. Parts without a picture can
be caught up in the parents' area ("Draw missing pictures").

## Languages

`APP_LANGUAGE` sets the language of the UI, the spoken hints and new stories. Stories that already
exist keep their language, so pick it before you start.

To add a language, copy `app/locales/en.json` to `app/locales/<code>.json` (ISO 639-1 code, also used
for speech recognition), translate the values and set `code` and `language_name` (the English name of
the language, used in the prompts). `pytest` checks that no key is missing. Pull requests welcome.

## Data and backup

Everything is in the Docker volume `kidstell-data`: `kidstell.db` and `stories/<id>/…`. Data is only
ever added, with one optional exception:

`RECORDING_RETENTION` (default `forever`) sets how long the voice recordings are kept, for example
`12h` or `30d`. The app checks at startup and every 10 minutes and **permanently deletes** older
recordings, including ones made before you set it. Transcripts, story texts, read-aloud audio and
pictures stay. This does not reach your backups, nor copies held by the speech-to-text provider.

Back up while the app is stopped:

    docker compose stop
    docker run --rm -v kidstell-data:/data:ro -v "$PWD":/backup alpine tar czf /backup/kidstell-backup.tgz -C /data .
    docker compose start

Never run `docker compose down -v`: it deletes the volume.

## Development

    python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
    .venv/bin/pytest
    .venv/bin/python tools/e2e.py /tmp     # click-through in Chrome, no API keys needed
    STT_PROVIDER=fake STORY_PROVIDER=fake TTS_PROVIDER=fake IMAGE_PROVIDER=fake \
      .venv/bin/uvicorn --factory app.main:create_app

## License

Copyright 2026 coolmast. [GNU AGPL 3.0 only](LICENSE): you may use, change and share the
app, also commercially, but if you distribute a modified version or let others use it over a network,
you have to offer them its source code under the same license. For contributions see
[CONTRIBUTING.md](CONTRIBUTING.md).

Models, online services and dependencies have their own licenses and terms. Note that the larger
FLUX.2 klein 9B and FLUX.2 dev models are licensed for non-commercial use only.
