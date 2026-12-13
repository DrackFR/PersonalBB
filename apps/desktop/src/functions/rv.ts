import { api, qs } from "../api";
import { register } from "../command";
import { big, num, pct, t } from "../format";
import { openMenu } from "../menus";
import { head, menuAct, pickField, redBar } from "../screen";
import { securityHeader } from "../shell/sechead";
import { load, save } from "../state";
import { el, fill, showError, toast } from "../ui";
import { isB3, revenue } from "./secbrief";
import { mean, peerIds, type Row } from "./rv-core";
import { rvChart } from "./rv-chart";
import { rvIcon } from "./rv-icons";
import "./rv.css";

const columns: Record<string, string> = {
  market_cap: "Mkt Cap", price: "Last Px", change_1d: "Chg Pct\n1D", change_1m: "Chg Pct\n1M",
  rev_growth: "Rev YoY\nTTM", eps_growth: "EPS YoY\nTTM", pe: "P/E", roe: "ROE", dy: "Dvd 12M\nYld",
  ev: "EV", pvp: "P/B", ev_ebitda: "EV/EBITDA", ev_revenue: "EV/Rev", roic: "ROIC",
  gross_margin: "Gross\nMargin", ebitda_margin: "EBITDA\nMargin", net_margin: "Net\nMargin",
  change_3m: "Chg Pct\n3M", change_6m: "Chg Pct\n6M", change_1y: "Chg Pct\n1Y",
  eps: "EPS\nTTM", eps_next: "EPS Est\nNext FY", n_analysts: "Analysts", target_mean: "Avg Target",
  target_low: "Low Target", target_high: "High Target", target_upside: "Upside",
  shares: "Shares", float_shares: "Float", float_pct: "Float %", debt_equity: "Debt/Eq", net_debt_ebitda: "Net Debt/\nEBITDA",
};
const overview = Object.keys(columns).slice(0, 9);
const groups = [
  overview, "market_cap ev pe pvp ev_ebitda ev_revenue roic gross_margin ebitda_margin net_margin".split(" "),
  ["social", "audit", "board", "overall"],
  "market_cap price change_1d change_1m change_3m change_6m change_1y".split(" "),
  "price eps eps_growth eps_next pe n_analysts target_low target_mean target_high target_upside".split(" "),
  "market_cap price shares float_shares float_pct".split(" "),
  "market_cap ev debt_equity net_debt_ebitda ev_ebitda ebitda_margin net_margin".split(" "),
];
const esg: Record<string, string> = {social: "WBA Social\n/ 20", audit: "ISS\nAudit", board: "ISS\nBoard", overall: "ISS\nOverall"};
const percent = /^(change_|rev_growth|eps_growth|roe|roic|dy|.*_margin|target_upside|float_pct)/;
const money = ["market_cap", "price", "ev", "eps", "eps_next", "target_mean", "target_high", "target_low"];
const formatted = (k: string, n: unknown) => typeof n !== "number" ? "--" :
  percent.test(k) ? pct(n, 2) : ["market_cap","ev","shares","float_shares"].includes(k) ? big(n, 2) : num(n, k === "n_analysts" ? 0 : 2);

interface Data {
  target: Row; peers: Row[]; missing: string[]; currency: string; source: string; ingested_at: string;
  stale: boolean; selection: { level?: string; sector?: string };
}

register({
  name: "RV",
  title: ["Avaliação relativa", "Relative Valuation"],
  needsSecurity: true,
  usage: "RV <ticker> [peer ...]",
  examples: ["VOW.DE RV", "PETR4 RV PRIO3 RECV3", "AAPL.US RV"],
  help: [
    "Compara uma empresa com pares por indústria, setor ou lista própria. Use o lápis para editar e salvar os pares por ativo. O piso de capitalização em milhões filtra os pares carregados. O prêmio compara o múltiplo da empresa à média dos pares positivos na mesma data. O P/L futuro pode incluir estimativas modeladas. Passe o mouse no gráfico para ver as fontes.",
    "Compares a company with industry, sector or custom peers. Use the pencil to edit and save peers per security. The market cap floor in millions filters loaded peers. Premium compares the company multiple with the mean of positive peer multiples on the same date. Forward P/E may include modeled estimates. Hover over the chart for sources.",
  ],
  async render(v) {
    const security = v.ctx.security!;
    const sec = security.replace(/\.YF$/, "");
    const key = "pbb.rv." + sec;
    const prefs = load(key, { peers: [] as string[], source: "industry", region: "global", count: 8, usd: false, floor: 0 });
    const typed = peerIds(v.ctx.tails.join(" "), sec);
    if (typed.length > 30) return showError(v,new Error(t("Máximo de 30 pares","At most 30 peers")));
    if (typed.length) Object.assign(prefs, {peers: typed, source: "custom"});
    const custom = load<string[]>("pbb.rv.columns", overview).filter(k => columns[k]);
    const tabs = [t("Visão geral","Overview"), t("Comparáveis","Comp Sheets"), "ESG", t("Mercados","Markets"), t("Prévia LPA","EPS Preview"), t("Acionistas","Ownership"), t("Crédito","Credit"), t("Personalizar","Custom")];
    const labels: Record<string,string> = {industry: t("Indústria (Auto)", "Industry (Auto)"), sector: t("Setor (Auto)", "Sector (Auto)"), custom: t("Personalizado", "Custom")};
    let data: Data | undefined, peers: Row[] = [], tab = 0, sort = "", desc = true;
    const panel = el("div", {class:"rv"});
    const segments = el("div", {class:"rv-segments"});
    const chart = el("div", {class:"rv-chart"});
    const nav = el("div", {class:"rv-tabs"});
    const grid = el("div", {class:"rv-grid"});
    const footer = el("div", {class:"rv-footer"});
    const editor = el("div", {class:"rv-editor", hidden:true});
    const filters = el("div", {class:"rv-filters"});
    const updateChart = rvChart(chart, v.signal, sec);
    const refresh = () => { save(key, prefs); v.retail([]); };

    function edit() {
      const input = el("input", {value: (prefs.source === "custom" ? prefs.peers : data?.peers.map(r => r.ticker) ?? prefs.peers).join(", "),
        placeholder:"BMW.DE, MBG.DE, F.US", "aria-label":t("Pares","Peer tickers")});
      const apply = () => {
        const ids = peerIds(input.value, sec);
        if (!ids.length || ids.length > 30 || ids.some(s => !isB3(s) && !/^[A-Z0-9][A-Z0-9.-]{0,14}\.[A-Z]{1,4}$/.test(s)))
          return toast(t("Informe de 1 a 30 pares. Ex. PRIO3, BMW.DE", "Enter 1–30 peers, e.g. F.US, BMW.DE"));
        Object.assign(prefs, {source:"custom", peers:ids});
        refresh();
      };
      input.onkeydown = e => {
        e.stopPropagation();
        if (e.key === "Enter") apply();
        if (e.key === "Escape") editor.hidden = true;
      };
      fill(editor, input, el("button",{onclick:apply}, t("Aplicar","Apply")),
        el("button",{onclick:() => editor.hidden = true}, t("Cancelar","Cancel")));
      editor.hidden = false;
      input.focus();
    }

    function chooseColumns(anchor: HTMLElement) {
      openMenu(anchor, Object.entries(columns).map(([k,label]) => ({
        label: label.replace("\n"," "), checked:custom.includes(k), disabled:custom.length === 1 && custom.includes(k),
        run:() => {
          if (custom.includes(k)) custom.splice(custom.indexOf(k),1); else custom.push(k);
          save("pbb.rv.columns", custom);
          tab = 7; sort = ""; table();
        },
      })));
    }

    function controls() {
      const cap = el("input", {type:"number", min:0, value:prefs.floor, title:t("Capitalização mínima em milhões","Minimum market cap in millions"), "aria-label":"Mkt Cap > (M)"});
      cap.onchange = () => {
        prefs.floor = Math.max(0, Number(cap.value) || 0);
        cap.value = String(prefs.floor);
        save(key,prefs); filterRows();
      };
      cap.onkeydown = e => { if (e.key === "Enter") cap.blur(); };
      const manual = prefs.source === "custom";
      const local = String(data?.target.listing_currency || data?.target.currency || t("Local","Local"));
      fill(filters, el("label",{},t("Pares","Comp Source"), pickField(labels[prefs.source], () => [
        ...Object.entries(labels).map(([id,label]) => ({label, checked:prefs.source === id, run:() => {
          if (id === "custom" && !prefs.peers.length) return edit();
          prefs.source = id; refresh();
        }})), {label:t("Editar pares…","Edit peers…"),run:edit},
      ])), el("button",{class:"rv-pencil",onclick:edit,title:t("Editar pares","Edit peers"),"aria-label":t("Editar pares","Edit peers")},rvIcon("pencil")),
      el("label",{},t("Região","Region"),pickField(manual ? labels.custom : prefs.region === "global" ? "Global" : t("Mesmo mercado","Same market"),
        () => ["global","market"].map(id => ({label:id === "global" ? "Global" : t("Mesmo mercado","Same market"),checked:!manual && prefs.region === id,
          run:() => {prefs.region = id; if (manual) prefs.source = "industry"; refresh();}})), "rv-region")),
      el("label",{}, "Mkt Cap > ", cap), el("label",{},t("Moeda","Curr"),pickField(prefs.usd ? "USD" : local, () =>
        [false,true].map(usd => ({label:usd ? "USD" : local + t(" (listagem)"," (listing)"),checked:usd === prefs.usd,run:() => {
          prefs.usd = usd; prefs.floor = 0; refresh();
        }})))));
    }

    const settings = () => [
      {label:t("Editar pares…","Edit peers…"),run:edit},
      ...[5,8,10,15,20,30].map(n => ({label:n + t(" pares automáticos"," automatic peers"),checked:prefs.count === n,disabled:prefs.source === "custom",run:() => {prefs.count = n;refresh();}})),
      {label:t("Atualizar","Refresh"),run:() => v.retail(v.ctx.tails)},
    ];
    v.tool.replaceChildren(head(redBar({sec:security, acts:[
      menuAct(null,t("Exportar","Export"),() => [{label:"Excel (.csv)",disabled:!data || !v.exportCsv,run:() => v.exportCsv?.()}]),
      menuAct(null,t("Configurações","Settings"),settings),
    ]}),filters,editor));
    v.tool.firstElementChild?.classList.add("rv-head");
    securityHeader(v,{sec:security,terminal:true});
    controls();
    fill(panel, el("div",{class:"rv-top"},segments,chart),nav,grid,footer);
    fill(v.body,panel);
    function segment(label:string, share:number|null, action?:()=>void) {
      return el("div",{class:"rv-segment",title:label,onclick:action,style:{cursor:action?"pointer":"default"}},
        el("span",{},label),el("span",{},action ? rvIcon("bi") : null, share == null ? "--" : pct(share,0)),
        el("i",{style:{width:Math.min(100,Math.max(0,(share ?? 0)*100))+"%"}}));
    }
    fill(segments,el("div",{class:"rv-title"},el("span",{},t("Segmento","Segment")),t("Receita %","Revenue %")),segment(t("Empresa","Whole Firm"),1));
    if (isB3(sec)) void revenue(sec).then(d => {
      if (!d || v.signal.aborted) return;
      segments.title = [d.source,d.year].join(" ");
      for (const a of d.acts) segments.append(segment(a.label,a.share,() => v.run(sec+" SEGM")));
    });

    const scored = new Set<string>();
    async function scores(rows:Row[]) {
      for (const row of rows) {
        if (v.signal.aborted || tab !== 2) break;
        if (scored.has(row.ticker)) continue;
        scored.add(row.ticker);
        try {
          const d = await api(`/api/esg/${encodeURIComponent(row.ticker)}/scores`,{signal:v.signal});
          Object.assign(row,{social:d.wba?.score,audit:d.iss?.audit,board:d.iss?.board,overall:d.iss?.overall});
          if (tab === 2 && !v.signal.aborted) table();
        } catch { /* Keep uncovered scores empty. */ }
      }
    }
    function table() {
      const gear = el("button",{title:t("Colunas","Columns"),onclick:() => chooseColumns(gear)},rvIcon("gear"));
      fill(nav,...tabs.map((label,i) => el("button",{class:i===tab?"active":"",onclick:() => {
        tab=i; sort=""; table();
        if (data && i===2) void scores([data.target,...peers]);
      }},label)),gear);
      if (!data) return fill(grid,t("Carregando dados...","Loading Data..."));
      grid.classList.toggle("rv-overview",tab === 0);
      const keys = groups[tab] ?? custom;
      const sorted = [...peers];
      if (sort) sorted.sort((a,b) => {
        const x = a[sort], y = b[sort];
        if (x == null || y == null) return Number(x == null)-Number(y == null);
        return (desc?-1:1)*(typeof x === "number" && typeof y === "number" ? x-y : String(x).localeCompare(String(y)));
      });
      const rows = [data.target,...sorted];
      const avg = keys.map(k => mean(peers.map(r => r[k])));
      const caption = (k:string) => (columns[k] ?? esg[k]) + (money.includes(k) ? "\n("+data!.currency+")":"");
      const source = data.selection.level === "sector" ? labels.sector : labels[prefs.source];
      const th = (k:string,label:string) => el("th",{onclick:() => {
        desc = sort === k ? !desc : k !== "name"; sort=k; table();
      }},label,sort===k?(desc?" ▾":" ▴"):"");
      const summary = el("tr",{class:"rv-avg"},el("td"),el("td",{},t("Média","Average")),...keys.map((k,i) => el("td",{},formatted(k,avg[i]))));
      const body = rows.map((r,i) => el("tr",{class:i?"":"rv-company",title:r.ticker+" · "+(r.name ?? ""),
        onclick:() => v.run(r.ticker+(tab===2?" ESG":" DESC"))},
        el("td",{},(101+i)+")",rvIcon("row")),el("td",{},(r.name || r.ticker).toUpperCase()),
        ...keys.map(k => el("td",{class:k.startsWith("change_") && typeof r[k]==="number" ? r[k]>0?"up":r[k]<0?"down":"":""},formatted(k,r[k])))));
      fill(grid,el("table",{style:{minWidth:(245+keys.length*65)+"px"}},el("thead",{},el("tr",{},el("th",{},rvIcon("header")),th("name",t("Nome","Name")+"\n("+source+")"),...keys.map(k => th(k,caption(k))))),
        el("tbody",{},summary,...body)));
      const note = [data.stale?t("Cache antigo","Stale cache"):"", data.missing.length?t("Ausentes ","Missing ")+data.missing.join(", "):"",
        !peers.length?t("Nenhum par","No peers"):"",tab===2?"WBA · ISS":data.source, data.selection.sector, peers.length+t(" pares"," peers"),
        t("Piso em milhões", "Cap floor in millions")].filter(Boolean).join(" · ");
      fill(footer,note);
      footer.title=note;
      v.setExport(() => ({name:"RV_"+sec,header:["Ticker","Name",...keys.map(k => caption(k).replace("\n"," "))],
        rows:[["",t("Média","Average"),...avg],...rows.map(r => [r.ticker,r.name,...keys.map(k => r[k])])]}));
    }

    function filterRows() {
      if (!data) return;
      peers = data.peers.filter(r => !prefs.floor || Number(r.market_cap)>prefs.floor*1e6);
      table();
      if (tab===2) void scores([data.target,...peers]);
      void updateChart([data.target.ticker,...peers.map(p => p.ticker)]);
    }
    table();
    try {
      data = await api<Data>(`/api/compfree/${encodeURIComponent(sec)}?${qs({rv:"1",scope:prefs.region,by:prefs.source,n:prefs.count,
        peers:prefs.source==="custom"?prefs.peers.join(","):undefined,ccy:prefs.usd?"USD":undefined})}`,{signal:v.signal,timeoutMs:90000});
      if (v.signal.aborted) return;
      v.status({source:data.source,ingested:data.ingested_at});
      controls(); filterRows();
    } catch(e) { showError(v,e); }
  },
});
