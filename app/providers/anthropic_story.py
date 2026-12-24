import json

import anthropic

from ..config import Config
from ..prompts import STORY_SCHEMA, story_message, story_system
from .base import ProviderError, Section

# Models that accept the server-side fallback parameter after a refusal.
FALLBACK_MODELS = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")


class AnthropicStory:
    name = "anthropic"

    def __init__(self, config: Config):
        self.model = config.anthropic_story_model
        self.system = story_system(config.locale["language_name"])
        self.client = anthropic.AsyncAnthropic(api_key=config.anthropic_api_key, timeout=90.0)

    async def write(self, so_far: list[str], idea: str, figures: list[dict],
                    context: dict | None = None) -> Section:
        extra = {}
        if self.model.startswith(FALLBACK_MODELS):
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        output_config = {"format": {"type": "json_schema", "schema": STORY_SCHEMA}}
        if not self.model.startswith("claude-haiku-4"):
            output_config["effort"] = "low"
        try:
            response = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=8000,
                system=self.system,
                messages=[{"role": "user", "content": story_message(so_far, idea, figures, context)}],
                output_config=output_config,
                **extra,
            )
        except anthropic.APIError as e:
            raise ProviderError("api", f"Anthropic: {e}") from e
        if response.stop_reason == "refusal":
            raise ProviderError("refused", "The model refused the idea.")
        if response.stop_reason != "end_turn":
            raise ProviderError("api", f"Anthropic: incomplete ({response.stop_reason})")
        text = "".join(b.text for b in response.content if b.type == "text")
        return Section(**json.loads(text))
