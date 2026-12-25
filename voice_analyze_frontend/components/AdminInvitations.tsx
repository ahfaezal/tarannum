import React, { useEffect, useState } from "react";
import { getAuthHeader } from "../services/authService";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";

export default function AdminInvitations() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [invitations, setInvitations] = useState<Array<{ email: string; full_name: string; status: string }>>([]);
  const [listError, setListError] = useState("");
  const [listVisible, setListVisible] = useState(true);
  const [listLoaded, setListLoaded] = useState(false);
  const activatedCount = invitations.filter(item => item.status === "activated" || item.status === "admin_provisioned").length;
  async function refresh() {
    try {
      const response = await fetch(`${API}/api/auth/admin/invitations`, { headers: getAuthHeader() });
      if (!response.ok) throw new Error("Tidak dapat memuatkan status jemputan.");
      setInvitations(await response.json()); setListError(""); setListLoaded(true);
    } catch { setListError("Tidak dapat memuatkan status jemputan."); }
  }
  useEffect(() => { void refresh(); }, []);
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setMessage("");
    try {
      const response = await fetch(`${API}/api/auth/admin/invitations`, {
        method: "POST", headers: { ...getAuthHeader(), "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), full_name: name.trim() }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Jemputan gagal.");
      setMessage(data.message);
    } catch (err) { setMessage(err instanceof Error ? err.message : "Jemputan gagal."); }
    finally { setBusy(false); await refresh(); }
  }
  return <section className="mb-6 rounded-xl border border-emerald-200 bg-emerald-50 p-5">
    <h2 className="text-lg font-bold text-emerald-900">Jemputan pengaktifan peserta</h2>
    <p className="mt-1 text-sm text-slate-700">Hantar jemputan seorang demi seorang. Akaun sedia ada tidak akan ditukar. Untuk jemputan tertunda, masukkan e-mel dan nama yang sama untuk menghantar semula.</p>
    <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-3">
      <label className="flex-1 text-sm">Nama penuh<input className="mt-1 w-full rounded border p-2" required value={name} onChange={e => setName(e.target.value)} /></label>
      <label className="flex-1 text-sm">E-mel<input className="mt-1 w-full rounded border p-2" type="email" required value={email} onChange={e => setEmail(e.target.value)} /></label>
      <button disabled={busy} className="rounded bg-emerald-700 px-4 py-2 font-semibold text-white disabled:opacity-50">{busy ? "Menghantar…" : "Hantar jemputan"}</button>
    </form>
    {message && <p role="status" className="mt-3 text-sm">{message}</p>}
    {listError && <p role="alert" className="mt-3 text-sm text-red-700">{listError}</p>}
    {listLoaded && <div className="mt-4 flex flex-wrap items-center gap-3">
      <p className="rounded-full bg-emerald-100 px-3 py-1 text-sm font-semibold text-emerald-900">Diaktifkan: {activatedCount} daripada {invitations.length} jemputan terkini</p>
      <button type="button" aria-expanded={listVisible} aria-controls="invitation-list" onClick={() => setListVisible(value => !value)} className="rounded border border-emerald-700 bg-white px-3 py-1.5 text-sm font-semibold text-emerald-800 hover:bg-emerald-100">{listVisible ? "Sembunyikan senarai" : "Paparkan senarai"}</button>
      <button type="button" onClick={() => void refresh()} className="rounded border border-emerald-700 bg-white px-3 py-1.5 text-sm font-semibold text-emerald-800 hover:bg-emerald-100">Muat semula status</button>
      <span className="text-xs text-slate-600">Kiraan berdasarkan maksimum 500 jemputan terkini.</span>
    </div>}
    {listLoaded && listVisible && <div id="invitation-list" className="mt-4 overflow-x-auto">{invitations.length === 0 ? <p className="text-sm text-slate-600">Tiada jemputan direkodkan.</p> : <table className="w-full text-left text-sm"><thead><tr><th>Peserta</th><th>E-mel</th><th>Status</th></tr></thead><tbody>
      {invitations.map(item => <tr key={item.email}><td>{item.full_name}</td><td>{item.email}</td><td>{{ pending: "Sedang diproses", sent: "Diterima penyedia e-mel", failed: "Penghantaran gagal", activated: "Diaktifkan", admin_provisioned: "Diaktifkan pentadbir · E-mel belum disahkan" }[item.status] || item.status}</td></tr>)}
    </tbody></table>}<p className="mt-2 text-xs text-slate-600">Diterima penyedia e-mel tidak menjamin mesej sampai ke peti masuk. Paparan terhad kepada 500 jemputan terkini.</p></div>}
  </section>;
}
