import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import chromadb
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from models import SessionNote, SummaryResponse
from extractor import generate_clinical_summary

# Vector database: saves each note as an embedding so we can find similar notes later.
# CHROMA_PATH lets tests (or your host) point it at a different folder.
chroma_client = chromadb.PersistentClient(path=os.getenv("CHROMA_PATH", "./chroma_data"))
notes_collection = chroma_client.get_or_create_collection(name="clinical_notes")

# Made-up demo notes. Free Render wipes the disk on restart, so these are
# loaded on startup so "Similar Past Notes" always has something to show.
SAMPLE_NOTES = [
    {"text": "Patient reported trouble sleeping and racing thoughts before work meetings. Practiced breathing exercises.",
     "therapist_name": "Dr. Rivera", "session_date": "2026-09-08"},
    {"text": "Patient discussed grief after losing her grandmother last month. Tearful, explored family memories and upcoming holidays.",
     "therapist_name": "Dr. Rivera", "session_date": "2026-09-15"},
    {"text": "Client described two panic attacks on the subway this week, with chest tightness and fear of losing control. Introduced grounding techniques.",
     "therapist_name": "Dr. Chen", "session_date": "2026-09-22"},
    {"text": "Client reports frequent arguments with partner about chores and finances. Feels unheard. Practiced I-statements for difficult conversations.",
     "therapist_name": "Dr. Chen", "session_date": "2026-10-01"},
    {"text": "Patient feels exhausted and detached from work after months of long hours. Low motivation, skipping lunch. Discussed boundaries and burnout.",
     "therapist_name": "Dr. Patel", "session_date": "2026-10-09"},
    {"text": "Client avoids speaking in class and group settings due to fear of judgment. Built a gradual exposure plan starting with small steps.",
     "therapist_name": "Dr. Patel", "session_date": "2026-10-16"},
    {"text": "Patient reports low mood for several weeks, losing interest in hobbies and staying in bed on weekends. Scheduled pleasant activities for the week.",
     "therapist_name": "Dr. Rivera", "session_date": "2026-10-23"},
    {"text": "Client struggling to focus at work, missing deadlines and feeling overwhelmed by tasks. Broke projects into smaller steps and set up reminders.",
     "therapist_name": "Dr. Chen", "session_date": "2026-11-02"},
]


def save_note(raw_notes: str, therapist_name=None, session_date=None) -> str:
    # Chroma metadata can't hold None, so only add fields that have a value
    metadata = {"created_at": datetime.now(timezone.utc).isoformat()}
    if therapist_name:
        metadata["therapist_name"] = str(therapist_name)
    if session_date:
        metadata["session_date"] = str(session_date)

    note_id = str(uuid.uuid4())
    notes_collection.add(ids=[note_id], documents=[raw_notes], metadatas=[metadata])
    return note_id


def seed_sample_notes() -> int:
    # Only seed an empty database, so restarts never create duplicates
    if notes_collection.count() > 0:
        return 0
    for note in SAMPLE_NOTES:
        save_note(note["text"], note["therapist_name"], note["session_date"])
    return len(SAMPLE_NOTES)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once when the server starts. If seeding fails, the app still starts.
    try:
        added = seed_sample_notes()
        if added:
            print(f"Seeded {added} sample notes")
    except Exception as e:
        print(f"Warning: could not seed sample notes: {e}")
    yield


app = FastAPI(title="ClinicalNote AI API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://clinicalnote-ai.vercel.app",
    ],
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SimilarRequest(BaseModel):
    raw_notes: str = Field(min_length=1)
    n_results: int = Field(default=3, ge=1, le=20)


def make_excerpt(text: str) -> str:
    return text[:200] + "..." if len(text) > 200 else text


@app.get("/")
def health_check():
    return {"status": "ClinicalNote AI API is running"}


@app.post("/summarize", response_model=SummaryResponse)
async def summarize_notes(session: SessionNote):
    summary = generate_clinical_summary(session.raw_notes)
    
    # Pass through therapist name and date if provided
    if session.therapist_name:
        summary.therapist_name = session.therapist_name
    if session.session_date:
        summary.session_date = session.session_date

    # Save the note for similar-note search. If saving fails, still return the summary.
    try:
        save_note(session.raw_notes, summary.therapist_name, summary.session_date)
    except Exception as e:
        print(f"Warning: could not save note to vector database: {e}")

    return SummaryResponse(
        summary=summary,
        raw_notes_excerpt=session.raw_notes[:200] + "..." if len(session.raw_notes) > 200 else session.raw_notes
    )


@app.post("/similar")
def find_similar_notes(request: SimilarRequest):
    if not request.raw_notes.strip():
        raise HTTPException(status_code=400, detail="raw_notes cannot be empty")

    total = notes_collection.count()
    if total == 0:
        return {"results": []}

    # Asking for more results than exist causes errors, so cap it
    found = notes_collection.query(
        query_texts=[request.raw_notes],
        n_results=min(request.n_results, total),
    )

    results = []
    for note_id, document, metadata, distance in zip(
        found["ids"][0], found["documents"][0], found["metadatas"][0], found["distances"][0]
    ):
        metadata = metadata or {}
        results.append({
            "id": note_id,
            "excerpt": make_excerpt(document or ""),
            "therapist_name": metadata.get("therapist_name"),
            "session_date": metadata.get("session_date"),
            "distance": distance,  # lower = more similar
        })

    return {"results": results}