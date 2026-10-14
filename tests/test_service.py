import os, sys, tempfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(TMP.name) / "test.sqlite3")
os.environ["DEMO_MODE"] = "true"
os.environ["PORTAL_BASE_URL"] = "http://localhost:8000"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
import service


def setup_module():
    service.init_demo_db()


def test_scheme_info_is_grounded_in_portal_rules():
    info = service.scheme_info()
    assert info["monthly_pension_inr"] == 250
    assert info["minimum_age_years"] == 60
    assert info["service_sla_days"] == 15


def test_citizen_can_only_read_own_application():
    own = service._get_my_apps("9000000001")
    other = service._get_my_apps("9000000002")
    assert len(own) == 1 and own[0]["application_no"] == "SSP26DEMO001"
    assert len(other) == 1 and other[0]["application_no"] == "SSP26DEMO002"
    assert own[0]["application_no"] != other[0]["application_no"]


def test_withdrawal_requires_explicit_confirmation():
    import asyncio
    claims = {"sub":"citizen:9000000001","role":"citizen","scope":"citizen"}
    try:
        asyncio.run(service.run_citizen_tool("withdraw_my_pending_application", {"confirm":False}, claims))
        assert False, "expected confirmation validation error"
    except ValueError as e:
        assert "explicitly confirm" in str(e)
    assert service._get_my_apps("9000000001")[0]["status"] == "PENDING"


def test_officer_cannot_decide_non_pending_application():
    import asyncio
    claims = {"sub":"officer:demo-officer","role":"officer","scope":"officer"}
    result = asyncio.run(service.run_officer_tool("decide_application", {"application_no":"SSP26DEMO002","decision":"REJECTED","note":"Test rejection","confirm":True}, claims))
    assert result["decided"] is False
    assert service._get_my_apps("9000000002")[0]["status"] == "APPROVED"


def test_tool_surfaces_are_separate():
    citizen = {t["name"] for t in service.CITIZEN_TOOLS}
    officer = {t["name"] for t in service.OFFICER_TOOLS}
    assert "decide_application" not in citizen
    assert "get_my_application" not in officer
    assert citizen.isdisjoint(officer)


def test_rejection_requires_reason():
    import asyncio
    claims = {"sub":"officer:demo-officer","role":"officer","scope":"officer"}
    try:
        asyncio.run(service.run_officer_tool("decide_application", {"application_no":"SSP26DEMO001","decision":"REJECTED","note":"no","confirm":True}, claims))
        assert False, "expected reason validation error"
    except ValueError as e:
        assert "reason" in str(e)
    assert service._get_my_apps("9000000001")[0]["status"] == "PENDING"


def test_mcp_citizen_endpoint_exposes_only_citizen_tools():
    from fastapi.testclient import TestClient
    with TestClient(service.app) as client:
        response = client.post('/mcp/citizen', headers={'Authorization':'Bearer demo-citizen:9000000001'}, json={
            'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}
        })
        assert response.status_code == 200
        names = {t['name'] for t in response.json()['result']['tools']}
        assert 'get_my_application' in names
        assert 'decide_application' not in names


def test_officer_endpoint_rejects_citizen_token():
    from fastapi.testclient import TestClient
    with TestClient(service.app) as client:
        response = client.post('/mcp/officer', headers={'Authorization':'Bearer demo-citizen:9000000001'}, json={
            'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}
        })
        assert response.status_code == 403


def test_eval_suite_is_read_only_and_reports_pass_rate():
    from fastapi.testclient import TestClient
    with TestClient(service.app) as client:
        response = client.post('/api/eval/run')
        assert response.status_code == 200
        body = response.json()
        assert body['total'] >= 8
        assert body['pass_rate'] == 100.0
        assert body['mutated_database'] is False


def test_external_report_endpoint_is_safe_when_no_report_exists():
    from fastapi.testclient import TestClient
    from pathlib import Path
    old = service.REPORT_DIR
    service.REPORT_DIR = Path(TMP.name) / 'missing-reports'
    try:
        with TestClient(service.app) as client:
            response = client.get('/api/eval/external-report')
            assert response.status_code == 200
            assert response.json()['available'] is False
    finally:
        service.REPORT_DIR = old
