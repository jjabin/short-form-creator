"""Command line for making, editing, approving and posting videos. Run storyreels --help."""

import argparse
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from . import config, story, studio, voice
from .instagram import Instagram, InstagramError, Uncertain
from .looks import SETS
from .pipeline import Pipeline
from .team import NAMES, tally


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="storyreels", description=__doc__)
    root.add_argument("--config", type=Path, default=Path("config.yaml"))
    commands = root.add_subparsers(dest="command", required=True)

    make = commands.add_parser("make", help="make one video and add it to the queue")
    make.add_argument("account")
    make.add_argument("--story", type=Path, help="use this story file instead of writing one")

    cartoon = commands.add_parser("animate", help="animate a stand-up or podcast recording")
    cartoon.add_argument("account")
    cartoon.add_argument("recording", type=Path, help="an audio or video file you may use")
    cartoon.add_argument("--set", choices=SETS, default="standup", dest="stage")
    cartoon.add_argument("--from", default="0", dest="start", help="where to begin, such as 12:40")
    cartoon.add_argument("--to", help="where to end")
    cartoon.add_argument("--find", type=int, metavar="N", help="pick the N parts with most laughs")
    cartoon.add_argument("--length", type=float, default=65, help="seconds per part with --find")
    cartoon.add_argument("--speakers", type=int, help="how many people talk (podcast: 2)")
    cartoon.add_argument("--title", default="", help="the words shown over the first seconds")
    cartoon.add_argument("--credit", default="", help="whose recording it is, such as @name")

    queue = commands.add_parser("queue", help="list the videos and their state")
    queue.add_argument("account", nargs="?")

    for name, text in (
        ("approve", "allow videos to be posted"),
        ("reject", "drop videos from the queue"),
        ("retry", "put failed videos back in the queue"),
    ):
        commands.add_parser(name, help=text).add_argument("ids", nargs="+", type=int)

    commands.add_parser("publish", help="post one approved video now").add_argument("id", type=int)

    editor = commands.add_parser("edit", help="open the video editor in your browser")
    editor.add_argument("id", nargs="?", type=int, help="open this post straight away")
    editor.add_argument("--port", type=int, default=8765)
    editor.add_argument("--no-browser", action="store_true", help="only print the address")

    run = commands.add_parser("run", help="post what is due and refill every queue")
    run.add_argument("--watch", action="store_true", help="keep running, checking every 5 minutes")

    commands.add_parser("meet", help="have the team meet now and make a new plan")

    plan = commands.add_parser("plan", help="show the team's plan and the results so far")
    plan.add_argument("--talk", action="store_true", help="also show what each expert said")
    plan.add_argument("--post", type=int, help="show what the experts said about one video")

    commands.add_parser("check", help="check the setup without posting anything")
    return root


def check(cfg: config.Config) -> bool:
    ok = True

    def report(name: str, problem: str = "") -> None:
        nonlocal ok
        ok = ok and not problem
        print(
            f"{'ok     ' if not problem else 'PROBLEM'} {name}{': ' + problem if problem else ''}"
        )

    report("ffmpeg", "" if shutil.which("ffmpeg") else "not installed")
    writer = story.Writer()
    missing = not writer.key and "api.deepseek.com" in writer.base_url
    report(f"story model {writer.model}", "LLM_API_KEY is not set" if missing else "")
    present = all((voice.model_dir() / name).is_file() for name in voice.MODEL_FILES)
    print(f"ok      voice model{'' if present else ' (downloads on first use, about 340 MB)'}")
    for account in cfg.accounts.values():
        try:
            username = Instagram(*account.credentials()).username()
            report(f"{account.name} is connected to @{username}")
        except config.ConfigError as error:
            report("account " + str(error).removesuffix(" is not set"), "not set in .env")
        except (InstagramError, httpx.HTTPError) as error:
            report(account.name, str(error))
    return ok


def clips(args: argparse.Namespace) -> list:
    """The parts of a recording that were asked for."""
    from . import animate, listen

    if not args.recording.is_file():
        raise FileNotFoundError(f"There is no file {args.recording}")
    speakers = args.speakers or (1 if args.stage == "standup" else 2)
    same = {"stage": args.stage, "speakers": speakers, "title": args.title, "credit": args.credit}
    if args.find:
        moments = listen.find_moments(args.recording, args.find, args.length)
        for start, end in moments:
            print(f"Found {start:.0f} s to {end:.0f} s")
        return [animate.Clip(args.recording, a, b - a, **same) for a, b in moments]
    start = animate.seconds_of(args.start)
    seconds = animate.seconds_of(args.to) - start if args.to else None
    if seconds is not None and seconds <= 0:
        raise ValueError("--to must come after --from")
    if seconds and seconds > listen.MAX_CLIP:
        raise ValueError("a clip can be at most 3 minutes; use --find to pick the best parts")
    return [animate.Clip(args.recording, start, seconds, **same)]


def show_plan(pipeline: Pipeline, talk: bool) -> None:
    board = pipeline.board
    meeting = board.last_meeting(agreed=True)
    if not meeting:
        print("There is no plan yet. Run: storyreels meet")
        return
    plan = board.plan()
    if talk:
        for line in board.talk(meeting=meeting["id"]):
            print(f"{NAMES[line['speaker']]}: {line['text']}\n")
    print(f"Plan from {datetime.fromtimestamp(meeting['started']):%Y-%m-%d %H:%M}")
    print(plan["summary"])
    for heading in ("settled", "lessons"):
        for line in plan[heading]:
            print(f"  {heading}: {line}")
    for name, part in plan["accounts"].items():
        print(f"\n{name}: {part['stands_for']}")
        if name in pipeline.config.accounts:
            times = pipeline.post_times(pipeline.config.accounts[name])
            print(f"  posts at {', '.join(times) or 'no set times'}")
        for video in part["videos"]:
            label = " / ".join(
                filter(None, (video["area"], video["style"], video.get("character")))
            )
            print(f"  [{label}] {video['hook']}\n      {video['premise']}")
            if video.get("blend"):
                print(f"      Blended from: {' + '.join(video['blend'])}")
    results = tally(pipeline.store.posts(None, "published"), board.results())
    print("\nResults so far (middle values)" if results else "\nNo results yet")
    for key, row in results.items():
        print(f"  {key}: " + ", ".join(f"{k.replace('_', ' ')} {v:g}" for k, v in row.items()))


def run(args: argparse.Namespace) -> int:
    cfg = config.load(args.config)
    if args.command == "check":
        return 0 if check(cfg) else 1

    if args.command == "edit":
        studio.serve(cfg, args.port, args.id, not args.no_browser)
        return 0

    pipeline = Pipeline(cfg)
    store = pipeline.store
    if args.command == "make":
        given = story.load(args.story) if args.story else None
        post = store.get(pipeline.make(cfg.account(args.account), given))
        print(f"Post {post['id']} ({post['status']}): {post['title']}\n{post['video']}")
    elif args.command == "animate":
        for clip in clips(args):
            post = store.get(pipeline.animate(cfg.account(args.account), clip))
            print(f"Post {post['id']} ({post['status']}): {post['title']}\n{post['video']}")
    elif args.command == "queue":
        for post in store.posts(args.account):
            extra = post["link"] or post["error"] or post["video"]
            print(
                f"{post['id']:>4}  {post['status']:<10} {post['account']:<14} {post['title']}\n      {extra}"
            )
    elif args.command in ("approve", "reject", "retry"):
        moves = {
            "approve": (("review",), "approved"),
            "reject": (("review", "approved"), "rejected"),
            "retry": (("failed",), "approved"),
        }
        sources, target = moves[args.command]
        failed = [i for i in args.ids if not any(store.move(i, s, target) for s in sources)]
        for post_id in args.ids:
            print(f"Post {post_id}: {'not changed' if post_id in failed else target}")
        return 1 if failed else 0
    elif args.command == "publish":
        print(f"Posted. {pipeline.publish(args.id)}")
    elif args.command == "meet":
        if not pipeline.team:
            raise config.ConfigError("there is no team in config.yaml. Add a line: team: {}")
        pipeline.team.meet(datetime.now(timezone.utc))
        show_plan(pipeline, talk=True)
    elif args.command == "plan":
        if args.post:
            for line in pipeline.board.talk(post=args.post):
                print(f"{NAMES[line['speaker']]}: {line['text']}")
        else:
            show_plan(pipeline, args.talk)
    elif args.command == "run":
        while True:
            for note in pipeline.tick(datetime.now(timezone.utc)):
                print(f"{datetime.now():%Y-%m-%d %H:%M} {note}", flush=True)
            if not args.watch:
                break
            time.sleep(300)
    return 0


def main() -> None:
    args = parser().parse_args()
    load_dotenv(args.config.resolve().parent / ".env")
    try:
        sys.exit(run(args))
    except KeyboardInterrupt:
        sys.exit(130)
    except Uncertain as error:
        sys.exit(f"{error}. The next run will ask Instagram whether it went live.")
    except (
        config.ConfigError,
        story.StoryError,
        InstagramError,
        httpx.HTTPError,
        OSError,
        ValueError,
        RuntimeError,
    ) as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
