from __future__ import annotations

import asyncio

import httpx

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"


class LlmError(Exception):
    pass


class Claude:
    def __init__(self, api_key: str) -> None:
        self._http = httpx.AsyncClient(timeout=60, headers={
            "x-api-key": api_key, "anthropic-version": API_VERSION, "content-type": "application/json"})

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call_tool(self, model: str, system: str, user: str, name: str, schema: dict,
                        max_tokens: int = 700) -> tuple[dict, int, int]:
        body = {"model": model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": user}],
                "tools": [{"name": name, "description": "Submit your structured report.", "input_schema": schema}],
                "tool_choice": {"type": "tool", "name": name}}
        last = "unknown"
        for attempt in range(3):
            try:
                r = await self._http.post(API_URL, json=body)
            except httpx.HTTPError as e:
                last = str(e)
            else:
                if r.status_code in (429, 500, 502, 503, 529):
                    last = f"http {r.status_code}"
                elif r.status_code != 200:
                    raise LlmError(f"http {r.status_code}: {r.text[:200]}")
                else:
                    j = r.json()
                    for b in j.get("content", []):
                        if b.get("type") == "tool_use" and b.get("name") == name:
                            u = j.get("usage") or {}
                            return b["input"], int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0))
                    raise LlmError("no tool_use block in response")
            await asyncio.sleep(1.5 * (2**attempt))
        raise LlmError(f"llm failed: {last}")
