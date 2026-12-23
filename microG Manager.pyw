# SPDX-License-Identifier: Apache-2.0
"""Double-click to open the Windows manager without a console."""
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools/limited"))
    try:
        from manager import main
        main(check_ui=sys.argv[1:] == ["--check-ui"])
    except Exception as exc:
        if os.name == "nt" and sys.argv[1:] != ["--check-ui"]:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "microG Manager could not start", 0x10)
        raise SystemExit(1) from exc
