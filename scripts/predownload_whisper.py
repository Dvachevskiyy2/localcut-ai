import sys

from faster_whisper import WhisperModel


def main() -> int:
    models = sys.argv[1:] or ["small"]
    for name in models:
        print(f"Preparing Whisper model: {name} (downloads only on first run)")
        model = WhisperModel(name, device="cpu", compute_type="int8")
        del model
        print(f"Whisper {name} is ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
