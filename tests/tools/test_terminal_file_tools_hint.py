"""terminal.file_tools_hint picks the file-tools line of the terminal tool's description."""
from unittest.mock import patch

import pytest

from tools import schemas
from tools.terminal_tool import TERMINAL_BATCH_HINT, TERMINAL_FILE_TOOLS_HINT, TERMINAL_SCHEMA

FILE_TOOLS = {"terminal", "read_file", "search_files", "patch", "write_file"}


def _terminal(mode, available=FILE_TOOLS):
    config = {"terminal": {"file_tools_hint": mode}} if mode is not None else {}
    td = {"type": "function", "function": dict(TERMINAL_SCHEMA)}
    with patch("hermes_cli.config.load_config_readonly", return_value=config):
        return schemas._rewrite_terminal(td, set(available))["function"]["description"]


def test_default_steers_file_work_to_the_file_tools():
    assert _terminal(None).endswith(TERMINAL_FILE_TOOLS_HINT + ".")
    assert _terminal("files").endswith(TERMINAL_FILE_TOOLS_HINT + ".")


def test_batch_names_studio_batch_instead():
    text = _terminal("batch")
    assert text.endswith(TERMINAL_BATCH_HINT + ".")
    assert "studio-batch" in text
    assert TERMINAL_FILE_TOOLS_HINT not in text


def test_off_leaves_the_description_alone():
    assert _terminal("off") == TERMINAL_SCHEMA["description"]


@pytest.mark.parametrize("mode", ["", "BATCH ", "loud", 3])
def test_unknown_values_fall_back_or_normalise(mode):
    text = _terminal(mode)
    assert text.endswith((TERMINAL_FILE_TOOLS_HINT + ".", TERMINAL_BATCH_HINT + "."))
    if mode == "BATCH ":
        assert text.endswith(TERMINAL_BATCH_HINT + ".")


def test_a_terminal_only_session_gets_no_line_in_any_mode():
    for mode in ("files", "batch"):
        assert _terminal(mode, {"terminal"}) == TERMINAL_SCHEMA["description"]


def test_a_broken_config_is_the_default():
    td = {"type": "function", "function": dict(TERMINAL_SCHEMA)}
    with patch("hermes_cli.config.load_config_readonly", side_effect=RuntimeError("bad yaml")):
        assert schemas._rewrite_terminal(td, FILE_TOOLS)["function"]["description"].endswith(TERMINAL_FILE_TOOLS_HINT + ".")
