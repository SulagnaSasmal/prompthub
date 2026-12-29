"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Variable, Version } from "@/lib/types";

type Details = { label: string; var_type: Variable["var_type"]; options: string; required: boolean };

const TYPES: { value: Variable["var_type"]; label: string }[] = [
  { value: "long-text", label: "Long text" },
  { value: "text", label: "Short text" },
  { value: "select", label: "List of choices" },
  { value: "source-reference", label: "Source material" },
];
const FIELD = "mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-normal";
const LABEL = "block text-xs font-semibold text-slate-700";

// Matches the server's rule for {{variable}} names.
function variableNames(text: string): string[] {
  return [...new Set([...text.matchAll(/{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}/g)].map((match) => match[1]))];
}

// Starts from the previous version's settings, when it has this variable.
function defaults(name: string, baseVariables: Variable[]): Details {
  const known = baseVariables.find((v) => v.name === name);
  if (known) return { label: known.label, var_type: known.var_type, options: known.options.join(", "), required: known.required };
  const words = name.replaceAll("_", " ").trim() || name;
  return { label: words[0].toUpperCase() + words.slice(1), var_type: "long-text", options: "", required: true };
}

function nextNumber(versions: Version[]): string {
  if (!versions.length) return "1.0";
  const numbers = versions.map((v) => v.version_number.split(".").map(Number)).filter((n) => n.length === 2 && n.every(Number.isInteger));
  const [major, minor] = numbers.sort((a, b) => b[0] - a[0] || b[1] - a[1])[0] ?? [];
  return major === undefined ? "" : `${major}.${minor + 1}`;
}

const splitOptions = (text: string) => text.split(",").map((option) => option.trim()).filter(Boolean);

export function VersionForm({ promptId, versions, base, baseVariables, onSaved, onCancel }: {
  promptId: string;
  versions: Version[];
  base: Version | null;
  baseVariables: Variable[];
  onSaved: (version: Version) => void;
  onCancel: () => void;
}) {
  const [number, setNumber] = useState(() => nextNumber(versions));
  const [text, setText] = useState(base?.prompt_text ?? "");
  const [summary, setSummary] = useState("");
  // Only what the author changes here. The previous version's variables can finish loading after the form opens.
  const [details, setDetails] = useState<Record<string, Details>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const names = variableNames(text);
  const detail = (name: string) => details[name] ?? defaults(name, baseVariables);
  const incomplete = names.some((name) => !detail(name).label.trim() || (detail(name).var_type === "select" && !splitOptions(detail(name).options).length));
  const ready = number.trim() && text.trim() && summary.trim() && names.length > 0 && !incomplete;

  function change(name: string, patch: Partial<Details>) {
    setDetails((prev) => ({ ...prev, [name]: { ...(prev[name] ?? defaults(name, baseVariables)), ...patch } }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const kept = new Map(baseVariables.map((v) => [v.name, v]));
      onSaved(
        await api.versions.create(promptId, {
          version_number: number.trim(),
          prompt_text: text,
          change_summary: summary.trim(),
          variables: names.map((name) => ({
            name,
            label: detail(name).label.trim(),
            var_type: detail(name).var_type,
            required: detail(name).required,
            options: detail(name).var_type === "select" ? splitOptions(detail(name).options) : [],
            help_text: kept.get(name)?.help_text ?? "",
            default_value: kept.get(name)?.default_value ?? null,
            example_value: kept.get(name)?.example_value ?? null,
          })),
        })
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the version");
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} className="mb-4 space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <div>
        <h3 className="font-semibold text-slate-900">New version</h3>
        <p className="mt-1 text-sm text-slate-500">
          Saved as a Draft. You can’t edit a version after you save it, but you can add another.
        </p>
      </div>
      <div className="grid gap-3 md:grid-cols-[140px_1fr]">
        <label className={LABEL}>
          Version number
          <input value={number} onChange={(e) => setNumber(e.target.value)} required maxLength={10} className={FIELD} />
        </label>
        <label className={LABEL}>
          Change summary
          <input value={summary} onChange={(e) => setSummary(e.target.value)} required maxLength={255} placeholder="What changed, and why" className={FIELD} />
        </label>
      </div>
      <label className={LABEL}>
        Prompt text
        <textarea value={text} onChange={(e) => setText(e.target.value)} required rows={10} placeholder={"Summarize these release notes for customers:\n\n{{source_text}}"} className={`${FIELD} font-mono`} />
      </label>
      <div className="space-y-3">
        <p className="text-sm text-slate-600">
          {names.length
            ? "Variables found in the text. People fill these in when they run the prompt."
            : "Add at least one variable, such as {{source_text}}, where people will enter their own material."}
        </p>
        {names.map((name) => (
          <fieldset key={name} className="grid gap-3 rounded-lg bg-slate-50 p-3 md:grid-cols-[1fr_1fr_auto]">
            <legend className="sr-only">{name}</legend>
            <label className={LABEL}>
              Label for {`{{${name}}}`}
              <input value={detail(name).label} onChange={(e) => change(name, { label: e.target.value })} required className={FIELD} />
            </label>
            <label className={LABEL}>
              Type
              <select value={detail(name).var_type} onChange={(e) => change(name, { var_type: e.target.value as Variable["var_type"] })} className={FIELD}>
                {TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs font-semibold text-slate-700 md:mt-5">
              <input type="checkbox" checked={detail(name).required} onChange={(e) => change(name, { required: e.target.checked })} />
              Required
            </label>
            {detail(name).var_type === "select" && (
              <label className={`${LABEL} md:col-span-3`}>
                Choices, separated by commas
                <input value={detail(name).options} onChange={(e) => change(name, { options: e.target.value })} required className={FIELD} />
              </label>
            )}
          </fieldset>
        ))}
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={saving || !ready} className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">
          Save version
        </button>
        <button type="button" onClick={onCancel} className="rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700">
          Cancel
        </button>
      </div>
    </form>
  );
}
