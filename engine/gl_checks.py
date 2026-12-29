"""Where the graphics driver is asked whether it refused something.

pyglet asks after every OpenGL call (its ``debug_gl``, on by default): half of a frame's time. A driver refuses the calls
that reserve memory or make an object (``CHECKED``), so ``install`` (engine.optional_arcade, once arcade is imported) keeps
the question for those and takes it off the rest. A refusal still raises pyglet's GLException where it happens, in arcade and
in a game's own code too, so what catches it (water off in this room, the room in 2D ...) works as with every check on.

An error left by a call nobody asked about is not blamed on the next one that is: it is taken away first and logged
(``earlier_calls``); a game asks about once a second as well (``frame``). A wrong call does nothing, by OpenGL's rules, and the game plays
on. Out of memory outside the checked calls is told to the player once. What draws the whole picture, and can draw it a
plainer way, asks after its drawing too (``Drawing``): a refused draw there would leave the screen black.

``MESH_GL_CHECK=1`` keeps every check (tests, tooling, and to find the call behind a logged error). It holds whatever the
process did before: a game that turns ``debug_gl`` off itself, ``python -O`` and a frozen program have no checks from
pyglet, and get the ones of ``CHECKED`` here.

It uses pyglet's internals (``pyglet.gl.lib``: ``_debug_gl``, ``errcheck``). Where they aren't as in the pyglet Mesh is
tested with, nothing is changed and one line says so (tests/test_gl_checks.py holds the tested one).
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Callable

from engine.log_utils import log_once
from engine.logging_tools import get_logger

logger = get_logger(__name__)

SWITCH = "MESH_GL_CHECK"
OUT_OF_MEMORY = 0x0505  # (GL_OUT_OF_MEMORY)
CHECKED = frozenset({
    # memory
    "glBufferData", "glBufferStorage", "glNamedBufferData", "glNamedBufferStorage",
    "glTexImage1D", "glTexImage2D", "glTexImage3D", "glTexImage2DMultisample", "glTexImage3DMultisample",
    "glTexStorage1D", "glTexStorage2D", "glTexStorage3D", "glTexStorage2DMultisample", "glTexStorage3DMultisample",
    "glCompressedTexImage1D", "glCompressedTexImage2D", "glCompressedTexImage3D", "glCopyTexImage1D", "glCopyTexImage2D",
    "glRenderbufferStorage", "glRenderbufferStorageMultisample", "glGenerateMipmap",
    # a picture sent to the card (a driver may reserve its memory only now), and memory shared with the program
    "glTexSubImage1D", "glTexSubImage2D", "glTexSubImage3D", "glCompressedTexSubImage2D", "glCompressedTexSubImage3D",
    "glMapBuffer", "glMapBufferRange",
    # objects
    "glGenBuffers", "glGenFramebuffers", "glGenQueries", "glGenRenderbuffers", "glGenSamplers", "glGenTextures",
    "glGenVertexArrays", "glCreateProgram", "glCreateShader", "glCompileShader", "glLinkProgram",
    "glFramebufferRenderbuffer", "glFramebufferTexture", "glFramebufferTexture2D", "glFramebufferTextureLayer",
    "glCheckFramebufferStatus",
})

ASK_EVERY = 60  # frames: the question waits for what the driver still has to take in, 0.1 ms in a full frame


def every_call() -> bool:
    return os.environ.get(SWITCH, "").strip() not in ("", "0")


def install() -> bool:
    """Ask after the CHECKED calls only, or after every one (``every_call``). False: pyglet isn't as expected, nothing done."""
    try:
        import pyglet.gl as gl  # noqa: PLC0415
        from pyglet.gl import lib  # noqa: PLC0415

        # (all of it read before anything is changed)
        functions = {name: getattr(gl, name) for name in dir(gl) if name.startswith("gl") and name != "glGetError"}
        linked = [f for f in map(_linked, functions.values()) if f is not None]
        if not isinstance(lib._debug_gl, bool) or not callable(lib.errcheck) or not callable(gl.glGetError) or not linked:
            raise AttributeError("its checks are kept elsewhere")
    except (ImportError, AttributeError) as exc:
        logger.warning("[Mesh][OpenGL] every call is checked, as pyglet does by itself: slower. This pyglet isn't the one "
                       "Mesh knows (%s)", exc)
        return False
    strict = every_call()
    lib._debug_gl = strict  # (read when a function is linked: most are at their first call)
    for function in linked:
        if strict:
            function.errcheck = lib.errcheck
        elif function.errcheck is not None:
            del function.errcheck
    if not strict:
        _ask_after({name: f for name, f in functions.items() if name in CHECKED})
    return True


def _linked(function: Any) -> Any:
    """The driver's function itself: ``function``, or what pyglet's stand-in for it found at its first call (else None)."""
    import ctypes  # noqa: PLC0415  # (not at the top: a web build has none, and the engine imports this module there)

    pointer = vars(ctypes)["_CFuncPtr"]
    found = function if isinstance(function, pointer) else getattr(function, "func", None)
    return found if isinstance(found, pointer) else None


def _ask_after(functions: dict[str, Any]) -> None:
    """Put a checked call in each one's place, wherever a module (pyglet's, arcade's, a game's) already holds it by name."""
    places = {id(f): _asking(name, f) for name, f in functions.items() if not hasattr(f, "mesh_checked")}
    for module in list(sys.modules.values()):
        names = getattr(module, "__dict__", {})
        for name in functions.keys() & names.keys():
            asking = places.get(id(names[name]))
            if asking is not None:
                names[name] = asking


def _asking(name: str, function: Callable[..., Any]) -> Callable[..., Any]:
    from pyglet.gl import lib  # noqa: PLC0415

    def call(*args: Any) -> Any:
        earlier_calls()
        result = function(*args)
        return lib.errcheck(result, call, args)  # (raises GLException: refused, or no window yet)

    call.__name__ = name
    vars(call)["mesh_checked"] = True
    return call


def earlier_calls() -> None:
    """Take away the errors of calls nobody asked about, each kind logged once."""
    gl = sys.modules.get("pyglet.gl")
    context = gl.current_context if gl is not None else None
    if gl is None or context is None:  # (no OpenGL, or no window yet)
        return
    for _ in range(8):  # (OpenGL may hold a few)
        error = gl.glGetError()
        if not error:
            return
        if error == OUT_OF_MEMORY and not hasattr(context, "mesh_short_of_memory"):
            context.mesh_short_of_memory = True  # (for ``frame``: the player is to be told)
        log_once(f"engine.gl_checks.{error:#06x}", f"[Mesh][OpenGL] an earlier OpenGL call was refused (error {error:#06x}). "
                 f"The game goes on. To find the call, start it with {SWITCH}=1", logger=logger, level=logging.ERROR)


class Drawing:
    """``with drawing:`` round the draws that make a whole picture: raises GLException after them if the driver refused one.
    Asked in the first frame, then every ``every`` frames, and in each one while it is refused (each needs its fallback)."""

    def __init__(self, every: int = 1) -> None:
        self._every = every
        self._wait = 0  # frames until it asks again

    def __enter__(self) -> None:
        if self._wait <= 0:
            earlier_calls()

    def __exit__(self, kind: Any, _error: Any, _trace: Any) -> None:
        if kind is not None:
            self._wait = 0
        elif self._wait > 0:
            self._wait -= 1
        else:
            _refused_draw()
            self._wait = self._every - 1


def _refused_draw() -> None:
    gl = sys.modules.get("pyglet.gl")
    context = gl.current_context if gl is not None else None
    if gl is None or context is None:
        return
    error = gl.glGetError()
    if error:
        if error == OUT_OF_MEMORY and not hasattr(context, "mesh_short_of_memory"):
            context.mesh_short_of_memory = True
        raise gl.GLException(f"the graphics driver refused to draw it (error {error:#06x}; {SWITCH}=1 finds the call)")


def frame(hud: Any) -> None:
    """Each frame, when it is drawn; now and then: was anything refused that nobody asked about? Out of memory: the player
    is told, once, on ``hud`` (the game's player_hud)."""
    gl = sys.modules.get("pyglet.gl")
    context = gl.current_context if gl is not None else None
    if context is None:
        return
    context.mesh_frames = getattr(context, "mesh_frames", 0) + 1
    if context.mesh_frames % ASK_EVERY == 0:
        earlier_calls()
    if hud is not None and getattr(context, "mesh_short_of_memory", False):
        from engine.i18n import tr  # noqa: PLC0415

        context.mesh_short_of_memory = False
        hud.enqueue_toast(tr("UI_GRAPHICS_MEMORY_FULL"), seconds=12.0)
