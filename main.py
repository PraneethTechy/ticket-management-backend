"""FastAPI application entry point for Ticket Management & File Storage."""

import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import crud
import models
import schemas
from database import engine, get_db

# Load environment variables from .env if present
load_dotenv()

logger = logging.getLogger("uvicorn.error")

# File storage configuration
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = (BASE_DIR / os.getenv("UPLOAD_DIR", "uploads")).resolve()
MAX_UPLOAD_SIZE_MB = int(os.getenv("MAX_UPLOAD_SIZE_MB", "10"))
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".txt"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Verify MySQL connectivity, create tables, and ensure local uploads folder exists."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        models.Base.metadata.create_all(bind=engine)
    except SQLAlchemyError as exc:
        logger.error("Failed to connect to MySQL database or initialize tables: %s", exc)
        raise RuntimeError("Database initialization failed. Check DATABASE_URL and MySQL connectivity.") from exc
    yield


app = FastAPI(
    title="Ticket Management & File Storage API",
    description="Beginner-friendly REST API for managing support tickets and local file attachments.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(_request: Request, exc: SQLAlchemyError):
    """Return a clean 503 response on database errors without leaking credentials."""
    logger.error("Database operation failed: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Database service error. Please try again later."},
    )

# Enable CORS so the React frontend can communicate with FastAPI
raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
allowed_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def sanitize_filename(raw_filename: str) -> str:
    """Strip directory components and unsafe characters to prevent path traversal."""
    basename = Path(raw_filename or "").name
    # Keep only letters, numbers, dots, hyphens, and underscores
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", basename).lstrip(".")
    return cleaned or "attachment"


def resolve_safe_upload_path(stored_path: str) -> Path:
    """Resolve a stored file path and ensure it stays strictly inside UPLOAD_DIR."""
    candidate = Path(stored_path)
    if not candidate.is_absolute():
        candidate = (BASE_DIR / candidate).resolve()
    else:
        candidate = candidate.resolve()

    if UPLOAD_DIR not in candidate.parents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file path.",
        )
    return candidate


def delete_file_from_disk(stored_path: Optional[str]) -> None:
    """Safely remove an uploaded file from local storage if it exists."""
    if not stored_path:
        return
    try:
        target = resolve_safe_upload_path(stored_path)
        if target.is_file():
            target.unlink()
    except HTTPException:
        # Ignore malformed paths during cleanup so DB deletion is not blocked
        pass


async def validate_and_save_upload(upload_file: UploadFile) -> tuple[str, str]:
    """Validate file extension and size, then save it safely inside backend/uploads/."""
    safe_name = sanitize_filename(upload_file.filename or "")
    ext = Path(safe_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        allowed_list = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext or 'unknown'}'. Allowed types: {allowed_list}",
        )

    # Read file in chunks to enforce the 10 MB limit without loading huge files into memory
    chunks: list[bytes] = []
    total_bytes = 0
    chunk_size = 1024 * 1024  # 1 MB

    while True:
        chunk = await upload_file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_UPLOAD_SIZE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File exceeds the maximum allowed size of {MAX_UPLOAD_SIZE_MB} MB.",
            )
        chunks.append(chunk)

    if total_bytes == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # Prefix with a UUID so two tickets can upload files with the same name safely
    unique_disk_name = f"{uuid.uuid4().hex}_{safe_name}"
    destination = (UPLOAD_DIR / unique_disk_name).resolve()

    if destination.parent != UPLOAD_DIR:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid upload destination.",
        )

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with open(destination, "wb") as out_file:
        for chunk in chunks:
            out_file.write(chunk)

    # Store a clean relative path (e.g. uploads/<uuid>_file.pdf) in SQLite
    relative_path = str(destination.relative_to(BASE_DIR))
    return safe_name, relative_path


@app.get("/", response_model=schemas.MessageResponse, tags=["Health"])
def health_check():
    """Verify that the API server is running."""
    return schemas.MessageResponse(message="Ticket Management & File Storage API is running.")


@app.get("/dashboard/stats", response_model=schemas.DashboardStats, tags=["Dashboard"])
def read_dashboard_stats(db: Session = Depends(get_db)):
    """Return total, open, in-progress, and completed ticket counts."""
    return crud.get_dashboard_stats(db)


@app.get("/tickets", response_model=List[schemas.TicketResponse], tags=["Tickets"])
def list_tickets(
    search: Optional[str] = Query(default=None, description="Search by title or description"),
    status_filter: Optional[str] = Query(default=None, alias="status", description="Filter by ticket status"),
    db: Session = Depends(get_db),
):
    """Fetch all tickets, optionally filtered by search text or status."""
    return crud.get_tickets(db, search=search, status=status_filter)


@app.get("/tickets/{ticket_id}", response_model=schemas.TicketResponse, tags=["Tickets"])
def get_ticket(ticket_id: int, db: Session = Depends(get_db)):
    """Fetch a single ticket by ID."""
    ticket = crud.get_ticket(db, ticket_id)
    if not ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found.")
    return ticket


@app.post(
    "/tickets",
    response_model=schemas.TicketResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Tickets"],
)
async def create_ticket(
    title: str = Form(...),
    description: str = Form(...),
    priority: schemas.PriorityEnum = Form(schemas.PriorityEnum.MEDIUM),
    ticket_status: schemas.StatusEnum = Form(schemas.StatusEnum.OPEN, alias="status"),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Create a new ticket with an optional file attachment."""
    try:
        ticket_data = schemas.TicketCreate(
            title=title.strip(),
            description=description.strip(),
            priority=priority,
            status=ticket_status,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc

    saved_filename: Optional[str] = None
    saved_path: Optional[str] = None

    if file and file.filename:
        saved_filename, saved_path = await validate_and_save_upload(file)

    try:
        return crud.create_ticket(
            db,
            ticket_data=ticket_data,
            filename=saved_filename,
            file_path=saved_path,
        )
    except Exception as exc:
        # Roll back the saved file if database insertion fails
        delete_file_from_disk(saved_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create ticket.",
        ) from exc


@app.put("/tickets/{ticket_id}", response_model=schemas.TicketResponse, tags=["Tickets"])
async def update_ticket(
    ticket_id: int,
    title: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    priority: Optional[schemas.PriorityEnum] = Form(None),
    ticket_status: Optional[schemas.StatusEnum] = Form(None, alias="status"),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Update ticket details and optionally replace its file attachment."""
    db_ticket = crud.get_ticket(db, ticket_id)
    if not db_ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found.")

    try:
        ticket_data = schemas.TicketUpdate(
            title=title.strip() if title is not None else None,
            description=description.strip() if description is not None else None,
            priority=priority,
            status=ticket_status,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc

    new_filename: Optional[str] = None
    new_path: Optional[str] = None
    replace_file = False
    old_path = db_ticket.file_path

    if file and file.filename:
        new_filename, new_path = await validate_and_save_upload(file)
        replace_file = True

    try:
        updated = crud.update_ticket(
            db,
            db_ticket=db_ticket,
            ticket_data=ticket_data,
            filename=new_filename,
            file_path=new_path,
            replace_file=replace_file,
        )
    except Exception as exc:
        if replace_file:
            delete_file_from_disk(new_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update ticket.",
        ) from exc

    # Remove the previous file only after the database update succeeds
    if replace_file and old_path:
        delete_file_from_disk(old_path)

    return updated


@app.delete("/tickets/{ticket_id}", response_model=schemas.MessageResponse, tags=["Tickets"])
def delete_ticket(ticket_id: int, db: Session = Depends(get_db)):
    """Delete a ticket and its associated file attachment from local storage."""
    db_ticket = crud.get_ticket(db, ticket_id)
    if not db_ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found.")

    file_to_delete = db_ticket.file_path
    crud.delete_ticket(db, db_ticket)
    delete_file_from_disk(file_to_delete)

    return schemas.MessageResponse(message=f"Ticket #{ticket_id} deleted successfully.")


@app.get("/files/{ticket_id}", tags=["Files"])
def download_ticket_file(ticket_id: int, db: Session = Depends(get_db)):
    """Download the attachment associated with a ticket."""
    db_ticket = crud.get_ticket(db, ticket_id)
    if not db_ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found.")

    if not db_ticket.file_path or not db_ticket.filename:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No attachment found for this ticket.",
        )

    file_location = resolve_safe_upload_path(db_ticket.file_path)
    if not file_location.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attachment file is missing from server storage.",
        )

    return FileResponse(
        path=str(file_location),
        filename=db_ticket.filename,
        media_type="application/octet-stream",
    )


@app.delete("/files/{ticket_id}", response_model=schemas.MessageResponse, tags=["Files"])
def delete_ticket_file(ticket_id: int, db: Session = Depends(get_db)):
    """Delete only the attachment associated with a ticket."""
    db_ticket = crud.get_ticket(db, ticket_id)
    if not db_ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found.")

    if not db_ticket.file_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No attachment found for this ticket.",
        )

    old_path = db_ticket.file_path
    crud.remove_ticket_attachment(db, db_ticket)
    delete_file_from_disk(old_path)

    return schemas.MessageResponse(message=f"Attachment for ticket #{ticket_id} deleted successfully.")
