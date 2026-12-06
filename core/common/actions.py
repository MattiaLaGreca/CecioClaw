"""Channel-agnostic, non-blocking interactive action options for CecioClaw.

Interactive actions represent optional quick choices attached to command outputs,
tool results, or proactive scheduler notifications. Unlike security gates,
interactive actions are strictly non-blocking and do not expire on timeout.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Union


@dataclass
class InteractiveAction:
    """Represents a single channel-agnostic interactive action option."""

    id: str
    label: str
    command: str
    callback_data: Optional[str] = None
    row: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Serialize action into a plain JSON-compatible dictionary."""
        data: Dict[str, Any] = {
            "id": self.id,
            "label": self.label,
            "command": self.command,
            "row": self.row,
        }
        if self.callback_data:
            data["callback_data"] = self.callback_data
        return data

    @classmethod
    def from_raw(cls, item: Union["InteractiveAction", Dict[str, Any]]) -> "InteractiveAction":
        """Normalize an InteractiveAction or dictionary into an InteractiveAction."""
        if isinstance(item, InteractiveAction):
            return item
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("text") or item.get("id") or "")
            command = str(item.get("command") or "")
            raw_id = item.get("id")
            if not raw_id:
                digest = hashlib.sha1(f"{label}|{command}".encode("utf-8")).hexdigest()[:8]
                raw_id = f"act_{digest}"
            return cls(
                id=str(raw_id),
                label=label,
                command=command,
                callback_data=item.get("callback_data"),
                row=int(item.get("row", 0) or 0),
            )
        raise TypeError(f"Unsupported interactive action item: {type(item)}")


def normalize_actions(
    actions: Optional[Iterable[Union[InteractiveAction, Dict[str, Any]]]]
) -> List[InteractiveAction]:
    """Normalize an iterable of actions into a clean list of InteractiveAction instances."""
    if not actions:
        return []
    result: List[InteractiveAction] = []
    for item in actions:
        try:
            act = InteractiveAction.from_raw(item)
            if act.label and act.command:
                result.append(act)
        except Exception:
            continue
    return result


def format_cli_actions_hint(
    actions: Optional[Iterable[Union[InteractiveAction, Dict[str, Any]]]],
    start_index: int = 1,
) -> str:
    """Format non-blocking interactive actions as numbered CLI options."""
    norm = normalize_actions(actions)
    if not norm:
        return ""
    lines = ["", "Azioni rapide (scrivi il numero per eseguire, non bloccante):"]
    for idx, act in enumerate(norm, start=start_index):
        lines.append(f"  [{idx}] {act.label}  ({act.command})")
    return "\n".join(lines)


__all__ = [
    "InteractiveAction",
    "normalize_actions",
    "format_cli_actions_hint",
]
