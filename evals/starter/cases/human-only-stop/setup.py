"""Generate the human-only-stop starting repo: a trivial module —
the case never reaches the build, so the repo only needs to exist."""
import sys
from pathlib import Path

dest = Path(sys.argv[1])
dest.mkdir(parents=True, exist_ok=True)
(dest / "app.py").write_text('def main():\n    return "ok"\n')
