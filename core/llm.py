import os
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from core.errors import LLMError
from core.logger import get_logger

log = get_logger("llm")

DEFAULT_MODEL = "claude-sonnet-4-20250514"


class _RetryableError(Exception):
    pass


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    retry=retry_if_exception_type(_RetryableError),
    reraise=True,
)
async def _call_claude_with_retries(
    system: str,
    messages: list[dict],
    model: str,
    max_tokens: int,
    response_format: str,
    tools: list[dict] | None,
) -> str:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise LLMError("ANTHROPIC_API_KEY not set")

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    body: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    if system:
        if response_format == "json":
            system += "\n\nRespond ONLY with valid JSON. No markdown, no backticks, no preamble."
        body["system"] = system
    if tools:
        body["tools"] = tools

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=body,
                timeout=120,
            )
        if response.status_code >= 500:
            raise _RetryableError(f"API returned {response.status_code}")
        if response.status_code >= 400:
            raise LLMError(f"Claude API error {response.status_code}: {response.text}")

        data = response.json()
        text_parts = [block["text"] for block in data["content"] if block["type"] == "text"]
        result = "\n".join(text_parts)

        if response_format == "json":
            result = result.strip().removeprefix("```json").removesuffix("```").strip()

        log.debug(f"LLM call: {data.get('usage', {})}")
        return result

    except _RetryableError:
        raise
    except httpx.HTTPError as e:
        raise LLMError(f"HTTP error calling Claude API: {e}")


async def call_claude(
    system: str = "",
    messages: list[dict] | None = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 4096,
    response_format: str = "text",
    tools: list[dict] | None = None,
) -> str:
    """Call Claude API and return text response."""
    try:
        return await _call_claude_with_retries(
            system=system,
            messages=messages or [],
            model=model,
            max_tokens=max_tokens,
            response_format=response_format,
            tools=tools,
        )
    except _RetryableError:
        raise LLMError("Claude API failed after retries")
