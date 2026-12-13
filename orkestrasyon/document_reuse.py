"""Short-lived OCR reuse for one anonymous browser conversation."""

from collections import OrderedDict
from dataclasses import dataclass, field
import json
import re
import secrets
from threading import Lock
import time


class DocumentQuestionError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class DocumentSnapshot:
    info: dict
    ocr: dict
    file_digest: str | None = None
    pipeline_version: str | None = None
    classification: dict | None = None
    analyses: OrderedDict = field(default_factory=OrderedDict)
    pending_draft: tuple[str, dict] | None = None
    lock: Lock = field(default_factory=Lock, repr=False)


class DocumentReuse:
    def __init__(self, *, ttl=900, max_entries=12, max_bytes=2_000_000, now=time.monotonic):
        self.ttl = ttl
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.now = now
        self.entries = OrderedDict()
        self.lock = Lock()

    @staticmethod
    def valid_scope(scope):
        return isinstance(scope, str) and re.fullmatch(r"[0-9a-f]{32}", scope) is not None

    def _expire(self, now):
        for token, (_, expires, _) in list(self.entries.items()):
            if now >= expires:
                del self.entries[token]

    def put(self, scope, snapshot):
        if not self.valid_scope(scope):
            return None
        with self.lock:
            now = self.now()
            self._expire(now)
            # A new file replaces the previous file for this conversation.
            for token, (owner, _, _) in list(self.entries.items()):
                if secrets.compare_digest(owner, scope):
                    del self.entries[token]
            if len(json.dumps(snapshot.ocr, ensure_ascii=False).encode("utf-8")) > self.max_bytes:
                return None
            token = secrets.token_urlsafe(32)
            self.entries[token] = (scope, now + self.ttl, snapshot)
            while len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
            return token

    def get(self, scope, token):
        if self.valid_scope(scope) and isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            with self.lock:
                self._expire(self.now())
                entry = self.entries.get(token)
                if entry and secrets.compare_digest(entry[0], scope):
                    self.entries.move_to_end(token)
                    return entry[2]
        raise DocumentQuestionError(410, "Belge oturumu sona erdi. Lütfen belgeyi yeniden yükleyin.")

    def match(self, scope, file_digest, pipeline_version):
        """Reuse an identical upload within its own conversation."""
        if not self.valid_scope(scope) or not file_digest:
            return None
        with self.lock:
            self._expire(self.now())
            for token, (owner, _, snapshot) in self.entries.items():
                if (secrets.compare_digest(owner, scope) and snapshot.file_digest == file_digest
                        and snapshot.pipeline_version == pipeline_version):
                    return token, snapshot
        return None


document_reuse = DocumentReuse()
