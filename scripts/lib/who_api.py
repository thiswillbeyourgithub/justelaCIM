"""A minimal client for the WHO ICD API (v2), online or in the local container.

Two scripts talk to the same API through this one client:

- `fetch_cim10_en.py` reads ICD-10 2019 in English from the ONLINE API, which
  needs OAuth2 client credentials (the container does not serve ICD-10);
- `fetch_icd11.py` reads ICD-11 MMS from the LOCAL container started by
  `scripts/run_icd_api.sh`, which needs no token.

Only the standard library is used (urllib), so the scripts stay light. Requests
are retried with a backoff because the online API answers the odd 5xx or
connection reset during a walk of tens of thousands of entities, and one lost
request must not abort a twenty-minute fetch.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from loguru import logger

TOKEN_URL = "https://icdaccessmanagement.who.int/connect/token"
ONLINE_BASE = "https://id.who.int"


class WhoApi:
    """Thread-safe GET client for the ICD API.

    Parameters
    ----------
    base : str
        Base URL: `https://id.who.int` online, `http://127.0.0.1:8382` locally.
        Entity URIs returned by the API always start with `http://id.who.int`,
        whatever server answered, so `get` rewrites that prefix onto `base`.
    use_token : bool
        Whether to fetch and send an OAuth2 bearer token. Needed online only.
        The credentials come from ICD_CLIENT_ID and ICD_CLIENT_SECRET.
    retries : int
        Attempts per request before giving up.
    """

    def __init__(self, *, base: str, use_token: bool, retries: int = 5) -> None:
        self.base = base.rstrip("/")
        self.use_token = use_token
        self.retries = retries
        self._token: str | None = None
        self._token_at = 0.0
        self._lock = threading.Lock()

    def _get_token(self, *, force: bool = False) -> str:
        """Return a valid bearer token, fetching a new one when it is about to expire.

        WHO tokens last one hour. A new one is fetched after 50 minutes, or at once
        when a request came back 401 (`force`), so a long walk never stalls on an
        expired token.
        """
        with self._lock:
            if force or self._token is None or time.time() - self._token_at > 50 * 60:
                client_id = os.environ.get("ICD_CLIENT_ID")
                secret = os.environ.get("ICD_CLIENT_SECRET")
                if not client_id or not secret:
                    raise SystemExit(
                        "ICD_CLIENT_ID and ICD_CLIENT_SECRET are not set "
                        "(put them in the repo's root .env, see README)"
                    )
                body = urllib.parse.urlencode(
                    {
                        "client_id": client_id,
                        "client_secret": secret,
                        "scope": "icdapi_access",
                        "grant_type": "client_credentials",
                    }
                ).encode()
                with urllib.request.urlopen(TOKEN_URL, data=body, timeout=30) as resp:
                    self._token = json.load(resp)["access_token"]
                self._token_at = time.time()
            return self._token

    def url(self, uri_or_path: str) -> str:
        """Map an entity URI (`http://id.who.int/icd/...`) or a path onto `base`."""
        for prefix in ("http://id.who.int", "https://id.who.int"):
            if uri_or_path.startswith(prefix):
                uri_or_path = uri_or_path[len(prefix):]
                break
        return self.base + uri_or_path

    def get(self, uri_or_path: str, *, lang: str, params: dict | None = None) -> dict:
        """GET one resource as JSON in the given language.

        Parameters
        ----------
        uri_or_path : str
            An entity URI as found in the API's own answers, or a path.
        lang : str
            `Accept-Language`, e.g. "en" or "fr".
        params : dict, optional
            Query string parameters (e.g. `{"include": "ancestor"}`).

        Returns
        -------
        dict
            The decoded JSON.

        Raises
        ------
        urllib.error.HTTPError
            On a 404 (not retried: the entity does not exist) or when every
            retry failed.
        """
        url = self.url(uri_or_path)
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        delay = 1.0
        for attempt in range(1, self.retries + 1):
            headers = {
                "API-Version": "v2",
                "Accept": "application/json",
                "Accept-Language": lang,
            }
            if self.use_token:
                headers["Authorization"] = "Bearer " + self._get_token()
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    raise
                if err.code == 401 and self.use_token:
                    self._get_token(force=True)
                if attempt == self.retries:
                    raise
                logger.warning(f"HTTP {err.code} on {url}, retry {attempt}/{self.retries}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
                if attempt == self.retries:
                    raise
                logger.warning(f"{err!r} on {url}, retry {attempt}/{self.retries}")
            time.sleep(delay)
            delay = min(delay * 2, 30)
        raise RuntimeError("unreachable")
