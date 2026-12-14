import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";

export default function ActivateAccount() {
  const [invitation] = useState(() => {
    const params = new URLSearchParams(window.location.hash.slice(1));
    const result = { email: params.get("email") || "", token: params.get("token") || "" };
    return result;
  });
  useEffect(() => { window.history.replaceState(null, "", window.location.pathname); }, []);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const response = await fetch(`${API}/api/auth/activate-invitation`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...invitation, new_password: password, confirm_password: confirm }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Pengaktifan gagal.");
      setPassword(""); setConfirm(""); setDone(true);
    } catch (err) { setError(err instanceof Error ? err.message : "Pengaktifan gagal."); }
    finally { setLoading(false); }
  }

  return <main className="mx-auto max-w-lg px-5 py-16">
    <h1 className="text-3xl font-bold text-emerald-900">Aktifkan akaun Tarannum.ai</h1>
    {done ? <div className="mt-6 space-y-4"><p>Akaun berjaya diaktifkan dan e-mel disahkan.</p><Link className="text-emerald-700 underline" to="/login">Log masuk</Link></div> :
      !invitation.email || !invitation.token ? <p className="mt-6">Pautan jemputan tidak lengkap. Hubungi urus setia untuk mendapatkan pautan baharu.</p> :
      <form onSubmit={submit} className="mt-6 space-y-4">
        <p>E-mel: {invitation.email}</p>
        <p className="text-sm text-slate-600">Cipta kata laluan sekurang-kurangnya 8 aksara dengan huruf besar, huruf kecil, nombor dan simbol.</p>
        <label className="block">Kata laluan<input className="mt-1 w-full rounded border p-3" type="password" autoComplete="new-password" required value={password} onChange={e => setPassword(e.target.value)} /></label>
        <label className="block">Sahkan kata laluan<input className="mt-1 w-full rounded border p-3" type="password" autoComplete="new-password" required value={confirm} onChange={e => setConfirm(e.target.value)} /></label>
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <button disabled={loading} className="rounded bg-emerald-700 px-5 py-3 font-bold text-white disabled:opacity-50">{loading ? "Sedang mengaktifkan…" : "Aktifkan akaun"}</button>
      </form>}
  </main>;
}
