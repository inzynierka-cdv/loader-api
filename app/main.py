import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from google.cloud import pubsub_v1
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.registry import register_sources
from app.db.session import get_db
from app.subscriber import start_subscriber, stop_subscriber

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    register_sources()
    with pubsub_v1.SubscriberClient() as client:
        app.state.subscriber_future = start_subscriber(client)
        yield
        stop_subscriber(app.state.subscriber_future)


app = FastAPI(title="Loader", lifespan=lifespan)


@app.get("/health")
def health(request: Request, db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    if request.app.state.subscriber_future.done():
        raise HTTPException(status_code=503, detail="Pub/Sub subscriber is not running")
    return {"status": "ok"}
