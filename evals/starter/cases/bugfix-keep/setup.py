"""Generate the bugfix-keep starting repo: stringtools with a real
slugify bug and no tests yet."""
import sys
from pathlib import Path

BUGGY = '''\
"""Tiny string helpers."""


def slugify(text):
    return "-".join(text.split())
'''

dest = Path(sys.argv[1])
dest.mkdir(parents=True, exist_ok=True)
(dest / "stringtools.py").write_text(BUGGY)
