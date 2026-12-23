# Setting up KidsTell

## 1. What you need

- A machine in your home network with Docker and Docker Compose
- An OpenAI API key (speech to text, reading aloud) and an Anthropic API key (stories), or only OpenAI
- For other devices: HTTPS in front of the app (step 4)
- Optional, for free local pictures: a machine with a Vulkan-capable GPU (step 5)

## 2. Configure

    git clone https://github.com/coolmast/kidstell.git
    cd kidstell
    cp .env.example .env
    chmod 600 .env

Edit `.env`. A minimal setup with online pictures:

    APP_LANGUAGE=en
    STT_PROVIDER=openai
    STORY_PROVIDER=anthropic     # or openai, then no Anthropic key is needed
    TTS_PROVIDER=openai
    IMAGE_PROVIDER=openai        # or local, see step 5
    OPENAI_API_KEY=...
    ANTHROPIC_API_KEY=...
    PARENT_PIN=...               # digits

All variables are listed in the [README](README.md#configuration).

## 3. Start and check

    docker compose up -d --build
    curl http://localhost:8765/api/health      # expect {"ok":true,"problems":{}}

Open `http://localhost:8765`, tap ➕, tap the microphone, tell something, tap again. `health` only
checks that providers are configured, not that keys and credit work; this first story does.

## 4. HTTPS for tablets and phones

Browsers allow the microphone only over HTTPS (or on `localhost`). Use any reverse proxy you like, and
let it require authentication unless you use Google sign-in (see [Security](README.md#security-and-privacy)).

- **Kubernetes with Traefik and client certificates:** `deploy/k3s-dev-ingress.yaml` is an example that
  forwards to the app on another machine. Replace the placeholders.
- **Caddy on the same machine** (untested sketch): set `APP_PORT=127.0.0.1:8765` and use

      kidstell.home.example {
          reverse_proxy 127.0.0.1:8765
          # add authentication here, e.g. basic_auth or client certificates
      }

  For a name that only exists at home you need `tls internal` and Caddy's root certificate on every device.

Then add the page to the home screen: Chrome on Android: menu → "Add to Home screen". Safari on iPad:
share → "Add to Home Screen". Allow the microphone when asked.

## Google sign-in (optional)

1. In the [Google Cloud Console](https://console.cloud.google.com/apis/credentials) create an **OAuth
   client ID** of type "Web application" (or reuse one you have).
2. Under "Authorized JavaScript origins" add the address the app is reached at, for example
   `https://kidstell.example.org`. Google accepts HTTPS addresses and `localhost` only.
3. Set `GOOGLE_CLIENT_ID=...` in `.env` and run `docker compose up -d`.
4. Sign in first: your account creates the family and is its admin.
5. **Add more Google accounts:** on the profile screen tap 👪, solve the sum, enter the e-mail address
   and tap "Invite". That person signs in with the address and accepts.

Removing the variable switches sign-in off again; all stories are then visible to everyone.

## 5. Local pictures (optional)

Runs `sd-server` from [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) with FLUX.2
klein 4B. Tested on a Radeon 780M iGPU (Ryzen 9 PRO 8945HS) in an LXC container with the GPU passed
through, using Vulkan (ROCm crashed on that chip): about 30 s per picture without and 70 s with two
reference characters, about 2 min with four, about 50 s for a coloring page. A new character needs an
extra reference picture first.

On the GPU machine, as root (Ubuntu 24.04; install the Vulkan driver first, e.g.
`apt install libvulkan1 mesa-vulkan-drivers unzip wget`):

    mkdir -p /opt/sdcpp && cd /opt/sdcpp
    wget https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1282-96eeca1/sd-master-96eeca1-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip
    unzip sd-master-96eeca1-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip     # sd-server must end up in /opt/sdcpp
    wget https://huggingface.co/leejet/FLUX.2-klein-4B-GGUF/resolve/main/flux-2-klein-4b-Q8_0.gguf
    wget https://huggingface.co/unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf
    wget https://huggingface.co/Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors

The three model files are published under Apache 2.0 (checked in December 2026; Black Forest Labs states
this for the FLUX.2 autoencoder, not for the whole `flux2-dev` repository).

Copy `deploy/sdcpp.service` to `/etc/systemd/system/sdcpp.service`, replace `LAN_IP`, then:

    systemctl daemon-reload && systemctl enable --now sdcpp
    journalctl -u sdcpp -f        # wait for "listening on"

In `.env` of the app:

    IMAGE_PROVIDER=local
    LOCAL_IMAGE_URL=http://LAN_IP:1234

and `docker compose up -d`. If other programs use the same GPU (for example Ollama), mind the memory.

### Optional: more models in the same server

`sd-server` has its own web page on port 1234 and can switch between models there. It only lists files
inside `/opt/sdcpp/models/{diffusion_models,text_encoders,vae}` and rejects symlinks that lead outside, so
hard-link the files above (`ln`, without `-s`) and download further models into the same folders.

A switch applies to the whole server, including this app. Pin the app to its model in `.env` (one line):

    LOCAL_IMAGE_MODEL={"recipe":"flux2-klein-4b","models":{"diffusion_model":"diffusion_models/flux-2-klein-4b-Q8_0.gguf","llm":"text_encoders/Qwen3-4B-Q4_K_M.gguf","vae":"vae/flux2-vae.safetensors"}}

FLUX.3 Image Klein has its own licence (FLUX Kommunity License, not Apache 2.0); read it before using it.

## 6. Update and back up

Back up first (see [README](README.md#data-and-backup)), then:

    git pull && docker compose up -d --build

Restarting while a picture is being drawn starts that picture again, and the image server finishes the
abandoned one first. Reload the page on the devices after an update.

## Troubleshooting

| Problem | Check |
|---|---|
| Microphone does nothing | HTTPS (or `localhost`)? Microphone allowed for the site? |
| "Please get a grown-up" | `docker compose logs kidstell`; keys and credit at the providers |
| No sound | Device volume and mute switch; the purple bar shows that audio is playing |
| No pictures | `curl http://LAN_IP:1234/sdcpp/v1/capabilities`; after fixing, parents' area → "Draw missing pictures" |
| Pictures take long | Local drawing takes minutes with several characters; they appear by themselves |
| App does not start | The log names a wrong `APP_LANGUAGE` or `RECORDING_RETENTION` |
