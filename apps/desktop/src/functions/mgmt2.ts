// MGMT — who runs the company (worker mgmt.py): executives, board, fiscal council, committees, pay by body and auditor.
// B3 companies: CVM's Reference Form; elsewhere Yahoo's officers and, for the US, the directors and officers that filed a
// Form 4. Clicking a person shows what the source says about them (nothing is completed from elsewhere).
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { kvStrip, numberKeys, subsRow, tabsRow } from "../screen";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import "./mgmt2.css";

type Page = "EXEC" | "BOARD" | "FISCAL" | "COMM" | "PAY" | "AUDIT";
const PAGES: [Page, string, string][] = [["EXEC", "Diretoria", "Executives"], ["BOARD", "Conselho", "Board"], ["FISCAL", "Conselho fiscal", "Fiscal Council"],
  ["COMM", "Comitês", "Committees"], ["PAY", "Remuneração", "Compensation"], ["AUDIT", "Auditor e família", "Auditor & Family"]];
const BODY_OF: Partial<Record<Page, string>> = { EXEC: "executive", BOARD: "board", FISCAL: "fiscal" };
const PARTS: [string, string, string][] = [["salary", "Salário", "Salary"], ["benefits", "Benefícios", "Benefits"], ["bonus", "Bônus", "Bonus"],
  ["profit_sharing", "Part. resultados", "Profit sharing"], ["shares", "Ações", "Share-based"], ["termination", "Cessação", "Termination"],
  ["post_employment", "Pós-emprego", "Post-employment"]];
const bi = (s: string) => { const [pt, en] = s.split(" / "); return t(pt, en ?? pt); };

register({
  name: "MGMT",
  title: ["Administração da empresa", "Company management"],
  needsSecurity: true,
  tails: ["EXEC", "BOARD", "FISCAL", "COMM", "PAY", "AUDIT"],
  usage: "<TICKER> MGMT [EXEC|BOARD|FISCAL|COMM|PAY|AUDIT] [ano]",
  examples: ["PETR4 MGMT", "AAPL.US MGMT", "WEGE3 MGMT PAY"],
  help: [
    "Quem administra a empresa. B3: Formulário de Referência da CVM (dados abertos) — diretoria, conselho de administração, conselho fiscal e comitês com cargo, eleição, posse, mandato, quem elegeu, presença e o currículo que a empresa escreveu; remuneração por órgão e ano (a CVM não publica por pessoa; exercício ainda não encerrado = previsão da empresa), auditor e relações familiares. Fora do Brasil: executivos do Yahoo Finance (nome, cargo, idade, remuneração total) e, nos EUA, conselheiros e diretores que arquivaram Form 4 na SEC nos últimos 24 meses (requer SEC_USER_AGENT). Clique numa pessoa para ver o que a fonte diz dela. Nada é completado por fora.",
    "Who runs the company. B3: CVM's Reference Form (open data) — executives, board of directors, fiscal council and committees with position, election, investiture, term, who elected them, attendance and the background the company wrote; pay by body and year (CVM does not publish it by person; a fiscal year not over yet = the company's forecast), auditor and family relations. Outside Brazil: executives from Yahoo Finance (name, title, age, total pay) and, in the US, the directors and officers that filed a Form 4 with the SEC in the last 24 months (needs SEC_USER_AGENT). Click a person to see what the source says about them. Nothing is filled in from elsewhere.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const tails = v.ctx.tails;
    const year = tails.find((x) => /^\d{4}$/.test(x));
    const set = (p: Page) => v.retail([...tails.filter((x) => !PAGES.some(([k]) => k === x)), p]);
    const bar = (...rows: HTMLElement[]) => withBar(v, { sec, title: t("Administração", "Company Management"), fns: [["HDS", t("Acionistas", "Shareholders")], ["INS", t("Negociações de insiders", "Insider trades")],
      ["DOCS", t("Documentos arquivados", "Filed documents")], ["CACS", t("Eventos da empresa", "Company events")], ["DESC", t("Descrição", "Description")]] }, ...rows);
    v.tool.replaceChildren(bar());
    loading(v, /\.[A-Z]+$/.test(sec) ? "Yahoo / SEC" : t("CVM (o arquivo do ano tem ~8 MB na 1ª vez)", "CVM (the year's file is ~8 MB the first time)"));
    let d: any;
    try { d = await api(`/api/mgmt/${encodeURIComponent(sec)}?${qs({ year })}`, { signal: v.signal, timeoutMs: 90_000 }); } catch (e) { return showError(v, e); }
    v.subtitle(d.name ?? sec);
    const br = d.market === "BR";
    const people: any[] = [...d.people, ...(d.filers ?? [])];
    const of = (p: Page) => people.filter((x) => x.bodies.includes(BODY_OF[p]));
    const has: Record<Page, number> = { EXEC: of("EXEC").length, BOARD: of("BOARD").length, FISCAL: of("FISCAL").length, COMM: d.committees.length, PAY: d.pay.length, AUDIT: d.auditors.length + d.family.length };
    const page = PAGES.find(([k]) => tails.includes(k))?.[0] ?? PAGES.find(([k]) => has[k])?.[0] ?? "EXEC";
    const tabs = PAGES.map(([k, pt, en], i) => ({ label: `${t(pt, en)}${has[k] ? ` (${has[k]})` : ""}`, n: i + 1, on: k === page, disabled: !br && (k === "FISCAL" || k === "COMM" || k === "AUDIT") || (!br && k === "PAY"), run: () => set(k) }));
    numberKeys(v, (n) => (n >= 1 && n <= tabs.length && !tabs[n - 1].disabled ? (tabs[n - 1].run(), true) : false));
    const thisYear = new Date().getFullYear();
    const years = br ? subsRow([0, 1, 2, 3].map((i) => String(thisYear - i)).map((y) => ({ label: y, on: y === String(d.year), run: () => v.retail([...tails.filter((x) => !/^\d{4}$/.test(x)), y]) }))) : null;
    v.tool.replaceChildren(bar(el("div", { class: "fa-stack" }, tabsRow(tabs), years)));

    const side = el("aside", { class: "mgm-side" });
    const kv = (k: string, x: unknown) => (x == null || x === "" ? null : el("div", { class: "mgm-kv" }, el("span", { class: "mgm-k" }, k), el("span", {}, String(x))));
    const show = (p: any) => fill(side, el("div", { class: "sect" }, p.name ?? p.committee ?? "—"),
      kv(t("Cargo", "Position"), p.position), kv(t("Outro cargo", "Other role"), p.other_role !== p.position ? p.other_role : null), kv(t("Comitê", "Committee"), p.committee), kv(t("Órgão", "Body"), p.body_text),
      kv(t("Profissão", "Profession"), p.profession), kv(t("Idade", "Age"), p.age), kv(t("Eleição", "Elected"), p.elected && date(p.elected)), kv(t("Posse", "Took office"), p.took_office && date(p.took_office)),
      kv(t("Primeiro mandato", "First term since"), p.since && date(p.since)), kv(t("Mandato", "Term"), p.term), kv(t("Mandatos seguidos", "Consecutive terms"), p.mandates),
      kv(t("Presença em reuniões", "Meeting attendance"), p.attendance == null ? null : pct(p.attendance, 0)),
      kv(t("Eleito pelo controlador", "Elected by the controller"), p.by_controller == null ? null : p.by_controller ? t("sim", "yes") : t("não", "no")),
      kv(t("Remuneração total", "Total pay"), p.pay_total == null ? null : `${big(p.pay_total)} ${d.currency ?? ""} (${p.pay_year ?? "—"})`),
      kv(t("Ações após o último Form 4 (diretas)", "Shares after the last Form 4 (direct)"), p.shares_after == null ? null : num(p.shares_after, 0)), kv(t("Último Form 4", "Last Form 4"), p.last_filing && date(p.last_filing)),
      p.link ? el("div", { class: "mgm-kv" }, el("a", { href: p.link, target: "_blank", rel: "noopener noreferrer" }, t("Abrir na SEC ↗", "Open at the SEC ↗"))) : null,
      p.basis ? kv(t("Fonte", "Source"), p.basis === "yahoo" ? "Yahoo Finance" : "SEC Form 4") : null,
      el("div", { class: "sect" }, t("Currículo", "Background")),
      p.bio ? el("p", { class: "mgm-bio" }, p.bio) : el("p", { class: "mgm-bio muted" }, t("A fonte não traz currículo.", "The source has no background text.")));

    const name: Col<any> = { key: "name", label: t("Nome", "Name"), cls: () => "mgm-name" };
    const cols: Col<any>[] = br ? [name, { key: "position", label: t("Cargo", "Position"), fmt: (x) => el("span", { class: "ellip", title: x ?? "" }, x ?? "—") },
      { key: "age", label: t("Idade", "Age"), num: true }, { key: "since", label: t("Desde", "Since"), fmt: date }, { key: "elected", label: t("Eleição", "Elected"), fmt: date }, { key: "term", label: t("Mandato até", "Term"),
        fmt: (x) => el("span", { class: "ellip", title: x ?? "" }, x ?? "—") },
      { key: "by_controller", label: t("Controlador", "Controller"), headTitle: t("Eleito pelo controlador", "Elected by the controller"), fmt: (x) => (x == null ? "—" : x ? t("sim", "yes") : t("não", "no")) },
      { key: "attendance", label: t("Presença", "Attendance"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 0)) }, { key: "profession", label: t("Profissão", "Profession") }]
      : [name, { key: "position", label: t("Cargo", "Position") }, { key: "age", label: t("Idade", "Age"), num: true },
        { key: "pay_total", label: `${t("Remuneração", "Total pay")}${d.currency ? ` (${d.currency})` : ""}`, num: true, fmt: (x) => (x == null ? "—" : big(x)) }, { key: "pay_year", label: t("Exercício", "Fiscal year"), num: true, fmt: (x) => (x == null ? "—" : String(x)) },
        { key: "shares_after", label: t("Ações (Form 4)", "Shares (Form 4)"), num: true, fmt: (x) => (x == null ? "—" : big(x)) }, { key: "last_filing", label: t("Último Form 4", "Last Form 4"), fmt: date },
        { key: "basis", label: t("Fonte", "Source"), fmt: (x) => (x === "yahoo" ? "Yahoo" : "SEC") }];
    const list = (rows: any[], c: Col<any>[]) => table(rows, c, { sortable: true, onRow: show });
    const none = (pt: string, en: string) => el("div", { class: "empty" }, t(pt, en));

    let main: HTMLElement;
    let rows: any[] = [], ecols: Col<any>[] = cols;
    if (page === "PAY") {
      rows = d.pay;
      const money: Col<any>["fmt"] = (x) => (x == null ? "—" : big(x));
      ecols = [{ key: "year_end", label: t("Exercício", "Fiscal year"), fmt: (x, r) => `${date(x)}${r.forecast ? t(" (previsto)", " (forecast)") : ""}` }, { key: "body", label: t("Órgão", "Body") },
        { key: "paid_members", label: t("Membros", "Members"), num: true, fmt: (x, r) => `${num(x, 1)}${r.members !== x && r.members != null ? ` / ${num(r.members, 1)}` : ""}`, headTitle: t("remunerados / total (média do ano)", "paid / total (year average)") },
        { key: "total", label: t("Total R$", "Total R$"), num: true, fmt: money },
        ...PARTS.filter(([k]) => rows.some((r) => r[k])).map(([k, pt, en]): Col<any> => ({ key: k, label: t(pt, en), num: true, fmt: money })),
        { key: "highest", label: t("Maior", "Highest"), num: true, fmt: money, headTitle: t("maior remuneração individual do órgão", "highest individual pay of the body") }, { key: "average", label: t("Média", "Average"), num: true, fmt: money },
        { key: "lowest", label: t("Menor", "Lowest"), num: true, fmt: money }];
      main = rows.length ? table(rows, ecols, { rowClass: (r) => (r.forecast ? "mgm-fc" : ""), onRow: (r) => fill(side, el("div", { class: "sect" }, `${r.body} ${date(r.year_end)}`), el("p", { class: "mgm-bio" }, r.note ?? t("Sem observação.", "No note."))) })
        : none("Sem remuneração informada nesse formulário", "No pay reported in this form");
    } else if (page === "COMM") {
      rows = d.committees;
      ecols = [{ key: "committee", label: t("Comitê", "Committee"), fmt: (x) => el("span", { class: "ellip", title: x ?? "" }, x ?? "—") }, name, { key: "position", label: t("Cargo", "Position") },
        { key: "elected", label: t("Eleição", "Elected"), fmt: date }, { key: "term", label: t("Mandato", "Term") }, { key: "attendance", label: t("Presença", "Attendance"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 0)) }];
      main = rows.length ? list(rows, ecols) : none("Nenhum comitê informado", "No committee reported");
    } else if (page === "AUDIT") {
      rows = d.auditors;
      ecols = [{ key: "name", label: t("Auditor", "Auditor") }, { key: "from", label: t("Desde", "Since"), fmt: date }, { key: "until", label: t("Até", "Until"), fmt: date }];
      const fam: Col<any>[] = [{ key: "manager", label: t("Administrador", "Manager") }, { key: "relation", label: t("Relação", "Relation") }, { key: "person", label: t("Pessoa", "Person") }, { key: "role", label: t("Cargo", "Role") }];
      main = el("div", {}, rows.length ? table(rows, ecols, { onRow: (r) => fill(side, el("div", { class: "sect" }, r.name), kv(t("Serviço", "Service"), r.service), kv(t("Honorários", "Fees"), r.fees), kv(t("Motivo da troca", "Reason of change"), r.change_reason)) })
        : none("Auditor não informado", "Auditor not reported"),
        el("div", { class: "sect" }, t("Relações familiares entre administradores", "Family relations between managers")), d.family.length ? table(d.family, fam) : none("Nenhuma informada", "None reported"),
        el("div", { class: "sect" }, t("Responsáveis pelo formulário", "Signers of the form")), ...d.signers.map((s: any) => el("div", { class: "mgm-kv" }, el("span", { class: "mgm-k" }, s.position ?? "—"), el("span", {}, s.name ?? "—"))));
    } else {
      rows = of(page);
      main = rows.length ? list(rows, cols) : none(page === "BOARD" ? "Nenhum conselheiro nessa fonte" : "Ninguém nessa fonte", page === "BOARD" ? "No director in this source" : "Nobody in this source");
    }
    if (!people.length && !d.pay.length) return emptyState(v, "Sem dados de administração", "No management data", [`${sec} HDS`]);
    const strip = kvStrip(br ? [[t("Entregue à CVM", "Received by CVM"), d.received ? date(d.received) : null], [t("Versão", "Version"), String(d.version)], [t("Diretores", "Executives"), String(has.EXEC)], [t("Conselheiros", "Directors"), String(has.BOARD)],
      [t("Auditor", "Auditor"), d.auditors.find((a: any) => !a.until)?.name ?? null]]
      : [[t("Executivos", "Executives"), String(has.EXEC)], [t("Conselheiros", "Directors"), has.BOARD ? String(has.BOARD) : null], [t("Funcionários", "Employees"), d.employees == null ? null : num(d.employees, 0)], [t("Sede", "Headquarters"), [d.city, d.country].filter(Boolean).join(", ") || null],
        [t("Risco de governança (Yahoo/ISS, 1–10)", "Governance risk (Yahoo/ISS, 1–10)"), d.governance?.overallRisk != null ? String(d.governance.overallRisk) : null]]);
    const notes = [...(d.missing ?? []).map(bi), ...(d.errors ?? []).map((e: string) => bi(e))];
    fill(v.body, el("div", { class: "mgm" }, strip, el("div", { class: "mgm-cols" }, el("div", { class: "mgm-main" }, main), side),
      notes.length ? el("div", { class: "mgm-notes" }, ...notes.map((n) => el("div", {}, `• ${n}`))) : null));
    if (rows.length && page !== "PAY" && page !== "AUDIT") show(rows[0]); else fill(side, el("p", { class: "mgm-bio muted" }, t("Clique numa linha para ver o detalhe.", "Click a row for its detail.")));
    v.setExport(() => tableExport(`${sec}_mgmt_${page.toLowerCase()}`, rows, ecols));
    v.status({ source: d.source, event: d.as_of ?? undefined, published: d.received ?? undefined, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
  },
});
