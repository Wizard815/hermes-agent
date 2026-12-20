"""getmytools, built into tool search (Wizard815/getmytools, after its picker).

With ``tools.getmytools.enabled: on`` in a profile, every deferrable tool (MCP
servers and plugins; the basic core tools stay in the list) sits behind the
tool_search bridge, and a search is answered by a decision model that sees
the whole deferred toolbox, one line per tool, and picks the one to three
tools the ask needs. Code checks the pick: only names from the toolbox, no
repeats, at most ``max``. A failed or empty answer falls back to the lexical
search, so tool search never gets worse than it was.

Config (profile config.yaml)::

    tools:
      getmytools:
        enabled: off     # on | off
        model: ""        # the decision model; "" = the auxiliary "getmytools" task's route (main model by default)
        max: 3           # tools per ask, 1..5
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

RULES = """You are the tool helper for a working AI. It holds only a few basic tools and asks you for the one it needs, like someone under a car asking a kid for the right socket wrench. You hold the toolbox below, sorted by the app each tool belongs to.
How to pick:
1. Find the app first: which machine, place or service is the ask about? The same kind of tool can be in two apps; take the one for the place asked about.
2. Then the tool: match the ask's action (show, check, list, find = a reading tool; start, stop, set, add, send = a doing tool).
3. Give the fewest tools, at most {max}. One is best. Give two when the job needs both (find, then act) or when two could both be the one meant.
Think about what the ask means, not only its words.
Pick only exact names from the toolbox. If no tool can do the job, pick none.
Answer with JSON only: {{"tools": ["name"], "note": "a few words on why"}}
"""

_THINK = re.compile(r"(?s)<think>.*?</think>")


def settings(tools_cfg: Any) -> dict[str, Any]:
    """``tools.getmytools`` cleaned: {"enabled": bool, "model": str, "max": int}."""
    raw = tools_cfg.get("getmytools") if isinstance(tools_cfg, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    enabled = str(raw.get("enabled", "off")).strip().lower() in ("on", "true", "1", "yes")
    try:
        n = int(raw.get("max", 3))
    except (TypeError, ValueError):
        n = 3
    model = str(raw.get("model") or "").strip()
    return {"enabled": enabled, "model": model if "\n" not in model else "", "max": max(1, min(5, n))}


def _first_line(text: str, n: int) -> str:
    text = (text or "").strip().split("\n", 1)[0]
    return text if len(text) <= n else text[:n] + "…"


def _args(schema: dict[str, Any]) -> list[str]:
    try:
        props = schema["function"]["parameters"].get("properties") or {}
    except (TypeError, KeyError, AttributeError):
        return []
    return sorted(str(k) for k in props)[:12]


def toolbox_prompt(catalog: list, max_tools: int) -> tuple[str, dict[str, str]]:
    """The system message: rules plus every tool, grouped by app, in name order (cache friendly)."""
    lines = [RULES.format(max=max_tools)]
    ok: dict[str, str] = {}
    group = None
    for entry in sorted(catalog, key=lambda e: (e.source_name or "", e.name)):
        if entry.source_name != group:
            group = entry.source_name
            lines.append(f"\n## {group or 'other'}")
        ok[entry.name.lower()] = entry.name
        line = f"- {entry.name}: {_first_line(entry.description, 160)}"
        args = _args(entry.schema)
        if args:
            line += f" (takes {', '.join(args)})"
        lines.append(line)
    return "\n".join(lines) + "\n", ok


def parse_choice(text: str) -> Optional[list[str]]:
    """The tool names out of {"tools": [...]}: the last JSON object that parses wins; None = no JSON."""
    text = _THINK.sub("", text or "")
    end = text.rfind("}")
    while end >= 0:
        start = text.rfind("{", 0, end)
        while start >= 0:
            try:
                obj = json.loads(text[start:end + 1])
            except ValueError:
                obj = None
            if isinstance(obj, dict) and isinstance(obj.get("tools"), list):
                return [str(t) for t in obj["tools"]]
            start = text.rfind("{", 0, start)
        end = text.rfind("}", 0, end)
    return None


def _repair(name: str, catalog: list) -> Optional[str]:
    """A name without its server prefix maps to the one tool it must mean."""
    name = name.strip().lower()
    found = [e.name for e in catalog if e.name.lower().endswith("_" + name) and len(name) >= 4]
    return found[0] if len(found) == 1 else None


def _default_ask(model: str) -> Callable[[str, str], str]:
    def ask(system: str, user: str) -> str:
        # health: allow PLC0415 -- the auxiliary client is heavy and loads only when getmytools is on
        from agent.auxiliary_client import call_llm, extract_content_or_reasoning

        response = call_llm(task="getmytools", model=model or None, temperature=0, max_tokens=1500, timeout=60,
                            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return extract_content_or_reasoning(response)
    return ask


def pick(query: str, catalog: list, *, max_tools: int = 3, model: str = "",
         ask: Optional[Callable[[str, str], str]] = None) -> Optional[list]:
    """Catalog entries the decision model picks for ``query``; None when it could not answer
    (the caller then searches by words). [] means it looked and nothing fits."""
    if not catalog or not query.strip():
        return None
    system, ok = toolbox_prompt(catalog, max_tools)
    try:
        text = (ask or _default_ask(model))(system, f"Ask: {query.strip()}\n")
    except Exception:  # health: allow BLE001 -- a down decision model must never break tool search
        logger.warning("getmytools: the decision model failed; searching by words", exc_info=True)
        return None
    picked = parse_choice(text)
    if picked is None:
        picked = [e.name for e in catalog if e.name in (text or "")]
        if not picked:
            return None
    by_name = {e.name: e for e in catalog}
    got: list = []
    for raw in picked:
        real = ok.get(str(raw).strip().lower()) or _repair(str(raw), catalog)
        if real and by_name[real] not in got:
            got.append(by_name[real])
        if len(got) == max_tools:
            break
    if picked and not got:
        logger.info("getmytools: the model named only tools off the list: %s", picked[:5])
        return None
    return got
