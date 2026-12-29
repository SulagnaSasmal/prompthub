"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Evaluation, GovernanceCheck, RiskLevel, TestCase } from "@/lib/types";
import { METRICS } from "@/components/evaluation/ScoreCard";

const CHECK_TYPES: GovernanceCheck["check_type"][] = ["PII", "Compliance", "Bias", "Hallucination", "Ownership"];
const RESULTS: GovernanceCheck["result"][] = ["Pass", "Flag", "Fail"];
const SCORES = Array.from({ length: 10 }, (_, i) => i + 1);

const FIELD = "mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-normal";
const LABEL = "block text-xs font-semibold text-slate-700";
const PANEL = "mb-4 space-y-3 rounded-lg border border-slate-200 bg-white p-5";
const PRIMARY = "rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50";
const SECONDARY = "rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 disabled:opacity-50";

function useSave() {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function save(action: () => Promise<void>) {
    setSaving(true);
    setError("");
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save");
    } finally {
      setSaving(false);
    }
  }

  return { saving, error, save };
}

function FormError({ text }: { text: string }) {
  return text ? <p role="alert" className="text-sm text-red-700">{text}</p> : null;
}

export function GovernanceForm({ versionId, risk, checks, onSaved }: {
  versionId: string;
  risk: RiskLevel;
  checks: GovernanceCheck[];
  onSaved: (check: GovernanceCheck) => void;
}) {
  const missing = CHECK_TYPES.filter((type) => !checks.some((check) => check.check_type === type));
  const [picked, setPicked] = useState<GovernanceCheck["check_type"] | null>(null);
  const [result, setResult] = useState<GovernanceCheck["result"] | "">("");
  const [notes, setNotes] = useState("");
  const { saving, error, save } = useSave();
  const checkType = picked ?? missing[0] ?? CHECK_TYPES[0];
  const blocks = result === "Fail" && (checkType === "PII" || (checkType === "Compliance" && risk === "High"));

  return (
    <form
      className={PANEL}
      onSubmit={(event) => {
        event.preventDefault();
        save(async () => {
          onSaved(await api.governance.create(versionId, { check_type: checkType, result, notes: notes.trim() || null }));
          setPicked(null);
          setResult("");
          setNotes("");
        });
      }}
    >
      <h3 className="font-semibold text-slate-900">Record a governance check</h3>
      <p className="text-sm text-slate-500">
        {missing.length ? `Still needed before approval: ${missing.join(", ")}.` : "All five checks are recorded."}
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <label className={LABEL}>
          Check
          <select value={checkType} onChange={(e) => setPicked(e.target.value as GovernanceCheck["check_type"])} className={FIELD}>
            {CHECK_TYPES.map((type) => <option key={type}>{type}</option>)}
          </select>
        </label>
        <label className={LABEL}>
          Result
          <select value={result} required onChange={(e) => setResult(e.target.value as GovernanceCheck["result"])} className={FIELD}>
            <option value="" disabled>Select</option>
            {RESULTS.map((name) => <option key={name}>{name}</option>)}
          </select>
        </label>
      </div>
      <label className={LABEL}>
        Note
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} className={FIELD} />
      </label>
      {blocks && (
        <p className="text-sm text-amber-800">
          This result can’t be changed, and it stops this version from reaching Production. The author will need to create a new version.
        </p>
      )}
      <FormError text={error} />
      <button type="submit" disabled={saving || !result} className={PRIMARY}>Record check</button>
    </form>
  );
}

export function TestCaseForm({ versionId, risk, count, onSaved }: {
  versionId: string;
  risk: RiskLevel;
  count: number;
  onSaved: (testCase: TestCase) => void;
}) {
  const [name, setName] = useState("");
  const [input, setInput] = useState("");
  const [expected, setExpected] = useState("");
  const { saving, error, save } = useSave();
  const needed = risk === "High" ? 5 : 3;

  return (
    <form
      className={PANEL}
      onSubmit={(event) => {
        event.preventDefault();
        save(async () => {
          onSaved(await api.tests.create(versionId, { name: name.trim(), input: input.trim(), expected_behavior: expected.trim() }));
          setName("");
          setInput("");
          setExpected("");
        });
      }}
    >
      <h3 className="font-semibold text-slate-900">Add a test case</h3>
      <p className="text-sm text-slate-500">
        {risk} risk needs at least {needed} test cases, and this version has {count}.
        {risk === "High" && " Include “adversarial” in the name of at least one."}
      </p>
      <label className={LABEL}>
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={255} className={FIELD} />
      </label>
      <div className="grid gap-3 md:grid-cols-2">
        <label className={LABEL}>
          Input
          <textarea value={input} onChange={(e) => setInput(e.target.value)} required rows={3} className={FIELD} />
        </label>
        <label className={LABEL}>
          Expected behavior
          <textarea value={expected} onChange={(e) => setExpected(e.target.value)} required rows={3} className={FIELD} />
        </label>
      </div>
      <FormError text={error} />
      <button type="submit" disabled={saving || !name.trim() || !input.trim() || !expected.trim()} className={PRIMARY}>
        Add test case
      </button>
    </form>
  );
}

export function TestCaseItem({ testCase, canRecord, onSaved }: {
  testCase: TestCase;
  canRecord: boolean;
  onSaved: (testCase: TestCase) => void;
}) {
  const [evidence, setEvidence] = useState(testCase.evidence ?? "");
  const { saving, error, save } = useSave();
  const color = { Pass: "text-emerald-700", Fail: "text-red-700", "Not Run": "text-slate-500" }[testCase.result];

  function record(result: "Pass" | "Fail") {
    save(async () => onSaved(await api.tests.recordResult(testCase.test_case_id, result, evidence.trim() || undefined)));
  }

  return (
    <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-700">
      <div className="flex items-start justify-between gap-3">
        <p className="font-semibold text-slate-900">{testCase.name}</p>
        <span className={`shrink-0 font-semibold ${color}`}>{testCase.result}</span>
      </div>
      <p><span className="text-slate-500">Input:</span> {testCase.input}</p>
      <p><span className="text-slate-500">Expected:</span> {testCase.expected_behavior}</p>
      {canRecord ? (
        <>
          <label className={LABEL}>
            Evidence
            <textarea value={evidence} onChange={(e) => setEvidence(e.target.value)} rows={2} placeholder="Output sample or note" className={FIELD} />
          </label>
          <FormError text={error} />
          <div className="flex gap-2">
            <button type="button" disabled={saving} onClick={() => record("Pass")} className={SECONDARY}>Record pass</button>
            <button type="button" disabled={saving} onClick={() => record("Fail")} className={SECONDARY}>Record fail</button>
          </div>
        </>
      ) : (
        testCase.evidence && <p><span className="text-slate-500">Evidence:</span> {testCase.evidence}</p>
      )}
    </div>
  );
}

export function EvaluationForm({ versionId, count, onSaved }: {
  versionId: string;
  count: number;
  onSaved: (evaluation: Evaluation) => void;
}) {
  const [scores, setScores] = useState<Record<string, number>>({});
  const { saving, error, save } = useSave();
  const complete = METRICS.every(({ key }) => scores[key]);
  const overall = METRICS.reduce((sum, { key, weight }) => sum + ((scores[key] ?? 0) * parseInt(weight)) / 10, 0);

  return (
    <form
      className={PANEL}
      onSubmit={(event) => {
        event.preventDefault();
        save(async () => {
          onSaved(await api.evaluations.create(versionId, scores));
          setScores({});
        });
      }}
    >
      <h3 className="font-semibold text-slate-900">Record an evaluation run</h3>
      <p className="text-sm text-slate-500">
        Approval needs at least 3 runs, and this version has {count}. Score each measure from 1 to 10. For Hallucination Risk, a higher score means a lower risk.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {METRICS.map(({ key, label, weight }) => (
          <label key={key} className={LABEL}>
            {label} ({weight})
            <select
              value={scores[key] ?? ""}
              required
              onChange={(e) => setScores((prev) => ({ ...prev, [key]: Number(e.target.value) }))}
              className={FIELD}
            >
              <option value="" disabled>Select</option>
              {SCORES.map((score) => <option key={score}>{score}</option>)}
            </select>
          </label>
        ))}
      </div>
      <p className="text-sm text-slate-700" aria-live="polite">
        Overall score: <strong>{complete ? `${overall.toFixed(1)}%` : "choose all five scores"}</strong>
      </p>
      <FormError text={error} />
      <button type="submit" disabled={saving || !complete} className={PRIMARY}>Record evaluation</button>
    </form>
  );
}
