"""One pass over every account: finish interrupted posts, post what is due, refill the queue.

With a team set up, a pass also collects results and holds the daily planning meeting first."""

import json
import random
import time
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

import cv2
import httpx

from . import edit
from . import story as stories
from .board import Board
from .config import Account, Config, ConfigError
from .instagram import Instagram, InstagramError, Uncertain
from .store import Store
from .styles import AREAS
from .team import Team, TurnedDown

# A slot missed by more than this (computer asleep, for example) is skipped, not posted late.
LATE_LIMIT = timedelta(hours=2)
# A post stuck in "publishing" this long belongs to a run that died.
STALE_SECONDS = 30 * 60
# Results are read twice a day for two weeks. Instagram itself can be 48 hours behind.
# Seconds per word at normal speed, pauses included. Measured with the built-in voices, and
# replaced by an account's own videos once it has some.
PACE = {"narrated": 0.40, "chat": 0.47}
RESULTS_EVERY = 12 * 60 * 60
RESULTS_FOR = 14 * 24 * 60 * 60


def due_slot(account: Account, now: datetime, times: list[str] | None = None) -> str | None:
    """The latest posting time that has passed within the late limit, if any."""
    times = account.post_times if times is None else times
    local = now.astimezone(account.tz)
    due = []
    for day in (local.date() - timedelta(days=1), local.date()):
        for text in times:
            hour, minute = map(int, text.split(":"))
            slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=account.tz)
            if timedelta(0) <= now - slot <= LATE_LIMIT:
                due.append(slot)
    return max(due).strftime("%Y-%m-%d %H:%M") if due else None


def video_seconds(video: Path) -> float:
    capture = cv2.VideoCapture(str(video))
    try:
        rate = capture.get(cv2.CAP_PROP_FPS)
        return round(capture.get(cv2.CAP_PROP_FRAME_COUNT) / rate, 2) if rate else 0.0
    finally:
        capture.release()


class Pipeline:
    def __init__(
        self, config: Config, store: Store | None = None, writer=None, render=None, instagram=None
    ):
        self.config = config
        self.store = store or Store(config.data_dir / "queue.db")
        self.board = Board(self.store.db)
        self._writer = writer
        self._render = render
        self._narrator = None
        self._instagram = instagram or Instagram

    @property
    def writer(self):
        self._writer = self._writer or stories.Writer()
        return self._writer

    @property
    def team(self) -> Team | None:
        return Team(self.config, self.store, self.writer) if self.config.team else None

    # --- Making videos ---

    def _render_video(self, story, account: Account, output: Path, seed: int) -> None:
        if self._render:
            self._render(story, account, output)
            return
        from . import render, voice

        # Keeping the spoken lines lets the editor open this video without speaking it again.
        folder = self.config.data_dir / "voice"
        self._narrator = self._narrator or voice.CachedNarrator(folder)
        render.render(story, account, output, self._narrator, seed)

    def make(self, account: Account, story=None) -> int:
        """Write a story (unless given one), render it and queue it. Returns the post's ID."""
        idea, talk = None, []
        if story is None:
            idea, story, talk = self._write(account)
        output = self.config.data_dir / "videos" / account.name / f"{time.time_ns()}.mp4"
        seed = random.randrange(1 << 30)
        self._render_video(story, account, output, seed)
        status = "approved" if account.approval == "auto" else "review"
        post_id = self.store.add(account.name, story, output, status)
        project = edit.from_story(story, account, seed)
        edit.save(self.config.data_dir, post_id, project, exported=project)
        if idea is not None:
            self.board.use_idea(idea, post_id)
        for role, text in talk:
            self.board.say(role, text, post=post_id)
        return post_id

    def animate(self, account: Account, clip) -> int:
        """Animate part of a recording and queue it. Returns the post's ID."""
        from . import animate, compose

        media, seed = self.config.data_dir / "media", random.randrange(1 << 30)
        project = animate.project(clip, account, media, seed, self.writer)
        output = self.config.data_dir / "videos" / account.name / f"{time.time_ns()}.mp4"
        compose.export(project, edit.Library(account, media), output, None)
        # Always reviewed, even on an account that posts by itself: the words were heard by a
        # model, and only a person knows whether the recording may be used.
        post_id = self.store.add(account.name, edit.to_story(project), output, "review")
        edit.save(self.config.data_dir, post_id, project, exported=project)
        return post_id

    def _write(self, account: Account) -> tuple[int | None, stories.Story, list]:
        """Write the team's next idea, or take the next area and style in turn without one."""
        team = self.team
        planned = self.board.next_idea(account.name) if team else None
        idea_id, idea = planned or (None, {})
        # The settings may have changed since the plan was made.
        if idea.get("style") not in account.styles or (
            account.areas and idea["area"] not in account.areas
        ):
            idea_id, idea = None, self._next_in_turn(account)
        style = account.styles[idea["style"]]
        idea.setdefault("blend", [])  # plans made before blending existed
        if idea.get("character") not in account.characters:
            idea["character"] = ""

        brief = account.niche
        if idea["area"]:
            brief += f"\nThis one is about: {account.areas[idea['area']]}"
        if style.writing:
            brief += f"\nStyle: {style.writing}"
        if idea["character"]:
            brief += self._cast(account, idea["character"])
        if idea["blend"]:
            brief += (
                "\nFuse these two ideas into one story that has not been told before:"
                f"\n1. {idea['blend'][0]}\n2. {idea['blend'][1]}\n"
                "Do not tell one after the other. They must collide in the middle, and the ending "
                "must only work because both are there."
            )
        if idea.get("premise"):
            brief += f"\nPremise: {idea['premise']}\nTitle to start from: {idea['hook']}"
            brief += f"\nWhy people would share it: {idea['why']}"
        if team and team.settings.direction:
            brief += f"\nThe owner's wishes: {team.settings.direction}"
        titles = self.store.titles()

        extra = {"words": self.words(account, idea["style"])} if account.seconds else {}

        def write(notes: str = "") -> stories.Story:
            return self.writer.write(style.format, f"{brief}\n\n{notes}".strip(), titles, **extra)

        story, talk = write(), []
        if team:
            try:
                story, talk = team.polish(story, account, brief, write)
            except TurnedDown:
                if idea_id is not None:
                    self.board.use_idea(idea_id, 0)  # move on to the next idea next time
                raise
        story.area, story.style, story.blend = idea["area"], idea["style"], idea["blend"]
        story.character = idea["character"]
        return idea_id, story, talk

    def _cast(self, account: Account, name: str) -> str:
        """Who the recurring character is, and what already happened to them."""
        text = f"\nRecurring character: {name}. {account.characters[name]}\n"
        text += (
            "The story is about them, and they speak and act the way they always do. Someone who has "
            "never seen them before must still understand everything."
        )
        past = []
        for post in self.store.posts(account.name, "review", "approved", "publishing", "published"):
            told = json.loads(post["story"])
            if told.get("character") == name:
                past.append(f"\n- {told['title']} It ended with: {told['lines'][-1]['text']}")
        if past:
            text += "\nStories told about them so far. Never contradict or repeat them:"
            text += "".join(past[-8:])
        return text

    def words(self, account: Account, style: str) -> tuple[int, int]:
        """The number of words that should land in the middle of the wanted length."""
        fmt = account.styles[style].format
        paces = []
        for post in self.store.posts(account.name)[-10:]:
            told = json.loads(post["story"])
            seconds = video_seconds(Path(post["video"])) if told["format"] == fmt else 0
            if seconds:
                count = sum(len(line["text"].split()) for line in told["lines"])
                paces.append(seconds * account.dressed(told.get("style", "")).speed / count)
        pace = median(paces) if paces else PACE[fmt]
        middle = sum(account.seconds) / 2 * account.dressed(style).speed / pace
        return round(middle * 0.92), round(middle * 1.08)

    def _off_length(self, account: Account, post) -> str:
        seconds = video_seconds(Path(post["video"])) if account.seconds else 0
        if not seconds or account.seconds[0] <= seconds <= account.seconds[1]:
            return ""
        return (
            f", {seconds:.0f} seconds long instead of {account.seconds[0]} to {account.seconds[1]}"
        )

    def _next_in_turn(self, account: Account) -> dict:
        made = len(self.store.posts(account.name))
        styles, areas = list(account.styles), list(account.areas) or [""]
        # Shift by one each round, so every area meets every style.
        area = areas[(made + made // len(styles)) % len(areas)]
        cast = list(account.characters) or [""]
        character = cast[made % len(cast)]
        blend = []
        if int((made + 1) * account.blend) > int(made * account.blend):
            topics = account.areas if len(account.areas) > 1 else {**account.areas, **AREAS}
            other = [name for name in topics if name != area]
            second = topics[other[made % len(other)]]
            blend = [
                f"an idea you invent about {t}" for t in (topics.get(area, account.niche), second)
            ]
        return {
            "style": styles[made % len(styles)],
            "area": area,
            "blend": blend,
            "character": character,
        }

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
        notes = self._collect_results() + self._meet(now)
        for account in self.config.accounts.values():
            for step in (self.recover, lambda a: self._post_due(a, now), self._refill):
                try:
                    notes += [f"{account.name}: {note}" for note in step(account)]
                except Exception as error:  # noqa: BLE001 - reported, then the next account runs
                    notes.append(f"{account.name}: problem: {error}")
        return notes

    def _meet(self, now: datetime) -> list[str]:
        if not self.config.team:
            return []
        try:
            team = self.team
            return [f"team: new plan. {team.meet(now)['summary']}"] if team.due() else []
        except Exception as error:  # noqa: BLE001 - the last plan stays in force
            return [f"team: the meeting failed, so the last plan stays: {error}"]

    def _collect_results(self) -> list[str]:
        """Read how recent Reels are doing, for the team to learn from."""
        if not self.config.team:
            return []
        notes, known, now = [], self.board.results(), time.time()
        for account in self.config.accounts.values():
            for post in self.store.posts(account.name, "published"):
                checked = known.get(post["id"], {}).get("checked", 0)
                recent = now - post["updated"] < RESULTS_FOR
                if not post["media_id"] or not recent or now - checked < RESULTS_EVERY:
                    continue
                numbers = {}
                try:
                    numbers = self._instagram(*account.credentials()).insights(post["media_id"])
                    if numbers:
                        numbers["seconds"] = video_seconds(Path(post["video"]))
                except (ConfigError, InstagramError, httpx.HTTPError) as error:
                    notes.append(f"{account.name}: no results for post {post['id']}: {error}")
                # Also saved after a failure, so that it is not tried again on every pass.
                self.board.save_result(post["id"], numbers)
        return notes

    def post_times(self, account: Account) -> list[str]:
        """The team's posting times where the account lets it choose, otherwise the user's."""
        if not self.config.team or account.schedule != "team":
            return account.post_times
        planned = self.board.plan().get("accounts", {}).get(account.name, {})
        return planned.get("post_times", account.post_times)[: len(account.post_times)]

    def _post_due(self, account: Account, now: datetime) -> list[str]:
        slot = due_slot(account, now, self.post_times(account))
        if not slot or self.store.slot_used(account.name, slot):
            return []
        # When the team moves a time after today's post went out, that must not add another post.
        if self.store.slots_used(account.name, slot[:10]) >= len(account.post_times):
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
            notes.append(
                f'made post {post["id"]} "{post["title"]}" ({post["status"]})'
                + self._off_length(account, post)
            )
        return notes
