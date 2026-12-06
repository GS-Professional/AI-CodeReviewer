"""Strict review output contract."""
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    category: str
    severity: str
    message: str
    evidence: str

    @classmethod
    def parse(cls, data: dict) -> "Finding":
        if not isinstance(data, dict) or set(data) != set(cls.__dataclass_fields__):
            raise ValueError("Unexpected finding fields")
        if type(data["line"]) is not int or data["line"] < 1:
            raise ValueError("Invalid line")
        for key in ("path", "category", "severity", "message", "evidence"):
            if not isinstance(data[key], str) or not data[key].strip():
                raise ValueError("Invalid " + key)
        if data["category"] not in {"correctness", "security", "reliability", "testing"}:
            raise ValueError("Invalid category")
        if data["severity"] not in {"low", "medium", "high", "critical"}:
            raise ValueError("Invalid severity")
        return cls(**data)
