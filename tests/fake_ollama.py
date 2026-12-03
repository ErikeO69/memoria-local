"""Servidor falso con la API de Ollama (streaming NDJSON) para probar sin modelos reales."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = [{"name": "qwen3.5:4b", "size": int(3.3e9)}, {"name": "huihui_ai/deepseek-r1-abliterated:8b", "size": int(5e9)},
          {"name": "qwen2.5-coder:7b", "size": int(4.7e9)}]


class Truncated(str):
    """Respuesta que termina por límite de tokens (done_reason=length)."""


class FakeOllama:
    def __init__(self, responder=None, chunk_delay=0.0):
        self.responder, self.chunk_delay = responder or (lambda payload: "{}"), chunk_delay
        self.calls, self.loaded, self.unloads, self.max_loaded = [], [], [], 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/tags":
                    self._json({"models": MODELS})
                elif self.path == "/api/ps":
                    self._json({"models": [m for m in MODELS if m["name"] in outer.loaded]})
                else:
                    self._json({}, 404)

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate":
                    if payload.get("keep_alive") == 0 and payload["model"] in outer.loaded:
                        outer.loaded.remove(payload["model"])
                        outer.unloads.append(payload["model"])
                    return self._json({"done": True})
                outer.calls.append(payload)
                if payload["model"] not in outer.loaded:
                    outer.loaded.append(payload["model"])
                outer.max_loaded = max(outer.max_loaded, len(outer.loaded))
                resp = outer.responder(payload)
                if isinstance(resp, tuple):
                    return self._json({"error": resp[1]}, resp[0])
                text = str(resp)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for i in range(0, len(text), 20):
                        self.wfile.write((json.dumps({"message": {"content": text[i:i + 20]}, "done": False}) + "\n").encode())
                        self.wfile.flush()
                        if outer.chunk_delay:
                            time.sleep(outer.chunk_delay)
                    last = {"message": {"content": ""}, "done": True, "done_reason": "length" if isinstance(resp, Truncated) else "stop",
                            "eval_count": 50, "eval_duration": int(5e9), "prompt_eval_count": 100}
                    self.wfile.write((json.dumps(last) + "\n").encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
