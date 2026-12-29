from __future__ import annotations

import inspect
import math
import weakref
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable

from engine.fire import fires_of
from engine.hd2d.world import same_level, scale_of
from engine.logging_tools import get_logger

if TYPE_CHECKING:
    from engine.game import GameWindow

DEFAULT_INTERACT_MAX_DIST = 72.0
_GENERIC_LABELS = {"", "interact"}

logger = get_logger(__name__)


def reach(world: Any = None, asked: Any = None) -> float:
    """How far (px) the player's use of things reaches: the one place the room's character size
    (``settings.hd2d.body_scale``, ``World.scale``) is applied to it, so the prompt, E, R, the net authority and its
    client agree. ``asked`` None: DEFAULT_INTERACT_MAX_DIST times the room's scale (times 1 in a 2D room or at scale 1:
    72). A number a caller asks for (a game's own ``PlayerController.INTERACT_RADIUS`` it has changed) is kept as it is,
    never multiplied again. An object's own ``interact_radius`` is the author's and stays so (``_effective_radius``:
    the lesser of it and this)."""
    if asked is not None:
        return float(asked)
    return DEFAULT_INTERACT_MAX_DIST * scale_of(world)


@dataclass(frozen=True, slots=True)
class InteractionCandidate:
    entity: Any
    entity_id: str
    label: str
    distance: float
    facing_alignment: float
    priority: int
    behaviours: tuple[Any, ...]
    others: int = 0  # how many more are in reach (interact_next, R, cycles to them): a prompt's "R next"


def _entity_payload(entity: Any) -> dict[str, Any]:
    payload = getattr(entity, "mesh_entity_data", None)
    return payload if isinstance(payload, dict) else {}


def _entity_id(entity: Any) -> str:
    payload = _entity_payload(entity)
    for key in ("id", "entity_id", "mesh_id", "uuid", "guid"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return str(raw)
    for attr in ("mesh_id", "id", "entity_id", "mesh_name", "name"):
        raw = getattr(entity, attr, None)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return str(raw)
    for key in ("mesh_name", "name", "label"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _coerce_positive_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result) or result <= 0.0:
        return None
    return result


def _position(entity: Any) -> tuple[float, float] | None:
    try:
        x = float(getattr(entity, "center_x"))
        y = float(getattr(entity, "center_y"))
    except (TypeError, ValueError, AttributeError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return (x, y)


def _entity_dimension(entity: Any) -> float:
    values: list[float] = []
    for attr in ("width", "height"):
        value = _coerce_positive_float(getattr(entity, attr, None))
        if value is not None:
            values.append(value)
    return max(values) if values else 16.0


def _contact_threshold(actor: Any, entity: Any) -> float:
    # Center overlap/contact threshold: half of the combined largest sprite extents,
    # with a conservative fallback so tiny/headless sprites can still interact when
    # effectively standing on the same object.
    return max(8.0, (_entity_dimension(actor) + _entity_dimension(entity)) * 0.5)


def _facing_vector(actor: Any | None) -> tuple[float, float] | None:
    if actor is None:
        return None
    facing = None
    payload = _entity_payload(actor)
    raw = payload.get("facing")
    if isinstance(raw, str) and raw.strip():
        facing = raw.strip().lower()
    if facing is None:
        behaviours = getattr(actor, "mesh_behaviours_runtime", None)
        if isinstance(behaviours, list):
            for behaviour in behaviours:
                raw = getattr(behaviour, "_facing", None)
                if isinstance(raw, str) and raw.strip():
                    facing = raw.strip().lower()
                    break
    d = 0.7071067811865476  # an 8-way Animator's diagonals
    return {
        "up": (0.0, 1.0),
        "down": (0.0, -1.0),
        "left": (-1.0, 0.0),
        "right": (1.0, 0.0),
        "up_right": (d, d),
        "up_left": (-d, d),
        "down_left": (-d, -d),
        "down_right": (d, -d),
    }.get(str(facing or ""))


def _behaviour_list(entity: Any) -> list[Any]:
    behaviours = getattr(entity, "mesh_behaviours_runtime", [])
    return list(behaviours) if isinstance(behaviours, list) else []


def _expected_eligibility_error(exc: Exception) -> bool:
    return isinstance(exc, (AttributeError, KeyError, RuntimeError, TypeError, ValueError))


def _log_eligibility_error_once(behaviour: Any, exc: Exception) -> None:
    if getattr(behaviour, "_mesh_interact_eligibility_error_logged", False):
        return
    setattr(behaviour, "_mesh_interact_eligibility_error_logged", True)
    logger.warning("Interaction eligibility skipped %s after %r", behaviour.__class__.__name__, exc)


def _behaviour_can_interact(behaviour: Any, actor: Any) -> bool:
    on_interact = getattr(behaviour, "on_interact", None)
    if not callable(on_interact):
        return False
    hook = getattr(behaviour, "can_interact_with", None)
    if not callable(hook):
        return True
    try:
        return bool(hook(actor))
    except Exception as exc:
        if _expected_eligibility_error(exc):
            _log_eligibility_error_once(behaviour, exc)
            return False
        raise


def _present(entity: Any) -> bool:
    """Whether an object is there to interact with. A drawn object: while it's shown (ConditionalActivator hides it).
    A picture-less object is never ``visible``: a campfire is still there while the HD-2D renderer draws it (its logs
    and flames, engine.fire, its "Show when" flags); any other (an arrival spot, a trigger, a fire in a 2D room or one
    the renderer can't draw) is nothing to use. An object with a picture, hidden, stays hidden."""
    if getattr(entity, "visible", True) is not False:
        return True
    data = getattr(entity, "mesh_entity_data", None) or {}
    if data.get("sprite") or data.get("picture_hidden"):
        return False  # its picture is hidden (ConditionalActivator, a collected pickup): not there
    window = next((getattr(b, "window", None) for b in _behaviour_list(entity)), None)
    renderer = getattr(window, "hd2d_renderer", None)
    if renderer is None or getattr(renderer, "fire_error", None):
        return False  # nothing draws a fire here: a 2D room, or the renderer refused its campfires
    return any(hearth.entity is entity for hearth in fires_of(window))


def _eligible_behaviours(entity: Any, actor: Any) -> tuple[Any, ...]:
    if not _present(entity):
        return ()  # hidden (e.g. by ConditionalActivator), or logic only: nothing there to interact with
    seen: set[int] = set()
    result: list[Any] = []
    for behaviour in _behaviour_list(entity):
        marker = id(behaviour)
        if marker in seen:
            continue
        seen.add(marker)
        if _behaviour_can_interact(behaviour, actor):
            result.append(behaviour)
    return tuple(result)


def _read_radius_from_entity(entity: Any) -> float | None:
    payload = _entity_payload(entity)
    for source in (payload,):
        value = _coerce_positive_float(source.get("interact_radius"))
        if value is not None:
            return value
    return _coerce_positive_float(getattr(entity, "interact_radius", None))


def _effective_radius(entity: Any, behaviours: tuple[Any, ...], max_dist: float) -> float:
    authored = _read_radius_from_entity(entity)
    if authored is not None:
        return min(float(max_dist), authored)
    radii = [
        value
        for behaviour in behaviours
        if (value := _coerce_positive_float(getattr(behaviour, "interact_radius", None))) is not None
    ]
    if radii:
        return min(float(max_dist), max(radii))
    return float(max_dist)


def _read_priority(entity: Any, behaviours: tuple[Any, ...]) -> int:
    payload = _entity_payload(entity)
    values: list[int] = []
    for raw in (
        payload.get("interaction_priority"),
        payload.get("interact_priority"),
        getattr(entity, "interaction_priority", None),
        getattr(entity, "interact_priority", None),
    ):
        try:
            if raw is not None and not isinstance(raw, bool):
                values.append(int(raw))
        except (TypeError, ValueError):
            continue
    for behaviour in behaviours:
        raw = getattr(behaviour, "interaction_priority", None)
        try:
            if raw is not None and not isinstance(raw, bool):
                values.append(int(raw))
        except (TypeError, ValueError):
            continue
    return max(values) if values else 0


def _clean_label(value: Any, *, allow_generic: bool) -> str:
    if not isinstance(value, str):
        return ""
    label = value.strip()
    if not label:
        return ""
    if not allow_generic and label.strip().lower() in _GENERIC_LABELS:
        return ""
    return label


def _candidate_label(entity: Any, behaviours: tuple[Any, ...], actor: Any | None) -> str:
    for behaviour in behaviours:
        hook = getattr(behaviour, "get_interact_label", None)
        if callable(hook):
            try:
                label = _clean_label(hook(actor), allow_generic=False)
            except Exception as exc:
                if _expected_eligibility_error(exc):
                    _log_eligibility_error_once(behaviour, exc)
                    label = ""
                else:
                    raise
            if label:
                return label
    for behaviour in behaviours:
        label = _clean_label(getattr(behaviour, "interact_label", None), allow_generic=False)
        if label:
            return label
    payload = _entity_payload(entity)
    label = _clean_label(payload.get("interact_label"), allow_generic=False)
    if label:
        return label
    for key in ("label", "name", "mesh_name"):
        label = _clean_label(payload.get(key), allow_generic=True)
        if label:
            return label
    label = _clean_label(getattr(entity, "interact_label", None), allow_generic=False)
    if label:
        return label
    for attr in ("label", "name", "mesh_name"):
        label = _clean_label(getattr(entity, attr, None), allow_generic=True)
        if label:
            return label
    return ""


def _passes_runtime_gates(entity: Any, get_flag: Callable[[str, bool], bool] | None) -> bool:
    from .scene_entity_gating import runtime_entity_passes_flag_gates  # noqa: PLC0415

    try:
        return bool(runtime_entity_passes_flag_gates(entity, get_flag=get_flag))
    except Exception as exc:
        if _expected_eligibility_error(exc):
            logger.debug("Skipping interaction gated entity after %r", exc)
            return False
        raise


def _candidate_from_entity(
    entity: Any,
    *,
    actor: Any,
    actor_pos: tuple[float, float],
    max_dist: float,
    get_flag: Callable[[str, bool], bool] | None = None,
    world: Any = None,
) -> InteractionCandidate | None:
    if entity is actor:
        return None
    if not _passes_runtime_gates(entity, get_flag):
        return None
    entity_pos = _position(entity)
    if entity_pos is None:
        return None
    behaviours = _eligible_behaviours(entity, actor)
    if not behaviours:
        return None
    radius = _effective_radius(entity, behaviours, max_dist)
    dx = entity_pos[0] - actor_pos[0]
    dy = entity_pos[1] - actor_pos[1]
    distance = math.hypot(dx, dy)
    if distance > radius or not same_level(world, actor, entity):  # (an HD-2D room's floors: engine.hd2d.world)
        return None
    facing = _facing_vector(actor)
    alignment = 0.0
    if distance > 0.0 and facing is not None:
        alignment = ((dx / distance) * facing[0]) + ((dy / distance) * facing[1])
        if alignment < 0.0 and distance > _contact_threshold(actor, entity):
            return None
    elif facing is not None:
        alignment = 1.0
    priority = _read_priority(entity, behaviours)
    return InteractionCandidate(
        entity=entity,
        entity_id=_entity_id(entity),
        label=_candidate_label(entity, behaviours, actor),
        distance=float(distance),
        facing_alignment=float(alignment),
        priority=int(priority),
        behaviours=behaviours,
    )


def rank_interaction_candidates(
    entities: Iterable[Any],
    *,
    actor: Any | None,
    max_dist: float | None = None,
    get_flag: Callable[[str, bool], bool] | None = None,
    world: Any = None,
) -> list[InteractionCandidate]:
    """Every candidate in reach, best first (the order select_interaction_candidate picks by). ``max_dist`` None: the
    default reach (``reach``)."""
    if actor is None:
        return []
    actor_pos = _position(actor)
    if actor_pos is None:
        return []
    try:
        capped = reach(world, max_dist)
    except (TypeError, ValueError):
        capped = reach(world)
    if capped <= 0.0 or not math.isfinite(capped):
        return []
    candidates: list[InteractionCandidate] = []
    for entity in entities:
        try:
            candidate = _candidate_from_entity(
                entity,
                actor=actor,
                actor_pos=actor_pos,
                max_dist=capped,
                get_flag=get_flag,
                world=world,
            )
        except Exception as exc:
            if _expected_eligibility_error(exc):
                logger.debug("Skipping malformed interaction candidate after %r", exc)
                candidate = None
            else:
                raise
        if candidate is not None:
            candidates.append(candidate)
    return sorted(candidates, key=_rank)


def _rank(item: InteractionCandidate) -> tuple[int, float, float, str]:
    return (-int(item.priority), -float(item.facing_alignment), float(item.distance), str(item.entity_id))


def select_interaction_candidate(
    entities: Iterable[Any],
    *,
    actor: Any | None,
    max_dist: float | None = None,
    get_flag: Callable[[str, bool], bool] | None = None,
    world: Any = None,
) -> InteractionCandidate | None:
    """The natural pick: highest priority, then most directly faced, then nearest, then id. ``others``: how many more
    are in reach. ``world``: the room's HD-2D World (``window.hd2d_world``): only what is on the actor's level
    (engine.hd2d.world.same_level) is a candidate. None (a 2D room): planar. (A window's interact_next choice:
    resolve_interaction_candidate.)"""
    ranked = rank_interaction_candidates(entities, actor=actor, max_dist=max_dist, get_flag=get_flag, world=world)
    return replace(ranked[0], others=len(ranked) - 1) if ranked else None


def _find_actor(window: Any, actor: Any | None = None) -> Any | None:
    if actor is not None:
        return actor
    scene = getattr(window, "scene_controller", None)
    finder = getattr(scene, "_find_player_sprite", None) if scene is not None else None
    if callable(finder):
        try:
            return finder()
        except Exception as exc:
            if _expected_eligibility_error(exc):
                return None
            raise
    return getattr(window, "player", None)


def _iter_scene_entities(window: Any) -> Iterable[Any]:
    entities = getattr(window, "all_sprites", None)
    if entities is not None:
        try:
            return list(entities)
        except (TypeError, ValueError):
            return []
    scene = getattr(window, "scene_controller", None)
    if scene is not None:
        entities = getattr(scene, "all_sprites", None)
        if entities is not None:
            try:
                return list(entities)
            except (TypeError, ValueError):
                return []
    return []


def resolve_interaction_candidate(
    window: Any,
    *,
    actor: Any | None = None,
    max_dist: float | None = None,
) -> InteractionCandidate | None:
    """What E uses now: the natural pick, or the one interact_next (cycle_interaction) moved to while the same
    things stay in reach. The prompt and perform_interaction both ask here, so they never disagree."""
    return _cycled(window, _window_ranked(window, actor, max_dist), forget=True)


def cycle_interaction(
    window: Any,
    *,
    actor: Any | None = None,
    max_dist: float | None = None,
) -> InteractionCandidate | None:
    """interact_next (R): move E to the next thing in reach, in the natural order, round again after the last. With
    one or none in reach nothing changes. Returns what E now uses."""
    ranked = _window_ranked(window, actor, max_dist)
    current = _cycled(window, ranked, forget=True)
    if current is None or len(ranked) < 2:
        return current
    at = next(i for i, c in enumerate(ranked) if c.entity is current.entity)
    chosen = ranked[(at + 1) % len(ranked)]
    try:
        _CYCLE[window] = (frozenset(id(c.entity) for c in ranked), id(chosen.entity))
    except TypeError:  # (a window that can't be weakly referenced, a test's SimpleNamespace: no cycling)
        return current
    return replace(chosen, others=len(ranked) - 1)


# window -> (the ids of the things in reach when interact_next was pressed, the one it chose). The choice holds while
# exactly that set is in reach (turning a little reorders it, but doesn't change it); when the set changes it is
# forgotten and E is back on the natural pick. Weak: a closed window takes its entry with it.
_CYCLE: "weakref.WeakKeyDictionary[Any, tuple[frozenset[int], int]]" = weakref.WeakKeyDictionary()


def player_reach(window: "GameWindow", actor: Any | None = None) -> float | None:
    """What the player's own ``PlayerController`` asks of ``reach`` (E and R do): its ``INTERACT_RADIUS`` when a game set
    one, else None (the engine's reach, which follows the room's character size). Whoever else asks what the player can
    use (the prompt, the interaction debugger) asks here, so nothing disagrees with the key."""
    actor = _find_actor(window, actor)
    for behaviour in _behaviour_list(actor) if actor is not None else ():
        asked = getattr(behaviour, "_interact_reach", None)
        if callable(asked):
            value = asked()
            return None if value is None else float(value)
    return None


def _window_ranked(window: Any, actor: Any | None, max_dist: float | None) -> list[InteractionCandidate]:
    actor = _find_actor(window, actor)
    if actor is None:
        return []
    if max_dist is None:  # (the prompt asks with none: the player's own reach, as E asks it)
        max_dist = player_reach(window, actor)
    getter = getattr(window, "get_flag", None)
    return rank_interaction_candidates(
        _iter_scene_entities(window),
        actor=actor,
        max_dist=max_dist,
        get_flag=getter if callable(getter) else None,
        world=getattr(window, "hd2d_world", None),
    )


def _cycled(window: Any, ranked: list[InteractionCandidate], *, forget: bool) -> InteractionCandidate | None:
    """The natural pick (ranked[0]), or interact_next's choice while the same set is in reach. ``forget``: drop a
    choice whose set is gone (the game's own path); False only looks (runtime_diagnose)."""
    try:
        held = _CYCLE.get(window)
    except TypeError:
        held = None
    chosen = ranked[0] if ranked else None
    if held is not None:
        if held[0] == frozenset(id(c.entity) for c in ranked):
            chosen = next((c for c in ranked if id(c.entity) == held[1]), chosen)
        elif forget:
            _CYCLE.pop(window, None)
    return None if chosen is None else replace(chosen, others=len(ranked) - 1)


def is_interactable(entity: Any, *, actor: Any | None = None) -> bool:
    if actor is None:
        return any(callable(getattr(behaviour, "on_interact", None)) for behaviour in _behaviour_list(entity))
    return bool(_eligible_behaviours(entity, actor))


def pick_interactable(
    entities: Iterable[Any],
    *,
    player_pos: tuple[float, float],
    max_dist: float = DEFAULT_INTERACT_MAX_DIST,
    exclude_entity: Any | None = None,
    get_flag: Callable[[str, bool], bool] | None = None,
    actor: Any | None = None,
) -> Any | None:
    if actor is None:
        actor = exclude_entity
    if actor is None:
        return _pick_interactable_legacy(
            entities,
            player_pos=player_pos,
            max_dist=max_dist,
            exclude_entity=exclude_entity,
            get_flag=get_flag,
        )
    candidate = select_interaction_candidate(
        entities,
        actor=actor,
        max_dist=max_dist,
        get_flag=get_flag,
    )
    return None if candidate is None else candidate.entity


def _pick_interactable_legacy(
    entities: Iterable[Any],
    *,
    player_pos: tuple[float, float],
    max_dist: float,
    exclude_entity: Any | None,
    get_flag: Callable[[str, bool], bool] | None,
) -> Any | None:
    try:
        px = float(player_pos[0])
        py = float(player_pos[1])
        capped = float(max_dist)
    except (TypeError, ValueError, IndexError):
        return None
    if capped <= 0.0 or not math.isfinite(capped):
        return None

    best: tuple[float, str, Any] | None = None
    for entity in entities:
        if exclude_entity is not None and entity is exclude_entity:
            continue
        if not _passes_runtime_gates(entity, get_flag):
            continue
        behaviours = tuple(
            behaviour
            for behaviour in _behaviour_list(entity)
            if callable(getattr(behaviour, "on_interact", None))
        )
        if not behaviours:
            continue
        entity_pos = _position(entity)
        if entity_pos is None:
            continue
        radius = _effective_radius(entity, behaviours, capped)
        distance = math.hypot(entity_pos[0] - px, entity_pos[1] - py)
        if distance > radius:
            continue
        key = (float(distance), str(_entity_id(entity)), entity)
        if best is None or key[:2] < best[:2]:
            best = key
    return None if best is None else best[2]


def _resolve_interact_label(entity: Any | None) -> str:
    if isinstance(entity, InteractionCandidate):
        return entity.label
    if entity is None:
        return ""
    if isinstance(entity, dict):
        label = _clean_label(entity.get("interact_label"), allow_generic=False)
        if label:
            return label
        for key in ("label", "name", "mesh_name"):
            label = _clean_label(entity.get(key), allow_generic=True)
            if label:
                return label
        return ""
    behaviours = _behaviour_list(entity)
    return _candidate_label(entity, tuple(behaviours), None)


def format_interact_prompt_text(
    entity: Any | None,
    *,
    hint: str | None = None,
    label: str | None = None,
) -> str:
    if entity is None:
        return ""
    hint_label = "E" if hint is None else str(hint or "").strip()
    base = "Interact" if not hint_label else f"{hint_label}: Interact"
    if label is None:
        label = _resolve_interact_label(entity)
    label_text = str(label or "").strip()
    if label_text:
        return f"{base}: {label_text}"
    return base


def get_interact_prompt(window: Any, payload: Any | None = None) -> str | None:
    if payload is not None and not isinstance(payload, InteractionCandidate) and not is_interactable(payload):
        return None
    if payload is None:
        candidate = resolve_interaction_candidate(window)
        if candidate is None:
            label = getattr(window, "current_interactable_label", None)
            if not isinstance(label, str) or not label.strip():
                return None
            payload = {"label": label.strip()}
        else:
            payload = candidate

    text = format_interact_prompt_text(payload, hint=get_interact_hint(window))
    others = payload.others if isinstance(payload, InteractionCandidate) else 0
    key = get_interact_next_hint(window) if text and others > 0 else ""
    return (f"{text} · {key} next" if key else text) or None


def _input_manager(window: Any) -> Any | None:
    manager = getattr(getattr(window, "input_controller", None), "manager", None)
    return getattr(window, "input", None) if manager is None else manager


def get_interact_hint(window: Any) -> str:
    """The interact key's label for the input in use ("E"; a gamepad's button), as the prompt starts with it."""
    manager = _input_manager(window)
    input_source = "keyboard_mouse"
    if manager is not None:
        input_source = str(getattr(manager, "input_source", input_source))

    from .input_hints import get_action_hint  # noqa: PLC0415

    return get_action_hint("interact", input_source)


def get_interact_next_hint(window: Any) -> str:
    """interact_next's key for the input in use, for a prompt's "R next": the key it is bound to now (rebound: that
    one; unbound: "", so nothing is offered that can't be pressed); a gamepad's "RB"."""
    manager = _input_manager(window)
    from .input_hints import get_action_hint, key_text  # noqa: PLC0415

    if manager is not None and str(getattr(manager, "input_source", "")) == "gamepad":
        return get_action_hint("interact_next", "gamepad")
    getter = getattr(manager, "get_bindings", None)
    if not callable(getter):
        return get_action_hint("interact_next", "keyboard_mouse")
    codes = sorted(getter().get("interact_next", ()))
    if not codes:
        return ""
    if own := key_text("interact_next", ""):
        return own
    from .input_runtime.bindings import key_code_to_name  # noqa: PLC0415

    name = key_code_to_name(codes[0])
    return name.title() if len(name) > 1 else name


def _call_interact(behaviour: Any, window: Any, actor: Any) -> None:
    on_interact = getattr(behaviour, "on_interact", None)
    if not callable(on_interact):
        return
    try:
        signature = inspect.signature(on_interact)
    except (TypeError, ValueError):
        signature = None
    if signature is not None:
        positional = [
            param
            for param in signature.parameters.values()
            if param.kind
            in {
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            }
        ]
        has_varargs = any(param.kind == inspect.Parameter.VAR_POSITIONAL for param in signature.parameters.values())
        if not has_varargs and len(positional) <= 1:
            on_interact(actor)
            return
    on_interact(window, actor)


def perform_interaction(
    window: Any,
    *,
    actor: Any | None = None,
    candidate: InteractionCandidate | None = None,
    max_dist: float | None = None,
) -> bool:
    actor = _find_actor(window, actor)
    if actor is None:
        return False
    if candidate is None:
        candidate = resolve_interaction_candidate(window, actor=actor, max_dist=max_dist)
    else:
        getter = getattr(window, "get_flag", None)
        pos = _position(actor)
        world = getattr(window, "hd2d_world", None)
        candidate = (
            _candidate_from_entity(
                candidate.entity,
                actor=actor,
                actor_pos=pos,
                max_dist=reach(world, max_dist),
                get_flag=getter if callable(getter) else None,
                world=world,
            )
            if pos is not None
            else None
        )
    if candidate is None:
        return False

    invoked: set[int] = set()
    handled = False
    # Interaction continues after a behaviour exception so optional/cosmetic
    # behaviours cannot suppress primary gameplay behaviours on the same entity.
    for behaviour in candidate.behaviours:
        marker = id(behaviour)
        if marker in invoked:
            continue
        invoked.add(marker)
        try:
            _call_interact(behaviour, window, actor)
            handled = True
        except Exception as exc:
            logger.warning("Interaction behaviour %s failed: %r", behaviour.__class__.__name__, exc)
    return handled
