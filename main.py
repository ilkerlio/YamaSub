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
    from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401

    from yamasub import romaji, style, upscale, vocals, voices
    from yamasub.gui import ICONS

    second = np.random.default_rng(0).normal(0, 0.01, 16000).astype(np.float32)
    assert vocals.isolate(second).shape == second.shape and voices.voice(second).shape == (192,)
    assert voices.listen(second).regions() == [] and romaji.romanize("これは見本") == "Kore wa mihon"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-version"], check=True, capture_output=True)
    for kind in upscale.KINDS.values():
        scale = min(kind.files)
        sample = np.zeros((1, 3 if kind.rgb else 1, 32, 32), dtype=np.uint8)
        assert upscale.Upscaler(kind, scale, sample, safe=True)(sample).shape[2] == 32 * scale
    assert all(p.is_file() for p in (*style.BUNDLED.values(), ICONS / "yamasub.png", ICONS / "yamasub.ico"))
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()  # paketlenmiş sürümde video işi ayrı süreçte çalışabilsin
    args = sys.argv[1:]
    if args[:1] == ["--check"]:
        sys.exit(check())
    if args[:1] == ["--forum"]:  # eski başlatma dosyalarıyla uyum
        args[0] = "forum"
    if args and args[0] in ("forum", "cevir", "video", "-h", "--help"):
        from yamasub.cli import main as cli

        sys.exit(cli(args))
    from yamasub.gui import main

    main(args)
