import React, { useEffect, useState } from 'react';
import { getAuthHeader } from '../services/authService';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
type Withdrawal = { id: string; qari_name: string; amount_cents: number; status: string; account_holder_name: string; bank_name: string; account_number_masked: string; requested_at: string; payment_reference?: string | null; admin_notes?: string | null };
const labels: Record<string, string> = { requested: 'Baharu', processing: 'Sedang diproses', paid: 'Dibayar', rejected: 'Ditolak' };

async function call(path: string, init: RequestInit = {}) {
  const response = await fetch(`${API}/api/platform/admin/qari-withdrawals${path}`, { ...init, headers: { ...getAuthHeader(), ...(init.body ? { 'Content-Type': 'application/json' } : {}) }, cache: 'no-store' });
  if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || 'Permintaan gagal'); }
  return response.json();
}

export default function AdminQariWithdrawals() {
  const [rows, setRows] = useState<Withdrawal[]>([]);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const [reference, setReference] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [expanded, setExpanded] = useState(false);
  const load = async () => { try { setRows(await call('')); setError(''); } catch (e) { setError(e instanceof Error ? e.message : 'Gagal memuatkan permohonan'); } };
  useEffect(() => { void load(); }, []);
  const reveal = async (id: string) => { setBusy(id); try { const data = await call(`/${id}/bank-details`); setRevealed(old => ({ ...old, [id]: data.account_number })); } catch (e) { setError(e instanceof Error ? e.message : 'Gagal membuka maklumat bank'); } finally { setBusy(''); } };
  const notifyPaid = async (id: string) => { setBusy(id); setError(''); setNotice(''); try { await call(`/${id}/notify-paid`, { method: 'POST' }); setNotice('Notifikasi diterima oleh penyedia e-mel untuk dihantar kepada Qari.'); } catch (e) { setError(e instanceof Error ? e.message : 'Gagal menghantar notifikasi'); } finally { setBusy(''); } };
  const update = async (id: string, status: string) => {
    if (status === 'paid' && !reference[id]?.trim()) { setError('Masukkan nombor rujukan pindahan selepas pembayaran dibuat.'); return; }
    if (status === 'paid' && !window.confirm('Adakah pindahan bank telah dibuat? Sistem hanya merekodkan status dan tidak membuat pindahan.')) return;
    if (status === 'rejected' && !window.confirm('Tolak permohonan ini dan kembalikan baki kepada Qari?')) return;
    setBusy(id); try { await call(`/${id}`, { method: 'PATCH', body: JSON.stringify({ status, payment_reference: reference[id] || null, admin_notes: notes[id] || null }) }); setRevealed({}); await load(); } catch (e) { setError(e instanceof Error ? e.message : 'Gagal mengemas kini status'); } finally { setBusy(''); }
  };
  const pending = rows.filter(r => r.status === 'requested' || r.status === 'processing').length;
  return <section className="mb-6 rounded-xl border border-amber-200 bg-amber-50 p-5">
    <div className="flex flex-wrap items-center justify-between gap-2"><div><h2 className="text-lg font-bold">Pengeluaran Qari</h2><p className="text-sm">{pending} permohonan menunggu atau sedang diproses</p></div><div className="flex gap-2"><button type="button" className="rounded border bg-white px-3 py-2" onClick={() => void load()}>Muat semula</button><button type="button" className="rounded bg-slate-900 px-3 py-2 text-white" aria-expanded={expanded} onClick={() => { setExpanded(!expanded); setRevealed({}); }}>{expanded ? 'Sembunyikan' : 'Lihat permohonan'}</button></div></div>
    {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-3 text-green-800">{notice}</p>}
    {expanded && <div className="mt-4 space-y-4">{rows.length === 0 && <p>Belum ada permohonan pengeluaran.</p>}{rows.map(row => <article key={row.id} className="rounded-lg border bg-white p-4"><div className="flex flex-wrap justify-between gap-2"><strong>{row.qari_name}</strong><strong>RM {(row.amount_cents / 100).toFixed(2)} · {labels[row.status] || row.status}</strong></div><p className="mt-1 text-sm">{new Date(row.requested_at.endsWith('Z') ? row.requested_at : row.requested_at + 'Z').toLocaleString('ms-MY', { timeZone: 'Asia/Kuala_Lumpur' })} · {row.account_holder_name} · {row.bank_name} · {revealed[row.id] || row.account_number_masked}</p><button type="button" className="mt-2 text-sm underline" disabled={busy === row.id} onClick={() => revealed[row.id] ? setRevealed(old => { const next = { ...old }; delete next[row.id]; return next; }) : void reveal(row.id)}>{revealed[row.id] ? 'Sembunyikan nombor akaun' : 'Lihat nombor akaun'}</button>
    {row.payment_reference && <p className="mt-2 text-sm">Rujukan: {row.payment_reference}</p>}{row.admin_notes && <p className="text-sm">Catatan: {row.admin_notes}</p>}
    {row.status === 'paid' && <button type="button" disabled={!!busy} onClick={() => void notifyPaid(row.id)} className="mt-3 rounded border border-green-700 px-3 py-2 text-green-800 disabled:opacity-50">Hantar notifikasi bayaran kepada Qari</button>}
    {(row.status === 'requested' || row.status === 'processing') && <div className="mt-3 grid gap-2"><input aria-label={`Rujukan bayaran ${row.qari_name}`} placeholder="Nombor rujukan pindahan" value={reference[row.id] || ''} onChange={e => setReference({ ...reference, [row.id]: e.target.value })} className="rounded border p-2"/><input aria-label={`Catatan ${row.qari_name}`} placeholder="Catatan admin (pilihan)" value={notes[row.id] || ''} onChange={e => setNotes({ ...notes, [row.id]: e.target.value })} className="rounded border p-2"/><div className="flex flex-wrap gap-2"><button disabled={!!busy || row.status === 'processing'} onClick={() => void update(row.id, 'processing')} className="rounded border px-3 py-2 disabled:opacity-50">Sedang diproses</button><button disabled={!!busy} onClick={() => void update(row.id, 'paid')} className="rounded bg-green-700 px-3 py-2 text-white disabled:opacity-50">Tandakan sudah dibayar</button><button disabled={!!busy} onClick={() => void update(row.id, 'rejected')} className="rounded border border-red-400 px-3 py-2 text-red-700 disabled:opacity-50">Tolak permohonan</button></div><p className="text-xs text-slate-600">Rekod pembayaran hanya selepas pindahan bank selesai.</p></div>}</article>)}</div>}
  </section>;
}
