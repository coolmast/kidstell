# KidsTell – the Story Castle

A voice-first web app (PWA) for children who cannot read yet: they tell an idea, the app writes the
next part of the story, reads it aloud and draws a picture for it. Meant for your home network only.

Available in English and German (`APP_LANGUAGE`).

## Features

**For children (no reading needed)**

- Tell a story by voice; the app transcribes it, writes the next part and reads it aloud, ending with a question
- Start or continue by tapping a picture (castle, dragon, princess, knights, forest, horse, unicorn)
- Stories end: by tapping the flag, or by themselves with the tenth part (configurable)
- Every new story gets a random setting (genre, part of the world, era, scenery, friend, magic object, task,
  weather) as far as the child's own idea leaves room, so openings stay varied; companions are tracked and may pause for two parts, but nobody gets lost along the way
- Waiting pictures show their place in the queue
- Spoken hints guide through the app
- Bookshelf with cover pictures; continue any story at any time
- "Try it differently" writes a new version of the last part
- Listen to one part or the whole story, with pause, continue and stop; a visible playing indicator and
  highlighting of the part being read
- One illustration per part, drawn in the background so nobody has to wait
- A coloring page on tap, to print or download

**Story quality**

- Child-friendly by instruction: adventures and dragons, nothing cruel or scary
- Character sheets (looks, clothing, traits) and reference pictures keep characters recognizable

**For parents**

- Optional Google sign-in: a family of adult accounts invited by e-mail, animal profiles for the children,
  one bookshelf per profile; a sum protects profile switching and account settings
- Parents' area: hold the gear for 3 seconds, then enter the PIN
- Switch the provider of each building block and the drawing style (watercolor or colored pencil)
- Draw missing pictures for older stories
- Optional automatic expiry of the voice recordings
- English or German, more languages by pull request

**By design**

- Everything is stored (recordings, transcripts, texts, audio, pictures); a new attempt never overwrites
- No delete function, neither in the UI nor in the API (only the optional expiry of recordings)
- No telemetry, no external CDNs (only with Google sign-in, the sign-in screen loads Google's script);
  API keys stay in the backend
- Installable on Android and iPad home screens (no offline mode)

## Quick start

    cp .env.example .env    # set APP_LANGUAGE, API keys and PARENT_PIN
    docker compose up -d --build

Then open `http://localhost:8765`. Other devices need **HTTPS** for the microphone. Full instructions,
including local pictures, updates and troubleshooting, are in **[SETUP.md](SETUP.md)**.

## Configuration

All settings are environment variables, normally in `.env`. Restart after changes
(`docker compose up -d`).

| Variable | Default | Meaning |
|---|---|---|
| `APP_LANGUAGE` | `en` | Language of UI, spoken hints and new stories: `en` or `de` |
| `STT_PROVIDER` | `local` | Speech to text: `openai` (`local` is not built yet) |
| `STORY_PROVIDER` | `local` | Story writer: `anthropic` or `openai` (`local` is not built yet) |
| `TTS_PROVIDER` | `local` | Read aloud: `openai` (`local` is not built yet) |
| `IMAGE_PROVIDER` | `local` | Pictures: `local` or `openai` |
| `OPENAI_API_KEY` | empty | Needed for every `openai` provider |
| `ANTHROPIC_API_KEY` | empty | Needed for `STORY_PROVIDER=anthropic` |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Base URL for OpenAI requests over HTTP and WebSocket |
| `OPENAI_STT_MODEL` | `gpt-transcribe` | Transcription model |
| `OPENAI_TTS_MODEL` | `gpt-realtime-2.1-mini` | Realtime model that reads aloud |
| `OPENAI_TTS_VOICE` | `marin` | Voice |
| `ANTHROPIC_STORY_MODEL` | `claude-sonnet-5-6` | Story model with `anthropic` |
| `OPENAI_STORY_MODEL` | `gpt-6-luna` | Story model with `openai` |
| `OPENAI_IMAGE_MODEL` | `gpt-image-2.6-flare` | Picture model with `openai` |
| `OPENAI_IMAGE_QUALITY` | `low` | `low`, `medium` or `high` (online pictures) |
| `LOCAL_IMAGE_URL` | empty | Address of `sd-server`, needed for `IMAGE_PROVIDER=local` |
| `LOCAL_IMAGE_MODEL` | empty | Only if `sd-server` offers several models: the one this app draws with |
| `ILLUSTRATION_SIZE` | `1008x672` | Size of illustrations, `<width>x<height>` |
| `RECORDING_RETENTION` | `forever` | `forever`, hours (`12h`) or days (`30d`); older recordings are deleted for good |
| `STORY_MAX_SECTIONS` | `10` | A story ends with this part at the latest; `0` means no limit |
| `PARENT_PIN` | empty | PIN of the parents' area; without it the area stays locked |
| `GOOGLE_CLIENT_ID` | empty | OAuth client ID; switches on Google sign-in |
| `FAMILY_SIGNUP` | `first` | Who may start a family: `first` (only the first account) or `open` (any Google account) |
| `APP_PORT` | `8765` | Port on the host (Docker Compose); `127.0.0.1:8765` limits it to this machine |
| `DATA_DIR` | `data` | Data folder without Docker. The image sets `/data`; do not change it there |

A provider chosen in the parents' area takes precedence over `.env`. The app never switches to another
provider on its own.

## Security and privacy

**KidsTell is meant for a trusted home network. Do not expose it to the internet as it is.**

- **Without `GOOGLE_CLIENT_ID` there is no login.** Anyone who can reach the app can read and hear all
  stories, see the pictures, and create new ones, which costs you money with online providers. Put
  authentication in front of it and make sure the plain HTTP port cannot be used to bypass it.
- **With Google sign-in**, stories, audio and pictures are only served to the family they belong to.
  Stories told before sign-in was switched on belong to the first family. Profiles only order the
  bookshelves; they are not a barrier within a family. **Sign in yourself right after switching it on**,
  because the first account becomes the family's admin.
- `FAMILY_SIGNUP=open` lets every Google account create stories at your expense. The parents' area and
  its provider settings are shared by all families.
- The **parent PIN** and the sum are child locks, not access control. The PIN pauses for 5 minutes after
  10 wrong attempts and relies on your HTTPS setup to travel encrypted.
- There is **no rate or cost limit**, no Host header check and no CSRF token (the session cookie is
  `SameSite=Lax`). Set spending limits in your OpenAI and Anthropic accounts.
- **`sd-server` has no authentication.** Keep it reachable from your home network only.
- **What leaves your network:** recordings of your children's voices go to OpenAI (transcription), the
  story text to Anthropic or OpenAI (writing) and to OpenAI (reading aloud). With online pictures, scene
  descriptions and reference pictures go to OpenAI too. Check the providers' data terms.
- **Stored unencrypted:** recordings, transcripts and stories lie in the data volume and in your backups.
  `RECORDING_RETENTION` removes old recordings from the volume only, not from backups or providers.
- Keep `.env` private (`chmod 600 .env`) and never commit it.
- Stories and pictures are generated by AI. The child-friendly rules are instructions to the models, not
  a guaranteed filter. Stay close, especially at the beginning.
- If you offer this to other families, you also need a way to delete their data, which does not exist
  here. Google sign-in stores e-mail addresses in the database and sends the sign-in token to Google.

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
