"""A short-lived cache for read-only FieldSat results (extension: slow and broken tools).

The same lookup runs again and again: a decision question asks for the weather, the follow-up asks again,
another farmer asks about the same field a minute later. FieldSat's tools are read-only (the server marks
them `read_only_hint=True`), so a recent successful result is as good as a new one, and much faster.

Design:
- It is middleware around tool calls, so the agents and the MCP adapter stay unchanged.
- Key: the tool's name plus its arguments as canonical JSON. A different field (or a different
  `comparison_days`) is a different key, so it is never served another field's data.
- Only successful results are stored. An error ToolMessage or an exception passes straight through, so a
  broken provider is retried on the next call instead of being remembered.
- Results are copied in and out: other middleware (the tool-output fence) edits the reply it is given,
  and must never edit the stored copy.
- Only an allowlist of tools is cached. A tool that writes must never be served from a cache.
"""

import copy
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

logger = logging.getLogger(__name__)

# FieldSat's read-only tools. All three are annotated read_only_hint=True on the server.
READ_ONLY_FIELDSAT_TOOLS = ("list_fields", "get_weather_context", "get_satellite_analysis")


@dataclass
class _Entry:
    expires_at: float
    content: Any
    artifact: Any


class ToolCache(AgentMiddleware):
    """Caches successful results of read-only tools for `ttl_s` seconds.

    One instance is shared by every agent that reads FieldSat, so the orchestrator's `list_fields` and the
    specialists' weather and satellite calls all use the same cache, across requests and farmers.

    Args:
        ttl_s: How long a result is reused, in seconds. 0 turns the cache off.
        tools: The tool names that may be cached. Every other tool runs as normal.
        max_entries: Oldest entries are dropped beyond this, so memory stays bounded.
        clock: Returns the current time in seconds. Tests pass a fake clock.
    """

    def __init__(
        self,
        ttl_s: float,
        tools: Iterable[str] = READ_ONLY_FIELDSAT_TOOLS,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__()
        self.ttl_s = ttl_s
        self.cacheable = frozenset(tools)  # not `self.tools`: AgentMiddleware uses that for tools it adds
        self.max_entries = max_entries
        self.clock = clock
        self._entries: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(name: str, args: dict[str, Any]) -> tuple[str, str]:
        """The cache key: the tool name and its arguments as canonical JSON (sorted keys)."""
        return name, json.dumps(args, sort_keys=True, default=str)

    def clear(self) -> None:
        self._entries.clear()

    def _get(self, key: tuple[str, str]) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.expires_at <= self.clock():
            del self._entries[key]
            return None
        return entry

    def _put(self, key: tuple[str, str], result: ToolMessage) -> None:
        self._entries[key] = _Entry(
            expires_at=self.clock() + self.ttl_s,
            content=copy.deepcopy(result.content),
            artifact=copy.deepcopy(result.artifact),
        )
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    async def awrap_tool_call(self, request, handler):
        name = request.tool_call["name"]
        if self.ttl_s <= 0 or name not in self.cacheable:
            return await handler(request)
        key = self.key(name, request.tool_call.get("args") or {})
        entry = self._get(key)
        if entry is not None:
            self.hits += 1
            logger.info("tool cache hit: %s %s", name, key[1])
            return ToolMessage(
                content=copy.deepcopy(entry.content),
                artifact=copy.deepcopy(entry.artifact),
                tool_call_id=request.tool_call["id"],
                name=name,
                status="success",
            )
        self.misses += 1
        result = await handler(request)  # an exception propagates and nothing is stored
        if isinstance(result, ToolMessage) and result.status != "error":
            self._put(key, result)
        return result
