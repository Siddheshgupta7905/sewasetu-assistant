"""Smoke-test the two Streamable HTTP MCP endpoints using the official MCP SDK.

Install agent/requirements.txt and `pip install mcp` first. Run against local DEMO_MODE
only or a deployment with portal-issued OAuth access tokens supplied in environment.
"""
import asyncio, os
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = os.getenv("SEVASETU_AGENT_URL", "http://localhost:8080")
CITIZEN_TOKEN = os.getenv("SEVASETU_CITIZEN_TOKEN", "demo-citizen:9000000001")
OFFICER_TOKEN = os.getenv("SEVASETU_OFFICER_TOKEN", "demo-officer")

async def main():
    citizen_url = BASE.rstrip("/") + "/mcp/citizen"
    officer_url = BASE.rstrip("/") + "/mcp/officer"
    async with streamablehttp_client(citizen_url, headers={"Authorization": f"Bearer {CITIZEN_TOKEN}"}) as (cr, cw, _):
        async with ClientSession(cr, cw) as citizen:
            await citizen.initialize()
            citizen_tools = {t.name for t in (await citizen.list_tools()).tools}
            assert "get_my_application" in citizen_tools
            assert "decide_application" not in citizen_tools
            status = await citizen.call_tool("get_my_application", {})
            print("Citizen tools:", sorted(citizen_tools))
            print("Citizen status result:", status.content[0].text if status.content else "<no text>")
    async with streamablehttp_client(officer_url, headers={"Authorization": f"Bearer {OFFICER_TOKEN}"}) as (or_, ow, _):
        async with ClientSession(or_, ow) as officer:
            await officer.initialize()
            officer_tools = {t.name for t in (await officer.list_tools()).tools}
            assert "decide_application" in officer_tools
            assert "get_my_application" not in officer_tools
            queue = await officer.call_tool("get_queue_summary", {})
            print("Officer tools:", sorted(officer_tools))
            print("Officer queue result:", queue.content[0].text if queue.content else "<no text>")
    print("PASS: citizen/officer tool surfaces are separate and core read tools respond.")

if __name__ == "__main__": asyncio.run(main())
