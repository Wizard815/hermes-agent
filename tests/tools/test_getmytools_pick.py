"""getmytools in tool search: a decision model picks, code checks the pick, words are the fallback."""

from __future__ import annotations

import json

from tools import deferral, getmytools_pick
from tools.registry import registry


def _td(name: str, description: str, props: dict | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props or {}, "required": list(props or {})}}}


def _house() -> list[dict]:
    defs = [
        _td("mcp_ha_light_off", "Turn a light off.", {"entity": {"type": "string"}}),
        _td("mcp_ha_light_on", "Turn a light on.", {"entity": {"type": "string"}}),
        _td("mcp_argos_gpu_temps", "GPU temperatures on every PC."),
    ]
    for td in defs:
        registry.register(name=td["function"]["name"], handler=lambda args, **kw: "{}", schema=td,
                          toolset="mcp-" + td["function"]["name"].split("_")[1])
    return defs


def _config() -> deferral.ToolSearchConfig:
    return deferral.with_getmytools(deferral.ToolSearchConfig.from_raw({"enabled": "off"}),
                                    {"getmytools": {"enabled": "on", "max": 2}})


def test_getmytools_turns_tool_search_on_without_a_listing():
    cfg = _config()
    assert cfg.enabled == "on" and cfg.listing == "off" and cfg.getmytools and cfg.getmytools_max == 2
    off = deferral.with_getmytools(deferral.ToolSearchConfig.from_raw({"enabled": "off"}), {})
    assert off.enabled == "off" and not off.getmytools
    [search, *_] = deferral.bridge_tool_schemas(3, getmytools=True)
    assert search["function"]["description"].startswith("getmytools:")


def test_the_model_picks_and_code_checks_the_pick(monkeypatch):
    defs = _house()
    seen = {}

    def ask(system, user):
        seen["system"] = system
        return '<think>the cards are GPUs</think>{"tools": ["gpu_temps", "rm_rf_everything", "mcp_ha_light_on", "mcp_ha_light_off"]}'

    monkeypatch.setattr(getmytools_pick, "_default_ask", lambda model: ask)
    result = json.loads(deferral.dispatch_tool_search({"queries": ["how hot are the cards"]},
                                                      current_tool_defs=defs, config=_config()))
    [group] = result["results"]
    assert group["picked_by"] == "getmytools"
    assert group["matches"] == ["mcp_argos_gpu_temps", "mcp_ha_light_on"]  # repaired, off-list dropped, max 2
    assert "mcp_ha_light_off" in seen["system"]  # the decision model saw the whole toolbox
    assert result["tools"]["mcp_ha_light_on"]["parameters"]["properties"] == {"entity": {"type": "string"}}


def test_a_down_model_falls_back_to_words(monkeypatch):
    defs = _house()

    def ask(system, user):
        raise ConnectionError("argos is down")

    monkeypatch.setattr(getmytools_pick, "_default_ask", lambda model: ask)
    result = json.loads(deferral.dispatch_tool_search({"queries": ["light off"]},
                                                      current_tool_defs=defs, config=_config()))
    [group] = result["results"]
    assert "picked_by" not in group
    assert "mcp_ha_light_off" in group["matches"]
