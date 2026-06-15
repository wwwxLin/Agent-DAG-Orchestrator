# Security Policy

## Supported Versions

`agent-dag-orchestrator` is currently in alpha. Security fixes target the latest
published version and the `main` branch.

## Reporting a Vulnerability

Please report vulnerabilities through GitHub Security Advisories when available.
If the repository has not enabled private advisories yet, open a minimal issue
that avoids public exploit details and ask for a private contact channel.

## Security Notes

- Do not commit real API keys or `.env` files.
- The demo stores run state in memory and is not intended as an authenticated production service.
- Auto-created Agents are data-only blueprints. The project intentionally does not execute model-generated code.
- OpenAI-compatible API keys entered in the demo UI are used only for the current run and are not stored in `RunStore` or emitted through SSE events.
- Review deployment settings before exposing the demo server outside localhost.
