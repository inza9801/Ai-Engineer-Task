from .search.enrichment import generate_search_enrichment, normalize_search_enrichment
from .search.errors import SemanticIndexError, SemanticSearchError
from .search.indexing import embed, ensure_indexed, index_invoice, remove_invoice_from_index
from .search.query import (
    expand_search_query,
    filter_relevant_invoices,
    normalize_query_concepts,
    semantic_search,
)
from .search.text import build_search_document, bson_safe


__all__ = [
    "SemanticIndexError",
    "SemanticSearchError",
    "build_search_document",
    "bson_safe",
    "embed",
    "ensure_indexed",
    "expand_search_query",
    "filter_relevant_invoices",
    "generate_search_enrichment",
    "index_invoice",
    "normalize_query_concepts",
    "normalize_search_enrichment",
    "remove_invoice_from_index",
    "semantic_search",
]
