import sys


def check() -> int:
    """Paketlenmiş sürümde ses tanıma ve video parçalarının eksiksiz geldiğini doğrular."""
    import av  # noqa: F401
    import keyring  # noqa: F401
    import numpy as np
    from faster_whisper import WhisperModel  # noqa: F401
    from faster_whisper.vad import get_speech_timestamps
    from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401

    get_speech_timestamps(np.zeros(16000, dtype=np.float32))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--check"]:
        sys.exit(check())
    if args[:1] == ["--forum"]:  # eski başlatma dosyalarıyla uyum
        args[0] = "forum"
    if args and args[0] in ("forum", "cevir", "-h", "--help"):
        from altyazi.cli import main as cli

        sys.exit(cli(args))
    from altyazi.gui import main

    main(args)
