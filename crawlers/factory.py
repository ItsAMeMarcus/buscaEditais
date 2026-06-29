from __future__ import annotations

from .abstract_base_crawler import BaseCrawler


class CrawlerFactory:
    _registry: dict[str, type[BaseCrawler]] = {}

    @classmethod
    def register(cls, source: str, crawler_cls: type[BaseCrawler]) -> None:
        cls._registry[source] = crawler_cls

    @classmethod
    def create(cls, source: str, **kwargs) -> BaseCrawler:
        crawler_cls = cls._registry.get(source)
        if not crawler_cls:
            raise ValueError(
                f"Fonte desconhecida: '{source}'. Fontes registradas: {list(cls._registry)}"
            )
        return crawler_cls(**kwargs)
