"""Publishes Reels through Instagram's official content publishing API.

Uses the Facebook Login flavour of the API, because that is the one that accepts a file straight
from this computer. The other flavour needs every video hosted at a public URL.
"""

import os
import time
from collections.abc import Callable
from pathlib import Path

import httpx

METRICS = (
    "views",
    "reach",
    "likes",
    "comments",
    "saved",
    "shares",
    "ig_reels_avg_watch_time",
    "reels_skip_rate",
)


class InstagramError(Exception):
    """Instagram refused the request, so nothing was posted by it."""


class Uncertain(Exception):
    """The publish call got no clear answer, so the Reel may or may not be live."""


class Instagram:
    def __init__(self, user_id: str, token: str, client: httpx.Client | None = None):
        self.user_id = user_id
        self.headers = {"Authorization": f"OAuth {token}"}
        self.version = os.environ.get("IG_API_VERSION", "").strip() or "v25.0"
        self.client = client or httpx.Client(timeout=60)

    def _call(self, method: str, path: str, host: str = "graph.facebook.com", **options) -> dict:
        headers = {**self.headers, **options.pop("headers", {})}
        url = f"https://{host}/{path}"
        response = self.client.request(method, url, headers=headers, **options)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.is_error or "error" in body or "debug_info" in body:
            detail = body.get("error") or body.get("debug_info") or {}
            text = detail.get("error_user_msg") or detail.get("message") or response.text[:300]
            if response.status_code >= 500:
                raise httpx.HTTPStatusError(text, request=response.request, response=response)
            raise InstagramError(f"{text} (HTTP {response.status_code})")
        return body

    def username(self) -> str:
        return self._call("GET", f"{self.version}/{self.user_id}", params={"fields": "username"})[
            "username"
        ]

    def create(self, caption: str, ai_generated: bool) -> str:
        data = {"media_type": "REELS", "upload_type": "resumable", "caption": caption}
        if ai_generated:
            data["is_ai_generated"] = "true"
        return self._call("POST", f"{self.version}/{self.user_id}/media", data=data)["id"]

    def upload(self, container: str, video: Path) -> None:
        with video.open("rb") as file:
            self._call(
                "POST",
                f"ig-api-upload/{self.version}/{container}",
                host="rupload.facebook.com",
                headers={"offset": "0", "file_size": str(video.stat().st_size)},
                content=file.read(),
                timeout=600,
            )

    def status(self, container: str) -> tuple[str, str]:
        body = self._call(
            "GET", f"{self.version}/{container}", params={"fields": "status_code,status"}
        )
        return body.get("status_code", ""), body.get("status", "")

    def wait(self, container: str, sleep: Callable = time.sleep, checks: int = 40) -> None:
        """Wait for Instagram to finish processing the upload (10 minutes at most)."""
        for _ in range(checks):
            code, detail = self.status(container)
            if code in ("FINISHED", "PUBLISHED"):
                return
            if code in ("ERROR", "EXPIRED"):
                raise InstagramError(f"Instagram could not process the video: {detail or code}")
            sleep(15)
        raise InstagramError("Instagram did not finish processing the video in time")

    def publish(self, container: str) -> str:
        try:
            body = self._call(
                "POST",
                f"{self.version}/{self.user_id}/media_publish",
                data={"creation_id": container},
            )
            return body["id"]
        except (httpx.HTTPError, KeyError) as error:
            raise Uncertain(f"no clear answer to the publish call: {error}") from error

    def insights(self, media_id: str) -> dict[str, float]:
        """How a Reel is doing. Metrics Instagram has no data for yet are left out."""
        body = self._call(
            "GET", f"{self.version}/{media_id}/insights", params={"metric": ",".join(METRICS)}
        )
        found = {}
        for item in body.get("data") or []:
            values = item.get("values") or [{}]
            if isinstance(values[0].get("value"), (int, float)):
                found[item["name"]] = values[0]["value"]
        return found

    def link(self, media_id: str) -> str:
        body = self._call("GET", f"{self.version}/{media_id}", params={"fields": "permalink"})
        return body.get("permalink", "")
