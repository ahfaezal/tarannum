import React, { useState } from 'react';
import { getAuthHeader } from '../services/authService';
import PasswordInput from './PasswordInput';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
export default function AdminEmailChange({ userId, email }: { userId: string; email: string }) {
  const [open, setOpen] = useState(false);
  const [confirmEmail, setConfirmEmail] = useState('');
  const [newEmail, setNewEmail] = useState('');
  const [adminPassword, setAdminPassword] = useState('');
  const [reason, setReason] = useState('');
  const [identity, setIdentity] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setMessage('');
    try {
      const response = await fetch(`${API}/api/platform/admin/users/${encodeURIComponent(userId)}/request-email-change`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', ...getAuthHeader() },
        body: JSON.stringify({ confirm_email: confirmEmail, new_email: newEmail, admin_password: adminPassword, identity_confirmed: identity, reason }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Permintaan gagal.');
      setMessage(result.message); setAdminPassword('');
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Permintaan gagal.'); }
    finally { setBusy(false); }
  }
  return <section className="mt-5 rounded-lg border border-blue-300 bg-blue-50 p-4">
    <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="font-semibold text-blue-900">{open ? 'Tutup pertukaran e-mel' : 'Tukar e-mel pengguna'}</button>
    {open && <form onSubmit={submit} className="mt-3 space-y-3 text-sm">
      <p>Sahkan identiti peserta. E-mel lama kekal sehingga peserta mengesahkan kod pada e-mel baharu. Selepas itu sesi sedia ada akan ditamatkan.</p>
      <label className="block">Taip e-mel asal ({email})<input required type="email" value={confirmEmail} onChange={e => setConfirmEmail(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">E-mel baharu<input required type="email" value={newEmail} onChange={e => setNewEmail(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">Sebab permintaan<input required minLength={10} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">Kata laluan pentadbir semasa<PasswordInput required autoComplete="current-password" value={adminPassword} onChange={e => setAdminPassword(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="flex gap-2"><input type="checkbox" required checked={identity} onChange={e => setIdentity(e.target.checked)} />Saya telah mengesahkan identiti peserta.</label>
      <button disabled={busy} className="rounded bg-blue-700 px-4 py-2 font-semibold text-white disabled:opacity-50">{busy ? 'Menghantar…' : 'Hantar kod pengesahan'}</button>
      {message && <p role="status">{message}</p>}
    </form>}
  </section>;
}
