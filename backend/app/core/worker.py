import asyncio
import logging
from datetime import datetime, timezone

from pymongo import ReturnDocument

from app.core.database import documents
from app.services.worker_service import process_document


logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 1


async def recover_interrupted_documents() -> None:
    result = await documents.update_many(
        {"status": "processing"},
        {"$set": {"status": "queued", "updated_at": datetime.now(timezone.utc)}},
    )
    if result.modified_count:
        logger.warning("Re-queued %s interrupted document job(s)", result.modified_count)


async def process_next_document() -> bool:
    document = await documents.find_one_and_update(
        {"status": "queued"},
        {"$set": {"status": "processing", "updated_at": datetime.now(timezone.utc)}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if document is None:
        return False

    document_id = str(document["_id"])
    logger.info("Starting document processing: %s", document_id)
    await process_document(document_id)
    logger.info("Finished document processing: %s", document_id)
    return True


async def run_worker() -> None:
    logger.info("Document worker started")
    await recover_interrupted_documents()
    while True:
        try:
            processed = await process_next_document()
        except Exception:
            logger.exception("Document worker failed to process a queued job")
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            continue
        if not processed:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())
