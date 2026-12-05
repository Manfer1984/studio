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

## Keeping the Lunii safe

Seen three times with firmware 3.1: after a new pack was transferred and played, the Lunii showed no stories once it was
plugged back in, although they were all still on the card. When the Lunii rewrites its `.md` file, it erases every entry
after `.md` in the first block of its main folder, which hides `.pi`, `.content`, `.cfg` and `.logo`. A correct eject
doesn't prevent it. Windows then adds its hidden "System Volume Information" folder right after `.md`, which is a sign of
the wipe, not its cause.

Until the cause is fixed, run these from the `tools` folder of the studio repo, with the Lunii plugged in (drive D:):

1. **Check the card** before and after each transfer, and after the first play of a new pack:
   `python -m lunii_maker device check D:`
   - It needs no admin rights and changes nothing.
   - `"ok": true` means the card is fine. `"packs"` is the number of stories on the Lunii.
2. **Keep a copy of `.md`** (the Lunii's identity file, it can't be rebuilt):
   `python -m lunii_maker device check D: --save-md C:\lunii-backup\lunii.md`
3. **Always eject** the drive in Windows before unplugging, and close STUdio first.
4. If `check` says `"ok": false`, follow the repair below.

## If the Lunii shows no stories

Don't format the card and don't run `chkdsk /f`: the stories are almost certainly still there. Close STUdio, then:

1. In a PowerShell window opened with **Run as administrator**, go to the tools folder (`cd C:\studio\tools`) and make
   a full copy of the card (read-only, about 8 GB):
   `python -m lunii_maker device image D: C:\lunii-backup\card.img`
2. In a normal window, plan the repair on the copy and read the result:
   `python -m lunii_maker device plan C:\lunii-backup\card.img`
   The "after" list should show `.md`, `.logo`, `.cfg`, `.content` and `.pi`.
3. As administrator, apply it:
   `python -m lunii_maker device apply C:\lunii-backup\card.fix.json`
   It writes nothing if the card changed since the copy was made, and it reads the result back.
4. If `check` then says `.md` is empty, put your copy back:
   `python -m lunii_maker device check D: --restore-md C:\lunii-backup\lunii.md`

If anything goes wrong, the copy from step 1 holds the whole card as it was.
