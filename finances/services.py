# Serviço de cotações (Dólar, Euro e Bitcoin) usado pela tela /cotacoes/ e pelo dashboard.
#
# Antes a view chamava a AwesomeAPI a cada acesso. Agora a ordem é:
#   1) "cache"  -> cotação ainda válida no cache (FX_CACHE_TTL)
#   2) "api"    -> busca na AwesomeAPI (timeout de 5s) e guarda no cache
#   3) "ultima" -> API fora do ar: usa a última cotação real que deu certo (não expira)
#   4) "padrao" -> nunca conseguimos falar com a API: valores fixos de referência
#
# Tudo fica no cache do Django (FileBasedCache), nada vai para o banco.

import json
import logging
import os
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.request import Request, urlopen

from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

API_URL = "https://economia.awesomeapi.com.br/last/USD-BRL,EUR-BRL,BTC-BRL"
API_TIMEOUT = 5

# Tempo que a cotação fica "fresca" no cache. Padrão 1h; na apresentação dá pra usar 60.
try:
    FX_CACHE_TTL = int(os.getenv("FX_CACHE_TTL", "3600"))
except ValueError:
    FX_CACHE_TTL = 3600

# Quando a API falha, esperamos 60s antes de tentar de novo,
# senão cada reload da página ficaria travado 5s esperando o timeout.
COOLDOWN_FALHA = 60

CHAVE_CACHE = "fx:cotacoes"          # cotação fresca (expira em FX_CACHE_TTL)
CHAVE_ULTIMA = "fx:ultima_cotacao"   # última cotação real (sem expiração)
CHAVE_COOLDOWN = "fx:api_falhou"     # marca que a API falhou há pouco

MOEDAS = ("USDBRL", "EURBRL", "BTCBRL")

# Valores de referência, só usados se nunca tivermos conseguido falar com a API
COTACOES_PADRAO = {
    "USDBRL": {"code": "USD", "bid": "5.65", "high": "5.70", "low": "5.61", "pctChange": "0.35"},
    "EURBRL": {"code": "EUR", "bid": "6.15", "high": "6.20", "low": "6.11", "pctChange": "-0.18"},
    "BTCBRL": {"code": "BTC", "bid": "385400.00", "high": "391000.00", "low": "379500.00", "pctChange": "1.82"},
}


def _para_decimal(valor, padrao="0"):
    try:
        return Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(padrao)


def _buscar_na_api():
    """Chama a AwesomeAPI e devolve só as 3 moedas que usamos. Levanta erro se algo vier errado."""
    req = Request(API_URL, headers={"User-Agent": "FinFlow-DjangoApp/1.0"})
    with urlopen(req, timeout=API_TIMEOUT) as resposta:
        dados = json.loads(resposta.read().decode("utf-8"))

    cotacoes = {}
    for chave in MOEDAS:
        item = dados[chave]  # KeyError se a API mudar o formato
        if _para_decimal(item.get("bid")) <= 0:
            raise ValueError(f"Cotação inválida para {chave}")
        cotacoes[chave] = {
            "code": item.get("code", chave[:3]),
            "bid": item.get("bid"),
            "high": item.get("high"),
            "low": item.get("low"),
            "pctChange": item.get("pctChange", "0"),
        }
    return cotacoes


def _cache_get(chave):
    # Se o diretório do cache der problema, seguimos sem cache em vez de quebrar a página
    try:
        return cache.get(chave)
    except Exception:
        logger.warning("Falha ao ler o cache de cotações (%s)", chave)
        return None


def _cache_set(chave, valor, timeout):
    try:
        cache.set(chave, valor, timeout)
    except Exception:
        logger.warning("Falha ao gravar o cache de cotações (%s)", chave)


def _cache_delete(chave):
    try:
        cache.delete(chave)
    except Exception:
        logger.warning("Falha ao limpar o cache de cotações (%s)", chave)


def get_exchange_rates(forcar_atualizacao=False):
    """
    Devolve um dict:
        {"cotacoes": {"USDBRL": {...}, ...}, "fonte": "cache|api|ultima|padrao", "obtida_em": datetime|None}
    Se forcar_atualizacao=True, pula o cache e o cooldown e tenta buscar direto na API.
    Nunca levanta exceção.
    """
    try:
        # 1) Cache ainda válido (ignorado quando o usuário clica em "Atualizar Cotações")
        if not forcar_atualizacao:
            pacote = _cache_get(CHAVE_CACHE)
            if pacote:
                return {**pacote, "fonte": "cache"}

        # 2) Tenta a API (direto se forçado, ou respeitando o cooldown de 60s)
        if forcar_atualizacao or not _cache_get(CHAVE_COOLDOWN):
            try:
                cotacoes = _buscar_na_api()
                pacote = {"cotacoes": cotacoes, "obtida_em": timezone.now()}
                _cache_set(CHAVE_CACHE, pacote, FX_CACHE_TTL)
                _cache_set(CHAVE_ULTIMA, pacote, None)  # None = não expira
                _cache_delete(CHAVE_COOLDOWN)
                return {**pacote, "fonte": "api"}
            except Exception as erro:
                logger.warning("AwesomeAPI indisponível: %s", erro)
                _cache_set(CHAVE_COOLDOWN, True, COOLDOWN_FALHA)

        # 3) Última cotação real que conseguimos
        ultima = _cache_get(CHAVE_ULTIMA)
        if ultima:
            return {**ultima, "fonte": "ultima"}
    except Exception:
        logger.exception("Erro inesperado ao obter cotações")

    # 4) Valores fixos
    return {"cotacoes": COTACOES_PADRAO, "obtida_em": None, "fonte": "padrao"}


def converter_de_brl(valor_brl, cotacao, casas=2):
    """Reais -> moeda estrangeira. Ex.: converter_de_brl(Decimal('100'), Decimal('5.00')) = 20.00"""
    cotacao = _para_decimal(cotacao)
    if cotacao <= 0:
        return Decimal("0")
    quantum = Decimal(1).scaleb(-casas)  # casas=2 -> 0.01 ; casas=8 -> 0.00000001
    return (_para_decimal(valor_brl) / cotacao).quantize(quantum, rounding=ROUND_HALF_UP)


def converter_para_brl(valor, cotacao):
    """Moeda estrangeira -> reais."""
    resultado = _para_decimal(valor) * _para_decimal(cotacao)
    return resultado.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
