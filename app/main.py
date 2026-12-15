import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from google.cloud import pubsub_v1
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dictionaries import router as dictionaries_router
from app.api.offers import router as offers_router
from app.core.registry import register_sources
from app.db.session import get_db
from app.subscriber import start_subscribers, stop_subscribers

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    register_sources()
    with pubsub_v1.SubscriberClient() as client:
        app.state.subscriber_futures = start_subscribers(client)
        yield
        stop_subscribers(app.state.subscriber_futures)


app = FastAPI(title="Loader", lifespan=lifespan)
app.include_router(offers_router)
app.include_router(dictionaries_router)


@app.get("/health")
def health(request: Request, db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    if any(future.done() for future in request.app.state.subscriber_futures):
        raise HTTPException(status_code=503, detail="Pub/Sub subscriber is not running")
    return {"status": "ok"}
