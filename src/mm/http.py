"""Minimal HTTP client (stdlib only): timeouts, retry with jitter, multipart.

Contract:
    Http(transport, sleep).request(method, url, headers, form=, json_body=, files=)
      -> Response(status, headers, body). Retries 429 and 5xx and network errors
      up to `retries` times, honoring a `retry-after` header (capped), else
      exponential backoff with jitter. 4xx (other than 429) is returned at
      once: the caller decides. The transport is injectable so tests never
      touch the network.

Failure modes:
    HttpError after retries are exhausted (carries the last status/body).
"""
from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

RETRY_STATUSES = {429, 500, 502, 503, 504}


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""

    def json(self):
        return json.loads(self.body or b"null")

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class HttpError(Exception):
    def __init__(self, msg: str, status: int | None = None, body: bytes = b""):
        super().__init__(msg)
        self.status, self.body = status, body


class Transport(Protocol):
    def send(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> Response: ...


class UrlTransport:  # pragma: no cover - real network
    def send(self, method, url, headers, body, timeout):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
        except urllib.error.HTTPError as e:
            return Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())


def multipart(fields: dict, files: dict[str, Path]) -> tuple[bytes, str]:
    boundary = "mm-" + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, path in files.items():
        ctype = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".png": "image/png"}.get(Path(path).suffix.lower(), "application/octet-stream")
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{Path(path).name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode()
        out += Path(path).read_bytes() + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


class Http:
    def __init__(self, transport: Transport | None = None, sleep: Callable[[float], None] = time.sleep,
                 retries: int = 4, timeout: float = 30.0, max_wait: float = 60.0):
        self.transport = transport or UrlTransport()
        self.sleep, self.retries, self.timeout, self.max_wait = sleep, retries, timeout, max_wait

    def request(self, method: str, url: str, headers: dict | None = None, *, params: dict | None = None,
                form: dict | None = None, json_body=None, files: dict | None = None) -> Response:
        headers = dict(headers or {})
        body = None
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        if files:
            body, headers["Content-Type"] = multipart(form or {}, files)
        elif form is not None:
            body = urllib.parse.urlencode(form, doseq=True).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif json_body is not None:
            body = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"
        last: Response | None = None
        for attempt in range(self.retries + 1):
            try:
                last = self.transport.send(method, url, headers, body, self.timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = None
                err = str(e)
            else:
                if last.status not in RETRY_STATUSES:
                    return last
                err = f"HTTP {last.status}"
            if attempt == self.retries:
                break
            wait = None
            if last is not None and "retry-after" in last.headers:
                try:
                    wait = float(last.headers["retry-after"])
                except ValueError:
                    wait = None
            if wait is None:
                wait = min(2 ** attempt, 30) * (0.5 + random.random())
            self.sleep(min(wait, self.max_wait))
        raise HttpError(f"{method} {url.split('?')[0]} failed after {self.retries + 1} tries: {err}",
                        last.status if last else None, last.body if last else b"")
