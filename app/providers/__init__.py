"""One provider per building block, chosen by configuration. There is no automatic fallback."""
from ..config import Config
from .base import ProviderError

CHOICES = {
    "stt": ("local", "openai"),
    "story": ("local", "anthropic", "openai"),
    "tts": ("local", "openai"),
    "image": ("local", "openai"),
}


def build(block: str, name: str, config: Config):
    if name == "fake":  # only for tests and UI work without keys
        from . import fake
        return fake.FAKES[block]()
    if name == "local" and block == "image":
        if not config.local_image_url:
            raise ProviderError("not_built", "LOCAL_IMAGE_URL is missing.")
        from .local_image import LocalImage
        return LocalImage(config)
    if name == "local":
        raise ProviderError("not_built", f"There is no local provider for '{block}' yet.")
    if name == "openai":
        if not config.openai_api_key:
            raise ProviderError("no_key", "OPENAI_API_KEY is missing.")
        from . import openai
        return {"stt": openai.OpenAISTT, "story": openai.OpenAIStory, "tts": openai.OpenAITTS,
                "image": openai.OpenAIImage}[block](config)
    if name == "anthropic" and block == "story":
        if not config.anthropic_api_key:
            raise ProviderError("no_key", "ANTHROPIC_API_KEY is missing.")
        from .anthropic_story import AnthropicStory
        return AnthropicStory(config)
    raise ProviderError("unknown", f"Unknown provider '{name}' for '{block}'.")
