"""Supplemental reference material helpers."""

from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, Sequence

DEFAULT_MAX_ITEMS = 12
DEFAULT_MAX_TOTAL_CHARS = 12000


def normalize_reference_materials(
    materials: Sequence[str] | str | None,
    max_items: int = DEFAULT_MAX_ITEMS,
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS,
) -> List[str]:
    """Clean user-supplied reference material while preserving useful text."""

    if materials is None:
        return []
    if isinstance(materials, str):
        source: Iterable[str] = [materials]
    else:
        source = materials

    cleaned: List[str] = []
    remaining = max(0, int(max_total_chars))
    for item in source:
        text = str(item or "").strip()
        if not text:
            continue
        if remaining <= 0 or len(cleaned) >= max_items:
            break
        if len(text) > remaining:
            text = text[:remaining].rstrip() + "\n...[reference truncated]"
        cleaned.append(text)
        remaining -= len(text)
    return cleaned


def render_reference_materials(materials: Sequence[str] | str | None) -> str:
    refs = normalize_reference_materials(materials)
    if not refs:
        return ""
    return "\n\n".join("[Reference %d]\n%s" % (index, item) for index, item in enumerate(refs, start=1))


def normalize_agent_reference_materials(
    materials_by_agent: Mapping[str, Sequence[str] | str] | None,
    max_items_per_agent: int = DEFAULT_MAX_ITEMS,
    max_total_chars_per_agent: int = DEFAULT_MAX_TOTAL_CHARS,
) -> Dict[str, List[str]]:
    if not materials_by_agent:
        return {}
    normalized: Dict[str, List[str]] = {}
    for agent_id, materials in materials_by_agent.items():
        key = str(agent_id or "").strip()
        if not key:
            continue
        refs = normalize_reference_materials(
            materials,
            max_items=max_items_per_agent,
            max_total_chars=max_total_chars_per_agent,
        )
        if refs:
            normalized[key] = refs
    return normalized


def combine_reference_materials(
    global_materials: Sequence[str] | str | None,
    agent_materials: Sequence[str] | str | None,
) -> List[str]:
    combined: List[str] = []
    combined.extend(normalize_reference_materials(global_materials))
    combined.extend(normalize_reference_materials(agent_materials))
    return normalize_reference_materials(combined)
