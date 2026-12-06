import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import config
from app.services.transcriber import load_whisper_model


def main() -> int:
    models = sys.argv[1:] or ["small"]
    for name in models:
        print(f"Preparing Whisper model: {name} (downloads only on first run)")
        config.ensure_dirs()
        model = load_whisper_model(name, "cpu", "int8")
        del model
        print(f"Whisper {name} is ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
