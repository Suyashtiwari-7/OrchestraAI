"""
OrchestraAI — Model Context Protocol (MCP) Schemas
=====================================================
Defines JSON-RPC 2.0 schemas and data structures adhering to the
Model Context Protocol (MCP) specification (version 2024-11-05).

Provides standard representations for:
  • MCP Tools (name, description, inputSchema)
  • MCP Resources (uri, name, mimeType, description)
  • MCP JSON-RPC Request / Response messages
  • Tool Call Arguments & Results
"""

from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field

# MCP Protocol Version
MCP_PROTOCOL_VERSION = "2024-11-05"


# ============================================
# Tool Definitions
# ============================================
class ToolInputSchema(BaseModel):
    """JSON Schema defining the expected parameters for an MCP tool."""
    type: str = "object"
    properties: Dict[str, Any] = Field(default_factory=dict)
    required: List[str] = Field(default_factory=list)


class MCPTool(BaseModel):
    """Definition of an executable tool in the MCP specification."""
    name: str
    description: str
    inputSchema: ToolInputSchema


class TextContent(BaseModel):
    """Text content block returned from tool execution."""
    type: str = "text"
    text: str


class ToolCallResult(BaseModel):
    """Result returned from an MCP tools/call execution."""
    content: List[TextContent] = Field(default_factory=list)
    isError: bool = False


# ============================================
# Resource Definitions
# ============================================
class MCPResource(BaseModel):
    """Definition of a URI-addressable resource in the MCP specification."""
    uri: str
    name: str
    description: Optional[str] = None
    mimeType: Optional[str] = "application/json"


class ResourceContent(BaseModel):
    """Content block returned from reading an MCP resource."""
    uri: str
    mimeType: Optional[str] = "application/json"
    text: str


# ============================================
# JSON-RPC 2.0 Wire Protocol
# ============================================
class JSONRPCRequest(BaseModel):
    """Incoming JSON-RPC 2.0 request."""
    jsonrpc: str = "2.0"
    id: Optional[Union[int, str]] = None
    method: str
    params: Optional[Dict[str, Any]] = Field(default_factory=dict)


class JSONRPCError(BaseModel):
    """Standard JSON-RPC 2.0 error object."""
    code: int
    message: str
    data: Optional[Any] = None


class JSONRPCResponse(BaseModel):
    """Outgoing JSON-RPC 2.0 response."""
    jsonrpc: str = "2.0"
    id: Optional[Union[int, str]] = None
    result: Optional[Any] = None
    error: Optional[JSONRPCError] = None


# Standard JSON-RPC Error Codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
