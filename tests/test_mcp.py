"""
Unit tests for OrchestraAI Model Context Protocol (MCP) Server
================================================================
Verifies compliance with the open Model Context Protocol standard
(version 2024-11-05), JSON-RPC 2.0 dispatching, tool calls, and resources.
"""

import json
import pytest
from orchestra.mcp import MCPServer, mcp_server, MCP_PROTOCOL_VERSION


def test_mcp_initialize():
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "TestClient", "version": "1.0.0"},
        },
    }
    resp = mcp_server.handle_request(req)
    assert resp["jsonrpc"] == "2.0"
    assert resp["id"] == 1
    assert "result" in resp
    res = resp["result"]
    assert res["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert res["serverInfo"]["name"] == "OrchestraAI-MCP"
    assert "tools" in res["capabilities"]


def test_mcp_tools_list():
    req = {
        "jsonrpc": "2.0",
        "id": "list-1",
        "method": "tools/list",
        "params": {},
    }
    resp = mcp_server.handle_request(req)
    assert resp["id"] == "list-1"
    assert "result" in resp
    tools = resp["result"]["tools"]
    assert isinstance(tools, list)
    assert len(tools) >= 5

    tool_names = [t["name"] for t in tools]
    assert "pii_scrub_text" in tool_names
    assert "system_control_volume" in tool_names
    assert "web_search" in tool_names
    assert "web_scrape" in tool_names

    # Check tool JSON Schema adherence
    for t in tools:
        assert "name" in t
        assert "description" in t
        assert "inputSchema" in t
        assert t["inputSchema"]["type"] == "object"


def test_mcp_tools_call_pii_scrub():
    req = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "pii_scrub_text",
            "arguments": {
                "text": "Please reach out to rahul.gupta@example.com for the code."
            },
        },
    }
    resp = mcp_server.handle_request(req)
    assert resp["id"] == 42
    result = resp["result"]
    assert result["isError"] is False
    content = result["content"][0]["text"]
    parsed = json.loads(content)
    assert parsed["has_pii"] is True
    assert "[EMAIL_1]" in parsed["scrubbed_text"]


def test_mcp_tools_call_unregistered():
    req = {
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {
            "name": "non_existent_tool_xyz",
            "arguments": {},
        },
    }
    resp = mcp_server.handle_request(req)
    assert resp["result"]["isError"] is True
    assert "not registered" in resp["result"]["content"][0]["text"]


def test_mcp_resources_list_and_read():
    # List resources
    list_req = {
        "jsonrpc": "2.0",
        "id": 101,
        "method": "resources/list",
        "params": {},
    }
    list_resp = mcp_server.handle_request(list_req)
    resources = list_resp["result"]["resources"]
    assert len(resources) >= 2
    uris = [r["uri"] for r in resources]
    assert "system://info" in uris
    assert "system://window" in uris

    # Read system://info resource
    read_req = {
        "jsonrpc": "2.0",
        "id": 102,
        "method": "resources/read",
        "params": {"uri": "system://info"},
    }
    read_resp = mcp_server.handle_request(read_req)
    assert "contents" in read_resp["result"]
    item = read_resp["result"]["contents"][0]
    assert item["uri"] == "system://info"
    assert "text" in item


def test_mcp_method_not_found():
    req = {
        "jsonrpc": "2.0",
        "id": 404,
        "method": "invalid/unknown/method",
        "params": {},
    }
    resp = mcp_server.handle_request(req)
    assert "error" in resp
    assert resp["error"]["code"] == -32601
