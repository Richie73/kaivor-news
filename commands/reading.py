"""Command-line interface for the Kaivor Reading module."""

import argparse
import sys

from reading.models import READING_STATUSES
from reading.service import ReadingService, ReadingValidationError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kaivor reading", description="Manage your personal reading library")
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add", help="Add a book")
    add.add_argument("title")
    add.add_argument("--author")
    add.add_argument("--format", dest="book_format", default="other",
                     choices=("ebook", "audiobook", "print", "magazine", "newspaper", "other"))
    add.add_argument("--status", default="want_to_read", choices=READING_STATUSES)
    listing = sub.add_parser("list", help="List books")
    listing.add_argument("--status", choices=READING_STATUSES)
    status = sub.add_parser("status", help="Update a book's reading status")
    status.add_argument("book_id", type=int)
    status.add_argument("status", choices=READING_STATUSES)
    note = sub.add_parser("note", help="Add a personal note to a book")
    note.add_argument("book_id", type=int)
    note.add_argument("text")
    note.add_argument("--page")
    search = sub.add_parser("search", help="Search your reading library")
    search.add_argument("query")
    progress = sub.add_parser("progress", help="Record reading or listening progress")
    progress.add_argument("book_id", type=int)
    progress.add_argument("value", type=float)
    progress.add_argument("--unit", default="percent", choices=("percent", "page", "minute", "chapter"))
    return parser


def run(argv: list[str] | None = None) -> None:
    args_list = list(argv) if argv is not None else sys.argv[2:]
    if not args_list:
        _parser().print_help()
        return
    args = _parser().parse_args(args_list)
    service = ReadingService()
    try:
        if args.action == "add":
            book = service.add_book(args.title, args.author, args.book_format, args.status)
            print(f"Added [{book.id}] {book.title} — {book.status}")
        elif args.action == "list":
            books = service.repository.list_books(args.status)
            if not books:
                print("Your reading library is empty.")
            for book in books:
                print(f"[{book.id}] {book.title} — {book.author or 'Unknown author'} — {book.status} ({book.book_format})")
        elif args.action == "status":
            book = service.update_status(args.book_id, args.status)
            print(f"Updated [{book.id}] {book.title}: {book.status}" if book else "Book not found.")
        elif args.action == "note":
            note = service.add_note(args.book_id, args.text, args.page)
            print(f"Saved note [{note.id}] for book [{note.book_id}].")
        elif args.action == "search":
            books = service.repository.search_books(args.query)
            for book in books:
                print(f"[{book.id}] {book.title} — {book.author or 'Unknown author'} — {book.status}")
            if not books:
                print("No matching books found.")
        elif args.action == "progress":
            progress = service.record_progress(args.book_id, args.value, args.unit)
            print(f"Recorded {progress.progress_value:g} {progress.progress_unit} for book [{progress.book_id}].")
    except ReadingValidationError as exc:
        print(f"Reading error: {exc}")
        raise SystemExit(2) from exc
    except Exception as exc:
        # SQLite uniqueness and integrity errors are shown without hiding unexpected failures.
        import sqlite3
        if isinstance(exc, sqlite3.IntegrityError):
            print(f"Could not save reading record: {exc}")
            raise SystemExit(2) from exc
        raise
