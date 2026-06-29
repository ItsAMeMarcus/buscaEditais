from __future__ import annotations

from abc import ABC, abstractmethod

from models.chamada import Chamada


class BaseCrawler(ABC):
    @abstractmethod
    def run(self) -> list[Chamada]:
        ...
