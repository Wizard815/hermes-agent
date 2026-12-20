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


def _lite_config(**extra) -> deferral.ToolSearchConfig:
    gmt = {"enabled": "on", "max": 3, "mode": "lite", "ranker_model": "rank-small", "ranker_url": "http://argos:8080"}
    gmt.update(extra)
    return deferral.with_getmytools(deferral.ToolSearchConfig.from_raw({"enabled": "off"}), {"getmytools": gmt})


def _many(defs: list[dict]) -> list[dict]:
    """The house plus 30 dull tools, so the spread means something."""
    for i in range(30):
        td = _td(f"mcp_misc_tool_{i:02d}", "Does something else.")
        registry.register(name=td["function"]["name"], handler=lambda args, **kw: "{}", schema=td, toolset="mcp-misc")
        defs.append(td)
    return defs


def test_lite_mode_asks_the_ranker_and_works_on_any_scale(monkeypatch):
    defs = _many(_house())
    asked = []

    def factory(url, key_env):
        def rank(model, query, docs):
            asked.append((url, model, query))
            # A Nemotron-sized best score: 0.07 against a floor near 0.001.
            return [0.07 if "light_off" in d else 0.001 + (i % 3) * 0.0001 for i, d in enumerate(docs)]
        return rank

    monkeypatch.setattr(getmytools_pick, "_default_rank", factory)
    monkeypatch.setattr(getmytools_pick, "_default_ask", lambda model: (_ for _ in ()).throw(AssertionError("no chat model in lite")))
    result = json.loads(deferral.dispatch_tool_search({"queries": ["turn off the kitchen light"]},
                                                      current_tool_defs=defs, config=_lite_config()))
    [group] = result["results"]
    assert group["picked_by"] == "getmytools" and group["matches"] == ["mcp_ha_light_off"]
    assert asked == [("http://argos:8080", "rank-small", "turn off the kitchen light")]


def test_lite_hands_nothing_when_nothing_stands_out_and_falls_back_without_a_ranker(monkeypatch):
    defs = _many(_house())
    monkeypatch.setattr(getmytools_pick, "_default_rank",
                        lambda url, key_env: lambda model, query, docs: [0.01 + (i % 3) * 0.001 for i in range(len(docs))])
    [group] = json.loads(deferral.dispatch_tool_search({"queries": ["what's the stock price of AMD"]},
                                                       current_tool_defs=defs, config=_lite_config()))["results"]
    assert group["picked_by"] == "getmytools" and group["matches"] == []
    # No ranker address: word search, as before.
    [group] = json.loads(deferral.dispatch_tool_search({"queries": ["light off"]}, current_tool_defs=defs,
                                                       config=_lite_config(ranker_url="")))["results"]
    assert "picked_by" not in group and "mcp_ha_light_off" in group["matches"]
    # Lite without a ranker model is full.
    assert getmytools_pick.settings({"getmytools": {"mode": "lite"}})["mode"] == "full"


def test_lite_ranker_address_defaults_to_the_profiles_model_server():
    cfg = deferral.with_getmytools(deferral.ToolSearchConfig.from_raw({"enabled": "off"}),
                                   {"getmytools": {"enabled": "on", "mode": "lite", "ranker_model": "r"}},
                                   default_ranker_url="http://argos:8080/v1")
    assert cfg.getmytools_lite == ("r", "http://argos:8080/v1", "", "")
