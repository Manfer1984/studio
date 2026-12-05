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

Adverts: some hosts (e.g. audiomeans) insert a ~30 s advert at the start of SOME downloads only, varying per request.
The feed `duration` is the clean length. If the user reports adverts, never cut a fixed amount. Per episode: run
`fetch-audio` without trim, measure `story.mp3` with ffprobe, then `fetch-audio` again with
`--trim-start <trim + (measured - feed duration)>`, and repeat (up to 5 times) until `|measured - feed| < 1.5 s`.
Do it in one background script over all episodes, report the cut per episode, rebuild, and ask the user to listen to
one cut and one uncut episode.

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
  plug in the Lunii and drag the pack to the device (right). After the transfer: close STUdio, eject the Lunii's drive in
  Windows and wait for "Safe to remove hardware" before unplugging.
- Before the transfer, and again after the Lunii has played the new pack and is plugged back in, run `device check D:`
  (see below). It must say `"ok": true`.

Running `build` again keeps the same pack UUID, so STUdio shows it as a new version and not as a duplicate pack.

## Lunii card problems (`device`)
Symptom: the Lunii, or STUdio, finds no story after the Lunii was used and plugged in again. The STUdio log says
`NoSuchFileException: D:\.pi`, or `BufferUnderflowException` (an empty `.md`).

Cause, seen five times on firmware 3.1: sometimes the Lunii copies `.md` to a new cluster and writes the
first 512-byte sector of the root folder with only the volume label and that new `.md` (entries 1–2), then zeros. The
zero means "end of folder", so `.pi`, `.content`, `.cfg` and `.logo` are hidden. The packs themselves are still on the card.
When the card is plugged in again, Windows creates "System Volume Information" right after `.md`: a sign of the wipe, not
its cause. The trigger is unknown: it happened after transfers, after repairs, and once with no story played and the
full unplug routine below, not every time.
- STUdio only reads `.md`.
- No file order survives it. Do not experiment with layouts: an attempt with `.md` last made the next wipe erase the
  entries completely.

Routine for the user:
- Run `device check D:` each time the Lunii is plugged in, especially after a new pack was played.
- After each transfer, once `check` is ok, run `device snapshot D:` (admin, read-only). It saves the healthy root folder
  to `C:\lunii-backup\snapshot-<date>.json`.
- To unplug: eject in Windows, then turn the Lunii off while it is still connected, then unplug. This does NOT prevent the
  wipe (the fifth one happened with it), so the check and the snapshot are what matter.

**Never run `chkdsk /f` and never format first.** chkdsk turns the hidden files into FOUND.000 fragments. Instead:
```
device check D:                                    # no admin: what is visible, is .md empty, how many packs
device snapshot D:                                  # ADMIN, read-only: save the healthy root folder (a few KB)
device image D: C:\lunii-backup\card-<date>.img     # ADMIN, read-only: full copy (about 8 GB, a few minutes)
device plan C:\lunii-backup\card-<date>.img [--snapshot <file>]  # no admin, on the copy only: the repaired root folder
device apply C:\lunii-backup\card-<date>.fix.json    # ADMIN: writes the plan, only if the card still matches the copy
device check D: --restore-md <backup .md>          # if .md is empty: puts the backup back
```
- `image` and `apply` need a PowerShell window opened with "Run as administrator". Give the user the exact command line to
  paste (full path of python.exe and of the tools folder) and ask them to report what it prints.
- Show the user the `plan` result ("after" list, notes) before they run `apply`.
- If the "after" list lacks `.pi`, `.content`, `.cfg` or `.logo`, their entries were erased, not only hidden. Plan again
  with `--snapshot <newest snapshot>`: it puts the missing entries back if their clusters are still allocated.
  - Check the notes: `.pi` must have the size the user expects (16 bytes per pack). A snapshot taken before the last
    transfer has an old `.pi` entry. Its cluster is usually freed and refused, and then the user must transfer again.
  - Without a usable snapshot, take the entries from an older image or a `.fix.json` "after" field, with a script.
- The repair also frees a duplicate "System Volume Information" (Windows makes a new one after each wipe) and moves the
  remaining one to the end of the root folder.
- `.pi` lists the packs on the Lunii (16 bytes each). Compare `"packs"` from `check` with what the user expects; a pack
  the user removed in STUdio is not a sign of damage.
- Keep a backup of `.md` (`device check D: --save-md <file>`). It identifies the Lunii and it cannot be rebuilt from the packs.
- Close STUdio and File Explorer windows on the Lunii before `image` and `apply`.

## Rules
- Content is for the family's private use on their own box. Never upload or share packs or downloaded audio.
- Respect licenses. Record the source and license of every file with `--license/--page/--creator` so they end up in CREDITS.txt.
- Keep the user informed when a step is slow (downloads, chatterbox synthesis).
