"""
OrchestraAI — Model Context Protocol (MCP) Package
=====================================================
Exports standard MCP server, tools, and schemas adhering to
the open Model Context Protocol specification.
"""

from .schemas import (
    MCPTool,
    ToolInputSchema,
    ToolCallResult,
    TextContent,
    MCPResource,
    ResourceContent,
    JSONRPCRequest,
    JSONRPCResponse,
    JSONRPCError,
    MCP_PROTOCOL_VERSION,
)
from .server import MCPServer, mcp_server

__all__ = [
    "MCPServer",
    "mcp_server",
    "MCPTool",
    "ToolInputSchema",
    "ToolCallResult",
    "TextContent",
    "MCPResource",
    "ResourceContent",
    "JSONRPCRequest",
    "JSONRPCResponse",
    "JSONRPCError",
    "MCP_PROTOCOL_VERSION",
]
