"""One pass over every account: finish interrupted posts, post what is due, refill the queue."""

import json
import random
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from . import story as stories
from .config import Account, Config, ConfigError
from .instagram import Instagram, InstagramError, Uncertain
from .store import Store

# A slot missed by more than this (computer asleep, for example) is skipped, not posted late.
LATE_LIMIT = timedelta(hours=2)
# A post stuck in "publishing" this long belongs to a run that died.
STALE_SECONDS = 30 * 60


def due_slot(account: Account, now: datetime) -> str | None:
    """The latest posting time that has passed within the late limit, if any."""
    local = now.astimezone(account.tz)
    due = []
    for day in (local.date() - timedelta(days=1), local.date()):
        for text in account.post_times:
            hour, minute = map(int, text.split(":"))
            slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=account.tz)
            if timedelta(0) <= now - slot <= LATE_LIMIT:
                due.append(slot)
    return max(due).strftime("%Y-%m-%d %H:%M") if due else None


class Pipeline:
    def __init__(
        self, config: Config, store: Store | None = None, writer=None, render=None, instagram=None
    ):
        self.config = config
        self.store = store or Store(config.data_dir / "queue.db")
        self._writer = writer
        self._render = render
        self._narrator = None
        self._instagram = instagram or Instagram

    # --- Making videos ---

    def _render_video(self, story, account: Account, output: Path) -> None:
        if self._render:
            self._render(story, account, output)
            return
        from . import render, voice

        self._narrator = self._narrator or voice.Narrator()
        render.render(story, account, output, self._narrator, seed=random.randrange(1 << 30))

    def make(self, account: Account, story=None) -> int:
        """Write a story (unless given one), render it and queue it. Returns the post's ID."""
        if story is None:
            self._writer = self._writer or stories.Writer()
            made = len(self.store.posts(account.name))
            fmt = account.formats[made % len(account.formats)]
            story = self._writer.write(fmt, account.niche, self.store.titles())
        output = self.config.data_dir / "videos" / account.name / f"{time.time_ns()}.mp4"
        self._render_video(story, account, output)
        status = "approved" if account.approval == "auto" else "review"
        return self.store.add(account.name, story, output, status)

    # --- Publishing ---

    def publish(self, post_id: int, slot: str | None = None) -> str:
        """Publish an approved post now. Returns its link."""
        post = self.store.get(post_id)
        if post is None:
            raise ConfigError(f"There is no post {post_id}")
        account = self.config.account(post["account"])
        client = self._instagram(*account.credentials())
        if not self.store.claim(post_id, slot):
            raise ConfigError(f"Post {post_id} is {post['status']}, not approved")
        story = stories.parse(json.loads(post["story"]), check_length=False)
        try:
            container = client.create(story.full_caption(), account.ai_label)
            self.store.update(post_id, container_id=container)
            client.upload(container, Path(post["video"]))
            client.wait(container)
            return self._finish(client, post_id, container)
        except Uncertain:
            raise  # stays in "publishing"; recover() asks Instagram what happened
        except (InstagramError, httpx.HTTPError, OSError) as error:
            # Nothing is live yet at this point, so the slot is free for another post.
            self.store.update(post_id, status="failed", slot=None, error=str(error))
            raise

    def _finish(self, client, post_id: int, container: str) -> str:
        media_id = client.publish(container)
        self.store.update(post_id, status="published", media_id=media_id)
        try:
            link = client.link(media_id)
        except (InstagramError, httpx.HTTPError):
            return ""  # it is live; only the link lookup failed
        self.store.update(post_id, link=link)
        return link

    def recover(self, account: Account) -> list[str]:
        """Settle posts left mid-publish, without ever posting the same video twice."""
        notes = []
        for post in self.store.posts(account.name, "publishing"):
            if time.time() - post["updated"] < STALE_SECONDS:
                continue
            if not post["container_id"]:
                self.store.update(post["id"], status="approved", slot=None)
                notes.append(f"post {post['id']} never reached Instagram, so it is queued again")
                continue
            client = self._instagram(*account.credentials())
            code, detail = client.status(post["container_id"])
            if code == "PUBLISHED":
                self.store.update(post["id"], status="published")
                notes.append(f"post {post['id']} was already live")
            elif code == "FINISHED":
                self._finish(client, post["id"], post["container_id"])
                notes.append(f"post {post['id']} is now live")
            else:
                error = f"interrupted while uploading: {detail or code}"
                self.store.update(post["id"], status="failed", slot=None, error=error)
                notes.append(f"post {post['id']} failed: {error}")
        return notes

    # --- The scheduled pass ---

    def tick(self, now: datetime) -> list[str]:
        """Run every account once. A problem on one account never stops the others."""
        notes = []
        for account in self.config.accounts.values():
            for step in (self.recover, lambda a: self._post_due(a, now), self._refill):
                try:
                    notes += [f"{account.name}: {note}" for note in step(account)]
                except Exception as error:  # noqa: BLE001 - reported, then the next account runs
                    notes.append(f"{account.name}: problem: {error}")
        return notes

    def _post_due(self, account: Account, now: datetime) -> list[str]:
        slot = due_slot(account, now)
        if not slot or self.store.slot_used(account.name, slot):
            return []
        ready = self.store.posts(account.name, "approved")
        if not ready:
            return [f"nothing approved for the {slot} slot"]
        link = self.publish(ready[0]["id"], slot)
        return [f'posted "{ready[0]["title"]}" {link}'.rstrip()]

    def _refill(self, account: Account) -> list[str]:
        notes = []
        waiting = len(self.store.posts(account.name, "review", "approved"))
        for _ in range(self.config.queue_size - waiting):
            post = self.store.get(self.make(account))
            notes.append(f'made post {post["id"]} "{post["title"]}" ({post["status"]})')
        return notes
