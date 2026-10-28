import os
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass

database_url = os.getenv("DATABASE_URL")
engine = create_engine(database_url, pool_pre_ping=True, connect_args={"connect_timeout": 3}) if database_url else None
