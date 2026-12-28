"""Command line: storyreels make | queue | approve | reject | retry | publish | run | check"""

import argparse
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from . import config, story, voice
from .instagram import Instagram, InstagramError, Uncertain
from .pipeline import Pipeline


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="storyreels", description=__doc__)
    root.add_argument("--config", type=Path, default=Path("config.yaml"))
    commands = root.add_subparsers(dest="command", required=True)

    make = commands.add_parser("make", help="make one video and add it to the queue")
    make.add_argument("account")
    make.add_argument("--story", type=Path, help="use this story file instead of writing one")

    queue = commands.add_parser("queue", help="list the videos and their state")
    queue.add_argument("account", nargs="?")

    for name, text in (
        ("approve", "allow videos to be posted"),
        ("reject", "drop videos from the queue"),
        ("retry", "put failed videos back in the queue"),
    ):
        commands.add_parser(name, help=text).add_argument("ids", nargs="+", type=int)

    commands.add_parser("publish", help="post one approved video now").add_argument("id", type=int)

    run = commands.add_parser("run", help="post what is due and refill every queue")
    run.add_argument("--watch", action="store_true", help="keep running, checking every 5 minutes")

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


def run(args: argparse.Namespace) -> int:
    cfg = config.load(args.config)
    if args.command == "check":
        return 0 if check(cfg) else 1

    pipeline = Pipeline(cfg)
    store = pipeline.store
    if args.command == "make":
        given = story.load(args.story) if args.story else None
        post = store.get(pipeline.make(cfg.account(args.account), given))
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
