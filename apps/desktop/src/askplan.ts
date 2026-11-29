// ASK's plan card (the "plan" event of /api/ai/ask, built by the worker's aiplan.build_plan). The planner sends every
// user-facing text as {pt, en} (step titles, objective, clarifying questions, limitations), so the panel must pick the
// language instead of printing the object ("[object Object]"). Pure, so tests/askplan.test.ts can run it under node.

export type Lang = "pt" | "en";

/** Text of a bilingual {pt, en} value (or a plain string) in `lang`, falling back to the other language. */
export function biText(v: unknown, lang: Lang): string {
  if (v == null) return "";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    const other: Lang = lang === "en" ? "pt" : "en";
    for (const k of [lang, other]) if (typeof o[k] === "string" && o[k]) return o[k] as string;
  }
  return "";
}

export interface PlanStepView { text: string; blocked: boolean }
export interface PlanView { objective: string; steps: PlanStepView[]; questions: string[]; limitations: string[] }

/** What the plan card shows. Accepts the worker's plan and the older {goal, steps: string[]} shape. */
export function planView(plan: any, lang: Lang): PlanView {
  const p = plan && typeof plan === "object" ? plan : {};
  // A free-form question's objective is "Answer: <the question>", which only repeats the message above it.
  const objective = p.flow === "custom" ? "" : biText(p.objective, lang) || (typeof p.goal === "string" && !p.objective ? p.goal : "");
  const steps = (Array.isArray(p.steps) ? p.steps : []).map((s: any): PlanStepView => {
    if (typeof s === "string") return { text: s, blocked: false };
    const text = biText(s?.title, lang) || biText(s?.label, lang) || biText(s?.description, lang) || String(s?.id ?? "");
    return { text, blocked: s?.status === "blocked" };
  }).filter((s: PlanStepView) => s.text);
  const qs = Array.isArray(p.clarifications_needed) ? p.clarifications_needed.map((c: any) => biText(c?.question ?? c, lang)) : [];
  if (p.clarifying_question || p.question) qs.unshift(biText(p.clarifying_question ?? p.question, lang));
  const lims = (Array.isArray(p.limitations) ? p.limitations : []).map((l: any) => biText(l, lang));
  const uniq = (xs: string[]) => [...new Set(xs.filter(Boolean))];
  return { objective, steps, questions: uniq(qs), limitations: uniq(lims) };
}
