"""Scraper de Chamadas Públicas da FINEP.

Pipeline híbrido:
  1. Tenta REST API (OAuth2) — timeout 5s, aborta em 401/403.
  2. Fallback: StealthyFetcher (Scrapling) → renderiza SPA → httpx nos detalhes.

Uso:
  python finep_scraper.py              # stdout = JSON, stderr = logs
  python finep_scraper.py 2>/dev/null   # apenas JSON para orquestrador (n8n)
"""

from __future__ import annotations

import json
import logging

from crawlers.factory import CrawlerFactory
from crawlers.finep_crawler import FinepScraper
from models.finep import ChamadaFinep

logging.basicConfig(
    level=logging.DEBUG,
    format="[%(levelname)s] %(message)s",
)

CrawlerFactory.register("finep", FinepScraper)


def main() -> None:
    scraper = CrawlerFactory.create("finep")
    resultados = scraper.run()
    print(
        json.dumps(
            [r.__dict__ for r in resultados],
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
