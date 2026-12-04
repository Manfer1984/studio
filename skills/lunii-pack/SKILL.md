---
name: lunii-pack
description: Build a Lunii story pack (STUdio .zip) from just a character or story name. Finds story audio (podcast RSS feeds incl. Radio France, LibriVox/archive.org, Creative Commons YouTube, a local folder) or writes an original story, finds openly licensed images, creates one folder per story, generates the cover/menu/title voices (cloned voice with local Chatterbox, or edge/Windows/ElevenLabs), builds and verifies the pack and drops it in the STUdio library. Use when the user asks to make, add or create a Lunii / "boîte à histoires" pack, story, history or album, e.g. "/lunii-pack Toudou", "fais un pack Lunii avec des histoires de loup".
---

# Lunii pack builder

Turns a name ("Toudou", "Petit Ours Brun", "les fables de La Fontaine") into a menu pack for the Lunii:
cover (image + spoken title) → "choose a story" prompt → wheel menu of stories (image + spoken title) → story audio.
The result is a STUdio archive `.zip` placed in the STUdio library; the user then transfers it to the box from STUdio.

## The tool

All steps use the bundled CLI `lunii_maker` (Python). Run it from this skill's `scripts/` folder:

```
cd "<this skill's base directory>/scripts" && python -m lunii_maker <command> ...
```

Every command prints JSON on stdout. `python -m lunii_maker <command> -h` shows options.

Before the first run in a session, run `config` and check:
- `library_dir` is the STUdio library (a STUdio.bat bundle uses `<install>\.studio\library`, not `~\.studio\library`).
- `_ffmpeg` is not null (else: `winget install Gyan.FFmpeg`).
- `_tts_venv_ready` and `_voice_reference_ready`: both true means the cloned voice (chatterbox) works.
  Otherwise use `--engine edge` (free neural voice) and tell the user how to set up their voice (see README.md).
- If `pip` packages are missing: `pip install -r requirements.txt` (in `scripts/`).

## Workflow

Arguments: `<name> [--auto] [--count N] [--engine E] [--original]`. Default N = 5 stories.

### 1. Find candidate stories
Search several sources, most relevant first:
1. **Podcasts.** `podcast-shows "<name>"` (Apple directory). Some publishers hide their feed there (`feed: null`, e.g. Radio
   France). Then use WebSearch to find the show page and run `page-feeds <show page url>` to get the RSS feed.
   Radio France show pages are `https://www.radiofrance.fr/<station>/podcasts/<show>`. Known kids' shows:
   *Une histoire et… Oli* (France Inter), *Les Histoires de Toudou*, *Les Odyssées*, *Bestioles*, *Il était une fois…*.
   Then `search-audio "<name or keyword>" --sources podcast --feed <rss>` (`"*"` lists the latest episodes).
2. **Free audiobooks.** `search-audio "<name>" --sources archive,librivox` (French recordings, public domain).
3. **Local files.** `search-audio "<name>" --sources local` (the user's own folder `local_audio_dir`).
4. **YouTube.** `search-audio "<name>" --sources youtube`. It only returns Creative Commons videos. Pass `--allow-any-license` only if the user
   explicitly asks and accepts responsibility for private use.
5. **Other sites.** Use WebSearch, e.g. Audiocité, Littérature audio, publisher sites. `page-audio <url>` lists the MP3 links of a page, and
   `fetch-audio <page url> --index i` downloads one. Use only legitimate, freely offered audio.
6. **Original story.** If `--original` is given, or nothing fits, write the story yourself (see step 3b).

Never try to get audio out of Spotify, Deezer, Audible or other DRM services. Say it is not possible, and look for the same show's public RSS feed instead.

Prefer stories that suit young children, are 3 to 20 minutes long and have a clear title. Skip trailers, "best of" episodes, and very long episodes unless
the user wants them.

Show the user a numbered list: title · duration · source · license. Ask which ones to keep.
With `--auto`, take the best N without asking, and say which ones were chosen.

### 2. Create the pack folder
```
scaffold "<Pack title>" --stories "<title 1>" "<title 2>" ... [--description "..."]
```
Use a short, child-friendly pack title (e.g. "Les histoires de Toudou"). Story titles are read aloud, so clean them up:
- Remove episode numbers, show names and "(partie 1/2)" noise.
- Keep the real story title.
- Write the text to speak in `pack.json` → `stories[i].title_text` when it should differ from the displayed title.

`scaffold` returns the pack folder path. Use it as `<P>` below. Running `scaffold` again with new titles adds stories.

### 3a. Story audio
```
fetch-audio "<url | archive:ID/file | local path | youtube url | page url>" --pack <P> --story <n> --license "<license>" --page "<source page>" [--normalize] [--trim-start S] [--trim-end S]
```
Podcasts often have intro and outro jingles. If the user wants them removed, use `--trim-start` / `--trim-end` (in seconds).
Use `--normalize` when the sources have different volume levels.

### 3b. Original story (when asked or as a fallback)
Write a gentle French story for 3 to 7 year-olds:
- About 400 to 700 words (3 to 5 minutes).
- Simple sentences, a clear beginning, middle and end, and a calm ending.
- Save it as `<P>/<story dir>/story.txt`.

`fill` will read it aloud with the chosen voice. This is slow on CPU with chatterbox: expect about 10 minutes per story.

### 4. Images (320x240, converted automatically)
- **Story image:** if a podcast episode has an `image`, use it:
  `fetch-image <image url> --pack <P> --story <n>`.
  Otherwise run `search-image "<story title or main character> illustration"`. Pick a picture that is child-friendly and clear at small size, from a
  license that allows reuse (CC0, CC BY, CC BY-SA, public domain). Then:
  `fetch-image <url> --pack <P> --story <n> --license "<license>" --creator "<creator>" --page "<page>"`.
  Try 2 or 3 queries (French, then English) if the first results are poor.
- **Cover:** use the show artwork or a character picture: `fetch-image <url> --pack <P> --cover ...`.
- `--fit pad` keeps the whole picture (black bars). The default `crop` fills the screen.
- If an image might not fit, describe it to the user and let them check it.

### 5. Voices
```
fill <P> [--engine chatterbox|edge|sapi|elevenlabs]
```
`fill` creates the missing `cover.mp3` (the pack title), `menu.mp3` ("Choisis une histoire avec la molette.") and each
`title.mp3`, plus the readings of any `story.txt`. It never overwrites existing files: to redo a file, delete it first.
- The default engine is in `config`.
- Every voice clip is loudness-normalized. With chatterbox, a clip that still comes out too quiet (a glitch, often after
  a "forcing EOS token" warning) is generated again automatically. If `fill` prints `warning: ... is still quiet`, tell
  the user, delete that file and run `fill` again.
- If chatterbox is not ready, fall back to `edge` and tell the user.
- ElevenLabs is paid. Use it only if the user has set `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID`.

### 6. Build and report
```
status <P>        # must show "missing": []
build <P>         # writes <Pack title>.zip into the STUdio library and verifies it
```
Report to the user:
- The zip path.
- The list of stories with their sources and licenses (`<P>/CREDITS.txt`).
- What was generated (voices, images).
- The next step: open STUdio (STUdio.bat), find the pack in the library (left), check it in the editor/preview if they want, then
  plug in the Lunii and drag the pack to the device (right).

Running `build` again keeps the same pack UUID, so STUdio shows it as a new version and not as a duplicate pack.

## Rules
- Content is for the family's private use on their own box. Never upload or share packs or downloaded audio.
- Respect licenses. Record the source and license of every file with `--license/--page/--creator` so they end up in CREDITS.txt.
- Keep the user informed when a step is slow (downloads, chatterbox synthesis).
