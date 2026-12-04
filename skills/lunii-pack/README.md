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
