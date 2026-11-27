// IDS — security master / identifier map (worker secmaster.py) and CNPJ — Receita Federal registry, partners (QSA) and
// legal-entity group of a listed company (worker cnpjdb.py, loaded monthly with the "bigdata" pack).
// IDS: ticker ↔ ISIN ↔ FIGI ↔ LEI ↔ CNPJ ↔ CVM code ↔ CIK, each link with source and confidence; FIGI listings; the GLEIF
// LEI tree (direct / ultimate parent or the reporting exception, direct children).
// CNPJ: registry (legal name, nature, capital, size, HQ, CNAE), establishments by status / state, partners of the company
// viewed (natural persons only for listed companies; never searchable, never sent to ASK) and the group map; the load
// panel (≈ 7.6 GB a month, resumable) with the disk the data uses.
import { api } from "../api";
import { register } from "../command";
import { big, bilingual, date, num, t } from "../format";
import { isPackMissing, packOf, showPackCard } from "../packs";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvRow, kvStrip, pageTabs } from "../screen";

const CONF: Record<string, [string, string, string]> = {
  exact: ["fresh", "exato", "exact"], high: ["info", "alto", "high"], medium: ["manual", "médio", "medium"],
  candidate: ["stale", "candidato", "candidate"], reviewed: ["info", "revisado", "reviewed"],
};
export const confBadge = (c: string | null | undefined) => {
  const k = CONF[c ?? ""];
  return k ? el("span", { class: `badge ${k[0]}`, title: c ?? "" }, t(k[1], k[2])) : el("span", {}, c ?? "—");
};
const TYPE_LABEL: Record<string, [string, string]> = {
  TICKER: ["Ticker", "Ticker"], ISIN: ["ISIN", "ISIN"], FIGI: ["FIGI (composto)", "FIGI (composite)"],
  FIGI_SHARE_CLASS: ["FIGI da classe", "Share-class FIGI"], LEI: ["LEI", "LEI"], CNPJ: ["CNPJ", "CNPJ"],
  CNPJ_ROOT: ["Raiz do CNPJ", "CNPJ root"], CVM: ["Código CVM", "CVM code"], CIK: ["SEC CIK", "SEC CIK"],
  ADR: ["ADR", "ADR"], GEM: ["GEM id (Climate TRACE)", "GEM id (Climate TRACE)"],
};
const fmtCnpj = (c: string | null | undefined) =>
  c && /^\d{14}$/.test(c) ? `${c.slice(0, 2)}.${c.slice(2, 5)}.${c.slice(5, 8)}/${c.slice(8, 12)}-${c.slice(12)}` : c ?? null;
const clean = (s: string) => s.trim().replace(/\s+US$/i, ".US").toUpperCase();
const arg = (v: View) => {
  const raw = v.ctx.tails.filter((x) => !/^(TREE|LISTINGS|ARVORE)$/i.test(x)).join(" ").trim() || v.ctx.security || "";
  return /^[\d./-]+$/.test(raw) ? raw.replace(/\D/g, "") : clean(raw);
};
const errBox = (msgs: string[] | undefined) =>
  msgs?.length ? el("div", { class: "scr-note" }, ...msgs.map((m) => el("div", { class: "covchip down" }, m))) : null;

register({
  name: "IDS",
  title: ["Mapa de identificadores", "Identifier map"],
  usage: "IDS <ticker | ISIN | CNPJ | LEI | FIGI | CIK123>",
  examples: ["IDS PETR4", "IDS BRVALEACNOR0", "IDS 33000167000101", "IDS 5493000J801JZRCMFE49", "IDS AAPL US"],
  tails: ["TREE"],
  help: [
    "Identificadores do mesmo título e da mesma empresa, cada ligação com a fonte e a confiança: ticker e CNPJ/código CVM (cadastro e FCA da CVM, exato), ISIN (cadastro da B3, exato), FIGI composto e da classe (OpenFIGI, alto), LEI (GLEIF pelo CNPJ registrado ou pelo mapa ISIN↔LEI, alto), CIK da SEC (EUA exato; ADRs pela lista de ADRs, médio). Uma busca por nome no GLEIF só aparece como candidata, nunca ligada. A aba Árvore LEI mostra a controladora direta e final (ou a exceção declarada, como NON_CONSOLIDATING) e as controladas diretas do GLEIF Nível 2. Aceita ticker, ISIN, CNPJ, LEI, FIGI ou CIK. Respostas guardadas por uma semana.",
    "Identifiers of the same security and company, each link with its source and confidence: ticker and CNPJ / CVM code (CVM registry and FCA, exact), ISIN (B3 registry, exact), composite and share-class FIGI (OpenFIGI, high), LEI (GLEIF by registered CNPJ or by the ISIN↔LEI map, high), SEC CIK (US exact; ADRs through the ADR list, medium). A GLEIF name search only shows candidates, never linked. The LEI tree tab shows the direct and ultimate parent (or the declared exception, such as NON_CONSOLIDATING) and the direct children from GLEIF Level 2. Accepts a ticker, ISIN, CNPJ, LEI, FIGI or CIK. Answers are kept for a week.",
  ],
  async render(v) {
    const q = arg(v);
    if (!q) {
      fill(v.body, el("div", { class: "empty" }, t("Informe um ticker, ISIN, CNPJ, LEI, FIGI ou CIK: IDS PETR4", "Type a ticker, ISIN, CNPJ, LEI, FIGI or CIK: IDS PETR4")));
      return;
    }
    loading(v, "CVM · B3 · OpenFIGI · GLEIF · SEC");
    try {
      const d = await api(`/api/ids/${encodeURIComponent(q)}`, { signal: v.signal, timeoutMs: 90_000 });
      v.subtitle(d.name ?? q);
      v.status({ source: d.source });
      renderIds(v, d, q);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderIds(v: View, d: any, q: string) {
  const idCols: Col<any>[] = [
    { key: "type", label: t("Identificador", "Identifier"), fmt: (x) => t(...(TYPE_LABEL[x] ?? [x, x])) },
    { key: "value", label: t("Valor", "Value"), fmt: (x, r) => (r.type === "CNPJ" ? fmtCnpj(x) : x) },
    { key: "source", label: t("Fonte", "Source") },
    { key: "confidence", label: t("Confiança", "Confidence"), fmt: (x) => confBadge(x) },
    { key: "from", label: t("Derivado de", "Derived from"), fmt: (x) => x ?? t("entrada", "input") },
    { key: "note", label: t("Nota", "Note") },
  ];
  const lei = d.lei;
  const pageIds = () => el("div", { class: "scr-page" },
    kvStrip([[t("Nome", "Name"), d.name], ["LEI", lei?.lei], [t("Jurisdição", "Jurisdiction"), lei?.jurisdiction],
      [t("Situação LEI", "LEI status"), lei ? `${lei.status ?? "—"} · ${lei.registration_status ?? "—"}` : null],
      [t("Renovação", "Renewal"), lei?.next_renewal ? date(lei.next_renewal) : null]]),
    table(d.ids, idCols, { onRow: (r) => { if (r.type === "TICKER") v.link(String(r.value).replace(/ US$/, ".US")); } }),
    d.lei_candidates?.length ? box(boxHead(null, t("Candidatos LEI (busca por nome — não ligados)", "LEI candidates (name search — not linked)")),
      table(d.lei_candidates, [{ key: "lei", label: "LEI" }, { key: "name", label: t("Nome", "Name") },
        { key: "jurisdiction", label: t("Jurisdição", "Jurisdiction") }, { key: "status", label: t("Situação", "Status") }],
      { onRow: (r) => v.run(`IDS ${r.lei}`) })) : null,
    d.company ? box(boxHead(null, t("Cadastro CVM", "CVM registry")),
      kvRow(t("Razão social", "Legal name"), d.company.name), kvRow(t("Setor", "Sector"), d.company.sector),
      kvRow(t("Situação", "Status"), d.company.situation), kvRow(t("Categoria", "Category"), d.company.category),
      kvRow(t("Controle", "Control"), d.company.control),
      kvRow(t("Cidade", "City"), d.company.city ? `${d.company.city}/${d.company.uf ?? ""}` : null)) : null,
    errBox(d.errors),
    el("div", { class: "scr-note" }, ...Object.entries(d.confidence_legend ?? {}).map(([k, txt]) =>
      el("div", {}, confBadge(k), " ", bilingual(String(txt))))));
  const pageListings = () => el("div", { class: "scr-page" },
    d.listings?.length ? table(d.listings, [
      { key: "ticker", label: "Ticker" }, { key: "exch", label: t("Bolsa", "Exch.") }, { key: "figi", label: "FIGI" },
      { key: "composite", label: t("Composto", "Composite") }, { key: "type", label: t("Tipo", "Type") }, { key: "name", label: t("Nome", "Name") },
    ]) : el("div", { class: "empty" }, t("Sem listagens do OpenFIGI", "No OpenFIGI listings")),
    el("div", { class: "scr-note" }, t("Códigos de bolsa do OpenFIGI (BZ = B3 composto, US = EUA composto).", "OpenFIGI exchange codes (BZ = B3 composite, US = US composite).")));
  const pageTree = () => {
    const host = el("div", { class: "scr-page" }, el("div", { class: "scr-note" }, t("Carregando GLEIF Nível 2…", "Loading GLEIF Level 2…")));
    if (!lei?.lei) {
      fill(host, el("div", { class: "empty" }, t("Sem LEI conhecido para este título.", "No known LEI for this security.")));
      return host;
    }
    api(`/api/ids/${encodeURIComponent(lei.lei)}/tree`, { signal: v.signal, timeoutMs: 90_000 })
      .then((tr) => fill(host, treeView(v, tr)))
      .catch((e) => fill(host, el("div", { class: "err", role: "alert" }, String((e as Error).message))));
    return host;
  };
  const { el: root } = pageTabs(v, [
    { label: t("Identificadores", "Identifiers"), build: pageIds },
    { label: t("Listagens FIGI", "FIGI listings"), build: pageListings },
    { label: t("Árvore LEI", "LEI tree"), build: pageTree },
  ], { key: "ids", start: v.ctx.tails.some((x) => /^(TREE|ARVORE)$/i.test(x)) ? 2 : undefined });
  fill(v.body, root);
  v.setExport(() => ({ name: `IDS ${q}`, header: ["type", "value", "source", "confidence", "from"],
    rows: d.ids.map((r: any) => [r.type, r.value, r.source, r.confidence, r.from ?? ""]) }));
}

function treeView(v: View, tr: any): HTMLElement {
  const entCols: Col<any>[] = [
    { key: "name", label: t("Entidade", "Entity") }, { key: "lei", label: "LEI" },
    { key: "jurisdiction", label: t("Jurisdição", "Jurisdiction") },
    { key: "cnpj", label: "CNPJ", fmt: (x, r) => fmtCnpj(x ?? null) ?? r.registered_as ?? null },
    { key: "tickers", label: "Tickers", fmt: (x) => (x?.length ? x.join(", ") : null) },
    { key: "status", label: t("Situação", "Status") },
  ];
  const parent = (label: string, p: any, ex: string | null) => kvRow(label, p ? `${p.name} (${p.lei})` : ex ? t(`exceção: ${ex}`, `exception: ${ex}`) : null);
  return el("div", {},
    box(boxHead(null, t("Controladoras (consolidação contábil)", "Parents (accounting consolidation)")),
      kvRow(t("Entidade", "Entity"), `${tr.entity?.name ?? "—"} (${tr.lei})`),
      parent(t("Controladora direta", "Direct parent"), tr.direct_parent, tr.direct_exception),
      parent(t("Controladora final", "Ultimate parent"), tr.ultimate_parent, tr.ultimate_exception)),
    box(boxHead(null, t(`Controladas diretas (${tr.children_total ?? 0}; finais: ${tr.ultimate_children_total ?? 0})`,
      `Direct children (${tr.children_total ?? 0}; ultimate: ${tr.ultimate_children_total ?? 0})`)),
      tr.children?.length ? table(tr.children, entCols, { onRow: (r) => v.run(`IDS ${r.lei}`) })
        : el("div", { class: "empty" }, t("Nenhuma controlada declarada no GLEIF", "No child declared at GLEIF"))),
    el("div", { class: "scr-note" }, tr.source ?? "GLEIF"));
}

// ------------------------------------------------------------------ CNPJ

register({
  name: "CNPJ",
  title: ["Cadastro CNPJ (Receita Federal)", "CNPJ registry (Receita Federal)"],
  usage: "CNPJ <ticker | CNPJ | raiz> · CNPJ LOAD",
  examples: ["CNPJ PETR4", "CNPJ 33000167000101", "CNPJ LOAD"],
  tails: ["LOAD", "CARREGAR"],
  help: [
    "Dados abertos do CNPJ da Receita Federal para companhias abertas e seus grupos: razão social, natureza jurídica, capital, porte, matriz (CNAE principal e secundários, endereço), estabelecimentos por situação e UF, sócios (QSA) da empresa vista e o mapa do grupo (sócios pessoa jurídica, controladas, coligadas pelo mesmo sócio). A base é baixada uma vez por mês (≈ 7,6 GB de zips, retomável, apagados depois da carga) e filtrada pelo pacote 'bigdata' (DuckDB) só para as raízes de CNPJ das companhias da CVM e dos seus grupos; telefones e e-mails nunca são lidos. Pessoas físicas só aparecem para companhias listadas, na tela da própria empresa: não entram em buscas nem no ASK. CNPJ LOAD abre o painel de carga.",
    "Receita Federal CNPJ open data for listed companies and their groups: legal name, legal nature, capital, size, head office (main and secondary CNAE, address), establishments by status and state, partners (QSA) of the company viewed and the group map (legal-entity partners, subsidiaries, companies sharing a partner). The base is downloaded once a month (≈ 7.6 GB of zips, resumable, deleted after loading) and filtered by the 'bigdata' pack (DuckDB) to the CNPJ roots of CVM companies and their groups only; phones and e-mails are never read. Natural persons appear only for listed companies, on that company's own screen: they are never searchable nor sent to ASK. CNPJ LOAD opens the load panel.",
  ],
  async render(v) {
    const load = v.ctx.tails.some((x) => /^(LOAD|CARREGAR)$/i.test(x));
    const q = load ? "" : arg(v);
    if (!q) return renderLoad(v);
    loading(v, "Receita Federal (base local)");
    try {
      const d = await api(`/api/cnpj/${encodeURIComponent(q)}`, { signal: v.signal });
      v.subtitle(d.razao ?? q);
      renderCnpj(v, d);
    } catch (e: any) {
      if (e?.body?.not_loaded) return renderLoad(v, String(e.message));
      showError(v, e);
    }
  },
});

function renderCnpj(v: View, d: any) {
  const hq = d.hq ?? {};
  const pageReg = () => el("div", { class: "scr-page" },
    kvStrip([["CNPJ", fmtCnpj(d.cnpj)], [t("Capital", "Capital"), d.capital != null ? `R$ ${big(d.capital)}` : null],
      [t("Porte", "Size"), d.porte], [t("Estabelecimentos", "Establishments"), String(d.establishments?.total ?? "—")],
      [t("Base", "Data"), d.month ? `${d.month}${d.partial ? t(" (parcial)", " (partial)") : ""}` : null]]),
    box(boxHead(null, t("Empresa", "Company")),
      kvRow(t("Razão social", "Legal name"), d.razao), kvRow(t("Nome fantasia", "Trade name"), hq.fantasia),
      kvRow(t("Natureza jurídica", "Legal nature"), d.natureza ? `${d.natureza.code} · ${d.natureza.descr ?? "—"}` : null),
      kvRow(t("Situação da matriz", "Head office status"), hq.situacao, hq.data_situacao ? date(hq.data_situacao) : null),
      kvRow(t("Início de atividade", "Started"), hq.data_inicio ? date(hq.data_inicio) : null),
      kvRow(t("Endereço", "Address"), hq.address ? `${hq.address}${hq.bairro ? `, ${hq.bairro}` : ""}` : null),
      kvRow(t("Município", "City"), hq.municipio ? `${hq.municipio}/${hq.uf ?? ""}` : null),
      kvRow("Tickers", d.tickers?.length ? d.tickers.join(", ") : null)),
    box(boxHead(null, "CNAE"),
      kvRow(t("Principal", "Main"), hq.cnae ? `${hq.cnae.code} · ${hq.cnae.descr ?? "—"}` : null),
      ...(hq.cnae_sec ?? []).slice(0, 12).map((c: any) => kvRow(t("Secundário", "Secondary"), `${c.code} · ${c.descr ?? "—"}`))),
    box(boxHead(null, t("Estabelecimentos", "Establishments")),
      ...Object.entries(d.establishments?.by_status ?? {}).map(([k, n]) => kvRow(k, String(n))),
      kvRow(t("Ativos por UF", "Active by state"), Object.entries(d.establishments?.active_by_uf ?? {}).map(([u, n]) => `${u} ${n}`).join(" · ") || null)),
    el("div", { class: "scr-note" }, `${d.source} · ${t("carregada em", "built")} ${d.built_at ? date(d.built_at) : "—"}`));
  const pageQsa = () => {
    const host = el("div", { class: "scr-page" }, el("div", { class: "scr-note" }, t("Carregando sócios…", "Loading partners…")));
    api(`/api/cnpj/${d.root}/qsa`, { signal: v.signal }).then((s) => fill(host,
      s.partners?.length ? table(s.partners, [
        { key: "type", label: t("Tipo", "Type"), fmt: (x) => ({ PJ: t("Pessoa jurídica", "Legal entity"), PF: t("Pessoa física", "Natural person"), EXT: t("Estrangeiro", "Foreign") } as any)[x] ?? x },
        { key: "name", label: t("Nome", "Name") },
        { key: "doc", label: t("CNPJ / CPF (mascarado)", "CNPJ / CPF (masked)"), fmt: (x, r) => (r.type === "PJ" ? fmtCnpj(x) : x) },
        { key: "qualification", label: t("Qualificação", "Role") }, { key: "since", label: t("Desde", "Since"), fmt: (x) => (x ? date(x) : null) },
        { key: "country", label: t("País", "Country") },
      ], { kit: false }) : el("div", { class: "empty" }, t("Sem sócios na base", "No partners in the data")),
      el("div", { class: "scr-note" }, s.note ?? t("Dados pessoais de terceiros: exibidos só nesta tela; não vão para buscas nem para o ASK.",
        "Third parties' personal data: shown on this screen only; never searchable nor sent to ASK."))))
      .catch((e) => fill(host, el("div", { class: "err", role: "alert" }, String((e as Error).message))));
    return host;
  };
  const pageGroup = () => {
    const host = el("div", { class: "scr-page" }, el("div", { class: "scr-note" }, t("Carregando grupo…", "Loading group…")));
    const cols: Col<any>[] = [
      { key: "name", label: t("Empresa", "Company") }, { key: "root", label: t("Raiz CNPJ", "CNPJ root") },
      { key: "tickers", label: "Tickers", fmt: (x) => (x?.length ? x.join(", ") : null) },
      { key: "qualification", label: t("Qualificação", "Role") }, { key: "since", label: t("Desde", "Since"), fmt: (x) => (x ? date(x) : null) },
    ];
    const open = (r: any) => v.run(`CNPJ ${r.root}`);
    api(`/api/cnpj/${d.root}/group`, { signal: v.signal }).then((g) => fill(host,
      box(boxHead(null, t(`Sócios pessoa jurídica (${g.parents.length})`, `Legal-entity partners (${g.parents.length})`)),
        g.parents.length ? table(g.parents, cols, { onRow: open }) : el("div", { class: "empty" }, t("Nenhum", "None"))),
      box(boxHead(null, t(`Participações / controladas (${g.children.length})`, `Holdings / subsidiaries (${g.children.length})`)),
        g.children.length ? table(g.children, cols, { onRow: open }) : el("div", { class: "empty" }, t("Nenhuma", "None"))),
      box(boxHead(null, t(`Mesmo sócio PJ (${g.siblings.length})`, `Same legal-entity partner (${g.siblings.length})`)),
        g.siblings.length ? table(g.siblings, [cols[0], cols[1], cols[2], { key: "via", label: t("Via sócio", "Via partner") }], { onRow: open })
          : el("div", { class: "empty" }, t("Nenhuma", "None"))),
      el("div", { class: "scr-note" }, t(`Até ${g.cap} por lista · ${g.source}`, `Up to ${g.cap} per list · ${g.source}`))))
      .catch((e) => fill(host, el("div", { class: "err", role: "alert" }, String((e as Error).message))));
    return host;
  };
  const { el: root } = pageTabs(v, [
    { label: t("Cadastro", "Registry"), build: pageReg },
    { label: t("Sócios (QSA)", "Partners (QSA)"), build: pageQsa },
    { label: t("Grupo", "Group"), build: pageGroup },
    { label: t("Base", "Data"), build: () => { const h = el("div", {}); void loadPanel(v, h); return h; } },
  ], { key: "cnpj" });
  fill(v.body, root);
}

function renderLoad(v: View, why?: string) {
  const host = el("div", {});
  fill(v.body, el("div", { class: "scr-page" }, why ? el("div", { class: "scr-note" }, why) : null, host));
  void loadPanel(v, host);
}

const gb = (b: number | null | undefined) => (b == null ? "—" : `${num(b / 1e9, 2)} GB`);

async function loadPanel(v: View, host: HTMLElement): Promise<void> {
  let st: any;
  try {
    st = await api(`/api/cnpj/status?check=1`, { signal: v.signal, timeoutMs: 60_000 });
  } catch (e) {
    fill(host, el("div", { class: "err", role: "alert" }, String((e as Error).message)));
    return;
  }
  const job = st.job ?? {};
  const running = job.state === "running";
  const start = async (parts?: string[]) => {
    if (!parts && !confirm(t(`Baixar a base do CNPJ (≈ ${st.disk.download_gb_month} GB) e filtrar? Pode levar dezenas de minutos; dá para cancelar e retomar.`,
      `Download the CNPJ base (≈ ${st.disk.download_gb_month} GB) and filter it? It can take tens of minutes; cancel and resume are possible.`))) return;
    try {
      await api(`/api/cnpj/ingest`, { method: "POST", body: JSON.stringify({ confirm: true, parts }), headers: { "Content-Type": "application/json" } });
      void loadPanel(v, host);
    } catch (e) {
      if (isPackMissing(e)) return void showPackCard({ body: host, signal: v.signal }, packOf(e) ?? "bigdata", () => void loadPanel(v, host));
      fill(host, el("div", { class: "err", role: "alert" }, String((e as Error).message)));
    }
  };
  const cancel = async () => { await api(`/api/cnpj/cancel`, { method: "POST", body: "{}", headers: { "Content-Type": "application/json" } }); void loadPanel(v, host); };
  const L = st.loaded;
  fill(host, box(boxHead(null, t("Base da Receita Federal", "Receita Federal data")),
    kvRow(t("Carregada", "Loaded"), L ? `${L.month}${L.partial ? t(" (parcial)", " (partial)") : ""} · ${date(L.built_at)}` : null),
    kvRow(t("Último mês publicado", "Latest month published"), st.latest_month ?? st.latest_error ?? null),
    kvRow(t("Carga", "Load"), job.state && job.state !== "idle" ? `${job.state} · ${job.step ?? ""}${job.part ? ` · ${job.part}` : ""}${job.total_bytes ? ` · ${gb(job.done_bytes)} / ${gb(job.total_bytes)}` : ""}` : null),
    job.error ? el("div", { class: "covchip down" }, job.error) : null,
    kvRow(t("Retomar", "Resume"), st.resume?.parts_loaded?.length ? `${st.resume.month}: ${st.resume.parts_loaded.length}/30` : null),
    kvRow(t("Disco: banco local", "Disk: local database"), gb(st.disk.db_bytes)),
    kvRow(t("Disco: zips + trabalho", "Disk: zips + work"), gb(st.disk.zips_bytes + st.disk.work_bytes)),
    kvRow(t("Livre", "Free"), gb(st.disk.free_bytes)),
    kvRow(t("Pacote bigdata", "bigdata pack"), st.pack.available ? t("instalado", "installed") : t("não instalado (necessário para carregar)", "not installed (needed to load)")),
    el("div", { class: "scr-note" }, st.disk.peak_note),
    el("div", { class: "chips" },
      running ? el("button", { class: "btn sm danger", onclick: cancel }, t("Cancelar", "Cancel"))
        : el("button", { class: "btn sm primary", onclick: () => void start() }, st.update_available || !L ? t("Carregar mês", "Load month") : t("Recarregar", "Reload")),
      running ? el("button", { class: "btn sm", onclick: () => void loadPanel(v, host) }, t("Atualizar", "Refresh")) : null),
    el("div", { class: "scr-note" }, el("a", { href: st.source_url, target: "_blank", rel: "noopener" }, t("Fonte: Dados Abertos CNPJ (Receita Federal)", "Source: CNPJ open data (Receita Federal)")))));
  if (running) {
    const timer = setTimeout(() => { if (host.isConnected) void loadPanel(v, host); }, 5000);
    v.onDispose(() => clearTimeout(timer));
  }
}
