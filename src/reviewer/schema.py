"""Strict review output contract."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    category: str
    severity: str
    message: str
    evidence: str
    side: str = "RIGHT"

    @classmethod
    def parse(cls, data: dict) -> "Finding":
        if not isinstance(data, dict) or set(data) not in (set(cls.__dataclass_fields__), set(cls.__dataclass_fields__) - {"side"}):
            raise ValueError("Unexpected finding fields")
        if type(data["line"]) is not int or data["line"] < 1:
            raise ValueError("Invalid line")
        for key in ("path", "category", "severity", "message", "evidence"):
            if not isinstance(data[key], str) or not data[key].strip():
                raise ValueError("Invalid " + key)
        if len(data["message"]) > 4000 or len(data["evidence"]) > 8000:
            raise ValueError("Finding text exceeds limits")
        if data["category"] not in {"correctness", "security", "reliability", "testing"}:
            raise ValueError("Invalid category")
        if data["severity"] not in {"low", "medium", "high", "critical"}:
            raise ValueError("Invalid severity")
        if data.get("side", "RIGHT") not in ("LEFT", "RIGHT"):
            raise ValueError("Invalid side")
        return cls(**data)
