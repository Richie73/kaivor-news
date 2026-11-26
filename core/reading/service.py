"""Application-level use cases for the reading foundation."""
from .repository import ReadingRepository


class ReadingService:
    def __init__(self, repository: ReadingRepository):
        self.repository = repository

    def add_book(self, **kwargs):
        return self.repository.add_book(**kwargs)

    def search(self, query="", status=None, limit=100):
        return self.repository.list_books(query=query, status=status, limit=limit)

    def record_progress(self, book_id, progress, status=None, rating=None):
        return self.repository.update_progress(book_id, progress, status, rating)

    def add_note(self, book_id, content, kind="note"):
        return self.repository.add_note(book_id, content, kind)

    def reading_dashboard(self):
        return self.repository.summary()
