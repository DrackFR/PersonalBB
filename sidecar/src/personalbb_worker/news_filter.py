"""Topic filter for the Brazilian news feed (ported from Soar-Terminal, SOAR-030).

PersonalBB is an investment terminal: sponsored content, sports, lottery,
entertainment, science & health, lifestyle, careers and miscellany stay out of
the feed. No AI, two layers:
  1. the outlet's section, the most reliable signal: a URL segment
     (exame.com/esporte/…, valor.globo.com/patrocinado/…) or the RSS category
     (Money Times and Brazil Journal have no section in the URL);
  2. unambiguous title terms (Bola de Ouro, Mega-Sena…) for what slips past the section.
Politics, world, technology and columns stay: they move markets. An item with a
ticker code in the title (PETR4) stays, unless it is sponsored.
"""

import re
import unicodedata
from urllib.parse import urlsplit

SECTIONS = {
    "patrocinado": ["patrocinado", "conteudo-patrocinado", "conteudo-de-marca", "especial-publicitario", "informe-publicitario", "publieditorial"],
    "esporte": ["esporte", "esportes", "futebol", "ge"],
    "loteria": ["loterias", "loteria", "mega-sena"],
    "entretenimento": ["pop", "pop-arte", "entretenimento", "celebridades", "famosos", "cultura", "ilustrada", "gshow"],
    "ciência e saúde": ["ciencia", "saude", "bemestar", "bem-estar", "equilibrio", "equilibrioesaude"],
    "estilo de vida": ["lifestyle", "casual", "estilo-de-vida", "moda", "gastronomia", "receitas", "viagem", "turismo-e-viagem"],
    "carreira": ["carreira", "trabalho-e-carreira", "concursos"],
    "variedades": ["globo-rural", "planeta-bizarro", "horoscopo", "astrologia"],
}
SECTION_REASON = {slug: reason for reason, slugs in SECTIONS.items() for slug in slugs}

# Title without accents, lower-case. Words with a double meaning in economic news stay out
# ("escalação" of the economic team, the "novela" of a judicial recovery, a "BBB" rating, the IPO "loteria").
TITLE_TERMS = [
    ("patrocinado", re.compile(r"\b(publieditorial|conteudo (patrocinado|de marca)|informe publicitario)\b")),
    ("esporte", re.compile(r"\b(bola de ouro|brasileirao|libertadores|copa do brasil|copa sul-americana|champions league|premier league|onde assistir)\b")),
    ("loteria", re.compile(r"\b(mega[- ]sena|mega da virada|lotofacil|lotomania|quina|dupla sena|timemania)\b")),
    ("variedades", re.compile(r"\bhoroscopo\b")),
]
TICKER_CODE = re.compile(r"\b[A-Z]{4}(?:11|[3-8])\b")


def plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not 0x300 <= ord(c) <= 0x36F).lower()


def slug(s: str) -> str:
    return re.sub(r"^-|-$", "", re.sub(r"[^a-z0-9]+", "-", plain(s)))


def url_sections(url: str) -> list[str]:
    """First host label (ge.globo.com) and the path segments except the last (the article name).
    A redirect link (Folha: redir.folha.com.br/…/*https://www1.folha.uol.com.br/esporte/…) counts by its target."""
    try:
        u = urlsplit(re.sub(r"^.*?\*(?=https?:)", "", url, count=1))
        if not u.scheme or not u.hostname:
            return []
        parts = [p for p in u.path.split("/") if p][:-1]
        return [slug(x) for x in [u.hostname.split(".")[0], *parts]]
    except ValueError:
        return []


def off_topic(url: str, category: str | None, title: str) -> str | None:
    """Reason to keep the item out of the feed, or None when it is in scope."""
    reason = next((SECTION_REASON[s] for s in [*url_sections(url), slug(category or "")] if s in SECTION_REASON), None)
    if reason is None:
        t = plain(title)
        reason = next((r for r, rx in TITLE_TERMS if rx.search(t)), None)
    if reason and reason != "patrocinado" and TICKER_CODE.search(title):
        return None
    return reason
