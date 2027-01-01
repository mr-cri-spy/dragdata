"""What PyInstaller makes DataGram.exe from. A double click shows its own window, which stays until its words are read."""
import sys

from dragdata.datagram.on_desktop import main

if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        code = 0
    except Exception as exc:  # noqa: BLE001 - whatever it is, somebody has to be able to read it
        print(f"DataGram could not go on: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    if code and len(sys.argv) == 1 and sys.stdin and sys.stdin.isatty():
        input("Press Enter to close this window")
    sys.exit(code)
