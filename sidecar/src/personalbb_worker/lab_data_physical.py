"""Physical data: auditable corridor joins, facility shocks and time-varying ANP working interests."""

from __future__ import annotations

import calendar
import csv
import io
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .lab_data_common import day, decimal_br, effective, field, flag, month, number, rows, text, unique
from .sources import anp_prod


def _tonnes(row, name):
    # SIADE aggregates integer units, using a dot to separate thousands. Never infer a fraction.
    raw = field(row, name)
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:\.\d{3})+)", raw) or len(raw) > 25:
        raise ValueError(f"{name}: esperado inteiro no formato da ANTT")
    return int(raw.replace(".", ""))


def _month_end(period):
    yy, mm = map(int, period.split("-"))
    return date(yy, mm, calendar.monthrange(yy, mm)[1])


_SIADE = ("Mes_Ano", "Ferrovia", "Mercadoria_ANTT", "Estacao_Origem", "UF_Origem", "Estacao_Destino",
          "UF_Destino", "TU", "TKU")


def _csv_text(data, field_name):
    s = text(data, field_name, 10_000_000).strip().lstrip("\ufeff")
    if "\ufffd" in s:
        # A Latin-1 file read as UTF-8 loses accents silently; refuse instead of mislabeling stations or cargo.
        raise ValueError(f"{field_name}: texto com caracteres corrompidos. Salve como UTF-8 ou use Importar")
    return s


def _siade(raw):
    """SIADE rows as dicts. Every row must have exactly the header's columns; never guess a shifted field."""
    reader = csv.reader(io.StringIO(raw), delimiter=";", strict=True)
    try:
        header = [h.strip() for h in next(reader, [])]
        missing = [c for c in _SIADE if c not in header]
        if missing:
            raise ValueError("antt_csv: faltam colunas SIADE " + ", ".join(missing))
        if len(set(header)) != len(header):
            raise ValueError("antt_csv: cabeçalho com colunas repetidas")
        out = []
        for values in reader:
            if not any(v.strip() for v in values):
                continue
            if len(values) != len(header):
                raise ValueError(f"antt_csv: linha {reader.line_num} com {len(values)} colunas, esperado {len(header)}")
            if len(out) >= 50000:
                raise ValueError("antt_csv: até 50.000 linhas. Filtre o arquivo antes")
            out.append(dict(zip(header, (v.strip() for v in values))))
    except csv.Error as exc:
        raise ValueError(f"antt_csv: CSV SIADE inválido na linha {reader.line_num}") from exc
    if not out:
        raise ValueError("antt_csv: arquivo sem linhas de produção")
    return out


def _network(rows_data):
    result = defaultdict(list)
    for r in rows_data:
        result[field(r, "asset")].append(r)
    return result


def corridors(data):
    """Monthly, route-preserving bridge. No attempt to identify cargo from positions."""
    cutoff = day(data, "asof")
    start = day(data, "rail_known") if data.get("rail_known") else None
    raw = _csv_text(data, "antt_csv")
    if raw:
        rail = _siade(raw)
    else:
        rail = rows(data, "rail", required=True)
    timelines = _network(rows(data, "ownership", limit=3000))
    # Aggregate by facility first, then link only over the dates fully covered by the evidence.
    owner_cache = {}

    def owner(asset, period):
        key = (asset, period)
        if key not in owner_cache:
            aligned = [r for r in timelines.get(asset, []) if effective(r, _month_end(period), cutoff)
                       and day(r, "from") <= date.fromisoformat(period + "-01")]
            if len(aligned) > 1:
                raise ValueError(f"ownership: controle ambíguo em {asset}, {period}")
            owner_cache[key] = ((field(aligned[0], "company"), field(aligned[0], "evidence"))
                                if aligned and flag(aligned[0], "confirmed") else (None, None))
        return owner_cache[key]

    def included(key, value):
        return data.get(key) in (None, "", value)

    totals, routes, seen = {}, [], set()
    excluded = 0
    for r in rail:
        period = month(r, "Mes_Ano")
        line, cargo = field(r, "Ferrovia"), field(r, "Mercadoria_ANTT")
        origin = field(r, "Estacao_Origem") + "/" + field(r, "UF_Origem")
        dest = field(r, "Estacao_Destino") + "/" + field(r, "UF_Destino")
        if not (included("railway", line) and included("cargo", cargo) and included("origin", origin)
                and included("destination", dest)):
            continue
        known = day(r, "known") if r.get("known") else start
        if not known:
            raise ValueError("rail_known: informe a data de disponibilidade do arquivo")
        if known > cutoff or _month_end(period) > cutoff:
            excluded += 1
            continue
        key = (period, line, cargo, origin, dest)
        if key in seen:
            raise ValueError(f"antt_csv: linha SIADE repetida {' · '.join(key)}")
        seen.add(key)
        tu, tku = _tonnes(r, "TU"), _tonnes(r, "TKU")
        company, proof = owner(line, period)
        routes.append(dict(month=period, railway=line, cargo=cargo, origin=origin, destination=dest,
                           tu=tu, tku=tku, known=known.isoformat(), company=company, evidence=proof))
        summary = totals.setdefault((period, line), dict(month=period, railway=line, company=company,
                                                        tu=0, tku=0, rows=0))
        summary["tu"] += tu
        summary["tku"] += tku
        summary["rows"] += 1
    for t in totals.values():
        t["average_km"] = t["tku"] / t["tu"] if t["tu"] else None

    # Explicit cargo/terminal mappings only. Port, customs and rail remain different measures.
    mapping = _network(rows(data, "corridors", limit=3000))
    streams, match_cache = {}, {}
    for rec in routes:
        cache_key = (rec["railway"], rec["month"], rec["cargo"], rec["destination"], rec["origin"])
        if cache_key not in match_cache:
            eligible = [link for link in mapping.get(rec["railway"], [])
                        if field(link, "cargo") == rec["cargo"]
                        and field(link, "destination") == rec["destination"]
                        and link.get("origin", rec["origin"]) in ("", rec["origin"])
                        and effective(link, _month_end(rec["month"]), cutoff)
                        and day(link, "from") <= date.fromisoformat(rec["month"] + "-01")]
            if len(eligible) > 1:
                raise ValueError("corridors: a mesma rota não pode entrar em dois corredores")
            match_cache[cache_key] = eligible[0] if eligible else None
        link = match_cache[cache_key]
        if not link:
            continue
        corridor = field(link, "corridor")
        rec.update(corridor=corridor, mapping_source=field(link, "evidence"))
        k = (rec["month"], corridor, rec["cargo"])
        matched = streams.setdefault(k, dict(month=k[0], corridor=k[1], cargo=k[2], tku=0, tu=0,
                                            port_t=None, export_t=None, reported_tku=None, gap_tku=None))
        matched["tku"] += rec["tku"]
        matched["tu"] += rec["tu"]
        matched["rail_known"] = max(matched.get("rail_known", ""), rec["known"])
    evidence = []
    for name in ("port_t", "export_t", "reported_tku"):
        external = set()
        for r in rows(data, name):
            k = (month(r), field(r, "corridor"), field(r, "cargo"))
            known = day(r, "known")
            if known > cutoff or _month_end(k[0]) > cutoff:
                excluded += 1
                continue
            facility = field(r, "asset")
            if (*k, facility) in external or (name == "reported_tku" and k in external):
                raise ValueError(f"{name}: valor repetido para o mesmo mês, corredor e carga")
            external.add((*k, facility))
            external.add(k)
            value = number(r, "value", lo=0)
            company, proof = owner(facility, k[0])
            evidence.append(dict(month=k[0], corridor=k[1], cargo=k[2], asset=facility, dataset=name,
                                 company=company, evidence=proof, value=value, known=known.isoformat(),
                                 source=field(r, "source"), matched=k in streams))
            if k in streams:
                line = streams[k]
                line[name] = (line[name] or 0) + value
                if name == "reported_tku":
                    line["gap_tku"] = line["tku"] - value
                    line["lead_days"] = (known - day(line, "rail_known")).days
                    line["status"] = "explicativa" if line["lead_days"] <= 0 else "antecedente"
    return {"networks": list(totals.values()), "comparison": list(streams.values()),
            "external": evidence, "rail_routes": routes, "excluded": excluded,
            "interpretation": "TU e TKU somadas pelas linhas da ANTT. Toneladas portuárias e de exportação "
                              "são recortes independentes. Um controlador só aparece com vínculo confirmado."}


def physical_exposure(data):
    """Bound disruption in disjoint service groups. Duplicate paths in one group are not additive."""
    at, cutoff = day(data, "date"), day(data, "asof")
    shocks = {}
    for r in rows(data, "shocks", required=True):
        unique(shocks, field(r, "asset"), number(r, "outage", lo=0, hi=1))
    path_rows, unconfirmed = [], []
    groups = defaultdict(list)
    seen = {}
    inactive, linked = 0, set()
    for r in rows(data, "links", required=True):
        if not effective(r, at, cutoff):
            inactive += 1
            continue
        firm, asset, service = field(r, "company"), field(r, "asset"), field(r, "service")
        key = (firm, service, asset)
        unique(seen, key, r)
        share = number(r, "stake", lo=0, hi=1)
        exposure = number(r, "exposure", lo=0, hi=1)
        linked.add(asset)
        outage = shocks.get(asset, 0)
        substitute = number(r, "substitute", 0, lo=0, hi=1)
        dependency = number(r, "dependency", lo=0, hi=1) if r.get("dependency") not in ("", None) else None
        cap = share * exposure * outage * (1 - substitute)
        item = dict(company=firm, service=service, asset=asset, stake=share, exposure=exposure,
                    dependency=dependency, outage=outage, substitute=substitute, evidence=field(r, "evidence"),
                    valid_from=r["from"], until=r.get("until"), known=r["known"],
                    low=0 if dependency is None else dependency * cap,
                    high=cap if dependency is None else dependency * cap)
        for coord, bound in (("lat", 90), ("lon", 180)):
            if r.get(coord) not in (None, ""):
                item[coord] = number(r, coord, lo=-bound, hi=bound)
        if not flag(r, "confirmed"):
            unconfirmed.append(item)
            continue
        groups[(firm, service)].append(item)
        path_rows.append(item)
    result, services = defaultdict(list), []
    for (firm, service), paths in groups.items():
        # Nodes in one process can affect the same production. Union bounds on the affected fractions.
        exposure = max(x["exposure"] for x in paths)
        if any(x["exposure"] != exposure for x in paths):
            raise ValueError("exposure: elos do mesmo serviço devem ter a mesma exposição")
        low = max(x["low"] for x in paths)
        high = min(exposure, sum(x["high"] for x in paths))
        item = dict(company=firm, service=service, exposure=exposure, low=low, high=high,
                    estimate="ponto" if all(x["dependency"] is not None for x in paths) else "faixa",
                    affected=sum(x["high"] > 0 for x in paths), count=len(paths))
        services.append(item)
        result[firm].append(item)
    companies = []
    for firm, segments in result.items():
        known = sum(x["exposure"] for x in segments)
        if known > 1 + 1e-10:
            raise ValueError("exposure: serviços distintos de uma empresa devem somar até 100%")
        low = sum(x["low"] for x in segments)
        high = sum(x["high"] for x in segments)
        companies.append(dict(company=firm, represented=known, low=low, high=high,
                              estimate="ponto" if all(x["estimate"] == "ponto" for x in segments) else "faixa",
                              largest_service=max(x["exposure"] for x in segments),
                              most_exposed=max(segments, key=lambda x: x["high"])["service"]))
    return {"companies": companies, "services": services, "links": path_rows, "unconfirmed": unconfirmed,
            "links_not_in_force": inactive, "shocks_without_link": ", ".join(sorted(set(shocks) - linked)),
            "interpretation": "Fração da atividade da empresa afetada, como intervalo entre low e high. Sem dependência "
                              "informada o resultado é faixa, não perda estimada. Elos do mesmo serviço não se somam "
                              "além da exposição do serviço. Vínculos não confirmados ficam fora dos totais."}


def _anp(raw):
    """ANP production-by-well CSV summed by month and field. Unreadable numbers stop the import with the line
    number; empty cells count as zero and are reported in blank_cells."""
    reader = csv.reader(io.StringIO(raw), delimiter=";" if raw.split("\n", 1)[0].count(";") else ",", strict=True)
    try:
        header = [h.strip().strip("[]").strip().lower() for h in next(reader, [])]

        def column(*names, exclude=()):
            return next((i for i, h in enumerate(header) if any(n in h for n in names)
                         and not any(x in h for x in exclude)), None)

        i_month, i_field = column("mês/ano", "mes/ano"), next((i for i, h in enumerate(header) if h == "campo"), None)
        i_oil, i_cond = column("óleo", "oleo"), column("condensado")
        i_gas = [i for i in (column("gás associado", "gas associado", exclude=("não", "nao")),
                             column("não associado", "nao associado")) if i is not None]
        if i_month is None or i_field is None or i_oil is None:
            raise ValueError("anp_csv: faltam as colunas Mês/Ano, Campo e Óleo")
        totals, blanks = defaultdict(lambda: [Decimal(0), Decimal(0)]), 0
        for values in reader:
            if not any(v.strip() for v in values):
                continue
            line = reader.line_num
            if len(values) != len(header):
                raise ValueError(f"anp_csv: linha {line} com {len(values)} colunas, esperado {len(header)}")
            mm, _, yy = values[i_month].strip().partition("/")
            if not (mm.isdigit() and yy.isdigit() and len(yy) == 4 and 1 <= int(mm) <= 12):
                raise ValueError(f"anp_csv: linha {line} com Mês/Ano inválido")
            name = anp_prod._norm_field(values[i_field])
            if not name:
                raise ValueError(f"anp_csv: linha {line} sem campo")
            amounts = []
            for group in ([i_oil] + ([i_cond] if i_cond is not None else []), i_gas):
                total = Decimal(0)
                for i in group:
                    cell = values[i].strip().strip('"')
                    if not cell:
                        blanks += 1
                        continue
                    try:
                        total += decimal_br(cell, "valor")
                    except ValueError:
                        raise ValueError(f"anp_csv: linha {line}, coluna {header[i]}: número inválido") from None
                amounts.append(total)
            if min(amounts) < 0:
                raise ValueError(f"anp_csv: linha {line} com produção negativa")
            acc = totals[(f"{yy}-{int(mm):02d}", name)]
            acc[0] += amounts[0]
            acc[1] += amounts[1]
    except csv.Error as exc:
        raise ValueError(f"anp_csv: CSV inválido na linha {reader.line_num}") from exc
    if not totals:
        raise ValueError("anp_csv: arquivo sem produção")
    return {k: (float(o), float(g)) for k, (o, g) in totals.items()}, blanks


def _all_known(values):
    return sum(values) if values and None not in values else None


def oil(data):
    """Separate contemporaneous interests from the current-portfolio reconstruction. No backward fill."""
    cutoff = day(data, "asof")
    company = field(data, "company")
    history = defaultdict(list)
    for r in rows(data, "stakes", limit=10000):
        if field(r, "company") == company and day(r, "known") <= cutoff:
            history[anp_prod._norm_field(field(r, "field"))].append(r)
    starts = {}
    for name, changes in history.items():
        changes.sort(key=lambda item: day(item, "from"))
        starts[name] = [day(item, "from") for item in changes]
        for i, item in enumerate(changes):
            end = day(item, "until") if item.get("until") else None
            if end and end <= starts[name][i]:
                raise ValueError(f"stakes: vigência inválida em {name}")
            if i + 1 < len(changes) and (not end or starts[name][i + 1] < end):
                raise ValueError(f"stakes: participações simultâneas em {name}")

    def stake_at(name, start, last):
        """([record], status) for a stake covering start..last whole. A recorded end with nothing after it, through
        last, is a known exit (stake 0). Before the first record, or a change inside the period, is unknown."""
        i = bisect_right(starts.get(name, []), start) - 1
        if i < 0:
            return [], None
        value = history[name][i]
        if effective(value, last, cutoff):
            return [value], "vigente"
        end = day(value, "until") if value.get("until") else None
        following = starts[name][i + 1] if i + 1 < len(starts[name]) else None
        if end is not None and end <= start and (following is None or following > last):
            return [], "encerrada"
        return [], None

    current = day(data, "structure_date") if data.get("structure_date") else cutoff
    if current > cutoff:
        raise ValueError("structure_date: posterior a asof")
    raw = _csv_text(data, "anp_csv")
    blanks = 0
    if raw:
        known = day(data, "file_known").isoformat()
        aggregated, blanks = _anp(raw)
        production = [dict(month=m, field=f, oil_m3=o, gas_mm3=g, known=known)
                      for (m, f), (o, g) in sorted(aggregated.items())]
    else:
        production = rows(data, "production", required=True)
    details, series, seen = [], defaultdict(list), {}
    excluded = 0
    for r in production:
        m = month(r)
        start = date.fromisoformat(m + "-01")
        last = _month_end(m)
        if last > cutoff or day(r, "known") > cutoff:
            excluded += 1
            continue
        f = anp_prod._norm_field(field(r, "field"))
        unique(seen, (m, f), r)
        boe_day = ((number(r, "oil_m3", lo=0, hi=1e12) + number(r, "gas_mm3", lo=0, hi=1e12))
                   * anp_prod.BBL_PER_M3 / last.day)
        past, past_status = stake_at(f, start, last)
        today, today_status = stake_at(f, current, current)
        fraction = number(past[0], "stake", lo=0, hi=1) if past else 0.0 if past_status == "encerrada" else None
        comp = number(today[0], "stake", lo=0, hi=1) if today else 0.0 if today_status == "encerrada" else None
        operator = (flag(past[0], "operator") if past and past[0].get("operator") not in ("", None)
                    else False if past_status == "encerrada" else None)
        capacity = number(r, "capacity_boe_day", lo=1e-12) if r.get("capacity_boe_day") not in (None, "") else None
        offline = number(r, "offline_days", lo=0, hi=last.day) if r.get("offline_days") not in (None, "") else None
        online_capacity = capacity * (1 - offline / last.day) if capacity and offline is not None else None
        item = dict(month=m, field=f, known=r["known"], stake=fraction, current_stake=comp,
                    stake_status=past_status or "desconhecida",
                    source=field(past[0], "source") if past else None, operator=operator,
                    stake_known=past[0]["known"] if past else None,
                    valid_from=past[0]["from"] if past else None, until=past[0].get("until") if past else None,
                    current_source=field(today[0], "source") if today else None,
                    total=boe_day, operated=(boe_day if operator else 0) if operator is not None else None,
                    attributable=boe_day * fraction if fraction is not None else None,
                    comparable=boe_day * comp if comp is not None else None,
                    capacity_boe_day=capacity, offline_days=offline,
                    utilization=boe_day / online_capacity if online_capacity else None)
        details.append(item)
        series[m].append(item)
    reported = {}
    for r in rows(data, "reports"):
        if day(r, "known") <= cutoff and field(r, "company") == company:
            # Reconcile like with like: the scope (attributable or operated) and unit of the company figure.
            scope = str(r.get("scope") or "attributable")
            unit = str(r.get("unit") or "boe/d")
            if scope not in ("attributable", "operated") or unit not in _UNITS:
                raise ValueError("reports: scope attributable ou operated; unit boe/d ou mil boe/d")
            value = (number(r, "value" if "value" in r else "attributable_boe_day", lo=0, hi=1e12) * _UNITS[unit])
            unique(reported, month(r), (value, field(r, "source"), scope))
    totals = []
    for m, items in sorted(series.items()):
        metrics = {key: _all_known([r[key] for r in items]) for key in ("attributable", "operated", "comparable")}
        actual, source, scope = reported.get(m, (None, None, None))
        net = metrics[scope] if scope else None
        totals.append(dict(month=m, company=company, **metrics, reported=actual, report=source, report_scope=scope,
                           residual=net - actual if net is not None and actual is not None else None,
                           fields=len(items), missing_stakes=sum(r["stake"] is None for r in items),
                           historical="sim" if metrics["attributable"] is not None else "não"))
    return {"unit": "boe/d", "monthly": totals, "fields": details, "excluded": excluded, "blank_cells": blanks,
            "interpretation": "Atribuível usa a participação vigente em cada mês; sem ela, ou com troca dentro do mês, "
                              "o total histórico fica vazio. Operada soma 100% dos campos operados. Comparável aplica a "
                              "estrutura de structure_date a todos os meses e não é fato histórico. O resíduo contra o "
                              "RI cobre só os campos informados, no mesmo escopo e em boe/d."}


_UNITS = {"boe/d": 1.0, "mil boe/d": 1000.0}
