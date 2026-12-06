"""Guards for what may never enter this public repository."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_SUFFIXES = {
    ".pack",
    ".esf",
    ".dds",
    ".rigid_model_v2",
    ".variantmeshdefinition",
    ".hex",
    ".ppd",
    ".pbd",
    ".ptd",
    ".npy",
    ".npz",
    ".dylib",
    ".dll",
    ".exe",
    ".so",
}
MAX_BYTES = 3 * 1024 * 1024


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        files = [ROOT / p for p in out.decode().split("\0") if p]
        if files:
            return files
    except (OSError, subprocess.CalledProcessError):
        pass
    return [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


def test_no_game_data_or_binaries():
    bad = [str(p.relative_to(ROOT)) for p in tracked_files() if p.suffix.lower() in FORBIDDEN_SUFFIXES]
    assert not bad, f"game data / binaries must not be committed: {bad}"


def test_no_large_files():
    big = [(str(p.relative_to(ROOT)), p.stat().st_size) for p in tracked_files() if p.stat().st_size > MAX_BYTES]
    assert not big, f"files over {MAX_BYTES} bytes: {big}"


def test_no_machine_paths():
    pat = re.compile(r"(/Users/[A-Za-z0-9_.-]+/|/home/[a-z0-9_-]+/|[A-Z]:\\\\Users\\\\)")
    hits = []
    for p in tracked_files():
        if p.suffix in {".py", ".sh", ".md", ".json", ".csv", ".toml", ".yml", ".yaml", ".txt"}:
            for i, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                if pat.search(line) and "test_repo_hygiene" not in p.name:
                    hits.append(f"{p.relative_to(ROOT)}:{i}")
    assert not hits, f"absolute machine paths found: {hits[:20]}"
