"""End-to-end PDF test against a real local model.

The earlier version of this test failed because its instruction was too
convoluted: a 1.7B local model never called the ``read_file`` tool and typed
``read_file /app/spec.pdf`` into bash instead (exit 127), then flailed through
``cat``/``strings``/``pdftotext``.  A plain instruction ("Read /app/spec.pdf ...
Write that section number ...") makes it call the tool directly.

The PDF is generated inline so the test needs no corpus files.  It proves the
whole chain: real model -> ``read_file`` tool -> ``core.extract`` text layer ->
answer written with ``write_file``.

    OLLAMA_BASE_URL=http://172.19.0.2:11434/v1 OLLAMA_MODEL=lfm3:1.7b \\
        python tests/e2e_pdf_read.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")
MODEL = os.environ.get("OLLAMA_MODEL", "lfm3:1.7b")
TIMEOUT = float(os.environ.get("E2E_MODEL_TIMEOUT", "240"))
SECTION = "26 05 33"
SPEC_LINE = f"{SECTION} Raceways and Boxes"


def make_spec_pdf() -> bytes:
    """Return a minimal valid PDF whose text layer contains ``SPEC_LINE``."""
    text = (
        f"BT /F1 12 Tf 72 720 Td (Project P-4210 - Specifications) Tj 0 -14 Td ({SPEC_LINE}) Tj ET"
    )
    body = (
        "%PDF-1.4\n"
        "1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        "2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        "3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
        f"4 0 obj << /Length {len(text)} >> stream\n{text}\nendstream endobj\n"
        "5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        "trailer << /Root 1 0 R >>\n%%EOF\n"
    )
    return body.encode("latin-1")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def require_model() -> None:
    """Fail early with a clear message when the daemon or model is missing."""
    try:
        with urllib.request.urlopen(f"{BASE_URL}/models", timeout=5) as response:
            payload = json.loads(response.read() or b"{}")
    except OSError as exc:
        raise SystemExit(f"cannot reach an Ollama daemon at {BASE_URL}: {exc}") from exc
    names = {item.get("id") for item in payload.get("data") or []}
    if MODEL not in names:
        raise SystemExit(f"model {MODEL!r} is not available at {BASE_URL}; have: {sorted(names)}")


async def play_evaluator(
    ws_url: str, pdf: bytes
) -> tuple[str, dict[str, int], dict[str, str], bool]:
    """Serve the task; return final message, usage, files, and whether the tool was used."""
    import websockets

    deadline = time.time() + 20
    connection = None
    while time.time() < deadline:
        try:
            connection = await websockets.connect(ws_url, open_timeout=1)
            break
        except OSError:
            await asyncio.sleep(0.1)
    if connection is None:
        raise AssertionError("serve.py did not start listening")

    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    files: dict[str, str] = {}
    final = ""
    used_tool = False
    async with connection:
        await connection.send(
            json.dumps(
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "e2e-pdf",
                    "instruction": (
                        "Read /app/spec.pdf. It is a specification whose text contains "
                        "a section number in the form NN NN NN on the line ending with "
                        "the words Raceways and Boxes. Write that section number into "
                        "/app/section.txt and then reply done."
                    ),
                    "workdir": "/app",
                    "limits": {
                        "agent_timeout_sec": 1200,
                        "exec_timeout_sec": 120,
                        "max_output_bytes": 100000,
                        "max_write_bytes": 10000000,
                    },
                    "mcp_servers": [],
                }
            )
        )
        while True:
            message = json.loads(await asyncio.wait_for(connection.recv(), TIMEOUT))
            kind = message.get("type")
            if kind == "done":
                final = message.get("final_message", "")
                break
            if kind == "error":
                raise AssertionError(f"harness error: {message}")
            if kind == "usage":
                usage["calls"] += 1
                usage["input_tokens"] += message.get("input_tokens", 0)
                usage["output_tokens"] += message.get("output_tokens", 0)
                continue
            if kind in ("log", "result"):
                continue
            request_id = message.get("id")
            if kind == "write_file":
                path = message.get("path", "")
                data = base64.b64decode(message.get("content_b64") or b"")
                files[path] = data.decode("utf-8", "replace")
                reply = {"type": "result", "id": request_id, "ok": True, "size": len(data)}
            elif kind == "read_file":
                path = message.get("path", "")
                if path == "/app/spec.pdf":
                    data = pdf
                    used_tool = True
                else:
                    data = files.get(path, "").encode()
                reply = {
                    "type": "result",
                    "id": request_id,
                    "ok": path == "/app/spec.pdf" or path in files,
                    "content_b64": base64.b64encode(data).decode(),
                    "size": len(data),
                    "truncated": False,
                }
            elif kind == "exec":
                command = str(message.get("command", ""))
                sandbox = Path(tempfile.gettempdir()) / "harness_e2e_pdf_app"
                real = command.replace("/app", str(sandbox))
                completed = await asyncio.create_subprocess_shell(
                    real,
                    cwd=str(sandbox),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                out, _ = await asyncio.wait_for(
                    completed.communicate(), timeout=message.get("timeout_sec", 60)
                )
                reply = {
                    "type": "result",
                    "id": request_id,
                    "exit_code": completed.returncode,
                    "output": (out or b"").decode("utf-8", "replace"),
                    "truncated": False,
                    "timed_out": False,
                }
            else:
                reply = {"type": "result", "id": request_id, "ok": False, "error": "unsupported"}
            await connection.send(json.dumps(reply))
    return final, usage, files, used_tool


def main() -> int:
    require_model()
    pdf = make_spec_pdf()
    sandbox = Path(tempfile.gettempdir()) / "harness_e2e_pdf_app"
    sandbox.mkdir(parents=True, exist_ok=True)
    for stale in sandbox.glob("section.txt"):
        stale.unlink(missing_ok=True)
    (sandbox / "spec.pdf").write_bytes(pdf)
    port = free_port()
    env = dict(os.environ)
    env.update(
        {
            "PORT": str(port),
            "MODEL_BASE_URL": BASE_URL,
            "MODEL_API_KEY": "ollama",
            "MODEL_NAME": MODEL,
            "MODEL_API": f"openai-compatible/{MODEL}",
            "TRACE_METRICS_PATH": str(Path(tempfile.gettempdir()) / "harness_pdf_trace.json"),
            "LOG_LEVEL": "info",
        }
    )
    # File redirect, never an unread PIPE (64 KB pipe buffer deadlock).
    serve_log = Path(tempfile.gettempdir()) / "harness_e2e_pdf_serve.log"
    log = serve_log.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "serve.py")],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    failed = True
    try:
        final, usage, files, used_tool = asyncio.run(play_evaluator(f"ws://127.0.0.1:{port}", pdf))
        trace_path = Path(env["TRACE_METRICS_PATH"])
        trace = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.exists() else {}
        trace_path.unlink(missing_ok=True)
        body = files.get("/app/section.txt", "").strip()
        on_disk = sandbox / "section.txt"
        if not body and on_disk.exists():
            body = on_disk.read_text(encoding="utf-8", errors="replace").strip()
        print(f"model        : {MODEL} via {BASE_URL}")
        print(f"pdf          : {len(pdf)} bytes, text layer contains {SPEC_LINE!r}")
        print(f"read_file    : tool used={used_tool}")
        print(f"done         : {final!r}")
        print(f"section.txt  : {body!r}")
        print(f"trace        : {json.dumps(trace, sort_keys=True)}")
        if SECTION not in body:
            print(
                f"FAIL: /app/section.txt is {body!r}, expected section {SECTION!r}",
                file=sys.stderr,
            )
            return 1
        if usage["calls"] == 0:
            print("FAIL: no model calls were reported", file=sys.stderr)
            return 1
        print("e2e-pdf: OK -- real model read the PDF text layer and wrote the section")
        failed = False
        return 0
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        if failed and serve_log.exists():
            print("serve output:", serve_log.read_text(encoding="utf-8")[-3000:], flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
