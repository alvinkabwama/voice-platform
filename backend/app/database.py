# database.py
# ─────────────────────────────────────────────────────────────────────────────
# Sets up the async database connection using SQLAlchemy.
#
# "Async" means the app doesn't freeze while waiting for the database to
# respond — it can handle other requests in the meantime. This is important
# for a web API that may serve many users at once.
#
# Three things are created here:
#   1. engine      — the low-level database connection pool
#   2. SessionLocal — a factory that creates database sessions (transactions)
#   3. Base        — the parent class that all database models inherit from
# ─────────────────────────────────────────────────────────────────────────────

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from app.config import settings


# The engine manages the actual connection to PostgreSQL.
# echo=False means SQL queries are NOT printed to the console (set True to debug queries).
engine = create_async_engine(settings.DATABASE_URL, echo=False)

# AsyncSessionLocal is a session factory.
# Each API request gets its own session (think of it like a shopping basket —
# you collect your database reads/writes, then commit or roll back together).
# expire_on_commit=False means objects stay usable after the session commits.
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


# Base is the parent class for all SQLAlchemy models.
# When a class inherits from Base and defines __tablename__, SQLAlchemy knows
# it represents a table in the database.
class Base(DeclarativeBase):
    pass


# get_db is a FastAPI "dependency" — it is injected into route handlers that
# need database access. It opens a session, yields it to the handler, then
# closes the session automatically when the request is done (even on errors).
async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session  # The route handler receives `session` here
