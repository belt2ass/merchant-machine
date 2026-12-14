"""Etsy Open API v3 client: OAuth (PKCE) + the handful of endpoints we use.

Every path, header and field here is checked against Etsy's OpenAPI spec;
see docs/etsy_api_notes.md (with what is NOT verified).

Contract:
    pkce() / authorize_url() / exchange_code(): one-time connect, run by you.
    TokenStore: data/etsy_token.json, file mode 0600, never committed
      (data/ is gitignored and blocked by the pre-commit hook).
    EtsyClient: refreshes the 1-hour access token automatically (once per call
      on 401 too). Methods return parsed JSON.

Failure modes:
    EtsyNotConnected: no keys in .env or no token: run `mm etsy connect`.
    EtsyError: any non-2xx answer, with Etsy's own error text.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
from pathlib import Path

from ..http import Http, Response

BASE = "https://openapi.etsy.com"
AUTHORIZE_URL = "https://www.etsy.com/oauth/connect"
TOKEN_URL = BASE + "/v3/public/oauth/token"  # spec; the auth page says api.etsy.com (see notes)
SCOPES = ["listings_r", "listings_w", "shops_r", "transactions_r"]


class EtsyNotConnected(Exception):
    pass


class EtsyError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


def pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(keystring: str, redirect_uri: str, state: str, challenge: str, scopes=SCOPES) -> str:
    if not redirect_uri.startswith("https://"):
        raise EtsyError("Etsy requires an https:// redirect URI (register it on your Etsy app)")
    q = {"response_type": "code", "client_id": keystring, "redirect_uri": redirect_uri, "scope": " ".join(scopes),
         "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def parse_redirect(url: str, expected_state: str) -> str:
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url.strip()).query)
    if "error" in q:
        raise EtsyError(f"Etsy said: {q['error'][0]} {q.get('error_description', [''])[0]}")
    if q.get("state", [None])[0] != expected_state:
        raise EtsyError("state mismatch: paste the URL from THIS connect attempt")
    if "code" not in q:
        raise EtsyError("no ?code= in that URL")
    return q["code"][0]


def _err(r: Response) -> str:
    try:
        j = r.json()
        return j.get("error") or j.get("error_description") or json.dumps(j)[:300]
    except Exception:
        return r.body[:300].decode(errors="replace")


class TokenStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict | None:
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def save(self, tok: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(tok, f)
        os.replace(tmp, self.path)


def _token_record(j: dict, now: float, prev: dict | None = None) -> dict:
    rec = dict(prev or {})
    rec.update(access_token=j["access_token"], refresh_token=j["refresh_token"],
               expires_at=now + int(j.get("expires_in", 3600)) - 60, refresh_expires_at=now + 90 * 86400,
               user_id=int(j["access_token"].split(".")[0]))
    return rec


def exchange_code(http: Http, keystring: str, redirect_uri: str, code: str, verifier: str,
                  token_url: str = TOKEN_URL, now: float | None = None) -> dict:
    r = http.request("POST", token_url, form={"grant_type": "authorization_code", "client_id": keystring,
                                               "redirect_uri": redirect_uri, "code": code, "code_verifier": verifier})
    if not r.ok:
        raise EtsyError(f"token exchange failed: {_err(r)}", r.status)
    return _token_record(r.json(), now if now is not None else time.time())


class EtsyClient:
    def __init__(self, keystring: str | None, shared_secret: str | None, store: TokenStore, http: Http | None = None,
                 token_url: str = TOKEN_URL, clock=time.time):
        if not keystring or not shared_secret:
            raise EtsyNotConnected("ETSY_API_KEY and ETSY_SHARED_SECRET must be set in .env")
        self.keystring, self.secret = keystring, shared_secret
        self.store, self.http, self.token_url, self.clock = store, http or Http(), token_url, clock

    # ---- auth
    def _token(self, force_refresh: bool = False) -> dict:
        tok = self.store.load()
        if not tok:
            raise EtsyNotConnected("not connected to Etsy yet: run  mm etsy connect")
        if force_refresh or self.clock() >= tok["expires_at"]:
            if self.clock() >= tok.get("refresh_expires_at", 0):
                raise EtsyNotConnected("Etsy login expired (90 days): run  mm etsy connect  again")
            r = self.http.request("POST", self.token_url, form={"grant_type": "refresh_token",
                                                                "client_id": self.keystring,
                                                                "refresh_token": tok["refresh_token"]})
            if not r.ok:
                raise EtsyNotConnected(f"token refresh failed ({_err(r)}): run  mm etsy connect")
            tok = _token_record(r.json(), self.clock(), tok)
            self.store.save(tok)
        return tok

    def _headers(self, auth: bool, force_refresh: bool = False) -> dict:
        h = {"x-api-key": f"{self.keystring}:{self.secret}", "Accept": "application/json"}
        if auth:
            h["Authorization"] = "Bearer " + self._token(force_refresh)["access_token"]
        return h

    def call(self, method: str, path: str, auth: bool = True, ok=(200, 201), **kw):
        r = self.http.request(method, BASE + path, self._headers(auth), **kw)
        if r.status == 401 and auth:
            r = self.http.request(method, BASE + path, self._headers(auth, force_refresh=True), **kw)
        if r.status not in ok:
            raise EtsyError(f"{method} {path} -> {r.status}: {_err(r)}", r.status)
        return r.json() if r.body else None

    # ---- endpoints
    def shop_id(self) -> int:
        tok = self._token()
        if tok.get("shop_id"):
            return tok["shop_id"]
        me = self.call("GET", "/v3/application/users/me")
        if not me.get("shop_id"):
            raise EtsyError("this Etsy account has no shop yet")
        tok["shop_id"] = me["shop_id"]
        self.store.save(tok)
        return me["shop_id"]

    def taxonomy_nodes(self) -> list[dict]:
        return self.call("GET", "/v3/application/seller-taxonomy/nodes", auth=False)["results"]

    def create_draft(self, fields: dict) -> dict:
        return self.call("POST", f"/v3/application/shops/{self.shop_id()}/listings", form=fields)

    def upload_image(self, listing_id: int, path: Path, rank: int, alt_text: str = "") -> dict:
        return self.call("POST", f"/v3/application/shops/{self.shop_id()}/listings/{listing_id}/images",
                         form={"rank": rank, "alt_text": alt_text[:500]}, files={"image": path})

    def upload_file(self, listing_id: int, path: Path, rank: int) -> dict:
        return self.call("POST", f"/v3/application/shops/{self.shop_id()}/listings/{listing_id}/files",
                         form={"name": Path(path).name, "rank": rank}, files={"file": path})

    def set_personalization(self, listing_id: int, question: str, instructions: str, max_chars: int) -> dict:
        body = {"personalization_questions": [{"question_text": question[:45], "instructions": instructions,
                                               "question_type": "text_input", "required": True,
                                               "max_allowed_characters": max_chars}]}
        return self.call("POST", f"/v3/application/shops/{self.shop_id()}/listings/{listing_id}/personalization",
                         json_body=body)

    def activate(self, listing_id: int) -> dict:
        return self.call("PATCH", f"/v3/application/shops/{self.shop_id()}/listings/{listing_id}",
                         form={"state": "active"})

    def receipts(self, min_created: int, limit: int = 100) -> list[dict]:
        out, offset = [], 0
        while True:
            page = self.call("GET", f"/v3/application/shops/{self.shop_id()}/receipts",
                             params={"min_created": min_created, "was_paid": "true", "limit": limit,
                                     "offset": offset, "sort_on": "created", "sort_order": "asc"})
            out += page.get("results", [])
            offset += limit
            if offset >= page.get("count", 0) or not page.get("results"):
                return out
