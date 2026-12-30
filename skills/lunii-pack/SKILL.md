---
name: lunii-pack
description: Build a Lunii story pack (STUdio .zip) from just a character or story name. Finds story audio (podcast RSS feeds incl. Radio France, LibriVox/archive.org, Creative Commons YouTube, a local folder) or writes an original story, finds openly licensed images, creates one folder per story, generates the cover/menu/title voices (cloned voice with local Chatterbox, or edge/Windows/ElevenLabs), builds and verifies the pack and drops it in the STUdio library. Use when the user asks to make, add or create a Lunii / "boîte à histoires" pack, story, history or album, e.g. "/lunii-pack Toudou", "fais un pack Lunii avec des histoires de loup".
---

# Lunii pack builder

Turns a name ("Toudou", "Petit Ours Brun", "les fables de La Fontaine") into a menu pack for the Lunii:
cover (image + spoken title) → "choose a story" prompt → wheel menu of stories (image + spoken title) → story audio.
The result is a STUdio archive `.zip` placed in the STUdio library; the user then transfers it to the box from STUdio.

## Quality criteria

Every pack must meet 4 criteria. `build` and `verify` run `quality` and report errors and warnings.
1. **Metadata.** The pack has an author/source, a minimum age, a 1-3 sentence French description, a version, and a zip name
   made from the template (`{title} - {author} - {age}+ - v{version}`).
2. **Audio.** Loudness about -16 LUFS, true peak at most -1 dBTP, 44.1 kHz, and 0.5 s of silence at the start. This is automatic
   when audio is fetched or generated.
3. **Images.** 320x240 on a black background, few colours, simple shapes (a pictogram). Photos get warnings.
4. **Night mode.** The pack plays its stories one after the other (one shared "stories" node, `nightModeAvailable` true).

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
meta <P> --author "<source>" --age-min 3 [--age-max N] --description "<1-3 short French sentences>"
```
Collect the author/source (e.g. "Radio France – France Inter"), the minimum age (default 3) and a short factual, child-friendly
description. Derive them from the feed when you can; ask the user only if unclear. The description must not repeat the title.
`meta` also sets `--night-mode on|off` and `--zip-name <template>`.
Use a short, child-friendly pack title (e.g. "Les histoires de Toudou"). Story titles are read aloud, so clean them up:
- Remove episode numbers, show names and "(partie 1/2)" noise.
- Keep the real story title.
- Write the text to speak in `pack.json` → `stories[i].title_text` when it should differ from the displayed title.

`scaffold` returns the pack folder path. Use it as `<P>` below. Running `scaffold` again with new titles adds stories.

### 3a. Story audio
```
fetch-audio "<url | archive:ID/file | local path | youtube url | page url>" --pack <P> --story <n> --license "<license>" --page "<source page>" [--expected-duration <seconds>] [--trim-start S] [--trim-end S] [--no-normalize]
```
- Loudness normalization and 0.5 s of silence at the start are automatic. Use `--no-normalize` only for a good reason.
- For podcasts, ALWAYS pass `--expected-duration <the feed duration in seconds>`. Some hosts (e.g. audiomeans) add a ~30 s advert
  to some downloads only. The tool compares the length with the feed, downloads again if needed (up to 4 times), and cuts
  an advert at the start if it cannot get a clean copy. It prints a warning when it cuts: tell the user, and ask them to
  listen to one cut episode.
- Podcasts often have intro and outro jingles. If the user wants them removed, use `--trim-start` / `--trim-end` (in seconds).

### 3b. Original story (when asked or as a fallback)
Write a gentle French story for 3 to 7 year-olds:
- About 400 to 700 words (3 to 5 minutes).
- Simple sentences, a clear beginning, middle and end, and a calm ending.
- Save it as `<P>/<story dir>/story.txt`.

`fill` will read it aloud with the chosen voice. This is slow on CPU with chatterbox: expect about 10 minutes per story.

### 4. Images (320x240, converted automatically)
- **Prefer a pictogram** (simple icon on black, clear on the small screen). Run `search-pictogram "<English keyword>"` (OpenMoji,
  CC BY-SA 4.0), e.g. `wolf`, `moon`, `rainbow`. Then pass the result's url, license, creator and page:
  `fetch-image <png url> --pack <P> --story <n> --style pictogram --license "<license>" --creator "<creator>" --page "<page>"`.
  Use `--style pictogram-white` for black line-art.
- **Photo or artwork** (podcast episode `image`, show artwork): use `--style pictogram` too, so it is fitted on black:
  `fetch-image <image url> --pack <P> --story <n> --style pictogram`. Otherwise run `search-image "<story title or main
  character> illustration"` and pick a clear, child-friendly picture with a license that allows reuse (CC0, CC BY, CC BY-SA,
  public domain), then pass `--license --creator --page`. Try 2 or 3 queries (French, then English).
- **Cover:** the show artwork or a character picture: `fetch-image <url> --pack <P> --cover --style pictogram ...`.
- The tool prints image warnings (background not black, too many colours, too detailed). Report them to the user.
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
build <P>         # runs quality, writes the zip into the STUdio library, runs quality and verify on the zip
```
`build` stops on quality errors (exit 1). Fix them, or use `--force` only if the user agrees. Report to the user:
- The zip path and name, and the version.
- Quality errors and warnings (by criterion, in plain words).
- The path of `<P>/<zip name>.airtable.txt`: "à coller dans Airtable : rien n'est envoyé". The tool only writes this
  text file. Never send anything to Airtable.
- The list of stories with their sources and licenses (`<P>/CREDITS.txt`).
- What was generated (voices, images).
- The next step: open STUdio (STUdio.bat), find the pack in the library (left), check it in the editor/preview if they want, then
  plug in the Lunii and drag the pack to the device (right). After the transfer: close STUdio, eject the Lunii's drive in
  Windows and wait for "Safe to remove hardware" before unplugging.
- Before the transfer, and again after the Lunii has played the new pack and is plugged back in, run `device check D:`
  (see below). It must say `"ok": true`.

Running `build` again keeps the same pack UUID, so STUdio shows it as a new version and not as a duplicate pack. If the content
changed, the version number goes up and the old zip of the same pack is removed from the library.

### Night mode
Night mode is on by default: the next story starts when one ends. It chains at most 10 stories: with more, `quality` warns
and the pack still builds. Confirmed on the user's Lunii (2026-12-30, Petit Lapin packs): the stories chain when night
mode is switched on in the Lunii's own settings (long press on the Home button, then the night mode option). If a user
says the stories stop at the end, tell them to switch it on there; nothing in the pack needs changing. Don't edit `.cfg`.
Voice clips: Chatterbox often ends a take with a short blip or breath; `fill` trims these, but ask the user to listen to the
cover and menu clips, and regenerate (delete + `fill`) any that still sound wrong.

## Old packs (`upgrade`)
Packs made before these criteria load fine, but they fail the checks. To bring one up to date (the pack UUID never changes):
```
upgrade <P> --author "<source>" --age-min 3 [--age-max N] [--dry-run]    # metadata and defaults, no audio change
quality <P>                                                              # see what fails
upgrade <P> --fix-audio                                                  # re-normalize only the files that fail
meta <P> --description "<1-3 short French sentences>"
build <P>                                                                # version goes up, old zip replaced
```
`--fix-audio` is slow (about a minute for a few stories) and keeps the originals once in `<P>/_orig/`.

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

**Never run `chkdsk /f` and never format first.** chkdsk turns the hidden files into FOUND.000 fragments.

**First thing to give the user on `"ok": false`: `device fix D:`** (one step, administrator PowerShell, close STUdio and
Explorer first). Exact paste-ready line:
```
cd C:\studio\tools; C:\Users\manol\AppData\Local\Programs\Python\Python314\python.exe -m lunii_maker device fix D:
```
It checks the card (healthy: says so and writes nothing), makes a partial copy in `C:\lunii-backup\lunii-D-<date-time>.partial`,
picks the newest `snapshot-*.json` that belongs to this card, plans, prints a summary (before/after, notes, changed
bytes, packs from `.pi` vs the snapshot, warnings) plus the JSON, then asks "Écrire la réparation sur D: ? (oui/non)",
applies with the same guards as `apply`, and checks again. Flags: `--backup-dir`, `--snapshot <file>`, `--yes` (no
question), `--dry-run` (never writes). It refuses, writes nothing and exits non-zero if "after" lacks `.md`, `.pi`,
`.content`, `.cfg` or `.logo`, or if the `.pi` size differs from the snapshot; without an interactive console and without
`--yes` it only prints the `apply` command. **Rule: Claude reads the printed result before anything else**: ask the user
to paste it, and on a refusal do not improvise a write, analyse it (manual path below).

Manual fallback, step by step:
```
device check D:                                    # no admin: what is visible, is .md empty, how many packs
device snapshot D:                                  # ADMIN, read-only: save the healthy root folder (a few KB)
device image D: C:\lunii-backup\card-<date>.part --partial   # ADMIN, read-only: partial copy (about 4 MB, seconds)
device plan C:\lunii-backup\card-<date>.part [--snapshot <file>]  # no admin, on the copy only: the repaired root folder
device image D: C:\lunii-backup\card-<date>.img   # ADMIN, read-only, OPTIONAL: full copy (about 8 GB, minutes), extra backup
device apply C:\lunii-backup\card-<date>.fix.json    # ADMIN: writes the plan, only if the card still matches the copy
device check D: --restore-md <backup .md>          # if .md is empty: puts the backup back
```
- `image` and `apply` need a PowerShell window opened with "Run as administrator". Give the user the exact command line to
  paste (full path of python.exe and of the tools folder) and ask them to report what it prints.
- The partial copy (`--partial`) is the default first step: it holds the reserved sectors (boot sector, FSInfo, backup
  boot), both FATs, the root folder clusters and the clusters of `.md`, `.pi` and `.content`, which is all that `plan` and
  `apply` read. `plan` and `apply` accept it like a full image; a read outside the stored regions raises an error, never
  zeros. `plan` records a checksum of the reserved sectors, both FATs and the root folder in the fix file, and `apply`
  refuses to write if any of them changed on the card since the copy. A full image is only an optional extra backup
  (the packs are not at risk by this repair, which writes a few bytes of the root folder).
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
- Never send anything to Airtable or any other service. The `.airtable.txt` file is for the user to paste.
- Keep the user informed when a step is slow (downloads, chatterbox synthesis).
