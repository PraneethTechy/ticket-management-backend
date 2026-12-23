"""Pydantic schemas for request validation and response serialization."""

from datetime import datetime
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class PriorityEnum(str, Enum):
    """Allowed ticket priority levels."""

    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"


class StatusEnum(str, Enum):
    """Allowed ticket workflow statuses."""

    OPEN = "Open"
    IN_PROGRESS = "In Progress"
    COMPLETED = "Completed"


class TicketBase(BaseModel):
    """Shared ticket fields used for validation."""

    title: str = Field(..., min_length=1, max_length=200, description="Short summary of the ticket")
    description: str = Field(..., min_length=1, description="Detailed description of the issue or task")
    priority: PriorityEnum = Field(default=PriorityEnum.MEDIUM, description="Ticket priority")
    status: StatusEnum = Field(default=StatusEnum.OPEN, description="Current ticket status")


class TicketCreate(TicketBase):
    """Schema for creating a new ticket."""

    pass


class TicketUpdate(BaseModel):
    """Schema for updating an existing ticket."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, min_length=1)
    priority: Optional[PriorityEnum] = None
    status: Optional[StatusEnum] = None


class TicketResponse(BaseModel):
    """Schema returned to clients when reading ticket records."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    priority: str
    status: str
    filename: Optional[str] = None
    file_path: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class DashboardStats(BaseModel):
    """Summary counts displayed on the dashboard."""

    total_tickets: int
    open_tickets: int
    in_progress_tickets: int
    completed_tickets: int


class MessageResponse(BaseModel):
    """Simple confirmation message response."""

    message: str
