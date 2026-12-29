# lunii-pack skill: setup

This skill builds Lunii story packs for STUdio. You give it a character or story name. It finds the stories, the images and the voices.
It then builds a `.zip` that STUdio shows in its library.

## Install the skill

- **Claude Code (all your projects):** copy this folder, with its `scripts/` sub-folder, to `%USERPROFILE%\.claude\skills\lunii-pack\`.
  Then type `/lunii-pack Toudou`.
  From the studio repo, run `powershell -ExecutionPolicy Bypass -File tools\package_skill.ps1`. It builds
  `dist\lunii-pack-skill.zip` and installs the skill there for you.
- **claude.ai (your skills library):** upload `dist\lunii-pack-skill.zip` in Settings > Capabilities > Skills.
  In claude.ai the sandbox has no access to your PC: it cannot use your STUdio library or your local cloned voice, and it may not
  reach every website. It can still search, build the zip and give it to you to download, using the edge voice. The full flow
  works best in Claude Code on your PC.

## One-time setup on your PC

1. Run `powershell -ExecutionPolicy Bypass -File tools\setup_tts.ps1` from the studio repo. It installs:
   - ffmpeg;
   - the Python packages;
   - a separate environment for Chatterbox, the free local voice cloning, which downloads a few GB.
2. Tell the tool where STUdio and your stories live. This is already done on the PC where it was created. Change a path with:
   ```
   python -m lunii_maker config --set "library_dir=C:\...\Inulkit\.studio\library" "stories_dir=C:\...\stories"
   ```
   The settings are saved in `%USERPROFILE%\.lunii_maker.json`.
3. Record your voice:
   - Record **10 to 30 seconds** of yourself reading French in a calm, natural voice, in a quiet room.
   - Your phone is fine. Speak about 20 cm from the microphone, with no music or echo.
   - Read any short children's text. For example: *« Il était une fois, dans une petite maison au bord de la forêt, un loup qui
     n'aimait pas faire peur. Chaque soir, il regardait les étoiles et rêvait de faire rire ses amis. »*
   - Then install the recording: `python -m lunii_maker set-voice my-voice.m4a`
4. Test it: `python -m lunii_maker tts "Bonjour, voici une histoire." test.mp3`

## Voice engines

| Engine | Cost | Your voice? | Notes |
|---|---|---|---|
| `chatterbox` (default) | free, offline | yes (cloned) | Slow on a laptop processor: 10 to 60 s per sentence. |
| `edge` | free, online | no | Natural French voice `fr-FR-DeniseNeural`. You can change it in the config (`edge_voice`). |
| `sapi` | free, offline | no | The Windows "Hortense" voice. Sounds robotic. |
| `elevenlabs` | Starter plan about $6/month (often $1 the first month) | yes (cloned) | Run `clone-voice <folder of recordings>` once, then set `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID`. |

## Where stories come from

| Source | Status |
|---|---|
| Podcast RSS feeds | ✅ Apple's podcast directory, plus Radio France feeds found on their show pages. |
| Public domain audiobooks | ✅ archive.org and LibriVox. |
| A local folder | ✅ Your own files, in `local_audio_dir`. |
| YouTube | ✅ Creative Commons videos only, unless you explicitly allow others for private use. |
| Original stories | ✅ Written by Claude and read in your voice. |
| Other websites | ✅ Claude finds them with web search; the audio links on a page can be downloaded. |
| Spotify, Deezer, Audible | ❌ Their audio is copy-protected and can't be extracted. Claude looks for the same podcast's public RSS feed instead. |

### Adverts in podcasts

Some podcast hosts insert an advert (about 30 s) at the start of an episode when it is downloaded. It isn't in every
download. The length given in the podcast feed is the length without the advert, so pass it as
`fetch-audio --expected-duration <seconds>`. The tool then compares the length, downloads again (up to 4 times) to get a
clean copy, and if it cannot, cuts the extra seconds at the start and prints a warning. Listen to one cut episode, then
rebuild, transfer, check the card, and take a new snapshot (see below).

## Quality criteria

`build` and `verify` run `python -m lunii_maker quality <pack folder | zip> [--json]`. Errors stop `build` (unless `--force`).

| Criterion | Error | Warning |
|---|---|---|
| 1. Metadata | no author, age or description; description equal to the title; zip name differs from the template | |
| 2. Audio | start silence under 0.45 s; loudness more than 3 LU from -16 LUFS; true peak above -0.5 dBTP; not 44.1 kHz; length differs from the feed by more than 5 s | loudness 1.5-3 LU off; end silence under 0.2 s; advert gap 2-5 s |
| 3. Images | wrong size or format | background not black; not on black; too many colours; too detailed |
| 4. Night mode | night mode on but not available; stories not in one shared node; a story that leads to itself | more than 10 stories |

No ffmpeg: the audio checks are skipped ("audio non vérifié").

## Commands added for the criteria

| Command | Use |
|---|---|
| `meta <pack> --author --age-min --age-max --description --night-mode on\|off --zip-name` | edit the pack metadata |
| `upgrade <pack> [--author --age-min --age-max] [--fix-audio] [--dry-run] [--library]` | bring an old pack up to date (same UUID) |
| `quality <folder\|zip> [--json]` | check the 4 criteria |
| `build <pack> [--force]` | quality check, zip, quality check on the zip, `.airtable.txt` |
| `search-pictogram "<english keyword>"` | find an OpenMoji pictogram (CC BY-SA 4.0) |
| `fetch-image ... --style photo\|pictogram\|pictogram-white` | fit an image on black |
| `fetch-audio ... --expected-duration S [--no-normalize]` | advert detection, loudness normalization |
| `device fix D: [--backup-dir DIR] [--snapshot FILE] [--yes] [--dry-run]` | one-step Lunii card repair (administrator PowerShell): check, partial copy, plan, confirmation, apply, check again |

`build` writes `<pack folder>/<zip name>.airtable.txt`: a text to paste into Airtable (title, author, age, version, duration,
description, stories, credits). Nothing is sent anywhere.

## Config keys

Set with `python -m lunii_maker config --set key=value`.

| Key | Default | Meaning |
|---|---|---|
| `zip_name_template` | `{title} - {author} - {age}+ - v{version}` | also `{age_min} {age_max} {language}` |
| `age_min` | 3 | default minimum age |
| `loudness_target` | -16 | LUFS |
| `true_peak` | -1.0 | dBTP |
| `lead_silence` | 0.5 | seconds at the start of each audio file |
| `tail_silence` | 0.3 | seconds at the end |

## Tests

```
cd C:\studio\tools
python -m unittest discover -s tests -t . -v
```

## Keeping the Lunii safe

Seen five times with firmware 3.1: the Lunii showed no stories once it was plugged back in, although they were all still
on the card. Sometimes the Lunii copies its `.md` file to a new place on the card,
then rewrites the start of its main folder with only that `.md`. That hides `.pi`, `.content`, `.cfg` and `.logo`.
It happened after new transfers, after repairs, and once with no story played at all, but not every time. The trigger
is unknown.
- It isn't caused by STUdio, which only reads `.md`, or by Windows.
- Ejecting and turning the Lunii off before unplugging doesn't prevent it: the fifth wipe happened with that routine.
- Changing the order of the files doesn't prevent it.
- The stories themselves have never been damaged.
- Windows then adds its hidden "System Volume Information" folder right after `.md`. That's a sign of the wipe, not its
  cause.

### Routine

Run these from the `tools` folder of the studio repo (`cd C:\studio\tools`), with the Lunii plugged in (drive D:).

**Once:** keep a copy of `.md`, the Lunii's identity file. It can't be rebuilt.
`python -m lunii_maker device check D: --save-md C:\lunii-backup\lunii.md`

**Each time you plug the Lunii in**, and especially after it has played a newly transferred pack:
1. Check the card: `python -m lunii_maker device check D:`
   - It needs no admin rights and changes nothing.
   - `"ok": true` means the card is fine.
   - `"packs"` is the number of stories on the Lunii. Compare it with what you expect.
2. If it says `"ok": false`, don't transfer anything, don't play the Lunii, and run the one-step repair in a PowerShell
   window opened with **Run as administrator**: `python -m lunii_maker device fix D:` (add `--dry-run` to only look).
   It copies, plans, shows what it would write and asks before writing. If it refuses, send its output to Claude.
3. If it says `"ok": true` and you changed something (a transfer), save a **snapshot** of the healthy folder. It needs
   a PowerShell window opened with **Run as administrator**, and it reads only:
   `python -m lunii_maker device snapshot D:`
   It writes a small file, `C:\lunii-backup\snapshot-<date>.json`, which the repair can use to bring back files whose
   entries were erased.
4. To unplug:
   1. Close STUdio.
   2. Eject the drive in Windows and wait for "Safe to remove hardware".
   3. Turn the Lunii off while it is still connected.
   4. Unplug the cable.

   This is the cleanest way to unplug it, but it doesn't prevent the wipe on its own. What protects your packs is the
   check each time you plug it in, and a fresh snapshot after each transfer.

Keep the newest snapshot, the newest card copy, its `.fix.json`, and the copy of `.md` in `C:\lunii-backup`. Older
card copies (about 8 GB each) can be deleted.

If the problem becomes frequent, the Lunii's own app (Luniistore) can restore the device or update its firmware. It may
remove the packs made with STUdio, which then have to be transferred again from the STUdio library.

## If the Lunii shows no stories

Don't format the card and don't run `chkdsk /f`: the stories are almost certainly still there. Close STUdio and any File
Explorer window on the Lunii, then:

1. In a PowerShell window opened with **Run as administrator**, go to the tools folder (`cd C:\studio\tools`) and make
   a full copy of the card (read-only, about 8 GB). Give each copy a new name, with the date:
   `python -m lunii_maker device image D: C:\lunii-backup\card-<date>.img`
2. In a normal window, plan the repair on the copy and read the result:
   `python -m lunii_maker device plan C:\lunii-backup\card-<date>.img`
   - The "after" list should show `.md`, `.logo`, `.cfg`, `.content` and `.pi`.
   - If some of them are missing, the Lunii erased their entries completely. Plan again with your newest snapshot:
     `python -m lunii_maker device plan C:\lunii-backup\card-<date>.img --snapshot C:\lunii-backup\snapshot-<date>.json`
     If they are still missing, don't apply, and ask Claude for help.
3. As administrator, apply it:
   `python -m lunii_maker device apply C:\lunii-backup\card-<date>.fix.json`
   It writes nothing if the card changed since the copy was made, and it reads the result back.
4. Check again: `python -m lunii_maker device check D:` should say `"ok": true`. If it says `.md` is empty, put your copy
   back: `python -m lunii_maker device check D: --restore-md C:\lunii-backup\lunii.md`

If anything goes wrong, the copy from step 1 holds the whole card as it was.
