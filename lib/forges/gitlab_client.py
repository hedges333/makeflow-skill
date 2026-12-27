"""Shared GitLab CE/EE URL parser and REST v4 / GraphQL transport client (GH-312).

Provides cohesive GitLab remote URL parsing with nested subgroup URL encoding,
strict URL scheme and netloc validation (SCAR-LANG-PYTHON-WIRE-0002),
same-origin redirect auth header handling (SCAR-AUTH-0002), and dual transport
over Python standard-library ``urllib.request`` and the official ``glab`` CLI.
"""

from dataclasses import dataclass
import json
import os
import re
import shutil
import subprocess
from typing import Any, Dict, Mapping, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_GITLAB_TOKEN_ENV_VAR = "GITLAB_TOKEN"
_FALLBACK_GITLAB_TOKEN_ENV_VARS: Tuple[str, ...] = ("GITLAB_TOKEN", "GL_TOKEN")
_SCP_REMOTE_RE = re.compile(
    r"\A(?:[^@\s/:]+@)?(?P<host>[A-Za-z0-9.-]+):(?P<path>[^/\s].*)\Z"
)
_AUTH_HEADER_NAMES: Tuple[str, ...] = ("Authorization", "Private-token")


@dataclass(frozen=True)
class GitLabRemoteInfo:
  """Normalized GitLab instance and nested subgroup project coordinates.

  Attributes:
    scheme: Validated HTTP scheme (``"https"`` or ``"http"``).
    host: Hostname with optional non-SSH HTTP/HTTPS port.
    project_path: Unencoded project path including nested subgroups
      (for example ``"org/team/subteam/repo"``).
    encoded_project_path: URL-encoded project path for GitLab REST v4
      endpoints (for example ``"org%2Fteam%2Fsubteam%2Frepo"``).
    base_url: Base origin URL without trailing slash
      (for example ``"https://gitlab.example.com"``).
  """

  scheme: str
  host: str
  project_path: str
  encoded_project_path: str
  base_url: str


@dataclass(frozen=True)
class GitLabApiResponse:
  """Structured outcome of a GitLab REST v4 or GraphQL request.

  Attributes:
    ok: True when the API request succeeded with a 2xx status or exit code 0.
    status_code: HTTP status code (or ``0`` for transport or CLI failures).
    data: Decoded JSON response payload when available, otherwise None.
    error: Human-readable error message when ``ok`` is False.
    transport: Transport label (``"urllib"``, ``"glab"``, or ``"none"``).
  """

  ok: bool
  status_code: int
  data: Any = None
  error: str = ""
  transport: str = "none"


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


def _strip_userinfo_netloc(parsed: urllib.parse.ParseResult) -> str:
  """Rebuilds ``host[:port]`` from a parsed URL without leaking userinfo."""
  hostname = (parsed.hostname or "").strip().lower()
  if not hostname:
    return ""
  if ":" in hostname and not hostname.startswith("["):
    hostname = f"[{hostname}]"
  try:
    port = parsed.port
  except ValueError:
    return ""
  if port is not None:
    return f"{hostname}:{port}"
  return hostname


def _normalize_project_path(raw_path: str) -> str:
  """Cleans a GitLab project path and requires at least namespace/project."""
  cleaned = (raw_path or "").strip().strip("/")
  if cleaned.lower().endswith(".git"):
    cleaned = cleaned[:-4]
  cleaned = cleaned.strip("/")
  if not cleaned or "/" not in cleaned:
    return ""
  segments = [seg for seg in cleaned.split("/") if seg]
  if len(segments) < 2:
    return ""
  if any(seg in (".", "..") for seg in segments):
    return ""
  return "/".join(segments)


def parse_gitlab_remote_url(
    remote_url: str,
    *,
    default_scheme: str = "https",
) -> Optional[GitLabRemoteInfo]:
  """Parses a GitLab SSH or HTTPS remote URL including nested subgroups.

  Supports SCP-style SSH (``git@host:org/team/subteam/repo.git``), ``ssh://``
  URLs, and ``https://`` or ``http://`` URLs while rejecting local filesystem
  paths, ``file://`` URLs, unsupported schemes, and single-segment paths.

  Args:
    remote_url: Raw Git remote URL string.
    default_scheme: Scheme used for SSH remotes (``"https"`` or ``"http"``).

  Returns:
    ``GitLabRemoteInfo`` when ``remote_url`` is a valid Git remote URL,
    otherwise None.
  """
  cleaned = (remote_url or "").strip()
  if not cleaned:
    return None
  lowered = cleaned.lower()
  if lowered.startswith(("file://", "/", "./", "../", "~")):
    return None

  eff_scheme = "http" if (default_scheme or "").lower() == "http" else "https"
  scheme = eff_scheme
  host = ""
  raw_path = ""

  if "://" in cleaned:
    parsed = urllib.parse.urlparse(cleaned)
    parsed_scheme = (parsed.scheme or "").lower()
    if parsed_scheme in ("https", "http"):
      scheme = parsed_scheme
      host = _strip_userinfo_netloc(parsed)
      raw_path = parsed.path or ""
    elif parsed_scheme in ("ssh", "git+ssh"):
      hostname = (parsed.hostname or "").strip().lower()
      if not hostname:
        return None
      scheme = eff_scheme
      host = hostname
      raw_path = parsed.path or ""
    else:
      return None
  else:
    scp_match = _SCP_REMOTE_RE.fullmatch(cleaned)
    if not scp_match:
      return None
    host = scp_match.group("host").strip().lower()
    raw_path = scp_match.group("path")

  project_path = _normalize_project_path(raw_path)
  if not host or not project_path:
    return None

  encoded_path = urllib.parse.quote(project_path, safe="")
  base_url = f"{scheme}://{host}"
  return GitLabRemoteInfo(
      scheme=scheme,
      host=host,
      project_path=project_path,
      encoded_project_path=encoded_path,
      base_url=base_url,
  )


def build_gitlab_api_url(base_url: str, endpoint: str) -> str:
  """Constructs a validated GitLab API URL without host or scheme overrides.

  Enforces ``SCAR-LANG-PYTHON-WIRE-0002`` by validating ``base_url`` schemes
  (``https`` or ``http``), rejecting scheme or authority prefixes in
  ``endpoint``, and confirming the final parsed scheme and netloc match
  ``base_url``.

  Args:
    base_url: Validated GitLab instance base URL.
    endpoint: Relative API path (for example ``"/api/v4/version"``).

  Returns:
    Validated absolute API URL string.

  Raises:
    ValueError: When ``base_url`` or ``endpoint`` fails scheme or origin checks.
  """
  parsed_base = urllib.parse.urlparse((base_url or "").strip())
  base_scheme = (parsed_base.scheme or "").lower()
  if base_scheme not in ("https", "http") or not parsed_base.netloc:
    raise ValueError(
        f"Invalid GitLab base URL '{base_url}'. Expected https:// or http:// origin."
    )

  raw_ep = (endpoint or "").strip()
  if not raw_ep:
    raise ValueError("GitLab API endpoint must be a non-empty relative path.")
  if "://" in raw_ep or raw_ep.startswith("//"):
    raise ValueError(
        f"GitLab API endpoint '{endpoint}' must be a relative path without scheme or host."
    )

  clean_ep = raw_ep.lstrip("/")
  base_prefix = base_url.strip().rstrip("/")
  full_url = f"{base_prefix}/{clean_ep}"

  parsed_full = urllib.parse.urlparse(full_url)
  if (
      (parsed_full.scheme or "").lower() != base_scheme
      or (parsed_full.netloc or "").lower() != parsed_base.netloc.lower()
  ):
    raise ValueError(
        f"Constructed GitLab URL '{full_url}' changed origin from '{base_url}'."
    )
  return full_url


class _SameOriginAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
  """Redirect handler preserving auth only on same-origin hops (SCAR-AUTH-0002)."""

  def redirect_request(
      self,
      req: urllib.request.Request,
      fp: Any,
      code: int,
      msg: str,
      headers: Any,
      newurl: str,
  ) -> Optional[urllib.request.Request]:
    """Builds a redirected request that keeps auth only on identical origins.

    Args:
      req: Original ``urllib.request.Request``.
      fp: Response file pointer.
      code: HTTP redirect status code.
      msg: HTTP status reason string.
      headers: Response headers mapping.
      newurl: Redirect destination URL.

    Returns:
      Redirected ``urllib.request.Request`` or None.
    """
    redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
    if redirected is None:
      return None

    orig_origin = _normalize_origin_tuple(req.full_url)
    dest_origin = _normalize_origin_tuple(newurl)
    if orig_origin == dest_origin and orig_origin[0] in ("https", "http"):
      for header_name in _AUTH_HEADER_NAMES:
        val = req.get_header(header_name)
        if val:
          redirected.add_unredirected_header(header_name, val)
    else:
      for header_name in _AUTH_HEADER_NAMES:
        redirected.remove_header(header_name)
    return redirected


def read_origin_remote_url(repo_root: str) -> str:
  """Reads ``git remote get-url origin`` for ``repo_root`` without network access.

  Args:
    repo_root: Git repository root directory path.

  Returns:
    Stripped origin URL string, or empty string when unavailable.
  """
  if not repo_root:
    return ""
  try:
    proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if proc.returncode == 0:
      return (proc.stdout or "").strip()
  except (subprocess.SubprocessError, OSError):
    return ""
  return ""


def _parse_host_override(raw_host: str) -> Tuple[str, str]:
  """Splits optional ``forge.host`` or ``tracker.baseUrl`` into ``(scheme, host)``."""
  cleaned = (raw_host or "").strip()
  if not cleaned:
    return ("", "")
  if "://" in cleaned:
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
      return ("", "")
    host = _strip_userinfo_netloc(parsed)
    return (scheme, host) if host else ("", "")
  host_only = cleaned.split("/", 1)[0].strip().lower()
  return ("https", host_only) if host_only else ("", "")


class GitLabClient:
  """Reusable GitLab CE/EE REST v4, GraphQL, and ``glab`` CLI transport client."""

  def __init__(
      self,
      repo_root: str = ".",
      config: Optional[Mapping[str, Any]] = None,
      *,
      remote_url: Optional[str] = None,
      env: Optional[Mapping[str, str]] = None,
      opener: Optional[Any] = None,
  ) -> None:
    """Initializes the GitLab transport collaborator.

    Args:
      repo_root: Git repository root directory path.
      config: Optional ``forge`` or ``tracker`` configuration mapping.
      remote_url: Optional explicit remote URL override (for offline tests).
      env: Optional environment mapping override.
      opener: Optional ``urllib.request.OpenerDirector``-compatible object.
    """
    self.repo_root: str = repo_root or "."
    self.config: Dict[str, Any] = (
        dict(config) if isinstance(config, Mapping) else {}
    )
    self._env: Mapping[str, str] = os.environ if env is None else env
    self._explicit_remote_url: Optional[str] = remote_url
    self._opener: Any = (
        opener
        if opener is not None
        else urllib.request.build_opener(_SameOriginAuthRedirectHandler())
    )

  @property
  def edition(self) -> str:
    """Returns normalized GitLab edition (``'ce'`` default or ``'ee'``).

    Returns:
      Normalized edition string (``"ce"`` or ``"ee"``).
    """
    raw = self.config.get("edition")
    if isinstance(raw, str) and raw.strip().lower() == "ee":
      return "ee"
    return "ce"

  def resolve_token(self) -> str:
    """Resolves the configured GitLab API token from environment variables.

    Returns:
      Non-empty token string, or empty string when no token env var is set.
    """
    configured_var = str(self.config.get("tokenEnvVar") or "").strip()
    if configured_var:
      val = str(self._env.get(configured_var) or "").strip()
      if val:
        return val
    for env_var in _FALLBACK_GITLAB_TOKEN_ENV_VARS:
      val = str(self._env.get(env_var) or "").strip()
      if val:
        return val
    return ""

  def has_token(self) -> bool:
    """Returns True when a GitLab API token is available in the environment.

    Returns:
      True when a non-empty GitLab token resolves, otherwise False.
    """
    return bool(self.resolve_token())

  def has_glab(self) -> bool:
    """Returns True when the ``glab`` CLI executable is available in PATH.

    Returns:
      True when ``shutil.which("glab")`` finds an executable, otherwise False.
    """
    return shutil.which("glab") is not None

  def resolve_remote_info(self) -> Optional[GitLabRemoteInfo]:
    """Resolves ``GitLabRemoteInfo`` from remote URL and config overrides.

    Returns:
      Normalized ``GitLabRemoteInfo`` when host and project path resolve,
      otherwise None.
    """
    raw_url = (
        self._explicit_remote_url
        if self._explicit_remote_url is not None
        else read_origin_remote_url(self.repo_root)
    )
    parsed = parse_gitlab_remote_url(raw_url) if raw_url else None

    host_override_raw = str(
        self.config.get("host") or self.config.get("baseUrl") or ""
    ).strip()
    override_scheme, override_host = _parse_host_override(host_override_raw)
    project_override = _normalize_project_path(
        str(self.config.get("project") or "")
    )

    if parsed is not None:
      scheme = override_scheme or parsed.scheme
      host = override_host or parsed.host
      project_path = project_override or parsed.project_path
      return GitLabRemoteInfo(
          scheme=scheme,
          host=host,
          project_path=project_path,
          encoded_project_path=urllib.parse.quote(project_path, safe=""),
          base_url=f"{scheme}://{host}",
      )

    if override_host and project_override:
      scheme = override_scheme or "https"
      return GitLabRemoteInfo(
          scheme=scheme,
          host=override_host,
          project_path=project_override,
          encoded_project_path=urllib.parse.quote(project_override, safe=""),
          base_url=f"{scheme}://{override_host}",
      )
    return None

  def resolve_base_url(self) -> Optional[str]:
    """Resolves the GitLab instance base URL even without a project path.

    Returns:
      Validated ``https://host`` or ``http://host`` base URL, or None.
    """
    info = self.resolve_remote_info()
    if info is not None:
      return info.base_url
    host_override_raw = str(
        self.config.get("host") or self.config.get("baseUrl") or ""
    ).strip()
    scheme, host = _parse_host_override(host_override_raw)
    if host:
      return f"{scheme or 'https'}://{host}"
    return None

  def check_glab_auth(self, *, timeout: float = 5.0) -> bool:
    """Checks whether ``glab auth status`` succeeds for the active GitLab host.

    Args:
      timeout: Bounded subprocess timeout in seconds.

    Returns:
      True when ``glab`` is installed and authenticated for the target host.
    """
    if not self.has_glab():
      return False
    info = self.resolve_remote_info()
    host = info.host if info is not None else ""
    if not host:
      host_override = str(
          self.config.get("host") or self.config.get("baseUrl") or ""
      ).strip()
      _, host = _parse_host_override(host_override)
    if not host:
      return False
    try:
      proc = subprocess.run(
          ["glab", "auth", "status", "--hostname", host],
          cwd=self.repo_root if os.path.isdir(self.repo_root) else None,
          env=dict(self._env),
          capture_output=True,
          text=True,
          check=False,
          timeout=timeout,
      )
      return proc.returncode == 0
    except (subprocess.SubprocessError, OSError):
      return False

  def _urllib_json_request(
      self,
      method: str,
      url: str,
      *,
      payload: Optional[Mapping[str, Any]] = None,
      headers: Optional[Mapping[str, str]] = None,
      timeout: float = 15.0,
  ) -> GitLabApiResponse:
    """Executes a bounded JSON HTTP request through the same-origin opener."""
    req_headers: Dict[str, str] = {"Accept": "application/json"}
    if headers:
      req_headers.update(headers)
    body_bytes: Optional[bytes] = None
    if payload is not None:
      body_bytes = json.dumps(payload).encode("utf-8")
      req_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(
        url,
        data=body_bytes,
        headers=req_headers,
        method=method.upper(),
    )
    try:
      with self._opener.open(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else None
        return GitLabApiResponse(
            ok=200 <= status < 300,
            status_code=status,
            data=parsed,
            transport="urllib",
        )
    except urllib.error.HTTPError as exc:
      err_body = ""
      try:
        err_body = exc.read().decode("utf-8", errors="replace").strip()
      except OSError:
        err_body = ""
      return GitLabApiResponse(
          ok=False,
          status_code=int(getattr(exc, "code", 0) or 0),
          data=None,
          error=err_body or str(exc),
          transport="urllib",
      )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
      return GitLabApiResponse(
          ok=False,
          status_code=0,
          data=None,
          error=str(exc),
          transport="urllib",
      )

  def _glab_api_request(
      self,
      method: str,
      endpoint: str,
      *,
      payload: Optional[Mapping[str, Any]] = None,
      timeout: float = 15.0,
  ) -> GitLabApiResponse:
    """Executes a bounded GitLab REST or GraphQL request via ``glab api``."""
    info = self.resolve_remote_info()
    host = info.host if info is not None else ""
    clean_ep = endpoint.lstrip("/")
    if clean_ep.startswith("api/v4/"):
      clean_ep = clean_ep[len("api/v4/") :]
    cmd = ["glab", "api"]
    if clean_ep == "api/graphql" or clean_ep == "graphql":
      cmd.append("graphql")
    else:
      cmd.append(clean_ep)
      if method.upper() != "GET":
        cmd.extend(["--method", method.upper()])
    if host:
      cmd.extend(["--hostname", host])
    stdin_text: Optional[str] = None
    if payload is not None:
      cmd.extend(["--input", "-"])
      stdin_text = json.dumps(payload)

    try:
      proc = subprocess.run(
          cmd,
          input=stdin_text,
          cwd=self.repo_root if os.path.isdir(self.repo_root) else None,
          env=dict(self._env),
          capture_output=True,
          text=True,
          check=False,
          timeout=timeout,
      )
    except (subprocess.SubprocessError, OSError) as exc:
      return GitLabApiResponse(
          ok=False,
          status_code=0,
          data=None,
          error=str(exc),
          transport="glab",
      )

    if proc.returncode != 0:
      stderr = (proc.stderr or "").strip()
      status_code = 0
      code_match = re.search(r"\b(401|403|404|409|422|500|502|503)\b", stderr)
      if code_match:
        status_code = int(code_match.group(1))
      return GitLabApiResponse(
          ok=False,
          status_code=status_code,
          data=None,
          error=stderr or f"glab api exited {proc.returncode}",
          transport="glab",
      )

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
      return GitLabApiResponse(
          ok=True, status_code=200, data=None, transport="glab"
      )
    try:
      parsed = json.loads(raw_out)
    except (json.JSONDecodeError, ValueError) as exc:
      return GitLabApiResponse(
          ok=False,
          status_code=0,
          data=None,
          error=f"Invalid JSON from glab api: {exc}",
          transport="glab",
      )
    return GitLabApiResponse(
        ok=True, status_code=200, data=parsed, transport="glab"
    )

  def rest_request(
      self,
      method: str,
      endpoint: str,
      *,
      payload: Optional[Mapping[str, Any]] = None,
      params: Optional[Mapping[str, Any]] = None,
      timeout: float = 15.0,
  ) -> GitLabApiResponse:
    """Sends a GitLab REST v4 request using direct HTTP or ``glab api``.

    Args:
      method: HTTP verb (``GET``, ``POST``, ``PUT``, ``DELETE``).
      endpoint: Relative REST v4 path (with or without ``/api/v4/`` prefix).
      payload: Optional JSON request body dictionary.
      params: Optional query string parameters.
      timeout: Bounded request timeout in seconds.

    Returns:
      ``GitLabApiResponse`` containing decoded JSON or structured error details.
    """
    clean_ep = (endpoint or "").strip().lstrip("/")
    if not clean_ep.startswith("api/v4/"):
      clean_ep = f"api/v4/{clean_ep}"
    if params:
      filtered = {k: v for k, v in params.items() if v is not None and v != ""}
      if filtered:
        query_str = urllib.parse.urlencode(filtered, doseq=True)
        sep = "&" if "?" in clean_ep else "?"
        clean_ep = f"{clean_ep}{sep}{query_str}"

    token = self.resolve_token()
    if token:
      base_url = self.resolve_base_url()
      if not base_url:
        return GitLabApiResponse(
            ok=False,
            status_code=0,
            error="Unable to resolve GitLab host URL for REST request.",
            transport="urllib",
        )
      try:
        full_url = build_gitlab_api_url(base_url, f"/{clean_ep}")
      except ValueError as exc:
        return GitLabApiResponse(
            ok=False,
            status_code=0,
            error=str(exc),
            transport="urllib",
        )
      return self._urllib_json_request(
          method,
          full_url,
          payload=payload,
          headers={"PRIVATE-TOKEN": token},
          timeout=timeout,
      )

    if self.has_glab():
      return self._glab_api_request(
          method, clean_ep, payload=payload, timeout=timeout
      )

    return GitLabApiResponse(
        ok=False,
        status_code=0,
        error=(
            "No GitLab authentication configured (set GITLAB_TOKEN or"
            " authenticate glab)."
        ),
        transport="none",
    )

  def graphql_request(
      self,
      query: str,
      variables: Optional[Mapping[str, Any]] = None,
      *,
      timeout: float = 15.0,
  ) -> GitLabApiResponse:
    """Sends a GitLab GraphQL query to ``/api/graphql``.

    Args:
      query: CE-safe GraphQL query document.
      variables: Optional GraphQL variables mapping.
      timeout: Bounded request timeout in seconds.

    Returns:
      ``GitLabApiResponse`` with decoded JSON payload or error details.
    """
    body: Dict[str, Any] = {"query": query}
    if variables is not None:
      body["variables"] = dict(variables)

    token = self.resolve_token()
    if token:
      base_url = self.resolve_base_url()
      if not base_url:
        return GitLabApiResponse(
            ok=False,
            status_code=0,
            error="Unable to resolve GitLab host URL for GraphQL request.",
            transport="urllib",
        )
      try:
        full_url = build_gitlab_api_url(base_url, "/api/graphql")
      except ValueError as exc:
        return GitLabApiResponse(
            ok=False,
            status_code=0,
            error=str(exc),
            transport="urllib",
        )
      return self._urllib_json_request(
          "POST",
          full_url,
          payload=body,
          headers={
              "Authorization": f"Bearer {token}",
              "PRIVATE-TOKEN": token,
          },
          timeout=timeout,
      )

    if self.has_glab():
      return self._glab_api_request(
          "POST", "api/graphql", payload=body, timeout=timeout
      )

    return GitLabApiResponse(
        ok=False,
        status_code=0,
        error=(
            "No GitLab authentication configured (set GITLAB_TOKEN or"
            " authenticate glab)."
        ),
        transport="none",
    )

  def probe_version(self, *, timeout: float = 5.0) -> GitLabApiResponse:
    """Probes ``GET /api/v4/version`` to verify GitLab reachability.

    Args:
      timeout: Bounded probe timeout in seconds.

    Returns:
      ``GitLabApiResponse`` containing version metadata when reachable.
    """
    return self.rest_request("GET", "/api/v4/version", timeout=timeout)


__all__ = [
    "DEFAULT_GITLAB_TOKEN_ENV_VAR",
    "GitLabApiResponse",
    "GitLabClient",
    "GitLabRemoteInfo",
    "build_gitlab_api_url",
    "parse_gitlab_remote_url",
    "read_origin_remote_url",
]
