"""Conservative preflight guard, not a guarantee that a diff contains no secrets."""
import re
from pathlib import PurePosixPath

_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|(?:api[_-]?key|access[_-]?token|password|client[_-]?secret)\s*[:=]\s*['\"][^'\"\r\n]{8,}['\"]",
    re.IGNORECASE,
)

def sensitive_diff(path: str, patch: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return (name == ".env" or name.startswith(".env.") or
            name in {"id_rsa", "id_ed25519", "credentials.json", "secrets.json"} or
            name.endswith((".pem", ".p12", ".pfx", ".key")) or bool(_SECRET.search(patch)))
