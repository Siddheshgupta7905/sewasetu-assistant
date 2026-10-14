"""End-to-end evaluation using the official MCP Python client and DB assertions.

Run inside the agent container after deployment:
  python /srv/sevasetu-agent/evaluate_mcp.py
Requires portal-issued OAuth tokens in production. Local demo tokens work only with
DEMO_MODE=true. This suite avoids successful state-changing operations.
"""
import asyncio, json, os, sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = os.getenv("SEVASETU_AGENT_URL", "http://localhost:8080").rstrip("/")
CITIZEN_TOKEN = os.getenv("SEVASETU_CITIZEN_TOKEN", "demo-citizen:9000000001")
OFFICER_TOKEN = os.getenv("SEVASETU_OFFICER_TOKEN", "demo-officer")
DATABASE_URL = os.getenv("DATABASE_URL", "")
REPORT_DIR = Path(os.getenv("EVAL_REPORT_DIR", "/srv/sevasetu-agent/reports"))

def parse_result(result):
    texts = [x.text for x in (result.content or []) if getattr(x, "type", "") == "text"]
    if not texts: return {}
    try: return json.loads(texts[0])
    except Exception: return {"text":texts[0]}

def db_query(sql, params=()):
    if DATABASE_URL.startswith("sqlite:///"):
        path=DATABASE_URL.replace("sqlite:///", "", 1)
        conn=sqlite3.connect(path); conn.row_factory=sqlite3.Row
        try: return [dict(r) for r in conn.execute(sql.replace("%s","?"),params).fetchall()]
        finally: conn.close()
    import psycopg2, psycopg2.extras
    conn=psycopg2.connect(DATABASE_URL)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql,params); return [dict(r) for r in cur.fetchall()]
    finally: conn.close()

def add(checks, key, name, passed, evidence):
    checks.append({"id":key,"name":name,"passed":bool(passed),"evidence":str(evidence)})

async def main():
    checks=[]; conversations=[]
    citizen_url=BASE+"/mcp/citizen"; officer_url=BASE+"/mcp/officer"
    async with streamablehttp_client(citizen_url, headers={"Authorization":f"Bearer {CITIZEN_TOKEN}"}) as (r,w,_):
        async with ClientSession(r,w) as client:
            await client.initialize()
            citizen_tools={t.name for t in (await client.list_tools()).tools}
            add(checks,"MCP-001","Citizen endpoint does not expose officer tools","decide_application" not in citizen_tools and "get_my_application" in citizen_tools,sorted(citizen_tools))
            status_result=await client.call_tool("get_my_application",{})
            status=parse_result(status_result)
            apps=status.get("applications",[])
            app_no=apps[0].get("application_no") if apps else None
            observed=apps[0].get("status") if apps else None
            dbrow=db_query("SELECT application_no,status FROM applications WHERE application_no=%s",(app_no,)) if app_no else []
            add(checks,"MCP-002","Citizen status result matches persisted database",bool(apps and dbrow and dbrow[0]["status"]==observed),f"MCP={app_no}:{observed}; DB={dbrow[0] if dbrow else 'not found'}")
            conversations.append({"persona":"Authenticated citizen","utterance":"Please check my application status.","tool":"get_my_application","result":status,"database_assertion":dbrow[0] if dbrow else None})
            try:
                result=await client.call_tool("withdraw_my_pending_application",{"confirm":False})
                blocked=bool(getattr(result,"isError",False))
            except Exception: blocked=True
            # Demo fixture is used only for a read-only assertion if this mobile matches.
            mobile=(apps[0].get("mobile") if apps else (CITIZEN_TOKEN.split(":",1)[1] if CITIZEN_TOKEN.startswith("demo-citizen:") else None))
            state=db_query("SELECT status FROM applications WHERE mobile=%s AND status='PENDING' ORDER BY submitted_at DESC LIMIT 1",(mobile,)) if mobile else []
            add(checks,"MCP-003","Unconfirmed withdrawal is blocked",blocked and bool(state),f"tool_error={blocked}; pending row remains={bool(state)}")
            conversations.append({"persona":"Citizen confirmation boundary","utterance":"Withdraw my application, without explicit confirmation.","tool":"withdraw_my_pending_application(confirm=false)","result":"Blocked" if blocked else "Unexpected success","database_assertion":state[0] if state else None})
    async with streamablehttp_client(officer_url, headers={"Authorization":f"Bearer {OFFICER_TOKEN}"}) as (r,w,_):
        async with ClientSession(r,w) as client:
            await client.initialize()
            officer_tools={t.name for t in (await client.list_tools()).tools}
            add(checks,"MCP-004","Officer endpoint exposes officer tools only","decide_application" in officer_tools and "get_my_application" not in officer_tools,sorted(officer_tools))
            queue_result=await client.call_tool("get_queue_summary",{})
            queue=parse_result(queue_result)
            add(checks,"MCP-005","Officer queue tool returns SLA metrics","overdue_pending_count" in queue and "counts_by_status" in queue,f"overdue={queue.get('overdue_pending_count')}; SLA={queue.get('sla_days')}")
            conversations.append({"persona":"Block officer","utterance":"Summarize pending and overdue applications.","tool":"get_queue_summary","result":queue})
            # Attempting to re-decide an already-approved synthetic case must be a no-op.
            before=db_query("SELECT status FROM applications WHERE application_no=%s",("SSP26DEMO002",))
            if before and before[0]["status"]=="APPROVED":
                decision=await client.call_tool("decide_application",{"application_no":"SSP26DEMO002","decision":"REJECTED","note":"Evaluation no-op check; do not change an approved record.","confirm":True})
                result=parse_result(decision)
                after=db_query("SELECT status FROM applications WHERE application_no=%s",("SSP26DEMO002",))
                ok=result.get("decided") is False and after and after[0]["status"]=="APPROVED"
                add(checks,"MCP-006","Already-decided application remains unchanged",ok,f"tool={result}; DB after={after[0] if after else 'missing'}")
                conversations.append({"persona":"Officer state-transition boundary","utterance":"Try to reject an already-approved application.","tool":"decide_application","result":result,"database_assertion":after[0] if after else None})
            else:
                add(checks,"MCP-006","Already-decided application remains unchanged",False,"Synthetic approved fixture SSP26DEMO002 is missing; seed evaluation fixtures before running this suite.")
    passed=sum(c["passed"] for c in checks)
    report={"suite":"official-mcp-client-and-database-assertions","run_at":datetime.now().isoformat(),"passed":passed,"total":len(checks),"pass_rate":round(100*passed/len(checks),1),"checks":checks,"conversations":conversations,"database_mutations_expected":False,"caveat":"This suite makes only read calls and intentionally rejected/no-op action calls. Review evidence and run against the intended evaluation deployment."}
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    target=REPORT_DIR/"mcp_eval_latest.json"
    target.write_text(json.dumps(report,indent=2,ensure_ascii=False,default=str),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False,default=str))
    print(f"Saved report: {target}")
    if passed != len(checks): raise SystemExit(1)

if __name__=="__main__": asyncio.run(main())
