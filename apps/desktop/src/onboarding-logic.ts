// Goal-first onboarding (PBB-04A): the DOM-free part of onboarding.ts. A three-step state machine (goal -> optional keys ->
// starter workspace), the per-goal catalogue (relevant connectors, keyless public sources, starter workspaces), the
// real-vs-synthetic data labelling and the telemetry mapping. Pure on purpose: Node tests cover every branch
// (tests/onboarding.test.ts), onboarding.ts only renders it. Imports nothing but aitrace (no settings, no DOM).
import { traceEvent, type TraceEventInput } from "./aitrace";

export type Lang = "pt" | "en";
export type Pair = readonly [pt: string, en: string];
export const pick = (p: Pair, lang: Lang): string => (lang === "en" ? p[1] : p[0]);

export type OnboardingGoal = "company" | "market" | "portfolio";
export const GOALS: readonly OnboardingGoal[] = ["company", "market", "portfolio"];
export type OnboardingStep = 1 | 2 | 3;

/** How a piece of data got here, so synthetic data is never shown as a market quote. */
export type DataKind = "public" | "personal" | "demo";

/** The only synthetic security the onboarding offers. Always shown with this exact label. */
export const DEMO_LABEL = "DEMO3 (FIXTURE)";
export const DEMO_COMMAND = "DEMO3 CHART";

// ---------------------------------------------------------------------------------------------------------------------
// Catalogue

export interface ConnectorInfo {
  /** Connector id in connectors.py. */
  id: string;
  /** Functions it unlocks (shown as mnemonics). */
  fns: string;
  what: Pair;
  /** "key" = an API key; "identity" = not a key, the provider wants a name and e-mail in the request header. */
  kind: "key" | "identity";
}

/** Optional connectors worth offering on day one (every one is optional; none is needed for the public data below). */
export const CONNECTORS: Record<string, ConnectorInfo> = {
  brapi: { id: "brapi", kind: "key", fns: "W · CHART · DIV · GD",
    what: ["Cotações, histórico, proventos e fundamentos da B3. Sem token o histórico gratuito é de ~3 meses.",
           "B3 quotes, price history, dividends and fundamentals. Without a token the free history is ~3 months."] },
  fred: { id: "fred", kind: "key", fns: "MACRO US · SERIES FRED: · CURVE US",
    what: ["Macro dos EUA: juros, inflação, emprego e milhares de séries do Fed de St. Louis.",
           "US macro: rates, inflation, jobs and thousands of St. Louis Fed series."] },
  finnhub: { id: "finnhub", kind: "key", fns: "ERN · CN · NEWS US",
    what: ["EUA: cotação ao vivo, perfil, múltiplos, consenso de analistas e notícias.",
           "US: live quote, profile, multiples, analyst consensus and news."] },
  tiingo: { id: "tiingo", kind: "key", fns: "CHART · DIV (US)",
    what: ["EUA: preços diários ajustados e dividendos para gráficos e análises de ativos americanos.",
           "US: adjusted daily prices and dividends for charts and analytics of US securities."] },
  edgar: { id: "edgar", kind: "identity", fns: "FIN · DOCS · ALRT (US)",
    what: ["SEC EDGAR: lista de tickers, 10-K/10-Q e 8-K. Não é chave: a SEC exige seu nome e e-mail no cabeçalho.",
           "SEC EDGAR: ticker list, 10-K/10-Q and 8-K. Not a key: the SEC requires your name and e-mail in the request header."] },
  coingecko: { id: "coingecko", kind: "key", fns: "CRYPTO",
    what: ["Cripto: monitor por valor de mercado e perfil das moedas (opcional; sem chave o limite é baixo).",
           "Crypto: market-cap monitor and coin profiles (optional; without a key the rate limit is low)."] },
  anthropic: { id: "anthropic", kind: "key", fns: "ASK · NEWS ✦ · DOCS ✦",
    what: ["IA sobre os seus dados: perguntas com citação, resumos de documentos e notícias, SQL em linguagem natural (pago por uso, com teto diário).",
           "AI over your data: cited answers, filing and news summaries, natural-language SQL (pay per use, with a daily cap)."] },
};

/** The AI connector is never mixed with the data connectors: it is its own optional block, off until a key is set. */
export const AI_CONNECTOR_ID = "anthropic";

export interface PublicSource {
  id: string;
  name: string;
  covers: Pair;
  fns: string;
  /** "none" works at once; "manual-import" works after the user imports the file by hand. Neither needs a key. */
  setup: "none" | "manual-import";
}

/** Real public data that works with zero keys (CVM, BCB, B3 COTAHIST). SEC EDGAR is NOT here: it needs a contact identity. */
export const PUBLIC_SOURCES: Record<string, PublicSource> = {
  cvm: { id: "cvm", name: "CVM Dados Abertos", setup: "none", fns: "DESC · FIN · DOCS",
    covers: ["Cadastro de companhias, demonstrações (DFP/ITR) e documentos", "Company register, financial statements (DFP/ITR) and filings"] },
  bcb: { id: "bcb", name: "Banco Central (SGS)", setup: "none", fns: "MACRO BR · SERIES SGS:",
    covers: ["Macro do Brasil: Selic, IPCA, câmbio e milhares de séries", "Brazil macro: Selic, IPCA, FX and thousands of series"] },
  b3: { id: "b3", name: "B3 COTAHIST", setup: "manual-import", fns: "CHART · W",
    covers: ["Histórico diário completo da B3, importado à mão do arquivo oficial", "Full daily B3 history, imported by hand from the official file"] },
};

export type StarterDataKind = DataKind;

export interface Starter {
  /** The built-in workspace key (VIEWS in panels.ts) or "demo". */
  id: string;
  /** Workspace to open, or null (the demo opens a command instead). */
  workspace: string | null;
  /** Command to run after (the demo's DEMO3 chart). */
  command: string | null;
  data: StarterDataKind;
  blurb: Pair;
  fns: readonly string[];
  /** On-screen label for entries that are not a built-in workspace (the demo); built-ins use VIEW_LABELS. */
  label?: Pair;
}

const demoStarter: Starter = {
  id: "demo", workspace: null, command: DEMO_COMMAND, data: "demo", fns: ["CHART"],
  label: [`Demonstração com ${DEMO_LABEL}`, `Demo with ${DEMO_LABEL}`],
  blurb: [`Um gráfico do ativo sintético ${DEMO_LABEL}, para conhecer a tela sem dados reais. Não são cotações de mercado.`,
          `A chart of the synthetic security ${DEMO_LABEL} to learn the screen without real data. Not market quotes.`],
};

export interface GoalDef {
  id: OnboardingGoal;
  title: Pair;
  blurb: Pair;
  /** Optional data connectors for this goal, in display order (never includes the AI connector). */
  connectors: readonly string[];
  /** Keyless public sources relevant to this goal. */
  publicSources: readonly string[];
  /** Recommended first, the demo last. */
  starters: readonly Starter[];
  /** Value of meta.goal in telemetry (aitrace.ts only lets a fixed set of words through). */
  trace: "analysis" | "overview" | "workspace";
}

export const GOAL_DEFS: Record<OnboardingGoal, GoalDef> = {
  company: {
    id: "company", trace: "analysis",
    title: ["Analisar uma empresa", "Research a company"],
    blurb: ["Descrição, demonstrações, gráfico, comparáveis e documentos de um ativo", "Description, financials, chart, comparables and filings of one security"],
    connectors: ["brapi", "edgar", "finnhub", "tiingo"],
    publicSources: ["cvm", "b3"],
    starters: [
      { id: "recipe:company", workspace: "recipe:company", command: null, data: "public", fns: ["DESC", "FIN", "CHART", "COMP", "DOCS", "EST"],
        blurb: ["Descrição, demonstrações, gráfico, comparáveis, documentos e estimativas do mesmo ativo", "Description, financials, chart, comparables, filings and estimates of one security"] },
      { id: "Sec Analysis", workspace: "Sec Analysis", command: null, data: "public", fns: ["DESC", "FIN", "CHART", "CN"],
        blurb: ["Quatro painéis ligados: descrição, demonstrações, gráfico e notícias do ativo", "Four linked panels: description, financials, chart and news of the security"] },
      demoStarter,
    ],
  },
  market: {
    id: "market", trace: "overview",
    title: ["Acompanhar mercado e macro", "Follow market & macro"],
    blurb: ["Juros, inflação, câmbio, curva e o monitor do dia", "Rates, inflation, FX, the curve and the day's monitor"],
    connectors: ["fred", "brapi", "coingecko"],
    publicSources: ["bcb", "cvm", "b3"],
    starters: [
      { id: "recipe:macro", workspace: "recipe:macro", command: null, data: "public", fns: ["GMM", "CAL", "FOCUS", "CURVE"],
        blurb: ["Monitor global, agenda, Focus e curva de juros", "Global monitor, calendar, Focus survey and the yield curve"] },
      { id: "Macro", workspace: "Macro", command: null, data: "public", fns: ["MACRO", "SERIES", "BOND"],
        blurb: ["Macro do Brasil, Selic, IPCA e um título público", "Brazil macro, Selic, IPCA and a government bond"] },
      { id: "Main", workspace: "Main", command: null, data: "public", fns: ["W", "CHART", "GD", "NEWS"],
        blurb: ["Monitor W, gráfico, painel gráfico e notícias", "W monitor, chart, graphic dashboard and news"] },
      demoStarter,
    ],
  },
  portfolio: {
    id: "portfolio", trace: "workspace",
    title: ["Organizar carteira e teses", "Portfolio & theses"],
    blurb: ["Posições, desempenho, risco e as suas teses num só lugar", "Positions, performance, risk and your theses in one place"],
    connectors: ["brapi", "tiingo", "coingecko"],
    publicSources: ["cvm", "b3", "bcb"],
    starters: [
      { id: "recipe:portfolio", workspace: "recipe:portfolio", command: null, data: "personal", fns: ["PORT", "PERF", "RISK", "EXPO", "ATTR"],
        blurb: ["Posições, desempenho, risco, exposições e atribuição (usa as suas posições; começa vazia)", "Positions, performance, risk, exposures and attribution (uses your positions; starts empty)"] },
      { id: "Main", workspace: "Main", command: null, data: "public", fns: ["W", "CHART", "GD", "NEWS"],
        blurb: ["Monitor W, gráfico, painel gráfico e notícias", "W monitor, chart, graphic dashboard and news"] },
      demoStarter,
    ],
  },
};

export const isGoal = (v: unknown): v is OnboardingGoal => typeof v === "string" && (GOALS as readonly string[]).includes(v);

/** Optional data connectors for a goal (the AI connector excluded: see aiConnector()). */
export function connectorsForGoal(goal: OnboardingGoal): ConnectorInfo[] {
  return GOAL_DEFS[goal].connectors.map((id) => CONNECTORS[id]).filter((c): c is ConnectorInfo => !!c && c.id !== AI_CONNECTOR_ID);
}

export const aiConnector = (): ConnectorInfo => CONNECTORS[AI_CONNECTOR_ID];

export function publicSourcesForGoal(goal: OnboardingGoal): PublicSource[] {
  return GOAL_DEFS[goal].publicSources.map((id) => PUBLIC_SOURCES[id]).filter((s): s is PublicSource => !!s);
}

export function startersForGoal(goal: OnboardingGoal): readonly Starter[] { return GOAL_DEFS[goal].starters; }

/** The workspace recommended first for a goal (a real one, never the demo). */
export const recommendedStarter = (goal: OnboardingGoal): Starter => GOAL_DEFS[goal].starters.find((s) => s.data !== "demo")!;

// ---------------------------------------------------------------------------------------------------------------------
// Real vs synthetic data labelling

export interface DataBadge { kind: DataKind; text: string; tone: "ok" | "info" | "warn" }

export function dataBadge(kind: DataKind, lang: Lang): DataBadge {
  if (kind === "demo") return { kind, tone: "warn", text: lang === "en" ? `${DEMO_LABEL} · synthetic, not real quotes` : `${DEMO_LABEL} · sintético, não são cotações reais` };
  if (kind === "personal") return { kind, tone: "info", text: lang === "en" ? "Your own data" : "Os seus dados" };
  return { kind, tone: "ok", text: lang === "en" ? "Real public data" : "Dados públicos reais" };
}

export const isDemoStarter = (s: Pick<Starter, "data">): boolean => s.data === "demo";

/** The sentence under the "Continue without keys" button: what you get, and that DEMO3 is synthetic. */
export function publicModeNote(lang: Lang): string {
  return lang === "en"
    ? `Real public data (CVM, BCB, B3 COTAHIST) works with no key. ${DEMO_LABEL} is a synthetic demo security — never a market quote.`
    : `Os dados públicos reais (CVM, BCB, B3 COTAHIST) funcionam sem chave. ${DEMO_LABEL} é um ativo de demonstração sintético — nunca uma cotação de mercado.`;
}

export const continueWithoutKeysLabel = (lang: Lang): string =>
  lang === "en" ? `Continue without keys (public / ${DEMO_LABEL})` : `Continuar sem chaves (modo público / ${DEMO_LABEL})`;

export const aiNote = (lang: Lang): string => lang === "en"
  ? "AI (ASK) is optional and stays off until you add a key. Your personal data is only read by ASK if you opt in under ASK → Settings."
  : "A IA (ASK) é opcional e fica desligada até você colocar uma chave. Seus dados pessoais só são lidos pelo ASK se você ativar em ASK → Ajustes.";

// ---------------------------------------------------------------------------------------------------------------------
// State machine

export type OnboardingAction = "start" | "next" | "back" | "skip" | "done" | "dismissed";
export type OnboardingStatus = "open" | "done" | "dismissed";
/** "public": nothing configured (public + demo data); "keys": the user saved at least one key here. */
export type DataMode = "public" | "keys";

export interface StarterChoice { id: string; workspace: string | null; command: string | null; demo: boolean }

export interface OnboardingState {
  step: OnboardingStep;
  goal: OnboardingGoal | null;
  mode: DataMode;
  status: OnboardingStatus;
  /** The last transition, for telemetry. */
  action: OnboardingAction;
  choice: StarterChoice | null;
}

export const initialState = (): OnboardingState => ({ step: 1, goal: null, mode: "public", status: "open", action: "start", choice: null });

const closed = (s: OnboardingState) => s.status !== "open";

/** Pick a goal on step 1 (the cards): goes to step 2. Elsewhere it only changes the goal. An unknown goal is ignored. */
export function selectGoal(s: OnboardingState, goal: OnboardingGoal): OnboardingState {
  if (closed(s) || !isGoal(goal)) return s;
  return { ...s, goal, step: s.step === 1 ? 2 : s.step, action: "next", choice: null };
}

/** Footer "Next": 1 -> 2 needs a goal, 2 -> 3; step 3 stays (the next move there is complete()). */
export function nextStep(s: OnboardingState): OnboardingState {
  if (closed(s) || s.step === 3 || (s.step === 1 && !s.goal)) return s;
  return { ...s, step: (s.step + 1) as OnboardingStep, action: "next" };
}

export function prevStep(s: OnboardingState): OnboardingState {
  if (closed(s) || s.step === 1) return s;
  return { ...s, step: (s.step - 1) as OnboardingStep, action: "back" };
}

/** "Continue without keys": straight to the starter workspaces on public + demo data, no key set. Without a goal it
 *  assumes "company". */
export function continueWithoutKeys(s: OnboardingState): OnboardingState {
  if (closed(s)) return s;
  return { ...s, goal: s.goal ?? "company", step: 3, mode: "public", action: "next" };
}

/** A key was saved and tested in step 2. */
export function markKeySaved(s: OnboardingState): OnboardingState {
  return closed(s) || s.mode === "keys" ? s : { ...s, mode: "keys" };
}

/** "Not now" in the footer. */
export function skip(s: OnboardingState): OnboardingState {
  return closed(s) ? s : { ...s, status: "dismissed", action: "skip" };
}

/** Esc or the × button. */
export function dismiss(s: OnboardingState): OnboardingState {
  return closed(s) ? s : { ...s, status: "dismissed", action: "dismissed" };
}

/** Choose a starter workspace (its id) of the current goal and finish. An id that is not offered for the goal is ignored. */
export function complete(s: OnboardingState, starterId: string): OnboardingState {
  if (closed(s)) return s;
  const goal = s.goal ?? "company";
  const st = GOAL_DEFS[goal].starters.find((x) => x.id === starterId);
  if (!st) return s;
  return { ...s, goal, step: 3, status: "done", action: "done",
    choice: { id: st.id, workspace: st.workspace, command: st.command, demo: st.data === "demo" } };
}

// ---------------------------------------------------------------------------------------------------------------------
// Telemetry (aitrace.ts whitelists meta keys and string values: only enum words and small integers get through)

export interface OnboardingTrace {
  action: OnboardingAction;
  step: OnboardingStep;
  goal: OnboardingGoal | null;
  mode?: DataMode;
}

export const traceOf = (s: OnboardingState): OnboardingTrace => ({ action: s.action, step: s.step, goal: s.goal, mode: s.mode });

export function toTraceEvent(ev: OnboardingTrace): TraceEventInput {
  const meta: Record<string, unknown> = { onboarding_step: ev.step, onboarding_action: ev.action };
  if (ev.goal && isGoal(ev.goal)) meta.goal = GOAL_DEFS[ev.goal].trace;
  if (ev.mode) meta.mode = ev.mode === "keys" ? "manual" : "auto";
  const phase = ev.action === "done" ? "onboarding_done" : ev.action === "skip" || ev.action === "dismissed" ? "onboarding_dismissed" : "onboarding_step";
  return { phase, flow: "onboarding", meta };
}

/** Fire-and-forget; never throws (traceEvent swallows its own errors). */
export function emitOnboardingTrace(ev: OnboardingTrace): void {
  traceEvent(toTraceEvent(ev));
}
