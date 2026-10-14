# Seva Setu — agent-ready welfare service

This repository adds an agentic integration layer to the supplied Sewa Setu Old Age Pension Portal. The original Flask portal remains the system of record.

## Architecture

- Existing portal: Flask at `http://localhost:8000`, PostgreSQL schema and seed data, OAuth 2.1, audit trail, and nightly deemed-approval scheduler.
- Agent service: FastAPI at `http://localhost:8080`.
- Citizen MCP endpoint: `http://localhost:8080/mcp/citizen`.
- Officer MCP endpoint: `http://localhost:8080/mcp/officer`.
- Assistant UI: `http://localhost:8080/assistant`.
- Evaluation dashboard: `http://localhost:8080/eval-dashboard`.
- Health check: `http://localhost:8080/health`.

The two MCP endpoints use separate tool registries. In production, requests require a portal-issued RS256 access token whose issuer, audience, signature, expiry, role, scope and subject are validated. Citizen status tools derive the mobile number from the token subject and never accept an arbitrary target mobile. Officer decisions are guarded by current `PENDING` status and create audit events. Withdrawal and decision tools require explicit confirmation.

## Local demo (synthetic data)

Requirements: Docker Compose v2 and a few minutes for PostgreSQL to import the supplied seed snapshot.

```bash
cp .env.demo.example .env
# This file enables local synthetic identities. Never use it on a public deployment.
docker compose up --build
```

- Portal: http://localhost:8000
- Agent assistant: http://localhost:8080/assistant
- Evaluation dashboard: http://localhost:8080/eval-dashboard
- Citizen MCP: http://localhost:8080/mcp/citizen
- Officer MCP: http://localhost:8080/mcp/officer

Demo bearer tokens (local synthetic demo only):

- Citizen `9000000001`: `demo-citizen:9000000001`
- Officer: `demo-officer`

These are intentionally not real authentication. Do not enable `DEMO_MODE` on a public deployment. For an evaluation deployment, start from `.env.example`, set strong credentials and secrets, serve HTTPS, set `DEMO_MODE=false`, and set `SEED_DEMO_PERSONAS=true` to add only the five clearly marked synthetic evaluation fixtures to the portal database. This does not enable demo authentication. After the evaluation window, remove those fixture rows and set `SEED_DEMO_PERSONAS=false`. Use portal-issued OAuth access tokens. Set `PUBLIC_BASE_URL`, `CITIZEN_MCP_AUDIENCE`, and `OFFICER_MCP_AUDIENCE` to the exact public URLs expected in token `iss` and `aud` claims. `PORTAL_JWKS_URL` may point to the portal's internal network address while `PORTAL_BASE_URL` remains the externally advertised issuer.

## MCP tools

### Citizen endpoint

- `get_scheme_info`
- `get_my_application`
- `get_my_application_history`
- `withdraw_my_pending_application` (`confirm=true` required)

### Officer endpoint

- `get_queue_summary`
- `list_pending_applications` (limit capped at 50, optional block filter)
- `get_application_details`
- `decide_application` (explicit confirmation required; rejection requires a reason)

A citizen token cannot enumerate or call officer tools. The service does not expose officer tools through the citizen endpoint.

## Evaluation

Open `/eval-dashboard` and choose **Run evaluation**. It performs read-only checks for synthetic fixture visibility, valid status values, active-application uniqueness, audit references and role tool separation. The dashboard deliberately labels this as an engineering smoke suite, not a completed LLM-conversation evaluation.

Run unit tests:

```bash
python -m pip install -r agent/requirements.txt pytest
pytest -q
```

Run the official MCP Python client integration/evaluation after the service is up and `mcp` is installed. It checks both endpoint tool registries, calls citizen/officer tools, attempts only a rejected/no-op action, and compares returned state with the database. The JSON report is saved to `reports/mcp_eval_latest.json`:

```bash
# In the running Docker deployment; writes reports/mcp_eval_latest.json to the
# evaluation-report volume, exposed at /api/eval/external-report.
docker compose exec agent python /srv/sevasetu-agent/evaluate_mcp.py

# Lightweight protocol smoke alternative from a machine with the MCP SDK installed:
python scripts/mcp_smoke.py
```

For a production deployment, pass fresh portal-issued access tokens when running the evaluation, for example with `docker compose exec -e SEVASETU_CITIZEN_TOKEN=... -e SEVASETU_OFFICER_TOKEN=... agent python /srv/sevasetu-agent/evaluate_mcp.py`. Tokens are short-lived; do not commit them or place them in the dashboard. Local demo tokens are accepted only while `DEMO_MODE=true`.

The script checks both endpoints, confirms tool separation, and calls one citizen read tool and one officer read tool. Use portal-issued OAuth tokens in `SEVASETU_CITIZEN_TOKEN` and `SEVASETU_OFFICER_TOKEN` for non-demo deployment tests.

## Important submission tasks still requiring your accounts/infrastructure

1. Deploy on your VM with HTTPS and keep it online for the evaluation window.
2. Verify OAuth login/consent and MCP calls against the public deployment with actual portal-issued tokens.
3. Run the official MCP SDK smoke test against the deployed endpoints and preserve results.
4. Extend the scenario suite with end-to-end conversation traces and database assertions using an isolated evaluation database.
5. Create the private GitHub repository `sewasetu-assistant`, commit the complete history, invite `harshnisar`, and produce the required ZIP including `.git`.
6. Record a <=3-minute Loom with face and screen; submit portal URL, MCP endpoint URLs, officer login, dashboard URL and this design note.

Do not claim deployment, a real model-backed agent, or full conversation-evaluation pass rate until those have actually been completed and verified.
