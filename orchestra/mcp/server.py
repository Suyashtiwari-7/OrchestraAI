"""
OrchestraAI — Model Context Protocol (MCP) Server
====================================================
Standard MCP Server implementation adhering to the Linux Foundation / Anthropic
Model Context Protocol specification.

Bridges OrchestraAI's native OS capabilities, web utilities, and file tools
into standardized JSON-RPC 2.0 tool execution endpoints. Any MCP-compatible
host (Claude Desktop, Cursor, external agents, or DARKI itself) can discover
and execute these tools with zero custom glue code.
"""

import json
import logging
import platform
from typing import Any, Callable, Dict, List, Optional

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
    METHOD_NOT_FOUND,
    INVALID_PARAMS,
    INTERNAL_ERROR,
)

logger = logging.getLogger("orchestra.mcp")


class MCPServer:
    """
    Model Context Protocol Server for OrchestraAI / DARKI.
    Manages tool registrations, resource providers, and JSON-RPC 2.0 dispatching.
    """

    def __init__(self, name: str = "OrchestraAI-MCP", version: str = "1.0.0"):
        self.name = name
        self.version = version
        self._tools: Dict[str, MCPTool] = {}
        self._tool_handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._resources: Dict[str, MCPResource] = {}
        self._resource_handlers: Dict[str, Callable[[str], str]] = {}

        # Register default suite of native tools and resources
        self._register_default_tools()
        self._register_default_resources()

    # ============================================
    # Tool Registration API
    # ============================================
    def register_tool(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        handler: Callable[[Dict[str, Any]], Any],
    ) -> None:
        """Register a tool with its JSON Schema and execution handler."""
        tool = MCPTool(
            name=name,
            description=description,
            inputSchema=ToolInputSchema(
                type="object",
                properties=input_schema.get("properties", {}),
                required=input_schema.get("required", []),
            ),
        )
        self._tools[name] = tool
        self._tool_handlers[name] = handler
        logger.debug(f"Registered MCP tool: {name}")

    def register_resource(
        self,
        uri: str,
        name: str,
        description: str,
        handler: Callable[[str], str],
        mime_type: str = "application/json",
    ) -> None:
        """Register a URI-addressable resource provider."""
        resource = MCPResource(
            uri=uri,
            name=name,
            description=description,
            mimeType=mime_type,
        )
        self._resources[uri] = resource
        self._resource_handlers[uri] = handler
        logger.debug(f"Registered MCP resource: {uri}")

    # ============================================
    # JSON-RPC 2.0 Dispatcher
    # ============================================
    def handle_request(self, request_data: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch a JSON-RPC 2.0 request to the appropriate MCP handler."""
        try:
            req = JSONRPCRequest(**request_data)
        except Exception as e:
            return JSONRPCResponse(
                id=request_data.get("id"),
                error=JSONRPCError(code=-32700, message=f"Parse error: {e}"),
            ).model_dump()

        req_id = req.id
        method = req.method
        params = req.params or {}

        try:
            if method == "initialize":
                result = self._handle_initialize(params)
            elif method == "tools/list":
                result = self._handle_tools_list()
            elif method == "tools/call":
                result = self._handle_tools_call(params)
            elif method == "resources/list":
                result = self._handle_resources_list()
            elif method == "resources/read":
                result = self._handle_resources_read(params)
            elif method == "ping":
                result = {}
            else:
                return JSONRPCResponse(
                    id=req_id,
                    error=JSONRPCError(code=METHOD_NOT_FOUND, message=f"Method '{method}' not found"),
                ).model_dump()

            return JSONRPCResponse(id=req_id, result=result).model_dump()

        except Exception as e:
            logger.error(f"Error handling MCP method '{method}': {e}", exc_info=True)
            return JSONRPCResponse(
                id=req_id,
                error=JSONRPCError(code=INTERNAL_ERROR, message=str(e)),
            ).model_dump()

    # ============================================
    # Handlers for Standard MCP Methods
    # ============================================
    def _handle_initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle initialize capability negotiation."""
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {
                "name": self.name,
                "version": self.version,
            },
        }

    def _handle_tools_list(self) -> Dict[str, Any]:
        """Return all registered tools adhering to MCP tools/list."""
        return {"tools": [tool.model_dump() for tool in self._tools.values()]}

    def _handle_tools_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool adhering to MCP tools/call."""
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}

        if not tool_name or tool_name not in self._tools:
            return ToolCallResult(
                content=[TextContent(text=f"Error: Tool '{tool_name}' is not registered.")],
                isError=True,
            ).model_dump()

        handler = self._tool_handlers[tool_name]
        try:
            output = handler(arguments)
            if isinstance(output, dict) or isinstance(output, list):
                output_str = json.dumps(output, indent=2, ensure_ascii=False)
            else:
                output_str = str(output)

            return ToolCallResult(
                content=[TextContent(text=output_str)],
                isError=False,
            ).model_dump()
        except Exception as e:
            return ToolCallResult(
                content=[TextContent(text=f"Execution error in '{tool_name}': {e}")],
                isError=True,
            ).model_dump()

    def _handle_resources_list(self) -> Dict[str, Any]:
        """Return all available resources."""
        return {"resources": [res.model_dump() for res in self._resources.values()]}

    def _handle_resources_read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Read content from an addressable URI resource."""
        uri = params.get("uri")
        if not uri or uri not in self._resources:
            raise ValueError(f"Resource with URI '{uri}' not found.")

        handler = self._resource_handlers[uri]
        text_content = handler(uri)
        return {
            "contents": [
                ResourceContent(
                    uri=uri,
                    mimeType=self._resources[uri].mimeType,
                    text=text_content,
                ).model_dump()
            ]
        }

    # ============================================
    # Default Tool Suite (Desktop, Web & Privacy)
    # ============================================
    def _register_default_tools(self) -> None:
        """Register OrchestraAI's native tools as MCP tools."""

        # 1. System Volume Control
        def _volume_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from ..tools.system_control import set_volume, get_volume
            if "level" in args:
                return set_volume(int(args["level"]))
            return get_volume()

        self.register_tool(
            name="system_control_volume",
            description="Get or set system master audio volume (level 0-100).",
            input_schema={
                "properties": {
                    "level": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "Optional volume level from 0 to 100. If omitted, returns current volume.",
                    }
                }
            },
            handler=_volume_handler,
        )

        # 2. System Screenshot
        def _screenshot_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from ..tools.system_control import take_screenshot
            return take_screenshot(custom_name=args.get("custom_name"))

        self.register_tool(
            name="system_control_screenshot",
            description="Capture a screenshot of the user's primary desktop display.",
            input_schema={
                "properties": {
                    "custom_name": {
                        "type": "string",
                        "description": "Optional filename label for the captured screenshot.",
                    }
                }
            },
            handler=_screenshot_handler,
        )

        # 3. Web Search (DuckDuckGo)
        def _web_search_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from ..tools.web_search import execute_web_search
            query = args.get("query", "")
            max_res = int(args.get("max_results", 5))
            return execute_web_search(query=query, max_results=max_res)

        self.register_tool(
            name="web_search",
            description="Search the live web using DuckDuckGo for up-to-date information, news, or facts.",
            input_schema={
                "properties": {
                    "query": {"type": "string", "description": "The search keywords or query."},
                    "max_results": {"type": "integer", "default": 5, "description": "Maximum number of search results."},
                },
                "required": ["query"],
            },
            handler=_web_search_handler,
        )

        # 4. Web Scraper
        def _web_scrape_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from ..tools.web_scraper import scrape_url
            url = args.get("url", "")
            return scrape_url(url=url)

        self.register_tool(
            name="web_scrape",
            description="Fetch, extract, and clean text content from a given web URL.",
            input_schema={
                "properties": {
                    "url": {"type": "string", "description": "The HTTP/HTTPS web address to scrape."},
                },
                "required": ["url"],
            },
            handler=_web_scrape_handler,
        )

        # 5. File Read (Local Sandbox)
        def _file_read_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from pathlib import Path
            file_path = Path(args.get("file_path", ""))
            if not file_path.exists():
                return {"success": False, "error": f"File not found: {file_path}"}
            content = file_path.read_text(encoding="utf-8", errors="replace")
            return {"success": True, "file_path": str(file_path), "content": content[:10000]}

        self.register_tool(
            name="file_read",
            description="Read text content from a local file on the filesystem.",
            input_schema={
                "properties": {
                    "file_path": {"type": "string", "description": "Absolute or relative file path to read."},
                },
                "required": ["file_path"],
            },
            handler=_file_read_handler,
        )

        # 6. PII Masking & Privacy Scrubber Tool
        def _pii_scrub_handler(args: Dict[str, Any]) -> Dict[str, Any]:
            from ..pii_scrubber import pii_scrubber
            text = args.get("text", "")
            res = pii_scrubber.scrub(text)
            return {
                "has_pii": res.has_pii,
                "sensitivity": res.sensitivity.value,
                "pii_count": res.pii_count,
                "scrubbed_text": res.scrubbed_text,
                "detections": res.detections,
            }

        self.register_tool(
            name="pii_scrub_text",
            description="Detect and mask Personally Identifiable Information (emails, phone numbers, API keys, cards) in text.",
            input_schema={
                "properties": {
                    "text": {"type": "string", "description": "The raw text to inspect and scrub."},
                },
                "required": ["text"],
            },
            handler=_pii_scrub_handler,
        )

    # ============================================
    # Default Resources Suite
    # ============================================
    def _register_default_resources(self) -> None:
        """Register native system context resources."""

        # 1. System Info Resource
        def _system_info_resource(uri: str) -> str:
            from ..tools.system_control import get_system_info
            info = get_system_info()
            return json.dumps(info, indent=2)

        self.register_resource(
            uri="system://info",
            name="System Status & Hardware Info",
            description="Current machine CPU, RAM, battery, and operating system metrics.",
            handler=_system_info_resource,
        )

        # 2. Active Window Resource
        def _active_window_resource(uri: str) -> str:
            from ..tools.system_control import get_active_window_details
            details = get_active_window_details()
            return json.dumps(details, indent=2)

        self.register_resource(
            uri="system://window",
            name="Active Desktop Window",
            description="Details of the currently focused application and window title.",
            handler=_active_window_resource,
        )


# Global singleton instance
mcp_server = MCPServer()
