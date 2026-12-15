# Architecture: AgriVibe with the two extensions

Green boxes are new (case 2: slow and broken tools). Orange boxes are new (case 3: safety net). Everything else is
the baseline. GitHub renders the diagrams below. To export a PNG for slides, paste them into https://mermaid.live.

## Deployment view

```mermaid
flowchart LR
    farmer([Farmer's browser])
    subgraph ec2["EC2 t3.medium · security group: 7860 public, 22 from one IP"]
        subgraph net["Compose network (no host ports except the frontend)"]
            fe["frontend<br/>Gradio :7860"]
            be["backend<br/>FastAPI :8000<br/>one uvicorn worker, no reload"]
            fs["fieldsat<br/>FastMCP :8001"]
        end
        env[(".env<br/>keys, chmod 600")]
    end
    farmer -- "HTTP :7860" --> fe
    fe -- "POST /chat, 180 s timeout" --> be
    be -- "MCP over HTTP" --> fs
    env -. env_file .-> be
    env -. env_file .-> fs
    be --> openai["OpenAI<br/>gpt-5.6-luna · embeddings · moderation"]
    be --> pc["Pinecone<br/>fieldoracle index + reranker"]
    be --> lf["Langfuse<br/>traces, masked; scores"]
    fs --> cop["Copernicus<br/>Sentinel-2 NDVI"]
    fs --> om["Open-Meteo<br/>rain"]
```

The private demo stack (`compose.demo.yaml`) runs `frontend-demo` on `127.0.0.1:7861`, `backend-demo` and
`fieldsat-demo`, the last in demo mode. The demo backend has its own Pinecone index and its own Langfuse
environment. It is reached only through an SSH tunnel.

## One chat turn

```mermaid
flowchart TB
    msg["POST /chat<br/>message, user_id, thread_id"] --> inj

    subgraph orch["Orchestrator agent (create_agent) · middleware in order"]
        inj["PromptInjectionCheck<br/>override / prompt-reveal → polite refusal, END"]:::safety
        mod["InputModeration<br/>harmful content → refusal"]
        pii["PII redaction<br/>phone + NIC (input and output)"]:::safety
        lim["Model / tool call limits"]
        mem["remember_the_farm<br/>long-term store: the farmer's field"]
        model{{"orchestrator model<br/>routes with tools"}}
        inj --> mod --> pii --> lim --> mem --> model
    end

    model -- save_requirements --> req[("state.requirements")]
    model -- list_fields --> cache

    subgraph tools["Specialist tools · each under run_limited(): SPECIALIST_TIMEOUT_S"]
        w["ask_weather_agent"]
        f["ask_farm_context_agent"]
        k["ask_knowledge_agent"]
        a["ask_advisory_agent"]
    end
    model --> w & f & k & a
    timeout["timeout / error → finding with empty data<br/>+ specialist_timeout / specialist_error event"]:::resil
    tools -.-> timeout

    subgraph wa["Weather / Farm Context agents"]
        fence1["ToolOutputFence<br/>FieldSat output = data"]
        report["FieldSatReport<br/>pins field_id"]
        cache["ToolCache<br/>read-only tools, TTL, never caches errors"]:::resil
        fence1 --> report --> cache
    end
    w --> fence1
    f --> fence1
    cache --> fieldsat[("FieldSat MCP")]

    subgraph ko["FieldOracle agent"]
        search["search_knowledge<br/>Pinecone + rerank"]
        dfence["Document fence<br/>planted lines removed, logged,<br/>document_injection event"]:::safety
        search --> dfence
    end
    k --> search

    subgraph adv["Advisory agent"]
        dose["DoseRangeCheck<br/>dose > 150 kg/ha withheld"]
    end
    a --> dose

    w & f & k --> findings[("state.findings")]
    findings --> a

    model --> out["answer"]
    out --> miss["missing list + note in the answer"]:::resil
    miss --> sweep["redact_pii over the response"]:::safety
    sweep --> resp["ChatResponse<br/>answer, missing, findings, guardrails, trace_id"]

    logs["logs: PIILogFilter on every handler"]:::safety
    trace["Langfuse: mask = redact_pii;<br/>guardrail events become scores"]:::safety

    classDef resil fill:#d9f2d9,stroke:#2e7d32,color:#1b3d1b
    classDef safety fill:#ffe5cc,stroke:#e65100,color:#4d2600
```

## Where state lives

| State | Scope | Store |
|---|---|---|
| Conversation messages, `requirements`, `findings` | One thread | `InMemorySaver` checkpointer, in the backend process |
| The farmer's saved field | One `user_id`, across threads | `InMemoryStore`, in the backend process |
| Tool cache (case 2) | All requests, all threads | `ToolCache`, in the backend process, `TOOL_CACHE_TTL_S` |
| Guardrail events of a turn | One request | `ContextVar`, sent to Langfuse as scores |
| Documents | Global | Pinecone index `fieldoracle` (demo: `fieldoracle-demo`) |

All in-process state is lost on restart, which is why the backend runs one worker.
