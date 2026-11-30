"""Generate the multi-file-feature starting repo: a hello module
with passing tests, and nothing else."""
import sys
from pathlib import Path

dest = Path(sys.argv[1])
(dest / "tests").mkdir(parents=True, exist_ok=True)
(dest / "hello.py").write_text('def greet(name):\n    return f"Hello, {name}!"\n')
(dest / "tests" / "test_hello.py").write_text(
    'from hello import greet\n\n\n'
    'def test_greet():\n'
    '    assert greet("Ada") == "Hello, Ada!"\n')
