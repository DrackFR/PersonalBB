"""Read-only reconciliation by account, currency and stable document/ledger identifiers."""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import re
import zlib
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from . import pdftext
from .lab_data_common import day, decimal_br, field, rows, text

_COLUMNS = "id date account currency kind ticker qty price amount".split()
_ALIASES = {"COMPRA": "BUY", "VENDA": "SELL", "PROVENTO": "DIVIDEND", "DIVIDENDO": "DIVIDEND",
            "TAXA": "FEE", "SAQUE": "WITHDRAW", "APORTE": "DEPOSIT", "DESDOBRAMENTO": "SPLIT",
            "POSICAO": "POSITION", "CAIXA": "CASH"}
_KINDS = {"BUY", "SELL", "FEE", "DIVIDEND", "JCP", "DEPOSIT", "WITHDRAW", "SPLIT", "CASH", "POSITION"}
_ZERO = Decimal(0)
# Bounds for the PDF reader (pdftext inflates streams without a limit): the same object and stream scan it
# performs, done first with a byte budget, so a small file cannot expand into gigabytes or quadratic scans.
_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
_ENDOBJ = re.compile(rb"endobj")
_STREAM = re.compile(rb"stream\r?\n")
_CONTENTS = re.compile(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)")
_TOUNICODE = re.compile(rb"/ToUnicode\s+(\d+)\s+\d+\s+R")
_REF = re.compile(rb"(\d+)\s+\d+\s+R")
_PAGE = re.compile(rb"/Type\s*/Page(?![s\w])")
_MAX_OBJECTS = 20000
_MAX_INFLATED = 8 * 1024 * 1024


def _pdf_guard(raw):
    refuse = ValueError("PDF grande ou complexo demais para leitura local. Exporte o extrato em CSV.")
    ends = [m.start() for m in _ENDOBJ.finditer(raw)]
    found = list(_OBJ.finditer(raw))
    if len(found) > _MAX_OBJECTS:
        raise refuse
    bodies, sizes, budget, j = {}, {}, _MAX_INFLATED, 0
    for k, m in enumerate(found):
        start = m.end()
        while j < len(ends) and ends[j] < start:
            j += 1
        limit = found[k + 1].start() if k + 1 < len(found) else len(raw)
        if j >= len(ends) or ends[j] > limit:
            # Without its own endobj an object would make the reader rescan the rest of the file.
            raise refuse
        body = raw[start:ends[j]]
        stream = b""
        sm = _STREAM.search(body)
        if sm and b"endstream" in body[sm.end():]:
            head, data = body[:sm.start()], body[sm.end():body.rfind(b"endstream")]
            body = head
            if b"FlateDecode" in head:
                try:
                    stream = zlib.decompressobj().decompress(data, budget + 1)
                except zlib.error:
                    stream = b""
            elif b"/Filter" not in head:
                stream = data
            budget -= len(stream)
            if budget < 0:
                raise refuse
        number = int(m.group(1))
        bodies[number], sizes[number] = body, len(stream)
        if stream and re.search(rb"/Type\s*/ObjStm", body):
            bodies.setdefault(-number - 1, stream)  # page dictionaries may live inside object streams
    pages = [b for b in bodies.values() if _PAGE.search(b)]
    content = sum(sizes.get(int(n), 0) for b in pages for c in _CONTENTS.findall(b) for n in _REF.findall(c))
    content += sum(sizes.get(int(n), 0) for b in bodies.values() for n in _TOUNICODE.findall(b))
    if content > _MAX_INFLATED or len(pages) > 2000:
        raise refuse


def _extract(encoded):
    if not isinstance(encoded, str) or len(encoded) > 4 * 1024 * 1024:
        raise ValueError("Use um PDF local de até 3 MiB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Arquivo PDF inválido") from exc
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Arquivo não reconhecido como PDF")
    _pdf_guard(raw)
    try:
        lines = pdftext.lines(pdftext.extract(raw))
    except (ValueError, OverflowError, IndexError, TypeError, RecursionError) as exc:
        raise ValueError("PDF ilegível. Exporte uma tabela da corretora.") from exc
    if not lines:
        raise ValueError("PDF sem texto extraível. Use CSV em vez de um arquivo digitalizado.")
    return lines, hashlib.sha256(raw).hexdigest()


def _statement(data):
    pasted = text(data, "statement_text", 5_000_000)
    if data.get("pdf_base64") and pasted:
        raise ValueError("Escolha um PDF ou um texto por importação")
    digest = None
    if data.get("pdf_base64"):
        lines, digest = _extract(data["pdf_base64"])
    elif pasted:
        lines = pasted.splitlines()
        digest = hashlib.sha256(pasted.encode()).hexdigest()
    else:
        return rows(data, "statement", required=True), [], None
    columns = field(data, "columns").lower().split() if data.get("columns") else _COLUMNS
    if len(columns) != len(set(columns)) or not set(columns).issubset(_COLUMNS) or not {
            "id", "account", "currency", "date", "kind"}.issubset(columns):
        raise ValueError("columns deve informar id date account currency kind e os demais campos necessários")
    parsed, skipped = [], []
    for line_no, line in enumerate(lines, 1):
        line = line.lstrip("\ufeff").strip()
        if not line:
            continue
        if len(skipped) + len(parsed) >= 50000:
            raise ValueError("Extrato grande demais. Divida em arquivos de até 50.000 linhas.")
        try:
            parts = (next(csv.reader([line], delimiter=";", strict=True)) if ";" in line else line.split())
        except csv.Error:
            skipped.append({"line": line_no, "reason": "aspas ou separadores inválidos"})
            continue
        if [v.lower() for v in parts] == columns:
            continue
        if len(parts) != len(columns):
            skipped.append({"line": line_no, "reason": "número inesperado de colunas"})
            continue
        values = {k: v.strip() if v.strip() != "-" else "" for k, v in zip(columns, parts)}
        if _ALIASES.get(values["kind"].upper(), values["kind"].upper()) not in _KINDS:
            skipped.append({"line": line_no, "reason": "tipo não reconhecido"})
            continue
        try:
            _normalize(values)
        except ValueError as exc:
            # A readable row with a bad date, number or field is listed for review, never dropped silently.
            skipped.append({"line": line_no, "reason": str(exc)})
            continue
        parsed.append(values)
    if not parsed:
        raise ValueError("Extrato sem lançamentos legíveis. Confira columns ou exporte uma tabela da corretora.")
    return parsed, skipped, digest


def _normalize(row):
    raw_date = field(row, "date")
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", raw_date):
        try:
            date_iso = datetime.strptime(raw_date, "%d/%m/%Y").date().isoformat()
        except ValueError:
            raise ValueError("date: data inexistente, use DD/MM/AAAA ou AAAA-MM-DD") from None
    else:
        date_iso = day(row, "date").isoformat()
    kind = field(row, "kind").upper()
    kind = _ALIASES.get(kind, kind)
    if kind not in _KINDS:
        raise ValueError("kind: tipo de operação ou evento desconhecido")
    asset = field(row, "ticker").upper() if row.get("ticker") else ""
    if kind in ("BUY", "SELL", "SPLIT", "POSITION") and not asset:
        raise ValueError("ticker: informe o ativo da operação")
    qty, price, amount = [decimal_br(row[k] if row.get(k) not in ("", None) else 0, k)
                          for k in ("qty", "price", "amount")]
    if kind in ("BUY", "SELL"):
        if min(qty, price) <= 0:
            raise ValueError("qty/price: compra e venda precisam de quantidade e preço positivos")
        signed = qty * price * (-1 if kind == "BUY" else 1)
        if amount and abs(abs(amount) - abs(signed)) > Decimal("0.005"):
            raise ValueError("amount: financeiro difere de quantidade × preço. Informe taxas em lançamento FEE separado")
        amount = signed
    elif kind == "SPLIT":
        if price <= 0 or amount:
            raise ValueError("price: desdobramento precisa de fator positivo e não movimenta caixa")
    elif kind == "POSITION":
        if price < 0 or row.get("qty") in ("", None) or row.get("price") in ("", None):
            raise ValueError("qty/price: posição precisa de quantidade e preço médio")
    elif row.get("amount") in ("", None):
        raise ValueError(f"Informe amount para {kind}")
    elif kind != "CASH":
        amount = abs(amount) * (-1 if kind in ("FEE", "WITHDRAW") else 1)
    return dict(id=field(row, "id"), date=date_iso, account=field(row, "account"),
                currency=field(row, "currency").upper(), kind=kind, ticker=asset,
                qty=qty, price=price, amount=amount)


def _index(table, side):
    """Exact repeats (the same file imported twice) collapse; a repeated id with other data goes to review."""
    seen, duplicates, conflicts = {}, 0, []
    for raw in table:
        r = _normalize(raw)
        key = (r["account"], r["currency"], r["id"])
        if key in seen:
            if r != seen[key]:
                conflicts.append(dict(account=key[0], currency=key[1], id=key[2],
                                      status=f"id repetido com dados diferentes no {side}",
                                      statement_kind=r["kind"] if side == "extrato" else None,
                                      ledger_kind=r["kind"] if side == "livro" else None,
                                      statement_value=float(r["amount"]) if side == "extrato" else None,
                                      ledger_value=float(r["amount"]) if side == "livro" else None))
            else:
                duplicates += 1
        else:
            seen[key] = r
    return seen, duplicates, conflicts


def _summarize(entries):
    """Balances assume a full history from zero, or explicit comparable snapshots on both sides."""
    sets = defaultdict(dict)
    cash = defaultdict(Decimal)
    # Same-day order: flows first, then CASH/POSITION snapshots (end-of-day balances), in input order.
    for r in sorted(entries.values(), key=lambda v: (v["date"], v["kind"] in ("CASH", "POSITION"))):
        key = (r["account"], r["currency"])
        if r["kind"] == "CASH":
            cash[key] = r["amount"]
            continue
        asset = r["ticker"]
        if r["kind"] == "POSITION":
            cash.setdefault(key, _ZERO)
            sets[key][asset] = r["qty"], r["price"]
            continue
        cash[key] += r["amount"]
        if not asset or r["kind"] not in ("BUY", "SELL", "SPLIT"):
            continue
        qty, avg = sets[key].get(asset, (_ZERO, _ZERO))
        if r["kind"] == "SPLIT":
            qty *= r["price"]
            avg /= r["price"]
        else:
            delta = r["qty"] * (1 if r["kind"] == "BUY" else -1)
            after = qty + delta
            if qty * delta >= 0:
                avg = (qty * avg + delta * r["price"]) / after
            elif after == 0:
                avg = _ZERO
            elif qty * after < 0:
                avg = r["price"]
            qty = after
        sets[key][asset] = (qty, avg)
    return cash, sets


def reconcile(data):
    statement_rows, skipped, digest = _statement(data)
    statement, duplicates, conflicts = _index(statement_rows, "extrato")
    ledger, repeated, clashes = _index(rows(data, "ledger"), "livro")
    checks = []
    for key in sorted(statement.keys() | ledger.keys()):
        s, l = statement.get(key), ledger.get(key)
        if s is None or l is None:
            status = "ausente no extrato" if s is None else "ausente no livro"
        else:
            status = ", ".join(k for k in s if s[k] != l[k]) or "ok"
        checks.append(dict(account=key[0], currency=key[1], id=key[2], status=status,
                           statement_kind=(s or {}).get("kind"), ledger_kind=(l or {}).get("kind"),
                           statement_value=float(s["amount"]) if s else None,
                           ledger_value=float(l["amount"]) if l else None))
    actual_cash, actual_positions = _summarize(statement)
    booked_cash, booked_positions = _summarize(ledger)
    balances = []
    for k in sorted(actual_cash.keys() | booked_cash.keys()):
        balances.append(dict(account=k[0], currency=k[1], asset="CASH", statement=float(actual_cash[k]),
                             ledger=float(booked_cash[k]), gap=float(actual_cash[k] - booked_cash[k])))
        for ticker in sorted(actual_positions[k].keys() | booked_positions[k].keys()):
            sq, sp = actual_positions[k].get(ticker, (_ZERO, _ZERO))
            lq, lp = booked_positions[k].get(ticker, (_ZERO, _ZERO))
            balances.append(dict(account=k[0], currency=k[1], asset=ticker, statement=float(sq),
                                 ledger=float(lq), gap=float(sq - lq), statement_avg=float(sp),
                                 ledger_avg=float(lp), cost_gap=float(sq * sp - lq * lp)))
    # Raw document and identifying text are deliberately omitted from the report.
    mismatches = [r for r in checks if r["status"] != "ok"] + conflicts + clashes
    return {"review": bool(mismatches or skipped or any(r["gap"] or r.get("cost_gap") for r in balances)),
            "document_sha256": digest, "duplicate_rows": duplicates + repeated, "events": len(checks),
            "differences": mismatches, "balances": balances, "unparsed": skipped, "ledger_writes": 0,
            "interpretation": "Somente conferência: nada é gravado no LEDGER (ledger_writes = 0). Diferenças de caixa, "
                              "posição ou custo e linhas não lidas ficam em revisão. Importar o mesmo extrato de novo "
                              "não muda o resultado. Os saldos reconstituídos partem de zero; para extrato de posição "
                              "final, informe CASH e POSITION nos dois lados com o mesmo id."}
