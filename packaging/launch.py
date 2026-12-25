"""Entry point of the packaged app. No arguments opens the window; `scan` and `run` work as in `python -m flploop`."""
import sys
import traceback

from flploop.__main__ import main

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # a windowed exe has no console: leave the reason somewhere findable
        from flploop.render.fl import app_data

        (app_data() / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
