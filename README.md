# Short Form Creator

Writes original short stories, narrates them, turns them into vertical videos and posts them as
Instagram Reels on as many accounts as you set up.

For each account it will:

1. **Write** a new story in that account's niche, using DeepSeek or any OpenAI-compatible model.
   It is told which titles have been used on any of your accounts, so they don't repeat each other.
2. **Narrate** it with a free voice model that runs on your computer.
3. **Render** a 1080x1920 video with a title card, captions that follow each word, and an animated
   background (or your own footage).
4. **Queue** it for your approval, or approve it automatically if you choose.
5. **Post** it at that account's posting times through Instagram's official API.

| Format | What it looks like |
|---|---|
| `narrated` | A first-person story with large word-by-word captions |
| `chat` | A text message conversation that appears as it is read out in two voices |

## Install

You need Python 3.10 or newer and [FFmpeg](https://ffmpeg.org/download.html).

```bash
git clone https://github.com/jjabin/short-form-creator.git
cd short-form-creator
pip install -e .
cp .env.example .env
cp config.example.yaml config.yaml
```

The voice model (about 340 MB) downloads the first time you make a video.

## Try it without any keys

```bash
storyreels make nightshift --story examples/narrated.json
storyreels make pettytexts --story examples/chat.json
```

The videos land in `data/videos/`. You can write your own story files in the same shape.

## Daily use

Put your DeepSeek key in `.env` as `LLM_API_KEY`, then:

```bash
storyreels check             # is everything connected?
storyreels run --watch       # keep queues full and post on schedule
storyreels queue             # what is waiting, posted or failed
storyreels approve 4 5       # allow these to be posted
storyreels reject 6
storyreels publish 4         # post one right now
storyreels retry 7           # queue a failed one again
```

`run --watch` has to stay running. You can instead run `storyreels run` every few minutes from cron
or Task Scheduler. A posting time missed by more than two hours is skipped.

Accounts start with `approval: manual`, so nothing is posted until you approve it. Once you trust the
output, change it to `approval: auto` and that account runs by itself.

## Connect Instagram accounts

1. Switch each Instagram account to a Business or Creator account and link it to a Facebook Page.
2. Create an app at [developers.facebook.com](https://developers.facebook.com/) and add Instagram
   with **Facebook Login for Business**. That version accepts files directly from your computer.
3. Give it the `instagram_basic`, `instagram_content_publish` and `pages_read_engagement`
   permissions, and get a long-lived access token for each account.
4. Put each account's Instagram user ID and token in `.env`, under the names `config.yaml` uses.
5. Run `storyreels check`. It prints the username each token is connected to.

See Meta's [content publishing guide](https://developers.facebook.com/docs/instagram-platform/content-publishing/)
for the details. The API allows up to 100 posts per account in 24 hours.

Posts are marked as AI-generated through the API's own setting. Set `ai_label: false` on an account
to turn that off.

## Settings

`config.example.yaml` shows every account. Beyond what it uses, an account can set `speed` (default
1.12), `backgrounds` (a folder of your own clips) and `music` (a folder of tracks). Only use footage
and music you have the rights to.

To write stories through a local [free-claude-code](https://github.com/Alishahryar1/free-claude-code)
server, set `LLM_BASE_URL=http://127.0.0.1:8082/v1` and `LLM_MODEL` to one of its models.

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

`src/` and `requirements.txt` are the earlier long-video clipper. It does not run yet and nothing in
`storyreels/` depends on it.
