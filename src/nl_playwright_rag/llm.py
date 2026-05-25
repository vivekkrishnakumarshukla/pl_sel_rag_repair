from __future__ import annotations

import json
import re
from typing import Any

from .config import Settings, require_api_keys


class DeepSeekClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        if not settings.offline_mode:
            require_api_keys(settings, need_chat=True, need_embeddings=False)
            from openai import OpenAI
            self.client = OpenAI(
                api_key=settings.deepseek_api_key,
                base_url=settings.deepseek_base_url,
            )
        else:
            self.client = None

    def chat(self, system: str, user: str, *, json_mode: bool = False) -> str:
        if self.settings.offline_mode:
            return self._offline_response(system, user, json_mode=json_mode)

        kwargs: dict[str, Any] = {
            "model": self.settings.deepseek_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.settings.deepseek_temperature,
            "max_tokens": self.settings.deepseek_max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        response = self.client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""

    def chat_json(self, system: str, user: str) -> dict[str, Any]:
        text = self.chat(system, user, json_mode=True)
        return parse_json_object(text)

    def _offline_response(self, system: str, user: str, *, json_mode: bool = False) -> str:
        # This is deliberately simple. It validates the pipeline without pretending to be a real LLM.
        if "functional test flow" in system.lower() or "natural-language" in system.lower():
            method = _first_match(user, r"methodName:\s*([^\n]+)", "GeneratedTest")
            cls = _first_match(user, r"className:\s*([^\n]+)", "GeneratedClass")
            title = re.sub(r"([a-z])([A-Z])", r"\1 \2", method).strip().title()
            return json.dumps({
                "id": f"{cls}_{method}",
                "title": title,
                "sourceTestClass": cls,
                "sourceMethod": method,
                "summary": f"Validate {title.lower()} using data and page functions found in the source project.",
                "dataProviders": [],
                "dataRefs": [],
                "pageFunctions": [],
                "steps": [
                    {"step": 1, "page": "Application", "function": "open", "action": "Open the application under test.", "data": "BASE_URL", "expected": "Application is displayed."},
                    {"step": 2, "page": "Application", "function": "performBusinessAction", "action": f"Perform the business actions from source test method {method}.", "data": "YAML test data where applicable", "expected": "Action completes successfully."},
                    {"step": 3, "page": "Application", "function": "verifyExpectedResult", "action": "Verify the expected functional result from the source test.", "data": "Expected values from YAML or assertions", "expected": "Expected result is displayed."}
                ],
                "assertions": ["Expected functional result is satisfied."],
                "tags": ["generated", "offline"]
            }, indent=2)
        return json.dumps({"files": []}, indent=2)


def parse_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if not text:
        raise ValueError("LLM returned empty response")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if fenced:
        return json.loads(fenced.group(1))

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError(f"Unable to parse JSON object from LLM response:\n{text[:1000]}")


def _first_match(text: str, pattern: str, default: str) -> str:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else default
