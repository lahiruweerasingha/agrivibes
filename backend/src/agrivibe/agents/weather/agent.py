from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel

from agrivibe.agents.fieldsat import FieldContext, FieldSatReport
from agrivibe.agents.weather.prompts import SYSTEM_PROMPT
from agrivibe.core.mcp import FieldSat, pick_tools
from agrivibe.core.tool_cache import ToolCache


def build_weather_agent(model: BaseChatModel, fieldsat: FieldSat, guardrails=(), cache: ToolCache | None = None):
    """Builds the Weather Agent: recent and forecast rain for one field, from FieldSat.

    Args:
        model: The chat model that reads the weather and writes the summary.
        fieldsat: The FieldSat server's tools and instructions. This agent keeps get_weather_context,
            and its prompt ends with the server's instructions.
        guardrails: Middleware around the FieldSat calls (Lesson 3), such as the tool-output fence.
        cache: The shared cache for read-only FieldSat results. It sits inside FieldSatReport, so it is keyed
            on the field the context pins, not on whatever field_id the model wrote.

    Returns:
        A compiled agent graph. Run it with `ainvoke` and `context=FieldContext(field_id)`;
        MCP tools are async, so `invoke` cannot call them. The result holds a `FieldReport`
        under `structured_response`.
    """
    return create_agent(
        model,
        tools=pick_tools(fieldsat.tools, "get_weather_context"),
        system_prompt=fieldsat.prompt(SYSTEM_PROMPT),
        # Outermost first: guardrails wrap the FieldSat calls, and the cache is innermost, next to the call.
        middleware=[*guardrails, FieldSatReport(), *([cache] if cache else [])],
        context_schema=FieldContext,
        name="weather_agent",
    )
