from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Action:
    type: str
    args: Dict[str, Any]
    description: str


def place_meta(data: Dict[str, Any]) -> Dict[str, Any]:
    """A plan file's data with its safety information where every reader looks for it, ``inputs["meta"]`` (``touches``: the
    files the plan changes; a fix plan's ``notes`` and ``unfixable``). Fix plans used to have it at the top level: it is
    moved. A file that says it in both places, and not the same, is an error: neither may allow what the other doesn't."""
    if "meta" not in data:
        return data
    inner, top = (data.get("inputs") or {}).get("meta", data["meta"]), data["meta"]
    if inner != top:
        said = [meta.get("touches") if isinstance(meta, dict) else meta for meta in (inner, top)]
        said = [inner, top] if said[0] == said[1] else said  # (only something else differs, such as the notes)
        raise ValueError("the plan has its safety information in two places, and they differ: inputs.meta "
                         f"{said[0]} and meta {said[1]}. Keep the right one, in inputs.meta")
    rest = {key: value for key, value in data.items() if key != "meta"}
    return {**rest, "inputs": {"meta": data["meta"], **(data.get("inputs") or {})}}


@dataclass
class Plan:
    wizard: str
    version: int
    inputs: Dict[str, Any]
    actions: List[Action]

    @classmethod
    def read(cls, data: Dict[str, Any]) -> 'Plan':
        """A plan file's data as a plan; an unknown or missing key is an error."""
        data = dict(place_meta(data))
        actions = [Action(**a) for a in data.pop("actions")]
        return cls(actions=actions, **data)

    def to_data(self) -> Dict[str, Any]:
        """What a plan file holds."""
        return {"wizard": self.wizard, "version": self.version, "inputs": self.inputs,
                "actions": [{"type": a.type, "args": a.args, "description": a.description} for a in self.actions]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Plan':
        data = place_meta(data)
        actions = [Action(**a) for a in data.get("actions", [])]
        return cls(
            wizard=data.get("wizard", "unknown"),
            version=data.get("version", 1),
            inputs=data.get("inputs", {}),
            actions=actions
        )
