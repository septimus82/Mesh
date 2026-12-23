
def _dict_diffs(expected: dict, actual: dict, *, prefix: str = "") -> list[str]:
    diffs: list[str] = []
    for key in sorted(expected.keys()):
        path = f"{prefix}{key}"
        if key not in actual:
            diffs.append(f"missing {path}")
            continue
        exp = expected[key]
        act = actual[key]
        if isinstance(exp, dict) and isinstance(act, dict):
            diffs.extend(_dict_diffs(exp, act, prefix=f"{path}."))
            continue
        if exp != act:
            diffs.append(f"mismatch {path}: expected={exp!r} actual={act!r}")
    return diffs


def _single_line_error(text: str) -> str:
    return text.replace("\n", " ").replace("\r", "")
