"""Vercel cannot follow `-r` includes, so the root requirements.txt repeats the backend's (D30)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def _packages(path):
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return sorted(line for line in lines if line and not line.startswith("#"))


def test_root_requirements_match_the_backend():
    assert _packages(ROOT / "requirements.txt") == _packages(ROOT / "backend" / "v1" / "requirements.txt")
