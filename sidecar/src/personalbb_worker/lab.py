"""LAB: the research lab (LAB 01-28), local and versioned. One private route, POST /api/lab {action, tool, ...}:

  catalog                     the 28 tools: id, title, description and an invented example input
  run      {input, save}      a tool's pure calculation; with save (always for LAB 03) the input, the result and the
                              code hash become a version in the tool's project
  import   {input}            a tool's input pre-filled from the terminal's own data (load_source); stores nothing
  history / open {id}         the saved versions of a tool / one of them, checked against its hashes
  holdout  {id}               LAB 03: opens the reserved sample of a frozen attempt and records the opening
  draw / reveal / review      LAB 06: a blind case, the answer against the outcome, the error class and next review
  snapshot                    a frozen universe (LAB 01 version) with audited observations (LAB 02) for pql
  capture                     LAB 10: one book and tape reading, on a click
  generate / check / publish  LAB 25: a panel draft from a request, its tests, the AIP it becomes

The versions live in STATE_DIR/lab.sqlite, a file of their own directly in the state folder so the daily backup
(backup.py) copies it. Content is stored once per SHA-256 (lab_blob); a version (lab_run) points to its input and its
result. The assistant reads none of it (ai_exposure: the route is `never`; its SQL opens personalbb.sqlite only). GET /api/lab answers the
catalogue only. A version's code hash covers the lab's own modules (lab*.py), the native extension and the Python
version, so a frozen LAB 03 attempt survives worker updates that leave the lab alone.
"""
import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from . import config, lab_core as core, manifest

MAX_BLOB = 32 * 1024 * 1024  # one input or one result of a version, as JSON
OWN_DATABASE = "lab.sqlite"  # schema.py: DDL here is for that file (under STATE_DIR), never personalbb.sqlite


def catalog():
    from . import lab_apps, lab_data, lab_equity, lab_market
    return {**core.TOOLS, **lab_apps.TOOLS, **lab_data.TOOLS, **lab_equity.TOOLS, **lab_market.TOOLS}


def code_sha():
    return manifest.code_sha256(include=tuple(sorted(p.name for p in manifest.PKG_DIR.glob("lab*.py"))))


def connect():
    path = config.STATE_DIR / OWN_DATABASE
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS lab_blob(hash TEXT PRIMARY KEY, data BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS lab_run(id INTEGER PRIMARY KEY, tool TEXT, project TEXT,
          created TEXT, kind TEXT, parent INTEGER, code_sha TEXT, input_sha TEXT, result_sha TEXT,
          synthetic INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS lab_run_project ON lab_run(tool,project,id);
    """)
    return db


def put(db, obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BLOB:
        raise ValueError("Conteúdo grande demais para uma versão (limite de 32 MiB). Reduza a janela ou as séries.")
    sha = hashlib.sha256(raw).hexdigest()
    db.execute("INSERT OR IGNORE INTO lab_blob VALUES (?,?)", (sha,zlib.compress(raw)))
    return sha


def read(db, version, tool):
    row = db.execute("SELECT * FROM lab_run WHERE id=? AND tool=?", (int(version),tool)).fetchone()
    if not row:
        raise ValueError("Versão inexistente nesta ferramenta.")
    out = {"version":dict(row)}
    for key in ("input","result"):
        sha = row[key+"_sha"]
        raw = zlib.decompress(db.execute("SELECT data FROM lab_blob WHERE hash=?", (sha,)).fetchone()[0])
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError("Conteúdo corrompido.")
        out[key] = json.loads(raw)
    return out


def now():
    return datetime.now(timezone.utc).isoformat()


def save(db, tool, project, kind, p, out, parent=None, synthetic=False):
    if "pdf_base64" in p:
        p = dict(p)
        p["pdf_upload_sha"] = hashlib.sha256(p.pop("pdf_base64").encode()).hexdigest()
        p["source_note"] = "Reanexe o PDF para reproduzir. Bytes omitidos."
    cur = db.execute("INSERT INTO lab_run(tool,project,created,kind,parent,code_sha,input_sha,result_sha,synthetic) "
                     "VALUES(?,?,?,?,?,?,?,?,?)", (tool,project,now(),kind,parent,code_sha(),
                                                    put(db,p),put(db,out),int(bool(synthetic))))
    return dict(db.execute("SELECT * FROM lab_run WHERE id=?", (cur.lastrowid,)).fetchone())


def load_source(tool,p):
    if tool == "01":
        index = core.label(p["index"]).upper()
        if p.get("basis") == "reconstructed":
            from . import pitshares
            day = core.day(p["date"])
            if index != "B3":
                raise ValueError("Use o nome B3 para a reconstrução por liquidez.")
            data = pitshares.h_pitu({"date":day,"n":str(max(1,min(2000,int(p.get("n",100)))))})
            rows = [r for r in data["rows"] if (r.get("traded") or 0)>0]
            basis,source = "reconstructed",data["price_sources"]
        else:
            from . import members
            data = members.members(index)
            if data["source_used"]!="b3" or data.get("stale") or not data.get("date"):
                raise ValueError("Sem composição B3 datada e atualizada.")
            day, rows, basis, source = core.day(data["date"]), data["rows"], "official", "B3 · MEMB"
        end = (date.fromisoformat(day)+timedelta(days=1)).isoformat()
        if not rows:
            raise ValueError("Sem cobertura. Confira os anos de COTAHIST no IMPORT.")
        return dict(index=index,date=day,basis=basis,members=[
            dict(instrument=str(r.get("cd_cvm") or r["ticker"]), ticker=r["ticker"],start=day,end=end,
                 published=day,weight=r.get("weight"),source=source) for r in rows])
    if tool in ("02","06"):
        from . import app
        ticker=core.label(p["ticker"]).upper()
        data=app.h_prices({"years":"2"},ticker)
        series=[dict(date=r["date"],value=r["close"]) for r in data["bars"] if r.get("close") is not None]
        if len(series)<2:
            raise ValueError("Histórico insuficiente.")
        note="Série de preços consultada agora. Ajustes retrospectivos possíveis."
        if tool=="06":
            return dict(date=p.get("date") or series[-2]["date"], series=series,documents=[],source_note=note)
        at=now()
        return dict(cutoff=at,max_age_seconds=900,tolerance=0,source_note=note,observations=[
            dict(ticker=ticker,field="px_last",period=r["date"],value=r["value"],unit=p["unit"],
                 source=str(data.get("source") or "prices"),adjustment="desconhecido",captured=at)
            for r in series])
    from . import lab_equity, lab_data
    if tool in ("05","09","16"):
        return lab_equity.import_data(tool,p)
    return lab_data.import_data(tool,p)


def snapshot(db,b):
    day = core.day(b["asof"])
    index = core.label(b["index"]).upper()
    basis = b.get("basis","official")
    if b.get("version"):
        result=read(db,b["version"],"01")["result"]
    elif basis=="reconstructed":
        result=core.universe(load_source("01",dict(index=index,basis=basis,date=day)))
    else:
        raise ValueError("Indique a versão de LAB 01. Composição atual não substitui a histórica.")
    if (result["date"],result["index"],result["basis"])!=(day,index,basis):
        raise ValueError("Data, índice ou metodologia divergente da versão pedida.")
    obs=[]
    if b.get("observations"):
        audit=read(db,b["observations"],"02")["result"]
        if core.stamp(audit["cutoff"]) >= core.stamp(day+"T00:00:00-03:00")+timedelta(days=1):
            raise ValueError("Corte dos dados posterior ao universo.")
        obs=audit["rows"]
    return dict(**result,observations=obs)


def study_action(db,b):
    act=b["action"]
    if act=="draw":
        row=db.execute("""SELECT r.id FROM lab_run r WHERE r.tool='06' AND r.kind='run'
            AND NOT EXISTS (SELECT 1 FROM lab_run s WHERE s.parent=r.id AND s.kind='review'
            AND s.id=(SELECT max(id) FROM lab_run WHERE parent=r.id AND kind='review')
            AND json_extract_data(s.result_sha)>?) ORDER BY random() LIMIT 1""", (now(),)).fetchone()
        if not row:
            raise ValueError("Sem casos disponíveis. Salve um caso ou aguarde a próxima revisão.")
        return dict(id=row["id"],result=read(db,row["id"],"06")["result"])
    rec=read(db,b["id"],"06")
    version=rec["version"]
    if act=="reveal" and version["kind"]=="run":
        result=core.reveal(rec["input"],b["answer"])
        v=save(db,"06",version["project"],"answer",b["answer"],result,version["id"])
        scores=[json.loads(zlib.decompress(r[0]))["brier"] for r in db.execute(
            "SELECT data FROM lab_blob JOIN lab_run ON hash=result_sha WHERE tool='06' AND kind='answer'")]
        return dict(version=v,result=dict(**result,attempts=len(scores),mean_brier=sum(scores)/len(scores),
                                          note="Inclui repetições. Poucas respostas são inconclusivas."))
    if act=="review" and version["kind"]=="answer":
        issue=b["issue"]
        if issue not in ("dado","modelo","execução","acaso","acerto"):
            raise ValueError("Escolha uma classificação.")
        due=datetime.now(timezone.utc)+timedelta(days=14 if issue=="acerto" else 2)
        result=dict(issue=issue,next_review=due.isoformat(),answer_id=version["id"])
        return dict(result=result,version=save(db,"06",version["project"],"review",{},result,version["parent"]))
    raise ValueError("Etapa inválida.")


def dispatch(b):
    action=b["action"]
    tools=catalog()
    if action=="catalog":
        return {"items":[dict(id=k,title=v["title"],description=v["description"],example=v["example"])
                         for k,v in sorted(tools.items())]}
    tool=str(b.get("tool","")).zfill(2)
    p=b.get("input",{})
    if not isinstance(p,dict):
        raise ValueError("Entrada JSON deve ser um objeto.")
    if action=="capture":
        from . import lab_market
        return lab_market.capture(p)
    if action=="snapshot":
        with closing(connect()) as db:
            return snapshot(db,b)
    if tool not in tools:
        raise ValueError("Selecione LAB 01–28.")
    if action=="import":
        return load_source(tool,p)
    if tool=="25" and action in ("generate","check","publish"):
        from . import lab_apps, aipanels
        if action=="generate":
            return lab_apps.generate(b)
        result=lab_apps.check(p)
        if action=="check":
            return dict(result=result)
        if b.get("confirm") is not True or not result["ready"] or b.get("fingerprint")!=result["fingerprint"]:
            raise ValueError("Valide e confirme o painel antes de criar.")
        return aipanels.save(dict(spec=result["spec"]))
    project=core.label(b.get("project","Geral"))
    if len(project)>100:
        raise ValueError("Nome de projeto longo demais.")
    if action=="run":
        if tool=="03" and "partition" in p:
            raise ValueError("Abra a reserva a partir de uma versão congelada.")
        result=tools[tool]["run"](p)
        try:
            core.digest(result)
        except ValueError:
            raise ValueError("O cálculo produziu um valor não finito. Confira zeros, unidades e séries curtas.") from None
        if b.get("save") is not True and tool!="03":
            return {"result":result}
        if tool=="06":
            core.reveal(p,dict(probability=.5,thesis="-",counter="-",invalidation="-"))
    with closing(connect()) as db, db:
        if action=="open":
            return read(db,b["id"],tool)
        if action=="history":
            return dict(items=[dict(r) for r in db.execute(
                "SELECT * FROM lab_run WHERE tool=? AND id<? ORDER BY id DESC LIMIT 100",
                (tool,int(b.get("before",2**63-1))))])
        db.execute("BEGIN IMMEDIATE")
        if tool=="06" and action in ("draw","reveal","review"):
            db.create_function("json_extract_data",1,lambda sha:json.loads(zlib.decompress(
                db.execute("SELECT data FROM lab_blob WHERE hash=?",(sha,)).fetchone()[0]))["next_review"])
            return study_action(db,b)
        parent=None
        synthetic=b.get("synthetic") is True
        if action=="holdout" and tool=="03":
            frozen=read(db,b["id"],tool)
            if frozen["version"]["kind"]!="run" or frozen["version"]["code_sha"]!=code_sha():
                raise ValueError("Congele novamente com o código atual.")
            parent=frozen["version"]["id"]
            project=frozen["version"]["project"]
            synthetic=bool(frozen["version"]["synthetic"])
            p=frozen["input"]
            result=core.experiment(dict(p,partition="holdout"))
        elif action!="run":
            raise ValueError("Ação desconhecida.")
        version=save(db,tool,project,action,p,result,parent,synthetic)
        counts=dict(db.execute("SELECT kind,count(*) FROM lab_run WHERE project=? AND tool=? GROUP BY kind",
                               (project,tool)).fetchall())
        return dict(version=version,result=result,counts=counts)


def handle(body):
    try:
        if not isinstance(body,dict):
            raise ValueError("Requisição inválida.")
        return dispatch(body)
    except (KeyError,TypeError,IndexError,AttributeError,ArithmeticError,RecursionError) as exc:
        raise ValueError(f"Confira campos, tipos e unidades da entrada ({exc}).") from None
    except OSError as exc:
        raise ValueError(f"Falha de leitura, de data ou de rede ({exc}).") from None


def h_catalog(q):
    return dispatch({"action":"catalog"})


ROUTES_GET=[(r"^/api/lab$",h_catalog)]
ROUTES_POST=[(r"^/api/lab$",handle)]
