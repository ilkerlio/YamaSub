import multiprocessing
import subprocess
import sys


def check() -> int:
    """Paketlenmiş sürümde ses tanıma ve video parçalarının eksiksiz geldiğini doğrular."""
    import av  # noqa: F401
    import imageio_ffmpeg
    import keyring  # noqa: F401
    import numpy as np
    from faster_whisper import WhisperModel  # noqa: F401
    from faster_whisper.vad import get_speech_timestamps
    from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401

    from altyazi import style, upscale

    get_speech_timestamps(np.zeros(16000, dtype=np.float32))
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-version"], check=True, capture_output=True)
    for kind in upscale.KINDS.values():
        scale = min(kind.files)
        sample = np.zeros((1, 3 if kind.rgb else 1, 32, 32), dtype=np.uint8)
        assert upscale.Upscaler(kind, scale, sample, safe=True)(sample).shape[2] == 32 * scale
    assert all(p.is_file() for p in style.BUNDLED.values())
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()  # paketlenmiş sürümde video işi ayrı süreçte çalışabilsin
    args = sys.argv[1:]
    if args[:1] == ["--check"]:
        sys.exit(check())
    if args[:1] == ["--forum"]:  # eski başlatma dosyalarıyla uyum
        args[0] = "forum"
    if args and args[0] in ("forum", "cevir", "video", "-h", "--help"):
        from altyazi.cli import main as cli

        sys.exit(cli(args))
    from altyazi.gui import main

    main(args)
