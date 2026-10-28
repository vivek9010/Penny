
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from .database import engine

app = FastAPI(
    title="Penny Expense Tracker",
    version="0.1.0",
    description="Expense Tracker API",
)


@app.get("/api/health")
def health():
    database = "not_configured"

    if engine is not None:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            database = "connected"
        except SQLAlchemyError:
            database = "unavailable"

    return {
        "status": "ok",
        "database": database,
        "version": "0.1.0",
    }
