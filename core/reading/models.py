"""Typed domain models for Kaivor Reading Foundation."""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Book:
    id: Optional[int]
    title: str
    authors: str = ""
    format: str = "ebook"
    provider: str = "manual"
    provider_id: str = ""
    source_url: str = ""
    status: str = "to_read"
    progress: int = 0
    rating: Optional[int] = None
    description: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


@dataclass(frozen=True)
class Note:
    id: Optional[int]
    book_id: int
    kind: str
    content: str
    created_at: Optional[str] = None


@dataclass(frozen=True)
class ReadingList:
    id: Optional[int]
    name: str
    description: str = ""
    created_at: Optional[str] = None
