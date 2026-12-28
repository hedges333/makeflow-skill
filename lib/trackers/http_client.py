"""Shared stdlib JSON/HAL+JSON HTTP transport helper for external trackers (GH-305).

Provides strict URL scheme and origin validation (SCAR-LANG-PYTHON-WIRE-0002),
same-origin redirect auth preservation (SCAR-AUTH-0002), finite request
timeouts, non-NaN JSON serialization, credential redaction on errors, and an
injectable transport hook for hermetic unit testing.
"""

import base64
from dataclasses import dataclass
import json
import math
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request

_AUTH_HEADER_NAMES: Tuple[str, ...] = (
    "Authorization",
    "Private-token",
    "X-Api-Key",
)
_AUTH_HEADER_NAMES_LOWER = frozenset(
    name.lower() for name in _AUTH_HEADER_NAMES
)

HttpTransport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], float],
    "HttpApiResponse",
]


@dataclass(frozen=True)
class HttpApiResponse:
  """Structured outcome of an external tracker HTTP JSON request.

  Attributes:
    ok: True when the server returned a 2xx HTTP status code.
    status_code: HTTP status code (or ``0`` on client/transport errors).
    data: Decoded JSON payload when present, otherwise None.
    error: Redacted human-readable error message when ``ok`` is False.
    headers: Optional normalized response headers mapping.
  """

  ok: bool
  status_code: int
  data: Any = None
  error: str = ""
  headers: Tuple[Tuple[str, str], ...] = ()


def _normalize_origin_tuple(url: str) -> Tuple[str, str, int]:
  """Extracts normalized ``(scheme, hostname, effective_port)`` for origin checks."""
  parsed = urllib.parse.urlparse(url)
  scheme = (parsed.scheme or "").lower()
  hostname = (parsed.hostname or "").lower()
  try:
    raw_port = parsed.port
  except ValueError:
    return ("", "", -1)
  if raw_port is not None:
    port = raw_port
  elif scheme == "https":
    port = 443
  elif scheme == "http":
    port = 80
  else:
    port = -1
  return (scheme, hostname, port)


def redact_secret(text: str, secrets: Sequence[str]) -> str:
  """Replaces non-empty secret tokens in ``text`` with ``[REDACTED]``.

  Args:
    text: Diagnostic message or HTTP error body string.
    secrets: Sequence of secret strings to scrub before logging or returning.

  Returns:
    Sanitized string with every matching secret token redacted.
  """
  sanitized = str(text or "")
  if not sanitized:
    return ""
  for secret in secrets:
    if isinstance(secret, str) and secret:
      sanitized = sanitized.replace(secret, "[REDACTED]")
  return sanitized


def _redact_json_value(value: Any, secrets: Sequence[str]) -> Any:
  """Recursively redacts configured secret strings inside JSON structures."""
  if not secrets:
    return value
  if isinstance(value, str):
    return redact_secret(value, secrets)
  if isinstance(value, list):
    return [_redact_json_value(item, secrets) for item in value]
  if isinstance(value, tuple):
    return tuple(_redact_json_value(item, secrets) for item in value)
  if isinstance(value, dict):
    return {
        k: _redact_json_value(v, secrets) for k, v in value.items()
    }
  return value


def build_tracker_api_url(base_url: str, endpoint: str) -> str:
  """Builds a validated tracker API URL preserving base subpaths and origin.

  Enforces ``SCAR-LANG-PYTHON-WIRE-0002`` by requiring ``https://`` or
  ``http://`` on ``base_url``, rejecting scheme or authority prefixes in
  ``endpoint``, preserving base path prefixes, and asserting identical parsed
  scheme and netloc on the final URL.

  Args:
    base_url: Configured tracker instance base URL (may include a subpath).
    endpoint: Relative API endpoint path (for example ``"/api/v3/users/me"``).

  Returns:
    Validated absolute HTTP or HTTPS URL string.

  Raises:
    ValueError: If ``base_url`` or ``endpoint`` violates scheme or origin rules.
  """
  raw_base = (base_url or "").strip()
  parsed_base = urllib.parse.urlparse(raw_base)
  base_scheme = (parsed_base.scheme or "").lower()
  if (
      base_scheme not in ("https", "http")
      or not parsed_base.netloc
      or not parsed_base.hostname
  ):
    raise ValueError(
        f"Invalid tracker base URL '{base_url}'. Expected https:// or http:// origin."
    )

  raw_ep = (endpoint or "").strip()
  if not raw_ep:
    raise ValueError("Tracker API endpoint must be a non-empty relative path.")
  if "://" in raw_ep or raw_ep.startswith("//"):
    raise ValueError(
        f"Tracker API endpoint '{endpoint}' must be a relative path without scheme or host."
    )

  clean_ep = raw_ep.lstrip("/")
  base_prefix = raw_base.rstrip("/")
  full_url = f"{base_prefix}/{clean_ep}"

  parsed_full = urllib.parse.urlparse(full_url)
  if (
      (parsed_full.scheme or "").lower() != base_scheme
      or (parsed_full.netloc or "").lower() != parsed_base.netloc.lower()
  ):
    raise ValueError(
        f"Constructed tracker URL '{full_url}' changed origin from '{base_url}'."
    )
  return full_url


class _SameOriginAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
  """Redirect handler preserving auth headers only on exact same-origin hops (SCAR-AUTH-0002)."""

  def redirect_request(
      self,
      req: urllib.request.Request,
      fp: Any,
      code: int,
      msg: str,
      headers: Any,
      newurl: str,
  ) -> Optional[urllib.request.Request]:
    """Constructs a redirected request retaining auth only on identical origins.

    Args:
      req: Original ``urllib.request.Request``.
      fp: Response file pointer.
      code: HTTP redirect status code.
      msg: HTTP status reason string.
      headers: Response headers mapping.
      newurl: Target redirect URL string.

    Returns:
      Redirected ``urllib.request.Request``, or None when not redirected.
    """
    redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
    if redirected is None:
      return None

    orig_auth: Dict[str, Tuple[str, str]] = {}
    for hdr_map in (req.headers, req.unredirected_hdrs):
      for key, val in list(hdr_map.items()):
        if key.lower() in _AUTH_HEADER_NAMES_LOWER and val:
          orig_auth[key.lower()] = (key, val)

    for hdr_map in (redirected.headers, redirected.unredirected_hdrs):
      for key in list(hdr_map.keys()):
        if key.lower() in _AUTH_HEADER_NAMES_LOWER:
          del hdr_map[key]

    orig_origin = _normalize_origin_tuple(req.full_url)
    dest_origin = _normalize_origin_tuple(newurl)
    if orig_origin == dest_origin and orig_origin[0] in ("https", "http"):
      for orig_key, orig_val in orig_auth.values():
        redirected.add_unredirected_header(orig_key, orig_val)
    return redirected


class TrackerHttpClient:
  """Zero-dependency stdlib JSON/HAL+JSON HTTP client for external trackers."""

  def __init__(
      self,
      base_url: str,
      *,
      basic_auth: Optional[Tuple[str, str]] = None,
      bearer_token: str = "",
      default_headers: Optional[Mapping[str, str]] = None,
      default_timeout: float = 15.0,
      transport: Optional[HttpTransport] = None,
      opener: Optional[Any] = None,
  ) -> None:
    """Initializes a bounded, credential-redacting JSON HTTP client.

    Args:
      base_url: Validated tracker base URL (for example ``https://pm.example.com``).
      basic_auth: Optional ``(username, password)`` tuple for HTTP Basic Auth.
      bearer_token: Optional Bearer token for ``Authorization: Bearer`` auth.
      default_headers: Optional default HTTP headers added to every request.
      default_timeout: Default finite timeout in seconds (must be ``> 0``).
      transport: Optional injectable callable replacing network calls in tests.
      opener: Optional ``urllib.request.OpenerDirector``-compatible opener.
    """
    self.base_url: str = (base_url or "").strip()
    self._default_timeout: float = default_timeout
    self._transport: Optional[HttpTransport] = transport
    self._opener: Any = (
        opener
        if opener is not None
        else urllib.request.build_opener(_SameOriginAuthRedirectHandler())
    )
    self._headers: Dict[str, str] = {
        "Accept": "application/hal+json, application/json",
    }
    if default_headers:
      self._headers.update(default_headers)

    secrets: list[str] = []
    if basic_auth is not None:
      user, password = basic_auth
      raw_pair = f"{user}:{password}".encode("utf-8")
      encoded = base64.b64encode(raw_pair).decode("ascii")
      self._headers["Authorization"] = f"Basic {encoded}"
      if password:
        secrets.append(password)
      if encoded:
        secrets.append(encoded)
    elif bearer_token:
      self._headers["Authorization"] = f"Bearer {bearer_token}"
      secrets.append(bearer_token)
    self._secrets: Tuple[str, ...] = tuple(secrets)

  def _redact(self, message: str) -> str:
    """Redacts configured credentials from ``message``."""
    return redact_secret(message, self._secrets)

  def _redact_data(self, data: Any) -> Any:
    """Recursively redacts configured credentials inside JSON error data."""
    return _redact_json_value(data, self._secrets)

  def _execute_urllib(
      self,
      method: str,
      url: str,
      headers: Mapping[str, str],
      body_bytes: Optional[bytes],
      timeout: float,
  ) -> HttpApiResponse:
    """Executes one HTTP request over ``urllib.request`` with error redaction."""
    req = urllib.request.Request(
        url,
        data=body_bytes,
        headers=dict(headers),
        method=method.upper(),
    )
    try:
      with self._opener.open(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        raw_text = resp.read().decode("utf-8", errors="replace")
        resp_headers_obj = getattr(resp, "headers", None)
        resp_headers: Tuple[Tuple[str, str], ...] = (
            tuple(resp_headers_obj.items())
            if resp_headers_obj is not None and hasattr(resp_headers_obj, "items")
            else ()
        )
        parsed = json.loads(raw_text) if raw_text.strip() else None
        return HttpApiResponse(
            ok=200 <= status < 300,
            status_code=status,
            data=parsed,
            headers=resp_headers,
        )
    except urllib.error.HTTPError as exc:
      err_body = ""
      parsed_err: Any = None
      try:
        try:
          err_body = exc.read().decode("utf-8", errors="replace").strip()
        except OSError:
          err_body = ""
      finally:
        try:
          exc.close()
        except OSError:
          pass
      redacted_body = self._redact(err_body)
      if redacted_body:
        try:
          parsed_err = self._redact_data(json.loads(redacted_body))
        except (json.JSONDecodeError, ValueError):
          parsed_err = None
      return HttpApiResponse(
          ok=False,
          status_code=int(getattr(exc, "code", 0) or 0),
          data=parsed_err,
          error=redacted_body or self._redact(str(exc)),
      )
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
      return HttpApiResponse(
          ok=False,
          status_code=0,
          data=None,
          error=self._redact(str(exc)),
      )

  def request_json(
      self,
      method: str,
      endpoint: str,
      *,
      payload: Optional[Mapping[str, Any]] = None,
      params: Optional[Mapping[str, Any]] = None,
      headers: Optional[Mapping[str, str]] = None,
      timeout: Optional[float] = None,
  ) -> HttpApiResponse:
    """Sends a validated JSON/HAL+JSON HTTP request and returns ``HttpApiResponse``.

    Args:
      method: HTTP verb (``GET``, ``POST``, ``PATCH``, ``PUT``, ``DELETE``).
      endpoint: Relative API endpoint path (for example ``"/api/v3/work_packages/1"``).
      payload: Optional JSON-serializable request body mapping.
      params: Optional query string parameters mapping.
      headers: Optional per-request header overrides.
      timeout: Optional finite timeout in seconds (must be ``> 0``).

    Returns:
      Frozen ``HttpApiResponse`` with decoded JSON payload or redacted error.
    """
    eff_timeout = self._default_timeout if timeout is None else timeout
    if (
        isinstance(eff_timeout, bool)
        or not isinstance(eff_timeout, (int, float))
        or not math.isfinite(float(eff_timeout))
        or float(eff_timeout) <= 0.0
    ):
      return HttpApiResponse(
          ok=False,
          status_code=0,
          error="HTTP request timeout must be a finite positive number.",
      )

    try:
      full_url = build_tracker_api_url(self.base_url, endpoint)
    except ValueError as exc:
      return HttpApiResponse(
          ok=False,
          status_code=0,
          error=self._redact(str(exc)),
      )

    if params:
      filtered = {
          k: v for k, v in params.items() if v is not None and v != ""
      }
      if filtered:
        query_str = urllib.parse.urlencode(filtered, doseq=True)
        sep = "&" if "?" in full_url else "?"
        full_url = f"{full_url}{sep}{query_str}"

    req_headers = dict(self._headers)
    if headers:
      req_headers.update(headers)

    body_bytes: Optional[bytes] = None
    if payload is not None:
      try:
        body_bytes = json.dumps(payload, allow_nan=False).encode("utf-8")
      except (TypeError, ValueError) as exc:
        return HttpApiResponse(
            ok=False,
            status_code=0,
            error=self._redact(f"Invalid JSON request payload: {exc}"),
        )
      req_headers.setdefault("Content-Type", "application/json")

    if self._transport is not None:
      resp = self._transport(
          method.upper(), full_url, req_headers, body_bytes, float(eff_timeout)
      )
      if not resp.ok:
        return HttpApiResponse(
            ok=False,
            status_code=resp.status_code,
            data=self._redact_data(resp.data),
            error=self._redact(resp.error),
            headers=resp.headers,
        )
      return resp

    return self._execute_urllib(
        method.upper(), full_url, req_headers, body_bytes, float(eff_timeout)
    )


__all__ = [
    "HttpApiResponse",
    "HttpTransport",
    "TrackerHttpClient",
    "build_tracker_api_url",
    "redact_secret",
]
