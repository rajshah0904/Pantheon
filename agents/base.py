import anthropic
import json
import logging
import os
from abc import ABC, abstractmethod
from typing import TypeVar, Type

from pydantic import BaseModel, ValidationError

T = TypeVar('T', bound=BaseModel)
logger = logging.getLogger(__name__)


class BaseAgent(ABC):
    def __init__(self):
        self.client = anthropic.Anthropic()
        self.model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

    async def call_llm(
        self,
        prompt: str,
        output_model: Type[T],
        system_prompt: str = "",
        max_retries: int = 3,
    ) -> T:
        """
        Call the Anthropic API, parse the JSON response, and validate it against
        the provided Pydantic model. Retries up to max_retries times on parse or
        validation failures before raising.
        """
        full_prompt = self._build_json_prompt(prompt, output_model)
        messages = [{"role": "user", "content": full_prompt}]

        last_error: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                logger.debug(
                    "LLM call attempt %d/%d | model=%s | output=%s",
                    attempt,
                    max_retries,
                    self.model,
                    output_model.__name__,
                )
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=4096,
                    system=system_prompt,
                    messages=messages,
                )
                raw_text = response.content[0].text.strip()

                # Strip markdown code fences if present
                if raw_text.startswith("```"):
                    lines = raw_text.split("\n")
                    raw_text = "\n".join(lines[1:-1]) if len(lines) > 2 else raw_text

                parsed = json.loads(raw_text)
                return output_model.model_validate(parsed)

            except json.JSONDecodeError as exc:
                last_error = exc
                logger.warning(
                    "Attempt %d: JSON decode error — %s", attempt, exc
                )
            except ValidationError as exc:
                last_error = exc
                logger.warning(
                    "Attempt %d: Pydantic validation error — %s", attempt, exc
                )
            except anthropic.APIError as exc:
                last_error = exc
                logger.error(
                    "Attempt %d: Anthropic API error — %s", attempt, exc
                )
                # Don't retry on auth / quota errors
                if hasattr(exc, "status_code") and exc.status_code in (401, 403, 429):
                    raise

        raise RuntimeError(
            f"LLM call failed after {max_retries} attempts "
            f"for {output_model.__name__}: {last_error}"
        ) from last_error

    @abstractmethod
    async def analyze(self, *args, **kwargs):
        pass

    def _build_json_prompt(self, prompt: str, output_model: Type[T]) -> str:
        schema = output_model.model_json_schema()
        return (
            f"{prompt}\n\n"
            "Respond ONLY with valid JSON matching this schema:\n"
            f"{json.dumps(schema, indent=2)}\n\n"
            "No preamble, no explanation, just the JSON."
        )
