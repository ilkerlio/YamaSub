<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.png">
    <img src="docs/logo.png" width="400" alt="YamaSub">
  </picture>
</h1>

<p align="center">Turkish subtitles for anime, with the terms its viewers actually use.</p>

<p align="center">
  <a href="https://github.com/ilkerlio/YamaSub/actions/workflows/test.yml"><img src="https://github.com/ilkerlio/YamaSub/actions/workflows/test.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-3776ab" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-555" alt="macOS | Windows | Linux">
</p>

<p align="center"><b>English</b> · <a href="README.tr.md">Türkçe</a></p>
<p align="center"><a href="#getting-started">Get started</a> · <a href="https://github.com/ilkerlio/YamaSub/archive/refs/heads/main.zip">Download source</a> · <a href="CHANGELOG.md">1.6.0 release notes</a></p>

YamaSub is a desktop app that turns a Japanese anime episode into Turkish subtitles. It listens to the audio, tells
speakers apart, translates with an LLM and can burn the result into a 1080p video.

Turkish fans argue over terms: should 仲間 stay *nakama* or become *yoldaş*? The app does not leave that choice to the
LLM. It counts what Turkish viewers write on forums and what earlier human translators used, picks the winner, and
checks that every line sticks to it.

The name comes from *yamabiko*, the mountain spirit of Japanese folklore that answers your voice with an echo.

![YamaSub 1.6.0 showing scene review, line checks and the audio waveform](docs/studyo.png)

*The Turkish interface with a sample scene and example translations. [Step-by-step guide in Turkish](BASLANGIC.md).*

## Studio tools in 1.6.0

- **Scene translation.** Compare suggestions for a single subtitle using nearby dialogue and up to three video frames. Choose which edits to apply.
- **On-screen text.** Read signs in a paused frame with a vision model or try experimental local OCR on macOS.
- **Characters and voices.** Label speakers, save dialogue style notes, compare voices locally and reuse earlier translations within a project.
- **Timing and review.** Drag boundaries on the waveform, loop a line and preview alignment to speech and cuts. Press F8 to review flagged lines and export a report.
- **Session usage.** Switch between light and dark themes, track tokens and requests, and enter unit prices to estimate cost.

<details>
<summary>Translation demo with the previous interface</summary>

![Demo: open an episode, research terms, translate, preview](docs/demo.gif)

*The real interface (in Turkish) with a made-up scene and canned LLM replies. Processing time is cut.*

</details>

**Built with** Python, PySide6 (Qt), faster-whisper, ONNX Runtime, FFmpeg and any OpenAI-compatible LLM API.

## Highlights

- **Speech recognition built for loud music.** Background music is lowered before Whisper listens, and speech that
  produced no text is heard a second time.
- **Speakers stay apart.** Close exchanges share a subtitle with dashes, distant ones get their own.
- **Openings and endings.** Romanized lyrics at the top, Turkish at the bottom, English lines left alone. A song you
  corrected once is reused in the next episode.
- **Terminology from evidence.** Usage counts are aware of Turkish suffixes (*nakamalarını* counts for *nakama*) and are
  shown next to every decision, so the user can overrule them.
- **Translation with checks.** Missing terms, dropped honorifics, reading speed and overlong lines are detected in code
  and sent back for one repair pass.
- **Text translation fallback.** Request counts vary with episode length and repair passes. When a model is overloaded or out of quota,
  the next one takes over, and interrupted work resumes where it stopped.
- **Video export.** Burned-in or embedded subtitles, with optional AI upscaling that runs locally.

![An opening line and a two-speaker line](docs/satirlar.png)

## How it works

```mermaid
flowchart TD
    EP["Episode"] --> ASR["Speech recognition<br/>Spleeter, pyannote, CAM++, Whisper"]
    EP --> SONG["Opening and ending<br/>fingerprint, chapters, AniSkip"]
    ASR --> LINES["Subtitle lines"]
    SONG --> LINES
    LINES --> CAND["LLM proposes<br/>term variants"]
    WEB["Forums, X and<br/>earlier translations"] --> COUNT["Count real usage"]
    CAND --> COUNT
    COUNT -->|series glossary| TR["LLM translation"]
    LINES --> TR
    TR --> CHECK["Checks and repair pass"]
    CHECK --> OUT[".ass, .srt or video<br/>Real-ESRGAN, ArtCNN"]
```

The LLM only proposes candidates. Forum posts are de-duplicated and stripped of quotes before counting, and each earlier
translator gets one vote no matter how many episodes they subtitled. If the two sources disagree, the term is marked
as disputed and the user decides.

## Results

**Speech recognition.** 108 short lines with known timing, voiced by 12 synthetic speakers (VOICEVOX) and mixed with
music. This dialogue was not used for tuning.

| Audio | Lines with no subtitle, v1.3 → v1.4 | Subtitles merging two people, v1.3 → v1.4 |
|---|---|---|
| No music | 2 → 1 | 30 of 44 → 0 of 103 |
| Music 5 dB below speech | 7 → 1 | 30 of 43 → 0 of 101 |
| Music 3 dB above speech | 46 → 4 | 17 of 33 → 2 of 98 |

Five real single-speaker recordings (58 seconds in total) showed no gain: both versions made 4.5% character errors
without music, and with loud music v1.4 made 7.1% against 6.1% before.

**Overload handling.** 300 simulated runs per row, each translating a 350-line episode while the simulated server
answers 503 (busy) part of the time:

| Time the main models are busy | Finished, v1.2 | Finished, v1.3 |
|---|---|---|
| 60% | 99% | 100% |
| 85% | 91% | 100% |
| 95% | 85% | 100% |

The remaining measurements (model comparison, honorific detection, upscaling) are in the
[Turkish README](README.tr.md#ölçümler). No full anime episode has been scored against a human transcript yet.

## Engineering notes

- **Most missing lines never reached Whisper.** Mixing dialogue with known timing into loud music showed that the voice
  activity detector in front of Whisper had thrown away 42 of the 46 lost lines. Lowering the music by 12 dB, replacing
  the detector and listening again to speech without text left 4 lines unwritten.
- **Structure instead of prompting.** The LLM cannot merge two speakers, because each of them is sent under a separate
  id and the code rebuilds the subtitle.
- **Three answers, not two.** Voice similarity between neighbouring lines is normalized against the whole episode and
  gives *same*, *different* or *unsure*. Unsure lines are separated without a dash, since a wrong dash is wrong
  information.
- **Finding the same opening again.** Episodes are reduced to 32-bit audio fingerprints and compared at every offset
  with an FFT, which survives re-encoding.
- **One refused line does not sink a batch.** An empty reply is split until the refused line is isolated, then that
  line alone goes to another model.
- **The preview is the output.** Tests draw the same subtitle with the app and with libass, and the text must land in
  the same place to within 7 pixels at 1080p.

## Getting started

Python 3.12 or 3.13 is required.

| | Run | Build a standalone app |
|---|---|---|
| macOS | `bash calistir.command` | `bash app_olustur.command` |
| Windows | `calistir.bat` | `exe_olustur.bat` |
| Linux | `pip install -r requirements.txt && python main.py` | |

Add an LLM API key under **Araçlar > Ayarlar** (Gemini, any OpenAI-compatible service, or Ollama on your own machine).
Keys are kept in the system keychain. The Whisper model is downloaded on first use.

To try it without a video of your own, open `ornek/ornek.srt` and add `ornek/ornek_forum.txt` with
**Terimler > Forum dosyası ekle**.

**Try the editor without an API key.** Open `ornek/ornek.srt`, double-click a Turkish cell and type your translation. Select **Sesi yükle** to display the audio waveform. Drag either boundary and use **Döngü** to loop the current line.

**Upgrading.** Version 1.6 reads v1 and v2 projects and writes v3. Keep a copy of the original `.altyazi` file if you need to reopen it in an older version.

There is also a command line:

```
python main.py forum "One Piece"
python main.py cevir episode1.mkv episode2.mkv --anime "One Piece"
python main.py video episode1.mkv --1080p
```

## Tests

```
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
python -m pytest -q -rs
```

More than 300 tests run on Linux, macOS and Windows without network access or API keys. They drive the real window
against a local mock LLM server, render subtitles with ffmpeg and check audio and video sync.

## Project layout

| Path | Role |
|---|---|
| `yamasub/pipeline.py` | Runs the steps in order |
| `yamasub/asr.py`, `vocals.py`, `voices.py`, `lines.py` | Speech recognition, music separation, speakers, line building |
| `yamasub/songs.py`, `romaji.py` | Openings and endings, fingerprints, lyric alignment, romanization |
| `yamasub/forums.py`, `sources.py`, `oldsubs.py`, `terms.py` | Evidence gathering, counting, term decisions |
| `yamasub/translate.py`, `llm.py`, `quality.py`, `honorifics.py` | Translation, model fallback, checks |
| `yamasub/style.py`, `video.py`, `upscale.py` | Subtitle look, video export, AI upscaling |
| `yamasub/evaluate.py` | CER, chrF2 and the evaluation report |
| `yamasub/scene.py`, `studio.py` | Scene review, OCR, translation memory, timing and voice comparison |
| `yamasub/gui/`, `cli.py` | PySide6 interface and command line |

Interface and code comments are in Turkish.

## Data and responsible use

- The forum reader follows `robots.txt`, identifies itself, waits 2 seconds between requests and stops when a site
  refuses. It reads at most 4 threads per site, stores no user names and keeps counts instead of posts.
- Audio processing stays local. Normal translation sends subtitle text and short forum excerpts to your configured LLM service.
- Automatic and batch translation send no frames. After confirmation, scene translation sends up to three frames, nearby lines, relevant terms and character notes to the primary provider. Visual OCR sends one frame. Image requests do not follow redirects or switch providers.
- Experimental local OCR uses Apple Vision and Swift command-line tools on macOS. It never switches to a cloud service.
- AniList, AniSkip and AniSub only learn which series and episode you are working on.
- Lyrics are not downloaded. They come from speech recognition or from what you paste.
- Use it only with content you have the right to watch, and do not commit copyrighted subtitles.

## Limitations

- Line scores flag rule violations. A high score cannot establish translation accuracy.
- Lyrics, shouting and overlapping speech are still misheard often.
- Speakers are told apart by voice only. A character who whispers and then shouts may be taken for two people.
- Little-known series may have no forum evidence, in which case terms are marked as weak.
- The X and AniSub integrations are only tested against mock servers.
- On macOS speech recognition runs on the CPU.

## Third-party components

| Component | Used for | License |
|---|---|---|
| [DINish](https://github.com/playbeing/dinish) | Dialogue font | SIL OFL 1.1 |
| Altyazi Masal, derived from [Smythe](https://fonts.google.com/specimen/Smythe) by Vernon Adams | Song font | SIL OFL 1.1 |
| [Spleeter](https://github.com/deezer/spleeter) | Music separation | MIT |
| [pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) | Speech and speaker change detection | MIT |
| [3D-Speaker CAM++](https://github.com/modelscope/3D-Speaker) | Voice comparison | Apache 2.0 |
| [Real-ESRGAN animevideov3](https://github.com/xinntao/Real-ESRGAN) | Upscaling | BSD-3-Clause |
| [ArtCNN](https://github.com/Artoriuz/ArtCNN) | Upscaling | MIT |

License texts are in `yamasub/fontlar` and `yamasub/modeller`.
