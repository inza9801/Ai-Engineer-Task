import asyncio
import threading

import chromadb
import httpx
from chromadb.config import Settings

from app.core.config import CHROMA_DIR, OLLAMA_EMBED_MODEL, OLLAMA_URL
from app.core.database import invoices
from .enrichment import generate_search_enrichment, normalize_search_enrichment
from .errors import SemanticIndexError
from .text import build_search_document


SEARCH_TEXT_VERSION = 2


_client = chromadb.PersistentClient(
    path=str(CHROMA_DIR),
    settings=Settings(anonymized_telemetry=False),
)
_collection = _client.get_or_create_collection(
    name="care_guide_invoice_search",
    metadata={"hnsw:space": "cosine"},
)
_collection_lock = threading.RLock()


async def embed(text: str) -> list[float]:
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{OLLAMA_URL}/api/embed",
            json={"model": OLLAMA_EMBED_MODEL, "input": text},
        )
        response.raise_for_status()
        data = response.json()
        vectors = data.get("embeddings") or []
        if vectors:
            return vectors[0]
        if data.get("embedding"):
            return data["embedding"]
        raise RuntimeError("Embedding model returned no vector")


def _upsert(invoice_id: str, document_id: str, filename: str, text: str, vector: list[float]):
    metadata = {
        "invoice_id": invoice_id,
        "document_id": document_id,
        "search_text_version": SEARCH_TEXT_VERSION,
    }
    if filename:
        metadata["source_filename"] = filename
    with _collection_lock:
        _collection.upsert(
            ids=[invoice_id],
            embeddings=[vector],
            documents=[text],
            metadatas=[metadata],
        )


def _delete(invoice_id: str) -> None:
    with _collection_lock:
        _collection.delete(ids=[invoice_id])


async def index_invoice(
    invoice_id: str,
    document_id: str,
    extracted: dict,
    source_filename: str | None = None,
    enrichment: dict | None = None,
) -> None:
    if enrichment is None:
        enrichment = await generate_search_enrichment(extracted)
    text = build_search_document(extracted, source_filename, enrichment)
    try:
        vector = await embed(text)
        await asyncio.to_thread(
            _upsert,
            str(invoice_id),
            str(document_id),
            source_filename or "",
            text,
            vector,
        )
    except (
        httpx.HTTPError,
        RuntimeError,
        ValueError,
        TypeError,
        chromadb.errors.ChromaError,
    ) as exc:
        raise SemanticIndexError(f"Could not index invoice for semantic search: {exc}") from exc


async def remove_invoice_from_index(invoice_id: str) -> None:
    try:
        await asyncio.to_thread(_delete, str(invoice_id))
    except chromadb.errors.ChromaError as exc:
        raise SemanticIndexError(f"Could not remove stale semantic data: {exc}") from exc


def _indexed_invoice_versions() -> dict[str, int | None]:
    with _collection_lock:
        indexed = _collection.get(include=["metadatas"])
    return {
        invoice_id: metadata.get("search_text_version")
        for invoice_id, metadata in zip(indexed["ids"], indexed.get("metadatas") or [])
    }


async def ensure_indexed() -> None:
    indexed_versions = await asyncio.to_thread(_indexed_invoice_versions)
    async for record in invoices.find({}):
        invoice_id = str(record["_id"])
        extracted = record.get("extracted") or {}
        enrichment = record.get("search_enrichment")
        line_items = extracted.get("line_items") or []
        expected_line_numbers = {
            index + 1
            for index, item in enumerate(line_items)
            if isinstance(item, dict)
            and isinstance(item.get("description"), str)
            and item.get("description").strip()
        }
        stored_line_numbers = {
            hint["line_number"]
            for hint in (
                enrichment.get("line_item_hints", [])
                if isinstance(enrichment, dict)
                else []
            )
            if isinstance(hint, dict)
            and type(hint.get("line_number")) is int
            and hint["line_number"] > 0
        }
        refresh_enrichment = (
            not isinstance(enrichment, dict)
            or not expected_line_numbers.issubset(stored_line_numbers)
        )
        if refresh_enrichment:
            enrichment = await generate_search_enrichment(extracted)
            await invoices.update_one(
                {"_id": record["_id"]},
                {"$set": {"search_enrichment": enrichment}},
            )
        else:
            enrichment = normalize_search_enrichment(
                enrichment,
                line_items,
                (
                    extracted.get("supplier_name") or "",
                    extracted.get("customer_name") or "",
                ),
            )
        if (
            indexed_versions.get(invoice_id) == SEARCH_TEXT_VERSION
            and not refresh_enrichment
        ):
            continue
        await index_invoice(
            invoice_id,
            str(record["document_id"]),
            extracted,
            record.get("source_filename"),
            enrichment,
        )


def _query(vector: list[float], limit: int) -> list[tuple[str, float]]:
    with _collection_lock:
        count = _collection.count()
        if not count:
            return []
        result = _collection.query(
            query_embeddings=[vector],
            n_results=min(limit, count),
            include=["distances"],
        )
    ids = result.get("ids", [[]])[0]
    distances = result.get("distances", [[]])[0]
    return [
        (invoice_id, max(0.0, 1.0 - float(distance)))
        for invoice_id, distance in zip(ids, distances)
    ]
