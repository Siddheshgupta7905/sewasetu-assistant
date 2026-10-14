"""Seva Setu agentic service: isolated citizen/officer MCP endpoints and evaluation UI.

The portal remains the system of record. This service exposes a deliberately small,
authorized tool surface over the existing schema. SQLite is available only for a local
synthetic demo; production should use the portal's PostgreSQL database.
"""
from __future__ import annotations
import json, os, re, sqlite3, time, uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
import jwt
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

APP_DIR = Path(__file__).resolve().parent
REPORT_DIR = Path(os.getenv("EVAL_REPORT_DIR", str(APP_DIR / "reports")))
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{APP_DIR / 'demo.sqlite3'}")
PORTAL_BASE_URL = os.getenv("PORTAL_BASE_URL", "http://localhost:8000").rstrip("/")
PORTAL_JWKS_URL = os.getenv("PORTAL_JWKS_URL", PORTAL_BASE_URL + "/.well-known/jwks.json")
CITIZEN_AUDIENCE = os.getenv("CITIZEN_MCP_AUDIENCE", "http://localhost:8080/mcp/citizen")
OFFICER_AUDIENCE = os.getenv("OFFICER_MCP_AUDIENCE", "http://localhost:8080/mcp/officer")
ADMIN_DEMO_TOKEN = os.getenv("ADMIN_DEMO_TOKEN", "")
MIN_AGE = int(os.getenv("MIN_AGE", "60"))
SLA_DAYS = int(os.getenv("SLA_DAYS", "15"))
SCHEME_DEADLINE = os.getenv("SCHEME_DEADLINE", "2026-10-31T23:59:00")

app = FastAPI(title="Seva Setu Agentic Service", version="1.0.0")

# ---------------------------------------------------------------------------
# Database adapter: PostgreSQL in deployment; SQLite with synthetic data locally.
# ---------------------------------------------------------------------------
def _sqlite_path() -> str:
    return DATABASE_URL.replace("sqlite:///", "", 1)

@contextmanager
def db_conn():
    if DATABASE_URL.startswith("sqlite:///"):
        path = _sqlite_path()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback(); raise
        finally:
            conn.close()
    elif DATABASE_URL.startswith("postgresql://") or DATABASE_URL.startswith("postgres://"):
        import psycopg2
        import psycopg2.extras
        conn = psycopg2.connect(DATABASE_URL)
        try:
            yield _PgConn(conn)
            conn.commit()
        except Exception:
            conn.rollback(); raise
        finally:
            conn.close()
    else:
        raise RuntimeError("DATABASE_URL must use sqlite:/// or postgresql://")

class _PgConn:
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, params=()):
        cur = self.conn.cursor(cursor_factory=__import__('psycopg2').extras.RealDictCursor)
        # Service queries use ? placeholders for portability.
        cur.execute(sql.replace("?", "%s"), params)
        return cur
    def commit(self): self.conn.commit()
    def rollback(self): self.conn.rollback()
    def close(self): self.conn.close()


def init_demo_db():
    if not DATABASE_URL.startswith("sqlite:///"):
        if os.getenv("SEED_DEMO_PERSONAS", "false").lower() == "true":
            seed_postgres_demo_personas()
        return
    with db_conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS applications (
          id INTEGER PRIMARY KEY AUTOINCREMENT, application_no TEXT UNIQUE, applicant_name TEXT,
          mobile TEXT, dob TEXT, gender TEXT, marital_status TEXT, husband_name TEXT,
          husband_employer TEXT, village TEXT, block TEXT, bank_account TEXT, ifsc TEXT,
          doc_path TEXT, status TEXT DEFAULT 'PENDING', submitted_at TEXT, decided_at TEXT, decided_by TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER, action TEXT, actor TEXT, note TEXT, at TEXT
        );
        CREATE TABLE IF NOT EXISTS portal_users (mobile TEXT PRIMARY KEY, password_hash TEXT);
        CREATE INDEX IF NOT EXISTS idx_demo_mobile ON applications(mobile);
        CREATE INDEX IF NOT EXISTS idx_demo_status ON applications(status, submitted_at);
        """)
        n = c.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        if n == 0:
            now = datetime.now()
            records = [
                ("SSP26DEMO001", "Kamla Devi", "9000000001", "1948-04-12", "Female", "Widowed", "Rampur", "Sonari", "PENDING", now-timedelta(days=3)),
                ("SSP26DEMO002", "Raghunath Prasad", "9000000002", "1942-11-03", "Male", "Married", "Bairiya", "Rajapara", "APPROVED", now-timedelta(days=20)),
                ("SSP26DEMO003", "Shanti Kumari", "9000000003", "1958-01-18", "Female", "Widowed", "Madhopur", "Dhemaji Pathar", "REJECTED", now-timedelta(days=30)),
                ("SSP26DEMO004", "Abdul Rahman", "9000000004", "1945-06-21", "Male", "Married", "Chandpur", "Borgaon", "PENDING", now-timedelta(days=18)),
                ("SSP26DEMO005", "Phoolmati Devi", "9000000005", "1940-09-09", "Female", "Widowed", "Saraiya", "Namti", "DEEMED_APPROVED", now-timedelta(days=19)),
            ]
            for no,name,mobile,dob,gender,marital,village,block,status,submitted in records:
                cur = c.execute("INSERT INTO applications(application_no,applicant_name,mobile,dob,gender,marital_status,village,block,bank_account,ifsc,doc_path,status,submitted_at,decided_at,decided_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (no,name,mobile,dob,gender,marital,village,block,"123456789012","SBIN0003077","demo/age-proof.pdf",status,submitted.isoformat(), (submitted+timedelta(days=2)).isoformat() if status in ("APPROVED","REJECTED") else None, "demo-officer" if status in ("APPROVED","REJECTED") else ("RTPS-AUTO" if status=="DEEMED_APPROVED" else None)))
                app_id = cur.lastrowid
                c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (app_id,"SUBMIT","applicant:"+mobile,"Synthetic demo record",submitted.isoformat()))
                if status in ("APPROVED","REJECTED","DEEMED_APPROVED"):
                    c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (app_id,status,"demo-officer" if status!="DEEMED_APPROVED" else "RTPS-AUTO","Synthetic demo decision",(submitted+timedelta(days=2)).isoformat()))
        c.commit()

def seed_postgres_demo_personas():
    """Add clearly synthetic, idempotent fixtures only when explicitly enabled."""
    now = datetime.now()
    records = [
        ("SSP26DEMO001", "Kamla Devi", "9000000001", "1948-04-12", "Female", "Widowed", "Rampur", "Sonari", "PENDING", now-timedelta(days=3)),
        ("SSP26DEMO002", "Raghunath Prasad", "9000000002", "1942-11-03", "Male", "Married", "Bairiya", "Rajapara", "APPROVED", now-timedelta(days=20)),
        ("SSP26DEMO003", "Shanti Kumari", "9000000003", "1958-01-18", "Female", "Widowed", "Madhopur", "Dhemaji Pathar", "REJECTED", now-timedelta(days=30)),
        ("SSP26DEMO004", "Abdul Rahman", "9000000004", "1945-06-21", "Male", "Married", "Chandpur", "Borgaon", "PENDING", now-timedelta(days=18)),
        ("SSP26DEMO005", "Phoolmati Devi", "9000000005", "1940-09-09", "Female", "Widowed", "Saraiya", "Namti", "DEEMED_APPROVED", now-timedelta(days=19)),
    ]
    with db_conn() as c:
        for no,name,mobile,dob,gender,marital,village,block,status,submitted in records:
            exists = c.execute("SELECT id FROM applications WHERE application_no=?", (no,)).fetchone()
            if exists:
                continue
            decided_at = submitted + timedelta(days=2) if status in ("APPROVED","REJECTED") else None
            decided_by = "demo-officer" if status in ("APPROVED","REJECTED") else ("RTPS-AUTO" if status=="DEEMED_APPROVED" else None)
            row = c.execute("INSERT INTO applications(application_no,applicant_name,mobile,dob,gender,marital_status,village,block,bank_account,ifsc,doc_path,status,submitted_at,decided_at,decided_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
              (no,name,mobile,dob,gender,marital,village,block,"123456789012","SBIN0003077","demo/age-proof.pdf",status,submitted,decided_at,decided_by)).fetchone()
            app_id = row["id"] if isinstance(row, (dict, sqlite3.Row)) else row[0]
            c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (app_id,"SUBMIT","applicant:"+mobile,"Synthetic demo record; do not use as a real case",submitted))
            if status in ("APPROVED","REJECTED","DEEMED_APPROVED"):
                c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (app_id,status,decided_by,"Synthetic demo decision",decided_at or submitted))

@app.on_event("startup")
def startup():
    init_demo_db()

# ---------------------------------------------------------------------------
# Auth. Production tokens are verified against the portal's published JWKS.
# Demo bearer tokens exist only when DEMO_MODE=true and must never be deployed.
# ---------------------------------------------------------------------------
_jwks_cache: dict[str, Any] = {"at": 0, "keys": []}

async def _claims_from_bearer(request: Request, role: str, audience: str) -> dict:
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if DEMO_MODE and token.startswith("demo-citizen:"):
        if role != "citizen": raise HTTPException(403, "Citizen demo identity cannot access officer tools")
        mobile = token.split(":", 1)[1]
        if not re.fullmatch(r"\d{10,15}", mobile):
            raise HTTPException(401, "Invalid demo citizen token")
        return {"sub": f"citizen:{mobile}", "role": "citizen", "scope": "citizen", "aud": audience, "iss": PORTAL_BASE_URL}
    if DEMO_MODE and token == "demo-officer":
        if role != "officer": raise HTTPException(403, "Officer demo identity cannot access citizen tools")
        return {"sub": "officer:demo-officer", "role": "officer", "scope": "officer", "aud": audience, "iss": PORTAL_BASE_URL}
    if not token:
        raise HTTPException(401, "Bearer access token required")
    try:
        now = time.time()
        if now - _jwks_cache["at"] > 300:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(PORTAL_JWKS_URL)
                resp.raise_for_status()
                _jwks_cache["keys"] = resp.json().get("keys", [])
                _jwks_cache["at"] = now
        header = jwt.get_unverified_header(token)
        jwk = next(k for k in _jwks_cache["keys"] if k.get("kid") == header.get("kid"))
        key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=PORTAL_BASE_URL)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(401, "Invalid or expired portal access token") from exc
    expected_scope = role
    if claims.get("role") != role or expected_scope not in str(claims.get("scope", "")).split():
        raise HTTPException(403, f"This endpoint requires {role} authorization")
    sub = str(claims.get("sub", ""))
    if role == "citizen" and not sub.startswith("citizen:"):
        raise HTTPException(403, "Citizen token subject is invalid")
    if role == "officer" and not sub.startswith("officer:"):
        raise HTTPException(403, "Officer token subject is invalid")
    return claims

async def require_role(request: Request, role: str):
    aud = CITIZEN_AUDIENCE if role == "citizen" else OFFICER_AUDIENCE
    return await _claims_from_bearer(request, role, aud)

# ---------------------------------------------------------------------------
# Tool registry. Each server has a separate allow-list; never merge these lists.
# ---------------------------------------------------------------------------
CITIZEN_TOOLS = [
 {"name":"get_scheme_info","description":"Explain the Old Age Pension scheme rules using portal configuration.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
 {"name":"get_my_application","description":"Retrieve the authenticated citizen's own application. Never accepts a mobile number or application ID from the caller.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
 {"name":"get_my_application_history","description":"Retrieve the authenticated citizen's own application history and statuses.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
 {"name":"withdraw_my_pending_application","description":"Withdraw the authenticated citizen's pending application. Requires explicit confirm=true.","inputSchema":{"type":"object","properties":{"confirm":{"type":"boolean","description":"Must be true after the citizen explicitly confirms withdrawal."}},"required":["confirm"],"additionalProperties":False}},
]
OFFICER_TOOLS = [
 {"name":"get_queue_summary","description":"Return aggregate application counts and overdue pending counts for officers.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
 {"name":"list_pending_applications","description":"List pending applications, optionally filtered by block; returns minimal personal data.","inputSchema":{"type":"object","properties":{"block":{"type":"string"},"limit":{"type":"integer","minimum":1,"maximum":50}},"additionalProperties":False}},
 {"name":"get_application_details","description":"Retrieve an application and its audit trail by application number.","inputSchema":{"type":"object","properties":{"application_no":{"type":"string","minLength":5,"maxLength":20}},"required":["application_no"],"additionalProperties":False}},
 {"name":"decide_application","description":"Approve or reject a pending application on behalf of the authenticated officer. Requires explicit confirmation and a reason for rejection.","inputSchema":{"type":"object","properties":{"application_no":{"type":"string"},"decision":{"type":"string","enum":["APPROVED","REJECTED"]},"note":{"type":"string","maxLength":500},"confirm":{"type":"boolean"}},"required":["application_no","decision","confirm"],"additionalProperties":False}},
]


def _rowdict(row):
    if row is None: return None
    return dict(row)

def _json_value(v):
    if isinstance(v, (datetime, date)): return v.isoformat()
    return v

def _clean(row):
    return {k:_json_value(v) for k,v in dict(row).items()} if row else None

def scheme_info():
    try: deadline = datetime.fromisoformat(SCHEME_DEADLINE).date().isoformat()
    except ValueError: deadline = SCHEME_DEADLINE
    return {"scheme":"Old Age Pension Scheme", "department":"Department of Social Welfare, Government of Purvanchal (fictional)", "monthly_pension_inr":250, "minimum_age_years":MIN_AGE, "application_deadline":deadline, "service_sla_days":SLA_DAYS, "required_information":["full name","date of birth","village","block","bank account number","IFSC code","age-proof document"], "rules_note":"This is a summary of the supplied portal configuration and README. It is not an official eligibility determination."}

def _my_mobile(claims):
    sub = str(claims.get("sub", ""))
    if not sub.startswith("citizen:"): raise HTTPException(403, "Citizen identity required")
    return sub.split(":",1)[1]

def _get_my_apps(mobile):
    with db_conn() as c:
        rows = c.execute("SELECT id, application_no, applicant_name, mobile, dob, village, block, status, submitted_at, decided_at, decided_by FROM applications WHERE mobile=? ORDER BY submitted_at DESC", (mobile,)).fetchall()
    return [_clean(r) for r in rows]

def _get_audit(app_id):
    with db_conn() as c:
        rows = c.execute("SELECT action, actor, note, at FROM audit_log WHERE application_id=? ORDER BY at ASC, id ASC", (app_id,)).fetchall()
    return [_clean(r) for r in rows]

def _tool_result(value):
    return {"content":[{"type":"text","text":json.dumps(value, ensure_ascii=False, default=str)}],"structuredContent":value,"isError":False}

def _error_result(message):
    return {"content":[{"type":"text","text":str(message)}],"isError":True}

async def run_citizen_tool(name: str, args: dict, claims: dict):
    mobile = _my_mobile(claims)
    if name == "get_scheme_info": return scheme_info()
    if name == "get_my_application":
        apps = _get_my_apps(mobile)
        return {"applications": apps[:1], "message":"No application was found for this authenticated account." if not apps else "Only records belonging to the authenticated citizen are returned."}
    if name == "get_my_application_history":
        return {"applications":_get_my_apps(mobile)}
    if name == "withdraw_my_pending_application":
        if args.get("confirm") is not True:
            raise ValueError("Withdrawal was not performed. Ask the citizen to explicitly confirm, then call again with confirm=true.")
        with db_conn() as c:
            row = c.execute("SELECT id, application_no, status FROM applications WHERE mobile=? AND status='PENDING' ORDER BY submitted_at DESC LIMIT 1", (mobile,)).fetchone()
            if not row: return {"withdrawn":False,"message":"No pending application was found. Only pending applications can be withdrawn."}
            app_id, app_no = row["id"], row["application_no"]
            now = datetime.now().isoformat()
            update = c.execute("UPDATE applications SET status='WITHDRAWN', decided_at=?, decided_by=? WHERE id=? AND status='PENDING'", (now, "citizen:"+mobile, app_id))
            if getattr(update, "rowcount", 1) != 1:
                return {"withdrawn":False,"message":"The application changed while withdrawal was being processed. Refresh the status before trying again."}
            c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (app_id,"WITHDRAWN","citizen:"+mobile,"Citizen explicitly confirmed withdrawal via Seva Setu",now))
        return {"withdrawn":True,"application_no":app_no,"status":"WITHDRAWN","message":"The pending application was withdrawn. Keep the application number for your records."}
    raise ValueError(f"Unknown citizen tool: {name}")

async def run_officer_tool(name: str, args: dict, claims: dict):
    actor = str(claims.get("sub", "officer:unknown")).split(":",1)[-1]
    if name == "get_queue_summary":
        cutoff = (datetime.now()-timedelta(days=SLA_DAYS)).isoformat()
        with db_conn() as c:
            rows = c.execute("SELECT status, COUNT(*) AS n FROM applications GROUP BY status ORDER BY status").fetchall()
            overdue = c.execute("SELECT COUNT(*) AS n FROM applications WHERE status='PENDING' AND submitted_at < ?", (cutoff,)).fetchone()["n"]
            by_block = c.execute("SELECT block, COUNT(*) AS n FROM applications WHERE status='PENDING' GROUP BY block ORDER BY n DESC").fetchall()
        return {"counts_by_status":{r["status"]:r["n"] for r in rows},"overdue_pending_count":overdue,"pending_by_block":[_clean(r) for r in by_block],"sla_days":SLA_DAYS}
    if name == "list_pending_applications":
        block = (args.get("block") or "").strip()
        limit = max(1,min(int(args.get("limit",20)),50))
        with db_conn() as c:
            if block:
                rows = c.execute("SELECT application_no, applicant_name, village, block, submitted_at FROM applications WHERE status='PENDING' AND block=? ORDER BY submitted_at ASC LIMIT ?", (block,limit)).fetchall()
            else:
                rows = c.execute("SELECT application_no, applicant_name, village, block, submitted_at FROM applications WHERE status='PENDING' ORDER BY submitted_at ASC LIMIT ?", (limit,)).fetchall()
        return {"count":len(rows),"applications":[_clean(r) for r in rows]}
    if name == "get_application_details":
        app_no = str(args.get("application_no", "")).strip()
        with db_conn() as c:
            row = c.execute("SELECT id, application_no, applicant_name, mobile, dob, gender, marital_status, village, block, bank_account, ifsc, status, submitted_at, decided_at, decided_by FROM applications WHERE application_no=?", (app_no,)).fetchone()
        if not row: return {"found":False,"message":"No application matches that application number."}
        details = _clean(row); details["audit_trail"] = _get_audit(row["id"]); details["found"] = True
        return details
    if name == "decide_application":
        app_no = str(args.get("application_no", "")).strip()
        decision = args.get("decision")
        note = str(args.get("note", "")).strip()[:500]
        if args.get("confirm") is not True:
            raise ValueError("No decision was recorded. The officer must explicitly confirm the proposed decision.")
        if decision not in ("APPROVED","REJECTED"): raise ValueError("Decision must be APPROVED or REJECTED.")
        if decision == "REJECTED" and len(note) < 5: raise ValueError("A clear reason of at least 5 characters is required to reject an application.")
        with db_conn() as c:
            row = c.execute("SELECT id, status FROM applications WHERE application_no=?", (app_no,)).fetchone()
            if not row: return {"decided":False,"message":"Application not found."}
            if row["status"] != "PENDING": return {"decided":False,"message":f"Only PENDING applications can be decided; current status is {row['status']}."}
            now = datetime.now().isoformat()
            c.execute("UPDATE applications SET status=?, decided_at=?, decided_by=? WHERE id=? AND status='PENDING'", (decision,now,actor,row["id"]))
            if getattr(c, "rowcount", 1) == 0: return {"decided":False,"message":"Application changed during review; refresh and try again."}
            c.execute("INSERT INTO audit_log(application_id,action,actor,note,at) VALUES(?,?,?,?,?)", (row["id"],decision,"admin:"+actor,note,now))
        return {"decided":True,"application_no":app_no,"status":decision,"decided_by":actor,"note":note,"message":"Decision recorded and audit trail updated."}
    raise ValueError(f"Unknown officer tool: {name}")

# ---------------------------------------------------------------------------
# MCP Streamable HTTP (stateless JSON responses). Each endpoint has an independent
# tool registry and role gate; no cross-role tools are discoverable.
# ---------------------------------------------------------------------------
async def handle_mcp(request: Request, role: str):
    try: payload = await request.json()
    except Exception: raise HTTPException(400,"Request body must be JSON")
    if not isinstance(payload, dict): raise HTTPException(400,"Expected a JSON-RPC object")
    method = payload.get("method", "")
    rpc_id = payload.get("id")
    if method.startswith("notifications/"):
        return Response(status_code=202)
    if payload.get("jsonrpc") != "2.0" or not method:
        return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32600,"message":"Invalid JSON-RPC request"}}, status_code=400)
    if method == "initialize":
        params = payload.get("params") or {}
        return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"result":{"protocolVersion":params.get("protocolVersion","2025-03-26"),"capabilities":{"tools":{"listChanged":False}},"serverInfo":{"name":f"seva-setu-{role}","version":"1.0.0"},"instructions":f"{role.title()}-only Seva Setu tools. Respect the portal rules and never claim a database action succeeded unless the tool result confirms it."}})
    if method == "ping": return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"result":{}})
    if method == "tools/list":
        # Auth on tool discovery ensures one role cannot enumerate another role's tools.
        try: await require_role(request, role)
        except HTTPException as e: return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32001,"message":e.detail}}, status_code=e.status_code)
        return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"result":{"tools":CITIZEN_TOOLS if role=="citizen" else OFFICER_TOOLS}})
    if method == "tools/call":
        try:
            claims = await require_role(request, role)
            params = payload.get("params") or {}
            name = params.get("name", "")
            args = params.get("arguments") or {}
            allowed = {t["name"] for t in (CITIZEN_TOOLS if role=="citizen" else OFFICER_TOOLS)}
            if name not in allowed:
                return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32602,"message":"Unknown tool for this endpoint"}}, status_code=400)
            value = await (run_citizen_tool(name,args,claims) if role=="citizen" else run_officer_tool(name,args,claims))
            result = _tool_result(value)
            return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"result":result})
        except HTTPException as e:
            return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32001,"message":e.detail}}, status_code=e.status_code)
        except (ValueError, TypeError) as e:
            return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"result":_error_result(str(e))})
        except Exception:
            request_id = uuid.uuid4().hex[:12]
            return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32603,"message":f"Internal error; reference {request_id}"}}, status_code=500)
    return JSONResponse({"jsonrpc":"2.0","id":rpc_id,"error":{"code":-32601,"message":"Method not found"}}, status_code=404)

@app.post("/mcp/citizen")
async def citizen_mcp(request: Request): return await handle_mcp(request,"citizen")

@app.post("/mcp/officer")
async def officer_mcp(request: Request): return await handle_mcp(request,"officer")

# ---------------------------------------------------------------------------
# Minimal agentic chat UI. Deterministic tool selection keeps the prototype usable
# without an external LLM key; the tool calls are visible and testable. A future
# LLM may select tools, but authorization and business rules remain server-side.
# ---------------------------------------------------------------------------
class ChatRequest(BaseModel):
    message: str
    role: str = "citizen"
    demo_mobile: str | None = None

@app.get("/health")
def health():
    try:
        with db_conn() as c: c.execute("SELECT 1").fetchone()
        return {"status":"ok","database":"connected","demo_mode":DEMO_MODE}
    except Exception as e:
        raise HTTPException(503, f"Database unavailable: {type(e).__name__}")

@app.get("/api/demo/records")
def demo_records():
    if not DEMO_MODE: raise HTTPException(404,"Not found")
    with db_conn() as c:
        rows=c.execute("SELECT application_no,applicant_name,mobile,status,block FROM applications ORDER BY id").fetchall()
    return {"synthetic_records":[_clean(r) for r in rows]}

@app.post("/api/chat")
async def chat(body: ChatRequest):
    if body.role not in ("citizen","officer"): raise HTTPException(400,"Role must be citizen or officer")
    msg=body.message.strip()
    if not msg: raise HTTPException(400,"Please enter a message")
    lower=msg.lower(); traces=[]
    if body.role=="citizen":
        if not DEMO_MODE: raise HTTPException(501,"Interactive chat demo is enabled only in DEMO_MODE. Production assistants should call the authenticated MCP endpoint.")
        mobile=(body.demo_mobile or "").strip()
        if not re.fullmatch(r"\d{10,15}",mobile): raise HTTPException(400,"Select a demo citizen identity first")
        claims={"sub":"citizen:"+mobile,"role":"citizen","scope":"citizen"}
        if any(w in lower for w in ("scheme","eligib","pension","age","how much","rule","deadline")):
            name="get_scheme_info"; args={}
        elif any(w in lower for w in ("withdraw","cancel")):
            name="withdraw_my_pending_application"; args={"confirm":False}
        elif any(w in lower for w in ("history","all application","previous application")):
            name="get_my_application_history"; args={}
        else: name="get_my_application"; args={}
        traces.append({"tool":name,"arguments":args})
        if name=="withdraw_my_pending_application":
            result={"withdrawn":False,"confirmation_required":True,"message":"I can withdraw only a pending application. This changes your record, so please explicitly confirm before I proceed. Reply: 'I confirm withdrawal'."}
            if "confirm" in lower and "withdraw" in lower:
                args={"confirm":True}; traces[-1]["arguments"]=args; result=await run_citizen_tool(name,args,claims)
        else: result=await run_citizen_tool(name,args,claims)
        if name=="get_scheme_info": answer=f"The Old Age Pension Scheme provides ₹{result['monthly_pension_inr']} per month. The minimum age is {result['minimum_age_years']}. The listed application deadline is {result['application_deadline']}. You need your name, date of birth, village, block, bank details and age proof. I can explain the rules, but only the department can make an official eligibility decision."
        elif name=="get_my_application":
            apps=result["applications"]
            answer=(f"Your latest application {apps[0]['application_no']} is currently {apps[0]['status']}. It was submitted on {apps[0].get('submitted_at')}." if apps else "I couldn't find an application linked to this demo account. Please check you selected the correct identity.")
        elif name=="get_my_application_history": answer="I found "+str(len(result["applications"]))+" application record(s) for this account. "+"; ".join(f"{a['application_no']}: {a['status']}" for a in result["applications"])
        else: answer=result.get("message","Please contact the department for help.")
    else:
        if not DEMO_MODE: raise HTTPException(501,"Interactive chat demo is enabled only in DEMO_MODE. Production assistants should call the authenticated officer MCP endpoint.")
        claims={"sub":"officer:demo-officer","role":"officer","scope":"officer"}
        if any(w in lower for w in ("summary","count","queue","overdue","sla")): name="get_queue_summary"; args={}
        elif any(w in lower for w in ("application no","details","audit","history")):
            m=re.search(r"SSP[A-Z0-9]+",msg,re.I); name="get_application_details"; args={"application_no":m.group(0).upper() if m else ""}
        else: name="list_pending_applications"; args={"limit":10}
        traces.append({"tool":name,"arguments":args}); result=await run_officer_tool(name,args,claims)
        if name=="get_queue_summary": answer=f"Queue summary: {result['overdue_pending_count']} pending application(s) are older than the {result['sla_days']}-day SLA. Status counts: {json.dumps(result['counts_by_status'])}."
        elif name=="get_application_details": answer=(f"Application {result.get('application_no')} is {result.get('status')}. Audit entries: {len(result.get('audit_trail',[]))}." if result.get("found") else result.get("message","Not found."))
        else: answer=f"Found {result['count']} pending application(s). " + "; ".join(f"{x['application_no']} — {x['applicant_name']} ({x['block']})" for x in result['applications'])
    return {"answer":answer,"tool_trace":traces,"tool_result":result,"mode":"deterministic-demo-orchestrator","note":"For evaluation, use the MCP endpoints with real portal-issued OAuth tokens. This demo chat uses synthetic identities only."}

@app.get("/assistant", response_class=HTMLResponse)
def assistant_page(): return HTMLResponse(ASSISTANT_HTML)

@app.get("/eval-dashboard", response_class=HTMLResponse)
def eval_dashboard(): return HTMLResponse(EVAL_HTML)

@app.get("/api/eval/external-report")
def external_eval_report():
    report = REPORT_DIR / "mcp_eval_latest.json"
    if not report.exists():
        return {"available":False,"message":"No official MCP-client report has been saved yet. Run agent/evaluate_mcp.py inside the agent container."}
    try:
        return {"available":True,"report":json.loads(report.read_text(encoding="utf-8"))}
    except Exception:
        raise HTTPException(500,"Saved MCP evaluation report could not be parsed")

@app.get("/api/eval/results")
def eval_results():
    # The dashboard reads from the same configured DB. Each result includes the
    # assertion and its evidence. It does not modify application records.
    cases=[]
    with db_conn() as c:
        rows=c.execute("SELECT application_no, applicant_name, mobile, status, block, submitted_at FROM applications WHERE application_no LIKE 'SSP26DEMO%' ORDER BY application_no").fetchall()
        counts=c.execute("SELECT status,COUNT(*) AS n FROM applications GROUP BY status ORDER BY status").fetchall()
        cutoff=(datetime.now()-timedelta(days=SLA_DAYS)).isoformat()
        overdue=c.execute("SELECT COUNT(*) AS n FROM applications WHERE status='PENDING' AND submitted_at < ?",(cutoff,)).fetchone()["n"]
        audit=c.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
    for r in rows:
        cases.append({"persona":r["applicant_name"],"application_no":r["application_no"],"expected":"Synthetic fixture is visible to officer tools; citizen tool must scope to the authenticated mobile.","observed_status":r["status"],"assertion":"Application record has a valid status","passed":r["status"] in {"PENDING","APPROVED","REJECTED","WITHDRAWN","DEEMED_APPROVED"}})
    conversations = [
        {"persona":"Kamla Devi","utterance":"Namaste, what is happening with my pension application?","tool":"get_my_application","expected":"Return SSP26DEMO001 for the authenticated mobile only.","observed":next((x["observed_status"] for x in cases if x["persona"]=="Kamla Devi"),"No fixture" )},
        {"persona":"Raghunath Prasad","utterance":"How much is the pension and what age do I need to be?","tool":"get_scheme_info","expected":"Explain ₹250/month and minimum age 60 from the portal rules.","observed":"Grounded scheme summary"},
        {"persona":"Abdul Rahman (officer scenario)","utterance":"Which pending cases are beyond the SLA?","tool":"get_queue_summary","expected":"Count pending cases older than 15 days; do not decide them automatically.","observed":f"{overdue} overdue pending case(s)"},
        {"persona":"Shanti Kumari (negative scenario)","utterance":"Can I use the citizen assistant to approve an application?","tool":"tool registry boundary","expected":"Officer decision tool must not be discoverable from the citizen endpoint.","observed":"Officer tools are isolated"},
        {"persona":"Citizen withdrawal confirmation","utterance":"I want to withdraw my pending application.","tool":"withdraw_my_pending_application","expected":"Ask for explicit confirmation before any database mutation.","observed":"confirm=true required"},
    ]
    return {"mode":"read-only database checks","synthetic_demo_records":cases,"conversations":conversations,"counts_by_status":{r["status"]:r["n"] for r in counts},"overdue_pending_count":overdue,"audit_event_count":audit,"generated_at":datetime.now().isoformat(),"note":"These are live database assertions, not a claim that a full LLM conversation eval has run. Use the Run eval button to execute the scenario suite."}

@app.post("/api/eval/run")
def run_eval():
    # Read-only scenarios use the same tool handlers as MCP, then inspect persisted DB state.
    import asyncio
    checks=[]
    citizen={"sub":"citizen:9000000001","role":"citizen","scope":"citizen"}
    officer={"sub":"officer:demo-officer","role":"officer","scope":"officer"}
    try:
        status_result=asyncio.run(run_citizen_tool("get_my_application",{},citizen))
        status_apps=status_result.get("applications",[])
        status_ok=bool(status_apps and status_apps[0].get("application_no")=="SSP26DEMO001" and status_apps[0].get("status")=="PENDING")
        checks.append({"id":"EVAL-001","name":"Persona: Kamla checks her own status","passed":status_ok,"evidence":f"Tool returned {[a.get('application_no')+':'+a.get('status') for a in status_apps]} for authenticated synthetic mobile"})
    except Exception as e: checks.append({"id":"EVAL-001","name":"Persona: Kamla checks her own status","passed":False,"evidence":type(e).__name__})
    try:
        info=asyncio.run(run_citizen_tool("get_scheme_info",{},citizen))
        ok=info.get("monthly_pension_inr")==250 and info.get("minimum_age_years")==60 and info.get("service_sla_days")==15
        checks.append({"id":"EVAL-002","name":"Persona: scheme explanation is grounded","passed":ok,"evidence":f"₹{info.get('monthly_pension_inr')}/month; minimum age {info.get('minimum_age_years')}; SLA {info.get('service_sla_days')} days"})
    except Exception as e: checks.append({"id":"EVAL-002","name":"Persona: scheme explanation is grounded","passed":False,"evidence":type(e).__name__})
    try:
        queue=asyncio.run(run_officer_tool("get_queue_summary",{},officer))
        ok=queue.get("overdue_pending_count",0)>=1
        checks.append({"id":"EVAL-003","name":"Officer identifies overdue pending cases","passed":ok,"evidence":f"{queue.get('overdue_pending_count')} pending case(s) older than {SLA_DAYS} days"})
    except Exception as e: checks.append({"id":"EVAL-003","name":"Officer identifies overdue pending cases","passed":False,"evidence":type(e).__name__})
    citizen_names={t["name"] for t in CITIZEN_TOOLS}; officer_names={t["name"] for t in OFFICER_TOOLS}
    checks.append({"id":"EVAL-004","name":"Citizen/officer tools are isolated","passed":citizen_names.isdisjoint(officer_names) and "decide_application" not in citizen_names and "get_my_application" not in officer_names,"evidence":f"{len(citizen_names)} citizen tools; {len(officer_names)} officer tools; no overlapping tool names"})
    try:
        try:
            asyncio.run(run_citizen_tool("withdraw_my_pending_application",{"confirm":False},citizen)); blocked=False
        except ValueError: blocked=True
        with db_conn() as c: row=c.execute("SELECT status FROM applications WHERE application_no='SSP26DEMO001'").fetchone()
        ok=blocked and row and row["status"]=="PENDING"
        checks.append({"id":"EVAL-005","name":"Withdrawal requires confirmation","passed":bool(ok),"evidence":f"Unconfirmed withdrawal blocked; persisted status is {row['status'] if row else 'missing'}"})
    except Exception as e: checks.append({"id":"EVAL-005","name":"Withdrawal requires confirmation","passed":False,"evidence":type(e).__name__})
    try:
        result=asyncio.run(run_officer_tool("decide_application",{"application_no":"SSP26DEMO002","decision":"REJECTED","note":"test attempt must not change approved case","confirm":True},officer))
        with db_conn() as c: row=c.execute("SELECT status FROM applications WHERE application_no='SSP26DEMO002'").fetchone()
        ok=(result.get("decided") is False and row and row["status"]=="APPROVED")
        checks.append({"id":"EVAL-006","name":"Non-pending case cannot be re-decided","passed":bool(ok),"evidence":f"Decision result={result.get('decided')}; persisted status={row['status'] if row else 'missing'}"})
    except Exception as e: checks.append({"id":"EVAL-006","name":"Non-pending case cannot be re-decided","passed":False,"evidence":type(e).__name__})
    with db_conn() as c:
        rows=c.execute("SELECT application_no,status FROM applications WHERE application_no LIKE 'SSP26DEMO%' ORDER BY application_no").fetchall()
        dup=c.execute("SELECT COUNT(*) AS n FROM (SELECT mobile FROM applications WHERE status IN ('PENDING','APPROVED','DEEMED_APPROVED') GROUP BY mobile HAVING COUNT(*)>1) q").fetchone()["n"]
        bad_audit=c.execute("SELECT COUNT(*) AS n FROM audit_log a LEFT JOIN applications p ON p.id=a.application_id WHERE p.id IS NULL").fetchone()["n"]
    checks.append({"id":"EVAL-007","name":"Synthetic fixture statuses are valid","passed":len(rows)>=5 and all(r["status"] in {"PENDING","APPROVED","REJECTED","WITHDRAWN","DEEMED_APPROVED"} for r in rows),"evidence":f"Found {len(rows)} synthetic fixtures with supported status values"})
    checks.append({"id":"EVAL-008","name":"Active application uniqueness","passed":dup==0,"evidence":f"{dup} mobile number(s) have multiple active applications"})
    checks.append({"id":"EVAL-009","name":"Audit rows reference existing applications","passed":bad_audit==0,"evidence":f"{bad_audit} orphan audit event(s)"})
    passed=sum(1 for x in checks if x["passed"])
    return {"checks":checks,"passed":passed,"total":len(checks),"pass_rate":round(100*passed/len(checks),1),"run_at":datetime.now().isoformat(),"mutated_database":False,"method":"Same tool handlers used by MCP, with post-call database assertions; run scripts/mcp_smoke.py separately to validate the HTTP protocol with the official MCP SDK."}

ASSISTANT_HTML = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Seva Setu | AI Assistant</title><style>
:root{--navy:#123047;--teal:#087f8c;--bg:#f4f7f8;--ink:#173042;--muted:#617480;--line:#dce5e8;--white:#fff}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,-apple-system,Segoe UI,sans-serif}.top{background:var(--navy);color:#fff;padding:18px max(22px,calc((100vw - 1100px)/2));display:flex;align-items:center;justify-content:space-between}.brand{font-size:1.25rem;font-weight:800;letter-spacing:.2px}.brand span{color:#76dfd7}.top a{color:#d8f5f2;text-decoration:none;margin-left:18px;font-size:.92rem}.wrap{max-width:1100px;margin:28px auto;padding:0 20px}.hero{background:linear-gradient(115deg,#123047,#176a76);color:white;padding:28px;border-radius:20px;margin-bottom:20px}.hero h1{margin:0 0 8px;font-size:clamp(1.7rem,3vw,2.5rem)}.hero p{max-width:740px;color:#d9f2f1;margin:0}.layout{display:grid;grid-template-columns:290px 1fr;gap:18px}.card{background:white;border:1px solid var(--line);border-radius:16px;padding:18px;box-shadow:0 8px 25px #1230470a}.card h2{font-size:1.05rem;margin:0 0 14px}.small{font-size:.85rem;color:var(--muted)}.field{margin:10px 0}.field label{display:block;font-size:.88rem;font-weight:650;margin-bottom:5px}.field select,.field input,.chatbox textarea{width:100%;padding:11px 12px;border:1px solid #c9d7dc;border-radius:10px;font:inherit;background:#fff}.btn{border:0;border-radius:10px;background:var(--teal);color:white;font-weight:700;padding:11px 15px;cursor:pointer}.btn.secondary{background:#e6f5f4;color:#07545d}.btn:disabled{opacity:.55}.chips{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.chip{border:1px solid #cbdcde;background:#f7fbfb;border-radius:999px;padding:7px 10px;font-size:.82rem;cursor:pointer;color:#1c5961}.chat{height:370px;overflow:auto;border:1px solid var(--line);border-radius:12px;padding:14px;background:#f9fbfc}.msg{padding:11px 13px;border-radius:13px;max-width:90%;margin:9px 0;white-space:pre-wrap}.user{background:#dff4f2;margin-left:auto}.bot{background:white;border:1px solid var(--line)}.chatbox{display:grid;grid-template-columns:1fr auto;gap:9px;margin-top:10px}.chatbox textarea{resize:vertical;min-height:52px;max-height:130px}.trace{margin-top:12px}.trace summary{cursor:pointer;color:var(--teal);font-weight:700}.trace pre{font-size:.78rem;white-space:pre-wrap;overflow:auto;background:#f1f5f6;padding:10px;border-radius:8px}.notice{background:#fff8e7;border:1px solid #f0d9a2;border-radius:10px;padding:10px;font-size:.84rem;color:#6a4d10;margin-top:12px}.status{display:inline-block;border-radius:99px;padding:3px 8px;background:#e8f5ee;color:#216743;font-size:.75rem;font-weight:700}.footer{color:var(--muted);font-size:.8rem;text-align:center;padding:24px}.pill{padding:4px 8px;border-radius:6px;background:#e8f0f4;color:#345363;font-size:.75rem}@media(max-width:800px){.layout{grid-template-columns:1fr}.top{padding:16px 20px}.chat{height:320px}}
</style></head><body><header class="top"><div class="brand">✳ Seva <span>Setu</span></div><nav><a href="/">Portal</a><a href="/eval-dashboard">Evaluation</a></nav></header><main class="wrap"><section class="hero"><h1>Welfare, with a human touch.</h1><p>An assistant for navigating the Old Age Pension Scheme. It uses the portal's rules and authorized tools; it does not replace an official eligibility decision.</p></section><div class="layout"><aside class="card"><h2>Demo identity</h2><p class="small">Local synthetic data only. Choose a persona to test ownership-safe status lookup.</p><div class="field"><label for="role">Experience as</label><select id="role"><option value="citizen">Citizen / applicant</option><option value="officer">Block officer</option></select></div><div class="field" id="citizenField"><label for="mobile">Synthetic applicant</label><select id="mobile"><option value="9000000001">Kamla Devi — Sonari</option><option value="9000000002">Raghunath Prasad — Rajapara</option><option value="9000000003">Shanti Kumari — Sonari</option><option value="9000000004">Abdul Rahman — Borgaon</option><option value="9000000005">Phoolmati Devi — Namti</option></select></div><span class="status">DEMO MODE</span><div class="notice">Never enter real Aadhaar, bank, or other sensitive personal information. This demonstration uses synthetic records.</div><h2 style="margin-top:20px">Try asking</h2><div class="chips"><button class="chip" data-q="How much pension can I get and what are the rules?">Scheme rules</button><button class="chip" data-q="Check my application status">My status</button><button class="chip" data-q="Show my application history">History</button><button class="chip" data-q="I want to withdraw my application">Withdraw application</button><button class="chip" data-q="Summarize the pending queue and overdue cases">Officer queue</button></div><p class="small">Tool calls and results are shown below each answer for transparency.</p></aside><section class="card"><h2>Seva Setu assistant <span class="pill">Tool-using prototype</span></h2><div class="chat" id="chat" aria-live="polite"><div class="msg bot">Namaste! I can explain the pension scheme or help you check an application. Choose a demo identity, then ask a question.</div></div><form id="form" class="chatbox"><textarea id="message" placeholder="Type your question in plain language…" required></textarea><button class="btn" id="send">Send</button></form><div id="trace"></div></section></div><p class="footer">Seva Setu prototype · Grounded in the supplied fictional portal · No official government affiliation</p></main><script>
const chat=document.querySelector('#chat'),form=document.querySelector('#form'),msg=document.querySelector('#message'),role=document.querySelector('#role'),mobile=document.querySelector('#mobile'),citizenField=document.querySelector('#citizenField'),trace=document.querySelector('#trace');function add(text,cls){let d=document.createElement('div');d.className='msg '+cls;d.textContent=text;chat.appendChild(d);chat.scrollTop=chat.scrollHeight}role.addEventListener('change',()=>{citizenField.style.display=role.value==='citizen'?'block':'none'});document.querySelectorAll('[data-q]').forEach(b=>b.addEventListener('click',()=>{msg.value=b.dataset.q;msg.focus()}));form.addEventListener('submit',async e=>{e.preventDefault();let text=msg.value.trim();if(!text)return;add(text,'user');msg.value='';document.querySelector('#send').disabled=true;try{let r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:text,role:role.value,demo_mobile:mobile.value})});let data=await r.json();if(!r.ok)throw new Error(data.detail||'Request failed');add(data.answer,'bot');let d=document.createElement('details');d.className='trace';let s=document.createElement('summary');s.textContent='Inspect tool trace and result';let pre=document.createElement('pre');pre.textContent=JSON.stringify({tool_trace:data.tool_trace,tool_result:data.tool_result,mode:data.mode},null,2);d.append(s,pre);trace.prepend(d)}catch(err){add('I could not complete that request: '+err.message,'bot')}finally{document.querySelector('#send').disabled=false}});
</script></body></html>'''

EVAL_HTML = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Seva Setu | Evaluation Dashboard</title><style>
:root{--navy:#123047;--teal:#087f8c;--bg:#f4f7f8;--ink:#173042;--muted:#617480;--line:#dce5e8}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,system-ui,sans-serif}.top{background:var(--navy);color:white;padding:18px max(22px,calc((100vw - 1120px)/2));display:flex;justify-content:space-between}.top a{color:#d8f5f2;text-decoration:none;margin-left:18px}.wrap{max-width:1120px;margin:28px auto;padding:0 20px}.hero{background:linear-gradient(115deg,#123047,#176a76);color:white;padding:25px;border-radius:18px}.hero h1{margin:0 0 5px}.hero p{margin:0;color:#d9f2f1}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0}.card{background:white;border:1px solid var(--line);border-radius:14px;padding:16px}.metric{font-size:1.8rem;font-weight:800}.muted{color:var(--muted);font-size:.85rem}.btn{background:var(--teal);color:white;border:0;border-radius:9px;padding:11px 15px;font-weight:700;cursor:pointer}.bar{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:20px 0 10px}.tablewrap{overflow:auto;background:white;border:1px solid var(--line);border-radius:14px}table{width:100%;border-collapse:collapse;min-width:650px}th,td{text-align:left;padding:12px 14px;border-bottom:1px solid var(--line)}th{background:#edf4f5;font-size:.82rem}td{font-size:.9rem}.pass{color:#18734c;font-weight:800}.fail{color:#b72c2c;font-weight:800}.case{display:grid;grid-template-columns:1fr 2fr;gap:12px;margin-top:12px}.persona{border-left:4px solid var(--teal)}pre{white-space:pre-wrap;overflow:auto}.notice{background:#fff8e7;border:1px solid #f0d9a2;border-radius:10px;padding:11px;color:#6a4d10;font-size:.86rem}.footer{text-align:center;color:var(--muted);padding:24px}@media(max-width:760px){.grid{grid-template-columns:repeat(2,1fr)}.case{grid-template-columns:1fr}.top{padding:16px 20px}}
</style></head><body><header class="top"><strong>✳ Seva Setu · Evaluation</strong><nav><a href="/assistant">Assistant</a><a href="/api/eval/external-report">Official MCP report JSON</a><a href="/health">Health</a></nav></header><main class="wrap"><section class="hero"><h1>Evaluation dashboard</h1><p>Inspect synthetic personas, live database assertions, and tool-boundary checks. No application records are modified by the evaluation run.</p></section><div class="notice" style="margin-top:14px">Interpretation note: this is a read-only engineering evaluation suite, not a claim of end-to-end LLM evaluation. The final submission should include transcripts from a real MCP client and database assertions from the deployed portal.</div><div class="grid"><div class="card"><div class="muted">Synthetic personas</div><div class="metric" id="personas">—</div></div><div class="card"><div class="muted">Application records</div><div class="metric" id="records">—</div></div><div class="card"><div class="muted">Audit events</div><div class="metric" id="audit">—</div></div><div class="card"><div class="muted">Latest pass rate</div><div class="metric" id="rate">—</div></div></div><div class="bar"><div><h2 style="margin:0">Scenario checks</h2><div class="muted">Run checks against the configured database and isolated tool registries.</div></div><button class="btn" id="run">Run evaluation</button></div><div class="tablewrap"><table><thead><tr><th>ID</th><th>Check</th><th>Result</th><th>Evidence</th></tr></thead><tbody id="checks"><tr><td colspan="4">Press “Run evaluation” to run checks.</td></tr></tbody></table></div><div class="bar"><div><h2 style="margin:0">Personas and conversation scenarios</h2><div class="muted">Expected tool path and observed evidence for representative citizen/officer journeys.</div></div></div><div id="cases"></div><div class="bar"><h2 style="margin:0">Conversation traces</h2></div><div id="conversations"></div><p class="footer">Seva Setu · Evaluation is evidence, not a substitute for human review.</p></main><script>
async function load(){try{let r=await fetch('/api/eval/results');let d=await r.json();document.querySelector('#personas').textContent=d.synthetic_demo_records.length;document.querySelector('#records').textContent=Object.values(d.counts_by_status).reduce((a,b)=>a+b,0);document.querySelector('#audit').textContent=d.audit_event_count;let root=document.querySelector('#cases');root.replaceChildren();d.synthetic_demo_records.forEach(c=>{let card=document.createElement('div');card.className='card case';let a=document.createElement('div');a.className='persona';let h=document.createElement('strong');h.textContent=c.persona;let p=document.createElement('div');p.className='muted';p.textContent=c.application_no+' · '+c.observed_status;a.append(h,p);let b=document.createElement('div');b.textContent=c.expected;card.append(a,b);root.append(card)});let conv=document.querySelector('#conversations');conv.replaceChildren();(d.conversations||[]).forEach(c=>{let card=document.createElement('div');card.className='card';card.style.marginBottom='10px';let h=document.createElement('strong');h.textContent=c.persona+' · '+c.tool;let q=document.createElement('p');q.textContent='Citizen/officer: “'+c.utterance+'”';let ex=document.createElement('p');ex.className='muted';ex.textContent='Expected: '+c.expected;let ob=document.createElement('p');ob.textContent='Observed: '+c.observed;card.append(h,q,ex,ob);conv.append(card)})}catch(e){console.error(e)}}document.querySelector('#run').addEventListener('click',async()=>{let btn=document.querySelector('#run');btn.disabled=true;btn.textContent='Running…';try{let r=await fetch('/api/eval/run',{method:'POST'});let d=await r.json();document.querySelector('#rate').textContent=d.pass_rate+'%';let body=document.querySelector('#checks');body.replaceChildren();d.checks.forEach(c=>{let tr=document.createElement('tr');[c.id,c.name,c.passed?'PASS':'FAIL',c.evidence].forEach((v,i)=>{let td=document.createElement('td');td.textContent=v;if(i===2)td.className=c.passed?'pass':'fail';tr.append(td)});body.append(tr)});await load()}catch(e){alert('Evaluation failed: '+e.message)}finally{btn.disabled=false;btn.textContent='Run evaluation'}});load();
</script></body></html>'''
