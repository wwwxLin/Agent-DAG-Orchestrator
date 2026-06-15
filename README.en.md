# agent-dag-orchestrator

A lightweight Python framework for dynamic DAG-based multi-agent orchestration.

The idea is simple: a user gives a task, the system decides which Agents are needed, builds the dependency relationships between them, and then executes the resulting DAG concurrently. The demo app streams the whole process through FastAPI + SSE, so you can see the DAG, event stream, execution plan, and each Agent's output.

The current version is mainly for learning, demos, and prototype validation. It is not trying to be a production task queue or a heavy workflow platform.

Chinese version: [README.md](README.md)

## 1. Project Introduction

Many multi-agent demos hard-code the execution order:

```python
# Fixed serial flow: research -> analysis -> writing
research = researcher.run(task)
analysis = analyst.run(research)
draft = writer.run(analysis)
```

This project uses a different approach. After a task comes in, the system first gets an execution graph:

```text
User task -> Agent pool / generated Agents -> Planner -> DAG -> Scheduler -> output
```

The scheduler only cares about one thing: which nodes have all their dependencies satisfied. Ready nodes are submitted immediately. Nodes that still depend on upstream work wait. Nodes without dependencies can run at the same time.

## 2. Advantages

- **The flow is not hard-coded**: the same Agent pool can produce a different DAG for a different task.
- **Agents can be written by hand or generated automatically**: generated Agents are editable drafts. You can change their role, name, and ID before running.
- **Reference material can be added**: background notes, domain rules, data definitions, and writing constraints can be passed to the Planner, child Agents, and Retry.
- **Each child Agent can have private material**: every Agent card supports PDF, DOCX, MD, and TXT uploads. Parsed text is only passed to that Agent, and the public run snapshot only exposes material counts.
- **Concurrency is built in**: dependency-free nodes run in parallel instead of being forced into a serial chain.
- **The process is observable**: DAG, Plan JSON, SSE events, node states, and Agent outputs are all visible in the demo UI.
- **Retry is supported**: edit one Agent's output and rerun only that Agent.
- **LLM Agents can use ReAct**: each LLM-backed Agent can run Thought / Action / Observation / Answer rounds. The default max round count is 5.
- **Memory is compressed between ReAct rounds**: each round extracts a shorter working memory before passing context into the next round.
- **No API key is required for the demo**: Mock mode runs the full flow locally.
- **The project stays small**: the default store is in-memory, and the frontend uses plain HTML/CSS/JS instead of React or Vite.

## 3. The Problem With Fixed Flows

Fixed serial execution is fine for simple tasks. Once tasks become more varied, the friction shows up quickly:

| Problem | What happens |
| --- | --- |
| Work that could run in parallel is forced to wait | For example, analyzing three competitors should not always be one-by-one. |
| Dependencies become too rigid | A report may depend on analysis, but chart planning, risk listing, and material cleanup do not always depend on each other. |
| Extension cost keeps growing | Every new task type tends to create another branch of scheduling logic. |

Instead of writing the process into code order, this project lets the Planner produce a JSON execution plan:

```json
[
  {"agent_id": "researcher", "subtask": "Research the short-video market landscape", "depends_on": []},
  {"agent_id": "analyst", "subtask": "Analyze market data and competitive relationships", "depends_on": ["researcher"]},
  {"agent_id": "designer", "subtask": "Plan the report structure and chart suggestions", "depends_on": []},
  {"agent_id": "writer", "subtask": "Combine upstream results into the final report", "depends_on": ["analyst", "designer"]}
]
```

With the same Agent list, a different task can produce a different graph. That is what "dynamic" means in this project.

## 4. Core Capabilities

### 4.1 Manual Agents

You can edit Agents directly in the demo UI:

- `id`
- `name`
- `role`
- `icon`

You can also register an Agent with a normal Python function:

```python
from agent_dag_orchestrator import register_agent

@register_agent("writer", "Writer", "Write final reports", icon="W")
def writer(ctx):
    return "Final answer based on: " + ctx.subtask
```

### 4.2 Auto-created Agents

When `Auto-create Agents` is enabled, the system first generates a temporary Agent blueprint list for the task. These blueprints are JSON data, not executable code.

Generated Agents do not run immediately. The demo UI puts them into the Agent pool first. You can edit `id`, `name`, `role`, and `icon`, delete Agents, add new Agents, and then start the run.

```python
from agent_dag_orchestrator import MockAgentDesignerProvider, design_agents

blueprints = design_agents(
    "Analyze the short-video market landscape and produce a report",
    MockAgentDesignerProvider(),
    reference_materials=["Internal note: focus on content supply, user growth, and monetization paths."],
)
```

### 4.3 Reference Materials

The `Materials` field in the demo UI becomes part of the run context. It is not only sent to the final writer. The Planner, auto Agent designer, every child Agent, and single-Agent Retry can all read it.

Each Agent card also has `Private Materials`. Anything pasted or uploaded there is only passed to that specific Agent. It is not automatically exposed to the other Agents, and the public run snapshot only returns counts instead of raw material text.

Good material to add includes:

- industry background
- product notes
- internal data definitions
- terminology
- brand voice and writing constraints
- Agent-specific PDF, DOCX, Markdown, or TXT files

### 4.4 Dynamic DAG Scheduling

The scheduler uses an online Kahn-style topological scheduling loop:

- Nodes with in-degree 0 enter the ready queue first.
- When a node finishes, downstream dependency counts are reduced.
- Nodes whose dependencies are cleared are submitted to the thread pool immediately.
- Cycles or blocked graphs emit `run_stalled` instead of deadlocking.

### 4.5 ReAct Agents

LLM-backed Agents can run ReAct internally:

```text
Thought -> Action -> Observation -> Answer
```

After each round, the Agent extracts a short memory and passes that memory into the next round. The default maximum is 5 rounds, and the demo UI can change it.

### 4.6 State And Events

`RunStore` is an in-memory implementation protected by a lock, so concurrent node writes are handled consistently.

Common event types:

- `run_created`
- `agents_designed`
- `plan_created`
- `node_queued`
- `node_entered`
- `node_exited`
- `node_error`
- `run_done`
- `run_stalled`
- `retry_started`
- `retry_done`

## 5. Demo Console

The frontend is plain HTML/CSS/JS. There is no React or Vite build chain.

The page includes:

1. task input
2. global reference material
3. Agent mode: manual Agents / auto-created Agents
4. editable auto-created Agent drafts
5. per-Agent private material upload: PDF / DOCX / MD / TXT
6. Planner mode: Mock / OpenAI compatible / DashScope
7. ReAct max round setting
8. DAG canvas
9. SSE event stream
10. Plan JSON
11. Agent outputs and Retry

## 6. Project Layout

```text
agent-dag-orchestrator/
├── src/agent_dag_orchestrator/
│   ├── models.py          # AgentConfig, AgentContext, PlanItem, TraceEvent
│   ├── agent_designer.py  # Auto-created Agent blueprints
│   ├── planner.py         # Mock/OpenAI-compatible Planner
│   ├── graph.py           # GraphSpec, RunGraph, DAG validation
│   ├── scheduler.py       # DAG scheduler
│   ├── store.py           # Thread-safe RunStore
│   ├── retry.py           # Single-Agent Retry
│   ├── context.py         # Context assembly
│   ├── references.py      # Global and per-Agent material cleanup
│   ├── artifacts.py       # Text/JSON/file/metric outputs
│   ├── skills.py          # SkillSpec and skill selection
│   └── policy.py          # Execution constraints
├── demo_app/
│   ├── app.py             # FastAPI API and SSE
│   ├── agents.py          # Demo Agents and LLM/ReAct runner
│   ├── materials.py       # PDF/DOCX/MD/TXT material parsing
│   └── static/            # Plain frontend
├── tests/                 # Unit and API tests
├── README.md
├── README.en.md
├── CONTRIBUTING.md
├── SECURITY.md
└── CHANGELOG.md
```

## 7. Quick Start

### 7.1 Install

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

PDF parsing uses `pypdf`, which is included in `.[demo]` and `.[dev]`. DOCX, MD, and TXT parsing do not require extra system tools.

### 7.2 Start The Demo Console

```bash
uvicorn demo_app.app:app --reload
```

Open:

```text
http://127.0.0.1:8000
```

### 7.3 Install Only The Core Library

```bash
pip install -e .
```

## 8. Model Settings

Mock mode is the default and does not require an API key.

For an OpenAI-compatible API:

```bash
cp .env.example .env
```

Edit `.env`:

```text
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
```

The demo UI also lets you fill in:

- `API Key`
- `Base URL`
- `Model`

These values are only used for the current run. They are not written into `RunStore` and are not sent through SSE events.

### DashScope

Choose `Alibaba DashScope` in the frontend to use the default compatible settings:

```text
Base URL: https://dashscope.aliyuncs.com/compatible-mode/v1
Model: qwen-plus
```

Use the SDK-level base URL. The system automatically calls `/chat/completions`.

## 9. Tests

```bash
pytest
python -m compileall src demo_app tests
```

Current tests cover:

- Planner JSON parsing and fallback
- Auto-created Agent blueprints
- DAG validation and scheduling
- RunStore concurrent state
- Retry
- global and per-Agent reference material passing
- PDF / DOCX / MD / TXT material parsing
- Skills
- ReAct memory extraction
- FastAPI API and SSE

## 10. Good Fits And Bad Fits

Good fits:

- learning multi-agent DAG scheduling
- courses, articles, and demos
- validating task decomposition and concurrent execution
- quickly building an observable multi-agent prototype

Not a good fit yet:

- production task queues
- long-running workflow platforms
- distributed Agent systems
- full SaaS products with permissions, billing, and cost governance

## License

MIT
