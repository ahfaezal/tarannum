import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useDispatch } from 'react-redux';
import { logout } from '../store/slices/authSlice';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
export default function ConfirmEmailChange() {
  const dispatch = useDispatch();
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [done, setDone] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setMessage('');
    try {
      const response = await fetch(`${API}/api/auth/confirm-email-change`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, otp_code: otp }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Pengesahan gagal.');
      setDone(true); setMessage(result.message);
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Pengesahan gagal.'); }
    finally { setBusy(false); }
  }
  return <main className="mx-auto max-w-md p-6"><h1 className="text-2xl font-bold">Sahkan e-mel baharu</h1>
    <p className="my-3">Masukkan alamat e-mel baharu dan kod enam digit yang dihantar kepada anda.</p>
    {!done && <form onSubmit={submit} className="space-y-3">
      <label className="block">E-mel baharu<input required type="email" value={email} onChange={e => setEmail(e.target.value)} className="mt-1 w-full rounded border p-2" /></label>
      <label className="block">Kod pengesahan<input required inputMode="numeric" pattern="[0-9]{6}" maxLength={6} value={otp} onChange={e => setOtp(e.target.value.replace(/\D/g, ''))} className="mt-1 w-full rounded border p-2" /></label>
      <button disabled={busy} className="rounded bg-emerald-700 px-4 py-2 font-semibold text-white disabled:opacity-50">{busy ? 'Memproses…' : 'Sahkan e-mel'}</button>
    </form>}
    {message && <p role="status" className="mt-3">{message}</p>}
    <Link className="mt-4 block text-emerald-700" to="/login" onClick={() => { if (done) dispatch(logout()); }}>Log masuk</Link>
  </main>;
}
