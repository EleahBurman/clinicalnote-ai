import os
import tempfile

# Set these BEFORE importing main, so no real API key or data folder is needed
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
os.environ["CHROMA_PATH"] = tempfile.mkdtemp()

import pytest
from fastapi.testclient import TestClient

import main
from models import ClinicalSummary


# ---------- Fakes ----------

class FakeCollection:
    """Stands in for Chroma so tests are fast and don't download an embedding model.
    'Similarity' here = number of shared words."""

    def __init__(self):
        self.items = []  # (id, document, metadata)
        self.fail_on_add = False
        self.last_n_results = None

    def add(self, ids, documents, metadatas):
        if self.fail_on_add:
            raise RuntimeError("database is down")
        for item in zip(ids, documents, metadatas):
            self.items.append(item)

    def count(self):
        return len(self.items)

    def query(self, query_texts, n_results):
        self.last_n_results = n_results
        if n_results > len(self.items):
            raise ValueError("n_results larger than collection")
        words = set(query_texts[0].lower().split())

        def overlap(item):
            return len(words & set((item[1] or "").lower().split()))

        top = sorted(self.items, key=overlap, reverse=True)[:n_results]
        return {
            "ids": [[i[0] for i in top]],
            "documents": [[i[1] for i in top]],
            "metadatas": [[i[2] for i in top]],
            "distances": [[1.0 / (1 + overlap(i)) for i in top]],
        }


def make_summary(**overrides):
    data = {
        "patient_presentation": "Calm and engaged",
        "mood_and_affect": "Euthymic",
        "key_themes": ["work stress"],
        "diagnosis_considerations": [],
        "treatment_plan": "CBT",
        "follow_up_items": ["review sleep log"],
        "risk_assessment": "No acute risk factors identified",
        "session_date": None,
        "therapist_name": None,
    }
    data.update(overrides)
    return ClinicalSummary(**data)


# ---------- Fixtures ----------

@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeCollection()
    monkeypatch.setattr(main, "notes_collection", fake)
    return fake


@pytest.fixture
def fake_llm(monkeypatch):
    calls = {"summary": make_summary()}
    monkeypatch.setattr(main, "generate_clinical_summary", lambda raw: calls["summary"])
    return calls


@pytest.fixture
def client():
    return TestClient(main.app)


def add_note(fake_db, text, meta=None):
    fake_db.add(ids=[f"id-{len(fake_db.items)}"], documents=[text],
                metadatas=[meta if meta is not None else {"created_at": "x"}])


# ---------- Health check ----------

def test_health_check(client):
    res = client.get("/")
    assert res.status_code == 200
    assert res.json() == {"status": "ClinicalNote AI API is running"}


# ---------- /summarize: normal cases ----------

def test_summarize_saves_note(client, fake_db, fake_llm):
    res = client.post("/summarize", json={"raw_notes": "Patient discussed work stress."})
    assert res.status_code == 200
    assert fake_db.count() == 1
    note_id, doc, meta = fake_db.items[0]
    assert doc == "Patient discussed work stress."
    assert "created_at" in meta
    assert len(note_id) == 36  # uuid4 string


def test_summarize_saves_therapist_and_date(client, fake_db, fake_llm):
    res = client.post("/summarize", json={
        "raw_notes": "Session notes", "therapist_name": "Dr. Lee", "session_date": "2026-11-30",
    })
    assert res.status_code == 200
    body = res.json()
    assert body["summary"]["therapist_name"] == "Dr. Lee"
    assert body["summary"]["session_date"] == "2026-11-30"
    meta = fake_db.items[0][2]
    assert meta["therapist_name"] == "Dr. Lee"
    assert meta["session_date"] == "2026-11-30"


def test_summarize_saves_name_extracted_by_llm(client, fake_db, fake_llm):
    fake_llm["summary"] = make_summary(therapist_name="Dr. Park", session_date="2026-10-01")
    client.post("/summarize", json={"raw_notes": "Notes by Dr. Park"})
    meta = fake_db.items[0][2]
    assert meta["therapist_name"] == "Dr. Park"
    assert meta["session_date"] == "2026-10-01"


def test_request_values_override_llm_values(client, fake_db, fake_llm):
    fake_llm["summary"] = make_summary(therapist_name="Dr. Park")
    client.post("/summarize", json={"raw_notes": "x", "therapist_name": "Dr. Lee"})
    assert fake_db.items[0][2]["therapist_name"] == "Dr. Lee"


def test_summarize_without_optional_fields_has_no_none_metadata(client, fake_db, fake_llm):
    client.post("/summarize", json={"raw_notes": "Short note"})
    meta = fake_db.items[0][2]
    assert None not in meta.values()
    assert "therapist_name" not in meta
    assert "session_date" not in meta


def test_each_summarize_gets_unique_id(client, fake_db, fake_llm):
    client.post("/summarize", json={"raw_notes": "one"})
    client.post("/summarize", json={"raw_notes": "two"})
    assert fake_db.items[0][0] != fake_db.items[1][0]


# ---------- /summarize: excerpt boundaries ----------

def test_excerpt_exactly_200_chars_not_truncated(client, fake_db, fake_llm):
    text = "a" * 200
    res = client.post("/summarize", json={"raw_notes": text})
    assert res.json()["raw_notes_excerpt"] == text


def test_excerpt_201_chars_truncated(client, fake_db, fake_llm):
    text = "a" * 201
    res = client.post("/summarize", json={"raw_notes": text})
    assert res.json()["raw_notes_excerpt"] == "a" * 200 + "..."


# ---------- /summarize: errors and edge cases ----------

def test_summarize_still_works_if_save_fails(client, fake_db, fake_llm):
    fake_db.fail_on_add = True
    res = client.post("/summarize", json={"raw_notes": "Notes"})
    assert res.status_code == 200
    assert fake_db.count() == 0


def test_summarize_missing_raw_notes(client, fake_db, fake_llm):
    assert client.post("/summarize", json={}).status_code == 422


def test_summarize_null_raw_notes(client, fake_db, fake_llm):
    assert client.post("/summarize", json={"raw_notes": None}).status_code == 422


def test_summarize_wrong_type_raw_notes(client, fake_db, fake_llm):
    assert client.post("/summarize", json={"raw_notes": 12345}).status_code == 422


def test_summarize_no_body(client, fake_db, fake_llm):
    assert client.post("/summarize").status_code == 422


def test_summarize_does_not_save_if_llm_fails(client, fake_db, monkeypatch):
    def broken(raw):
        raise ValueError("bad JSON from model")
    monkeypatch.setattr(main, "generate_clinical_summary", broken)
    with pytest.raises(ValueError):
        client.post("/summarize", json={"raw_notes": "Notes"})
    assert fake_db.count() == 0


def test_summarize_very_large_input(client, fake_db, fake_llm):
    text = "word " * 50_000
    res = client.post("/summarize", json={"raw_notes": text})
    assert res.status_code == 200
    assert fake_db.items[0][1] == text


def test_summarize_unicode(client, fake_db, fake_llm):
    text = "Paciente habló de estrés 😟 — 日本語"
    client.post("/summarize", json={"raw_notes": text})
    assert fake_db.items[0][1] == text


# ---------- save_note unit tests ----------

def test_save_note_returns_id_and_converts_date_to_string(fake_db):
    from datetime import date
    note_id = main.save_note("text", "Dr. Lee", date(2026, 1, 2))
    assert fake_db.items[0][0] == note_id
    assert fake_db.items[0][2]["session_date"] == "2026-01-02"


def test_save_note_skips_empty_strings(fake_db):
    main.save_note("text", "", "")
    meta = fake_db.items[0][2]
    assert "therapist_name" not in meta and "session_date" not in meta


# ---------- /similar: normal cases ----------

def test_similar_empty_database(client, fake_db):
    res = client.post("/similar", json={"raw_notes": "anything"})
    assert res.status_code == 200
    assert res.json() == {"results": []}


def test_similar_best_match_first(client, fake_db):
    add_note(fake_db, "patient reports panic attacks at work")
    add_note(fake_db, "discussed grief after losing a parent")
    res = client.post("/similar", json={"raw_notes": "panic attacks at work again"})
    results = res.json()["results"]
    assert results[0]["excerpt"] == "patient reports panic attacks at work"
    assert results[0]["distance"] <= results[1]["distance"]


def test_similar_result_shape(client, fake_db):
    add_note(fake_db, "note", {"therapist_name": "Dr. Lee", "session_date": "2026-11-30"})
    r = client.post("/similar", json={"raw_notes": "note"}).json()["results"][0]
    assert set(r) == {"id", "excerpt", "therapist_name", "session_date", "distance"}
    assert r["therapist_name"] == "Dr. Lee"
    assert r["session_date"] == "2026-11-30"


def test_similar_default_n_results_is_3(client, fake_db):
    for i in range(10):
        add_note(fake_db, f"note {i}")
    res = client.post("/similar", json={"raw_notes": "note"})
    assert len(res.json()["results"]) == 3


def test_similar_caps_n_results_at_collection_size(client, fake_db):
    add_note(fake_db, "only one note")
    res = client.post("/similar", json={"raw_notes": "note", "n_results": 10})
    assert res.status_code == 200
    assert fake_db.last_n_results == 1
    assert len(res.json()["results"]) == 1


def test_similar_missing_metadata_fields_are_none(client, fake_db):
    add_note(fake_db, "note", {"created_at": "x"})
    r = client.post("/similar", json={"raw_notes": "note"}).json()["results"][0]
    assert r["therapist_name"] is None and r["session_date"] is None


def test_similar_handles_none_metadata(client, fake_db):
    fake_db.items.append(("id-x", "note", None))
    res = client.post("/similar", json={"raw_notes": "note"})
    assert res.status_code == 200
    assert res.json()["results"][0]["therapist_name"] is None


def test_similar_handles_none_document(client, fake_db):
    fake_db.items.append(("id-x", None, {"created_at": "x"}))
    res = client.post("/similar", json={"raw_notes": "note"})
    assert res.status_code == 200
    assert res.json()["results"][0]["excerpt"] == ""


def test_similar_long_document_excerpt_truncated(client, fake_db):
    add_note(fake_db, "b" * 500)
    r = client.post("/similar", json={"raw_notes": "b"}).json()["results"][0]
    assert r["excerpt"] == "b" * 200 + "..."


def test_summarize_then_similar_end_to_end(client, fake_db, fake_llm):
    client.post("/summarize", json={"raw_notes": "insomnia and racing thoughts"})
    client.post("/summarize", json={"raw_notes": "relationship conflict with partner"})
    results = client.post("/similar", json={"raw_notes": "racing thoughts at night"}).json()["results"]
    assert results[0]["excerpt"] == "insomnia and racing thoughts"


# ---------- /similar: boundaries ----------

@pytest.mark.parametrize("n", [1, 20])
def test_similar_n_results_valid_boundaries(client, fake_db, n):
    for i in range(25):
        add_note(fake_db, f"note {i}")
    res = client.post("/similar", json={"raw_notes": "note", "n_results": n})
    assert res.status_code == 200
    assert len(res.json()["results"]) == n


@pytest.mark.parametrize("n", [0, -1, 21, 1000])
def test_similar_n_results_out_of_range(client, fake_db, n):
    assert client.post("/similar", json={"raw_notes": "x", "n_results": n}).status_code == 422


# ---------- /similar: bad input ----------

def test_similar_empty_string(client, fake_db):
    assert client.post("/similar", json={"raw_notes": ""}).status_code == 422


def test_similar_whitespace_only(client, fake_db):
    assert client.post("/similar", json={"raw_notes": "   \n\t"}).status_code == 400


def test_similar_missing_raw_notes(client, fake_db):
    assert client.post("/similar", json={"n_results": 3}).status_code == 422


def test_similar_null_raw_notes(client, fake_db):
    assert client.post("/similar", json={"raw_notes": None}).status_code == 422


def test_similar_wrong_type_raw_notes(client, fake_db):
    assert client.post("/similar", json={"raw_notes": ["a", "b"]}).status_code == 422


def test_similar_wrong_type_n_results(client, fake_db):
    assert client.post("/similar", json={"raw_notes": "x", "n_results": "abc"}).status_code == 422


def test_similar_no_body(client, fake_db):
    assert client.post("/similar").status_code == 422


def test_similar_very_large_query(client, fake_db):
    add_note(fake_db, "stress")
    res = client.post("/similar", json={"raw_notes": "stress " * 50_000})
    assert res.status_code == 200
    assert len(res.json()["results"]) == 1


def test_similar_unicode_query(client, fake_db):
    add_note(fake_db, "estrés 😟")
    res = client.post("/similar", json={"raw_notes": "estrés 😟"})
    assert res.status_code == 200
    assert res.json()["results"][0]["excerpt"] == "estrés 😟"
    
    

# ---------- Sample note seeding ----------

def test_seed_adds_all_samples_when_empty(fake_db):
    added = main.seed_sample_notes()
    assert added == len(main.SAMPLE_NOTES)
    assert fake_db.count() == len(main.SAMPLE_NOTES)


def test_seed_skips_when_not_empty(fake_db):
    add_note(fake_db, "existing note")
    assert main.seed_sample_notes() == 0
    assert fake_db.count() == 1


def test_seed_twice_does_not_duplicate(fake_db):
    main.seed_sample_notes()
    main.seed_sample_notes()
    assert fake_db.count() == len(main.SAMPLE_NOTES)


def test_seeded_notes_have_metadata_and_no_none(fake_db):
    main.seed_sample_notes()
    for _, doc, meta in fake_db.items:
        assert doc
        assert None not in meta.values()
        assert "therapist_name" in meta and "session_date" in meta


def test_sample_notes_are_unique_and_non_empty():
    texts = [n["text"] for n in main.SAMPLE_NOTES]
    assert len(texts) == len(set(texts))
    assert all(t.strip() for t in texts)


def test_startup_seeds_database(fake_db):
    with TestClient(main.app) as c:
        assert c.get("/").status_code == 200
    assert fake_db.count() == len(main.SAMPLE_NOTES)


def test_startup_still_works_if_seeding_fails(fake_db):
    fake_db.fail_on_add = True
    with TestClient(main.app) as c:
        assert c.get("/").status_code == 200
    assert fake_db.count() == 0


def test_seeded_notes_are_searchable(client, fake_db):
    main.seed_sample_notes()
    results = client.post("/similar", json={"raw_notes": "panic attacks on the subway", "n_results": 1}).json()["results"]
    assert "panic attacks" in results[0]["excerpt"]