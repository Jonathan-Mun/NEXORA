"""Moteur agentique unifié NEXORA V4.5 (architecture OpenInterpreter / Codex)."""
from nexora_intelligence.engine.agent_loop import AgentLoop, ProgressAccounting, create_default_loop
from nexora_intelligence.engine.apply_patch import apply_patch_text
from nexora_intelligence.engine.orchestrator import ApprovalRequirement, ToolOrchestrator
from nexora_intelligence.engine.smart_files import find_files_smart, web_read_page
from nexora_intelligence.engine.tool_surface import EngineTool, ToolSurface
from nexora_intelligence.engine.unified_exec import HeadTailBuffer, UnifiedExecManager, UNIFIED_EXEC_ENV
from nexora_intelligence.engine.wire_compat import WireClient, WireResponse, WireRouter

__all__ = [
    "AgentLoop",
    "ApprovalRequirement",
    "EngineTool",
    "HeadTailBuffer",
    "ProgressAccounting",
    "ToolOrchestrator",
    "ToolSurface",
    "UNIFIED_EXEC_ENV",
    "UnifiedExecManager",
    "WireClient",
    "WireResponse",
    "WireRouter",
    "apply_patch_text",
    "create_default_loop",
    "find_files_smart",
    "web_read_page",
]
