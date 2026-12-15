"""Extension case 2, slow and broken tools: time limits, the `missing` list and the tool cache.

Every test runs offline: scripted models, the in-memory fake FieldSat (which has the SLOW field), and stand-in
agents that hang or raise. The time limits are fractions of a second so the suite stays fast.
"""

import asyncio
import re
import time
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.weather import build_weather_agent
from agrivibe.config import Settings
from agrivibe.core.tool_cache import ToolCache
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService, missing_note, missing_specialists
from tests.fakes import CALLS, ScriptedChatModel, load_fake_fieldsat
from tests.test_chat import MINNERIYA, calls, chat

SLOW = "SL-PADDY-SLOW"
POOR = "SL-PADDY-POOR"


def requirements(field_id: str, problem: str = "should I spray this week") -> dict:
    return {"field_id": field_id, "crop": "paddy", "problem": problem, "timeframe": "this week"}


class HangingAgent:
    """A specialist that never answers in time, like one stuck on a slow FieldSat provider."""

    def __init__(self, name: str):
        self.name = name
        self.started = 0

    async def ainvoke(self, *args, **kwargs):
        self.started += 1
        await asyncio.sleep(60)


class BrokenAgent:
    """A specialist whose FieldSat connection is gone: the server was stopped mid-question."""

    def __init__(self, name: str):
        self.name = name

    async def ainvoke(self, *args, **kwargs):
        raise ConnectionError("All connection attempts failed: http://fieldsat:8001/mcp")


def use_resilient_orchestrator(
    vector_store, timeout_s=None, cache=None, weather_agent=None, farm_context_agent=None, advisory_agent=None,
    **replies
):
    """Like test_chat.use_orchestrator, plus the extension's time limit and cache.

    Pass `weather_agent`, `farm_context_agent` or `advisory_agent` to replace that specialist with a stand-in agent.
    """
    names = ["orchestrator", "weather", "farm_context", "knowledge", "advisory"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        weather_agent or build_weather_agent(models["weather"], fieldsat, cache=cache),
        farm_context_agent or build_farm_context_agent(models["farm_context"], fieldsat, cache=cache),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        advisory_agent or build_advisory_agent(models["advisory"]),
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
        specialist_timeout_s=timeout_s,
        tool_cache=cache,
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)
    return models


@pytest.fixture(autouse=True)
def reset_fieldsat_calls():
    CALLS.clear()
    yield
    CALLS.clear()


# ---------- Settings ----------


def test_settings_have_defaults():
    settings = Settings()
    assert settings.specialist_timeout_s == 30.0
    assert settings.tool_cache_ttl_s == 300.0


def test_settings_read_the_environment(monkeypatch):
    monkeypatch.setenv("SPECIALIST_TIMEOUT_S", "8")
    monkeypatch.setenv("TOOL_CACHE_TTL_S", "0")
    settings = Settings()
    assert settings.specialist_timeout_s == 8.0
    assert settings.tool_cache_ttl_s == 0.0  # 0 is allowed: it turns the cache off


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("SPECIALIST_TIMEOUT_S", "0", "SPECIALIST_TIMEOUT_S must be a number of seconds above 0"),
        ("SPECIALIST_TIMEOUT_S", "-5", "SPECIALIST_TIMEOUT_S must be a number of seconds above 0"),
        ("TOOL_CACHE_TTL_S", "-1", "TOOL_CACHE_TTL_S must be 0 (cache off) or a positive number"),
        ("SPECIALIST_TIMEOUT_S", "soon", "specialist_timeout_s"),  # not a number: pydantic names the field
    ],
)
def test_invalid_settings_fail_with_a_clear_error(monkeypatch, name, value, message):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=re.escape(message)):
        Settings()


# ---------- Time limits and `missing` ----------


def test_slow_field_times_out_and_the_turn_carries_on(client, vector_store):
    """The SL-PADDY-SLOW acceptance example: both FieldSat specialists hit the slow provider."""
    use_resilient_orchestrator(
        vector_store,
        timeout_s=0.5,
        orchestrator=[
            calls(("save_requirements", requirements(SLOW))),
            calls(("ask_farm_context_agent", {"task": "NDVI trend"}), ("ask_weather_agent", {"task": "Rain"})),
            AIMessage(content="I could not get the field data in time, so check the field before spraying."),
        ],
        farm_context=[calls(("get_satellite_analysis", {"field_id": SLOW, "comparison_days": 14}))],
        weather=[calls(("get_weather_context", {"field_id": SLOW}))],
    )

    started = time.perf_counter()
    body = chat(client, "Should I spray SL-PADDY-SLOW this week?")
    elapsed = time.perf_counter() - started

    assert elapsed < 5, f"took {elapsed:.1f}s: the 20 s provider delay was not cut off"
    assert body["missing"] == ["weather", "farm_context"]
    assert body["findings"]["weather"]["data"] == {}
    assert "did not answer within 0.5 seconds" in body["findings"]["weather"]["summary"]
    assert "specialist_timeout" in body["guardrails"]
    assert "rain and forecast for your field and the satellite view" in body["answer"]


def test_one_slow_specialist_does_not_hold_up_the_others(client, vector_store):
    hanging = HangingAgent("farm_context_agent")
    use_resilient_orchestrator(
        vector_store,
        timeout_s=0.3,
        farm_context_agent=hanging,
        orchestrator=[
            calls(("save_requirements", requirements(MINNERIYA))),
            calls(("ask_farm_context_agent", {"task": "NDVI trend"}), ("ask_weather_agent", {"task": "Rain"})),
            AIMessage(content="46 mm of rain is expected; the satellite view is not available."),
        ],
        weather=[calls(("get_weather_context", {"field_id": MINNERIYA})), AIMessage(content="46 mm expected.")],
    )

    body = chat(client, "Is my Minneriya field stressed?")

    assert hanging.started == 1
    assert body["missing"] == ["farm_context"]
    assert body["findings"]["weather"]["data"]["rainfall_forecast_next_48_hours_mm"] == 46.0
    assert body["tools_called"] == ["save_requirements", "ask_farm_context_agent", "ask_weather_agent"]


def test_fieldsat_stopped_mid_question_does_not_crash(client, vector_store):
    use_resilient_orchestrator(
        vector_store,
        timeout_s=5,
        weather_agent=BrokenAgent("weather_agent"),
        orchestrator=[
            calls(("save_requirements", requirements(MINNERIYA))),
            calls(("ask_weather_agent", {"task": "Rain last week"})),
            AIMessage(content="I could not reach the weather service."),
        ],
    )

    response = client.post("/chat", json={"message": "Has it rained on Minneriya?", "user_id": "farmer-001"})

    assert response.status_code == 200
    body = response.json()
    assert body["missing"] == ["weather"]
    assert "specialist_error" in body["guardrails"]
    assert body["findings"]["weather"]["summary"].startswith("This agent failed")


def test_advisory_timeout_is_reported(client, vector_store):
    use_resilient_orchestrator(
        vector_store,
        timeout_s=0.3,
        advisory_agent=HangingAgent("advisory_agent"),
        orchestrator=[
            calls(("save_requirements", requirements(MINNERIYA))),
            calls(("ask_weather_agent", {"task": "Rain"})),
            calls(("ask_advisory_agent", {"decision": "Should the farmer spray this week?"})),
        ],
        weather=[calls(("get_weather_context", {"field_id": MINNERIYA})), AIMessage(content="46 mm expected.")],
    )

    body = chat(client, "Should I spray my Minneriya field this week?")

    assert body["missing"] == ["advisory"]
    assert body["answer"].startswith("I could not put together a recommendation within 0.3 seconds")


def test_missing_is_empty_when_everything_answers(client, vector_store):
    use_resilient_orchestrator(
        vector_store,
        timeout_s=5,
        orchestrator=[
            calls(("save_requirements", requirements(MINNERIYA))),
            calls(("ask_weather_agent", {"task": "Rain"})),
            AIMessage(content="46 mm of rain is expected in the next 48 hours."),
        ],
        weather=[calls(("get_weather_context", {"field_id": MINNERIYA})), AIMessage(content="46 mm expected.")],
    )

    body = chat(client, "Will it rain on my Minneriya field?")

    assert body["missing"] == []
    assert body["answer"] == "46 mm of rain is expected in the next 48 hours."


def test_missing_lists_and_note_are_stable():
    findings = {
        "knowledge": {"summary": "ok", "data": {"found": True, "citations": ["a"]}},
        "farm_context": {"summary": "failed", "data": {}},
    }
    events = [("specialist_timeout", "weather: no answer within 8 s"), ("tool_error", "x")]
    assert missing_specialists(findings, events) == ["weather", "farm_context"]
    assert missing_note(["advisory"]) == (
        "Note: the final recommendation could not be checked just now, so this answer does not use that information."
    )


# ---------- The tool cache, through /chat ----------


def weather_turn(field_id: str) -> dict:
    """The scripted replies for one weather question on one field."""
    return {
        "orchestrator": [
            calls(("save_requirements", requirements(field_id, "rain this week"))),
            calls(("ask_weather_agent", {"task": "Rain"})),
            AIMessage(content="Here is the rain on your field."),
        ],
        "weather": [calls(("get_weather_context", {"field_id": field_id})), AIMessage(content="46 mm expected.")],
    }


def test_the_same_weather_question_twice_is_served_from_the_cache(client, vector_store):
    cache = ToolCache(ttl_s=300)
    first, second = weather_turn(MINNERIYA), weather_turn(MINNERIYA)
    use_resilient_orchestrator(
        vector_store,
        cache=cache,
        orchestrator=first["orchestrator"] + second["orchestrator"],
        weather=first["weather"] + second["weather"],
    )

    one = chat(client, "Will it rain on my Minneriya field?", user_id="farmer-001")
    two = chat(client, "Will it rain on my Minneriya field?", user_id="farmer-002")

    assert CALLS["get_weather_context"] == 1  # the second answer never reached FieldSat
    assert (cache.hits, cache.misses) == (1, 1)
    assert one["findings"]["weather"]["data"] == two["findings"]["weather"]["data"]


def test_a_different_field_is_not_served_from_the_cache(client, vector_store):
    cache = ToolCache(ttl_s=300)
    first, second = weather_turn(MINNERIYA), weather_turn(POOR)
    use_resilient_orchestrator(
        vector_store,
        cache=cache,
        orchestrator=first["orchestrator"] + second["orchestrator"],
        weather=first["weather"] + second["weather"],
    )

    chat(client, "Will it rain on my Minneriya field?")
    chat(client, "Will it rain on SL-PADDY-POOR?")

    assert CALLS["get_weather_context"] == 2
    assert cache.hits == 0


def test_a_failed_weather_call_is_not_cached(client, vector_store):
    cache = ToolCache(ttl_s=300)
    first, second = weather_turn("SL-PADDY-WEATHER-FAIL"), weather_turn("SL-PADDY-WEATHER-FAIL")
    use_resilient_orchestrator(
        vector_store,
        cache=cache,
        orchestrator=first["orchestrator"] + second["orchestrator"],
        weather=first["weather"] + second["weather"],
    )

    body = chat(client, "Will it rain on the weather-fail field?")
    chat(client, "Will it rain on the weather-fail field?")

    assert body["missing"] == ["weather"]
    assert CALLS["get_weather_context"] == 2  # the failure was retried, not remembered
    assert cache.hits == 0


# ---------- The tool cache, as a unit ----------


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def request(name="get_weather_context", **args):
    return SimpleNamespace(tool_call={"name": name, "args": args or {"field_id": MINNERIYA}, "id": f"call-{time.time_ns()}"})


def handler_returning(*messages):
    """A tool handler that returns these results in order and counts how often it ran."""
    replies = list(messages)

    async def handler(_request):
        handler.calls += 1
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    handler.calls = 0
    return handler


def ok(data: dict) -> ToolMessage:
    return ToolMessage(content=str(data), artifact={"structured_content": data}, tool_call_id="x", name="t")


def run(coro):
    return asyncio.run(coro)


def test_cache_entries_expire_after_the_ttl():
    clock = Clock()
    cache = ToolCache(ttl_s=60, clock=clock)
    handler = handler_returning(ok({"rain": 1}), ok({"rain": 2}))

    run(cache.awrap_tool_call(request(), handler))
    clock.now += 59
    hit = run(cache.awrap_tool_call(request(), handler))
    clock.now += 2  # 61 s after it was stored
    fresh = run(cache.awrap_tool_call(request(), handler))

    assert handler.calls == 2
    assert hit.artifact["structured_content"] == {"rain": 1}
    assert fresh.artifact["structured_content"] == {"rain": 2}


def test_cache_hit_gets_the_new_tool_call_id():
    cache = ToolCache(ttl_s=60)
    handler = handler_returning(ok({"rain": 1}))
    run(cache.awrap_tool_call(request(), handler))
    second = request()
    hit = run(cache.awrap_tool_call(second, handler))
    assert hit.tool_call_id == second.tool_call["id"]


def test_error_results_and_exceptions_are_never_cached():
    cache = ToolCache(ttl_s=60)
    error = ToolMessage(content="Error: provider down", tool_call_id="x", name="t", status="error")
    handler = handler_returning(error, ConnectionError("gone"), ok({"rain": 3}), ok({"rain": 4}))

    run(cache.awrap_tool_call(request(), handler))
    with pytest.raises(ConnectionError):
        run(cache.awrap_tool_call(request(), handler))
    run(cache.awrap_tool_call(request(), handler))
    run(cache.awrap_tool_call(request(), handler))  # the first success is now reused

    assert handler.calls == 3


def test_editing_a_returned_result_does_not_change_the_cache():
    """The tool-output fence rewrites the reply it is given; it must not rewrite the stored copy."""
    cache = ToolCache(ttl_s=60)
    handler = handler_returning(ok({"note": "fine"}))
    first = run(cache.awrap_tool_call(request(), handler))
    first.artifact["structured_content"]["note"] = "[removed]"
    second = run(cache.awrap_tool_call(request(), handler))
    second.artifact["structured_content"]["note"] = "edited again"
    third = run(cache.awrap_tool_call(request(), handler))
    assert third.artifact["structured_content"]["note"] == "fine"


def test_only_read_only_tools_are_cached_and_ttl_zero_turns_it_off():
    cache = ToolCache(ttl_s=60)
    handler = handler_returning(ok({"a": 1}), ok({"a": 2}))
    run(cache.awrap_tool_call(request("save_requirements"), handler))
    run(cache.awrap_tool_call(request("save_requirements"), handler))
    assert handler.calls == 2

    off = ToolCache(ttl_s=0)
    handler = handler_returning(ok({"a": 1}), ok({"a": 2}))
    run(off.awrap_tool_call(request(), handler))
    run(off.awrap_tool_call(request(), handler))
    assert handler.calls == 2


def test_cache_keys_include_every_argument_and_stay_bounded():
    cache = ToolCache(ttl_s=60, max_entries=2)
    handler = handler_returning(*(ok({"n": n}) for n in range(5)))
    run(cache.awrap_tool_call(request("get_satellite_analysis", field_id=MINNERIYA, comparison_days=14), handler))
    run(cache.awrap_tool_call(request("get_satellite_analysis", field_id=MINNERIYA, comparison_days=30), handler))
    run(cache.awrap_tool_call(request("get_satellite_analysis", field_id=POOR, comparison_days=14), handler))
    assert handler.calls == 3
    assert len(cache._entries) == 2  # the oldest entry was dropped
