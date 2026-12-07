"""LLM client for PawPal+ AI. Uses Google Gemini when a key is set; otherwise the app runs in offline mode."""

import logging
import os

logger = logging.getLogger("pawpal_ai")

DEFAULT_MODEL = "gemini-2.5-flash"


class GeminiClient:
    """Thin wrapper around the google-genai SDK."""

    name = "gemini"

    def __init__(self, api_key, model=None):
        from google import genai

        self.client = genai.Client(api_key=api_key)
        self.model = model or os.environ.get("PAWPAL_MODEL", DEFAULT_MODEL)

    def generate(self, prompt):
        response = self.client.models.generate_content(model=self.model, contents=prompt)
        return response.text or ""


def get_llm():
    """Return a GeminiClient if GEMINI_API_KEY is set and the SDK is installed, else None (offline mode)."""
    if os.environ.get("PAWPAL_OFFLINE") == "1":
        logger.info("PAWPAL_OFFLINE=1, running in offline mode")
        return None
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        logger.info("No GEMINI_API_KEY found, running in offline mode")
        return None
    try:
        client = GeminiClient(api_key)
        logger.info("Using Gemini model %s", client.model)
        return client
    except ImportError:
        logger.warning("google-genai is not installed, running in offline mode")
        return None
    except Exception as exc:
        logger.error("Could not start Gemini client (%s), running in offline mode", exc)
        return None
