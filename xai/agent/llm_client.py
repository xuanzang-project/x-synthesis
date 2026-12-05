from __future__ import annotations

import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


ALLOWED_STRATEGIES = {"compare_backends", "alternate_mapping_library"}
REQUIRED_FIELDS = {
    "hypothesis",
    "target_metric",
    "expected_effect",
    "risk",
    "strategy",
    "validation_method",
    "confidence",
}


class LLMError(RuntimeError):
    pass


class DeepSeekClient:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        retries: int = 2,
    ):
        self.api_key = os.environ.get("DEEPSEEK_API_KEY")
        self.base_url = (base_url or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).rstrip("/")
        self.model = model or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        try:
            self.timeout = float(timeout if timeout is not None else os.environ.get("DEEPSEEK_TIMEOUT", "120"))
        except ValueError as error:
            raise ValueError("DEEPSEEK_TIMEOUT must be a positive number") from error
        if not math.isfinite(self.timeout) or self.timeout <= 0 or retries < 0:
            raise ValueError("timeout must be positive and retries must be non-negative")
        self.retries = retries
        parsed = urllib.parse.urlparse(self.base_url)
        if (
            (parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "DeepSeek base URL must use HTTPS (localhost is allowed for testing) and "
                "must not embed credentials, a query, or a fragment"
            )

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def recommend(self, analysis: dict[str, Any]) -> list[dict]:
        if not self.api_key:
            return []
        request_body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return JSON only with a recommendations array of 1-3 objects. "
                        "Each object must have hypothesis, target_metric, expected_effect, "
                        "risk, strategy, validation_method, confidence. Strategies may only "
                        "be compare_backends or alternate_mapping_library. Do not output "
                        "commands or claim unmeasured improvements."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(analysis, sort_keys=True),
                },
            ],
        }
        data = json.dumps(request_body).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        response_data = self._send(request)
        try:
            outer = json.loads(response_data)
            content = outer["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            raise LLMError("DeepSeek returned malformed structured JSON") from error
        return self._validate(parsed)

    def _send(self, request: urllib.request.Request) -> bytes:
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                if error.code == 429 or 500 <= error.code < 600:
                    if attempt < self.retries:
                        retry_after = error.headers.get("Retry-After")
                        try:
                            delay = min(max(float(retry_after), 0.0), 10.0) if retry_after else 0.5 * (2**attempt)
                        except ValueError:
                            delay = 0.5 * (2**attempt)
                        time.sleep(delay)
                        continue
                raise LLMError(f"DeepSeek request failed with HTTP status {error.code}") from None
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt < self.retries:
                    time.sleep(min(0.5 * (2**attempt), 5.0))
                    continue
                raise LLMError(
                    f"DeepSeek request failed: {type(error).__name__}"
                ) from None
        raise LLMError("DeepSeek request failed after retries")

    @staticmethod
    def _validate(data: Any) -> list[dict]:
        if not isinstance(data, dict) or not isinstance(data.get("recommendations"), list):
            raise LLMError("DeepSeek response must contain a recommendations array")
        recommendations = data["recommendations"]
        if not 1 <= len(recommendations) <= 3:
            raise LLMError("DeepSeek must return between one and three recommendations")
        validated = []
        for item in recommendations:
            if not isinstance(item, dict) or set(item) != REQUIRED_FIELDS:
                raise LLMError("DeepSeek recommendation is missing required fields")
            if item["strategy"] not in ALLOWED_STRATEGIES:
                raise LLMError("DeepSeek recommendation requested an unsupported strategy")
            if item["target_metric"] not in {"area", "delay", "balanced", "power"}:
                raise LLMError("DeepSeek recommendation has an unsupported target metric")
            if any(not isinstance(item[field], str) or not item[field].strip() for field in REQUIRED_FIELDS - {"confidence"}):
                raise LLMError("DeepSeek recommendation text fields must be non-empty strings")
            confidence = item["confidence"]
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                raise LLMError("DeepSeek recommendation confidence must be between zero and one")
            validated.append(
                {
                    **{field: item[field].strip() for field in REQUIRED_FIELDS - {"confidence"}},
                    "confidence": float(confidence),
                    "evidence_status": "theoretical_not_experimentally_validated",
                    "source": "DeepSeek",
                }
            )
        return validated
