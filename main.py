"""Run GolfLeagueIQ locally:  python main.py   then open http://127.0.0.1:8000
Let phones on the same Wi-Fi enter scores:  python main.py --phones
API documentation: http://127.0.0.1:8000/docs
"""

import os
import socket
import sys

import uvicorn


def wifi_address() -> str:
    """This computer's address on the local network (no data is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


if __name__ == "__main__":
    host, port = os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8000"))
    if "--phones" in sys.argv:
        host = "0.0.0.0"
        os.environ.setdefault("PUBLIC_URL", f"http://{wifi_address()}:{port}")  # read when the app is loaded below
        print(f"On this computer:  http://127.0.0.1:{port}\nPhones on this Wi-Fi: scan the QR codes on League Day "
              f"({os.environ['PUBLIC_URL']})")
    uvicorn.run("golfleagueiq.app:app", host=host, port=port, reload=os.getenv("RELOAD", "false") == "true")
