# Contributing

Thanks for considering a contribution to `agent-dag-orchestrator`.

## Development Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Run Checks

```bash
pytest
python -m compileall src demo_app tests
```

## Pull Request Guidelines

- Keep changes focused and small when possible.
- Add or update tests for planner, scheduler, store, retry, API, or ReAct behavior when the change touches those areas.
- Do not commit `.env`, API keys, local caches, build artifacts, or virtual environments.
- Keep the core package reusable; demo-only behavior should stay under `demo_app/`.
- Prefer data-only Agent blueprints over model-generated executable code.

## Design Principles

- Dynamic organization: agents may be manually authored or model-generated from safe JSON blueprints.
- Dynamic flow: planners generate DAGs instead of hard-coded chains.
- Observable execution: important planning, scheduling, execution, retry, and stall states should emit events.
- Human-in-the-loop control: editing and retry are part of the expected workflow.
