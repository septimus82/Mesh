import fnmatch
import importlib.abc
import inspect
import itertools
import linecache
import os
import shutil
import sys
from unittest.mock import MagicMock, patch

import pytest

# Tests ask the graphics driver after every OpenGL call, so a wrong call of Mesh's fails where it is made; a game asks only
# after the calls that can be refused (engine/gl_checks.py; tests/test_gl_checks*.py run that way, in child processes).
os.environ.setdefault("MESH_GL_CHECK", "1")

# The test process is DPI-unaware, as Mesh's default entry points are (#304), before pyglet or arcade is imported:
# otherwise, when the first test module collected imported arcade before any engine code, pyglet.display made the
# whole process per-monitor DPI-aware, and on a scaled display (125%) window sizes and mouse positions stopped matching
# what the tests compute, failing tests by collection order (#861, the batcher GPU pair). It imports no arcade, so
# MESH_TEST_BLOCK_ARCADE is unaffected.
from engine.dpi_bootstrap import set_process_dpi_unaware  # noqa: E402

set_process_dpi_unaware()

# Tests never use the sound card (Milestone 13): XAudio2 raised "Critical Error" (0x80070490, the audio device went
# away) asynchronously into whichever test was running, and test sounds could play on the owner's speakers.
# Set before pyglet.media is first imported. MESH_TEST_REAL_AUDIO=1 keeps the system's driver.
if os.getenv("MESH_TEST_REAL_AUDIO") != "1" and os.getenv("MESH_TEST_BLOCK_ARCADE") != "1":
    try:
        import pyglet

        pyglet.options["audio"] = ("silent",)
    except ImportError:
        pass

from engine.behaviours import load_builtin_behaviours  # noqa: E402

# The test run's windows are hidden (``_windows_never_shown``), and on Windows a hidden window must never activate
# either: pyglet's own SetWindowPos calls activated them and took the keyboard from whatever the person was using
# (tooling/hidden_windows.py). Before any window, so pyglet.window picks it up whenever it is imported.
if os.getenv("MESH_TEST_BLOCK_ARCADE") != "1":
    try:
        from tooling.hidden_windows import no_activate

        no_activate()
    except ImportError:  # no pyglet: nothing opens windows
        pass

# The studies' animated WebP clips are for a person to look at and nothing asserts on them; encoding them was a large
# part of the GPU lane (#422). Their frames are still drawn. MESH_REVIEW_MEDIA=1 writes them (tooling/review_media.py).
os.environ.setdefault("MESH_REVIEW_MEDIA", "0")

# A verify-all the suite runs (the shared audit run, the synthetic-repo tests) skips its fast tier instead of starting
# it inside itself. The suite says so explicitly: verify-all no longer guesses from "pytest" in sys.modules, which a
# stray import in CI's verify-all could have satisfied, dropping D9's fast-tier gate (#693).
os.environ["MESH_VERIFY_IN_TEST_SUITE"] = "1"


class _ArcadeBlocker(importlib.abc.MetaPathFinder):
    """Block arcade imports for headless-fast enforcement."""

    def find_spec(self, fullname, path=None, target=None):  # noqa: ANN001
        if fullname == "arcade" or fullname.startswith("arcade."):
            raise ModuleNotFoundError(f"No module named '{fullname}'")
        return None


if os.getenv("MESH_TEST_BLOCK_ARCADE") == "1":
    for key in list(sys.modules):
        if key == "arcade" or key.startswith("arcade."):
            del sys.modules[key]
    sys.meta_path.insert(0, _ArcadeBlocker())

_FAST_TEST_NODEIDS = (
    "test_behaviour_loading_contract.py",
    "test_optional_arcade_is_centralized.py",
    "test_tooling_no_runtime_entrypoints.py",
    "test_tooling_test_tiers_cli.py",
    "test_no_arcade_static_imports_policy.py",
)
_INTEGRATION_NODEID_PARTS = (
    "perf_run",
    "replay_",
    "guard_patrol",
    "combat_tutorial",
    "micro_stealth",
    "world_links",
    "scene_loader",
)
_SLOW_NODEID_PARTS = (
    "help_regressions",
    "release_contract",
    "wheel_bundles_engine_data",
)


@pytest.fixture
def private_server_temp(monkeypatch):
    """The temp folder for server processes a test starts and kills outright (tests/net_tmp): their children inherit
    TMP/TEMP/TMPDIR from here, and the folder is removed after the test, passing or failing."""
    from tests.net_tmp import private_temp

    with private_temp() as (env, base):
        for key in ("TMP", "TEMP", "TMPDIR"):
            monkeypatch.setenv(key, env[key])
        yield base


@pytest.fixture
def editor_ui_state_in_tmp(monkeypatch, tmp_path):
    """For a test whose editor has no project of its own: the editor saves its UI state (docks, open panels) under its
    repo root's .mesh/, which is then the checkout's (D-07)."""
    monkeypatch.setenv("MESH_EDITOR_UI_STATE_PATH", str(tmp_path / "editor_ui_state.json"))


@pytest.fixture
def builtin_behaviours_loaded():
    """Explicitly load builtin behaviours for tests that need the registry."""
    load_builtin_behaviours()


@pytest.fixture(autouse=True)
def _around_every_test(request):
    """What every test gets. One fixture, not one each: pytest's own work for five was a tenth of what a small test takes."""
    from engine.monster.battle_sprite_view import clear_clip_sheet_texture_cache
    from engine.repo_root import clear_launched_project_root

    node = request.node
    if node.get_closest_marker("builtin_behaviours"):
        load_builtin_behaviours()
    # tooling/test_tiers.py sets MESH_GL_SOFTWARE=1 when the gpu lane's renderer is a software one (CI's Mesa):
    # a test that needs a physical GPU says so in the lane's skip list instead of failing or passing there.
    if os.getenv("MESH_GL_SOFTWARE") == "1" and node.get_closest_marker("gpu_hardware") is not None:
        pytest.skip("needs a physical GPU: this lane's GL is a software renderer")
    clear_clip_sheet_texture_cache()
    # game_launch / GameWindow / main menu pin the launch root and write
    # os.environ["MESH_REPO_ROOT"] directly; without this, later tests resolve
    # config.json from a dead tmp project.
    before = os.environ.get("MESH_REPO_ROOT")
    yield
    clear_clip_sheet_texture_cache()
    clear_launched_project_root()
    if before is not None:
        os.environ["MESH_REPO_ROOT"] = before
    try:
        from engine.paths import reset_path_caches

        reset_path_caches()
    except Exception:
        pass


@pytest.fixture(scope="module", autouse=True)
def _undo_launched_project_root_pin_per_module():
    # The same for a module's own fixtures: a module-scoped fixture that opens a GameWindow pins the root before any
    # test's "before" above is taken, so each test put the pin back, and every later module ran on that dead project
    # (#680). Set up before the module's fixtures, so undone after them.
    before = os.environ.get("MESH_REPO_ROOT")
    yield
    from engine.repo_root import clear_launched_project_root

    clear_launched_project_root()
    if before is not None:
        os.environ["MESH_REPO_ROOT"] = before


@pytest.fixture(scope="session", autouse=True)
def _no_ambient_step_budget_enforcement():
    # CI's verify-all step sets MESH_VERIFY_BUDGET_ENFORCE=1 and the fast tier it runs inherits it. Since #422 F13 an
    # enforced verify-all fails without budgets or with a budgeted step that didn't run, which every seeded test repo
    # is; tests that judge the budgets set the variable themselves.
    saved = os.environ.pop("MESH_VERIFY_BUDGET_ENFORCE", None)
    yield
    if saved is not None:
        os.environ["MESH_VERIFY_BUDGET_ENFORCE"] = saved


# The variables that say where a run reads and writes a person's projects, settings, saves and project root. An
# inherited one that points outside a temp folder would make the whole suite write there (the guard below watches the
# checkout, not that place), so the session replaces it (TD3-T0a).
_PRIVATE_ENV = ("MESH_PROJECTS_PATH", "MESH_USER_DIR", "MESH_PROJECTS_DIR", "MESH_USER_DATA_HOME",
                "MESH_RUNTIME_SETTINGS_PATH", "MESH_SETTINGS_PATH", "MESH_SAVE_DIR", "MESH_REPO_ROOT")


def _foreign_env_names(environ, safe_roots) -> list[str]:
    """The ``_PRIVATE_ENV`` variables set in ``environ`` to a path that is in none of ``safe_roots``."""
    safe = [os.path.normcase(os.path.realpath(root)) for root in safe_roots]
    names = []
    for key in _PRIVATE_ENV:
        value = (environ.get(key) or "").strip()
        path = os.path.normcase(os.path.realpath(value)) if value else ""
        if path and not any(path == root or path.startswith(root + os.sep) for root in safe):
            names.append(key)
    return names


@pytest.fixture(scope="session", autouse=True)
def _private_recent_projects(tmp_path_factory, pytestconfig):
    # The recent-projects list lives in the user's profile; tests must never touch the real one.
    import os
    import tempfile

    user = tmp_path_factory.mktemp("mesh_user")
    # An inherited variable pointing outside a temp folder is replaced by the private value below (MESH_REPO_ROOT:
    # by none, which is how a clean shell runs the suite). One line each, and the session goes on.
    replaced = {key: os.environ.pop(key)
                for key in _foreign_env_names(os.environ, (tempfile.gettempdir(), tmp_path_factory.getbasetemp()))}
    capture = pytestconfig.pluginmanager.get_plugin("capturemanager")
    for key, value in replaced.items():
        line = f"[tests/conftest.py] ignoring inherited {key}={value} (outside a temp folder); the session uses its own."
        if capture is None:
            print(line)
        else:
            with capture.global_and_fixture_disabled():
                print(line)
    added = {key: value for key, value in (("MESH_PROJECTS_PATH", str(user / "projects.json")),
                                           ("MESH_USER_DIR", str(user)),
                                           ("MESH_PROJECTS_DIR", str(user / "Mesh Projects")),
                                           # an exported game's per-player saves and settings
                                           ("MESH_USER_DATA_HOME", str(user / "data")),
                                           # a game window or stub with no project folder saves to <cwd>/saves
                                           # otherwise: a test's save, or at least an empty folder, in the checkout
                                           ("MESH_SAVE_DIR", str(user / "saves")),
                                           # the game's settings (volume, fog, flicker...) save to the repo's
                                           # tracked user_settings.json otherwise
                                           ("MESH_RUNTIME_SETTINGS_PATH", str(user / "user_settings.json")),
                                           # the player's own keys, in the checkout's artifacts/ otherwise: keys changed
                                           # there by hand made window tests fail
                                           ("MESH_SETTINGS_PATH", str(user / "keys.json")))
             if not os.environ.get(key)}
    os.environ.update(added)
    yield
    for key in added:
        os.environ.pop(key, None)
    os.environ.update(replaced)


_save_folders = itertools.count(1)


@pytest.fixture(scope="module", autouse=True)
def _net_server_gc(request):
    # A test module that hosts a net server inside pytest: a full collection of the session's millions of objects would
    # stop its loop past the 5 s that drops every player (tests/net_gc.py). Set up before the module's own fixtures.
    from tests.net_gc import is_net_test_module, server_safe_gc

    if not is_net_test_module(request.module.__name__):
        yield
        return
    with server_safe_gc():
        yield


@pytest.fixture(scope="module", autouse=True)
def _saves_of_its_own_per_module(tmp_path_factory, _private_recent_projects):
    # Each test module saves to a folder of its own (made when something is saved): one shared by the session, or
    # inherited from the shell, still held another module's saves, and the title menu offered Continue for them.
    with pytest.MonkeyPatch.context() as env:
        env.setenv("MESH_SAVE_DIR", str(tmp_path_factory.getbasetemp() / "module_saves" / str(next(_save_folders))))
        yield


@pytest.fixture(scope="session", autouse=True)
def _repo_projects_json_untouched(tmp_path_factory, pytestconfig):
    # Tests have leaked last_root into the tracked projects.json three times, and settings into the tracked
    # user_settings.json; fail loudly instead of shipping either.
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    paths = [root / "projects.json", root / "user_settings.json"]
    before = [path.read_bytes() if path.exists() else None for path in paths]
    # The session's own pytest folders are not the tests' writes, wherever they are: verify-demo runs pytest with
    # --basetemp and cache_dir under artifacts/ (engine/tooling_runtime/verify_demo.py).
    own = [tmp_path_factory.getbasetemp()]
    if pytestconfig.pluginmanager.has_plugin("cacheprovider"):  # (cache_dir is unknown under -p no:cacheprovider)
        own.append(pytestconfig.rootpath / pytestconfig.getini("cache_dir"))
    cwd = Path.cwd()  # (a run from tests/ writes tests/saves, which git ignores too)
    ignored_before = _watched_entries(root, cwd, own)
    yield
    for path, was in zip(paths, before):
        if (path.read_bytes() if path.exists() else None) != was:
            pytest.fail(f"test session modified {path}; write to tmp_path instead", pytrace=False)
    written = _changed_entries(ignored_before, _watched_entries(root, cwd, own))
    if written:
        pytest.fail(f"Session guard (tests/conftest.py), not the test this error is reported on: some test in this "
                    "session wrote into the git-ignored .mesh/, saves/ or artifacts/ of the checkout or the run's folder "
                    f"({len(written)} paths). Write to tmp_path instead.\n  " + "\n  ".join(written[:30]), pytrace=False)


# Git-ignored, so git status never shows a test's writes there, but the checkout's own (D-07, #794/#795): its project
# lock and live-session record (.mesh/, which a person's Mesh Studio uses), the game's saves when it runs from the
# checkout (saves/: a test's save there made the title menu offer Continue to the next run, S6b) and its reports
# (artifacts/). A .mesh/ or saves/ file counts when added, removed or rewritten; an artifacts/ entry when added or
# removed only, since the runner itself streams its log into a file there while the session runs
# (tooling/pytest_fast.py, tooling/test_tiers.py). A new folder counts too, an empty saves/ included: a game window
# with no project folder makes one where it runs (engine.save_runtime.storage), and the session's MESH_SAVE_DIR
# (_private_recent_projects) is what keeps that out of the checkout, so one that appears means a test got round it
# (TD3-T0a; before, it didn't count as it offers no Continue). The run's own folder is watched as well as the
# checkout (they differ when pytest runs from tests/).
_CHECKOUT_IGNORED = (".mesh", "saves", "artifacts")


def _checkout_ignored_entries(root, skip=(), where=None) -> dict:
    """The entries under .mesh/, saves/ and artifacts/ of ``where`` (default: the checkout ``root``), leaving out the
    folders in ``skip``. Named relative to ``root``, or in full when ``where`` is not under it."""
    skipped = {os.path.normcase(os.path.abspath(path)) for path in skip}
    where = root if where is None else where
    entries: dict = {}
    for top in _CHECKOUT_IGNORED:
        for folder, dirs, files in os.walk(where / top):  # (os.walk skips folders it can't list)
            dirs[:] = [name for name in dirs if os.path.normcase(os.path.abspath(os.path.join(folder, name))) not in skipped]
            rel = os.path.relpath(folder, root).replace("\\", "/")
            if rel.startswith(".."):
                rel = os.path.abspath(folder).replace("\\", "/")
            entries[rel] = None
            entries.update((f"{rel}/{name}", None) for name in dirs)
            for name in files:
                try:
                    stat = os.stat(os.path.join(folder, name)) if top != "artifacts" else None
                except FileNotFoundError:  # removed while listed: absent
                    continue
                entries[f"{rel}/{name}"] = stat and (stat.st_size, stat.st_mtime_ns)
    return entries


def _watched_entries(root, cwd, skip=()) -> dict:
    """``_checkout_ignored_entries`` of the checkout and, when it is another folder, of the run's ``cwd``."""
    entries = _checkout_ignored_entries(root, skip)
    if os.path.normcase(os.path.realpath(cwd)) != os.path.normcase(os.path.realpath(root)):
        entries.update(_checkout_ignored_entries(root, skip, where=cwd))
    return entries


def _changed_entries(before: dict, after: dict) -> list[str]:
    missing = object()
    return sorted(key for key in before.keys() | after.keys() if before.get(key, missing) != after.get(key, missing))


@pytest.fixture(scope="session", autouse=True)
def _windows_never_shown():
    # Tests that need a real GL window (a GameWindow, the shadow bench) get a hidden one: a test run never puts a
    # window on the owner's desktop or takes focus from what they are doing (Milestone 13). A shown window
    # also failed one test intermittently, when the owner's own clicks reached it. MESH_TEST_SHOW_WINDOWS=1
    # shows them, for debugging.
    if os.getenv("MESH_TEST_SHOW_WINDOWS") == "1" or os.getenv("MESH_TEST_BLOCK_ARCADE") == "1":
        yield
        return
    try:
        import pyglet.window
    except ImportError:  # no arcade/pyglet: nothing opens windows
        yield
        return
    original = pyglet.window.Window.__init__

    def hidden(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        kwargs["visible"] = False
        original(self, *args, **kwargs)

    pyglet.window.Window.__init__ = hidden
    yield
    pyglet.window.Window.__init__ = original


@pytest.fixture(scope="session")
def unmarked_test_nodeids(pytestconfig):
    return list(getattr(pytestconfig, "_mesh_unmarked_nodeids", []))


@pytest.fixture(scope="session")
def fast_tests_outside_rule(pytestconfig):
    return list(getattr(pytestconfig, "_mesh_fast_tests_outside_rule", []))


@pytest.fixture(scope="session")
def gl_opt_in_unmarked(pytestconfig):
    return list(getattr(pytestconfig, "_mesh_gl_opt_in_unmarked", []))


@pytest.fixture(scope="session")
def never_runs_nodeids(pytestconfig):
    return list(getattr(pytestconfig, "_mesh_never_runs", []))


@pytest.fixture(scope="session")
def lane_collection(pytestconfig):
    """``(whole, rows)``: whether this run collected the whole suite, and each collected test's module and marker names
    (before ``-m``/``-k`` deselect any), from which every lane's selection can be counted (#648)."""
    return (getattr(pytestconfig, "_mesh_whole_suite", False), list(getattr(pytestconfig, "_mesh_lane_rows", [])))


@pytest.fixture(scope="session")
def _hd2d_starter(tmp_path_factory):
    from engine.project_scaffold import create_project

    root = tmp_path_factory.mktemp("hd2d_starter") / "game"
    create_project(root, "Game", template_id="hd2d_rpg")
    return root


@pytest.fixture
def hd2d_game(_hd2d_starter, tmp_path):
    """A new HD-2D starter project of the test's own, at ``tmp_path / "game"``: a copy of the session's one (making it takes
    0.3 s). A test of the template itself makes its own."""
    return shutil.copytree(_hd2d_starter, tmp_path / "game")


@pytest.fixture(scope="session")
def _previews():
    return {}


@pytest.fixture
def previews_drawn_once(monkeypatch, _previews):
    """Importing a model draws its preview picture, 50 ms of pixels a time. The tests of the catalogue import the same few
    models some fifty times: each is drawn once a session. Kept by everything the picture is drawn from (its triangles
    and textures), so a changed model still gets its own."""
    from engine.hd2d import catalog

    draw = catalog._preview_bytes

    def kept(model):
        key = tuple((part.vertices.tobytes(), part.indices.tobytes(), part.material.repeat, part.material.image and
                     (part.material.image.mode, part.material.image.size, part.material.image.tobytes()))
                    for part in model.parts)
        if key not in _previews:
            _previews[key] = draw(model)
        return _previews[key]

    monkeypatch.setattr(catalog, "_preview_bytes", kept)


@pytest.fixture(scope="session")
def exception_policy_scan():
    """One exception-policy scan of the repository, shared by the tests that only read it (a scan takes seconds). The
    import scan of tests/test_layer_boundaries.py reads the same files, so it is given their trees: parsed once, not twice."""
    from pathlib import Path

    from tests.test_layer_boundaries import read_module
    from tooling.scan_exception_policies import scan

    return scan(["engine", "mesh_cli", "tooling"], repo_root=Path(__file__).resolve().parent.parent, seen=read_module)


@pytest.fixture(scope="session")
def verify_all_audit_artifacts(tmp_path_factory):
    """The reports of one ``verify-all`` of this checkout, shared by the audit tests that only read them (#422: each
    used to run its own, 16 whole verify-alls in one process). Read-only: no test writes into the folder."""
    from tests._verify_all_audit import run_once

    return run_once(tmp_path_factory.mktemp("verify_all_audit") / "artifacts")


def _may_hold_fast_tests(path, seen: dict) -> bool:
    """Whether a test module can contain fast tests: it says "fast" somewhere (any case: marks, aliases, base classes),
    or it is one of the modules marked fast below. The full run checks this for every test (see the hook below)."""
    if path not in seen:
        from tests._sources import text  # (the checks that read every test file ask for the same texts later)

        rel = path.as_posix()
        seen[path] = any(part in rel for part in _FAST_TEST_NODEIDS) or "fast" in text(path).lower()
    return seen[path]


def pytest_ignore_collect(collection_path, config):
    # The fast tier (``-m fast``, as tooling/pytest_fast.py and verify-all run it) imported all ~1,800 test modules to
    # deselect over half of their tests (#422 F13): modules that can't hold a fast test aren't collected for it. Only
    # for exactly ``-m fast``; every other run collects everything.
    if config.getoption("markexpr") != "fast" or collection_path.suffix != ".py":
        return None
    if not any(fnmatch.fnmatch(collection_path.name, pattern) for pattern in config.getini("python_files")):
        return None
    if _may_hold_fast_tests(collection_path, config.__dict__.setdefault("_mesh_fast_rule", {})):
        return None
    return True


def pytest_addoption(parser):
    parser.addoption("--mesh-quarantined", action="store_true",
                     help="Run only the tests in tests/baselines/quarantine.txt (Extended's report-only quarantine job).")


def pytest_collection_modifyitems(config, items):
    from tooling.quarantine import quarantined

    quarantine = quarantined()
    unmarked: list[str] = []
    fast_rule = config.__dict__.setdefault("_mesh_fast_rule", {})
    outside_rule: set[str] = set()
    gl_unmarked: set[str] = set()
    never_runs: set[str] = set()
    lane_rows: list[tuple[str, frozenset[str]]] = []
    sources: dict = {}
    for item in items:
        nodeid = item.nodeid.replace("\\", "/")
        if any(part in nodeid for part in _FAST_TEST_NODEIDS):
            item.add_marker(pytest.mark.fast)
        if item.get_closest_marker("fast") is not None and not _may_hold_fast_tests(item.path, fast_rule):
            outside_rule.add(nodeid)
        if any(part in nodeid for part in _INTEGRATION_NODEID_PARTS):
            item.add_marker(pytest.mark.integration)
        if any(part in nodeid for part in _SLOW_NODEID_PARTS):
            item.add_marker(pytest.mark.slow)
        has_explicit = any(
            marker.name in {"fast", "integration", "slow", "e2e"}
            for marker in item.iter_markers()
        )
        if not has_explicit:
            unmarked.append(nodeid)
        if _requires_gl(item):
            item.add_marker(pytest.mark.gl)
        elif _GL_OPT_IN in _test_source(item, sources) and item.path.name not in _GL_MENTION_EXEMPT:
            gl_unmarked.add(nodeid)
        if _never_runs(item):
            never_runs.add(nodeid)
        if nodeid not in quarantine:  # (a lane's floor counts only the tests it runs: see _quarantine below)
            lane_rows.append((nodeid.split("::", 1)[0], frozenset(marker.name for marker in item.iter_markers())))
    config._mesh_unmarked_nodeids = sorted(unmarked)
    config._mesh_fast_tests_outside_rule = sorted(outside_rule)
    config._mesh_gl_opt_in_unmarked = sorted(gl_unmarked)
    config._mesh_never_runs = sorted(never_runs)
    config._mesh_lane_rows = lane_rows
    config._mesh_whole_suite = _collects_whole_suite(config)
    _quarantine(config, items, quarantine)


def _quarantine(config, items, quarantine: set[str]) -> None:
    """D10 (S1 5.3): a quarantined test runs in no required lane, only with ``--mesh-quarantined`` (Extended's
    report-only quarantine job), which runs nothing else. Deselected here, before ``-m`` and the shard plugin, so every
    floor (``ci_shards.py check --min-selected``, ``test_tiers`` ``min_selected``, the lane-floor contract through
    ``lane_rows``) counts only tests that actually run: a quarantine that would take a lane under its floor fails."""
    only = config.getoption("mesh_quarantined", default=False)  # (unregistered when this conftest was not an initial one)
    if not quarantine and not only:
        return
    keep, drop = [], []
    for item in items:
        (keep if (item.nodeid.replace("\\", "/") in quarantine) == only else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def _collects_whole_suite(config) -> bool:
    """Whether this run collected every test: no paths given (pytest used ``testpaths``), nothing ignored, no
    last-failed or stepwise narrowing, and not the fast tier's narrowed collection (``pytest_ignore_collect``). ``-m``,
    ``-k`` and ``--deselect`` don't count: they deselect after this hook has seen every item."""
    return (config.args_source == pytest.Config.ArgsSource.TESTPATHS and config.getoption("markexpr") != "fast"
            and not config.getoption("ignore") and not config.getoption("ignore_glob")
            and not config.getoption("lf", False) and not config.getoption("stepwise", False))


# Test lanes (H6, #422): tooling/test_tiers.py runs each test somewhere. A test needs a real GL context when it opts
# in the one way the suite does, a skipif naming MESH_GL_SMOKE, whatever its file is called (a test_*_gpu.py glob
# missed tests/test_background_layers_render_contract.py); it gets the `gl` marker and runs in the gpu lane.
_GL_OPT_IN = "MESH_GL_SMOKE"
_GL_MENTION_EXEMPT = ("test_tooling_test_tiers_cli.py", "test_test_lanes_contract.py")  # name the variable, need no GL
# Skips a lane satisfies: the gpu lane sets MESH_GL_SMOKE=1; CI sets CI=true for the packaging-hygiene checks; a
# platform-only test names the lane that runs it ("... lane runs this on Windows").
_LANE_SATISFIED_SKIPS = (_GL_OPT_IN, "run with CI=true", "lane runs this on ")


def _requires_gl(item) -> bool:
    return any(_GL_OPT_IN in str(mark.kwargs.get("reason", "")) for mark in item.iter_markers("skipif"))


def _test_source(item, sources: dict) -> str:
    """The test function's own source ("" when its file never names ``_GL_OPT_IN``): a GL gate inside it (say a pytest.skip
    naming MESH_GL_SMOKE) is one the capability rule can't see. Module-wide gates (pytestmark) reach the rule as skipif
    marks already."""
    function = getattr(item, "function", None)
    if function is None:
        return ""
    if function not in sources:
        try:
            # (inspect.getsource reads a function's tokens, seconds for the suite: only in a file that names the variable)
            file = getattr(getattr(inspect.unwrap(function), "__code__", None), "co_filename", None)
            if file not in sources:
                sources[file] = file is None or _GL_OPT_IN in "".join(linecache.getlines(file))
            sources[function] = inspect.getsource(function) if sources[file] else ""
        except (OSError, TypeError):
            sources[function] = ""
    return sources[function]


def _never_runs(item) -> bool:
    """Skipped unconditionally, or for a reason no lane satisfies: such a test runs nowhere (it must be listed)."""
    if any(True for _ in item.iter_markers("skip")):
        return True
    for mark in item.iter_markers("skipif"):
        condition = mark.args[0] if mark.args else mark.kwargs.get("condition")
        reason = str(mark.kwargs.get("reason", ""))
        if condition is True and not any(part in reason for part in _LANE_SATISFIED_SKIPS):
            return True
    return False


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    # In the gpu lane (MESH_REQUIRE_GL=1) a GL test skipped by its opt-in gate (no MESH_GL_SMOKE, or no arcade) is a
    # failure, not a quiet pass. Other skips (a renderer without some feature) stay skips, listed by the lane.
    outcome = yield
    report = outcome.get_result()
    if os.getenv("MESH_REQUIRE_GL") == "1" and report.skipped and item.get_closest_marker("gl") is not None:
        reason = str(report.longrepr[-1]) if isinstance(report.longrepr, tuple) else str(report.longrepr)
        if _GL_OPT_IN in reason:
            report.outcome = "failed"
            report.longrepr = f"GL test skipped by its opt-in gate in the gpu lane (no GL, or no arcade): {reason}"


@pytest.fixture
def mock_arcade_lighting():
    """
    Fixture to mock out Arcade's lighting classes.
    This ensures we never try to instantiate real Light/LightLayer objects
    which require an active window/context.
    """
    with patch("engine.lighting._LightLayer") as mock_layer, \
         patch("engine.lighting._Light") as mock_light:
        yield {"layer": mock_layer, "light": mock_light}

@pytest.fixture
def mock_arcade_window(monkeypatch):
    """
    Patch arcade.get_window to return a mock.
    Useful for tests that trigger code paths calling arcade.get_window().
    """
    import engine.optional_arcade as oa

    # If arcade is missing, ensure we use the engine fallback for constants.
    if not oa.has_arcade():
        from engine import arcade_fallback
        monkeypatch.setattr(oa, "arcade", arcade_fallback)

    # Also patch BufferDescription to prevent ValueError: buffer parameter must be an arcade.gl.Buffer
    # if the real SpriteList somehow runs.
    if oa.arcade_gl:
         mock_buffer_desc = MagicMock()
         monkeypatch.setattr(oa.arcade_gl, "BufferDescription", mock_buffer_desc)

    with patch.object(oa.arcade, "get_window") as mock_get:

        yield mock_get

@pytest.fixture
def mock_arcade_background():
    """
    Patch arcade.set_background_color to no-op.
    Useful for tests that trigger code paths setting the background color.
    """
    with patch("arcade.set_background_color") as mock_bg:
        yield mock_bg
