"""Fast path for short messages: a lower reasoning effort on the first call of a trivial turn.

A trivial turn is a short, plain message ("ok thanks", "yes go ahead", "is plex up?")
that a model nearly always answers without tools. With ``agent.fast_path.enabled`` the
FIRST model call of such a turn asks for ``agent.fast_path.effort`` (default ``low``)
instead of the configured effort. The system prompt, tools and history do not change, so
the prompt cache prefix stays warm. If the model calls a tool anyway, every later call
of the turn goes back to the configured effort: a wrong guess costs one quicker call.

The effort is only ever lowered, never raised, and a reasoning config that is off stays
off. Idea from affaan-m/hermes-agent (MIT, "measured trivial-turn latency fast path");
its first-byte cutoff is not ported, because local servers (Argos, llama.cpp) may load
a model before their first byte and Hermes deliberately waits for them.

Config (``agent.fast_path`` in config.yaml; env wins):
  enabled     HERMES_FAST_PATH=1|0          default off
  effort      HERMES_FAST_PATH_EFFORT       default low (none, minimal, low, medium)
  max_chars   HERMES_FAST_PATH_MAX_CHARS    default 160
  max_words   HERMES_FAST_PATH_MAX_WORDS    default 24
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
FAST_EFFORTS = {"none", "minimal", "low", "medium"}
DEFAULTS = {"enabled": False, "effort": "low", "max_chars": 160, "max_words": 24}

# Lines gateways put before the user's own words.
_WRAPPER_LINE = re.compile(r"^\[(Replying to|Thread context|Forwarded|Quoted)[^\]]*\].*$", re.IGNORECASE)
_ATTACHMENT = re.compile(r"\[(image|file|voice|audio|video|document|sticker|attachment)", re.IGNORECASE)
_URL = re.compile(r"https?://", re.IGNORECASE)


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_settings(config: Optional[dict] = None, env: Optional[dict] = None) -> dict:
    """Defaults, then ``agent.fast_path`` from config.yaml, then the environment."""
    env = os.environ if env is None else env
    settings = dict(DEFAULTS)
    if config is None:
        try:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly() or {}
        except Exception:  # noqa: BLE001 - no config means defaults
            config = {}
    block = ((config or {}).get("agent") or {}).get("fast_path")
    if isinstance(block, dict):
        for key in settings:
            if block.get(key) is not None:
                settings[key] = block[key]
    if "HERMES_FAST_PATH" in env:
        settings["enabled"] = env["HERMES_FAST_PATH"]
    if env.get("HERMES_FAST_PATH_EFFORT"):
        settings["effort"] = env["HERMES_FAST_PATH_EFFORT"]
    for key, name in (("max_chars", "HERMES_FAST_PATH_MAX_CHARS"), ("max_words", "HERMES_FAST_PATH_MAX_WORDS")):
        if env.get(name):
            settings[key] = env[name]
    settings["enabled"] = settings["enabled"] is True or _truthy(settings["enabled"])
    effort = str(settings["effort"]).strip().lower()
    settings["effort"] = effort if effort in FAST_EFFORTS else DEFAULTS["effort"]
    for key in ("max_chars", "max_words"):
        try:
            settings[key] = max(1, int(settings[key]))
        except (TypeError, ValueError):
            settings[key] = DEFAULTS[key]
    return settings


def why_not_trivial(text: Any, settings: dict) -> Optional[str]:
    """None when the message is trivial, else the reason it isn't."""
    if not isinstance(text, str):
        return "not_text"  # content parts: pictures, files
    body = "\n".join(line for line in text.splitlines() if not _WRAPPER_LINE.match(line.strip())).strip()
    if not body:
        return "empty"
    if len(body) > settings["max_chars"]:
        return "too_long"
    if len(body.split()) > settings["max_words"]:
        return "too_many_words"
    if "```" in body:
        return "code"
    if _URL.search(body):
        return "url"
    if _ATTACHMENT.search(body):
        return "attachment"
    if body.count("\n") >= 3:
        return "multiline"
    return None


def plan_for_turn(agent: Any, text: Any, settings: Optional[dict] = None) -> Optional[str]:
    """Decide once per turn. Returns the fast effort, or None. Never raises."""
    effort = None
    try:
        settings = settings or load_settings()
        if settings["enabled"]:
            reason = why_not_trivial(text, settings)
            if reason is None:
                effort = settings["effort"]
                logger.info("fast path: short message, first call asks for reasoning effort %s", effort)
            else:
                logger.debug("fast path: not a short message (%s)", reason)
    except Exception:  # noqa: BLE001 - the fast path must never break a turn
        logger.debug("fast path planning failed", exc_info=True)
        effort = None
    try:
        agent._fast_path_effort = effort
    except Exception:  # noqa: BLE001
        pass
    return effort


def apply(agent: Any, cfg: Any) -> Any:
    """``cfg`` with the fast effort on the turn's first call; otherwise ``cfg`` unchanged."""
    effort = getattr(agent, "_fast_path_effort", None)
    if not isinstance(effort, str) or effort not in FAST_EFFORTS:
        return cfg
    calls = getattr(agent, "_api_call_count", 0)
    if not isinstance(calls, int) or calls > 1:
        return cfg
    if not isinstance(cfg, dict) or cfg.get("enabled") is False:
        return cfg
    current = str(cfg.get("effort") or "medium").strip().lower()
    if current not in EFFORT_ORDER or EFFORT_ORDER.index(effort) >= EFFORT_ORDER.index(current):
        return cfg  # only ever lower
    return {**cfg, "effort": effort}
