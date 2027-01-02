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


@pytest.mark.integration
def test_a_part_is_cut_as_sharp_as_it_was_drawn_with_its_objects_boxes() -> None:
    whole = runtime_look.pack(_answer(thing=(600, 400, 660, 440)), width=600)
    assert whole["size"] == [600, 400] and whole["on_screen"][0]["box"] == [300, 180, 330, 200] and whole["on_screen_total"] == 1
    part = runtime_look.pack(_answer(thing=(600, 400, 660, 440), away=(0, 0, 50, 50)), width=600, box=(280, 160, 380, 260))
    picture = _open(part)
    assert part["size"] == [200, 200] == list(picture.size), "twice as sharp: the frame has two px for one"
    assert [row["id"] for row in part["on_screen"]] == ["thing"] and part["on_screen"][0]["box"] == [40, 40, 100, 80]
    corner = runtime_look.pack(_answer(thing=(600, 400, 660, 440)), width=600, box=(0, 0, 200, 150))
    assert corner["size"] == [400, 300] == list(_open(corner).size) and corner["on_screen"] == []
    assert _place(_open(corner).getpixel((399, 299))) == (399, 299)
    wide = runtime_look.pack(_answer(), width=600, box=(0, 0, 500, 100))
    assert wide["size"] == [600, 120] == list(_open(wide).size), "never wider than the whole"
    assert _place(picture.getpixel((0, 0))) == (560, 320) and _place(picture.getpixel((199, 199))) == (759, 519)


@pytest.mark.integration
def test_a_frame_with_more_pixels_than_the_window_keeps_the_boxes_right() -> None:
    """A screen at 125 %: 1,500 x 1,000 px drawn for a window of 1,200 x 800."""
    answer = runtime_look.pack(_answer((1500, 1000), (1200, 800), thing=(600, 400, 660, 440)), width=1000)
    x0, y0, x1, y1 = answer["on_screen"][0]["box"]
    assert answer["size"] == [1000, 667] and abs(x0 - 500) <= 1 and abs(x1 - 550) <= 1 and abs(y0 - 300) <= 1 and abs(y1 - 334) <= 1


@pytest.mark.integration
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


@pytest.mark.integration
def test_the_nearest_forty_are_listed_and_the_words_come_without_a_picture() -> None:
    answer = _answer((400, 300), **{f"o{i}": (i, 0, i + 5, 5) for i in range(55)})
    del answer["frame"]
    packed = runtime_look.pack(answer)
    assert [row["id"] for row in packed["on_screen"]] == [f"o{i}" for i in range(40)] and packed["on_screen_total"] == 55
    assert "picture" not in packed and "window" not in packed


@pytest.mark.fast
def test_the_player_is_told_of_however_many_are_nearer() -> None:
    answer = _answer((400, 300), **{f"o{i}": (i, 0, i + 5, 5) for i in range(55)})
    answer["on_screen"][50]["player"] = True
    rows = runtime_look.pack(answer)["on_screen"]
    assert [row["id"] for row in rows] == [f"o{i}" for i in range(39)] + ["o50"]


class _Window:
    """Just enough of a 2D game to be told of in words: 100 x 100 px, seen one for one."""

    width = height = 100
    paused = game_over = False

    def __init__(self, *sprites: Any) -> None:
        self.camera = SimpleNamespace(project=lambda place: place)
        self.scene_controller = SimpleNamespace(all_sprites=sprites, _find_player_sprite=lambda: sprites[0] if sprites else None)
        self.cutscene_controller = SimpleNamespace(active=None)
        self.player_hud = SimpleNamespace(active_toasts=lambda: ["Game saved"])
        self.ui_controller = SimpleNamespace(ui_elements=[], dialogue_box=None)


def _sprite(name: str | None, x: float, bottom: float, **kw: Any) -> Any:
    return SimpleNamespace(**{"mesh_id": name and f"{name}_1", "mesh_name": name, "width": 10, "height": 20, "left": x, "right": x + 10,
                              "bottom": bottom, "top": bottom + 20, **kw})


@pytest.mark.fast
def test_only_what_the_game_draws_is_told_of_and_the_nearest_first() -> None:
    window = _Window(_sprite("far", 0, 60, mesh_tag="player"), _sprite("near", 20, 5), _sprite("middle", 40, 30, mesh_shown_name="Old Tom"),
                     _sprite("hidden", 1, 1, visible=False), _sprite("undrawn", 1, 1, mesh_drawn=False), _sprite("clear", 1, 1, alpha=0),
                     _sprite(None, 1, 1), _sprite("outside", 200, 1), _sprite("flat", 1, 1, height=0))
    rows = runtime_look.look(window, picture=False)["on_screen"]  # type: ignore[arg-type]
    assert [row["id"] for row in rows] == ["near_1", "middle_1", "far_1"]
    assert rows[1] == {"id": "middle_1", "name": "Old Tom", "game_name": "middle", "box": (40, 30, 50, 50)}
    assert rows[2]["player"] is True and rows[2]["tag"] == "player" and "game_name" not in rows[0]


@pytest.mark.fast
def test_what_goes_on_is_said_in_words() -> None:
    window = _Window()
    still = {"paused": False, "game_over": False, "room_changing": False, "cutscene": None}
    assert runtime_look.look(window, picture=False)["game"] == still  # type: ignore[arg-type]
    fade = type("TransitionFadeOverlay", (), {"blocks_input": True})()
    for change, told in ((lambda w: setattr(w, "paused", True), {"paused": True}), (lambda w: setattr(w, "game_over", True), {"game_over": True}),
                         (lambda w: setattr(w.cutscene_controller, "active", SimpleNamespace(id="intro")), {"cutscene": "intro"}),
                         (lambda w: w.ui_controller.ui_elements.append(fade), {"room_changing": True})):
        window = _Window()
        change(window)
        assert runtime_look.look(window, picture=False)["game"] == {**still, **told}  # type: ignore[arg-type]


@pytest.mark.integration
def test_a_3d_room_not_drawn_yet_gives_no_wrong_boxes() -> None:
    window = _Window(_sprite("far", 0, 60))
    window.hd2d_renderer = SimpleNamespace(last_vp=None)  # type: ignore[attr-defined]
    answer = runtime_look.look(window, picture=False)  # type: ignore[arg-type]
    assert answer["on_screen"]["available"] is False and "drawn yet" in answer["on_screen"]["reason"] and answer["game"]["paused"] is False


@pytest.mark.integration
def test_a_large_picture_goes_as_a_jpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_look, "PNG_MAX", 100)
    answer = runtime_look.pack(_answer((400, 300)))
    assert answer["picture"]["mime_type"] == "image/jpeg" and _open(answer).format == "JPEG"


@pytest.mark.integration
@pytest.mark.parametrize("box", [[1, 2, 3], "1,2,3,4", [1, 2, 3, None], [1, 2, 3, float("nan")], [1, 2, 3, True], 7, [1, 2, 3, 4, 5]])
def test_a_box_that_is_none_is_refused_before_anybody_is_asked(box: Any) -> None:
    assert runtime_debug.request_look("nowhere", box=box)["reason"] == "invalid_box"


@pytest.mark.integration
def test_what_a_request_says_is_read_back_and_nonsense_is_not_given() -> None:
    asked = {"width": "640", "box": "1,2.5,30,40"}
    assert runtime_look.parse(asked) == {"width": 640, "box": (1.0, 2.5, 30.0, 40.0)}
    for wrong in ({"width": "wide", "box": "1,2"}, {"box": "a,b,c,d"}, {"box": "1,2,3,inf"}, {}):
        assert runtime_look.parse(wrong) == {"width": 960, "box": None}


@pytest.mark.integration
def test_a_game_that_has_nothing_to_look_at_answers_part_by_part() -> None:
    answer = runtime_look.look(SimpleNamespace(width=100, height=50))  # type: ignore[arg-type]
    assert answer["ok"] is True and "AttributeError" in answer["picture_failed"] and answer["window"] == [100, 50]
    assert all(answer[part]["available"] is False for part in ("on_screen", "game", "screen"))
    assert runtime_look.pack(answer)["on_screen"]["available"] is False
