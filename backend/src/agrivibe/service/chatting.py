from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage

from agrivibe.agents.orchestrator.memory import FarmerContext
from agrivibe.agents.orchestrator.tools import SPECIALIST_ERROR, SPECIALIST_TIMEOUT
from agrivibe.core.guardrails import redact_pii, start_recording
from agrivibe.core.tracing import Observability, run_config
from agrivibe.models.chat import ChatResponse
from agrivibe.service.answering import current_turn

# What each specialist provides, in the words the farmer reads when it is missing.
MISSING_LABELS = {
    "weather": "the rain and forecast for your field",
    "farm_context": "the satellite view of your field's health",
    "knowledge": "the cultivation guides and records",
    "advisory": "the final recommendation",
}


def missing_specialists(findings: dict, events: list[tuple[str, str]]) -> list[str]:
    """The specialists whose information did not arrive this turn, in a stable order.

    A finding with empty data means the specialist or its tool failed (or timed out). The Advisory Agent
    writes no finding, so its timeouts and errors are read from the turn's recorded events.

    Args:
        findings: The turn's findings, by specialist name.
        events: The turn's recorded events, as (name, detail) pairs.

    Returns:
        Names from weather, farm_context, knowledge, advisory. Empty when everything asked for arrived.
    """
    names = {name for name, finding in findings.items() if not finding["data"]}
    names |= {
        detail.split(":", 1)[0]
        for kind, detail in events
        if kind in {SPECIALIST_TIMEOUT, SPECIALIST_ERROR}
    }
    order = list(MISSING_LABELS)
    return sorted(names, key=lambda name: order.index(name) if name in order else len(order))


def missing_note(missing: list[str]) -> str:
    """One plain sentence naming what is not in the answer, so the farmer is never left guessing."""
    parts = [MISSING_LABELS.get(name, name) for name in missing]
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"Note: {listed} could not be checked just now, so this answer does not use that information."


def tools_called(messages: list[BaseMessage]) -> list[str]:
    """Lists the tools the orchestrator called, in order.

    Args:
        messages: The orchestrator's messages for one turn.

    Returns:
        The tool names. A specialist's own tool calls are not here: they stay inside
        the specialist's run.
    """
    return [call["name"] for message in messages if isinstance(message, AIMessage) for call in message.tool_calls]


class ChatService:
    """Runs the farmer's messages through the orchestrator."""

    def __init__(
        self,
        orchestrator,
        tracer: BaseCallbackHandler | None = None,
        observability: Observability | None = None,
        tags: list[str] | None = None,
    ):
        """Initializes the service.

        Args:
            orchestrator: The agent built by `build_orchestrator`.
            tracer: A callback handler to trace with, or None. Tests pass a recording one.
            observability: Langfuse, one trace per turn with a known id (Lesson 3). Takes precedence over `tracer`.
            tags: Tags for every trace, for example ["guardrails:on"].
        """
        self.orchestrator = orchestrator
        self.tracer = tracer
        self.observability = observability
        self.tags = tags or []

    async def chat(self, message: str, user_id: str, thread_id: str | None = None) -> ChatResponse:
        """Sends one message to the orchestrator and returns its reply.

        Args:
            message: What the farmer wrote.
            user_id: Who wrote it. Keys the farmer's long-term memory.
            thread_id: The conversation to continue. A new one is started when empty.

        Returns:
            The reply, the tools the orchestrator called for it, and the saved requirements
            and findings.
        """
        thread_id = thread_id or str(uuid4())
        trace_id, tracer = None, self.tracer
        if self.observability is not None:
            trace_id, tracer = self.observability.new_trace()
        events = start_recording()  # guardrails and tool errors append here during the run
        result = await self.orchestrator.ainvoke(
            # The empty findings clear the last question's evidence (see merge_findings).
            {"messages": [{"role": "user", "content": message}], "findings": {}},
            run_config("chat", thread_id, tracer, user_id, self.tags),
            context=FarmerContext(user_id=user_id),
        )
        if self.observability is not None and trace_id is not None:
            self.observability.record_events(trace_id, events)
        findings = result.get("findings") or {}
        missing = missing_specialists(findings, events)
        answer = result["messages"][-1].text
        if missing:
            # The orchestrator's prompt already asks it to say what is missing. This makes it certain.
            answer = f"{answer}\n\n{missing_note(missing)}"
        # Extension (safety net): a last sweep, so no phone or NIC number leaves in the response, whether
        # the farmer typed it (echoed in `message`) or a farm record put it in an answer or a finding.
        return ChatResponse(
            message=redact_pii(message),
            user_id=user_id,
            thread_id=thread_id,
            answer=redact_pii(answer),
            tools_called=tools_called(current_turn(result["messages"])),
            requirements=redact_pii(result.get("requirements")),
            findings=redact_pii(findings),
            trace_id=trace_id,
            guardrails=sorted({name for name, _ in events}),
            missing=missing,
        )
