// ASK plan card: the worker's planner sends {pt, en} texts; the card must show them, never "[object Object]".
import assert from "node:assert/strict";
import { biText, planView } from "../src/askplan.ts";

assert.equal(biText({ pt: "Olá", en: "Hello" }, "en"), "Hello");
assert.equal(biText({ pt: "Olá", en: "Hello" }, "pt"), "Olá");
assert.equal(biText({ pt: "Só pt" }, "en"), "Só pt");
assert.equal(biText("plain", "en"), "plain");
assert.equal(biText(null, "pt"), "");
assert.equal(biText({ x: 1 }, "pt"), "");

// Shape of aiplan.build_plan for a free-form question (flow "custom", goal null), as in the reported screenshot.
const custom = {
  flow: "custom", goal: null, objective: { pt: "Responder: Build me a workspace", en: "Answer: Build me a workspace" },
  steps: [
    { id: "sectorpanel", title: { pt: "Painel do setor", en: "Sector panel" }, status: "pending" },
    { id: "ncy", title: { pt: "Ciclo de notícias", en: "News cycle" }, status: "blocked" },
  ],
  clarifications_needed: [{ field: "goal", question: { pt: "Qual é o objetivo?", en: "What is the goal?" } }],
  limitations: [{ step: "ncy", pt: "Sem fonte", en: "No source" }, { step: "ncy", pt: "Sem fonte", en: "No source" }],
};
const v = planView(custom, "en");
assert.equal(v.objective, "", "a custom flow's objective only repeats the question");
assert.deepEqual(v.steps, [{ text: "Sector panel", blocked: false }, { text: "News cycle", blocked: true }]);
assert.deepEqual(v.questions, ["What is the goal?"]);
assert.deepEqual(v.limitations, ["No source"]);
for (const s of [v.objective, ...v.steps.map((s) => s.text), ...v.questions, ...v.limitations])
  assert.ok(!s.includes("[object Object]"));

const company = planView({ flow: "company_analysis", objective: { pt: "Analisar PETR4", en: "Analyse PETR4" },
                           steps: [{ id: "profile", title: { pt: "Perfil", en: "Profile" } }] }, "pt");
assert.equal(company.objective, "Analisar PETR4");
assert.deepEqual(company.steps, [{ text: "Perfil", blocked: false }]);

// Older/simple shape still works.
const old = planView({ goal: "Compare", steps: ["a", "b"] }, "en");
assert.equal(old.objective, "Compare");
assert.deepEqual(old.steps.map((s) => s.text), ["a", "b"]);
assert.deepEqual(planView(null, "en"), { objective: "", steps: [], questions: [], limitations: [] });

console.log("askplan: ok");
