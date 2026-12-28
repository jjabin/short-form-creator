# Short Form Creator

Writes original short stories, narrates them, turns them into vertical videos and posts them as
Instagram Reels on as many accounts as you set up.

A team of AI experts plans what every account posts and checks each story before it is filmed. See
[The team](#the-team).

For each account it will:

1. **Write** a new story in that account's topics and styles, using DeepSeek or any OpenAI-compatible model.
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
| `animated` | A real stand-up or podcast recording, acted out by cartoon characters |

## The team

| Expert | What it does |
|---|---|
| Trend | Reads the day's top Google searches and says which moods and themes could feed a story |
| Viral | Judges whether a stranger would stop, stay and send it to a friend. Scores every draft |
| Marketing | Keeps each account recognizable. Writes the captions and hashtags |
| Scheduler | Picks posting times and keeps accounts out of each other's way |

Once a day they meet. Each expert reads the same facts and everything said before it, then answers
the others. A lead settles the disagreements and writes one plan with video ideas and posting times
for every account. New videos follow that plan, and the viral and marketing experts can send a draft
back twice before it is filmed. A draft that breaks the content rules is never filmed.

Twice a day the results of each Reel from the last two weeks are read from Instagram: reach, sends,
likes, saves, watch time and early skips. The next meeting sees them per topic, style and posting
hour. The team is told not to draw conclusions from fewer than five posts.

```bash
storyreels meet             # meet now and show the discussion and the plan
storyreels plan             # the current plan and results so far
storyreels plan --talk      # with everything the experts said
storyreels plan --post 4    # what they said about one video
```

To steer them, write what you want under `team: direction:` in `config.yaml`. The scheduler only
moves an account's times if it has `schedule: team`, and never adds posts beyond the number of
`post_times` you list. Without a `team:` block, topics and styles simply take turns.

## Topics and styles

Give each account a list of `areas` (what stories are about) and `styles` (how they are told and how
they look). `config.example.yaml` lists the built-in ones and shows how to add your own. Every style
is either `narrated` or `chat`, and can set its own background, pace and caption size.

Set `blend` on an account to the share of its stories that should fuse two unrelated invented ideas
into one new story: `0.5` is half, `1` is all of them. The team picks the pairs, and results are kept
separately so you can see whether blended stories do better. The viral expert also names any known
story, film or joke a draft is too close to and sends it back. That relies on what the model knows, so
it is a filter and not a guarantee.

Two more optional settings per account, both removable at any time:

- `characters` is a list of recurring people you invent. Every story is about one of them, and the
  writer is reminded of their earlier stories so nothing contradicts. The names in the example config
  are placeholders to replace with your own.
- `seconds: [61, 90]` aims for that length. Voices differ in pace, so it learns from each account's own
  videos. `storyreels run` tells you when a video still lands outside the range.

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
storyreels make nightshift --story examples/rules.json
storyreels make nightshift --story examples/livetexts.json
storyreels make pettytexts --story examples/confession.json
```

The videos land in `data/videos/`. You can write your own story files in the same shape.

## Animate stand-up and podcast clips

This keeps the real sound of a recording and draws cartoons to it. It hears who says what and when
people laugh, moves everyone's lips, acts out what is described, and cuts to the reaction on a laugh.

```bash
pip install -e ".[animate]"
storyreels animate pettytexts examples/standup.mp3
storyreels animate pettytexts examples/podcast.mp3 --set podcast --speakers 2
storyreels animate pettytexts show.mp4 --from 12:40 --to 13:45 --credit "@comedian"
storyreels animate pettytexts episode.mp3 --set podcast --find 3    # the parts with most laughs
```

The models that listen (about 550 MB) download the first time and run on your computer. They
understand English. A clip can be up to 3 minutes long. On Linux you may also need
`apt install libegl1 libgl1`.

With `LLM_API_KEY` set, your story model directs each line: the place, the other character, the mood
and what they hold. Without it, words such as "office" or "my mom" decide. `storyreels edit` can
change all of it, plus how the people look. Check the captions there too, because the model
sometimes mishears a word.

**Only use recordings you have permission to use.** Drawing over someone's set or crediting them does
not give you the right to publish or earn from it, so get a written yes first. That is why these
clips always wait for your approval, even on accounts set to `approval: auto`.

The two examples are original jokes in computer voices, with public domain laughter from
[Freesound](https://freesound.org/).

## Daily use

Put your DeepSeek key in `.env` as `LLM_API_KEY`, then:

```bash
storyreels check             # is everything connected?
storyreels run --watch       # keep queues full and post on schedule
storyreels edit              # open the video editor in your browser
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

## The editor

`storyreels edit` opens every video that has not been posted yet. It runs on your computer only.

- **Script:** rewrite, split, move, add or delete lines. Only the changed lines are spoken again.
- **Picture:** drag captions, the title card, text and pictures around on the preview. The preview is
  drawn by the same code as the finished video.
- **Timeline:** drag text, clips and sounds to another moment, or drag a gap to change a pause. They
  stay with their line when earlier lines change.
- **Typed changes:** type what you want, such as "captions bigger and background darker" or "delete
  line 4". Common requests are applied at once without a model. Others go to your story model, so
  they need `LLM_API_KEY`.
- **Polish:** adds zoom on each line, a progress bar and sound accents in one step.

Edits are kept as you make them. **Save video** renders the new version. An approved video goes back
to review as soon as you change it, so a half-finished edit is never posted. Undo reaches back to
when you opened the video.

## Connect Instagram accounts

1. Switch each Instagram account to a Business or Creator account and link it to a Facebook Page.
2. Create an app at [developers.facebook.com](https://developers.facebook.com/) and add Instagram
   with **Facebook Login for Business**. That version accepts files directly from your computer.
3. Give it the `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` and
   `instagram_manage_insights` (for the results) permissions, and get a long-lived access token for each account.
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
