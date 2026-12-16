"""Stable source ID. Run from any working directory, without third-party packages."""
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = (
    ".gitignore", "requirements.txt", "start.cmd",
    "examples/*.json", "backend/**/*.py", "tests/**/*.py", "tools/*.py",
    "web/*.json", "web/*.ts", "web/index.html", "web/src/*", "web/tests/*.ts",
)
paths = sorted({p.relative_to(ROOT).as_posix() for pattern in PATTERNS
                for p in ROOT.glob(pattern) if p.is_file()})
lines = [f"{sha256((ROOT / p).read_bytes()).hexdigest()}  {p}\n" for p in paths]
digest = sha256("".join(lines).encode("utf-8")).hexdigest()
print(f"EnergySim source SHA256  {digest}")
print("".join(lines), end="")
