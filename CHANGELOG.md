# Changelog

## 1.6.0 (2026-12-29)

- Review scene-aware translations and OCR suggestions before applying them. Image requests never fall back to another provider.
- Compare character voices locally, save character styles, and reuse earlier translations in the same project.
- Review rule-based line scores and glossary support separately. Filter issues and export a text report.
- Edit subtitle boundaries on a waveform, loop dialogue and review speech and cut alignment.
- Add dark and light themes, session usage estimates, and a CPU fallback for Macs without a Metal device.
- Project format v3 reads v1 and v2. Keep a separate copy for older versions.

## 1.5.0 (2026-12-23)

- Renamed from Altyazı Asistanı to YamaSub, with an icon, a start screen and an about box. Settings, saved API keys and
  the downloaded speech model move over on first start.
- English README, changelog and a demo recording.
- Fixed: two-line captions in .srt files saved on Windows kept an invisible character between the lines.
- Fixed: running the tests overwrote the API key saved in the system keychain.
- Fixed on Windows: stopping a video export could leave a partial file behind.
- Fixed on Windows: RAR and 7z files could not be opened when Git's own `tar` came first in the path.
- Fixed on Windows: the renewal time of the free Gemini quota was shown one hour late in summer.
- Fixed on Windows: `exe_olustur.bat` had lost its line endings.
- CI: linting with ruff and a run on Python 3.13.

## 1.4.0 (2026-12-23)

- Speech recognition rebuilt: background music is lowered first, speech is located by a separate model, and speech that
  produced no text is heard a second time.
- Speakers are told apart by voice. Close exchanges share a subtitle with dashes, distant ones are separated.
- Openings and endings are located by audio fingerprint, MKV chapters or AniSkip. Romanized lyrics go to the top, the
  translation to the bottom, and English lines stay as they are. Pasted lyrics are aligned with the audio.
- A line that the LLM refuses no longer stops the whole translation.
- The review tab lists speech without a subtitle.

## 1.3.0 (2026-12-22)

- Terms are also counted in earlier human translations, from the AniSub API or from local files.
- Video export with burned-in or embedded subtitles and optional AI upscaling to 1080p.
- Subtitle font and size are adjustable, travel inside the .ass file and look the same in the preview.
- Overloaded models are rested and tried again later. A second LLM service can be added.

## 1.2.0 (2026-12-22)

- Daily and per-minute quota limits are recognized and work moves on to the next model.
- Larger batches: a 350-line episode takes 5 to 6 requests.
- Batch jobs and the command line resume from a draft after an interruption.

## 1.1.0 (2026-12-22)

First version kept in this repository.

- Whisper speech recognition with audio track selection.
- Term research on Turkish forums, AniList and X, with suffix-aware counting.
- LLM translation bound to the series glossary, with quality checks, a repair pass and Japanese honorifics.
- Video player, undo, project files, batch mode, evaluation report and command line.
