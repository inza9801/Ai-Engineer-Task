from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class DocumentOut(BaseModel):
    id: str = Field(alias="_id")
    filename: str
    file_type: str
    size_bytes: int
    status: Literal["queued", "processing", "completed", "failed", "manual_review"]
    validation_status: Literal["pending_review", "requires_review", "approved"] = "pending_review"
    created_at: datetime
