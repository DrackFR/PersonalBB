"""REGS classification: document type, policy areas, stage, importance score, press-story matching, text folding and
archive-query parsing, and the [pt, en] vocabularies of the screen (docs/regs.md §3).

Pure: no network, no store, no clock (callers pass `today` / `now`). Every pattern runs on fold()ed text (lower case,
no accents, ASCII quotes and dashes, single spaces), so the lexicons are written folded ("resolucao", not "Resolução")
with explicit word boundaries. English and Portuguese throughout, Spanish where Latin American feeds use it.

- Document type: TYPE_RULES = (type, weight, regex), read on the title (x3) and on the lead (x1); a regex starting with
  "^" is read only at the start of the title, after reference prefixes such as "CELEX:…:", "BC - " or "26-302MR". The
  feed's default type is a prior worth PRIOR points: one ordinary title word does not override it, a decisive one
  ("Final Notice", "PS26/3", "Consultation Paper", "SEC Charges") does. A per-row type set by the parser wins.
- Policy areas: AREA_TERMS = {area: ((weight, regex), …)} on the title (x3), lead + abstract (x1) and extra.topics (x1),
  plus the regulator's natural area (REGULATOR_AREAS) as a one-point prior; at most 4, strongest first.
- Press matching (TOP Regulation News): REGULATORS (case-sensitive acronyms on the raw text, folded full names),
  TERMS (strong / normal / weak regulatory vocabulary, EN + PT), vetoes for sport, celebrity and violent crime, court
  stories that name no regulator, market wraps and "regulatory filing" mentions.
"""

import json
import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

# ------------------------------------------------------------------ vocabularies ({id: (pt, en)})

TYPE_LABELS: dict[str, tuple[str, str]] = {
    "proposal": ("Proposta", "Proposal"),
    "consultation": ("Consulta pública", "Consultation"),
    "final": ("Norma final", "Final rule"),
    "guidance": ("Orientação", "Guidance"),
    "enforcement": ("Ação sancionadora", "Enforcement"),
    "speech": ("Discurso", "Speech"),
    "report": ("Relatório", "Report"),
    "legislation": ("Legislação", "Legislation"),
    "decision": ("Decisão", "Decision"),
    "notice": ("Aviso", "Notice"),
    "press": ("Comunicado à imprensa", "Press release"),
}
AREA_LABELS: dict[str, tuple[str, str]] = {
    "capital": ("Capital e liquidez", "Capital & liquidity"),
    "market": ("Estrutura de mercado", "Market structure"),
    "disclosure": ("Divulgação e emissores", "Disclosure & issuers"),
    "funds": ("Fundos e gestão de recursos", "Funds & asset management"),
    "derivatives": ("Derivativos", "Derivatives"),
    "crypto": ("Cripto e ativos digitais", "Crypto & digital assets"),
    "payments": ("Pagamentos", "Payments"),
    "aml": ("PLD/FT e sanções", "AML/CFT & sanctions"),
    "conduct": ("Conduta e proteção ao consumidor", "Conduct & consumer protection"),
    "esg": ("ESG e clima", "ESG & climate"),
    "tech": ("Tecnologia, IA e cibersegurança", "Technology, AI & cyber"),
    "accounting": ("Contabilidade e auditoria", "Accounting & audit"),
    "insurance": ("Seguros", "Insurance"),
    "banking": ("Bancos e crédito", "Banking & credit"),
    "tax": ("Tributação", "Tax"),
    "monetary": ("Política monetária", "Monetary policy"),
    "competition": ("Concorrência", "Competition"),
}
STAGE_LABELS: dict[str, tuple[str, str]] = {
    "open": ("Aberta a comentários", "Open for comment"),
    "closed": ("Consulta encerrada", "Comment period closed"),
    "proposed": ("Proposta", "Proposed"),
    "adopted": ("Aprovada, ainda sem vigência", "Adopted, not yet in force"),
    "in_force": ("Em vigor", "In force"),
}

# Importance (docs/regs.md §3): points per document type, regulator tier, flags and recency.
TYPE_WEIGHTS = {"final": 3.0, "proposal": 2.5, "consultation": 2.5, "legislation": 2.0, "decision": 2.0,
                "enforcement": 1.5, "guidance": 1.5, "report": 1.0, "speech": 0.6, "notice": 0.4, "press": 0.5}
SIGNIFICANT_POINTS = 1.5
DEADLINE_POINTS = 1.0        # comment deadline within DEADLINE_DAYS
DEADLINE_DAYS = 14
RECENCY_POINTS = 4.0         # RECENCY_POINTS * e^(-age_h / RECENCY_HOURS)
RECENCY_HOURS = 48.0

# Regulator code -> tier (1 = the rule-makers that move markets; 2 = major; anything else 3).
_TIER1 = "SEC CFTC FED ESMA EC FCA PRA CVM BCB CMN BCBS FSB"
_TIER2 = ("ECB SSM EBA EIOPA SRB BOE HMT OCC FDIC FINRA CFPB FR UST OFAC FINCEN FTC PCAOB FASB IFRS IOSCO BIS IMF FATF "
          "IAIS CPMI MAS HKMA SFC ASIC APRA RBA JFSA BOJ RBI SEBI PBOC CSRC NFRA OSFI BOC FINMA SNB SUSEP PREVIC RFB CADE "
          "MF CAM SEN EP EURLEX FISMA CMA OFSI B3 ANBIMA COAF BANXICO CNBV CGAZ DOF RBNZ CNSP")
REGULATOR_TIERS: dict[str, int] = {**{c: 2 for c in _TIER2.split()}, **{c: 1 for c in _TIER1.split()}}
TIER_POINTS = {1: 2.0, 2: 1.0, 3: 0.5}

# Natural policy area of a regulator: a one-point prior in classify() and press_match().
REGULATOR_AREAS: dict[str, str] = {
    "SUSEP": "insurance", "CNSP": "insurance", "EIOPA": "insurance", "IAIS": "insurance",
    "PREVIC": "funds", "TPR": "funds", "ANBIMA": "funds",
    "FINCEN": "aml", "OFAC": "aml", "OFSI": "aml", "COAF": "aml", "FATF": "aml",
    "CADE": "competition", "CMA": "competition", "FTC": "competition", "DOJ": "competition",
    "RFB": "tax", "IRS": "tax", "HMRC": "tax", "OECD": "tax",
    "IFRS": "accounting", "FASB": "accounting", "PCAOB": "accounting",
    "CFTC": "derivatives", "BCBS": "capital", "PRA": "capital", "CPMI": "payments",
    "OCC": "banking", "FDIC": "banking", "NCUA": "banking", "SSM": "banking", "EBA": "banking", "SRB": "banking",
    "OSFI": "banking", "HKMA": "banking", "NFRA": "banking",
    "ESMA": "market", "IOSCO": "market", "FINRA": "market", "B3": "market",
    "CFPB": "conduct", "ECB": "monetary", "SNB": "monetary", "BOJ": "monetary", "BOC": "monetary", "RBA": "monetary",
    "PBOC": "monetary",
}

# ------------------------------------------------------------------ folding and queries

# Typographic quotes and dashes to ASCII, degree sign (N° 5.353) to o, no-break and zero-width spaces (code points, so
# no invisible character sits in the source).
_FOLD_MAP = str.maketrans({
    **{chr(c): "'" for c in (0x2018, 0x2019, 0x201A, 0x201B, 0x2032, 0x00B4, 0x0060)},
    **{chr(c): '"' for c in (0x201C, 0x201D, 0x201E, 0x00AB, 0x00BB)},
    **{chr(c): "-" for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212)},
    chr(0x00B0): "o", chr(0x00A0): " ", chr(0x202F): " ", chr(0x200B): "", chr(0xFEFF): "",
})


def fold(text) -> str:
    """Lower case, no accents (ç→c, ã→a, º→o), ASCII quotes and dashes, whitespace collapsed to single spaces."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", str(text).translate(_FOLD_MAP))
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))  # casefold may add marks
    return " ".join(s.split())


QUERY_MAX_TERMS = 16          # per list (all / phrases / none)
_QTOKEN = re.compile(r'(-?)"([^"]*)"|(\S+)')
_QSTRIP = ".,;:!?()[]{}<>\"'"


def parse_query(q) -> dict:
    """Archive search grammar: words (AND), "quoted phrases", -excluded words or -"phrases" (all folded).
    {"all": [...], "phrases": [...], "none": [...]}; a leading + is ignored ("+cvm" = "cvm")."""
    out = {"all": [], "phrases": [], "none": []}
    for neg, phrase, word in _QTOKEN.findall(fold(q)):
        if phrase or (neg and not word):
            term, key = " ".join(phrase.split()), ("none" if neg else "phrases")
        else:
            w = word.strip(_QSTRIP)
            if w.startswith("-") and len(w) > 1:
                term, key = w[1:].strip(_QSTRIP + "-"), "none"
            else:
                term, key = w.lstrip("+").strip(_QSTRIP), "all"
        if term and term != "-" and term not in out[key] and len(out[key]) < QUERY_MAX_TERMS:
            out[key].append(term)
    return out


def matches(folded_text: str, parsed: dict | None) -> bool:
    """True when every word and phrase occurs in the (already folded) text and no excluded term does. Substring
    semantics, the same as the SQL side (`folded LIKE '%term%'`), so a Python filter and the query agree."""
    if not parsed:
        return True
    t = folded_text or ""
    return (all(w in t for w in parsed.get("all", ())) and all(p in t for p in parsed.get("phrases", ()))
            and not any(n in t for n in parsed.get("none", ())))


def like_pattern(term: str) -> str:
    """A LIKE pattern for one folded term: '%term%' with % _ \\ escaped (use with ESCAPE '\\')."""
    return "%" + re.sub(r"([\\%_])", r"\\\1", term) + "%"


def sql_where(parsed: dict | None, column: str = "folded") -> tuple[str, list]:
    """(SQL condition, params) of a parsed query over a folded column; ("1", []) when the query is empty.
    `column` is trusted (a constant of the caller), the terms go in params."""
    parts, params = [], []
    for term in [*(parsed or {}).get("all", ()), *(parsed or {}).get("phrases", ())]:
        parts.append(f"{column} LIKE ? ESCAPE '\\'")
        params.append(like_pattern(term))
    for term in (parsed or {}).get("none", ()):
        parts.append(f"{column} NOT LIKE ? ESCAPE '\\'")
        params.append(like_pattern(term))
    return (" AND ".join(parts) or "1"), params


# ------------------------------------------------------------------ document type lexicon

W, N, S, X = 0.5, 1.0, 2.0, 3.0      # weak, normal, strong, decisive (x3 in the title, x1 in the lead)
PRIOR = 4.0                         # points of the feed's default type
TITLE_FACTOR, LEAD_FACTOR = 3.0, 1.0
TYPE_MIN = 1.0                      # least score for a type found in the words when the feed has no default
# Ties go to the earlier type.
TYPE_PRIORITY = ("enforcement", "consultation", "proposal", "final", "legislation", "decision", "guidance", "speech",
                 "report", "notice", "press")

TYPE_RULES: tuple[tuple[str, float, str], ...] = (
    # ---- enforcement
    ("enforcement", X, r"\bfinal notices?\b"),
    ("enforcement", S, r"\b(?:enforcement (?:actions?|orders?|proceedings?|cases?|outcomes?)|cease[- ]and[- ]desist|consent "
                       r"orders?|litigation releases?|administrative proceedings?|civil (?:money )?penalt(?:y|ies)|monetary "
                       r"penalt(?:y|ies)|disgorgement|trading suspensions?|prohibition orders?|banning orders?|disciplinary "
                       r"(?:actions?|proceedings?)|refers? \S+(?: \S+){0,3} to the court of justice|infringement "
                       r"(?:procedures?|proceedings?|decisions?)|letters? of formal notice|reasoned opinions?|failing to "
                       r"(?:transpose|comply|implement))\b"),
    ("enforcement", N, r"\b(?:charges|charged|sues|sued|fines|fined|bars|barred|expels|expelled|censures?|censured|"
                       r"revokes|revoked|revocation|penali[sz]e[sd]?|penalt(?:y|ies)|violations?|violated|violating|"
                       r"settles|settled (?:charges|allegations)|agrees? to (?:pay|settle)|settlement (?:with|order|"
                       r"agreement)|fraud(?:ulent)?|frauds|ponzi|insider (?:trading|dealing)|misappropriat\w*|"
                       r"whistleblower awards?|pleads? guilty|convicted|sentenced|indicted|sdn list|sanctions "
                       r"(?:breach(?:es)?|violations?|evasion)|special measures?)\b"),
    ("enforcement", N, r"\borders? \S+(?: \S+){0,5} to pay\b"),
    ("enforcement", N, r"(?<!data )(?<!privacy )\bbreach(?:es|ed)?\b"),
    ("enforcement", N, r"\benforcement\b(?! (?:decree|rules?|regulations?|ordinance|date|framework|powers? bill))"),
    ("enforcement", W, r"\bdesignations?\b"),
    ("enforcement", S, r"\b(?:processos? (?:administrativos? )?sancionador(?:es)?|termos? de compromisso|inabilita\w*|"
                       r"multas? de r\$|stop order|atuacao irregular|ofertas? irregular(?:es)?|piramides? financeiras?|"
                       r"acordos? administrativos? em processo de supervisao|copas|copat|sessao de julgamento)\b"),
    ("enforcement", N, r"\b(?:multa(?:s|da|do|das|dos)?|multou|condena\w*|absolv\w*|penalidades?|punic(?:ao|oes)|"
                       r"pune|punid[oa]s?|julgamentos?|julga|julgad[oa]s?|cassa(?:cao|da|do)|suspende|suspensao|"
                       r"irregularidades?|fraudes?|alerta (?:ao mercado|sobre)|diario eletronico|sanciona a|"
                       r"sanciones? a)\b"),
    # ---- consultation
    ("consultation", X, r"^(?:cp|dp|gc) ?\d{1,3}(?:/\d{2,4})?\b"),
    ("consultation", X, r"\b(?:eba/cp/\d{4}|cr/\d{1,2}/\d{4})"),
    ("consultation", S, r"\b(?:consultation papers?|consultative (?:documents?|reports?|papers?)|discussion papers?|"
                        r"calls? for (?:evidence|input|comments?|views|papers)|requests? for (?:information|comments?|"
                        r"input|views|public comments?)|exposure drafts?|green paper|concept release|targeted "
                        r"consultation|public consultation|consultation report|draft for (?:public )?comments?|"
                        r"invites? (?:public )?comments?|seeks? (?:public |stakeholder |industry )?(?:comments?|feedback|"
                        r"views|input)|solicits? (?:public )?(?:comments?|opinions|views|input)|comment period|have your "
                        r"say|launch(?:es|ed)? (?:a |public )?consultation|consults on|consulting on|opens? (?:a )?"
                        r"consultation|\(consultative\b)"),
    ("consultation", X, r"^(?:consultation|consulta) ?(?:on|paper|report|document|:)"),
    ("consultation", N, r"(?<!article iv )(?<!article 4 )\bconsultations?\b"),
    ("consultation", N, r"\b(?:rfi|comment letters?|consultative\b(?! (?:council|committee|group|board|forum|panel)))\b"),
    ("consultation", S, r"\b(?:consultas? publicas?|audiencias? publicas?|edital de (?:audiencia|consulta)|tomada de "
                        r"subsidios|consulta previa|audiencia restrita|chamada publica|abertura d[ae] (?:audiencia|"
                        r"consulta)|pone en consulta|en consulta publica|consulta ciudadana)\b"),
    ("consultation", N, r"\(ate \d{1,2}/\d{1,2}(?:/\d{2,4})?\)|\bcontribuicoes\b"),
    # ---- proposal
    ("proposal", S, r"\b(?:proposed (?:rules?(?! change)|rulemaking|amendments?|regulations?|standards?|changes|"
                    r"guidelines?|directions?|framework)|nprm|anprm|notice of proposed|advance notice of proposed)\b"),
    ("proposal", S, r"^(?:proposal|recommendation) for an? (?:regulation|directive|council|decision)\b"),
    ("proposal", S, r"^proposal (?:of|to|for)\b"),
    ("proposal", N, r"\b(?:proposes|proposed|propose|proposal|proposals|proposing)\b"),
    ("proposal", N, r"\bdraft (?:rules?|regulations?|amendments?|directions?|circular|decree|standards?|rts|its|"
                    r"regulatory technical standards|implementing technical standards|guidelines?|framework|"
                    r"delegated act)\b"),
    ("proposal", N, r"\b(?:issues|unveils|publishes) (?:a )?(?:proposal|draft)\b"),
    ("proposal", N, r"(?<!edital de )\bminutas?\b"),
    ("proposal", N, r"\b(?:propoe|propostas?(?! de emenda)(?: de (?:norma|resolucao|regulamentacao|regra|alteracao))?|"
                    r"proyecto de (?:norma|resolucion|reglamento|disposiciones|circular)|propone)\b"),
    # ---- final
    ("final", X, r"\b(?:final rules?|interim final rules?|direct final rules?|final regulations?|final amendments?)\b"),
    ("final", X, r"\b(?:consultation conclusions?|concludes (?:its |the )?consultation|conclusions on (?:the )?"
                 r"consultation|response to (?:the )?consultation|consultation response|feedback statement|response "
                 r"to feedback)\b"),
    ("final", X, r"^ps ?\d{1,3}/\d{2}\b"),
    ("final", X, r"^(?:resolucao|resolucoes)(?: conjunta| cvm| bcb| cmn| cnsp| susep| previc| cgsn| coaf| cnpc| bc)?"
                 r"(?: n[o.]*)? ?\d"),
    ("final", X, r"^(?:instrucao normativa|instrucao (?:cvm|previc|rfb|bcb)|in (?:rfb|bcb|srf|previc)|circular "
                 r"(?:bcb|susep|bacen)|decreto(?:-lei)?(?: n[o.]*)? ?\d|lei(?: complementar)?(?: n[o.]*)? ?\d)"),
    ("final", X, r"^(?:commission )?(?:delegated |implementing )?(?:regulation|directive) \(eu(?:, euratom)?\) "
                 r"(?:no )?\d{2,4}/\d+"),
    ("final", S, r"(?<!minuta de )(?<!proposta de )(?<!projeto de )\bresolu(?:cao|coes) (?:conjunta|cvm|bcb|cmn|cnsp|"
                 r"susep|previc|cgsn|coaf|cnpc|bc)\b"),
    ("final", S, r"(?<!minuta de )\binstru(?:cao|coes) normativas?\b"),
    ("final", S, r"\b(?:adopts|finali[sz]es|finali[sz]ed|finali[sz]ing|issues final|publishes final|approves final|"
                 r"policy statements?|policy documents?|enters into force|entered into force|comes? into (?:force|"
                 r"effect)|takes effect|delegated regulation|implementing regulation|published in the official "
                 r"journal|master directions?|amendment directions|directions,? \d{4}|disposiciones de caracter "
                 r"general|resolucion (?:general|miscelanea)|reglas de caracter general|norma de caracter general|"
                 r"entran? en vigencia|entra(?:m)? em vigor|canada gazette,? -? ?part ii\b)\b"),
    ("final", S, r"^amendments?:|^notice [a-z]{2,5}-n\d"),
    ("final", N, r"\b(?:adopted|rule amendments|rules? changes? (?:approved|adopted)|proceeds? (?:to|with)|to proceed "
                 r"with|sanciona|sancionada|sancionado|sancionou|promulga|promulgada|publicada no dou|regulamenta|"
                 r"regulamentada|institui|aprova (?:norma|regras?|resolucao)|edita (?:norma|resolucao)|novas? regras?|"
                 r"novas normas|em vigor|circular \d+/\d{4}|ordinance)\b"),
    ("final", W, r"\b(?:amends|amended|amendments?)\b"),
    # ---- legislation
    ("legislation", X, r"^(?:pl|plp|pec|mpv|pdl|plv|msf|pls|plc|prs) ?\d{1,5}/\d{2,4}\b|^texts? adopted\b"),
    ("legislation", S, r"\b(?:projetos? de lei(?: complementar)?|proposta de emenda (?:a )?constituicao|medidas? "
                       r"provisorias?|mp \d{1,4}/\d{4}|legislation|legislative (?:proposals?|package|process|"
                       r"resolutions?)|royal assent|signed into law|signs? (?:the |a )?(?:\w+ )?bill|pass(?:es|ed)? "
                       r"(?:the |a )?(?:\w+ )?bill|senate (?:passes|votes|approves|committee|banking committee)|house "
                       r"(?:passes|votes|approves|financial services committee|committee)|congress (?:passes|approves)|"
                       r"lawmakers|legislators|parliament (?:adopts|approves|votes)|trilogue|provisional agreement|"
                       r"political agreement|general approach|council and parliament (?:agree|reach)|council adopts|"
                       r"camara aprova|senado aprova|aprovad[oa] (?:na|no|pela|pelo) (?:camara|senado|comissao|"
                       r"plenario|ccj|cae)|comissao (?:aprova|de assuntos economicos)|plenario (?:aprova|do senado|"
                       r"da camara)|ordem do dia|regime de urgencia|derrubada do veto|proyecto de ley|iniciativa de ley|"
                       r"camara de diputados)\b"),
    ("legislation", N, r"(?<!treasury )(?<!t-)\bbills?\b(?! gates| ackman| gross| clinton| hwang| auction)"),
    ("legislation", N, r"\b(?:draft report|statutory instruments?|enforcement decree|european parliament|meps|plenary|"
                       r"substitutivo|relator(?:a)?|tramitacao|veto|emenda constitucional|marco legal|congresso)\b"),
    # ---- decision
    ("decision", X, r"\b(?:order approving|approval order)\b"),
    ("decision", S, r"\b(?:monetary policy (?:decision|statement|announcement)|(?:policy )?rate decision|interest rate "
                    r"(?:decision|announcement)|decisao (?:do copom|de politica monetaria)|comunicado do copom|copom "
                    r"(?:mantem|eleva|reduz|decide|corta|sobe)|(?:mantem|eleva|reduz|corta) (?:a )?(?:taxa )?selic|"
                    r"fomc statement|(?:raises|lowers|cuts|holds|keeps|maintains|leaves) (?:its |the )?(?:key |policy "
                    r"|benchmark )?(?:interest )?rates?|announces approval|approv(?:es|ed|al of) (?:the )?(?:\w+ )?"
                    r"(?:application|merger|acquisition)|commission decision|board decision|decision \((?:cfsp|eu)\)|"
                    r"deliberac(?:ao|oes) (?:cvm|susep|bcb)|extratos? de ata|reuniao (?:extraordinaria )?do "
                    r"colegiado|decisao do colegiado|merger inquiry|clears (?:the )?(?:merger|acquisition|deal))\b"),
    ("decision", W, r"\b(?:decision|decisao)\b"),
    ("decision", N, r"\b(?:decides|decided|decide|deliberacao|deliberacoes|"
                    r"colegiado|authori[sz]es|authori[sz]ation|grants? (?:approval|licen[cs]e|authori[sz]ation|"
                    r"registration)|designation of|designates|(?:keeps|holds|maintains|raises|lowers|sets) "
                    r"(?:\w+ ){0,2}(?:capital requirements|buffers?|ccyb))\b"),
    # ---- guidance
    ("guidance", X, r"^(?:ss|sop) ?\d{1,2}/\d{2}\b|^(?:sr|ca) \d{2}-\d{1,2}\b|^adi (?:rfb|srf)\b|^guide to\b"),
    ("guidance", S, r"\b(?:guidance|guidelines?|supervisory statements?|dear ceo|portfolio letters?|good and poor "
                    r"practice|faqs?|frequently asked questions|q&as?|q & as?|questions and answers|interpretive "
                    r"(?:releases?|letters?|guidance|rules?|notices?)|no-action (?:letters?|relief|positions?)|"
                    r"exemptive (?:relief|letters?|orders?)|exceptive relief|staff (?:letters?|advisor(?:y|ies)|"
                    r"bulletins?|legal bulletins?|statements?)|supervisory (?:guidance|expectations|guides?|letters?|"
                    r"policy manual)|regulatory guides?|guidance notes?|guiding opinions|regulatory notice \d+|"
                    r"statement of (?:supervisory )?policy|parecer(?:es)? de orientacao|notas? explicativas?|"
                    r"oficios?[- ]circular(?:es)?|cartas?[- ]circular(?:es)?|solucao de consulta|solucoes de consulta|"
                    r"ato declaratorio interpretativo|parecer normativo|perguntas e respostas|perguntas frequentes|"
                    r"orientac(?:ao|oes) (?:ao mercado|aos participantes|sobre|para))\b"),
    ("guidance", N, r"\b(?:advisor(?:y|ies)|handbook|toolkit|(?<!oficio )(?<!carta )circulars?|bulletins?|supervisory priorities|practice "
                    r"notes?|information sheets?|interpretations?|clarif(?:ies|ied|ication)|reminds|public statement|"
                    r"joint statement|spm module|financial institution letter|orientac(?:ao|oes)|guia|manual|"
                    r"esclarece|esclarecimentos|ato declaratorio)\b"),
    ("guidance", W, r"\bopinions?\b"),
    # ---- speech
    ("speech", S, r"^(?:speech|keynote|remarks|testimony|statement (?:on|by|of commissioner|from|regarding)|opening "
                  r"(?:statement|remarks)|closing remarks|welcome remarks|welcoming remarks|introductory statement|"
                  r"prepared remarks|address (?:by|at|to)|interview|op-ed|fireside chat|lecture|discurso|palestra|"
                  r"pronunciamento|entrevista)\b"),
    ("speech", N, r"\b(?:speech|speeches|keynote|remarks|testimony|testifies|testified|fireside chat|op-ed|podcast|"
                  r"webcast|interview|(?:speaks|spoke|addresses) (?:at|to|before)|hearing (?:of|before) the|before "
                  r"the (?:committee|house|senate|parliament)|press conference|discurso|palestra|pronunciamento|"
                  r"entrevista|depoimento|coletiva de imprensa)\b"),
    # ---- report
    ("report", X, r"\b(?:article iv|staff concluding statement|staff concludes)\b"),
    ("report", S, r"\b(?:annual report|reports? on|statistics|statistical (?:release|bulletin|publication)|data "
                  r"(?:release|publication)|dashboard|risk (?:monitor|assessment|outlook|report)|financial stability "
                  r"(?:report|review)|monitoring report|progress report|implementation (?:progress|report|monitoring)|"
                  r"peer review|thematic review|working paper|research (?:paper|note)|occasional paper|survey results?|"
                  r"fsap|technical assistance report|work programme|work program|annual plan|weekly review|"
                  r"regulatory initiatives grid|relatorios?|estatisticas?|boletim|pesquisa|estudo|levantamento|"
                  r"panorama|indicadores|agenda regulatoria|plano (?:de supervisao|anual|bienal)|ranking)\b"),
    ("report", S, r"^\d+(?:st|nd|rd|th) report\b|^fr/\d{2}/\d{4}"),
    ("report", N, r"\b(?:reports?|briefing|list of global systemically important|g-sib list|survey|outlook|"
                  r"results of the (?:stress test|survey|assessment|exercise)|annual update)\b"),
    ("report", W, r"\b(?:review|assessment(?! (?:rates?|fees?))|assesses|analysis|study|overview|summary of|findings|"
                  r"insights|trends)\b"),
    ("report", N, r"[,-] (?:january|february|march|april|may|june|july|august|september|october|november|december) "
                  r"\d{4}$"),
    # ---- notice
    ("notice", X, r"\b(?:notice of (?:a )?filing|immediate effectiveness|sunshine act)\b"),
    ("notice", S, r"\bself-regulatory organizations;"),
    ("notice", S, r"\b(?:information notice|election notice|statistical notice|media "
                  r"advisory|corrigendum|correction|errata|retificacao|updated listing|(?:open|money) market "
                  r"operations|results? of (?:\S+ ){0,8}(?:auction|tender)|tender results?|auction (?:results?|"
                  r"announcement|schedule)|leiloes?|investor alert|scam alert|urges? (?:the )?public|guard against|"
                  r"warns? (?:the )?public|beware|e-mail alert)\b"),
    ("notice", N, r"\b(?:notices?|comunicados?|avisos?|portarias?|edital|convocacao|pauta|agenda|calendar|calendario|"
                  r"schedule|meetings?|reuniao|roundtable|conference|workshop|webinar|appoint(?:s|ed|ment|ments)?|"
                  r"nomeia|nomeacao|posse|vacanc(?:y|ies)|procurement|reminder|despacho|correspondence|letters? "
                  r"(?:from|to)|highlights|proposed rule changes?|intention to enter administration|ato declaratorio "
                  r"executivo|canada gazette,? -? ?part i)\b|^list of\b"),
    ("notice", W, r"\b(?:announces|announcement|announced)\b"),
)

# Reference prefixes stripped from the start of a title before the ^-anchored rules.
_PREFIX = re.compile(r"^(?:(?:celex|oj):[^\s:]+:?\s*|\d{2}-\d{3}mr\s+|bc\s*-\s*|(?:press|news|media) release\s*[:-]?\s*|"
                     r"(?:publication|others|international|securities|banking|insurance|press),\s*|"
                     r"\d{3}-\d{4}-[a-z]{2,4}-\s*|\d{1,4}/\d{4}\s*-\s*|new\s+)+")
# Person-name speech heading of central-bank feeds ("Philip R. Lane: The euro yield curve"), read on the raw title.
_NAME_COLON = re.compile(r"^((?:[A-Z][\w'.-]*\s){1,3}[A-Z][\w'-]+):\s")
_NAME_STOP = set("Bank Banking Consumer Capital Credit Market Markets Risk Financial Federal European Consultation "
                 "Amendment Amendments Update Press News Media Statement Speech Report Notice Guidance Highlights "
                 "Briefing Text Draft Final Proposed Interim Joint Correspondence Regulatory Supervisory Policy Monetary "
                 "Payment Payments Digital Climate Insurance Annual Quarterly Monthly Weekly Global International "
                 "National Public Private Open Republic Kingdom State Comptroller's Request Exposure Cyber Operational "
                 "Investment Asset Fund Funds Bond Bonds Government Treasury Commission Council Committee Board".split())


def _compile_rules(rules):
    return [(t, w, re.compile(rx), rx.startswith("^")) for t, w, rx in rules]


_TYPE_RX = _compile_rules(TYPE_RULES)


def _head(folded_title: str) -> str:
    return _PREFIX.sub("", folded_title)


def _type_scores(title: str, lead: str) -> dict[str, float]:
    """Word scores per document type: title hits x3 (anchored rules on the head of the title), lead hits x1."""
    t, ld = fold(title), fold(lead)
    head = _head(t)
    out: dict[str, float] = {}
    for typ, w, rx, anchored in _TYPE_RX:
        if anchored:
            pts = TITLE_FACTOR * w if rx.search(head) else 0.0
        elif rx.search(t):
            pts = TITLE_FACTOR * w
        elif ld and rx.search(ld):
            pts = LEAD_FACTOR * w
        else:
            pts = 0.0
        if pts:
            out[typ] = out.get(typ, 0.0) + pts
    m = _NAME_COLON.match((title or "").strip())
    if m:
        words = m[1].split()
        if words[0] not in _NAME_STOP and not any(len(x.rstrip(".")) > 1 and x.isupper() for x in words):
            out["speech"] = out.get("speech", 0.0) + TITLE_FACTOR * W
    return out


def _best(scores: dict[str, float]) -> tuple[str | None, float]:
    best, top = None, 0.0
    for typ in TYPE_PRIORITY:
        if scores.get(typ, 0.0) > top:
            best, top = typ, scores[typ]
    return best, top


# ------------------------------------------------------------------ policy-area lexicon

AREA_TERMS: dict[str, tuple[tuple[float, str], ...]] = {
    "capital": (
        (S, r"\bbasel (?:i{1,3}|iv|3(?:\.1)?|endgame|framework|standards?|accord|rules|committee)\b|\bbasileia\b"),
        (S, r"\bcapital (?:requirements?|adequacy|ratios?|buffers?|surcharges?|charges?|floors?|treatment|rules|"
            r"framework|regime)\b|\bbank capital\b"),
        (S, r"\b(?:cet1|common equity tier 1|tier 1|tier 2|at1|additional tier 1|own funds|leverage ratio|liquidity "
            r"coverage(?: ratio)?|lcr|nsfr|net stable funding|srep|output floor|frtb|irrbb|tlac|mrel|ccyb|g-sibs?|"
            r"d-sibs?|o-siis?|g-siis?)\b"),
        (S, r"\bstress tests?\b|\bstress testing\b|\bpillar (?:1|2|3|one|two|three|i|ii|iii)\b"),
        (S, r"\brisk[- ]weighted assets?\b|\brwas?\b|\bfundamental review of the trading book\b|\binterest rate risk "
            r"in the banking book\b|\blarge exposures?\b|\bsystemically important (?:banks?|institutions?|insurers?)\b"),
        (S, r"\b(?:crr|crd)(?: ?(?:iii|iv|v|vi|3|4|5|6))?\b|\bcountercyclical (?:capital )?buffer\b"),
        (S, r"\b(?:credit risk capital|internal ratings[- ]based|irb approach|standardi[sz]ed approach|operational risk "
            r"capital|market risk capital|capital adequacy framework)\b"),
        (S, r"\b(?:requerimentos? (?:minimos? )?de capital|capital (?:regulamentar|minimo|principal)|adequacao de "
            r"capital|indice de basileia|patrimonio de referencia|colchao de capital|adicional (?:contraciclico|de "
            r"capital)|razao de alavancagem|indice de liquidez|testes? de estresse|ativos ponderados (?:pelo|por) "
            r"risco|pilar (?:1|2|3)|requerimientos? de capital|indice de capitalizacion)\b"),
        (N, r"\bprudential\b|\bprudencia(?:l|is)\b|\bliquidity (?:risk|requirements?|ratios?|buffers?)\b|"
            r"\binterest rate risks?\b|\bcapital (?:planning|plans?|levels?)\b|\bsecuriti[sz]ation\b|\bliquidez\b|"
            r"\boperational risk\b|"
            r"\balavancagem\b"),
        (W, r"\bsolvency\b(?! ii| uk| 2)"),
    ),
    "market": (
        (S, r"\b(?:regulation nms|reg nms|best execution|market structure|trading venues?|short (?:selling|sales?|"
            r"sellers?|positions?)|naked short\w*|settlement (?:cycle|discipline|fails?|finality)|t\+[12]|consolidated "
            r"(?:tape|audit trail)|mifid(?: ?ii)?|mifir|csdr|payment for order flow|pfof|dark pools?|(?:high[- ]"
            r"frequency|algorithmic) trading|tick sizes?|order (?:routing|handling|types?|book)|circuit breakers?)\b"),
        (S, r"\bmarket (?:makers?|making|abuse|manipulation|integrity|data|surveillance|infrastructures?|operators?)\b"),
        (S, r"\b(?:financial market infrastructures?|fmis|central securities depositor(?:y|ies)|csds?|(?:stock|"
            r"securities) exchanges?|exchange act|clearing (?:agenc(?:y|ies)|houses?|members?|rules?|amendment rules?|"
            r"and settlement)|securities lending|listing (?:rules?|regime|requirements?)|primary markets?|secondary "
            r"markets?|benchmarks? (?:regulation|regime|administrators?)|bmr|credit rating agenc(?:y|ies)|rating "
            r"agenc(?:y|ies)|(?:transaction|trade) reporting|24/7 trading|trading hours|treasury market|broker-dealers?|"
            r"self-regulatory organizations?|national market system)\b"),
        (S, r"\b(?:mercados? de capitais|bolsas? de valores|infraestruturas? (?:do|de) mercado|formadores? de mercado|"
            r"venda a descoberto|aluguel de (?:acoes|ativos)|emprestimo de (?:valores|ativos|acoes)|manipulacao de "
            r"mercado|liquidacao (?:financeira|de operacoes)|ciclo de liquidacao|camara (?:de compensacao|b3)|"
            r"depositarios? centra(?:l|is)|negociacao de (?:acoes|valores)|mercado de valores|mercados de valores)\b"),
        (N, r"\b(?:trading|traders?|exchanges?(?! rates?)|venues?|clearing|settlement|brokers?|corretoras?|"
            r"intermediar(?:ies|y|ios)|benchmarks?|negociacao|pregao|listagem|b3|nasdaq|nyse|cboe|securiti[sz]ation|"
            r"capital markets?)\b"),
        (W, r"\b(?:ipos?|securities|valores mobiliarios)\b"),
    ),
    "disclosure": (
        (S, r"\b(?:prospectus(?:es)?|registration statements?|proxy (?:voting|advisers?|advisors?|rules?|statements?|"
            r"access|season)|executive compensation|shareholder (?:proposals?|rights|engagement|votes?)|beneficial "
            r"ownership reporting|schedule 13[dg]|13[dg]|(?:form )?(?:10-k|10-q|8-k|20-f)|periodic (?:reporting|"
            r"reports)|(?:listed|public) (?:companies|issuers?)|issuers?|takeovers?|tender offers?|takeover (?:code|"
            r"panel)|regulation (?:s-k|s-x|a\+?|d|crowdfunding|fd)|transparency (?:directive|rules|requirements)|"
            r"corporate governance|disclosure (?:requirements?|rules|regime|framework|standards?)|pillar 3 "
            r"(?:report|disclosures?)|initial public offerings?)\b"),
        (S, r"\b(?:fato relevante|formulario de referencia|companhias? abertas?|emissor(?:es|as)?|ofertas? publicas?|"
            r"prospecto|registro de (?:oferta|emissor|companhia)|informacoes periodicas|governanca corporativa|"
            r"divulgacao de informacoes|requisitos de divulgacao|tenencias accionarias|divulgacion)\b"),
        (N, r"\b(?:disclosures?|divulga(?:cao|coes)|transparencia|transparency|ipos?|offerings?|capital raising|"
            r"listing|listed|shareholders?|acionistas?|crowdfunding)\b"),
        (W, r"\b(?:board diversity|diversidade)\b"),
    ),
    "funds": (
        (S, r"\b(?:investment|mutual|money market|hedge|private|pension|retail|index|closed-end|open-ended|"
            r"exchange-traded|bond|equity|venture capital|private equity|infrastructure|real estate|feeder|master) "
            r"funds?\b"),
        (S, r"\b(?:etfs?|etps?|ucits|aifmd?|aifs?|eltifs?|mmfs?|ltaf|alternative investment funds?|investment "
            r"(?:advisers?|advisors?|compan(?:y|ies)|managers?|management)|(?:asset|fund|portfolio|wealth) "
            r"manag(?:er|ers|ement)|superannuation|liquidity management tools|swing pricing|fund (?:names?|naming|"
            r"governance|liquidity|distribution|managers?)|pension (?:schemes?|plans?)|defined (?:benefit|"
            r"contribution))\b"),
        (S, r"\b(?:fundos? (?:de investimento|imobiliarios?|de pensao|de previdencia|multimercados?|de acoes|de renda "
            r"fixa|exclusivos?|abertos?|fechados?)|fidcs?|fiis?|fiagro|fips?|gestor(?:a|as|es)? de (?:recursos|fundos|"
            r"ativos)|gestao de (?:recursos|ativos|carteiras)|administra(?:dor|dores|dora|doras|cao) fiduciari[ao]s?|"
            r"cotas de fundos|cotistas|previdencia complementar fechada|entidades fechadas|efpcs?|fondos? de "
            r"inversion|afores?)\b"),
        (N, r"\b(?:pensions?|fundos?|asset managers?)\b"),
        (W, r"(?<!own )\bfunds?\b|\bprevidencia\b"),
    ),
    "derivatives": (
        (S, r"\b(?:derivatives?|otc derivatives|over-the-counter derivatives|security-based swaps?|swap dealers?|"
            r"futures|options (?:markets?|trading|exchanges?|contracts?|clearing)|equity options|listed options|index "
            r"options|event contracts?|prediction markets?|(?:initial|variation) margin|margin (?:requirements?|rules|"
            r"for uncleared|models?)|uncleared|clearing (?:mandate|obligation)|central counterpart(?:y|ies)|ccps?|"
            r"emir|commodity (?:futures|derivatives|markets?|pools?|trading advisors?)|position limits?|trade "
            r"repositor(?:y|ies)|swap execution facilit(?:y|ies)|sefs?|designated contract markets?|dcms?|futures "
            r"commission merchants?|fcms?)\b"),
        (S, r"\b(?:derivativos|mercados? futuros?|contratos futuros|contrapartes? centra(?:l|is)|margens? (?:de "
            r"garantia|minimas?)|opcoes|derivados)\b"),
        (N, r"\bswaps?\b(?! lines?)"),
        (W, r"\bhedging\b"),
    ),
    "crypto": (
        (S, r"\b(?:crypto(?:currenc(?:y|ies))?|crypto-?assets?|crypto-?asset service providers?|stablecoins?|"
            r"tokeni[sz](?:ation|ed|ing)|mica|digital assets?|virtual assets?|vasps?|casps?|bitcoin|ether(?:eum)?|btc|"
            r"blockchain|distributed ledger|dlt|defi|decentrali[sz]ed finance|web3|nfts?|cbdcs?|central bank digital "
            r"currenc(?:y|ies)|digital (?:euro|pound|dollar|real|rupee|yuan)|e-cny|drex|real digital|staking|genius "
            r"act|clarity act)\b"),
        (S, r"\b(?:ativos? virtua(?:l|is)|criptoativos?|criptomoedas?|cripto|prestador(?:a|as|es)? de servicos de "
            r"ativos virtuais|psavs?|moedas? digita(?:l|is)|criptoactivos?|activos virtuales)\b"),
        (N, r"\btokens?\b"),
    ),
    "payments": (
        (S, r"\bpayments? (?:systems?|services?|institutions?|schemes?|infrastructure|regulation|providers?|cards?|"
            r"networks?|stablecoins?|data)\b"),
        (S, r"\b(?:psd[23]|psr|psps?|instant payments?|faster payments|fednow|pix|open banking|open finance|"
            r"interchange(?: fees?)?|card (?:schemes?|networks?|payments?)|(?:credit|debit|prepaid) cards?|e-money|"
            r"electronic money|remittances?|cross-border payments?|wire transfers?|funds? transfers?|transmittals? of "
            r"funds|rtgs|chaps|swift|money transmitters?|money services? business(?:es)?|buy now,? pay later|bnpl|"
            r"(?:digital|e-|mobile) wallets?|cash distribution|cash (?:access|services)|cpmi)\b"),
        (S, r"\b(?:arranjos? de pagamento|instituic(?:ao|oes) de pagamento|meios de pagamento|pagamentos? "
            r"instantaneos?|cart(?:ao|oes) de credito|boletos?|transferencias?|medios de (?:pago|disposicion)|pagos con "
            r"tarjetas|sistemas? de pagamentos?|sistema de pagos)\b"),
        (N, r"\bpayments?\b(?! for order flow)|\bpagamentos?\b"),
        (W, r"\bpagos?\b"),
    ),
    "aml": (
        (S, r"\b(?:anti-?money laundering|aml(?:/cft)?|money laundering|cft|terroris(?:t|m) financing|financing of "
            r"terrorism|proliferation financing|financial crime|sanctions? (?:breach(?:es)?|evasion|lists?|"
            r"designations?|regimes?|compliance|packages?|screening|violations?)|financial sanctions|ofac|sdn list|"
            r"ofsi|bank secrecy act|bsa|know your customer|kyc|customer due diligence|cdd|enhanced due diligence|"
            r"beneficial ownership (?:information|registers?|transparency)|corporate transparency act|fatf|gafi|"
            r"suspicious (?:activity|transaction) reports?|fincen|special measures?|section 311|2313a)\b"),
        (S, r"\b(?:lavagem de dinheiro|pld(?:/ft|-ft)?|financiamento (?:ao|do) terrorismo|coaf|prevencao a lavagem|"
            r"operacoes suspeitas|conheca seu cliente|blanqueo de capitales|lavado de dinero)\b"),
        (N, r"\b(?:sanctions?|sanctioned|terroris(?:m|t)|embargo(?:es)?)\b"),
        (W, r"\bsancoes\b"),
    ),
    "conduct": (
        (S, r"\b(?:consumer (?:duty|protection|credit|compliance|leasing|lending|financial protection|harm|"
            r"complaints|outcomes)|investor protection|retail investors?|mis-?selling|suitability|best interest|"
            r"reg(?:ulation)? bi|conflicts? of interests?|fair (?:treatment|value|lending|dealing)|treating customers "
            r"fairly|(?:investment|financial|pensions?) advice|advice gap|targeted support|unfair (?:practices|terms|"
            r"treatment)|udaap?|scams?|misconduct|market conduct|conduct (?:risk|rules|of business)|remuneration|"
            r"bonus(?:es)? (?:cap|rules)|whistleblow(?:er|ers|ing)|senior managers?|smcr|vulnerable customers?|"
            r"financial promotions?|finfluencers?|misleading|claims management|debt collection|overdrafts?|truth in "
            r"lending|credit reporting|credit reference agenc(?:y|ies)|insider (?:trading|dealing)|fiduciary "
            r"(?:duty|rule|standard))\b"),
        (S, r"\b(?:protecao (?:do|ao|dos) (?:consumidor|investidor)(?:es)?|investidor(?:es)? (?:de varejo|pessoa "
            r"fisica)|adequacao (?:de produtos|ao perfil)|conflitos? de interesses?|relacionamento com (?:o )?"
            r"clientes?|reclamac(?:ao|oes)|ouvidorias?|conduta|superendividamento|golpes?|educacao financeira|"
            r"atuacao irregular|oferta irregular|assessores? de investimentos?|distribuicao de produtos|"
            r"comprometimento financeiro|uso de informacao privilegiada|piramides? financeiras?|proteccion al "
            r"(?:consumidor|usuario|inversionista))\b"),
        (N, r"\bconsumers?\b(?! prices?| price index| confidence| spending| sentiment)|\b(?:consumidor(?:es)?|complaints?|redress|marketing|advertising|publicidade|fraud(?:s|"
            r"ulent)?|fraudes?|greenwashing|gambling|betting|apostas|bets|culture)\b"),
        (W, r"\b(?:customers?|investors?|investidor(?:es)?|fees)\b"),
    ),
    "esg": (
        (S, r"\b(?:esg|asg|sustainab(?:le|ility)|climate|climate-related|net[- ]zero|transition (?:plans?|planning|"
            r"finance|risks?)|taxonom(?:y|ies)|green (?:bonds?|finance|loans?|deposits?|taxonomy|assets?)|sfdr|csrd|"
            r"csddd|issb|tcfd|tnfd|ngfs|nature-related|biodiversity|greenwashing|carbon|emissions?|"
            r"decarboni[sz]ation|social (?:bonds?|taxonomy)|human rights|stewardship|cbam)\b"),
        (S, r"\b(?:sustentab(?:ilidade|el|eis)|climatic[oa]s?|mudancas? climaticas?|clima|taxonomia|titulos? verdes?|"
            r"financas? (?:verdes?|sustentaveis)|riscos? socia(?:l|is),? ambienta(?:l|is)|grsac|rsac|transicao "
            r"(?:energetica|climatica|ecologica)|carbono|emissoes|bioeconomia|sostenib(?:le|ilidad))\b"),
        (N, r"\b(?:environmental|ambienta(?:l|is)|adaptation measures)\b"),
        (W, r"\b(?:diversity|diversidade)\b"),
    ),
    "tech": (
        (S, r"\b(?:artificial intelligence|generative ai|genai|ai|machine learning|large language models?|llms?|"
            r"cyber(?:security| security| risks?| resilience| attacks?| incidents?| threats?)?|operational resilience|"
            r"dora|ict (?:risks?|third[- ]party|incidents?)|third[- ]party (?:risks?|service providers?|arrangements?)|"
            r"outsourcing|critical third parties|material service providers|cloud (?:services?|computing|providers?|"
            r"outsourcing)|data (?:protection|privacy|breach(?:es)?|security|standards?|governance|sharing)|gdpr|lgpd|"
            r"fintechs?|regtech|suptech|(?:regulatory )?sandbox(?:es)?|innovation (?:hub|office|pathways?)|"
            r"quantum(?:-safe| safe| computing|-resistant)?|post-quantum|pqc|information technology|it (?:exams?|"
            r"examinations|systems|risks?|security|outages?)|digital (?:operational|identity|onboarding|"
            r"transformation)|outages?)\b"),
        (S, r"\b(?:inteligencia artificial|ia generativa|ciberseguranca|seguranca cibernetica|riscos? "
            r"cibernetic[oa]s?|incidentes? (?:ciberneticos?|de seguranca)|protecao de dados|dados pessoais|computacao "
            r"em nuvem|servicos de nuvem|terceirizacao|resiliencia operacional|sandbox regulatorio|ciberseguridad)\b"),
        (N, r"\b(?:technology|tech|tecnologia|inovacao|apis?)\b"),
        (W, r"\b(?:digital|algorithm(?:s|ic)?)\b"),
    ),
    "accounting": (
        (S, r"\b(?:accounting|ifrs(?: \d+)?|ias \d+|(?:us )?gaap|iasb|fasb|pcaob|audit(?:s|ors?|ing)?(?! trail)|"
            r"financial (?:reporting|statements)|expected credit loss(?:es)?|ecl|cecl|hedge accounting|fair value|"
            r"revenue recognition|lease accounting|assurance (?:standards?|engagements?)|limited assurance|reasonable "
            r"assurance|xbrl|auditing standards?|ifiar|audit regulators?|consolidation exception)\b"),
        (S, r"\b(?:contab(?:il|eis|ilidade)|cpc \d+|pronunciamentos? (?:tecnicos?|contabeis?)|demonstrac(?:ao|oes) "
            r"(?:financeiras?|contabeis)|auditor(?:es|ia)?|auditoria independente|normas contabeis|cosif|plano "
            r"contabil|contable|normas de informacion financiera)\b"),
        (N, r"\b(?:snc|issb|exposure draft)\b"),
    ),
    "insurance": (
        (S, r"(?<!deposit )\b(?:insurance|insurers?|reinsur(?:ance|ers?)|solvency (?:ii|2|uk)|iais|insurance capital "
            r"standard|comframe|life (?:insurance|insurers?|assurance)|annuit(?:y|ies)|underwriting|actuar(?:ial|y|"
            r"ies)|ibips?|insurance-based investment|investment-linked (?:insurance )?polic(?:y|ies)|ilps?|irrd|orsa|"
            r"takaful)\b"),
        (S, r"\b(?:seguros?|seguradoras?|resseguros?|resseguradoras?|corretor(?:es|as?)? de seguros|sinistros?|"
            r"atuaria(?:l|is)|titulos de capitalizacao|previdencia (?:complementar )?aberta|open insurance|cnsp|vgbl|"
            r"pgbl|aseguradoras?)\b"),
        (N, r"\b(?:policyholders?|premiums?)\b"),
        (W, r"\bprevidencia\b"),
    ),
    "banking": (
        (S, r"\bbanking (?:sector|system|union|supervision|regulation|package|book|groups?|organi[sz]ations?|"
            r"activities|authority|licen[cs]es?)\b"),
        (S, r"\b(?:credit institutions?|deposit(?:-taking| insurance| guarantee)|depositors?|authori[sz]ed "
            r"(?:deposit-taking )?institutions?|credit unions?|community banks?|national banks?|savings "
            r"associations?|bank holding compan(?:y|ies)|resolution (?:planning|plans?|frameworks?|regimes?|"
            r"authorit(?:y|ies)|fund|conference|strateg(?:y|ies))|bail-in|recovery (?:and resolution )?(?:plans?|"
            r"planning)|brrd|srmr|firo|community reinvestment|cra|non-?performing (?:loans|exposures)|npls?|npes?|bank "
            r"failures?|failed banks?|in liquidation|bank(?:ing)? licen[cs]es?|licen[cs]e applications?|loan[- ]to[- ]"
            r"(?:income|value)|mortgages?|lending|credit risk|wilful defaulters)\b"),
        (S, r"\bbancos?\b(?! centra(?:l|is))|\b(?:bancari[oa]s?|instituic(?:ao|oes) financeiras?|sistema financeiro(?: nacional)?|sfn|"
            r"cooperativas? de credito|fundo garantidor|fgc|liquidacao extrajudicial|regime de resolucao|"
            r"correspondentes? no pais|tarifas bancarias|credito (?:rural|consignado|imobiliario|bancario)|"
            r"emprestimos?|financiamentos? (?:imobiliarios?|habitacionais?)|depositos?|banca multiple|instituciones "
            r"de credito)\b"),
        (N, r"(?<!central )(?<!reserve )(?<!world )(?<!development )\bbanks?\b(?! of (?:england|canada|japan|"
            r"international settlements|italy|spain|france|korea|thailand|israel|mexico|russia|finland|portugal|"
            r"greece|ghana))|\b(?:banking|loans?|credit cards?)\b"),
        (W, r"\b(?:bankers?|credit|credito)\b"),
    ),
    "tax": (
        (S, r"\b(?:tax(?:es|ation|payers?)?|vat|gst|irs|hmrc|withholding|fatca|global minimum tax|pillar two (?:rules|"
            r"model rules)|globe rules|beps|customs dut(?:y|ies)|excise)\b"),
        (S, r"\b(?:tribut(?:o|os|aria|ario|arias|arios|acao|ar)|impostos?|irpf|irpj|csll|pis/cofins|cofins|iof|ibs|"
            r"cbs e (?:o )?ibs|ibs e (?:a )?cbs|ibs/cbs|icms|ipi|irrf|reforma tributaria|receita federal|aliquotas?|"
            r"contribuintes?|retencao na fonte|isenc(?:ao|oes)|nota fiscal|carf|solucao de consulta|cgibs|split "
            r"payment|impuestos?|tributari[oa]s?|iva)\b"),
        (N, r"\btariffs?\b"),
        (W, r"\b(?:fiscal|duties)\b"),
    ),
    "monetary": (
        (S, r"\b(?:monetary policy|politica monetaria|policy rates?|key (?:interest )?rates?|benchmark (?:interest )?"
            r"rates?|interest rate (?:decision|announcement|path|cuts?|hikes?|increases?)|rate (?:cuts?|hikes?|"
            r"decisions?|increases?)|(?:raises|lowers|cuts|holds|keeps|maintains|leaves) (?:its |the )?(?:key |policy "
            r"|benchmark )?(?:interest )?rates?|fomc|federal open market committee|monetary policy committee|mpc|copom|"
            r"selic|quantitative (?:easing|tightening)|balance sheet (?:runoff|reduction|normali[sz]ation|policy)|"
            r"(?:open market|money market) operations|repo (?:rate|operations|facility)|reverse repo|standing "
            r"(?:lending |deposit )?facilit(?:y|ies)|discount window|lender of last resort|forward guidance|price "
            r"stability|inflation (?:target(?:ing)?|outlook|report|expectations)|fx (?:interventions?|swaps?|"
            r"reserves)|swap lines?|currency interventions?|exchange rate (?:policy|regime)|reserve requirements?|"
            r"reserve requirement ratio|rrr)\b"),
        (S, r"\b(?:compulsorios?|recolhimento compulsorio|taxa basica de juros|metas? (?:de|para a) inflacao|ipca|"
            r"operacoes compromissadas|swaps? cambia(?:l|is)|leiloes? de (?:swap|linha|cambio)|taxa de juros|tasa de "
            r"interes|tiie|politica cambial)\b"),
        (N, r"\b(?:inflation|inflacao|interest rates?(?! risks?)|juros|cambio|cambial|liquidity (?:operations|"
            r"facility|provision)|consumer prices?|consumer price index|cpi)\b"),
        (W, r"\bexchange rates?\b"),
    ),
    "competition": (
        (S, r"\b(?:antitrust|anti-?competitive|competition (?:law|authorit(?:y|ies)|policy|concerns?|probe|"
            r"investigation|case|act|regulator|watchdog|appeal tribunal)|cartels?|abuse of (?:dominance|a dominant "
            r"position)|dominant position|monopol(?:y|ies|istic|ization)|price[- ]fixing|collusion|state aid|digital "
            r"markets act|dma|merger (?:inquiry|inquiries|control|review|remed(?:y|ies)|investigation|clearance|"
            r"guidelines)|market (?:study|studies|investigation)|hart-scott-rodino|hsr)\b"),
        (S, r"\b(?:concorrencia|concorrencial|antitruste|atos? de concentracao|abuso de posicao dominante|conduta "
            r"anticompetitiva|carteis?|competencia economica|cofece)\b"),
        (N, r"\b(?:competition|cma|cade|ftc)\b"),
        (W, r"\b(?:mergers?|acquisitions?|fusao|fusoes|aquisic(?:ao|oes)|remedies)\b"),
    ),
}
AREA_MAX = 4
AREA_MIN = 1.0              # least points for an area
AREA_RELATIVE = 0.3         # and at least this share of the strongest area (the regulator prior is exempt)
REGULATOR_PRIOR = 1.0
TOPICS_FACTOR = 1.0
AREA_DECAY = 0.5            # each further distinct term of an area in one text counts half the previous one
AREA_TERMS_MAX = 4          # terms counted per area and text

_AREA_RX = {a: [(w, re.compile(rx)) for w, rx in terms] for a, terms in AREA_TERMS.items()}


def _field_points(rules, text: str) -> float:
    """Points of one area in one text: its distinct, non-overlapping terms, strongest first, each further term worth
    AREA_DECAY times the previous one ("crypto … stablecoins … tokenisation" = 2 + 1 + 0.5). Counting terms, not
    regex lines, keeps an area with many lexicon lines from outscoring one named by a single long regex."""
    if not text:
        return 0.0
    hits = []
    for w, rx in rules:
        for m in rx.finditer(text):
            if m.end() > m.start():
                hits.append((w, m.end() - m.start(), m.start(), m.end(), m.group(0)))
    hits.sort(key=lambda h: (-h[0], -h[1], h[2]))
    spans, seen, weights = [], set(), []
    for w, _, a, b, term in hits:
        if term in seen or any(a < y and x < b for x, y in spans):
            continue
        spans.append((a, b))
        seen.add(term)
        weights.append(w)
    return sum(w * AREA_DECAY ** i for i, w in enumerate(weights[:AREA_TERMS_MAX]))


def _area_scores(title: str, lead: str = "", topics: str = "") -> dict[str, float]:
    """Lexicon points per policy area: title x3, lead (and abstract) x1, extra.topics x1."""
    t, ld, tp = fold(title), fold(lead), fold(topics)
    out: dict[str, float] = {}
    for area, rules in _AREA_RX.items():
        pts = (TITLE_FACTOR * _field_points(rules, t) + LEAD_FACTOR * _field_points(rules, ld)
               + TOPICS_FACTOR * _field_points(rules, tp))
        if pts:
            out[area] = pts
    return out


def _pick_areas(scores: dict[str, float], regulators=()) -> list[str]:
    """At most AREA_MAX areas, strongest first: lexicon points >= max(AREA_MIN, AREA_RELATIVE x the best), plus the
    natural area of each regulator (REGULATOR_PRIOR points, kept whatever the best score)."""
    scores = dict(scores)
    priors = {REGULATOR_AREAS[c] for c in (str(r or "").upper() for r in regulators) if c in REGULATOR_AREAS}
    for a in priors:
        scores[a] = scores.get(a, 0.0) + REGULATOR_PRIOR
    if not scores:
        return []
    order = list(AREA_LABELS)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], order.index(kv[0])))
    floor = max(AREA_MIN, ranked[0][1] * AREA_RELATIVE)
    return [a for a, v in ranked if v >= floor or a in priors][:AREA_MAX]


def _topics_text(extra) -> str:
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            return ""
    if not isinstance(extra, dict):
        return ""
    topics = extra.get("topics")
    if isinstance(topics, str):
        return topics
    if isinstance(topics, (list, tuple)):
        return " | ".join(str(x) for x in topics if x)
    return ""


def classify(meta: dict, row: dict) -> dict:
    """{"type", "areas"} of one item. `meta` holds regulator, jurisdiction and type (the feed's default, or None).
    A row type set by the parser that differs from the feed default wins; otherwise the title/lead words decide, with
    the feed default as a PRIOR-point bonus (row["type"] equal to the default counts as that default, since
    regulatory_feeds.extend() copies the feed type into every row); no words and no default -> "press"."""
    meta, row = meta or {}, row or {}
    default = meta.get("type") if meta.get("type") in TYPE_LABELS else None
    explicit = row.get("type") if row.get("type") in TYPE_LABELS and row.get("type") != default else None
    title = row.get("title") or ""
    lead = row.get("summary") or ""
    abstract = row.get("abstract") or ""
    if explicit:
        typ = explicit
    else:
        scores = _type_scores(title, lead or abstract[:400])
        if default:
            scores[default] = scores.get(default, 0.0) + PRIOR
        best, top = _best(scores)
        typ = best if best and top >= TYPE_MIN else (default or "press")
    regulator = row.get("regulator") or meta.get("regulator") or ""
    areas = _pick_areas(_area_scores(title, f"{lead} {abstract}".strip(), _topics_text(row.get("extra"))), [regulator])
    return {"type": typ, "areas": areas}


# ------------------------------------------------------------------ stage and importance

def _day(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _when(v) -> datetime | None:
    if not v:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        d = _day(s)
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc) if d else None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def stage(item: dict, today) -> str | None:
    """open (comment_close >= today, any type) | closed (proposal/consultation/legislation whose close passed) |
    proposed (proposal/consultation/legislation without a close; legislation with an effective date counts as a law) |
    adopted (final, effective_on > today) | in_force (final otherwise) | None (other types)."""
    today = _day(today) or date.today()
    typ = (item or {}).get("type")
    close, eff = _day(item.get("comment_close")), _day(item.get("effective_on"))
    if close and close >= today:
        return "open"
    if typ in ("proposal", "consultation") or (typ == "legislation" and not eff):
        return "closed" if close else "proposed"
    if typ in ("final", "legislation"):
        return "adopted" if eff and eff > today else "in_force"
    return None


_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _tier(code: str | None) -> int:
    return REGULATOR_TIERS.get((code or "").upper(), 3)


def importance(item: dict, now, today=None) -> tuple[float, list[tuple[str, str]]]:
    """(score, reasons): regulator tier (TIER_POINTS) + TYPE_WEIGHTS + SIGNIFICANT_POINTS when the source flags the
    item + DEADLINE_POINTS when the comment period closes within DEADLINE_DAYS + RECENCY_POINTS·e^(−age_h/48).
    Reasons are [pt, en] strings, the largest contribution first. `today` is the user's calendar day (default the
    UTC date of `now`): the deadline window and "closes today / tomorrow" count from it, like the stage."""
    item = item or {}
    now = _when(now) or datetime.now(timezone.utc)
    today = _day(today) or now.date()
    parts: list[tuple[float, tuple[str, str]]] = []
    code = (item.get("regulator") or "").upper()
    tier = _tier(code)
    tier_pts = TIER_POINTS[tier]
    if tier == 1:
        parts.append((tier_pts, (f"Regulador de primeira linha ({code})", f"Top-tier regulator ({code})")))
    elif tier == 2:
        parts.append((tier_pts, (f"Regulador relevante ({code})", f"Major regulator ({code})")))
    else:
        parts.append((tier_pts, ("", "")))
    typ = item.get("type") if item.get("type") in TYPE_WEIGHTS else "press"
    pt, en = TYPE_LABELS[typ]
    parts.append((TYPE_WEIGHTS[typ], (f"Tipo: {pt.lower()}", f"Type: {en.lower()}")))
    if item.get("significant"):
        parts.append((SIGNIFICANT_POINTS, ("Marcado como significativo pela fonte", "Flagged as significant by the source")))
    close = _day(item.get("comment_close"))
    if close and today <= close <= today + timedelta(days=DEADLINE_DAYS):
        n = (close - today).days
        when_pt = "hoje" if n == 0 else "amanhã" if n == 1 else f"em {n} dias"
        when_en = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        parts.append((DEADLINE_POINTS, (f"Prazo para comentários termina {when_pt} ({close.day:02d}/{close.month:02d})",
                                        f"Comment period closes {when_en} ({_MONTHS_EN[close.month - 1]} {close.day})")))
    seen = _when(item.get("published_at")) or _when(item.get("first_seen"))
    if seen:
        age_h = max(0.0, (now - seen).total_seconds() / 3600.0)
        rec = RECENCY_POINTS * math.exp(-age_h / RECENCY_HOURS)
        if age_h < 1:
            why = ("Publicado há menos de 1 h", "Published less than 1 h ago")
        elif age_h < 24:
            why = (f"Publicado há {int(age_h)} h", f"Published {int(age_h)} h ago")
        elif age_h < 72:
            d = int(age_h // 24)
            why = (f"Publicado há {d} dia{'s' if d > 1 else ''}", f"Published {d} day{'s' if d > 1 else ''} ago")
        else:
            why = ("", "")
        parts.append((rec, why))
    score = round(sum(p for p, _ in parts), 3)
    reasons = [why for p, why in sorted(parts, key=lambda x: -x[0]) if why[0]]
    return score, reasons


# ------------------------------------------------------------------ press matching (TOP Regulation News)

# code -> (case-sensitive acronym regex on the raw text, or None; folded full-name regex, or None)
REGULATORS: dict[str, tuple[str | None, str | None]] = {
    # United States
    "SEC": (r"\bSEC\b", r"\bsecurities and exchange commission\b"),
    "CFTC": (r"\bCFTC\b", r"\bcommodity futures trading commission\b"),
    "FED": (r"\b(?:Fed|FED|FOMC)\b(?!-)", r"\bfederal reserve\b|\bfederal open market committee\b|\bu\.?s\.? central bank\b|\bbanco central "
                                         r"(?:americano|dos eua|dos estados unidos)\b"),
    "OCC": (r"\bOCC\b", r"\bcomptroller of the currency\b"),
    "FDIC": (r"\bFDIC\b", r"\bfederal deposit insurance corp"),
    "FINRA": (r"\bFINRA\b|\bFinra\b", r"\bfinancial industry regulatory authority\b"),
    "CFPB": (r"\bCFPB\b", r"\bconsumer financial protection bureau\b"),
    "UST": (None, r"\b(?:treasury (?:department|secretary|dept)|department of the treasury|departamento do tesouro|"
                  r"tesouro (?:americano|dos eua))\b|\btreasury (?:sanctions|targets|designates|proposes|finali[sz]es|"
                  r"issues|imposes)\b"),
    "OFAC": (r"\bOFAC\b", r"\boffice of foreign assets control\b"),
    "FINCEN": (r"\bFinCEN\b|\bFINCEN\b", r"\bfinancial crimes enforcement network\b"),
    "FTC": (r"\bFTC\b", r"\bfederal trade commission\b"),
    "DOJ": (None, r"\b(?:justice department|department of justice|doj)(?:'s)? antitrust\b|\bantitrust division\b"),
    "PCAOB": (r"\bPCAOB\b", r"\bpublic company accounting oversight board\b"),
    "FHFA": (r"\bFHFA\b", r"\bfederal housing finance agency\b"),
    "NCUA": (r"\bNCUA\b", r"\bnational credit union administration\b"),
    "IRS": (r"\bIRS\b", r"\binternal revenue service\b"),
    "FASB": (r"\bFASB\b", r"\bfinancial accounting standards board\b"),
    # Canada, Latin America
    "OSFI": (r"\bOSFI\b", r"\boffice of the superintendent of financial institutions\b"),
    "BOC": (r"\bBoC\b", r"\bbank of canada\b|\bcanada's central bank\b"),
    "CNBV": (r"\bCNBV\b", r"\bcomision nacional bancaria\b"),
    "BANXICO": (r"\bBanxico\b|\bBANXICO\b", r"\bbanco de mexico\b|\bmexico's central bank\b"),
    "CMF": (r"\bCMF\b", r"\bcomision para el mercado financiero\b"),
    "CNV": (r"\bCNV\b", r"\bcomision nacional de valores\b"),
    "BCRA": (r"\bBCRA\b", r"\bbanco central de la republica argentina\b"),
    # Brazil
    "CVM": (r"\bCVM\b", r"\bcomissao de valores mobiliarios\b"),
    "BCB": (r"\b(?:BCB|Bacen|BACEN|Copom|COPOM)\b", r"\bbrazil(?:'s|ian) central bank\b|\bbanco central(?: do brasil)?\b(?! (?:europeu|europeo|americano|"
                                                   r"dos eua|dos estados unidos|da china|chines|do japao|japones|"
                                                   r"ingles|da inglaterra|da argentina|do chile|do mexico|de la "
                                                   r"republica|da india|da russia|da turquia|suico))|\bcopom\b|"
                                                   r"\bcomite de politica monetaria\b"),
    "CMN": (r"\bCMN\b", r"\bconselho monetario nacional\b"),
    "SUSEP": (r"\bSusep\b|\bSUSEP\b", r"\bsuperintendencia de seguros privados\b"),
    "PREVIC": (r"\bPrevic\b|\bPREVIC\b", None),
    "RFB": (None, r"\breceita federal\b"),
    "CADE": (r"\bCade\b|\bCADE\b", r"\bconselho administrativo de defesa economica\b"),
    "COAF": (r"\bCoaf\b|\bCOAF\b", r"\bconselho de controle de atividades financeiras\b"),
    "ANBIMA": (r"\bAnbima\b|\bANBIMA\b", None),
    "B3": (r"\bB3\b", None),
    "MF": (None, r"\bministerio da fazenda\b"),
    "CAM": (None, r"\bcamara dos deputados\b|\bcamara (?:aprova|rejeita|vota|conclui|analisa|adia|derruba|mantem)\b|"
                  r"\bplenario da camara\b"),
    "SEN": (None, r"\bsenado federal\b|\bsenado (?:aprova|rejeita|vota|conclui|analisa|adia|derruba|mantem)\b|"
                  r"\bplenario do senado\b|\bcae do senado\b"),
    "ANPD": (r"\bANPD\b", r"\bautoridade nacional de protecao de dados\b"),
    "ANEEL": (r"\bAneel\b|\bANEEL\b", None),
    "ANP": (r"\bANP\b", None),
    "ANATEL": (r"\bAnatel\b|\bANATEL\b", None),
    "ANS": (r"\bANS\b", r"\bagencia nacional de saude suplementar\b"),
    # European Union
    "EC": (None, r"\beuropean commission\b|\bcomissao europeia\b|\bcomision europea\b|\bbrussels (?:fines|proposes|"
                 r"unveils|opens|launches|targets|probes|adopts)\b"),
    "ESMA": (r"\bESMA\b|\bEsma\b", r"\beuropean securities and markets authority\b"),
    "EBA": (r"\bEBA\b", r"\beuropean banking authority\b"),
    "EIOPA": (r"\bEIOPA\b|\bEiopa\b", None),
    "ECB": (r"\bECB\b|\bBCE\b", r"\beuropean central bank\b|\beuro ?zone central bank\b|\bbanco central europeu\b|"
                                       r"\bbanco central europeo\b"),
    "SSM": (r"\bSSM\b", r"\bsingle supervisory mechanism\b|\becb banking supervision\b"),
    "SRB": (r"\bSRB\b", r"\bsingle resolution board\b"),
    "EP": (r"\bMEPs?\b", r"\beuropean parliament\b|\bparlamento europeu\b|\bparlamento europeo\b"),
    # United Kingdom, Switzerland
    "FCA": (r"\bFCA\b", r"\bfinancial conduct authority\b"),
    "PRA": (r"\bPRA\b", r"\bprudential regulation authority\b"),
    "BOE": (r"\bBoE\b|\bBOE\b", r"\bbank of england\b|\b(?:britain's|uk) central bank\b|\bbanco da inglaterra\b"),
    "HMT": (None, r"\bhm treasury\b|\b(?:his|her) majesty's treasury\b|\bchancellor of the exchequer\b"),
    "CMA": (r"\bCMA\b", r"\bcompetition and markets authority\b"),
    "OFSI": (r"\bOFSI\b", r"\boffice of financial sanctions implementation\b"),
    "TPR": (None, r"\bthe pensions regulator\b"),
    "OFGEM": (r"\bOfgem\b", None),
    "OFCOM": (r"\bOfcom\b", None),
    "OFWAT": (r"\bOfwat\b", None),
    "FINMA": (r"\bFINMA\b|\bFinma\b", None),
    "SNB": (r"\bSNB\b", r"\bswiss national bank\b|\bswiss central bank\b"),
    # Asia-Pacific
    "MAS": (r"\bMAS\b", r"\bmonetary authority of singapore\b"),
    "HKMA": (r"\bHKMA\b", r"\bhong kong monetary authority\b"),
    "SFC": (r"\bSFC\b", r"\bsecurities and futures commission\b"),
    "ASIC": (r"\bASIC\b", r"\baustralian securities and investments commission\b"),
    "APRA": (r"\bAPRA\b", r"\baustralian prudential regulation authority\b"),
    "RBA": (r"\bRBA\b", r"\breserve bank of australia\b|\baustralia's central bank\b"),
    "RBNZ": (r"\bRBNZ\b", r"\breserve bank of new zealand\b"),
    "JFSA": (r"\bJFSA\b", r"\bjapan(?:'s|ese)? (?:financial services agency|fsa)\b|\bfinancial services agency\b"),
    "BOJ": (r"\bBOJ\b|\bBoJ\b", r"\bbank of japan\b|\bjapan's central bank\b|\bbanco do japao\b"),
    "RBI": (r"\bRBI\b", r"\breserve bank of india\b|\bindia(?:'s|n) central bank\b"),
    "SEBI": (r"\bSEBI\b|\bSebi\b", r"\bsecurities and exchange board of india\b"),
    "PBOC": (r"\bPBOC\b|\bPBoC\b", r"\bpeople's bank of china\b|\bchin(?:a's|ese) central bank\b|\bbanco central "
                                         r"(?:da china|chines)\b"),
    "CSRC": (r"\bCSRC\b", r"\bchina securities regulatory commission\b"),
    "NFRA": (r"\bNFRA\b", r"\bnational financial regulatory administration\b"),
    "FSC": (r"\bFSC\b", r"\bfinancial services commission\b"),
    "BNM": (None, r"\bbank negara\b"),
    # Global standard setters
    "BIS": (r"\bBIS\b", r"\bbank for international settlements\b"),
    "BCBS": (r"\bBCBS\b", r"\bbasel committee\b|\bcomite de basileia\b"),
    "FSB": (r"(?<!Russia's )(?<!Russian )\bFSB\b", r"\bfinancial stability board\b"),
    "IOSCO": (r"\bIOSCO\b|\bIosco\b", None),
    "IFRS": (r"\bIASB\b|\bISSB\b", r"\bifrs foundation\b|\binternational accounting standards board\b"),
    "IMF": (r"\bIMF\b|\bFMI\b", r"\binternational monetary fund\b|\bfundo monetario internacional\b|\bfondo monetario "
                               r"internacional\b"),
    "FATF": (r"\bFATF\b|\bGAFI\b", r"\bfinancial action task force\b"),
    "IAIS": (r"\bIAIS\b", None),
    "OECD": (r"\bOECD\b|\bOCDE\b", None),
    "CPMI": (r"\bCPMI\b", None),
}
# Acronyms that are ordinary words in an all-capitals headline (MAS = "but" in Portuguese, PRA, FED, ANS…).
_AMBIGUOUS = {"MAS", "PRA", "FED", "ANS", "BOE", "CNV", "CMF", "FSC", "BIS", "EP", "ANP", "CADE", "BCE", "FMI", "B3"}

# Regulatory vocabulary of press stories, folded. strong: unambiguous regulation words (enough with no regulator
# named); normal: regulation words that also occur elsewhere; weak: context words that only add to other evidence.
TERMS: dict[str, tuple[str, ...]] = {
    "strong": (
        r"\bregulat(?:or|ors|ory|ion|ions|ing|e|es|ed)\b",
        r"\brule-?making\b|\b(?:final|proposed|new|draft|tougher|stricter|looser) rules?\b|\brule (?:changes?|proposals?)\b",
        r"\bwatchdogs?\b",
        r"\bsupervisory\b|\bprudential\b",
        r"\bconsultation (?:papers?|periods?|on|responses?)\b|\bpublic consultation\b|\bconsults on\b|\bcomment period\b|"
        r"\bseeks? (?:public )?comments?\b",
        r"\blegislation\b|\blegislative\b|\blawmakers\b|\blegislators\b",
        r"\bantitrust\b|\bcompetition (?:watchdog|regulator|authority|probe|law|investigation)\b",
        r"\benforcement (?:actions?|division|cases?|orders?)\b",
        r"\bcapital (?:requirements?|rules|buffers?|surcharges?)\b|\bbasel (?:iii|3|endgame|rules|committee)\b",
        r"\bsanctions? (?:package|regime|list|designations?)\b",
        r"\bexecutive order\b",
        r"\bsigned into law\b|\bsigns? (?:the |a )?(?:\w+ )?bill\b|\broyal assent\b|\bpass(?:es|ed)? (?:the |a )?"
        r"(?:\w+ )?bill\b|\bbill (?:passes|clears|advances)\b",
        r"\b(?:ai|eu ai|digital markets|digital services|genius|clarity|stablecoin|banking|securities|dodd-frank|"
        r"corporate transparency|payment services) act\b|\bmica\b|\bmifid\b|\bdodd-frank\b",
        r"\b(?:eu|european union|brussels) (?:agrees?|adopts?|proposes?|unveils?|approves?|delays?|fines?|bans?|"
        r"targets?|launches|opens|probes?|tightens|eases)\b",
        r"\b(?:senate banking committee|house financial services committee)\b",
        r"\bregula(?:cao|coes|mentacao|menta|mentar|mentada|mentado|torio|toria|torios|torias|dor|dores|dora|doras)\b",
        r"\bnormativ(?:o|a|os|as)\b|\binstrucao normativa\b|\bresolucao (?:cvm|cmn|bcb|conjunta|cnsp|susep)\b",
        r"\bconsultas? publicas?\b|\baudiencias? publicas?\b|\bmarco (?:legal|regulatorio)\b",
        r"\bprojeto de lei\b|\bmedida provisoria\b|\bpl \d+/\d{2,4}\b|\bpec\b",
        r"\bsanciona(?:da|do|r)?\b|\bsancionou\b|\bcamara aprova\b|\bsenado aprova\b",
        r"\bsupervisao (?:bancaria|prudencial)\b|\bprudencial\b",
    ),
    "normal": (
        r"(?<!judge )(?<!court )(?<!jury )(?<!justice )\brules?\b(?! out)",
        r"\bproposals?\b|\bproposes\b|\bproposed\b",
        r"(?<!raises )(?<!raised )(?<!cuts )(?<!lowers )(?<!full-year )(?<!annual )(?<!revenue )(?<!earnings )"
        r"(?<!profit )(?<!sales )(?<!forward )\bguidance\b",
        r"\bguidelines\b|\bsupervision\b|\boversight\b|\bcompliance\b",
        r"(?<!just )(?<!very )(?<!so )\bfines?\b(?!-| print| wine| arts?| dining| line| tun)|\bfined\b|"
        r"\bpenalt(?:y|ies)\b(?! kick| shootout| shoot-out| area| spot)",
        r"\binsider (?:trading|dealing)\b|\bmarket (?:manipulation|abuse)\b|\b(?:securities|accounting) fraud\b|"
        r"\bponzi\b|\bwhistleblower\b",
        r"\bprobes?\b|\bprobing\b|\bprobed\b|\bcrackdown\b|\bcracks down\b",
        r"\bbans?\b|\bbanned\b|\bbanning\b",
        r"(?<!treasury )(?<!t-)\bbills?\b(?! gates| ackman| gross| clinton| hwang| auction)",
        r"\bsanctions?\b|\bsanctioned\b",
        r"\blicen[cs]es? (?:revoked|suspended)\b|\brevokes? (?:its |the )?licen[cs]e\b",
        r"\bsettles? (?:with|charges|allegations|probe)\b|\bsettlement with\b|\bagrees? to pay\b",
        r"\bcharges?\b|\bcharged\b",
        r"\bdisclosure (?:rules|requirements|regime)\b|\breporting requirements\b",
        r"\brate (?:decision|cut|cuts|hike|hikes)\b|\b(?:holds|keeps|cuts|raises|lowers|leaves) (?:\w+ )?(?:interest )?"
        r"rates?\b|\binterest rates? (?:decision|unchanged|steady|on hold)\b|\bpolicy rate\b|\bmonetary policy\b",
        r"\bcopom\b|\bselic\b|\bfomc\b|\breserve requirements?\b",
        r"\bdecree\b|\bdecreto\b|\bexemptions?\b|\bwaivers?\b|\bno-action\b",
        r"\bbasel\b|\bsolvency ii\b|\bemir\b|\bstress tests?\b|\bbank capital\b",
        r"\bmoney laundering\b|\banti-money laundering\b|\baml\b",
        r"\bregras?\b|\bnormas?\b|\bresolucao\b|\bmulta(?:s|da|do|das|dos)?\b|\bmultou\b|\bpunic(?:ao|oes)\b|\bpune\b|"
        r"\bpunid[oa]\b|\bsanc(?:ao|oes)\b|\bproib(?:e|ir|icao|ida|ido)\b|\bveta\b|\bveto\b|\bportaria\b|\blei\b|"
        r"\bfiscalizacao\b|\bsupervisao\b|\bautoriza(?:cao)?\b|\bnovas? regras?\b|\bnovas normas\b",
    ),
    "weak": (
        r"\bapprov(?:al|es|ed)\b|\baprova(?:da|do|cao)?\b",
        r"\blaw\b(?! firm| school| enforcement)",
        r"\binvestigat(?:ion|es|ing)\b|\binquiry\b|\binvestiga(?:cao)?\b",
        r"\blawsuit\b|\bsues\b|\bsued\b",
        r"\btariffs?\b|\bmandate[sd]?\b|\bloopholes?\b",
        r"\bcongress\b|\bsenate\b|\bparliament\b|\bcongresso\b|\bcamara\b|\bsenado\b",
        r"\binflation\b|\binterest rates?\b|\binflacao\b|\bjuros\b",
        r"\bconsulta\b|\bparecer\b",
        r"\bwarns?\b|\bwarnings?\b|\balerts?\b|\balerta\b|\badverte\b",
    ),
}
TERM_WEIGHTS = {"strong": S, "normal": N, "weak": W}
PRESS_THRESHOLD = 4.0
PRESS_REG_TITLE, PRESS_REG_LEAD = 3.0, 1.0   # points per regulator named (at most 2 counted per field)
PRESS_LEAD_CAP = 4.0                         # most points the lead's terms add
PRESS_WRAP_PENALTY = 4.0

_VETO = {
    "sport": r"\b(?:football|futebol|soccer|basketball|baseball|nfl|nba|mlb|nhl|ncaa|wnba|quarterback|touchdowns?|"
             r"playoffs?|world cup|copa do mundo|olympics?|olimpiad[ao]s?|olimpicos?|grand prix|formula (?:1|one|um)|"
             r"f1|tennis|tenis|golf|cricket|rugby|brasileirao|libertadores|champions league|premier league|la liga|"
             r"campeonato|torcida|torcedores|stadium|estadio|goalkeeper|goleiro|striker|atacante|super bowl|wimbledon|"
             r"ufc|boxing|boxe|athletes?|atletas?|nascar|e-?sports|transfer window|janela de transferencias|selecao "
             r"brasileira|head coach|treinador|hat-trick|semifinals?|quarterfinals?|match-fixing|penalty (?:kick|"
             r"shootout)|penalti|gols?|sec championship|college football)\b",
    "celebrity": r"\b(?:celebrit(?:y|ies)|celebridades?|famosos?|actor|actress|ator|atriz|singer|cantor(?:a)?|rapper|"
                 r"hollywood|oscars?|grammys?|emmys?|bbb\d*|big brother|reality show|novela|red carpet|tapete "
                 r"vermelho|met gala|royal family|familia real|prince harry|meghan|kardashians?|taylor swift|"
                 r"beyonce|wedding|casamento|divorce|divorcio|pregnan(?:t|cy)|gravida|namorad[oa]|horoscope|horoscopo|"
                 r"mega-sena|lottery|loteria)\b",
    "crime": r"\b(?:murder(?:ed|s)?|homicid(?:e|io)s?|assassinat(?:o|ed|ion)|killed|killing|shooting|shot dead|"
             r"tiroteio|baleado|stabb(?:ed|ing)|esfaqueado|rape|estupro|kidnap(?:ped|ping)?|sequestro|sequestrad[oa]|"
             r"robbery|roubo|assalto|assaltante|burglary|carjacking|drug (?:trafficking|cartel|bust)|trafico de "
             r"drogas|traficantes?|faccao|milicia(?:nos)?|gang(?:s|ster|sters)?|comando vermelho|prison (?:escape|"
             r"riot)|fuga de presos|presidio|death penalty|pena de morte|serial killer|terror attack|atentado|police "
             r"(?:shooting|chase|raid)|operacao policial|policia (?:militar|civil) (?:prende|mata)|mandados? de "
             r"(?:prisao|busca)|deflagra(?:m)? operacao|preso em flagrante|prisao em flagrante|feminicidio|chacina|"
             r"massacre)\b",
}
_VETO_RX = {k: re.compile(v) for k, v in _VETO.items()}
_COURT = re.compile(r"\b(?:courts?|judges?|jury|juries|trial|verdict|lawsuits?|sues|sued|suing|appeals court|supreme "
                    r"court|tribunal|tribunais|juiz|juiza|juizes|desembargador|stf|stj|tst|tse|trf\d?|julgamento|"
                    r"julga|liminar|acao judicial|processo judicial|class action|acao coletiva|indictment|indicted|"
                    r"pleads? (?:guilty|not guilty)|convicted|sentenced|condenad[oa]|absolvid[oa])\b")
_WRAP = re.compile(r"^(?:stocks?|shares|equities|wall street|s&p 500|nasdaq|dow|ftse|dax|nikkei|ibovespa|bolsa|dolar|"
                   r"dollar|euro|yen|bitcoin|ether|treasur(?:y|ies)|bonds?|yields?|oil|gold|futures|global markets|"
                   r"european shares|asian shares|markets?)\b.{0,60}\b(?:rise|rises|rose|fall|falls|fell|gain|gains|"
                   r"gained|drop|drops|dropped|slip|slips|slipped|climb|climbs|rally|rallies|surge|surges|slide|"
                   r"slides|tumble|tumbles|edge|edges|jump|jumps|sobe|sobem|cai|caem|recua|recuam|avanca|avancam|"
                   r"fecha|fecham|dispara|despenca)\b")
_FILING = re.compile(r"\b(?:according to (?:a |an )?(?:regulatory |securities |sec )?filings?|(?:regulatory|securities|"
                     r"sec|exchange|stock exchange) filings?|filings? with the (?:sec|securities and exchange commission|"
                     r"cvm)|filed with the (?:sec|securities and exchange commission|cvm)|told the sec|form (?:4|8-k|"
                     r"10-k|10-q|13f|s-1|f-1)|fato relevante|comunicado ao mercado|documento enviado a cvm|"
                     r"comunicado a cvm|files? (?:confidentially )?for (?:an? |a u\.s\. )?ipo)\b")
_FILING_RAW = re.compile(r"\b(?:SEC|CVM) filings?\b|(?:with|to) the (?:SEC|CVM)\b")
_PT_HINT = re.compile(r"\b(?:de|do|da|dos|das|em|para|com|que|nao|sobre|pela|pelo|apos|ate|e|o|a|os|as)\b")
_EN_HINT = re.compile(r"\b(?:the|of|and|to|in|for|on|with|by|as)\b")

_REG_ACR = {c: re.compile(a) for c, (a, _) in REGULATORS.items() if a}
_REG_NAME = {c: re.compile(n) for c, (_, n) in REGULATORS.items() if n}
_TERM_RX = [(kind, re.compile(rx)) for kind, rxs in TERMS.items() for rx in rxs]
_BC = re.compile(r"\bBC\b")


def _caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 12 and sum(c.isupper() for c in letters) >= 0.7 * len(letters)


def regulators_in(text: str | None) -> list[str]:
    """Regulator codes named in a raw text (title or lead), in REGULATORS order."""
    raw = _FILING_RAW.sub(" ", text or "")
    folded = _FILING.sub(" ", fold(raw))
    caps = _caps(raw)
    out = []
    for code in REGULATORS:
        acr, name = _REG_ACR.get(code), _REG_NAME.get(code)
        if acr and not (caps and code in _AMBIGUOUS) and acr.search(raw):
            out.append(code)
        elif name and name.search(folded):
            out.append(code)
    if "BCB" not in out and _BC.search(raw) and not caps:
        f = fold(raw)
        if len(_PT_HINT.findall(f)) > len(_EN_HINT.findall(f)):
            out.append("BCB")
    return out


def _terms(folded: str) -> list[tuple[str, int]]:
    """(kind, index) of each distinct TERMS regex found."""
    return [(kind, i) for i, (kind, rx) in enumerate(_TERM_RX) if rx.search(folded)]


def press_match(title: str, summary: str | None = None) -> dict | None:
    """{score, regulators, areas} of a press story about regulation, or None. Needs a regulatory term (TERMS) and
    either a regulator named or a strong term; title evidence weighs x3, the lead x1; sport, celebrity and violent
    crime headlines never pass, nor court stories that name no regulator; market wraps lose PRESS_WRAP_PENALTY."""
    title = title or ""
    summary = summary or ""
    t, s = fold(title), fold(summary)
    for rx in _VETO_RX.values():
        if rx.search(t):
            return None
    regs_t = regulators_in(title)
    regs_s = [c for c in regulators_in(summary) if c not in regs_t]
    if not regs_t and any(_VETO_RX[k].search(s) for k in ("sport", "crime")):
        return None
    t_clean, s_clean = _FILING.sub(" ", t), _FILING.sub(" ", s)
    hits_t = _terms(t_clean)
    hits_s = [h for h in _terms(s_clean) if h not in hits_t]
    if not hits_t and not hits_s:
        return None
    strong = any(k == "strong" for k, _ in hits_t + hits_s)
    regs = regs_t + regs_s
    if not regs and not strong:
        return None
    if not regs and _COURT.search(t) and not any(k == "strong" for k, _ in hits_t):
        return None                                     # court story with no regulator and no strong title term
    score = PRESS_REG_TITLE * min(2, len(regs_t)) + PRESS_REG_LEAD * min(2, len(regs_s))
    score += sum(TITLE_FACTOR * TERM_WEIGHTS[k] for k, _ in hits_t)
    score += min(PRESS_LEAD_CAP, sum(LEAD_FACTOR * TERM_WEIGHTS[k] for k, _ in hits_s))
    if _WRAP.search(t) and not any(k == "strong" for k, _ in hits_t):
        score -= PRESS_WRAP_PENALTY
    if score < PRESS_THRESHOLD:
        return None
    areas = _pick_areas(_area_scores(title, summary), regs)
    return {"score": round(score, 2), "regulators": regs, "areas": areas}


# ------------------------------------------------------------------ vocabularies for /api/regs/meta

def vocab() -> dict:
    """Labels of the screen: regions and jurisdictions (sources/regulatory_feeds), types, areas, stages; [pt, en]."""
    from .sources import regulatory_feeds as R
    return {
        "regions": {r: list(R.REGION_LABELS[r]) for r in R.REGIONS},
        "jurisdictions": {c: {"label": [pt, en], "region": reg} for c, (pt, en, reg) in R.JURISDICTIONS.items()},
        "types": {k: list(v) for k, v in TYPE_LABELS.items()},
        "areas": {k: list(v) for k, v in AREA_LABELS.items()},
        "stages": {k: list(v) for k, v in STAGE_LABELS.items()},
    }
