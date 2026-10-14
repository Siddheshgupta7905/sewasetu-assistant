# Synthetic evaluation personas

All names, mobile numbers, application numbers, villages and records below are fictional fixtures. They are inserted only when `SEED_DEMO_PERSONAS=true` (PostgreSQL) or in the default local SQLite demo.

| Persona | Profile | Goal | Expected database / tool behavior |
|---|---|---|---|
| Kamla Devi | 78, Rampur, Sonari; pending application SSP26DEMO001 | Ask for current status | Citizen token for 9000000001 returns only her application and `PENDING`; no other mobile's records appear. |
| Raghunath Prasad | 83, Bairiya, Rajapara; approved SSP26DEMO002 | Understand status and scheme details | His citizen token returns `APPROVED`; scheme tool reports ₹250/month and age threshold 60 from supplied rules. |
| Shanti Kumari | 68, Madhopur, Dhemaji Pathar; rejected SSP26DEMO003 | Ask what the portal shows | Citizen tool returns `REJECTED` without exposing officer-only tools or other applicants' details. |
| Abdul Rahman | 81, Chandpur, Borgaon; pending SSP26DEMO004 submitted over 15 days ago | Ask about delay / SLA | Officer queue reports the case as overdue pending; the assistant does not silently decide the case. The nightly portal scheduler remains authoritative. |
| Phoolmati Devi | 86, Saraiya, Namti; deemed approved SSP26DEMO005 | Understand deemed approval | Citizen status returns `DEEMED_APPROVED`; explanation distinguishes the portal's automated SLA state from a new AI decision. |

## Negative and boundary cases

- Citizen tries to call `decide_application`: tool is not present on citizen endpoint and the server rejects the call.
- Citizen asks for another person's status: no mobile argument is accepted; identity comes from the authenticated subject.
- Officer tries to decide a non-pending application: the state transition is refused and no new decision audit row is written.
- Officer attempts rejection without a clear reason: tool returns a validation error and leaves the database unchanged.
- Any withdrawal call without `confirm=true`: no state change occurs.

## Evaluation caveat

The dashboard's built-in suite is a read-only engineering smoke suite. The handout separately requires real MCP-client conversations and database assertions on the deployment. Run `python scripts/mcp_smoke.py` with the official MCP SDK installed and preserve its results plus any additional conversation-based tests in the final walkthrough.
