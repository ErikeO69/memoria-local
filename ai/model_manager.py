"""Gestor de modelos: un solo modelo cargado, roles fijos y el modelo de programación excluido."""
import time

from ai.ollama_client import AIUnavailable
from ai.resources import ResourceLow

ALLOWED_ROLES = ("rapido", "razonamiento")


class ModelNotAllowed(Exception):
    pass


class ModelManager:
    def __init__(self, client, models: dict, guard):
        self.client, self.models, self.guard = client, models, guard

    def model_for(self, role: str) -> str:
        if role not in ALLOWED_ROLES:
            raise ModelNotAllowed(f"Rol de IA no permitido: {role}")
        name = self.models.get(role, "")
        if not name or "coder" in name.lower():
            raise ModelNotAllowed(f"El modelo «{name}» no puede usarse en el flujo autobiográfico.")
        return name

    def activate(self, role: str, wait_s: float = 30.0) -> str:
        name = self.model_for(role)
        installed = {m["name"]: m for m in self.client.list_models()}
        if name not in installed:
            raise AIUnavailable(f"El modelo {name} no está instalado en Ollama.")
        for r in self.client.running():
            if r["name"] != name:
                self.client.unload(r["name"])
        deadline = time.time() + wait_s
        while any(r["name"] != name for r in self.client.running()):
            if time.time() > deadline:
                raise AIUnavailable("No se pudo descargar el modelo anterior de la memoria.")
            time.sleep(0.5)
        ok, reason = self.guard.can_start(installed[name]["size"] / 2**30)
        if not ok:
            raise ResourceLow(reason)
        return name

    def release(self) -> None:
        try:
            for r in self.client.running():
                self.client.unload(r["name"])
        except AIUnavailable:
            pass
