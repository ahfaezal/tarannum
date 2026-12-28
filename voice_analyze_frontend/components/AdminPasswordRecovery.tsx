import React, { useState } from 'react';
import { getAuthHeader } from '../services/authService';
import PasswordInput from './PasswordInput';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';

export default function AdminPasswordRecovery({ userId, email }: { userId: string; email: string }) {
  const [open, setOpen] = useState(false);
  const [confirmEmail, setConfirmEmail] = useState('');
  const [adminPassword, setAdminPassword] = useState('');
  const [reason, setReason] = useState('');
  const [identity, setIdentity] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true); setMessage('');
    try {
      const response = await fetch(`${API}/api/platform/admin/users/${encodeURIComponent(userId)}/request-password-reset`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', ...getAuthHeader() },
        body: JSON.stringify({ confirm_email: confirmEmail, admin_password: adminPassword, identity_confirmed: identity, reason }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Permintaan gagal.');
      setMessage(result.message); setAdminPassword('');
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Permintaan gagal.'); }
    finally { setBusy(false); }
  }

  return <section className="mt-5 rounded-lg border border-emerald-300 bg-emerald-50 p-4">
    <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="font-semibold text-emerald-900">{open ? 'Tutup reset kata laluan' : 'Reset kata laluan pengguna'}</button>
    {open && <form onSubmit={submit} className="mt-3 space-y-3 text-sm">
      <p>Kod dihantar ke e-mel yang telah disahkan. Pengguna menetapkan kata laluan sendiri. Sahkan identiti pengguna secara berasingan.</p>
      <p>Akaun sasaran: <strong>{email}</strong></p>
      <label className="block">Taip e-mel pengguna<input required type="email" value={confirmEmail} onChange={e => setConfirmEmail(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">Sebab permintaan<input required minLength={10} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">Kata laluan pentadbir semasa<PasswordInput required autoComplete="current-password" value={adminPassword} onChange={e => setAdminPassword(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="flex gap-2"><input type="checkbox" required checked={identity} onChange={e => setIdentity(e.target.checked)} />Saya telah mengesahkan identiti pengguna.</label>
      <button disabled={busy} className="rounded bg-emerald-700 px-4 py-2 font-semibold text-white disabled:opacity-50">{busy ? 'Menghantar…' : 'Hantar kod pemulihan'}</button>
      {message && <p role="status">{message}</p>}
    </form>}
  </section>;
}
