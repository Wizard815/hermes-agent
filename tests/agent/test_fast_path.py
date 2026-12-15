"""agent.fast_path: a short plain message's first call asks for a lower reasoning effort."""
from types import SimpleNamespace

from agent import fast_path
from agent.chat_completion_helpers import _reasoning_config_for_wire

ON = {"agent": {"fast_path": {"enabled": True}}}


def _settings(config=None, env=None):
    return fast_path.load_settings(config if config is not None else ON, env or {})


def test_off_by_default_and_env_wins():
    assert fast_path.load_settings({}, {})["enabled"] is False
    assert fast_path.load_settings({}, {"HERMES_FAST_PATH": "1"})["enabled"] is True
    assert fast_path.load_settings(ON, {"HERMES_FAST_PATH": "0"})["enabled"] is False
    assert _settings(env={"HERMES_FAST_PATH_EFFORT": "xhigh"})["effort"] == "low"  # never a slow effort
    assert _settings({"agent": {"fast_path": {"enabled": "yes", "max_chars": "x"}}})["max_chars"] == 160


def test_short_plain_messages_only():
    s = _settings()
    assert fast_path.why_not_trivial("ok thanks!", s) is None
    assert fast_path.why_not_trivial("[Replying to: long thing]\nyes go ahead", s) is None
    assert fast_path.why_not_trivial("look at https://example.com", s) == "url"
    assert fast_path.why_not_trivial("```\nls\n```", s) == "code"
    assert fast_path.why_not_trivial("word " * 30, s) == "too_many_words"
    assert fast_path.why_not_trivial("x" * 200, s) == "too_long"
    assert fast_path.why_not_trivial([{"type": "image_url"}], s) == "not_text"
    assert fast_path.why_not_trivial("[image attached] what is it", s) == "attachment"


def test_first_call_only_and_only_lowers():
    agent = SimpleNamespace(_api_call_count=1)
    assert fast_path.plan_for_turn(agent, "is plex up?", _settings()) == "low"
    assert fast_path.apply(agent, {"enabled": True, "effort": "high"}) == {"enabled": True, "effort": "low"}
    assert fast_path.apply(agent, {"enabled": True, "effort": "minimal"}) == {"enabled": True, "effort": "minimal"}
    assert fast_path.apply(agent, {"enabled": False, "effort": "none"}) == {"enabled": False, "effort": "none"}
    agent._api_call_count = 2  # the model called a tool: back to the configured effort
    assert fast_path.apply(agent, {"enabled": True, "effort": "high"}) == {"enabled": True, "effort": "high"}
    fast_path.plan_for_turn(agent, "please refactor the whole module and add tests for it all " * 3, _settings())
    agent._api_call_count = 1
    assert fast_path.apply(agent, {"enabled": True, "effort": "high"}) == {"enabled": True, "effort": "high"}


def test_off_plans_nothing():
    agent = SimpleNamespace(_api_call_count=1)
    assert fast_path.plan_for_turn(agent, "ok", fast_path.load_settings({}, {})) is None
    assert agent._fast_path_effort is None


def test_wire_config_carries_the_fast_effort():
    agent = SimpleNamespace(reasoning_config={"enabled": True, "effort": "high"}, _api_call_count=1,
                            _fast_path_effort="low", _reasoning_effort_levels=None)
    assert _reasoning_config_for_wire(agent) == {"enabled": True, "effort": "low"}
    agent._api_call_count = 2
    assert _reasoning_config_for_wire(agent) == {"enabled": True, "effort": "high"}
