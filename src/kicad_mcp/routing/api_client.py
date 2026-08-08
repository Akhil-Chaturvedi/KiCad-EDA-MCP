"""Freerouting REST API client.

Adapted from the official freerouting-python-client
(https://github.com/freerouting/freerouting-python-client, MIT License)
and the KiCad plugin's api_client.py (urllib-based).

Provides async/non-blocking PCB routing via a local or cloud Freerouting
API server.  This solves the 60-second MCP client timeout problem:
instead of running Freerouting synchronously via CLI, the AI starts a
background API server, enqueues a job, polls for completion, and
downloads results — each individual API call completes in <1 second.

Usage::

    from kicad_mcp.routing.api_client import FreeroutingApiClient

    client = FreeroutingApiClient(base_url="http://127.0.0.1:37864")
    session_id = client.create_session()
    job_id = client.enqueue_job(session_id, "My Board")
    client.upload_dsn(job_id, "board.dsn")
    client.update_job_settings(job_id, {"max_passes": 5})
    client.start_job(job_id)
    # ... poll get_job(job_id) until state == "COMPLETED" ...
    result = client.download_output(job_id, "board.ses")
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, Generator, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

# Job states that indicate the job is done (success or failure).
TERMINAL_JOB_STATES = frozenset({
    "COMPLETED", "CANCELLED", "FAILED", "TERMINATED", "TIMED_OUT", "INVALID",
})


class FreeroutingAPIError(Exception):
    """Raised for non-success API responses."""

    def __init__(self, status_code: Union[int, str], response_text: str):
        self.status_code = status_code
        self.response_text = response_text
        super().__init__(f"API request failed: {status_code} - {response_text}")


class FreeroutingConnectionError(Exception):
    """Raised when the server cannot be reached."""


def _parse_sse_stream(
    response: Any,
) -> Generator[Dict[str, Any], None, None]:
    """Parse Server-Sent Events from an HTTP response.

    Yields decoded JSON payloads from ``data:`` lines.
    """
    data_lines: List[str] = []
    for raw_line in response:
        if raw_line is None:
            continue
        line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else raw_line
        line = line.rstrip("\r\n")
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line == "" and data_lines:
            payload = "\n".join(data_lines)
            data_lines = []
            if not payload:
                continue
            try:
                yield json.loads(payload)
            except json.JSONDecodeError:
                yield {"raw": payload}
    if data_lines:
        payload = "\n".join(data_lines)
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            yield {"raw": payload}


class FreeroutingApiClient:
    """Client for the Freerouting REST API (v1).

    Works with both:
    - **Local self-hosted server** (``http://127.0.0.1:37864``) — no API key needed
    - **Cloud API** (``https://api.freerouting.app``) — requires API key

    Attributes:
        base_url: Full API base URL including version (e.g. ``http://127.0.0.1:37864/v1``).
        api_key: Optional Bearer token for cloud authentication.
        profile_id: UUID identifying the caller.
        host_name: Caller identity in ``<ToolName>/<Version>`` format.
    """

    DEFAULT_HOST_NAME = "KiCad-EDA-MCP/1.0"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:37864",
        version: str = "v1",
        api_key: Optional[str] = None,
        profile_id: Optional[str] = None,
        host_name: Optional[str] = None,
        timeout: int = 30,
    ):
        """Initialize the API client.

        Args:
            base_url: Server root URL without version suffix.
            version: API version (default ``v1``).
            api_key: Freerouting API key (required for cloud, optional for local).
            profile_id: UUID profile ID (auto-generated if ``None``).
            host_name: Caller identity (default ``KiCad-EDA-MCP/1.0``).
            timeout: Default HTTP request timeout in seconds.
        """
        self.base_url = f"{base_url.rstrip('/')}/{version}"
        self.api_key = api_key
        self.profile_id = profile_id or str(uuid.uuid4())
        self.host_name = host_name or self.DEFAULT_HOST_NAME
        self.timeout = timeout

    # ------------------------------------------------------------------
    # HTTP internals
    # ------------------------------------------------------------------

    def _get_headers(
        self,
        *,
        accept: str = "application/json",
        include_content_type: bool = True,
    ) -> Dict[str, str]:
        """Build required headers for API requests."""
        headers: Dict[str, str] = {
            "Freerouting-Profile-ID": self.profile_id,
            "Freerouting-Environment-Host": self.host_name,
            "Accept": accept,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if include_content_type:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Union[Dict[str, Any], str, bytes]] = None,
        *,
        raw_body: bool = False,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Make an API request and return parsed JSON.

        Raises:
            FreeroutingAPIError: For non-success HTTP status codes.
            FreeroutingConnectionError: For network failures.
        """
        url = f"{self.base_url}{endpoint}"
        headers = self._get_headers()
        request_timeout = self.timeout if timeout is None else timeout

        body: Optional[bytes] = None
        if data is not None:
            if raw_body and isinstance(data, str):
                body = data.encode("utf-8")
            elif isinstance(data, (bytes, bytearray)):
                body = bytes(data)
            else:
                body = json.dumps(data).encode("utf-8")

        req = urllib.request.Request(url, data=body, method=method.upper())
        for key, value in headers.items():
            req.add_header(key, value)

        try:
            with urllib.request.urlopen(req, timeout=request_timeout) as resp:
                status = resp.status
                content = resp.read()
        except urllib.error.HTTPError as e:
            status = e.code
            content = e.read() if e.fp else b""
        except urllib.error.URLError as e:
            raise FreeroutingConnectionError(
                f"Could not connect to {url}: {e.reason}"
            ) from e

        text = content.decode("utf-8", errors="replace") if content else ""

        if status in (401, 403):
            raise FreeroutingAPIError(status, f"Authentication failed: {text}")
        if status not in (200, 201, 202, 204):
            raise FreeroutingAPIError(status, text)

        if status == 204 or not content:
            return {}

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    def _stream_sse(
        self,
        endpoint: str,
        *,
        timeout: Optional[int] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        """Open an SSE stream and yield decoded JSON events."""
        url = f"{self.base_url}{endpoint}"
        headers = self._get_headers(
            accept="text/event-stream", include_content_type=False
        )
        request_timeout = self.timeout if timeout is None else timeout

        req = urllib.request.Request(url, method="GET")
        for key, value in headers.items():
            req.add_header(key, value)

        try:
            with urllib.request.urlopen(req, timeout=request_timeout) as resp:
                if resp.status != 200:
                    raise FreeroutingAPIError(resp.status, "SSE stream failed")
                yield from _parse_sse_stream(resp)
        except urllib.error.URLError as e:
            raise FreeroutingConnectionError(
                f"Could not connect to SSE stream {url}: {e.reason}"
            ) from e

    # ------------------------------------------------------------------
    # System endpoints
    # ------------------------------------------------------------------

    def get_system_status(self) -> Dict[str, Any]:
        """Get the current status of the Freerouting service.

        Returns:
            Dict with ``status``, ``cpu_load``, ``ram_used``, ``session_count``, etc.
        """
        return self._request("GET", "/system/status")

    def get_environment(self) -> Dict[str, Any]:
        """Get information about the system environment."""
        return self._request("GET", "/system/environment")

    def health_check(self) -> bool:
        """Return ``True`` if the API server is reachable and healthy."""
        try:
            self._request("GET", "/system/status", timeout=5)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Session endpoints
    # ------------------------------------------------------------------

    def create_session(self) -> Dict[str, Any]:
        """Create a new routing session.

        Returns:
            Dict containing the session ``id``.
        """
        return self._request("POST", "/sessions/create")

    def list_sessions(self) -> List[Dict[str, Any]]:
        """List all sessions for the current profile."""
        result = self._request("GET", "/sessions/list")
        return result if isinstance(result, list) else [result]

    def get_session(self, session_id: str) -> Dict[str, Any]:
        """Get details for a specific session."""
        return self._request("GET", f"/sessions/{session_id}")

    def get_session_logs(self, session_id: str) -> List[Dict[str, Any]]:
        """Get logs for a specific session."""
        result = self._request("GET", f"/sessions/{session_id}/logs")
        return result if isinstance(result, list) else [result]

    def monitor_session(self, session_id: str) -> Dict[str, Any]:
        """Bind a session to the running GUI visualizer for live display."""
        return self._request("PUT", f"/sessions/{session_id}/monitor")

    # ------------------------------------------------------------------
    # Job endpoints
    # ------------------------------------------------------------------

    def enqueue_job(
        self,
        session_id: str,
        name: str = "KiCad MCP Job",
        priority: str = "NORMAL",
    ) -> Dict[str, Any]:
        """Enqueue a new routing job.

        Args:
            session_id: Session ID from :meth:`create_session`.
            name: Human-readable job name.
            priority: Job priority (``NORMAL``, ``HIGH``, etc.).

        Returns:
            Dict containing the job ``id``.
        """
        data = {"session_id": session_id, "name": name, "priority": priority}
        return self._request("POST", "/jobs/enqueue", data)

    def list_jobs(self, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """List jobs for a session (or all jobs if ``session_id`` is ``'all'``)."""
        sid = session_id or "all"
        result = self._request("GET", f"/jobs/list/{sid}")
        return result if isinstance(result, list) else [result]

    def get_job(self, job_id: str) -> Dict[str, Any]:
        """Get details and progress for a specific job.

        Returns:
            Dict with ``id``, ``state``, ``stage``, ``router_settings``,
            input/output ``statistics``, etc.
        """
        return self._request("GET", f"/jobs/{job_id}")

    def update_job_settings(self, job_id: str, settings: Dict[str, Any]) -> Dict[str, Any]:
        """Update router settings for a job (must be in ``QUEUED`` state).

        Common settings::

            {
                "max_passes": 5,
                "via_costs": 42,
                "max_threads": 1,
                "improvement_threshold": 0.01,
                "trace_pull_tight_accuracy": 500,
                "allowed_via_types": true,
                "automatic_neckdown": true,
                "start_ripup_costs": 100,
                "fanout_enabled": true,
                "fanout_max_passes": 20,
                "copper_to_edge_clearance_um": 400.0
            }
        """
        return self._request("POST", f"/jobs/{job_id}/settings", settings)

    def start_job(self, job_id: str) -> Dict[str, Any]:
        """Start processing a queued job."""
        return self._request("PUT", f"/jobs/{job_id}/start")

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        """Cancel a running or queued job."""
        return self._request("PUT", f"/jobs/{job_id}/cancel")

    def get_job_logs(self, job_id: str) -> List[Dict[str, Any]]:
        """Get log entries for a specific job."""
        result = self._request("GET", f"/jobs/{job_id}/logs")
        return result if isinstance(result, list) else [result]

    def stream_job_logs(self, job_id: str) -> Generator[Dict[str, Any], None, None]:
        """Stream job log entries in real-time via SSE."""
        yield from self._stream_sse(f"/jobs/{job_id}/logs/stream")

    # ------------------------------------------------------------------
    # Input / output endpoints
    # ------------------------------------------------------------------

    def upload_dsn(
        self,
        job_id: str,
        dsn_path: str,
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload a Specctra DSN file for a job.

        Args:
            job_id: Job ID.
            dsn_path: Path to the local ``.dsn`` file.
            filename: Override filename (defaults to basename of ``dsn_path``).

        Returns:
            API response dict.
        """
        with open(dsn_path, "rb") as f:
            file_data = f.read()

        fname = filename or os.path.basename(dsn_path)
        data = {
            "filename": fname,
            "data": base64.b64encode(file_data).decode("utf-8"),
        }
        return self._request("POST", f"/jobs/{job_id}/input", data)

    def upload_board_json(
        self,
        job_id: str,
        board_json: Union[Dict[str, Any], str],
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload KiCad JSON board data for a job (raw JSON, not Base64).

        This is the IPC bridge workflow — upload board data serialized to
        the Freerouting JSON format directly, avoiding DSN conversion.

        Args:
            job_id: Job ID.
            board_json: Board data as dict or JSON string.
            filename: Optional filename for the upload.
        """
        payload = (
            json.dumps(board_json)
            if isinstance(board_json, dict)
            else board_json
        )

        url = f"{self.base_url}/jobs/{job_id}/input/json"
        headers = self._get_headers()
        if filename:
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'

        req = urllib.request.Request(
            url,
            data=payload.encode("utf-8"),
            method="POST",
        )
        for key, value in headers.items():
            req.add_header(key, value)

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = resp.status
                content = resp.read()
        except urllib.error.HTTPError as e:
            raise FreeroutingAPIError(e.code, e.read().decode("utf-8", "replace"))
        except urllib.error.URLError as e:
            raise FreeroutingConnectionError(str(e.reason)) from e

        text = content.decode("utf-8", "replace") if content else ""
        if status in (200, 201, 202, 204):
            if not content:
                return {}
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw": text}
        raise FreeroutingAPIError(status, text)

    def download_output(
        self,
        job_id: str,
        output_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Download Specctra SES output from a completed job.

        Args:
            job_id: Job ID.
            output_path: If provided, decode Base64 data and write to this file.

        Returns:
            Dict with ``data`` (Base64 SES), ``statistics``, ``filename``, etc.
        """
        result = self._request("GET", f"/jobs/{job_id}/output")

        if output_path and result.get("data"):
            decoded = base64.b64decode(result["data"])
            with open(output_path, "wb") as f:
                f.write(decoded)

        return result

    def download_output_json(
        self,
        job_id: str,
        output_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Download KiCad JSON output from a completed job.

        Args:
            job_id: Job ID.
            output_path: If provided, write JSON to this file.
        """
        result = self._request("GET", f"/jobs/{job_id}/output/json")

        if output_path:
            with open(output_path, "w", encoding="utf-8") as f:
                if isinstance(result, dict):
                    json.dump(result, f, indent=2)
                else:
                    f.write(str(result))

        return result

    def stream_job_output(self, job_id: str) -> Generator[Dict[str, Any], None, None]:
        """Stream updated SES output in real-time via SSE."""
        yield from self._stream_sse(f"/jobs/{job_id}/output/stream")

    def stream_job_output_json(
        self, job_id: str
    ) -> Generator[Dict[str, Any], None, None]:
        """Stream updated KiCad JSON output in real-time via SSE."""
        yield from self._stream_sse(f"/jobs/{job_id}/output/json/stream")

    def get_job_drc(self, job_id: str) -> Dict[str, Any]:
        """Get a KiCad-compatible DRC report for a job.

        Returns:
            DRC report in KiCad DRC v1 JSON format with ``violations``,
            ``unconnected_items``, ``schematic_parity``.
        """
        return self._request("GET", f"/jobs/{job_id}/drc")

    # ------------------------------------------------------------------
    # Workflow helpers
    # ------------------------------------------------------------------

    def wait_for_completion(
        self,
        job_id: str,
        poll_interval: float = 2.0,
        timeout: float = 600.0,
        verbose: bool = False,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Poll a job until it completes or times out.

        Args:
            job_id: Job ID to poll.
            poll_interval: Seconds between status checks.
            timeout: Maximum seconds to wait.
            verbose: If ``True``, log progress.

        Returns:
            ``(success, job_details)`` tuple.  ``job_details`` is the final
            :meth:`get_job` response.
        """
        start = time.time()
        while time.time() - start < timeout:
            try:
                info = self.get_job(job_id)
            except Exception as e:
                if verbose:
                    logger.warning(f"Poll error: {e}")
                time.sleep(poll_interval)
                continue

            state = info.get("state", "UNKNOWN")
            if verbose:
                elapsed = time.time() - start
                logger.info(f"  Job {job_id}: {state} ({elapsed:.0f}s)")

            if state == "COMPLETED":
                return True, info

            if state in TERMINAL_JOB_STATES - {"COMPLETED"}:
                return False, info

            time.sleep(poll_interval)

        return False, None

    def run_routing_job(
        self,
        dsn_path: str,
        name: Optional[str] = None,
        settings: Optional[Dict[str, Any]] = None,
        poll_interval: float = 2.0,
        timeout: float = 600.0,
        output_path: Optional[str] = None,
        verbose: bool = True,
    ) -> Dict[str, Any]:
        """Run a complete DSN routing workflow end-to-end.

        This is a convenience method that chains: create_session → enqueue_job
        → upload_dsn → (optional) update_settings → start_job → poll → download.

        Args:
            dsn_path: Path to the local DSN input file.
            name: Job name (defaults to DSN filename).
            settings: Optional router settings dict.
            poll_interval: Seconds between status polls.
            timeout: Maximum seconds to wait.
            output_path: Optional path for the decoded SES output.
            verbose: Print progress messages.

        Returns:
            Downloaded output dict.

        Raises:
            FreeroutingAPIError: If the job fails.
            TimeoutError: If the job doesn't complete in time.
        """
        def log(msg: str) -> None:
            if verbose:
                logger.info(msg)

        job_name = name or os.path.splitext(os.path.basename(dsn_path))[0]

        log("Creating session...")
        session = self.create_session()
        session_id = session.get("id")
        if not session_id:
            raise FreeroutingAPIError(0, "Failed to get session ID")

        log(f"Enqueuing job '{job_name}'...")
        job = self.enqueue_job(session_id, job_name)
        job_id = job.get("id")
        if not job_id:
            raise FreeroutingAPIError(0, "Failed to get job ID")

        log(f"Uploading DSN '{dsn_path}'...")
        self.upload_dsn(job_id, dsn_path)

        if settings:
            log("Updating settings...")
            self.update_job_settings(job_id, settings)

        log("Starting job...")
        self.start_job(job_id)

        log(f"Polling (interval={poll_interval}s, timeout={timeout}s)...")
        success, info = self.wait_for_completion(
            job_id, poll_interval=poll_interval, timeout=timeout, verbose=verbose
        )

        if not success:
            state = info.get("state", "UNKNOWN") if info else "UNKNOWN"
            raise FreeroutingAPIError(0, f"Job ended with state: {state}")

        log("Job completed! Downloading output...")
        if output_path:
            return self.download_output(job_id, output_path)
        return self.download_output(job_id)
