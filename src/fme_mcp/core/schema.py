"""Standard schema models and envelopes for tool responses."""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from pydantic import BaseModel, Field

from fme_mcp.security.redaction import redaction_engine


class MCPToolResponse(BaseModel):
    """Standardised envelope for all MCP tool outputs."""

    success: bool = Field(description="Indicates whether the tool operation succeeded")
    timestamp: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(),
        description="ISO 8601 UTC timestamp of execution",
    )
    duration_seconds: float | None = Field(
        default=None, description="Execution duration in seconds"
    )
    data: Any = Field(default=None, description="Primary result payload")
    warnings: list[str] = Field(default_factory=list, description="Non-fatal warnings encountered")
    audit_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Trace identifier for audit logs",
    )
    error: dict[str, Any] | None = Field(
        default=None, description="Error information if success is false"
    )

    def to_dict(self) -> dict[str, Any]:
        """Convert response to redacted dictionary with strict typing."""
        dumped = self.model_dump()
        dumped["data"] = redaction_engine.redact_data(dumped.get("data"))
        dumped["warnings"] = [
            redaction_engine.redact_text(str(w)) for w in dumped.get("warnings", [])
        ]
        if dumped.get("error") is not None:
            dumped["error"] = redaction_engine.redact_data(dumped["error"])
        return dumped
