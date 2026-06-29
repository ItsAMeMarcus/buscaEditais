from __future__ import annotations

from dataclasses import dataclass

from .chamada import Chamada


@dataclass
class ChamadaFinep(Chamada):
    tipo_oportunidade: str | None = None
    regiao: str | None = None
    publico_alvo: list[str] | None = None
    tema_principal: str | None = None
    tema: str | None = None
    contrapartida: str | None = None
    prazo_proposto: str | None = None
    id_chamada: int | None = None
