"""Scraper de Chamadas Públicas da FINEP.

Pipeline híbrido:
  1. Tenta REST API (OAuth2) — timeout 5s, aborta em 401/403.
  2. Fallback: StealthyFetcher (Scrapling) → renderiza SPA → httpx nos detalhes.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx

from crawlers.abstract_base_crawler import BaseCrawler
from models.finep import ChamadaFinep

logger = logging.getLogger("finep_scraper")

BASE_URL = "https://www.finep.gov.br"
OPORTUNIDADES_URL = urljoin(BASE_URL, "/oportunidades")

TOKEN_URL = urljoin(BASE_URL, "/o/oauth2/token")
API_URL = urljoin(BASE_URL, "/o/c/chamadapublicas")
API_SORT = "dataDePublicacao:desc"
OAUTH_CLIENT_ID = "idClientPRD"
OAUTH_CLIENT_SECRET = "secretClientPRD"

API_RAW_FILENAME = "api_response_raw.json"

DETAIL_DELAY = 2
API_TIMEOUT = 5
STEALTH_TIMEOUT = 30


def _limpar_texto(texto: str | None) -> str | None:
    if not texto:
        return None
    return re.sub(r"\s+", " ", texto.replace("\n", " ").replace("\t", " ")).strip()


def _inferir_status(
    situacao_api: str | None = None,
    data_encerramento: str | None = None,
    data_publicacao: str | None = None,
) -> str:
    if situacao_api and situacao_api.lower() in ("aberta", "encerrada"):
        return "Aberto" if situacao_api.lower() == "aberta" else "Encerrado"

    hoje = datetime.now(timezone.utc).date()

    if data_publicacao:
        try:
            dt_publicacao = datetime.fromisoformat(data_publicacao).date()
            if dt_publicacao > hoje:
                return "Em breve"
        except (ValueError, TypeError):
            pass

    if data_encerramento:
        try:
            dt_encerramento = datetime.fromisoformat(data_encerramento).date()
            if dt_encerramento < hoje:
                return "Encerrado"
        except (ValueError, TypeError):
            pass

    return "Aberto"


def _extrair_data_iso(texto: str | None) -> str | None:
    if not texto:
        return None
    match = re.search(r"(\d{2})/(\d{2})/(\d{2,4})", texto)
    if match:
        dia, mes, ano = match.groups()
        if len(ano) == 2:
            ano = f"20{ano}"
        return f"{ano}-{mes}-{dia}"
    return None


def _buscar_pdf_no_html(html_text: str, base: str) -> str | None:
    padroes = [
        r'<a[^>]*href="([^"]+\.pdf)"[^>]*>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?edital.*?</a>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?download.*?</a>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?documento.*?</a>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?anexo.*?</a>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?arquivo.*?</a>',
        r'<a[^>]*href="([^"]+)"[^>]*>.*?chamada.*?</a>',
    ]
    for padrao in padroes:
        for match in re.finditer(padrao, html_text, re.IGNORECASE | re.DOTALL):
            url = match.group(1)
            if url.endswith(".pdf") or "edital" in url.lower():
                return urljoin(base, url)
    return None


class FinepScraper(BaseCrawler):
    def run(self) -> list[ChamadaFinep]:
        try:
            return self._fetch_via_api()
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            logger.warning("API falhou por timeout/conexão: %s", exc)
        except PermissionError as exc:
            logger.warning("API falhou por permissão: %s", exc)
        except httpx.HTTPStatusError as exc:
            logger.warning("API falhou com HTTP %s", exc.response.status_code)
        except Exception as exc:
            logger.warning("API falhou com erro inesperado: %s", exc)

        logger.info("Tentando fallback StealthyFetcher...")
        try:
            return self._fetch_via_stealth()
        except Exception as exc:
            logger.error("StealthyFetcher também falhou: %s", exc)
            return []

    def _fetch_via_api(self) -> list[ChamadaFinep]:
        logger.info("Tentando rota API direta...")

        with httpx.Client(timeout=httpx.Timeout(API_TIMEOUT)) as client:
            logger.debug("Solicitando token OAuth2...")
            auth_header = httpx.BasicAuth(OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET)
            token_resp = client.post(
                TOKEN_URL,
                auth=auth_header,
                data={"grant_type": "client_credentials"},
            )

            if token_resp.status_code in (401, 403):
                logger.warning(
                    "Token OAuth2 retornou %s — abortando rota API",
                    token_resp.status_code,
                )
                raise PermissionError(
                    f"OAuth2 falhou com status {token_resp.status_code}"
                )

            token_resp.raise_for_status()
            access_token = token_resp.json()["access_token"]
            logger.debug("Token OAuth2 obtido com sucesso.")

            headers = {"Authorization": f"Bearer {access_token}"}
            chamadas_resp = client.get(
                API_URL,
                params={"sort": API_SORT, "pageSize": 100},
                headers=headers,
            )

            if chamadas_resp.status_code in (401, 403):
                logger.warning(
                    "API de chamadas retornou %s — abortando rota API",
                    chamadas_resp.status_code,
                )
                raise PermissionError(
                    f"API chamadas falhou com status {chamadas_resp.status_code}"
                )

            chamadas_resp.raise_for_status()
            data = chamadas_resp.json()

        with open(API_RAW_FILENAME, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("Resposta bruta da API salva em %s", API_RAW_FILENAME)

        resultados: list[ChamadaFinep] = []
        for item in data.get("items", []):
            try:
                titulo = _limpar_texto(item.get("titulo"))
                if not titulo:
                    continue

                sit = item.get("situacao") or {}
                situacao_nome = sit.get("name") if isinstance(sit, dict) else None

                data_pub = item.get("dataDePublicacao")
                data_enc = item.get("dataDeEncerramento") or item.get("vigenciaFim")

                status = _inferir_status(
                    situacao_api=situacao_nome,
                    data_encerramento=data_enc,
                    data_publicacao=data_pub,
                )

                data_pub_iso = None
                if data_pub:
                    try:
                        dt = datetime.fromisoformat(
                            data_pub.replace("Z", "+00:00")
                        )
                        data_pub_iso = dt.strftime("%Y-%m-%d")
                    except (ValueError, TypeError):
                        data_pub_iso = data_pub

                tipo_opor = item.get("tipoDeOportunidade") or {}
                tipo_oportunidade = (
                    tipo_opor.get("name") if isinstance(tipo_opor, dict) else None
                )

                regiao_obj = item.get("regiao") or {}
                regiao = (
                    regiao_obj.get("name") if isinstance(regiao_obj, dict) else None
                )

                publico_alvo_raw = item.get("publicoAlvo") or []
                publico_alvo = [
                    p["name"]
                    for p in publico_alvo_raw
                    if isinstance(p, dict) and p.get("name")
                ] or None

                tema_principal_obj = item.get("temaPrincipal") or {}
                tema_principal = (
                    tema_principal_obj.get("name")
                    if isinstance(tema_principal_obj, dict)
                    else None
                )

                tema = item.get("tema") or None

                contrapartida_obj = item.get("contrapartida") or {}
                contrapartida = (
                    contrapartida_obj.get("name")
                    if isinstance(contrapartida_obj, dict)
                    else None
                )

                prazo_proposto_raw = item.get("prazoProposto")
                prazo_proposto = None
                if prazo_proposto_raw:
                    try:
                        dt = datetime.fromisoformat(
                            prazo_proposto_raw.replace("Z", "+00:00")
                        )
                        prazo_proposto = dt.strftime("%Y-%m-%d")
                    except (ValueError, TypeError):
                        prazo_proposto = prazo_proposto_raw

                chamada = ChamadaFinep(
                    titulo=titulo,
                    status=status,
                    data_publicacao=data_pub_iso,
                    link_pdf=None,
                    tipo_oportunidade=tipo_oportunidade,
                    regiao=regiao,
                    publico_alvo=publico_alvo,
                    tema_principal=tema_principal,
                    tema=tema,
                    contrapartida=contrapartida,
                    prazo_proposto=prazo_proposto,
                    id_chamada=item.get("id"),
                )
                resultados.append(chamada)
            except Exception as exc:
                logger.warning("Erro ao processar item da API: %s", exc)

        logger.info("API retornou %d chamadas.", len(resultados))
        return resultados

    def _fetch_via_stealth(self) -> list[ChamadaFinep]:
        logger.info("Fallback: usando StealthyFetcher...")
        from scrapling.fetchers import StealthyFetcher

        page = StealthyFetcher.fetch(
            OPORTUNIDADES_URL,
            headless=True,
            network_idle=True,
            timeout=STEALTH_TIMEOUT,
        )

        cards = page.css(".chamada-card")
        if not cards:
            cards = page.css(".lista-cards > div")
        if not cards:
            cards = page.css('[class*="card"]')

        logger.info("StealthyFetcher encontrou %d cards.", len(cards))
        resultados: list[ChamadaFinep] = []

        for idx, card in enumerate(cards):
            try:
                titulo_el = card.css(".card-title-chamadas")
                if not titulo_el:
                    titulo_el = card.css('[class*="title"]')
                titulo = _limpar_texto(titulo_el[0].text) if titulo_el else None
                if not titulo:
                    continue

                data_pub = None
                data_enc = None
                bloco_data = card.css(".bloco-data")
                if bloco_data:
                    texto_data = bloco_data[0].text or ""
                    datas_encontradas = re.findall(
                        r"(\d{2}/\d{2}/\d{2,4})", texto_data
                    )
                    if datas_encontradas:
                        data_pub = datas_encontradas[0]
                    if len(datas_encontradas) > 1:
                        data_enc = datas_encontradas[1]

                data_pub_iso = _extrair_data_iso(data_pub)

                if data_enc:
                    data_enc_iso = _extrair_data_iso(data_enc)
                else:
                    data_enc_iso = None

                status = _inferir_status(
                    data_publicacao=data_pub_iso,
                    data_encerramento=data_enc_iso,
                )

                link_pdf = None
                link_el = card.css("a.link-interna")
                if not link_el:
                    link_el = card.css("a[href]")
                if link_el:
                    detail_href = link_el[0].attrib.get("href", "")
                    if detail_href:
                        detail_url = urljoin(OPORTUNIDADES_URL, detail_href)
                        logger.debug(
                            "Buscando PDF no detalhe [%d/%d]: %s",
                            idx + 1,
                            len(cards),
                            detail_url,
                        )
                        try:
                            resp = httpx.get(
                                detail_url,
                                timeout=httpx.Timeout(10),
                                follow_redirects=True,
                            )
                            if resp.status_code == 200:
                                link_pdf = _buscar_pdf_no_html(
                                    resp.text, detail_url
                                )
                        except Exception as exc:
                            logger.warning(
                                "Erro ao acessar detalhe %s: %s",
                                detail_url,
                                exc,
                            )
                        time.sleep(DETAIL_DELAY)

                chamada = ChamadaFinep(
                    titulo=titulo,
                    status=status,
                    data_publicacao=data_pub_iso,
                    link_pdf=link_pdf,
                )
                resultados.append(chamada)
            except Exception as exc:
                logger.warning(
                    "Erro ao processar card %d: %s", idx, exc
                )

        logger.info(
            "StealthyFetcher retornou %d chamadas.", len(resultados)
        )
        return resultados
