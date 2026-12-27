"""DialogueRunner behaviour - runs dialogue scripts deterministically.

Provides dialogue progression with branching choices.
Emits events for dialogue nodes, choices, and completion.

Events emitted:
- dialogue_started: When dialogue begins
- dialogue_node: When entering a node
- dialogue_choice: When player makes a choice
- dialogue_completed: When dialogue ends

Save/restore:
- Tracks current node, visited nodes, choice history
- Fully deterministic on restore
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional

from ..diagnostics import Diagnostic, diagnostics_to_text
from ..event_emit import emit_gameplay_event
from ..save_runtime.state_codec import decode_state, encode_state
from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "DialogueRunner",
    description="Runs dialogue scripts with branching choices.",
    config_fields=[
        {
            "name": "script",
            "description": "Dialogue script (dict of nodes)",
            "type": "object",
            "default": {},
        },
        {
            "name": "start_node",
            "description": "Initial node ID to start from",
            "type": "string",
            "default": "start",
        },
        {
            "name": "auto_advance",
            "description": "Advance to next node automatically (no choices)",
            "type": "bool",
            "default": False,
        },
        {
            "name": "dialogue_id",
            "description": "Optional identifier for this dialogue",
            "type": "string",
            "default": "",
        },
        {
            "name": "enabled",
            "description": "Whether the dialogue runner is active",
            "type": "bool",
            "default": True,
        },
        {
            "name": "show_box",
            "description": "Show the lines and choices in the engine's dialogue box (off: the game's own code shows them)",
            "type": "bool",
            "default": False,
        },
    ],
)
class DialogueRunnerBehaviour(Behaviour):
    """Dialogue runner that advances through a script deterministically.
    
    Script format:
    {
        "start": {
            "text": "Hello!",
            "speaker": "NPC",
            "choices": [
                {"text": "Hi!", "next": "response1"},
                {"text": "Bye!", "next": "end"}
            ],
            "next": null,  // Used if no choices
            "events": [{"type": "quest_started", "payload": {...}}]
        },
        ...
    }
    
    Implements SaveableBehaviour for deterministic save/restore.
    """

    TYPE_ID = "dialogue_runner"
    STATE_VERSION = 1

    PARAM_DEFS = {
        "script": ParamDef(dict, {}, "Dialogue script"),
        "start_node": ParamDef(str, "start", "Initial node ID"),
        "auto_advance": ParamDef(bool, False, "Auto-advance mode"),
        "dialogue_id": ParamDef(str, "", "Dialogue identifier"),
        "enabled": ParamDef(bool, True, "Whether active"),
        "show_box": ParamDef(bool, False, "Show it in the engine's dialogue box"),
    }

    def __init__(self, entity, window: BehaviourWindow, **config) -> None:
        # Initialize private state before super().__init__ (which calls setattr for params)
        self._enabled: bool = True
        self._current_node: Optional[str] = None
        self._visited_nodes: List[str] = []
        self._choice_history: List[Dict[str, Any]] = []
        self._is_running: bool = False
        self._completed: bool = False
        self._last_restore_diagnostics: tuple[Diagnostic, ...] = ()
        self._unshown: List[Dict[str, Any]] = []  # (show_box) lines gone through that the box hasn't shown yet

        super().__init__(entity, window, **config)

        # Config
        self.script = dict(self.config.get("script", {}))
        self.start_node = str(self.config.get("start_node", "start"))
        self.auto_advance = bool(self.config.get("auto_advance", False))
        self.dialogue_id = str(self.config.get("dialogue_id", "")).strip()
        self._enabled = bool(self.config.get("enabled", True))
        self.show_box = bool(self.config.get("show_box", False))

    @property
    def enabled(self) -> bool:
        """Whether the dialogue runner is active."""
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = bool(value)

    @property
    def is_running(self) -> bool:
        """Whether dialogue is currently active."""
        return self._is_running

    @property
    def talking(self) -> bool:
        """Its lines are in the dialogue box, or on their way there (``show_box``)."""
        box = getattr(self.window.ui_controller, "dialogue_box", None) if self.show_box else None
        return box is not None and (bool(self._unshown) or self._is_running or box.is_active_for(self._box_owner()))

    @property
    def current_node(self) -> Optional[str]:
        """Current node ID."""
        return self._current_node

    @property
    def current_node_data(self) -> Optional[Dict[str, Any]]:
        """Current node data dict."""
        if self._current_node is None:
            return None
        return self.script.get(self._current_node)

    @property
    def current_text(self) -> str:
        """Text of current node."""
        node = self.current_node_data
        if node is None:
            return ""
        return str(node.get("text", ""))

    @property
    def current_speaker(self) -> str:
        """Speaker of current node."""
        node = self.current_node_data
        if node is None:
            return ""
        return str(node.get("speaker", ""))

    @property
    def current_choices(self) -> List[Dict[str, Any]]:
        """Choices available at current node."""
        node = self.current_node_data
        if node is None:
            return []
        choices = node.get("choices", [])
        if not isinstance(choices, list):
            return []
        return list(choices)

    def start(self, node_id: Optional[str] = None) -> bool:
        """Start or restart dialogue from a node.
        
        Args:
            node_id: Node to start from (defaults to start_node).
            
        Returns:
            True if dialogue started successfully.
        """
        if not self._enabled:
            return False

        target = node_id or self.start_node
        if target not in self.script:
            return False

        self._is_running = True
        self._completed = False
        self._go_to_node(target, is_start=True)
        return True

    def stop(self) -> None:
        """Stop dialogue without completing."""
        self._is_running = False
        self._current_node = None
        self._close_box()

    def reset(self) -> None:
        """Reset dialogue to initial state."""
        self._current_node = None
        self._visited_nodes = []
        self._choice_history = []
        self._is_running = False
        self._completed = False
        self._close_box()

    def on_destroy(self) -> None:
        self._close_box()

    # --- show_box: what the script goes through, in the engine's dialogue box --------------------------------

    def late_update(self, dt: float) -> None:  # noqa: ARG002
        """Show the lines gone through, and let the player step them on and choose. After the room's update, as a
        cutscene's own box is stepped: the press that closes the last line can't also use what stands beside it."""
        if not self.show_box:
            return
        box = getattr(self.window.ui_controller, "dialogue_box", None)
        if box is None:
            return
        owner = self._box_owner()
        if not box.is_active_for(owner):
            if not box.is_active():  # (another speaker is never cut off)
                self._show(box)
            return
        pressed = getattr(self.window.input, "was_action_pressed", None)
        if not callable(pressed):
            return
        for action, step in (("move_up", -1), ("move_down", 1)):
            if pressed(action):
                box.move_choice_cursor(step, owner=owner)
        if not pressed("interact"):
            return
        if box.has_choices():
            picked = box.submit_choice(owner=owner)
            if picked is not None:
                self.choose(picked["id"])
        elif not box.advance(owner=owner):
            self.advance()  # (False, and nothing happens, when the script has gone on by itself: auto_advance)
        if not box.is_active():
            self._show(box)

    def _show(self, box: Any) -> None:
        lines, self._unshown = self._unshown, []
        node = self.current_node_data
        if not lines and self._is_running and node is not None:  # (another speaker took the box, or a save was loaded)
            lines = [self._box_entry(node)]
        if lines and not box.play(lines, owner=self._box_owner()):
            self.advance()  # (a node with no words: nothing to press on)

    def _box_entry(self, node: Mapping[str, Any]) -> Dict[str, Any]:
        raw = node.get("choices")
        choices: List[Any] = raw if isinstance(raw, list) else []
        return {"speaker": node.get("speaker", ""), "text": node.get("text") or ("..." if choices else ""),
                "choices": [{"id": i, "text": c.get("text", "")} for i, c in enumerate(choices) if isinstance(c, dict)]}

    def _box_owner(self) -> str:
        return f"dialogue_runner::{id(self)}"

    def _close_box(self) -> None:
        self._unshown = []
        ui = self.window.ui_controller if self.show_box else None
        if ui is not None:
            ui.close_dialogue(owner=self._box_owner())

    def _emit_event(
        self,
        event_type: str,
        **kwargs,
    ) -> None:
        """Emit a gameplay event."""
        my_id = getattr(self.entity, "mesh_id", "")

        payload = {
            "dialogue_id": self.dialogue_id or my_id,
            "entity": my_id,
            "entity_name": getattr(self.entity, "mesh_name", ""),
            **kwargs,
        }

        emit_gameplay_event(
            self.window,
            event_type,
            payload,
            source_entity_id=my_id,
            source_behaviour="DialogueRunner",
        )

    def _go_to_node(self, node_id: str, is_start: bool = False) -> None:
        """Navigate to a specific node."""
        if node_id not in self.script:
            # Invalid node, end dialogue
            self._complete()
            return

        prev_node = self._current_node
        self._current_node = node_id

        # Track visited
        if node_id not in self._visited_nodes:
            self._visited_nodes.append(node_id)

        # Emit start event if beginning
        if is_start:
            self._emit_event(
                "dialogue_started",
                node=node_id,
            )

        # Emit node event
        node = self.script[node_id]
        self._emit_event(
            "dialogue_node",
            node=node_id,
            previous_node=prev_node,
            text=node.get("text", ""),
            speaker=node.get("speaker", ""),
            has_choices=bool(node.get("choices")),
        )
        if self.show_box:
            self._unshown.append(self._box_entry(node))

        # Emit any node-specific events
        for evt in node.get("events", []):
            if isinstance(evt, dict) and "type" in evt:
                evt_payload = dict(evt.get("payload", {}))
                self._emit_event(evt["type"], **evt_payload)

        # Handle auto-advance
        if self.auto_advance and not node.get("choices"):
            next_node = node.get("next")
            if next_node:
                self._go_to_node(next_node)
            else:
                self._complete()

    def _complete(self) -> None:
        """Complete the dialogue."""
        self._is_running = False
        self._completed = True
        self._emit_event(
            "dialogue_completed",
            visited_count=len(self._visited_nodes),
            choice_count=len(self._choice_history),
        )

    def choose(self, choice_index: int) -> bool:
        """Select a choice at the current node.
        
        Args:
            choice_index: Index of choice to select (0-based).
            
        Returns:
            True if choice was valid and processed.
        """
        if not self._is_running or self._current_node is None:
            return False

        choices = self.current_choices
        if choice_index < 0 or choice_index >= len(choices):
            return False

        choice = choices[choice_index]
        self._close_box()  # (its choices are answered, by the box or by the game's own code)

        # Record choice
        self._choice_history.append({
            "node": self._current_node,
            "choice_index": choice_index,
            "choice_text": str(choice.get("text", "")),
        })

        # Emit choice event
        self._emit_event(
            "dialogue_choice",
            node=self._current_node,
            choice_index=choice_index,
            choice_text=choice.get("text", ""),
        )

        # Navigate to next node
        next_node = choice.get("next")
        if next_node:
            self._go_to_node(next_node)
        else:
            self._complete()

        return True

    def advance(self) -> bool:
        """Advance to next node (when no choices available).
        
        Returns:
            True if advanced successfully.
        """
        if not self._is_running or self._current_node is None:
            return False

        node = self.current_node_data
        if node is None:
            return False

        # Can't advance if there are choices
        if node.get("choices"):
            return False

        next_node = node.get("next")
        if next_node:
            self._go_to_node(next_node)
            return True
        else:
            self._complete()
            return True

    # SaveableBehaviour protocol
    def _unread_lines(self) -> List[Dict[str, Any]]:
        """The lines the player hasn't read yet (show_box): the box's, and those still to be given to it."""
        ui = self.window.ui_controller if self.show_box else None
        box = getattr(ui, "dialogue_box", None)
        unread = getattr(box, "unread_entries", None)
        on_screen = unread(owner=self._box_owner()) if callable(unread) else []
        return [*on_screen, *self._unshown]

    def _inner_save_state(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {
            "enabled": self._enabled,
            "current_node": self._current_node,
            "visited_nodes": list(self._visited_nodes),
            "choice_history": list(self._choice_history),
            "is_running": self._is_running,
            "completed": self._completed,
        }
        unread = self._unread_lines()
        if unread:  # (only then: a save without lines to show looks as it always did)
            state["unread"] = unread
        return state

    def saveable_state(self) -> Dict[str, Any]:
        """Return JSON-serializable wrapped state dict."""
        return encode_state(self.TYPE_ID, self.STATE_VERSION, self._inner_save_state())

    @staticmethod
    def _is_legacy_v0_payload(payload: Mapping[str, Any]) -> bool:
        required = {
            "enabled",
            "current_node",
            "visited_nodes",
            "choice_history",
            "is_running",
            "completed",
        }
        return required.issubset(set(payload.keys()))

    @staticmethod
    def _adapt_legacy_v0(payload: Mapping[str, Any]) -> Dict[str, Any]:
        return {
            "enabled": bool(payload.get("enabled", True)),
            "current_node": payload.get("current_node"),
            "visited_nodes": list(payload.get("visited_nodes", [])),
            "choice_history": list(payload.get("choice_history", [])),
            "is_running": bool(payload.get("is_running", False)),
            "completed": bool(payload.get("completed", False)),
        }

    def restore_state(
        self,
        state: Dict[str, Any],
        *,
        strict: bool = True,
        source: str = "dialogue_runner",
    ) -> None:
        """Apply previously saved state."""
        inner_state, diagnostics = decode_state(
            state,
            expected_type_id=self.TYPE_ID,
            supported_versions={self.STATE_VERSION},
            strict=bool(strict),
            source=str(source),
            legacy_v0_predicate=self._is_legacy_v0_payload,
            legacy_v0_adapter=self._adapt_legacy_v0,
        )
        self._last_restore_diagnostics = tuple(diagnostics)
        if inner_state is None:
            if strict:
                details = diagnostics_to_text(self._last_restore_diagnostics).strip()
                if details:
                    raise ValueError(details)
                raise ValueError("dialogue_runner restore failed")
            return

        self._enabled = bool(inner_state.get("enabled", True))
        self._current_node = inner_state.get("current_node")
        self._visited_nodes = list(inner_state.get("visited_nodes", []))
        self._choice_history = list(inner_state.get("choice_history", []))
        self._is_running = bool(inner_state.get("is_running", False))
        self._completed = bool(inner_state.get("completed", False))
        self._close_box()
        unread = inner_state.get("unread")  # (an older save has none: the node's own line is shown, as it was)
        if self.show_box and isinstance(unread, list):
            # (a saved question is not taken: the node's own line is shown from the script the game has now)
            self._unshown = [
                dict(line) for line in unread if isinstance(line, dict) and line.get("text") and not line.get("choices")
            ]

    def get_inspector_state(self) -> Dict[str, Any]:
        """Return state summary for editor inspection."""
        return {
            "enabled": self._enabled,
            "is_running": self._is_running,
            "completed": self._completed,
            "current_node": self._current_node,
            "current_text": self.current_text[:50] + ("..." if len(self.current_text) > 50 else ""),
            "current_speaker": self.current_speaker,
            "choice_count": len(self.current_choices),
            "visited_count": len(self._visited_nodes),
            "total_choices_made": len(self._choice_history),
            "node_count": len(self.script),
        }
