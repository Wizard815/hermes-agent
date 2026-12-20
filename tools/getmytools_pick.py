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
        mode: full       # full = a chat model picks | lite = a ranker scores, code picks
        ranker_model: "" # lite: a /v1/rerank model (Qwen3-Reranker, bge-reranker, Nemotron rerank)
        ranker_url: ""   # lite: the ranker's /v1 address (Argos, llama-server --rerank)
        ranker_key_env: "" # lite: env var holding the ranker's key
        ranker_check: "" # lite: a second ranker that must agree on a single pick

Lite is the same as Studio-cli's (packages/studio-cli/internal/getmytools/lite.go
in hermes-studio): the best tool must stand out from the toolbox's spread, a
clear winner goes alone, close ones go together (a doing tool first for a doing
ask). Rankers score on different scales, so the rules use the spread, never
the raw score. A down ranker falls back to word search like a down model.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

RULES = """You are the tool helper for a working AI. It holds only a few basic tools and asks you for the one it needs, like someone under a car asking a kid for the right socket wrench. You hold the toolbox below, sorted by the app each tool belongs to.
How to pick:
1. Find the app first: which machine, place or service is the ask about? The same kind of tool can be in two apps; take the one for the place asked about.
2. Then the tool: match the ask's action (show, check, list, find = a reading tool; start, stop, set, add, send = a doing tool).
3. Give the fewest tools, at most {max}. One is best. Give two when two could both be the one meant.
4. Always include the tool that does what was asked. If it needs a name or id found first, give the finding tool too, never the finding tool alone. The working AI fills in the arguments, so a missing id is never a reason to pick none.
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
    def line(key: str) -> str:
        v = str(raw.get(key) or "").strip()
        return v if "\n" not in v else ""

    mode = "lite" if line("mode").lower() == "lite" and line("ranker_model") else "full"
    return {"enabled": enabled, "model": line("model"), "max": max(1, min(5, n)), "mode": mode,
            "ranker_model": line("ranker_model"), "ranker_url": line("ranker_url"),
            "ranker_key_env": line("ranker_key_env"), "ranker_check": line("ranker_check")}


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


# --- Lite: a ranker scores, code picks -------------------------------------

_DOING_ASK = re.compile(r"(?i)\b(start|stop|restart|kick|reboot|pause|unpause|resume|kill|turn (on|off)|switch|set|change|add|create|make|delete|remove|send|post|run|launch|update|install|approve|deny|move|lock|unlock|open|close|play|cancel|rename|book|order)\b")
_READ_ASK = re.compile(r"(?i)\b(is|are|show|check|list|what|which|how|why|when|where|find|look|see|status|tell|read|any|whats|what's)\b")
_READ_TOOL = re.compile(r"(?i)(^|_)(get|list|search|show|read|find|status|info|logs?|history|check|lookup|query|stats|describe)(_|$)")
_DOING_TOOL = re.compile(r"(?i)(^|_)(action|start|stop|restart|set|create|add|delete|remove|send|post|run|update|toggle|turn|pause|approve|move|write|cancel|exec|kill|reboot|install|book|play)(_|$)")
_STOP = frozenset("a an the to of in on for and or is are my me i it its this that what whats with from at by be do does can please".split())

STAND, CLOSE, CLEAR = 4.0, 0.6, 0.4


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _STOP or len(w) < 2:
            continue
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


def rank_doc(entry) -> str:
    """The text a ranker reads for one tool."""
    doc = f"{entry.source_name or 'other'} / {entry.name}: {_first_line(entry.description, 300)}"
    args = _args(entry.schema)
    return doc + (f" (takes {', '.join(args)})" if args else "")


def lite_move(query: str, catalog: list, scores: list[float], max_tools: int = 3) -> list:
    """Scores (one per entry, any scale) to the entries to hand; [] = nothing stands out."""
    if not catalog or len(scores) != len(catalog):
        return []
    if any(s < 0 or s > 1 for s in scores):
        scores = [1 / (1 + math.exp(-s)) for s in scores]
    ranked = sorted(zip(scores, range(len(catalog))), key=lambda p: (-p[0], p[1]))
    rest = ranked[min(len(ranked) - 1, 5):]
    mid = rest[len(rest) // 2][0]
    mean = sum(s for s, _ in rest) / len(rest)
    spread = math.sqrt(sum((s - mean) ** 2 for s, _ in rest) / len(rest))
    best = ranked[0][0]
    lead = best - mid
    if spread < 1e-9:
        spread = max(lead, 1e-9) / (STAND * 2)
    top = catalog[ranked[0][1]]
    need = STAND if _words(query) & _words(f"{top.name} {top.description}") else STAND * 1.5
    if lead <= 0 or lead / spread < need:
        return []
    if len(ranked) == 1 or (ranked[1][0] - mid) / lead < CLEAR:
        return [top]
    close = [catalog[i] for s, i in ranked if (s - mid) / lead >= CLOSE]
    doing = bool(_DOING_ASK.search(query)) and not query.strip().endswith("?")
    reading = not doing and bool(_READ_ASK.search(query))
    if len(close) > 1 and (doing or reading):
        want = _DOING_TOOL if doing else _READ_TOOL
        close.sort(key=lambda e: 0 if want.search(e.name) else 1)
    return close[:max_tools]


def _default_rank(url: str, key_env: str) -> Callable[[str, str, list[str]], list[float]]:
    def rank(model: str, query: str, docs: list[str]) -> list[float]:
        # health: allow PLC0415 -- httpx loads only when Lite getmytools is on
        import httpx

        base = url.rstrip("/")
        if not base.endswith("/v1"):
            base += "/v1"
        headers = {"Content-Type": "application/json", "X-Argos-Priority": "low"}
        key = os.environ.get(key_env, "") if key_env else ""
        if key:
            headers["Authorization"] = f"Bearer {key}"
        res = httpx.post(f"{base}/rerank", json={"model": model, "query": query[:2000], "documents": docs},
                         headers=headers, timeout=60, follow_redirects=False)
        res.raise_for_status()
        out = [None] * len(docs)
        for r in res.json().get("results") or []:
            i = r.get("index")
            score = r.get("relevance_score", r.get("score"))
            if isinstance(i, int) and 0 <= i < len(docs) and isinstance(score, (int, float)):
                out[i] = float(score)
        if any(s is None for s in out):
            raise ValueError("the ranker did not score every tool")
        return out
    return rank


def pick_lite(query: str, catalog: list, cfg: dict[str, Any], *, max_tools: int = 3,
              rank: Optional[Callable[[str, str, list[str]], list[float]]] = None) -> Optional[list]:
    """Lite pick: None when the ranker could not answer (the caller searches by words)."""
    if not catalog or not query.strip():
        return None
    if rank is None:
        if not cfg.get("ranker_url"):
            logger.warning("getmytools lite: no ranker_url set; searching by words")
            return None
        rank = _default_rank(cfg["ranker_url"], cfg.get("ranker_key_env", ""))
    docs = [rank_doc(e) for e in catalog]
    try:
        got = lite_move(query, catalog, rank(cfg["ranker_model"], query, docs), max_tools)
    except Exception:  # health: allow BLE001 -- a down ranker must never break tool search
        logger.warning("getmytools lite: the ranker failed; searching by words", exc_info=True)
        return None
    check = cfg.get("ranker_check")
    if check and len(got) == 1:
        try:
            second = lite_move(query, catalog, rank(check, query, docs), max_tools)
        except Exception:  # health: allow BLE001 -- the check ranker is optional
            second = got
        if len(second) != 1 or second[0] is not got[0]:
            got += [e for e in second if e not in got][: max_tools - len(got)]
    return got
