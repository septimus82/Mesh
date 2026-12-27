from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

import pytest

from tests._sources import python_files, text

pytestmark = pytest.mark.fast

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _find_duplicate_tests(source: str, *, path: str) -> list[str]:
    tree = ast.parse(source, filename=path)
    duplicates: list[str] = []

    module_tests: dict[str, list[int]] = defaultdict(list)
    class_tests: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            module_tests[node.name].append(node.lineno)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    class_tests[node.name][child.name].append(child.lineno)

    for name, lines in module_tests.items():
        if len(lines) > 1:
            duplicates.append(f"{path}: {name} defined at lines {lines}")
    for class_name, methods in class_tests.items():
        for name, lines in methods.items():
            if len(lines) > 1:
                duplicates.append(f"{path}: {class_name}.{name} defined at lines {lines}")
    return duplicates


def test_duplicate_test_name_scanner_flags_synthetic_duplicate() -> None:
    source = """
def test_same():
    pass

def test_same():
    pass

class TestExample:
    def test_case(self):
        pass

    def test_case(self):
        pass
"""

    assert _find_duplicate_tests(source, path="synthetic.py") == [
        "synthetic.py: test_same defined at lines [2, 5]",
        "synthetic.py: TestExample.test_case defined at lines [9, 12]",
    ]


# A test_ name after def (async def too; blanks or backslash-newlines between), or assigned at a line start. Only the defs
# can make _find_duplicate_tests report; an assignment just gets its file parsed.
_DEFINED_TEST_NAME = re.compile(r"\bdef[\s\\]+(test_\w*)|^[ \t]*(test_\w*)[ \t]*[:=]", re.MULTILINE)


def _may_define_a_test_name_twice(source: str) -> bool:
    """Whether ``source`` can hold what _find_duplicate_tests reports, so it must be parsed: a test_ name defined twice in
    one scope is spelled twice after ``def``. Two such spellings anywhere (other classes, strings) only cost a parse.
    Non-ASCII source is always parsed: the parser NFKC-normalises identifiers, so another spelling can be the same name."""
    if not source.isascii():
        return True
    names = [defined or assigned for defined, assigned in _DEFINED_TEST_NAME.findall(source)]
    return len(names) != len(set(names))


def test_the_pre_check_flags_every_file_the_scanner_reports() -> None:
    reported = {  # each: what _find_duplicate_tests reports, so the pre-check must flag it
        "def": "def test_a():\n    pass\n\ndef test_a():\n    pass\n",
        "async def": "async def test_a():\n    pass\n\nasync def test_a():\n    pass\n",
        "def and async def": "def test_a():\n    pass\n\nasync def test_a():\n    pass\n",
        "methods": "class T:\n    def test_a(self):\n        pass\n\n    def  \\\n  test_a(self):\n        pass\n",
        "NFKC spelling": "def test_a():\n    pass\n\ndef \uff54est_a():\n    pass\n",
    }
    for kind, source in reported.items():
        assert _find_duplicate_tests(source, path="s.py"), kind
        assert _may_define_a_test_name_twice(source), kind
    unique = "def test_a():\n    pass\n\nclass T:\n    def test_b(self):\n        pass\n"
    assert not _find_duplicate_tests(unique, path="s.py") and not _may_define_a_test_name_twice(unique)
    # Not reported by the scanner, parsed anyway: the verdict stays the scanner's.
    for source in ("def test_a():\n    pass\n\ntest_a = 1\n", "test_a = 1\ntest_a: int = 2\n",
                   "class A:\n    def test_a(self):\n        pass\n\nclass B:\n    def test_a(self):\n        pass\n"):
        assert not _find_duplicate_tests(source, path="s.py") and _may_define_a_test_name_twice(source)


def test_no_duplicate_test_names_in_module_or_class_scope() -> None:
    duplicates: list[str] = []
    for path in python_files(_REPO_ROOT / "tests"):
        if not path.name.startswith("test"):
            continue
        rel_path = path.relative_to(_REPO_ROOT).as_posix()
        source = text(path)
        if not _may_define_a_test_name_twice(source):  # (~2 s of parsing saved: most files define each name once)
            continue
        duplicates.extend(_find_duplicate_tests(source, path=rel_path))

    assert duplicates == []
