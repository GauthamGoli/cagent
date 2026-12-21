import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from cagent.db.models import Base

DATABASE_URL = os.environ.get("CAGENT_DATABASE_URL", "postgresql+psycopg://cagent:cagent@localhost:5432/cagent")


def make_engine(url: str = DATABASE_URL):
    return create_engine(url)


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def create_schema(engine) -> None:
    """Create tables directly. Replace with Alembic migrations before the first real deployment."""
    Base.metadata.create_all(engine)
