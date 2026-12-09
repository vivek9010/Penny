from sqlalchemy.orm import DeclarativeBase

from .firestore_store import FirestoreSession, get_firestore_client

class Base(DeclarativeBase):
    pass

engine = None

__all__ = ["Base", "FirestoreSession", "get_firestore_client", "engine"]
