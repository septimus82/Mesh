"""``debug_look`` without a window: how the picture is cut and sized, where the boxes end up, what a request may say, and that a
part that fails is told. The real thing: tests/test_runtime_look_gpu.py."""

from __future__ import annotations

import base64
import io
import random
from types import SimpleNamespace
from typing import Any

import pytest

from engine import runtime_debug, runtime_look

pytestmark = pytest.mark.fast


def _answer(size: tuple[int, int] = (1200, 800), window: tuple[int, int] | None = None, **rows: tuple[float, ...]) -> dict[str, Any]:
    """A frame whose pixel (x, y from the top) is (x % 256, y % 256, x // 256 * 16 + y // 256), as OpenGL gives it: bottom row first."""
    w, h = size
    data = bytearray()
    for y in reversed(range(h)):
        for x in range(w):
            data += bytes((x % 256, y % 256, x // 256 * 16 + y // 256))
    return {"ok": True, "frame": (w, h, bytes(data)), "window": list(window or size), "on_screen": [
        {"id": name, "name": name, "box": box} for name, box in rows.items()]}


def _open(answer: dict[str, Any]) -> Any:
    from PIL import Image

    return Image.open(io.BytesIO(base64.b64decode(answer["picture"]["data"])))


def _place(pixel: tuple[int, int, int]) -> tuple[int, int]:
    return pixel[0] + pixel[2] // 16 * 256, pixel[1] + pixel[2] % 16 * 256


def test_a_part_is_cut_as_sharp_as_it_was_drawn_with_its_objects_boxes() -> None:
    whole = runtime_look.pack(_answer(thing=(600, 400, 660, 440)), width=600)
    assert whole["size"] == [600, 400] and whole["on_screen"][0]["box"] == [300, 180, 330, 200] and whole["on_screen_total"] == 1
    part = runtime_look.pack(_answer(thing=(600, 400, 660, 440), away=(0, 0, 50, 50)), width=600, box=(280, 160, 380, 260))
    picture = _open(part)
    assert part["size"] == [200, 200] == list(picture.size), "twice as sharp: the frame has two px for one"
    assert [row["id"] for row in part["on_screen"]] == ["thing"] and part["on_screen"][0]["box"] == [40, 40, 100, 80]
    assert _place(picture.getpixel((0, 0))) == (560, 320) and _place(picture.getpixel((199, 199))) == (759, 519)


def test_a_frame_with_more_pixels_than_the_window_keeps_the_boxes_right() -> None:
    """A screen at 125 %: 1,500 x 1,000 px drawn for a window of 1,200 x 800."""
    answer = runtime_look.pack(_answer((1500, 1000), (1200, 800), thing=(600, 400, 660, 440)), width=1000)
    x0, y0, x1, y1 = answer["on_screen"][0]["box"]
    assert answer["size"] == [1000, 667] and abs(x0 - 500) <= 1 and abs(x1 - 550) <= 1 and abs(y0 - 300) <= 1 and abs(y1 - 334) <= 1


def test_any_width_and_part_gives_a_picture_within_the_limits() -> None:
    rng = random.Random(2)
    frame = _answer((700, 420))
    for _ in range(60):
        box = tuple(rng.uniform(-50, 900) for _ in range(4)) if rng.random() < 0.7 else None
        answer = runtime_look.pack({**frame, "on_screen": [{"id": "a", "box": tuple(rng.uniform(-99, 999) for _ in range(4))}]},
                                   width=rng.randrange(-5, 5000), box=box)
        if answer["ok"] is not True:
            assert answer["reason"] == "invalid_box"
            continue
        w, h = answer["size"]
        assert 1 <= w <= 700 and h >= 1 and _open(answer).size == (w, h)
        assert all(0 <= r["box"][0] < r["box"][2] <= w and 0 <= r["box"][1] < r["box"][3] <= h for r in answer["on_screen"])


def test_the_nearest_forty_are_listed_and_the_words_come_without_a_picture() -> None:
    answer = _answer((400, 300), **{f"o{i}": (i, 0, i + 5, 5) for i in range(55)})
    del answer["frame"]
    packed = runtime_look.pack(answer)
    assert [row["id"] for row in packed["on_screen"]] == [f"o{i}" for i in range(40)] and packed["on_screen_total"] == 55
    assert "picture" not in packed and "window" not in packed


def test_a_large_picture_goes_as_a_jpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_look, "PNG_MAX", 100)
    answer = runtime_look.pack(_answer((400, 300)))
    assert answer["picture"]["mime_type"] == "image/jpeg" and _open(answer).format == "JPEG"


@pytest.mark.parametrize("box", [[1, 2, 3], "1,2,3,4", [1, 2, 3, None], [1, 2, 3, float("nan")], [1, 2, 3, True], 7, [1, 2, 3, 4, 5]])
def test_a_box_that_is_none_is_refused_before_anybody_is_asked(box: Any) -> None:
    assert runtime_debug.request_look("nowhere", box=box)["reason"] == "invalid_box"


def test_what_a_request_says_is_read_back_and_nonsense_is_not_given() -> None:
    asked = {"width": "640", "box": "1,2.5,30,40"}
    assert runtime_look.parse(asked) == {"width": 640, "box": (1.0, 2.5, 30.0, 40.0)}
    for wrong in ({"width": "wide", "box": "1,2"}, {"box": "a,b,c,d"}, {"box": "1,2,3,inf"}, {}):
        assert runtime_look.parse(wrong) == {"width": 960, "box": None}


def test_a_game_that_has_nothing_to_look_at_answers_part_by_part() -> None:
    answer = runtime_look.look(SimpleNamespace(width=100, height=50))  # type: ignore[arg-type]
    assert answer["ok"] is True and "switch_to" in answer["picture_failed"] and answer["window"] == [100, 50]
    assert all(answer[part]["available"] is False for part in ("on_screen", "game", "screen"))
    assert runtime_look.pack(answer)["on_screen"]["available"] is False
