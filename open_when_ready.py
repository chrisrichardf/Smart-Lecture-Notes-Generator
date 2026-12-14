"""Used by run.bat: opens the browser once the app answers (checks every second for up to 90 s)."""
import sys
import time
import urllib.request
import webbrowser

url = f"http://127.0.0.1:{sys.argv[1] if len(sys.argv) > 1 else 8000}"
for _ in range(90):
    try:
        urllib.request.urlopen(url + "/api/health", timeout=1)
    except Exception:  # noqa: BLE001 - not up yet
        time.sleep(1)
        continue
    webbrowser.open(url.replace("127.0.0.1", "edumind.localhost"))
    break
