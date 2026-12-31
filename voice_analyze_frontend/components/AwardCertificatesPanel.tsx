import React, { useEffect, useState } from 'react';
import { managedCertificationRequest as api } from '../services/certificationService';
import { getQariTrainingChallenges, TrainingChallenge } from '../services/platformService';

type Winner = {student_id: string; student_name: string; displayed_score: number; certificate_type: string};
type Preview = {fingerprint: string; winners: Winner[]};
const labels: Record<string, string> = {award_gold: 'Gold', award_silver: 'Silver', award_bronze: 'Bronze'};

export default function AwardCertificatesPanel({courseId, qariId}: {courseId: string; qariId: string}) {
  const [challenges, setChallenges] = useState<TrainingChallenge[]>([]);
  const [selected, setSelected] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {setChallenges([]); setSelected(''); setPreview(null); setMessage(''); setError('');}, [courseId, qariId]);
  const run = async (work: () => Promise<void>) => {setBusy(true); setError(''); setMessage(''); try {await work();} catch (e: any) {setError(e.message || 'Operasi gagal');} finally {setBusy(false);}};
  return <details className="rounded-xl border border-amber-300 bg-amber-50 p-4" onToggle={e => {
    if (e.currentTarget.open && !challenges.length) void run(async () => {
      const data = await getQariTrainingChallenges(qariId);
      setChallenges((data.challenges || []).filter(item => item.course_id === courseId));
    });
  }}>
    <summary className="cursor-pointer font-bold text-amber-950">Sijil Anugerah Papan Skor</summary>
    <p className="mt-2 text-sm">Semak pemenang berdasarkan tiga markah paparan tertinggi selepas sesi tamat. Semua peserta yang mendapat markah paparan sama menerima anugerah yang sama.</p>
    <div className="mt-3 flex flex-wrap gap-2"><select aria-label="Pilih sesi papan skor" className="rounded border p-2" value={selected} onChange={e => {setSelected(e.target.value); setPreview(null); setMessage('');}}><option value="">Pilih sesi papan skor</option>{challenges.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}</select>
      <button type="button" disabled={!selected || busy} className="rounded border border-emerald-700 px-3 py-2 disabled:opacity-50" onClick={() => void run(async () => setPreview(await api<Preview>(`/admin/challenges/${selected}/awards/preview`)))}>Semak penerima</button></div>
    {error && <p role="alert" className="mt-2 text-red-700">{error}</p>}{message && <p role="status" className="mt-2 text-emerald-800">{message}</p>}
    {preview && <><ul className="mt-3 space-y-1">{preview.winners.map(w => <li key={w.student_id}><strong>{labels[w.certificate_type]}</strong> — {w.student_name} · {w.displayed_score}%</li>)}</ul><button type="button" disabled={busy} className="mt-3 rounded bg-emerald-700 px-4 py-2 font-bold text-white disabled:opacity-50" onClick={() => {
      if (!window.confirm(`Jana sijil anugerah untuk ${preview.winners.length} penerima yang tertera?`)) return;
      void run(async () => {const results = await api<unknown[]>(`/admin/challenges/${selected}/awards/issue`, {method: 'POST', body: JSON.stringify({fingerprint: preview.fingerprint})}); setMessage(`${results.length} sijil telah dijana atau telah wujud.`);});
    }}>Jana sijil anugerah</button></>}
  </details>;
}
