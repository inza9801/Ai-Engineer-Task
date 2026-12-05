from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import MONGO_DB, MONGO_URI


client = AsyncIOMotorClient(MONGO_URI)
db = client[MONGO_DB]
documents = db["documents"]
invoices = db["invoices"]
processing_history = db["processing_history"]
