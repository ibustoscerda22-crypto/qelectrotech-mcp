"""Errores previstos: su mensaje llega al cliente MCP (ToolError) en vez de un error genérico."""

try:
    from mcp.server.mcpserver.exceptions import ToolError as _Base
except ImportError:  # pragma: no cover - permite usar el módulo sin el SDK MCP
    _Base = ValueError


class QetError(_Base):
    pass
