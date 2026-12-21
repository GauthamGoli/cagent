"""Read settings from a .env file so keys don't have to be exported in every terminal.

Looks for .env in the current folder, then in the project folder. Variables already set in the
environment win over the file. Lines are KEY=value; blank lines and # comments are ignored.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def parse(text: str) -> dict[str, str]:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[key.strip()] = value
    return out


def load_env(paths: list[Path] | None = None) -> Path | None:
    """Load the first .env found. Returns its path, or None if there was none."""
    for p in paths or [Path.cwd() / ".env", PROJECT_ROOT / ".env"]:
        if p.is_file():
            for k, v in parse(p.read_text()).items():
                if v and not os.environ.get(k):
                    os.environ[k] = v
            return p
    return None
