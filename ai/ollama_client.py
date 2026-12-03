"""Cliente de Ollama (solo biblioteca estándar): local, con streaming para poder detener a mitad de respuesta."""
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class AIUnavailable(Exception):
    """Ollama no responde, el modelo no existe o la URL no es local."""


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def extract_json(text: str):
    """Primer objeto JSON de la respuesta (tolera <think>, ``` y texto alrededor)."""
    t = re.sub(r"^```(?:json)?|```$", "", strip_thinking(text).strip(), flags=re.M).strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("La respuesta no contiene JSON.")
    return json.loads(t[start:end + 1])


@dataclass
class ChatResult:
    text: str = ""
    stopped: bool = False        # el usuario detuvo la respuesta a mitad
    truncated: bool = False      # se agotó num_predict antes de terminar
    eval_count: int = 0
    eval_ns: int = 0
    prompt_tokens: int = 0

    @property
    def tokens_per_s(self) -> float:
        return self.eval_count / (self.eval_ns / 1e9) if self.eval_ns else 0.0


class OllamaClient:
    def __init__(self, base_url="http://localhost:11434", read_timeout=300, think_off=False, allow_remote=False):
        if (urlparse(base_url).hostname or "") not in LOCAL_HOSTS and not allow_remote:
            raise AIUnavailable("Solo se permite Ollama en este equipo (localhost). Tus datos no salen de tu PC.")
        self.base_url, self.read_timeout, self.think_off = base_url.rstrip("/"), read_timeout, think_off

    def _open(self, path, payload=None, timeout=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(req, timeout=timeout or self.read_timeout)
        except urllib.error.HTTPError as e:
            raise AIUnavailable(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise AIUnavailable(f"No pude conectar con Ollama en {self.base_url}: {e}") from e

    def _json(self, path, payload=None, timeout=15):
        with self._open(path, payload, timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def list_models(self) -> list:
        return [{"name": m["name"], "size": m.get("size", 0)} for m in self._json("/api/tags").get("models", [])]

    def running(self) -> list:
        return [{"name": m["name"], "size": m.get("size", 0)} for m in self._json("/api/ps").get("models", [])]

    def unload(self, model: str) -> None:
        self._json("/api/generate", {"model": model, "keep_alive": 0, "stream": False})

    def chat(self, model, messages, *, json_mode=True, num_ctx=4096, num_predict=600, num_thread=None,
             keep_alive="2m", temperature=0.0, should_stop=None) -> ChatResult:
        opts = {"temperature": temperature, "num_ctx": num_ctx, "num_predict": num_predict}
        if num_thread:
            opts["num_thread"] = num_thread
        payload = {"model": model, "messages": messages, "stream": True, "keep_alive": keep_alive, "options": opts}
        if json_mode:
            payload["format"] = "json"
        if self.think_off:
            payload["think"] = False
        try:
            resp = self._open("/api/chat", payload)
        except AIUnavailable as e:
            if "think" not in payload or "think" not in str(e).lower():
                raise
            payload.pop("think")                       # el modelo no tiene modo de razonamiento
            resp = self._open("/api/chat", payload)
        res, parts = ChatResult(), []
        try:
            for raw in resp:
                if should_stop and should_stop():
                    res.stopped = True
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if obj.get("error"):
                    raise AIUnavailable(str(obj["error"])[:300])
                parts.append((obj.get("message") or {}).get("content", ""))
                if obj.get("done"):
                    res.truncated = obj.get("done_reason") == "length"
                    res.eval_count, res.eval_ns = obj.get("eval_count", 0), obj.get("eval_duration", 0)
                    res.prompt_tokens = obj.get("prompt_eval_count", 0)
        except (TimeoutError, ConnectionError, OSError) as e:
            if not isinstance(e, AIUnavailable):
                raise AIUnavailable(f"Se cortó la respuesta del modelo: {e}") from e
            raise
        finally:
            resp.close()
        res.text = strip_thinking("".join(parts))
        return res
