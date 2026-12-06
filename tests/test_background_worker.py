import pytest
from bson import ObjectId

from app.core import worker


@pytest.mark.asyncio
async def test_worker_requeues_documents_left_processing(monkeypatch):
    calls = []

    class FakeResult:
        modified_count = 2

    class FakeDocuments:
        async def update_many(self, query, update):
            calls.append((query, update))
            return FakeResult()

    monkeypatch.setattr(worker, "documents", FakeDocuments())

    await worker.recover_interrupted_documents()

    assert calls[0][0] == {"status": "processing"}
    assert calls[0][1]["$set"]["status"] == "queued"


@pytest.mark.asyncio
async def test_worker_claims_and_processes_queued_document(monkeypatch):
    document_id = ObjectId()
    calls = []

    class FakeDocuments:
        async def find_one_and_update(self, query, update, **kwargs):
            calls.append((query, update, kwargs))
            return {"_id": document_id}

    processed = []

    async def fake_process_document(value):
        processed.append(value)

    monkeypatch.setattr(worker, "documents", FakeDocuments())
    monkeypatch.setattr(worker, "process_document", fake_process_document)

    assert await worker.process_next_document()
    assert calls[0][0] == {"status": "queued"}
    assert calls[0][1]["$set"]["status"] == "processing"
    assert processed == [str(document_id)]


@pytest.mark.asyncio
async def test_worker_reports_no_job_when_queue_is_empty(monkeypatch):
    class FakeDocuments:
        async def find_one_and_update(self, query, update, **kwargs):
            return None

    monkeypatch.setattr(worker, "documents", FakeDocuments())

    assert not await worker.process_next_document()
