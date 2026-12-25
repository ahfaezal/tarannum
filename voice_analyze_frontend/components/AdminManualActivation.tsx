import React, { useState } from 'react';
import { getAuthHeader } from '../services/authService';
import PasswordInput from './PasswordInput';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';

/** Separate, explicit action: never reset an account that already has a password. */
export default function AdminManualActivation({ userId, email }: { userId: string; email: string; key?: React.Key }) {
  const [open, setOpen] = useState(false);
  const [confirmEmail, setConfirmEmail] = useState('');
  const [adminPassword, setAdminPassword] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [reason, setReason] = useState('');
  const [identity, setIdentity] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [done, setDone] = useState(false);

  async function activate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setMessage('');
    try {
      const response = await fetch(`${API}/api/platform/admin/users/${encodeURIComponent(userId)}/manual-activation`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', ...getAuthHeader() },
        body: JSON.stringify({ confirm_email: confirmEmail, admin_password: adminPassword,
          new_password: password, confirm_password: confirmation, identity_confirmed: identity, reason }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Pengaktifan gagal.');
      setDone(true); setMessage(result.message || 'Akaun telah disediakan.');
      setPassword(''); setConfirmation(''); setAdminPassword('');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Pengaktifan gagal.');
    } finally { setBusy(false); }
  }

  return <section className="mt-5 rounded-lg border border-amber-300 bg-amber-50 p-4">
    <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="font-semibold text-amber-900">
      {open ? 'Tutup pengaktifan manual' : 'Aktifkan jemputan secara manual'}
    </button>
    {open && <div className="mt-3 space-y-3 text-sm">
      <p>Untuk pelajar yang dijemput dan belum menetapkan kata laluan sahaja. Sahkan identiti peserta secara berasingan. E-mel kekal belum disahkan dan pautan jemputan lama akan dibatalkan.</p>
      <p>Akaun sasaran: <strong>{email}</strong>. Minta peserta menukar kata laluan selepas log masuk. Pemulihan kata laluan melalui e-mel tidak tersedia sehingga e-mel disahkan.</p>
      {!done && <form onSubmit={activate} className="space-y-3">
        <label className="block">Taip e-mel peserta untuk pengesahan<input required type="email" value={confirmEmail} onChange={e => setConfirmEmail(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
        <label className="block">Sebab pengaktifan manual<input required minLength={10} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
        <label className="block">Kata laluan pentadbir semasa<PasswordInput required autoComplete="current-password" value={adminPassword} onChange={e => setAdminPassword(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
        <label className="block">Kata laluan sementara peserta<PasswordInput required autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
        <label className="block">Sahkan kata laluan peserta<PasswordInput required autoComplete="new-password" value={confirmation} onChange={e => setConfirmation(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
        <p>Sekurang-kurangnya 8 aksara, dengan huruf besar, huruf kecil, nombor dan simbol.</p>
        <label className="flex gap-2"><input type="checkbox" required checked={identity} onChange={e => setIdentity(e.target.checked)} />Saya telah mengesahkan identiti dan tujuan pengaktifan peserta.</label>
        <button type="submit" disabled={busy} className="rounded bg-emerald-700 px-4 py-2 font-semibold text-white disabled:opacity-50">{busy ? 'Memproses…' : 'Aktifkan peserta'}</button>
      </form>}
      {message && <p role="status">{message}</p>}
    </div>}
  </section>;
}
