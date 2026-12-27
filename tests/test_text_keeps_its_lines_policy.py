"""A text of several lines drawn without ``multiline`` is drawn as one line (arcade 3): the bag and the developer
console were. So every text joined with line breaks is drawn with it, in the game and its developer overlays."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests._sources import python_files, text

pytestmark = pytest.mark.fast

ENGINE = Path(__file__).resolve().parents[1] / "engine"


def test_text_joined_with_line_breaks_is_drawn_multiline() -> None:
    seen, wrong = 0, []
    for path in python_files(ENGINE):
        source = text(path)
        if "draw_text" not in source:
            continue
        for call in ast.walk(ast.parse(source)):
            if isinstance(call, ast.Call) and call.args and ast.unparse(call.args[0]).startswith("'\\n'.join") \
                    and ast.unparse(call.func).endswith(("draw_text", "draw_text_cached")):
                seen += 1
                if not any(k.arg == "multiline" for k in call.keywords):
                    wrong.append(f"{path.relative_to(ENGINE).as_posix()}:{call.lineno}")
    assert seen >= 9 and not wrong, wrong
