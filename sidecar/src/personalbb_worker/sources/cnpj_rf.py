"""Receita Federal — Dados Abertos do CNPJ (open data, keyless): the monthly zips Empresas0-9, Estabelecimentos0-9,
Socios0-9 and the small code tables (Cnaes, Naturezas, Qualificacoes, Municipios, Motivos, Paises).

Since 2025 the files sit on the Receita's Nextcloud (SERPRO+): a public share whose WebDAV path is
public.php/webdav/<YYYY-MM>/<file>.zip, read with HTTP Basic auth = the public share token (it is in the address the
Receita publishes, not a credential). Month of 2026-11: ≈ 7.6 GB of zips (Estabelecimentos 5.5 GB, Empresas 1.4 GB,
Socios 0.7 GB). Files are latin-1 CSV, ';' separated, every field quoted, no header (layout below).

download() resumes a partial file with an HTTP Range request (a `.part` file next to the target) and can be cancelled
between chunks; member_chunks() streams a zip member transcoded to UTF-8 in pieces cut at a row end, so the worker
never needs the whole uncompressed file on disk."""

import base64
import os
import re
import zipfile
from datetime import date
from pathlib import Path

from .. import net
from ..net import SourceError

SOURCE = "Receita Federal CNPJ"
HOST = "https://arquivos.receitafederal.gov.br"
SHARE = "YggdBLfdninEJX9"  # public share token of "Dados Abertos CNPJ" (published by the Receita)
BASE = f"{HOST}/public.php/webdav"
PAGE = f"{HOST}/index.php/s/{SHARE}"
CHUNK = 1 << 20
SLICE_BYTES = 128 << 20  # UTF-8 bytes per piece handed to the filter

BIG = ("Socios", "Empresas", "Estabelecimentos")
SMALL = ("Cnaes", "Naturezas", "Qualificacoes", "Municipios", "Motivos", "Paises")
APPROX_GB = {"Socios": 0.70, "Empresas": 1.40, "Estabelecimentos": 5.46}  # 2026-11 sizes, for the status panel

# Layout (Receita's LAYOUT_DADOS_ABERTOS_CNPJ): column names in file order.
COLUMNS = {
    "Empresas": ["cnpj_basico", "razao_social", "natureza_juridica", "qualificacao_responsavel", "capital_social",
                 "porte_empresa", "ente_federativo"],
    "Estabelecimentos": ["cnpj_basico", "cnpj_ordem", "cnpj_dv", "matriz_filial", "nome_fantasia", "situacao_cadastral",
                         "data_situacao", "motivo_situacao", "cidade_exterior", "pais", "data_inicio", "cnae_principal",
                         "cnae_secundaria", "tipo_logradouro", "logradouro", "numero", "complemento", "bairro", "cep", "uf",
                         "municipio", "ddd_1", "telefone_1", "ddd_2", "telefone_2", "ddd_fax", "fax", "email",
                         "situacao_especial", "data_situacao_especial"],
    "Socios": ["cnpj_basico", "identificador_socio", "nome_socio", "cnpj_cpf_socio", "qualificacao_socio", "data_entrada",
               "pais", "representante_legal", "nome_representante", "qualificacao_representante", "faixa_etaria"],
}
SITUACAO = {"01": "NULA", "02": "ATIVA", "03": "SUSPENSA", "04": "INAPTA", "08": "BAIXADA"}
PORTE = {"00": "NÃO INFORMADO", "01": "MICRO EMPRESA", "03": "EMPRESA DE PEQUENO PORTE", "05": "DEMAIS"}


def _auth() -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{SHARE}:".encode()).decode()}


def url(month: str, name: str) -> str:
    if not re.match(r"^\d{4}-\d{2}$", month or "") or not re.match(r"^[A-Za-z]+\d?$", name or ""):
        raise ValueError("CNPJ: mês AAAA-MM e arquivo / month YYYY-MM and file")
    return f"{BASE}/{month}/{name}.zip"


def parts(kinds=BIG) -> list[str]:
    return [f"{k}{i}" for k in kinds for i in range(10)]


def months_back(today: date | None = None, n: int = 3) -> list[str]:
    d = today or date.today()
    out, y, m = [], d.year, d.month
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


def latest_month(today: date | None = None) -> str:
    """The newest month folder with files: this month's, else the previous ones (one small file probed each)."""
    last = None
    for m in months_back(today):
        try:
            net.get_bytes(url(m, "Motivos"), SOURCE, timeout=60, headers=_auth())
            return m
        except SourceError as e:
            last = e
            if e.status not in (404, 403):
                raise
    raise last or SourceError(SOURCE, "nenhum mês publicado / no month published")


def small_file(month: str, name: str) -> bytes:
    """A code table zip (a few kB), whole."""
    return net.get_bytes(url(month, name), SOURCE, timeout=120, headers=_auth())


def download(month: str, name: str, dest: Path, cancel=None, progress=None) -> Path:
    """Download (or finish downloading) one zip into `dest`. A `.part` file keeps what arrived; the next call asks for
    the rest with a Range request. `progress(done, total)` is called per chunk; `cancel()` true stops between chunks
    (the .part stays for a later resume). Returns dest once complete."""
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + net.PART_SUFFIX)
    have = part.stat().st_size if part.exists() else 0
    hdrs = {**_auth(), "Accept": "*/*", "Accept-Encoding": "identity"}
    if have:
        hdrs["Range"] = f"bytes={have}-"
    resp = net.open_stream(url(month, name), SOURCE, headers=hdrs, timeout=300)
    try:
        status = getattr(resp, "status", 200)
        total = None
        cr = resp.headers.get("Content-Range") or ""
        if m := re.search(r"/(\d+)$", cr):
            total = int(m.group(1))
        elif resp.headers.get("Content-Length"):
            total = int(resp.headers["Content-Length"]) + (have if status == 206 else 0)
        if status != 206:
            have = 0  # the server ignored the range: start over
        with open(part, "ab" if have else "wb") as fh:
            done = have
            while True:
                if cancel and cancel():
                    net.record_ok(SOURCE)
                    raise InterruptedError("cancelado / cancelled")
                buf = resp.read(CHUNK)
                if not buf:
                    break
                fh.write(buf)
                done += len(buf)
                if progress:
                    progress(done, total)
            fh.flush()
            os.fsync(fh.fileno())
    except (OSError, ValueError) as e:
        if isinstance(e, InterruptedError):
            raise
        net.record_ok(SOURCE, False, "download interrompido")
        raise SourceError(SOURCE, f"download interrompido / interrupted ({type(e).__name__}): retome depois / resume later") from e
    finally:
        resp.close()
    if total is not None and part.stat().st_size != total:
        net.record_ok(SOURCE, False, "incomplete")
        raise SourceError(SOURCE, f"{name}: {part.stat().st_size} de {total} bytes — retome depois / resume later")
    net.record_ok(SOURCE)
    os.replace(part, dest)
    return dest


def member_chunks(zip_path: Path, slice_bytes: int = SLICE_BYTES):
    """Yield the zip's single CSV member as UTF-8 bytes, in pieces of about `slice_bytes` that end at a row end
    ('"' followed by a newline), NUL bytes dropped."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if not names:
            raise ValueError(f"{zip_path.name}: zip vazio / empty zip")
        with z.open(names[0]) as fh:
            carry = b""
            while True:
                raw = fh.read(CHUNK * 8)
                if not raw:
                    break
                carry += raw.replace(b"\x00", b"").decode("latin-1").encode("utf-8")
                while len(carry) >= slice_bytes:
                    cut = carry.rfind(b'"\n', 0, slice_bytes)
                    if cut < 0:
                        cut = carry.find(b'"\n', slice_bytes)
                    if cut < 0:
                        break
                    yield carry[:cut + 2]
                    carry = carry[cut + 2:]
            if carry.strip():
                yield carry


def read_small(data: bytes) -> list[tuple[str, str]]:
    """(code, description) rows of a code-table zip."""
    import csv
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if not n.endswith("/"))
        text = z.read(name).replace(b"\x00", b"").decode("latin-1")
    return [(r[0].strip(), r[1].strip()) for r in csv.reader(io.StringIO(text), delimiter=";") if len(r) >= 2]
