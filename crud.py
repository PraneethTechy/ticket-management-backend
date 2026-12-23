"""Database CRUD operations for tickets and dashboard statistics."""

from typing import List, Optional
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

import models
import schemas


def get_tickets(
    db: Session,
    search: Optional[str] = None,
    status: Optional[str] = None,
) -> List[models.Ticket]:
    """Fetch tickets ordered newest-first, with optional search and status filtering."""
    query = db.query(models.Ticket)

    if status and status != "All":
        query = query.filter(models.Ticket.status == status)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                models.Ticket.title.ilike(pattern),
                models.Ticket.description.ilike(pattern),
            )
        )

    return query.order_by(models.Ticket.created_at.desc(), models.Ticket.id.desc()).all()


def get_ticket(db: Session, ticket_id: int) -> Optional[models.Ticket]:
    """Fetch a single ticket by its primary key ID."""
    return db.query(models.Ticket).filter(models.Ticket.id == ticket_id).first()


def create_ticket(
    db: Session,
    ticket_data: schemas.TicketCreate,
    filename: Optional[str] = None,
    file_path: Optional[str] = None,
) -> models.Ticket:
    """Insert a new ticket record into SQLite."""
    db_ticket = models.Ticket(
        title=ticket_data.title.strip(),
        description=ticket_data.description.strip(),
        priority=ticket_data.priority.value,
        status=ticket_data.status.value,
        filename=filename,
        file_path=file_path,
    )
    db.add(db_ticket)
    db.commit()
    db.refresh(db_ticket)
    return db_ticket


def update_ticket(
    db: Session,
    db_ticket: models.Ticket,
    ticket_data: schemas.TicketUpdate,
    filename: Optional[str] = None,
    file_path: Optional[str] = None,
    replace_file: bool = False,
) -> models.Ticket:
    """Update ticket fields and optionally replace its attachment metadata."""
    if ticket_data.title is not None:
        db_ticket.title = ticket_data.title.strip()
    if ticket_data.description is not None:
        db_ticket.description = ticket_data.description.strip()
    if ticket_data.priority is not None:
        db_ticket.priority = ticket_data.priority.value
    if ticket_data.status is not None:
        db_ticket.status = ticket_data.status.value

    if replace_file:
        db_ticket.filename = filename
        db_ticket.file_path = file_path

    db.commit()
    db.refresh(db_ticket)
    return db_ticket


def remove_ticket_attachment(db: Session, db_ticket: models.Ticket) -> models.Ticket:
    """Clear attachment metadata from a ticket record."""
    db_ticket.filename = None
    db_ticket.file_path = None
    db.commit()
    db.refresh(db_ticket)
    return db_ticket


def delete_ticket(db: Session, db_ticket: models.Ticket) -> None:
    """Delete a ticket record from SQLite."""
    db.delete(db_ticket)
    db.commit()


def get_dashboard_stats(db: Session) -> schemas.DashboardStats:
    """Compute total, open, in-progress, and completed ticket counts."""
    rows = (
        db.query(models.Ticket.status, func.count(models.Ticket.id))
        .group_by(models.Ticket.status)
        .all()
    )
    counts = {status_name: count for status_name, count in rows}

    open_count = counts.get(schemas.StatusEnum.OPEN.value, 0)
    in_progress_count = counts.get(schemas.StatusEnum.IN_PROGRESS.value, 0)
    completed_count = counts.get(schemas.StatusEnum.COMPLETED.value, 0)
    total_count = open_count + in_progress_count + completed_count

    return schemas.DashboardStats(
        total_tickets=total_count,
        open_tickets=open_count,
        in_progress_tickets=in_progress_count,
        completed_tickets=completed_count,
    )
