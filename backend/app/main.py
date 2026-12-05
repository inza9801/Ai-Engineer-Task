from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import CORS_ORIGINS
from app.core.database import documents
from app.routers.documents import router as documents_router
from app.routers.search import router as search_router
from app.routers.validation import router as invoices_router


app = FastAPI(title="DocuNexus", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents_router)
app.include_router(search_router)
app.include_router(invoices_router)


@app.on_event("startup")
async def startup():
    await documents.create_index("sha256", unique=True)
    await documents.create_index([("status", 1), ("created_at", -1)])
