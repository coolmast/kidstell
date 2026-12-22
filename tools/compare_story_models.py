"""Compares story models with made-up ideas. Calls the real API (costs money), stores nothing.
Usage: docker compose run --rm -T kidstell python - claude-sonnet-5-6 claude-haiku-5-5 < tools/compare_story_models.py"""
import asyncio
import sys
import time

sys.path.insert(0, ".")
from app.config import Config
from app.providers.anthropic_story import AnthropicStory

IDEAS = [
    "The princess has a dragon that always sneezes pudding and the whole castle is sticky",
    "um the girl knight rides backwards on the horse because the horse likes that and then they find a door in a tree",
    "and then a bad knight comes and chops the dragon's head off",
]


async def main():
    for model in sys.argv[1:]:
        writer = AnthropicStory(Config(anthropic_story_model=model))
        so_far = []
        for idea in IDEAS:
            started = time.monotonic()
            s = await writer.write(so_far, idea, [])
            so_far.append(s.text)
            print(f"\n=== {model} | {time.monotonic() - started:.1f} s | {len(s.text.split())} words\n"
                  f"IDEA: {idea}\n[{s.title}]\n{s.text}\n>> {s.question}")


asyncio.run(main())
