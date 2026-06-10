"""Line-oriented JSON sidecar for the RoleRunner desktop shell.

Protocol:
  stdin  line: {"id":"1","command":"status","payload":{}}
  stdout line: {"id":"1","ok":true,"data":{...}}

Normal Python prints are redirected to stderr so stdout stays protocol-clean.
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any


def _write(out, message: dict[str, Any]) -> None:
    out.write(json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n")
    out.flush()


def main() -> None:
    protocol_out = sys.stdout
    sys.stdout = sys.stderr

    from client.desktop_core import handle_command

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        request_id = ""
        try:
            request = json.loads(raw)
            request_id = str(request.get("id") or "")
            command = str(request.get("command") or "")
            payload = request.get("payload") or {}
            if not isinstance(payload, dict):
                raise ValueError("payload must be an object")
            data = handle_command(command, payload)
            _write(protocol_out, {"id": request_id, "ok": True, "data": data})
        except Exception as exc:
            print(traceback.format_exc(), file=sys.stderr)
            _write(
                protocol_out,
                {
                    "id": request_id,
                    "ok": False,
                    "error": str(exc)[:800],
                },
            )


if __name__ == "__main__":
    main()
