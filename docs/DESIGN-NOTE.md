# Seva Setu — one-page design note

## Three decisions that mattered most

1. **Two separately exposed MCP tool surfaces.** `/mcp/citizen` and `/mcp/officer` use independent tool registries and role/audience checks. Citizen tools derive identity from the verified token subject; they never accept a caller-supplied mobile number or arbitrary application ID for personal status lookup. This reduces accidental disclosure and prevents prompt text from becoming an authorization mechanism.
2. **The existing portal remains authoritative.** The agent service reads and updates the existing `applications` and `audit_log` tables. Scheme rules are summarized from the supplied portal configuration/README; consequential state changes use guarded database transitions (`WHERE status='PENDING'`) and create audit entries. The agent does not make independent pension eligibility decisions.
3. **Evaluation includes database evidence.** `/eval-dashboard` runs read-only assertions over status values, active-application uniqueness, audit referential integrity, synthetic personas, and tool-surface separation. It explicitly distinguishes these engineering checks from full end-to-end LLM evaluation so the pass rate cannot be misrepresented.

## What I would do differently with more time

I would add a dedicated integration-test database and execute full conversation-based evaluations with the official MCP client against an isolated copy of the seeded portal. That suite would cover consent/token lifecycle, citizen ownership boundaries, concurrent withdrawal/decision races, duplicate submission, SLA boundary times, notification delivery delays, and failure recovery. I would also add a model-backed tool-selection layer with strict structured outputs and a human-reviewed deployment gate, while keeping authorization and business rules deterministic in the server.

## Safety and scope

The local demo uses synthetic identities and `DEMO_MODE=true`; demo bearer tokens are not real authentication and must never be enabled on a public deployment. In production, the service validates portal-issued RS256 JWTs against the portal JWKS, issuer, audience, role, scope and subject. Officer decisions require an explicit confirmation argument; rejection requires a reason. Real deployments must use HTTPS, strong environment-managed secrets, least-privilege database credentials, and a dedicated evaluation dataset.
