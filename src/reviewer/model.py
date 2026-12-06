"""Minimal configurable OpenAI-compatible HTTP adapter; no automatic transmission."""
import json
import os
from urllib.request import Request, urlopen
from urllib.parse import urlparse

class HTTPModel:
    def __init__(self, endpoint: str, model: str, timeout: int = 60):
        url = urlparse(endpoint)
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Use HTTPS or a loopback HTTP endpoint")
        self.endpoint, self.model, self.timeout = endpoint, model, timeout

    def complete(self, prompt: str) -> str:
        payload = json.dumps({"model": self.model, "messages": [
            {"role": "system", "content": "You are a careful code reviewer. Return JSON only."},
            {"role": "user", "content": prompt}]}).encode()
        headers = {"Content-Type": "application/json"}
        if key := os.environ.get("REVIEW_API_KEY"):
            headers["Authorization"] = "Bearer " + key
        with urlopen(Request(self.endpoint, data=payload, headers=headers), timeout=self.timeout) as response:
            return json.load(response)["choices"][0]["message"]["content"]
