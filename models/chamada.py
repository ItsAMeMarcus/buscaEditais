from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Chamada:
    titulo: str
    status: str
    data_publicacao: str | None = None
    link_pdf: str | None = None
