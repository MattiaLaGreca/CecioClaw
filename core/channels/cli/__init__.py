"""CecioClaw detached interactive CLI client connecting to the headless daemon."""

import asyncio
import json
import sys
from typing import Any, Dict, List, Optional

from core.common import Paths
from core.common.actions import format_cli_actions_hint


async def run_cli_client(host: str = "127.0.0.1", port: Optional[int] = None) -> int:
    """Connect to CecioClaw headless daemon via local IPC and run interactive prompt."""
    print("\033[9;1t", end="", flush=True)
    if port is None:
        port_file = Paths.daemon_port
        if port_file.exists():
            try:
                port = int(port_file.read_text(encoding="utf-8").strip())
            except Exception:
                port = 8765
        else:
            port = 8765

    try:
        reader, writer = await asyncio.open_connection(host, port)
    except (ConnectionRefusedError, OSError):
        print(f"❌ Impossibile connettersi al demone CecioClaw su {host}:{port}.")
        print("Assicurati che il demone sia avviato in background con: python -m core.main")
        return 1

    print("\n" + "=" * 30)
    print("  CecioClaw CLI Client")
    print(f"  Connesso a {host}:{port}")
    print("  (/disconnetti per uscire dalla CLI, /chiudi per spegnere il demone)")
    print("=" * 30 + "\n")

    loop = asyncio.get_running_loop()
    pending_actions: List[Dict[str, Any]] = []

    try:
        while True:
            try:
                user_input = await loop.run_in_executor(None, input, "\n> ")
            except (EOFError, KeyboardInterrupt):
                print("\n👋 Disconnessione...")
                break

            cmd = user_input.strip()
            if not cmd:
                continue

            if cmd.isdigit() and pending_actions:
                idx = int(cmd)
                if 1 <= idx <= len(pending_actions):
                    cmd = str(pending_actions[idx - 1].get("command", cmd))

            if cmd.lower() == "/disconnetti":
                writer.write(b'{"action": "disconnect"}\n')
                await writer.drain()
                print("👋 Client disconnesso. Il demone CecioClaw rimane attivo.")
                break

            payload = {"action": "input", "text": cmd}
            writer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            await writer.drain()

            # Wait for response stream until {"type": "done"}
            while True:
                line = await reader.readline()
                if not line:
                    print("⚠️ Connessione con il demone interrotta.")
                    return 0
                try:
                    resp = json.loads(line.decode("utf-8").strip())
                except Exception:
                    continue

                resp_type = resp.get("type")
                if resp_type == "reply":
                    content = resp.get("content", "")
                    print(content, end="", flush=True)
                    if resp.get("actions"):
                        pending_actions = list(resp["actions"])
                        hint = format_cli_actions_hint(pending_actions)
                        if hint:
                            print(hint, flush=True)
                elif resp_type == "done":
                    print()
                    if cmd.lower() == "/chiudi":
                        return 0
                    break
                elif resp_type == "error":
                    print(f"\n❌ Errore: {resp.get('message')}")
                    break
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
    return 0


def main():
    port = None
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    sys.exit(asyncio.run(run_cli_client(port=port)))


if __name__ == "__main__":
    main()
