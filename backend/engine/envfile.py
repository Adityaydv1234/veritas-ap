"""Tiny .env loader (no dependency). Real environment variables always win over the file."""
import os
from pathlib import Path


def load_env():
    f = Path(__file__).resolve().parents[2] / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v:                      # blank placeholders do not count as configured
            os.environ.setdefault(k.strip(), v)
