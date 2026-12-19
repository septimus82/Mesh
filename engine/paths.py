from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, List, Optional

from engine.swallowed_exceptions import _log_swallow

from . import project_context
from .config import EngineConfig, load_config
from .content_index import ContentIndex
from .repo_root import bundled_data_roots, find_repo_root, report_bad_selection

_CACHED_CONFIG: Optional[EngineConfig] = None
_CONFIG_PINNED: bool = False
_CONTENT_ROOTS: Optional[List[Path]] = None
_CONTENT_ROOTS_SIG: Optional[tuple[str, str]] = None
# (the pinned config, its base folder and path as written, the roots worked out for them): see get_content_roots.
_PLAIN_ROOTS: Optional[tuple[EngineConfig, object, object, List[Path]]] = None
_CONTENT_INDEX: Optional[ContentIndex] = None
_CONTENT_INDEX_ROOTS: Optional[tuple[Path, ...]] = None

# Paths that may fall back to the engine install (wheel / source tree), not project content.
_ENGINE_BUNDLED_PREFIXES: tuple[str, ...] = (
    "assets/data/monster_",
)


def _engine_install_roots() -> list[Path]:
    """The source tree, then a pip install's share/mesh-engine (see repo_root.bundled_data_roots)."""
    return bundled_data_roots()


def _is_engine_bundled_path(path_str: str) -> bool:
    normalized = str(path_str).replace("\\", "/").lstrip("/")
    return any(normalized.startswith(prefix) for prefix in _ENGINE_BUNDLED_PREFIXES)

def get_config() -> EngineConfig:
    global _CACHED_CONFIG
    if _CONFIG_PINNED and _CACHED_CONFIG is not None:
        return _CACHED_CONFIG

    desired_root = find_repo_root()
    desired_cfg_path = ((desired_root / "config.json") if desired_root else Path("config.json")).resolve()

    if _CACHED_CONFIG is not None:
        cached_path_str = getattr(_CACHED_CONFIG, "_config_path", None)
        if cached_path_str:
            try:
                cached_path = Path(str(cached_path_str)).resolve()
                if cached_path == desired_cfg_path:
                    return _CACHED_CONFIG
            except Exception:
                _log_swallow("PATH-001", "engine/paths.py pass-only blanket swallow")
                pass

    _CACHED_CONFIG = load_config(None)
    return _CACHED_CONFIG


def pin_config(config: EngineConfig) -> None:
    """Pin the active project config for content-root resolution."""
    global _CACHED_CONFIG, _CONFIG_PINNED, _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS
    _CACHED_CONFIG = config
    _CONFIG_PINNED = True
    _CONTENT_ROOTS = None
    _CONTENT_ROOTS_SIG = None
    _CONTENT_INDEX = None
    _CONTENT_INDEX_ROOTS = None
    _project_changed()


def on_project_changed(clear: Callable[[], None]) -> Callable[[], None]:
    """Register ``clear`` (a decorator) to run whenever the project may be another (``_project_changed``). A module
    that keeps project data in a module-level cache registers its clear function as it is imported (#719, TD2-S2;
    tests/test_project_cache_contract.py fails on an unregistered one). A module imported again (tests do) adds its
    second copy's: both run, so the copy in use is cleared whichever it is."""
    if clear not in _PROJECT_CACHE_CLEARS:
        _PROJECT_CACHE_CLEARS.append(clear)
    return clear


_PROJECT_CACHE_CLEARS: list[Callable[[], None]] = []


def _project_changed() -> None:
    """The project may be another now: what was read from the last one is read again (#623: the item database;
    #719: every cache registered with ``on_project_changed``). The objects a game window builds from its project
    are rebuilt by ``GameWindow.on_project_switched``."""
    from engine.inventory import clear_item_database_cache  # noqa: PLC0415

    clear_item_database_cache()
    for clear in list(_PROJECT_CACHE_CLEARS):
        clear()


def _config_signature(config: EngineConfig) -> tuple[str, str]:
    base_dir = getattr(config, "_config_base_dir", None)
    cfg_path = getattr(config, "_config_path", None)
    base_key = str(Path(str(base_dir)).resolve()) if base_dir else ""
    path_key = str(Path(str(cfg_path)).resolve()) if cfg_path else ""
    return base_key, path_key


def _pinned_base() -> Optional[Path]:
    """The folder of the pinned project config (a GameWindow pins its own config: ``main.py``, ``mesh edit``,
    ``run_game(project_root=)``, a main-menu project switch), else None. The pin stays here, with the content-root
    caches it resets, and passes it to ``project_context.base``."""
    if _CONFIG_PINNED and _CACHED_CONFIG is not None:
        return Path(getattr(_CACHED_CONFIG, "_config_base_dir", None) or Path.cwd()).resolve()
    return None


def project_root() -> Path:
    """Alias of ``project_context.base`` (given the pinned config's folder): the selected game project's root folder,
    whatever the current folder is (#623, owner decision D5). A game's project files (its saves, ``cutscenes.json``,
    the item database, ``.mesh/``) resolve against this, never against the bare current folder."""
    return project_context.base(_pinned_base(), report=report_bad_selection)


def get_content_roots() -> List[Path]:
    global _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _PLAIN_ROOTS

    # A pinned project (a game that runs) whose config names its folder plainly (absolute, no link on the way): the
    # signature below would come out the same, at three folder look-ups (about 0.75 ms) for each path resolved. Through
    # a link, or relative, it is worked out every time.
    plain_roots = _PLAIN_ROOTS
    if plain_roots is not None and _CONFIG_PINNED:
        plain, base_dir, cfg_path, roots = plain_roots
        if (roots is _CONTENT_ROOTS and _CONTENT_ROOTS_SIG is not None and plain is _CACHED_CONFIG
                and base_dir == getattr(plain, "_config_base_dir", None) and cfg_path == getattr(plain, "_config_path", None)):
            return roots

    # If roots were explicitly set via set_content_roots(), they take precedence
    # over auto-discovery and should not be invalidated by cwd changes.
    if _CONTENT_ROOTS is not None and _CONTENT_ROOTS_SIG is None:
        return _CONTENT_ROOTS

    # Cache is sensitive to the discovered repo root and config path.
    # Pytest (and some tooling) frequently changes cwd; without a keyed cache,
    # we can end up resolving paths against the wrong repo.
    config = get_config()
    cwd_base_dir = project_root()
    if _CONFIG_PINNED:
        sig = _config_signature(config)
    else:
        desired_cfg_path = (cwd_base_dir / "config.json").resolve()
        sig = (str(cwd_base_dir), str(desired_cfg_path))

    if _CONTENT_ROOTS is not None and _CONTENT_ROOTS_SIG == sig:
        written = (getattr(config, "_config_base_dir", None), getattr(config, "_config_path", None))
        _PLAIN_ROOTS = (config, *written, _CONTENT_ROOTS) if _CONFIG_PINNED and written == sig and all(sig) else None
        return _CONTENT_ROOTS

    resolved = _content_roots_of(config, cwd_base_dir)
    _CONTENT_ROOTS = resolved
    _CONTENT_ROOTS_SIG = sig
    return resolved


def _content_roots_of(config: EngineConfig, base: Path) -> List[Path]:
    """A project's content roots from its config: ``content_roots``, each relative to the config's folder (else to
    ``base``); missing or empty means ``base`` itself."""
    loaded_keys: object = getattr(config, "_loaded_keys", set())
    explicit_in_config = isinstance(loaded_keys, set) and ("content_roots" in loaded_keys)

    cfg_roots = getattr(config, "content_roots", None) or []
    if not isinstance(cfg_roots, list):
        cfg_roots = [str(cfg_roots)]

    if (not explicit_in_config) or (len(cfg_roots) == 0):
        return [base.resolve()]
    config_base_dir_str = getattr(config, "_config_base_dir", None)
    base_dir = Path(config_base_dir_str) if config_base_dir_str else base
    resolved = []
    for r in cfg_roots:
        rp = Path(str(r))
        if not rp.is_absolute():
            rp = base_dir / rp
        resolved.append(rp.resolve())
    return resolved


def project_content_roots(root: Path) -> List[Path]:
    """The content roots of the project at ``root`` (the folder holding its config.json), worked out as
    ``get_content_roots`` works them out when that project is the one open. Reads no global state and changes none:
    not the current folder, ``MESH_REPO_ROOT``, a pinned config or roots set with ``set_content_roots``."""
    root = Path(root).resolve()
    return _content_roots_of(load_config(str(root / "config.json")), root)

def set_content_roots(roots: List[Path]) -> None:
    global _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS
    _CONTENT_ROOTS = list(roots)
    _CONTENT_ROOTS_SIG = None
    # Invalidate index if roots change
    _CONTENT_INDEX = None
    _CONTENT_INDEX_ROOTS = None

@contextmanager
def using_content_roots(roots: List[Path]) -> Iterator[None]:
    """Content paths resolve through ``roots`` inside the block (a project's own, ``project_content_roots``), then as
    before: for a command that reads another project's content, as the engine reads it when that project is open
    (S12b: polish validates a world in its own project, not the current folder's)."""
    global _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _PLAIN_ROOTS, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS
    saved = (_CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _PLAIN_ROOTS, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS)
    set_content_roots(roots)
    _PLAIN_ROOTS = None
    try:
        yield
    finally:
        _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _PLAIN_ROOTS, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS = saved


def reset_path_caches() -> None:
    global _CACHED_CONFIG, _CONFIG_PINNED, _CONTENT_ROOTS, _CONTENT_ROOTS_SIG, _CONTENT_INDEX, _CONTENT_INDEX_ROOTS
    _CACHED_CONFIG = None
    _CONFIG_PINNED = False
    _CONTENT_ROOTS = None
    _CONTENT_ROOTS_SIG = None
    _CONTENT_INDEX = None
    _CONTENT_INDEX_ROOTS = None
    _project_changed()

def get_content_index(refresh: bool = False) -> ContentIndex:
    """Get or create the content index."""
    global _CONTENT_INDEX, _CONTENT_INDEX_ROOTS

    current_roots = tuple(get_content_roots())
    if _CONTENT_INDEX is None or _CONTENT_INDEX_ROOTS != current_roots:
        _CONTENT_INDEX = ContentIndex(list(current_roots))
        _CONTENT_INDEX_ROOTS = current_roots

    if refresh:
        _CONTENT_INDEX.build(refresh=True)

    return _CONTENT_INDEX

def resolve_path(path_str: str, roots: Optional[List[Path]] = None) -> Path:
    """Resolve a content path against configured content roots, or against ``roots`` when given (a project's own,
    ``project_content_roots``: then no global state is read)."""
    path_str = str(path_str).replace("\\", "/")
    # If absolute, return as is
    p = Path(path_str)
    if p.is_absolute():
        return p

    # If index is built and matches current roots, use it for fast lookup
    current_roots = tuple(get_content_roots()) if roots is None else tuple(roots)
    if roots is None and _CONTENT_INDEX and _CONTENT_INDEX._built and _CONTENT_INDEX_ROOTS == current_roots:
        # Normalize path separators for index lookup
        key = str(p).replace("\\", "/")
        entry = _CONTENT_INDEX.get_entry(key)
        if entry:
            return entry.resolved_path

    roots = list(current_roots)

    # Try to find existing file in roots
    for root in roots:
        candidate = root / p
        if candidate.exists():
            return candidate

    # Project content only: return the first-root candidate (missing) for writes / loud failures.
    if roots:
        return roots[0] / p

    return p


def is_path_under_content_roots(path: Path) -> bool:
    """Return True when ``path`` resolves inside a configured project content root."""
    try:
        resolved = path.resolve()
    except Exception:
        _log_swallow("PATH-004", "engine/paths.py pass-only blanket swallow")
        resolved = path
    for root in get_content_roots():
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False
def resolve_engine_bundled_path(path_str: str) -> Path:
    """Resolve an engine-shipped asset path (never project scenes/worlds)."""
    path_str = str(path_str).replace("\\", "/")
    p = Path(path_str)
    if p.is_absolute():
        return p
    if not _is_engine_bundled_path(path_str):
        raise ValueError(f"Path is not engine-bundled content: {path_str}")

    for root in _engine_install_roots():
        candidate = root / p
        if candidate.exists():
            return candidate

    return _engine_install_roots()[0] / p if _engine_install_roots() else p


def resolve_monster_data_dir() -> Path:
    """Resolve the directory containing monster catalog JSON files."""
    rel = "assets/data/monster_species.json"
    for root in get_content_roots():
        candidate = (root / rel).resolve()
        if candidate.exists():
            return candidate.parent
    bundled = resolve_engine_bundled_path(rel)
    return bundled.parent
