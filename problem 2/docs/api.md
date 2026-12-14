# HardwareGPT API & CLI Reference

## 1. Local FastAPI Service

Start the local server:
```bash
uv run uvicorn app.interfaces.api:create_app --factory --host 127.0.0.1 --port 8000
```

### `GET /health`
Returns service readiness and active privacy/provider configuration.
```json
{
  "status": "ok",
  "provider": "mock",
  "privacy_mode": "strict"
}
```

### `POST /chat`
Submits a natural-language hardware question (or follow-up) within a `session_id`.

**Request:**
```json
{
  "question": "Can I upgrade my RAM?",
  "session_id": "laptop-session-1",
  "refresh": false
}
```

**Response (`AnswerPayload`):**
- `answer_text`: Grounded plain-language answer.
- `domains_used`: List of `HardwareDomain` values (`cpu`, `memory`, `storage`, `gpu`, `motherboard`, `system`).
- `confirmed_facts`: Verified field summaries with sources.
- `unknown_items`: Unavailable or permission-blocked items.
- `permission_warnings`: Actionable permission notices (e.g., `dmidecode`).
- `evidence`: Full `EvidenceRecord` list (`field_name`, `source`, `collected_at`, `availability`, `permission`, `confidence`, `notes`).
- `tool_executions`: Audit list of invoked tools (`tool_name`, `domains`, `cached`, `succeeded`, `duration_ms`, `error`).

### `GET /inspect/{domain}?refresh=false`
Directly runs an allow-listed domain inspector (`cpu`, `memory`, `storage`, `gpu`, `motherboard`, `system`) and returns a `HardwareSnapshot`.

### `POST /sessions/{session_id}/clear`
Clears conversation history and cached hardware snapshots for `session_id`.

---

## 2. CLI Reference (`python -m app.main`)

| Flag / Command | Description |
| :--- | :--- |
| `--ask "<question>"` | Answer a single question and exit. |
| `--provider {gemini,ollama,mock}` | Override configured LLM provider. |
| `--evidence` | Print structured Rich inspection evidence table alongside answer. |
| `--json` | Emit serialized `AnswerPayload` JSON in `--ask` mode. |
| `/evidence` (REPL) | Toggle evidence table output on/off. |
| `/refresh` (REPL) | Invalidate cached hardware snapshot for the current CLI session. |
| `/clear` (REPL) | Reset CLI conversation history and snapshot cache. |
| `/privacy` (REPL) | Display active LLM provider and privacy redaction status. |
| `/help`, `/exit` (REPL) | Show REPL help or exit cleanly. |
