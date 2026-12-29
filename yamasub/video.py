"""Video çıktısı: altyazıyı görüntüye gömer veya dosyaya ekler, istenirse AI ile 1080p'ye büyütür.

Akış: PyAV kareleri okur, ONNX modeli büyütür, ffmpeg altyazıyı çizip sıkıştırır. İş ayrı bir süreçte yürür:
program donmaz, ekran kartı sürücüsü çökerse açık proje kaybolmaz.
"""

from __future__ import annotations

import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from queue import Queue
from threading import Thread

import av
import numpy as np
import pysubs2

from . import config, media, subs, upscale
from .style import Look, font_file
from .subs import Cancelled, Document

BURN, TRACK, NONE = "burn", "track", "none"  # görüntüye göm, kapatılabilir parça olarak ekle, ekleme
FULL_HD = (1920, 1080)
QUALITY = {"yüksek": 17, "normal": 20, "küçük dosya": 24}  # x264 CRF
_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30), Fraction(50),
          Fraction(60000, 1001), Fraction(60)]
_MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac"}
_MP4_TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]


class VideoError(ValueError):
    pass


@dataclass
class Info:
    width: int
    height: int
    display: tuple[int, int]  # piksel oranı düzeltilmiş boyut
    rate: Fraction
    seconds: float
    start: float  # dosyadaki ilk zaman damgası
    matrix: str  # renk düzeni: bt601 | bt709
    audio: list[media.Track]


@dataclass
class Job:
    source: str
    output: str
    subtitle: str = ""  # hazırlanmış .ass
    mode: str = BURN
    model: str = ""  # upscale.KINDS anahtarı, boşsa büyütme yok
    quality: str = "normal"
    language: str = "ja"  # öne alınacak ses
    start: float = 0.0  # kısa deneme için
    seconds: float = 0.0
    safe: bool = False  # ekran kartı kullanma


@dataclass
class Result:
    output: str
    size: tuple[int, int]
    seconds: float  # geçen süre
    fps: float = 0.0  # işlenen kare/sn, büyütme yoksa 0
    engine: str = ""


def inspect(path: str) -> Info:
    try:
        with av.open(path) as box:
            v = next((s for s in box.streams.video if not s.disposition & av.stream.Disposition.attached_pic), None)
            if v is None:
                raise VideoError("Dosyada görüntü yok.")
            w, h = v.codec_context.width, v.codec_context.height
            sar = v.sample_aspect_ratio or v.codec_context.sample_aspect_ratio or 1
            average = v.average_rate or v.guessed_rate or Fraction(24000, 1001)
            rate = min(_RATES, key=lambda r: abs(r - average))
            if abs(rate - average) / average > 0.015:
                rate = average
            seconds = float((box.duration or 0) / av.time_base)
            start = float((box.start_time or 0) / av.time_base)
            space = int(v.codec_context.colorspace or 2)
            matrix = "bt709" if space == 1 or (space not in (5, 6) and h >= 720) else "bt601"
    except (av.error.FFmpegError, OSError) as exc:
        raise VideoError(f"Video açılamadı: {exc}") from exc
    return Info(w, h, (max(2, round(w * sar)), h), rate, seconds, start, matrix,
                [t for t in media.probe(path) if t.kind == "audio"])


def full_hd(info: Info) -> tuple[int, int] | None:
    """1920x1080'e sığan boyut. Video zaten o kadar büyükse None."""
    w, h = info.display
    k = min(FULL_HD[0] / w, FULL_HD[1] / h)
    return (round(w * k / 2) * 2, round(h * k / 2) * 2) if k > 1.02 else None


def pick_model(info: Info, wanted: str = "") -> str:
    """Seçim yapılmadıysa düşük çözünürlükte temizleyen, 720p'de hızlı model."""
    return wanted or ("clean" if info.height < 600 else "faithful")


def output_path(source: Path, mode: str, big: bool) -> Path:
    name = source.stem + (".1080p" if big else "") + (".tr" if mode != NONE else "")
    return source.with_name(name + (".mp4" if mode == BURN else ".mkv"))


# --- altyazıyı hazırlama ---

def prepare(doc: Document | str, look: Look, folder: str, start: float = 0.0, seconds: float = 0.0,
            fonts: bool = True) -> str:
    """Altyazıyı işin kullanacağı .ass dosyasına çevirir. Hazır .ass dosyasının görünümü korunur.

    fonts: False ise font .ass içine gömülmez, .mkv'ye ayrı parça olarak eklenir.
    """
    path = os.path.join(folder, "altyazi.ass")
    if isinstance(doc, str) and doc.lower().endswith((".ass", ".ssa")):
        ssa = subs.load(doc).original
        ssa.save(path, encoding="utf-8")
    else:
        subs.save(subs.load(doc) if isinstance(doc, str) else doc, path, look=look)
    ssa = pysubs2.SSAFile.load(path, encoding="utf-8")
    if start or seconds:
        ssa.shift(ms=-round(start * 1000))
        ssa.events = [ev for ev in ssa.events if ev.end > 0 and (not seconds or ev.start < seconds * 1000)]
        for ev in ssa.events:
            ev.start = max(0, ev.start)
    if not fonts:
        ssa.fonts_opaque.clear()
    ssa.save(path, encoding="utf-8")
    return path


# --- ffmpeg ---

def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _popen(args: list[str], folder: str, errors, stdin=None) -> subprocess.Popen:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    return subprocess.Popen([_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-nostats", *args], cwd=folder,
                            stdin=stdin or subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, **flags)


def _stop(proc: subprocess.Popen) -> None:
    """Süreci kapatır ve bitmesini bekler. Windows, açık duran dosyaların silinmesine izin vermez."""
    proc.kill()
    proc.wait()


def _remove(path: Path) -> None:
    """Yarım dosyayı siler. Windows, yeni kapanan sürecin dosyasını kısa süre daha kilitli tutabiliyor."""
    for _ in range(20):
        try:
            return path.unlink(missing_ok=True)
        except PermissionError:
            time.sleep(0.1)


def _sound(job: Job, info: Info, source: int) -> list[str]:
    """Bütün sesler alınır, istenen dildeki başa geçer ve varsayılan olur."""
    first = media.pick_audio(info.audio, job.language)
    if not first:
        return []
    tracks = [first] + [t for t in info.audio if t.index != first.index]
    args = [a for t in tracks for a in ("-map", f"{source}:{t.index}")]
    mp4 = job.output.lower().endswith((".mp4", ".m4v", ".mov"))
    for n, t in enumerate(tracks):
        # Ortadan kesilen sesi kopyalamak görüntüyle kayma yapar, kısa denemede yeniden sıkıştırılır
        encode = job.seconds or (mp4 and t.codec not in _MP4_AUDIO)
        args += [f"-c:a:{n}", "aac", f"-b:a:{n}", "192k"] if encode else [f"-c:a:{n}", "copy"]
        args += [f"-disposition:a:{n}", "default" if n == 0 else "0"]
    return args


def _track(job: Job) -> tuple[list[str], list[str]]:
    """Altyazıyı ve kullandığı fontları ayrı parça olarak ekleyen (girdi, çıktı) seçenekleri. Yalnızca .mkv."""
    styles = pysubs2.SSAFile.load(job.subtitle, encoding="utf-8").styles.values()
    fonts = [str(p) for name in dict.fromkeys(s.fontname for s in styles) if (p := font_file(name))]
    out = ["-c:s", "copy", "-metadata:s:s:0", "language=tur", "-metadata:s:s:0", "title=Türkçe",
           "-disposition:s:0", "default"]
    for n, f in enumerate(fonts):
        out += ["-attach", f, f"-metadata:s:t:{n}", "mimetype=application/x-truetype-font"]
    return ["-i", job.subtitle], out


def _encoder(job: Job) -> list[str]:
    out = ["-c:v", "libx264", "-preset", "medium", "-crf", str(QUALITY[job.quality]), "-tune", "animation",
           "-pix_fmt", "yuv420p", *_MP4_TAGS]
    return out + (["-movflags", "+faststart"] if job.output.lower().endswith((".mp4", ".m4v", ".mov")) else [])


def _finish(proc: subprocess.Popen, errors) -> None:
    if proc.wait() != 0:
        errors.seek(0)
        lines = [x for x in errors.read().decode("utf-8", "replace").splitlines() if x.strip()]
        raise VideoError("ffmpeg: " + (lines[-1][-300:] if lines else f"hata kodu {proc.returncode}"))


# --- yalnızca altyazı ekleme ---

def _without_model(job: Job, info: Info, part: str, folder: str, errors, progress, cancelled) -> Result:
    length = job.seconds or max(0.1, info.seconds - job.start)
    cut = ["-ss", f"{job.start:.3f}"] if job.start else []
    cut += ["-t", f"{job.seconds:.3f}"] if job.seconds else []
    if job.mode == TRACK:
        extra_in, extra_out = _track(job)
        args = [*cut, "-i", job.source, *extra_in, "-map", "0:v:0", *_sound(job, info, 0), "-map", "1:0",
                "-map", "0:s?", "-c:v", "copy", *extra_out]
    else:
        args = [*cut, "-i", job.source, "-map", "0:v:0", *_sound(job, info, 0), "-vf",
                f"scale=out_color_matrix=bt709:out_range=tv:in_color_matrix={info.matrix},setsar=1,ass=altyazi.ass"
                if info.display[0] == info.width else
                f"scale={info.display[0] // 2 * 2}:{info.height // 2 * 2}:in_color_matrix={info.matrix}"
                ":out_color_matrix=bt709:out_range=tv,setsar=1,ass=altyazi.ass", "-fps_mode", "vfr", *_encoder(job)]
    proc = _popen([*args, "-progress", "pipe:1", part], folder, errors)
    try:
        for line in proc.stdout:
            if cancelled():
                raise Cancelled()
            key, _, value = line.decode().strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                done = max(0.0, int(value) / 1e6 / length)
                progress(min(99, int(100 * done)), "Altyazı videoya yazılıyor…")
        _finish(proc, errors)
    finally:
        _stop(proc)
    return Result(job.output, info.display, 0)


# --- AI ile büyütme ---

_END = object()


def _ahead(items: Iterable, size: int = 3) -> Iterator:
    """Üreteci ayrı iş parçacığında çalıştırır. Okuma, büyütme ve yazma böylece aynı anda yürür."""
    box: Queue = Queue(size)

    def run() -> None:
        try:
            for item in items:
                box.put(item)
            box.put(_END)
        except BaseException as exc:
            box.put(exc)

    Thread(target=run, daemon=True).start()
    while (item := box.get()) is not _END:
        if isinstance(item, BaseException):
            raise item
        yield item


def _frames(job: Job, info: Info) -> Iterator[tuple[av.VideoFrame, float]]:
    """Kareler ve deneme başlangıcına göre saniyeleri."""
    with av.open(job.source) as box:
        stream = next(s for s in box.streams.video if not s.disposition & av.stream.Disposition.attached_pic)
        stream.thread_type = "AUTO"
        origin = info.start + job.start
        if job.start:
            box.seek(int(origin * av.time_base))
        for packet in box.demux(stream):
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue  # bozuk parça bütün işi durdurmasın
            for frame in frames:
                t = (frame.time if frame.time is not None else 0.0) - origin
                if t < -0.001:
                    continue
                if job.seconds and t >= job.seconds:
                    return
                yield frame, t


def _steady(frames: Iterable[tuple[av.VideoFrame, float]], rate: Fraction) -> Iterator[tuple[av.VideoFrame, int]]:
    """Değişken hızlı videoyu sabit hıza çevirir: (kare, kaç kez yazılacağı). Ses kaymasını önler."""
    first, written, waiting = None, 0, None
    for frame, t in frames:
        first = t if first is None else first
        slot = round((t - first) * float(rate))
        if waiting is not None and slot > written:
            yield waiting, slot - written
            written = slot
        waiting = frame
    if waiting is not None:
        yield waiting, 1


_COLOR = {"bt601": 5, "bt709": 1}  # ffmpeg AVColorSpace


def _pixels(frame: av.VideoFrame, info: Info, kind: upscale.Kind, scale: int) -> tuple[np.ndarray, np.ndarray, bytes]:
    """(karşılaştırma için parlaklık, modelin girdisi, büyütülmüş renk düzlemleri)"""
    w, h = info.width // 2 * 2, info.height // 2 * 2
    yuv = frame.reformat(w, h, "yuv420p")
    luma = yuv.to_ndarray()[:h]
    if kind.rgb:
        rgb = frame.reformat(w, h, "rgb24", src_colorspace=_COLOR[info.matrix]).to_ndarray()
        return luma, np.ascontiguousarray(rgb.transpose(2, 0, 1)[None]), b""
    big = yuv.reformat(w * scale, h * scale, interpolation="BICUBIC").to_ndarray()
    return luma, np.ascontiguousarray(luma[None, None]), big[h * scale:].tobytes()


def _with_model(job: Job, info: Info, target: tuple[int, int], part: str, folder: str, errors, progress,
                cancelled) -> Result:
    kind = upscale.KINDS[job.model]
    scale = upscale.factor(kind, max(target[0] / info.width, target[1] / info.height))
    source = _ahead(_frames(job, info))
    try:
        head = next(source)
    except StopIteration:
        raise VideoError("Videodan kare okunamadı.") from None
    progress(0, "Model hazırlanıyor…")
    _, sample, _ = _pixels(head[0], info, kind, scale)
    model = upscale.Upscaler(kind, scale, sample, job.safe, lambda text: progress(0, text), config.engine_path())

    def with_head() -> Iterator:
        yield head
        yield from source

    def ready() -> Iterator:
        repeats = upscale.Repeats()
        for frame, count in _steady(with_head(), info.rate):
            luma, image, chroma = _pixels(frame, info, kind, scale)
            yield (None, b"", count) if repeats.same(luma) else (image, chroma, count)

    def enlarged() -> Iterator[tuple[tuple, int]]:
        last: tuple = ()
        for image, chroma, count in _ahead(ready()):
            if image is not None:
                last = (memoryview(np.ascontiguousarray(model(image))).cast("B"), chroma)
            yield last, count

    big = (info.width // 2 * 2 * scale, info.height // 2 * 2 * scale)
    chain = []
    if kind.curve:
        shutil.copy(upscale.MODEL_DIR / kind.curve, os.path.join(folder, "renk.cube"))
        chain.append("lut1d=renk.cube")
    matrix = "" if kind.rgb else f":in_color_matrix={info.matrix}:in_range=tv"
    chain += [f"scale={target[0]}:{target[1]}:flags=lanczos{matrix}:out_color_matrix=bt709:out_range=tv",
              "format=yuv420p", "setsar=1"]
    if job.mode == BURN and job.subtitle:
        chain.append("ass=altyazi.ass")
    cut = ["-ss", f"{job.start:.3f}", "-t", f"{job.seconds:.3f}"] if job.seconds else []
    track_in, track_out = _track(job) if job.mode == TRACK else ([], [])
    delay = head[1] if head[1] * info.rate >= 1 else 0.0  # görüntüsü sesten geç başlayan dosyalar
    args = ["-f", "rawvideo", "-pix_fmt", "gbrp" if kind.rgb else "yuv420p", "-s", f"{big[0]}x{big[1]}",
            "-framerate", str(info.rate), "-itsoffset", f"{delay:.4f}", "-i", "pipe:0", *cut, "-i", job.source,
            *track_in, "-map", "0:v:0", *_sound(job, info, 1), *(["-map", "2:0"] if track_in else []),
            "-map_metadata", "1", "-map_chapters", "1", "-vf", ",".join(chain), *_encoder(job), *track_out, part]
    proc = _popen(args, folder, errors, stdin=subprocess.PIPE)
    total = max(1, round((job.seconds or info.seconds - job.start) * info.rate))
    done, began = 0, time.monotonic()
    try:
        for (image, chroma), count in _ahead(enlarged()):
            for _ in range(count):
                proc.stdin.write(image)
                if chroma:
                    proc.stdin.write(chroma)
            if cancelled():
                raise Cancelled()
            done += count
            spent = time.monotonic() - began
            left = spent / done * max(0, total - done)
            progress(min(99, 100 * done // total), f"1080p'ye büyütülüyor: {done / max(spent, 0.01):.1f} kare/sn, "
                                                   f"kalan {duration(left)}")
        proc.stdin.close()
        spent = time.monotonic() - began
        _finish(proc, errors)
    except (BrokenPipeError, OSError):  # ffmpeg durdu, nedeni çıktısında
        _finish(proc, errors)
        raise
    finally:
        _stop(proc)
    return Result(job.output, target, 0, done / max(spent, 0.01), model.engine)


def duration(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m // 60} sa {m % 60} dk" if m >= 60 else f"{m} dk" if m else f"{round(seconds)} sn"


# --- işi yürütme ---

def export(job: Job, progress: Callable[[int, str], None], cancelled: Callable[[], bool]) -> Result:
    """İşi bu süreçte yapar. Yarım kalan dosya bırakmaz."""
    began = time.monotonic()
    job = replace(job, source=os.path.abspath(job.source), output=os.path.abspath(job.output))
    info = inspect(job.source)
    target = full_hd(info) if job.model else None
    out = Path(job.output)
    if job.mode == TRACK and out.suffix.lower() != ".mkv":
        raise VideoError("Kapatılabilir altyazı için çıktı .mkv olmalı.")
    if out.exists() and os.path.samefile(out, job.source):
        raise VideoError("Çıktı, asıl videonun üzerine yazılamaz.")
    if not out.parent.is_dir():
        raise VideoError("ffmpeg için çıktı klasörü bulunamadı.")
    part = out.with_name(f"{out.stem}.yarim{out.suffix}")
    try:
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as errors:
            if job.subtitle:  # ffmpeg bu klasörde çalışır: süzgeçlere uzun ve özel karakterli yol yazılmaz
                job = replace(job, subtitle=shutil.copy(job.subtitle, os.path.join(folder, "altyazi.ass")))
            if target:
                result = _with_model(job, info, target, str(part), folder, errors, progress, cancelled)
            elif job.mode == NONE or not job.subtitle:
                raise VideoError("Yapılacak bir şey yok: altyazı eklenmiyor ve video büyütülmüyor.")
            else:
                result = _without_model(job, info, str(part), folder, errors, progress, cancelled)
        part.replace(out)
    finally:
        _remove(part)
    result.seconds = time.monotonic() - began
    return result


def _child(job: Job, pipe) -> None:
    stopped = False

    def cancelled() -> bool:
        nonlocal stopped
        while pipe.poll():
            pipe.recv()
            stopped = True
        return stopped

    if sys.platform == "darwin":  # uzun iş sürerken Mac uykuya geçmesin
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    try:
        pipe.send(("done", export(job, lambda p, m: pipe.send(("step", (p, m))), cancelled)))
    except Cancelled:
        pipe.send(("stopped", None))
    except Exception as exc:
        pipe.send(("error", str(exc) if isinstance(exc, VideoError) else f"{type(exc).__name__}: {exc}"))


def run(job: Job, progress: Callable[[int, str], None], cancelled: Callable[[], bool]) -> Result:
    """İşi ayrı süreçte yapar. Süreç çökerse (ekran kartı sürücüsü) bir kez de yalnızca işlemciyle dener."""
    context = multiprocessing.get_context("spawn")
    mine, theirs = context.Pipe()
    child = context.Process(target=_child, args=(job, theirs), daemon=True)
    child.start()
    theirs.close()
    asked = 0.0
    try:
        while True:
            try:
                if mine.poll(0.2):
                    what, value = mine.recv()
                    if what == "step":
                        progress(*value)
                    elif what == "done":
                        return value
                    elif what == "stopped":
                        raise Cancelled()
                    else:
                        raise VideoError(value)
            except (EOFError, ConnectionResetError):
                break
            if cancelled():
                if not asked:
                    asked = time.monotonic()
                    mine.send("dur")
                elif time.monotonic() - asked > 8:
                    raise Cancelled()
    finally:
        child.join(3)
        if child.is_alive():
            child.kill()
            child.join()
        for leftover in Path(job.output).parent.glob(f"{Path(job.output).stem}.yarim{Path(job.output).suffix}"):
            _remove(leftover)
    if job.model and not job.safe:
        progress(0, "Ekran kartıyla çalışmadı, işlemciyle deneniyor…")
        return run(replace(job, safe=True), progress, cancelled)
    raise VideoError(f"Video işlemi beklenmedik şekilde durdu (kod {child.exitcode}).")


def make(job: Job, doc: Document | str, look: Look, progress: Callable[[int, str], None],
         cancelled: Callable[[], bool]) -> Result:
    """Altyazıyı hazırlar ve videoyu ayrı süreçte oluşturur. doc: belge veya altyazı dosyasının yolu."""
    with tempfile.TemporaryDirectory() as folder:
        if job.mode != NONE:
            job = replace(job, subtitle=prepare(doc, look, folder, job.start, job.seconds, job.mode != TRACK))
        return run(job, progress, cancelled)


def find_subtitle(source: Path) -> Path | None:
    """Videonun yanındaki Türkçe altyazı: ad.tr.ass, ad.tr.srt…"""
    return next((p for ext in (".ass", ".srt", ".vtt", ".ssa") if (p := source.with_name(f"{source.stem}.tr{ext}")).exists()),
                None)


def make_after(source: Path, subtitle: Path, settings, progress: Callable[[int, str], None],
               cancelled: Callable[[], bool]) -> str:
    """Çevirisi biten bölümün videosunu son seçilen ayarlarla oluşturur, sonucu cümleyle döner."""
    if source.suffix.lower() not in subs.MEDIA_EXTS:
        return ""
    info = inspect(str(source))
    big = settings.video_upscale and full_hd(info) is not None
    if settings.video_mode == NONE and not big:
        return ""
    out = output_path(source, settings.video_mode, big)
    if out.exists():
        return f"Video zaten var: {out.name}."
    model = pick_model(info, settings.video_model) if big else ""
    job = Job(str(source), str(out), "", settings.video_mode, model, settings.video_quality, settings.audio_language)
    result = make(job, str(subtitle), settings.look(), progress, cancelled)
    return f"Video: {out.name} ({duration(result.seconds)})."
