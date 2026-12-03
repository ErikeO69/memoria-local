"""Estructuras de datos del extractor y del importador."""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ParsedMessage:
    speaker: str                       # user | assistant | contact
    text: str
    sent_at: Optional[str] = None      # UTC ISO-8601 o None
    sent_at_raw: Optional[str] = None
    author_label: Optional[str] = None
    kind: str = "text"
    modality: str = "indeterminado"
    ext_id: Optional[str] = None
    dedupe_key: Optional[str] = None
    on_active_branch: int = 1


@dataclass
class ParsedConversation:
    platform: str                      # chatgpt | claude | whatsapp | email | nota
    ext_id: Optional[str]
    title: Optional[str]
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    messages: list = field(default_factory=list)
    omitted: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


@dataclass
class ImportReport:
    name: str
    status: str                        # importado | duplicado | error | omitido | contenedor
    origin: Optional[str] = None
    fmt: Optional[str] = None
    sha: Optional[str] = None
    conversations: int = 0
    messages: int = 0
    duplicates: int = 0                # mensajes ya existentes (duplicados técnicos)
    off_branch: int = 0                # mensajes de ramas alternativas (ChatGPT)
    omitted: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    detail: str = ""
