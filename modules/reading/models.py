"""Typed data models for the Kaivor reading domain."""
from dataclasses import dataclass, asdict
from typing import Optional

@dataclass(frozen=True)
class Book:
    id: str
    title: str
    author: str = ""
    format: str = "unknown"  # ebook, audiobook, print, other, unknown
    status: str = "to_read"  # to_read, reading, completed, paused, abandoned
    source: str = "manual"  # manual, borrowbox, other
    source_url: str = ""
    isbn: str = ""
    description: str = ""
    created_at: str = ""
    updated_at: str = ""

@dataclass(frozen=True)
class Note:
    id: str
    book_id: str
    body: str
    kind: str = "note"  # note, idea, quote, question
    locator: str = ""  # page, chapter, or timestamp supplied by the user
    created_at: str = ""

@dataclass(frozen=True)
class ReadingList:
    id: str
    name: str
    description: str = ""
    created_at: str = ""

def to_dict(model):
    return asdict(model)
