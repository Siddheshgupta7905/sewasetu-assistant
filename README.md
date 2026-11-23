# Seva Setu — AI-Assisted Old Age Pension Service Platform

**A digital public-service platform for pension application management, citizen assistance, and departmental operations.**

Seva Setu brings citizen-facing pension services and departmental workflows into one platform. It combines an old-age pension portal with isolated Citizen and Officer Model Context Protocol (MCP) services, enabling AI assistants and authorized applications to interact with public-service workflows through controlled interfaces.

---

## Project Overview

Public welfare schemes often involve multiple steps: submitting applications, verifying eligibility, tracking progress, and processing decisions. Seva Setu aims to make these workflows more accessible to citizens while providing departmental officials with structured tools to manage applications.

The platform includes:

- A citizen portal for pension applications and application tracking.
- An administrative dashboard for departmental officers.
- Separate Citizen and Officer MCP services.
- OAuth 2.1 authorization for delegated access.
- Automated application processing and deemed-approval handling.
- Evaluation reports and supporting tests.

## Key Features

### 1. Citizen Services

Citizens can:

- Register and authenticate using their mobile number and OTP.
- Submit old-age pension applications.
- Provide personal, residential, and bank details.
- Upload age-proof documentation.
- Review and submit application declarations.
- Receive an application reference number.
- Track application status.
- Withdraw eligible pending applications.

### 2. Departmental Administration

Authorized departmental users can:

- Access the administrative dashboard.
- View, search, and filter applications.
- Review submitted application details.
- Approve or reject pending applications.
- Inspect application audit trails.
- Manage authorized application access.

### 3. AI and MCP Integration

Seva Setu provides separate MCP services for citizens and departmental officers.

This separation is designed to ensure that an AI assistant receives only the tools and operations appropriate to its authorized role.

| MCP Service | Intended Access |
|---|---|
| Citizen MCP | Citizen-facing application assistance and permitted citizen operations |
| Officer MCP | Authorized departmental workflows and officer operations |

Third-party MCP-compatible applications can interact with these services using the appropriate authorization and access controls.

### 4. OAuth 2.1 Authorization

Seva Setu includes an OAuth 2.1 authorization server that allows external applications to request permission to act on behalf of a citizen or departmental officer.

Supported authorization scopes:

- `citizen`
- `officer`

The authorization flow uses authorization codes with PKCE (S256). Access tokens are RS256-signed JWTs, and resource indicators are used to establish the token audience.

The platform also supports:

- Authorization server discovery.
- Dynamic client registration.
- Token refresh and rotation.
- Token revocation.
- JSON Web Key Set (JWKS) publication.
- Session expiration and connected-application management.

Citizens authenticate using mobile OTP, while officers use departmental credentials. The third-party application does not directly handle their login credentials.

### 5. Automated Application Processing

The platform includes a scheduled deemed-approval process for eligible applications that remain pending beyond the 15-day statutory service-level period.

The scheduled job is implemented in:

`app/scripts/deemed_approval.py` or the configured `scripts/deemed_approval.py` location, depending on the deployment layout.

The scheduler runs the configured process to identify and update eligible applications.

### 6. Evaluation and Testing

The repository includes dedicated evaluation and testing resources:

- `tests/` — automated tests.
- `reports/` — evaluation outputs.
- `agent/` — MCP service implementation and evaluation components.
- `docs/` — supporting technical documentation.

These resources support verification of service isolation, authorization boundaries, application operations, and platform behaviour.

---

## Architecture

```text
                    Citizen / Department Officer
                                |
                                v
                     Sewa Setu Web Portal
                         Flask Application
                                |
                  +-------------+-------------+
                  |                           |
                  v                           v
           Citizen Services            Admin Services
                  |                           |
                  +-------------+-------------+
                                |
                                v
                         PostgreSQL
                                |
                  +-------------+-------------+
                  |                           |
                  v                           v
             Citizen MCP                 Officer MCP
                  |                           |
                  +-------------+-------------+
                                |
                                v
                    Authorized AI Applications
```

The Citizen and Officer MCP services are maintained separately to enforce role-specific access boundaries.

---

## Technology Stack

| Component | Technology |
|---|---|
| Backend portal | Python, Flask |
| Database | PostgreSQL |
| Containerization | Docker, Docker Compose |
| AI integration | Model Context Protocol (MCP) |
| Authorization | OAuth 2.1, PKCE, JWT, JWKS |
| Messaging | Simulated SMS gateway |
| Testing and evaluation | Python-based tests and evaluation scripts |

---

## Repository Structure

```text
sewasetu-assistant/
│
├── agent/                 # Citizen and Officer MCP services
├── app/                   # Flask portal and application logic
├── docs/                  # Technical documentation
├── reports/               # Evaluation reports
├── scripts/               # Supporting scripts and utilities
├── seed/                  # Database seed data
├── smsgw/                 # Simulated SMS gateway
├── tests/                 # Automated tests
│
├── .env.example           # Environment configuration template
├── .env.demo.example      # Demo environment configuration
├── BRIEF.md               # Project brief
├── README.md              # Main project documentation
├── README-SUBMISSION.md   # Fellowship submission documentation
└── docker-compose.yml     # Service orchestration
```

---

## Getting Started

### Prerequisites

- Docker Desktop or Docker Engine
- Docker Compose
- Git

### 1. Clone the repository

```bash
git clone https://github.com/Siddheshgupta7905/sewasetu-assistant.git
cd sewasetu-assistant
```

### 2. Configure environment variables

Copy the example configuration:

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**Linux / macOS**

```bash
cp .env.example .env
```

Update `.env` with appropriate credentials, database settings, and service configuration. Do not commit secrets to version control.

### 3. Start the application

```bash
docker compose up --build
```

To run the services in the background:

```bash
docker compose up --build -d
```

### 4. Access the application

| Service | Local URL |
|---|---|
| Citizen Portal | http://localhost:8000 |
| Application Status | http://localhost:8000/status |
| Departmental Login | http://localhost:8000/admin |
| SMS Gateway Console | http://localhost:8000/__gateway/ |
| Assistant Interface | http://localhost:8080/assistant |
| MCP Evaluation Dashboard | http://localhost:8080/eval-dashboard |

The MCP services are exposed separately:

```text
Citizen MCP: http://localhost:8080/mcp/citizen
Officer MCP: http://localhost:8080/mcp/officer
```

These are local development addresses, not public deployment URLs.

---

## Configuration

Important environment variables include:

| Variable | Purpose |
|---|---|
| `ADMIN_USERNAME` | Departmental administrator username |
| `ADMIN_PASSWORD` | Departmental administrator password |
| `POSTGRES_PASSWORD` | PostgreSQL database password |
| `SECRET_KEY` | Application secret |
| `PUBLIC_BASE_URL` | Canonical public portal URL |
| `DEMO_MODE` | Controls demo-mode behaviour |
| `SEED_DEMO_PERSONAS` | Controls demo persona seeding |
| `CITIZEN_MCP_AUDIENCE` | Expected Citizen MCP audience |
| `OFFICER_MCP_AUDIENCE` | Expected Officer MCP audience |

Use the example environment files as the source of truth for the complete configuration.

For public deployment, configure HTTPS, secure credentials, the correct canonical public URL, and production-appropriate authentication and data settings. Do not expose demo-mode credentials or synthetic demo access publicly.

---

## OAuth Authorization Endpoints

The portal provides the following authorization endpoints:

| Purpose | Endpoint |
|---|---|
| Authorization server discovery | `/.well-known/oauth-authorization-server` |
| Client registration | `/oauth/register` |
| Authorization | `/oauth/authorize` |
| Token exchange | `/oauth/token` |
| Token revocation | `/oauth/revoke` |
| Public signing keys | `/.well-known/jwks.json` |

The canonical portal address must be configured through `PUBLIC_BASE_URL` so that discovery metadata and issued tokens refer to the correct deployment.

---

## Development and Evaluation

To inspect the running services:

```bash
docker compose ps
```

To view application logs:

```bash
docker compose logs -f
```

To view logs for a particular service:

```bash
docker compose logs -f agent
```

Evaluation scripts, automated tests, and reports are maintained in the `tests/`, `scripts/`, `agent/`, and `reports/` directories.

Refer to the relevant project documentation for the available evaluation commands and expected results.

---

## Deployment Considerations

Before deploying beyond a local demonstration environment:

- Configure a valid public HTTPS domain.
- Use strong, unique credentials and protect environment files.
- Disable demo mode and demo persona seeding.
- Review database access and seeded data.
- Verify citizen and officer authorization boundaries.
- Validate token issuer and audience configuration.
- Review application logs, audit trails, and evaluation results.
- Configure appropriate production SMS delivery and operational monitoring.

A successful local Docker deployment should not be treated as proof of production readiness.

---
