"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { User } from "@/lib/types";
import { useAuth } from "@/components/layout/AuthProvider";

const ROLES = ["consumer", "author", "reviewer", "approver", "admin"];

export function UserRoles() {
  const { user: me } = useAuth();
  const isAdmin = Boolean(me?.roles.split(",").includes("admin"));
  const [users, setUsers] = useState<User[]>([]);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isAdmin) return;
    let isActive = true;
    api.users
      .list()
      .then((next) => isActive && setUsers(next))
      .catch((err) => isActive && setError(err instanceof Error ? err.message : "Could not load people"));
    return () => {
      isActive = false;
    };
  }, [isAdmin]);

  if (!isAdmin) return null;

  async function toggle(user: User, role: string) {
    setError("");
    setMessage("");
    const current = user.roles.split(",").filter(Boolean);
    const next = current.includes(role) ? current.filter((item) => item !== role) : [...current, role];
    try {
      const saved = await api.users.updateRoles(user.user_id, next.length ? next : ["consumer"]);
      setUsers((all) => all.map((item) => (item.user_id === saved.user_id ? saved : item)));
      setMessage(`Roles saved for ${saved.username}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save roles");
    }
  }

  async function startReset(user: User) {
    setError("");
    setMessage("");
    try {
      const reset = await api.users.startPasswordReset(user.user_id);
      setMessage(`${reset.message} Token for ${user.username}: ${reset.reset_token}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start a password reset");
    }
  }

  return (
    <section className="rounded-lg border border-slate-200 bg-white">
      <div className="border-b border-slate-100 px-5 py-4">
        <h3 className="font-semibold text-slate-900">People and roles</h3>
        <p className="mt-1 text-sm text-slate-500">New accounts start as a consumer. Tick the roles each person needs.</p>
      </div>
      {error && <p className="px-5 pt-4 text-sm text-red-700">{error}</p>}
      {message && <p className="break-all px-5 pt-4 text-sm text-emerald-700">{message}</p>}
      <div className="divide-y divide-slate-100">
        {users.map((user) => (
          <div key={user.user_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
            <div>
              <p className="font-medium text-slate-900">{user.username}</p>
              <p className="text-xs text-slate-500">{user.email}</p>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              {ROLES.map((role) => (
                <label key={role} className="flex items-center gap-1.5 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    aria-label={`${role} role for ${user.username}`}
                    checked={user.roles.split(",").includes(role)}
                    onChange={() => toggle(user, role)}
                  />
                  {role}
                </label>
              ))}
              <button type="button" onClick={() => startReset(user)} className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-700">
                Reset password
              </button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
