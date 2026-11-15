"""
OrchestraAI — Model Context Protocol (MCP) Server
Bridges OrchestraAI's native OS, web, and file tools to JSON-RPC 2.0 endpoints.
"""

import json
import logging
from typing import Any, Callable, Dict

from .schemas import (
    INTERNAL_ERROR,
    JSONRPCError,
    JSONRPCRequest,
    JSONRPCResponse,
    MCP_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    MCPResource,
    MCPTool,
    ResourceContent,
    TextContent,
    ToolCallResult,
    ToolInputSchema,
)

logger = logging.getLogger("orchestra.mcp")


def _tool_volume(args: Dict[str, Any]) -> Dict[str, Any]:
    from ..tools.system_control import get_volume, set_volume
    return set_volume(int(args["level"])) if "level" in args else get_volume()


def _tool_screenshot(args: Dict[str, Any]) -> Dict[str, Any]:
    from ..tools.system_control import take_screenshot
    return take_screenshot(custom_name=args.get("custom_name"))


def _tool_web_search(args: Dict[str, Any]) -> Dict[str, Any]:
    from ..tools.web_search import execute_web_search
    return execute_web_search(query=args.get("query", ""), max_results=int(args.get("max_results", 5)))


def _tool_web_scrape(args: Dict[str, Any]) -> Dict[str, Any]:
    from ..tools.web_scraper import scrape_url
    return scrape_url(url=args.get("url", ""))


def _tool_file_read(args: Dict[str, Any]) -> Dict[str, Any]:
    file_path = str(args.get("file_path") or "").strip()
    if not file_path:
        return {"success": False, "error": "Missing required parameter: file_path"}
    from ..tools.file_manager import read_file_content
    return read_file_content(file_path, max_chars=int(args.get("max_chars", 10000)))


def _tool_pii_scrub(args: Dict[str, Any]) -> Dict[str, Any]:
    from ..pii_scrubber import pii_scrubber
    res = pii_scrubber.scrub(args.get("text", ""))
    return {
        "has_pii": res.has_pii,
        "sensitivity": res.sensitivity.value,
        "pii_count": res.pii_count,
        "scrubbed_text": res.scrubbed_text,
        "detections": res.detections,
    }


class MCPServer:
    """Model Context Protocol Server managing tool registrations, resources, and JSON-RPC 2.0 dispatch."""

    def __init__(self, name: str = "OrchestraAI-MCP", version: str = "1.0.0"):
        self.name = name
        self.version = version
        self._tools: Dict[str, MCPTool] = {}
        self._tool_handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._resources: Dict[str, MCPResource] = {}
        self._resource_handlers: Dict[str, Callable[[str], str]] = {}
        self._register_default_tools()
        self._register_default_resources()

    def register_tool(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        handler: Callable[[Dict[str, Any]], Any],
    ) -> None:
        """Register a tool with its JSON Schema and execution handler."""
        self._tools[name] = MCPTool(
            name=name,
            description=description,
            inputSchema=ToolInputSchema(
                type="object",
                properties=input_schema.get("properties", {}),
                required=input_schema.get("required", []),
            ),
        )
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
        self._resources[uri] = MCPResource(uri=uri, name=name, description=description, mimeType=mime_type)
        self._resource_handlers[uri] = handler
        logger.debug(f"Registered MCP resource: {uri}")

    def handle_request(self, request_data: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch a JSON-RPC 2.0 request to the appropriate MCP handler."""
        try:
            req = JSONRPCRequest(**request_data)
        except Exception as e:
            return JSONRPCResponse(id=request_data.get("id"), error=JSONRPCError(code=-32700, message=f"Parse error: {e}")).model_dump()

        handlers = {
            "initialize": self._handle_initialize,
            "notifications/initialized": lambda _p: {},
            "ping": lambda _p: {},
            "tools/list": lambda _p: self._handle_tools_list(),
            "tools/call": self._handle_tools_call,
            "resources/list": lambda _p: self._handle_resources_list(),
            "resources/read": self._handle_resources_read,
        }
        handler = handlers.get(req.method)
        if not handler:
            return JSONRPCResponse(id=req.id, error=JSONRPCError(code=METHOD_NOT_FOUND, message=f"Method '{req.method}' not found")).model_dump()
        try:
            return JSONRPCResponse(id=req.id, result=handler(req.params or {})).model_dump()
        except Exception as e:
            logger.error(f"Error handling MCP method '{req.method}': {e}", exc_info=True)
            return JSONRPCResponse(id=req.id, error=JSONRPCError(code=INTERNAL_ERROR, message=str(e))).model_dump()

    def _handle_initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}},
            "serverInfo": {"name": self.name, "version": self.version},
        }

    def _handle_tools_list(self) -> Dict[str, Any]:
        return {"tools": [tool.model_dump() for tool in self._tools.values()]}

    def _handle_tools_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        tool_name = params.get("name")
        if not tool_name or tool_name not in self._tools:
            return ToolCallResult(content=[TextContent(text=f"Error: Tool '{tool_name}' is not registered.")], isError=True).model_dump()
        try:
            output = self._tool_handlers[tool_name](params.get("arguments") or {})
            is_err = isinstance(output, dict) and output.get("success") is False
            output_str = json.dumps(output, indent=2, ensure_ascii=False) if isinstance(output, (dict, list)) else str(output)
            return ToolCallResult(content=[TextContent(text=output_str)], isError=is_err).model_dump()
        except Exception as e:
            return ToolCallResult(content=[TextContent(text=f"Execution error in '{tool_name}': {e}")], isError=True).model_dump()

    def _handle_resources_list(self) -> Dict[str, Any]:
        return {"resources": [res.model_dump() for res in self._resources.values()]}

    def _handle_resources_read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        uri = params.get("uri")
        if not uri or uri not in self._resources:
            raise ValueError(f"Resource with URI '{uri}' not found.")
        text = self._resource_handlers[uri](uri)
        return {"contents": [ResourceContent(uri=uri, mimeType=self._resources[uri].mimeType, text=text).model_dump()]}

    def _register_default_tools(self) -> None:
        """Register OrchestraAI's native tools as MCP tools."""
        tool_specs = (
            ("system_control_volume", "Get or set system master audio volume (level 0-100).",
             {"properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Optional volume level from 0 to 100. If omitted, returns current volume."}}}, _tool_volume),
            ("system_control_screenshot", "Capture a screenshot of the user's primary desktop display.",
             {"properties": {"custom_name": {"type": "string", "description": "Optional filename label for the captured screenshot."}}}, _tool_screenshot),
            ("web_search", "Search the live web using DuckDuckGo for up-to-date information, news, or facts.",
             {"properties": {"query": {"type": "string", "description": "The search keywords or query."}, "max_results": {"type": "integer", "default": 5, "description": "Maximum number of search results."}}, "required": ["query"]}, _tool_web_search),
            ("web_scrape", "Fetch, extract, and clean text content from a given web URL.",
             {"properties": {"url": {"type": "string", "description": "The HTTP/HTTPS web address to scrape."}}, "required": ["url"]}, _tool_web_scrape),
            ("file_read", "Read text content from a local file on the filesystem.",
             {"properties": {"file_path": {"type": "string", "description": "Absolute or relative file path to read."}}, "required": ["file_path"]}, _tool_file_read),
            ("pii_scrub_text", "Detect and mask Personally Identifiable Information (emails, phone numbers, API keys, cards) in text.",
             {"properties": {"text": {"type": "string", "description": "The raw text to inspect and scrub."}}, "required": ["text"]}, _tool_pii_scrub),
        )
        for name, desc, schema, handler in tool_specs:
            self.register_tool(name=name, description=desc, input_schema=schema, handler=handler)

    def _register_default_resources(self) -> None:
        """Register native system context resources."""
        from ..tools.system_control import get_active_window_details, get_system_info
        for uri, name, desc, fn in (
            ("system://info", "System Status & Hardware Info", "Current machine CPU, RAM, battery, and operating system metrics.", get_system_info),
            ("system://window", "Active Desktop Window", "Details of the currently focused application and window title.", get_active_window_details),
        ):
            self.register_resource(uri=uri, name=name, description=desc, handler=lambda _u, _fn=fn: json.dumps(_fn(), indent=2))


mcp_server = MCPServer()
