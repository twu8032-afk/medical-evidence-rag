"""Local orchestration for the future controlled grounded-generation client."""

import json
from typing import Protocol

from pydantic import ValidationError

from app.answering.generation_prompt import SYSTEM_PROMPT, render_generation_prompt
from app.answering.generation_validator import validate_generation_response
from app.schemas.generation import GenerationRequest, GenerationResponse


class GenerationError(RuntimeError):
    """A safe generation failure that never includes prompt or evidence content."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class GenerationClient(Protocol):
    """Minimal boundary for a JSON-mode generation provider."""

    async def generate(self, prompt: str) -> str: ...


class MockGenerationClient:
    """Network-free test client returning a configured JSON response verbatim."""

    def __init__(self, response_json: str) -> None:
        self.response_json = response_json
        self.call_count = 0
        self.received_prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.call_count += 1
        self.received_prompts.append(prompt)
        return self.response_json


def render_controlled_generation_prompt(request: GenerationRequest) -> str:
    """Build the shared prompt envelope without creating a provider client."""

    return f"{SYSTEM_PROMPT}\n\n{render_generation_prompt(request)}"


def parse_and_validate_generation_response(
    request: GenerationRequest,
    raw_response: str,
) -> GenerationResponse:
    """Parse one provider response without exposing raw provider content on failure."""

    try:
        payload = json.loads(raw_response)
    except json.JSONDecodeError as error:
        raise GenerationError("generation_invalid_json", "Generation provider returned invalid JSON.") from error
    if not isinstance(payload, dict) or "evidence" in payload:
        raise GenerationError("generation_invalid_response", "Generation provider returned an invalid response schema.")

    try:
        response = GenerationResponse.model_validate(payload)
    except ValidationError as error:
        raise GenerationError("generation_invalid_response", "Generation provider returned an invalid response schema.") from error
    return validate_generation_response(request, response)


class ControlledGroundedGenerator:
    """Render authorized context once, call one injected client once, then validate JSON."""

    def __init__(self, client: GenerationClient) -> None:
        self._client = client

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        prompt = render_controlled_generation_prompt(request)
        raw_response = await self._client.generate(prompt)
        return parse_and_validate_generation_response(request, raw_response)
