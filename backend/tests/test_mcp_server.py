"""End-to-end tests for the authenticated /mcp Streamable HTTP server.

Uses the official Python MCP SDK client (`streamable_http_client`) against a live
in-process ASGI uvicorn server to verify exact tool names, Bearer auth, isolation,
guardrails, and the two-step preview -> place workflow over real MCP transport.
"""

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn

from app.main import create_app

EXACT_REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_server_url():
    port = _find_free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if httpx.get(f"{url}/health", timeout=0.5).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        raise RuntimeError("Live test server did not start in time")

    yield url
    server.should_exit = True
    thread.join(timeout=5)


def _get_token(base_url: str, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = httpx.post(
        f"{base_url}/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
        timeout=10,
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _payload(call_result) -> dict:
    sc = getattr(call_result, "structuredContent", None)
    if sc is not None and not getattr(call_result, "isError", False):
        return sc
    texts = [c.text for c in (call_result.content or []) if getattr(c, "type", "") == "text"]
    raw = "\n".join(texts)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"text": raw}


@pytest.mark.asyncio
async def test_mcp_rejects_unauthenticated(live_server_url):
    async with httpx.AsyncClient() as http:
        r = await http.post(f"{live_server_url}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 401


@pytest.mark.asyncio
async def test_mcp_exact_tools_and_full_order_flow(live_server_url):
    tok = _get_token(live_server_url, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    http_client = httpx.AsyncClient(headers={"Authorization": f"Bearer {tok}"}, timeout=30.0)

    async with http_client:
        async with streamable_http_client(f"{live_server_url}/mcp", http_client=http_client) as (
            read_s,
            write_s,
            _,
        ):
            async with ClientSession(read_s, write_s) as session:
                await session.initialize()

                listed = await session.list_tools()
                tool_names = {t.name for t in listed.tools}
                assert tool_names == EXACT_REQUIRED_TOOLS

                # 1. search_restaurants
                sres = await session.call_tool("search_restaurants", {"city": "Bengaluru", "open_only": True})
                assert not sres.isError
                sdata = _payload(sres)
                assert sdata["total_found"] > 0

                # 2. get_menu on exact dataset ID R001
                mres = await session.call_tool("get_menu", {"restaurant_id": "R001"})
                assert not mres.isError
                mdata = _payload(mres)
                assert mdata["total_dishes"] == 25

                # Guardrail: veg user CANNOT add non-veg D0002 over MCP
                bad_add = await session.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1})
                assert bad_add.isError
                assert "DIET_VIOLATION" in str(_payload(bad_add))

                # 3. add_to_cart with safe veg dish D0001
                ares = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                assert not ares.isError
                assert _payload(ares)["item_count"] == 1

                # 4. view_cart
                vres = await session.call_tool("view_cart", {})
                assert not vres.isError
                assert _payload(vres)["items"][0]["dish_id"] == "D0001"

                # Guardrail: place_order MUST fail without valid confirmation ID
                bad_place = await session.call_tool("place_order", {"confirmation_id": "invalid_id"})
                assert bad_place.isError

                # 5. preview_order
                pres = await session.call_tool("preview_order", {})
                assert not pres.isError
                conf_id = _payload(pres)["confirmation_id"]
                assert conf_id.startswith("cfm_")

                # 6. place_order with real confirmation ID
                ores = await session.call_tool("place_order", {"confirmation_id": conf_id})
                assert not ores.isError
                order_id = _payload(ores)["order_id"]
                assert _payload(ores)["status"] == "PLACED"

                # 7. track_order
                tres = await session.call_tool("track_order", {"order_id": order_id})
                assert not tres.isError
                assert _payload(tres)["order_id"] == order_id

                # 8. cancel_order
                cres = await session.call_tool("cancel_order", {"order_id": order_id, "reason": "MCP test"})
                assert not cres.isError
                assert _payload(cres)["status"] == "CANCELLED"
