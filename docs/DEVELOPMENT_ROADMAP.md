# Roadmap

**Done (v1.0):** everything in PRD.md.
**Next, in order:** (1) connect a real mailbox, run a live dry-run with the host's own address; (2) run `eval --llm` and tune the prompt; (3) Gmail/Microsoft Graph OAuth adapters; (4) host login + per-event ownership (users table) for multi-team use; (5) per-event policy switches for the 🟡 decisions in DECISIONS.md once the owner picks; (6) rate limiting on public endpoints; (7) SSE/websocket instead of polling in the UI; (8) Redis/queue backend behind `tick` if volume ever outgrows polling.
