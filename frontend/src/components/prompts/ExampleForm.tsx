"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Example, Variable } from "@/lib/types";

const FIELD = "mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-normal";
const LABEL = "block text-xs font-semibold text-slate-700";

export function ExampleForm({ versionId, variables, onSaved, onCancel }: {
  versionId: string;
  variables: Variable[];
  onSaved: (example: Example) => void;
  onCancel: () => void;
}) {
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [output, setOutput] = useState("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const ready = output.trim() && variables.every((v) => !v.required || inputs[v.name]?.trim());

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      onSaved(await api.workflows.createExample(versionId, { input_payload: inputs, output_text: output.trim(), note: note.trim() }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the example");
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="Write an example" className="space-y-3">
      <p className="text-sm text-slate-500">Show what a good result looks like for this version.</p>
      {variables.map((variable) => {
        const field = {
          value: inputs[variable.name] ?? "",
          required: variable.required,
          onChange: (e: React.ChangeEvent<HTMLSelectElement | HTMLTextAreaElement>) => setInputs((prev) => ({ ...prev, [variable.name]: e.target.value })),
          className: FIELD,
        };
        return (
          <label key={variable.variable_id} className={LABEL}>
            {variable.label}{variable.required ? " *" : ""}
            {variable.var_type === "select" ? (
              <select {...field}>
                <option value="">Select</option>
                {variable.options.map((option) => <option key={option}>{option}</option>)}
              </select>
            ) : (
              <textarea {...field} rows={2} />
            )}
          </label>
        );
      })}
      <label className={LABEL}>
        Good result *
        <textarea value={output} onChange={(e) => setOutput(e.target.value)} required rows={5} className={FIELD} />
      </label>
      <label className={LABEL}>
        Note
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why this is a good result" className={FIELD} />
      </label>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={saving || !ready} className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">Save example</button>
        <button type="button" onClick={onCancel} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700">Cancel</button>
      </div>
    </form>
  );
}
