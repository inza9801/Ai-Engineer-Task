from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pymongo.errors import OperationFailure

from app.core.config import APP_ENV, AUTH_COOKIE_SECURE, CORS_ORIGINS
from app.core.database import documents
from app.core.security import validate_auth_configuration
from app.routers.auth import router as auth_router
from app.routers.documents import router as documents_router
from app.routers.search import router as search_router
from app.routers.validation import router as invoices_router


DEFAULT_DEV_ORIGINS = ["http://localhost:5173", "http://localhost:5174"]


app = FastAPI(title="Care Guide", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or DEFAULT_DEV_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

app.include_router(auth_router)
app.include_router(documents_router)
app.include_router(search_router)
app.include_router(invoices_router)


@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=()"
    if APP_ENV == "production" and AUTH_COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.on_event("startup")
async def startup():
    validate_auth_configuration()
    indexes = await documents.index_information()
    if indexes.get("sha256_1", {}).get("unique"):
        try:
            await documents.drop_index("sha256_1")
        except OperationFailure as exc:
            if exc.code != 27:
                raise
    await documents.create_index("sha256")
    await documents.create_index([("status", 1), ("created_at", -1)])
