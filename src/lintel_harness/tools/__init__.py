from __future__ import annotations

from ..config import ActionSpace, HarnessConfig
from .auxiliary import RECALL_EVENT, UPDATE_PLAN
from .base import Tool, ToolContext, ToolOutput, run_tool, truncate
from .files import EDIT_FILE, READ_FILE, WRITE_FILE
from .search import GLOB_FILES, GREP_TEXT, LIST_FILES
from .shell import BASH_FULL, BASH_ONLY
from .web import WEB_FETCH


def build_tools(config: HarnessConfig) -> list[Tool]:
    """Active registry for a configuration; order is fixed so the request prefix stays cacheable."""
    if config.action_space == ActionSpace.FULL:
        tools = [READ_FILE, WRITE_FILE, EDIT_FILE, LIST_FILES, GLOB_FILES, GREP_TEXT]
        if config.web_fetch:
            tools.append(WEB_FETCH)
        tools.append(BASH_FULL)
    else:
        tools = [BASH_ONLY]
    if config.planning:
        tools.append(UPDATE_PLAN)
    if config.tier.recall:
        tools.append(RECALL_EVENT)
    return tools


__all__ = ["Tool", "ToolContext", "ToolOutput", "build_tools", "run_tool", "truncate"]
