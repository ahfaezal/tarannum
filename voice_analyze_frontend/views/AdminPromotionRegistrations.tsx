import React, { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getAuthHeader } from "../services/authService";

interface Registration {
  id: string; full_name: string; phone: string; email: string;
  state: string; district: string; organization: string | null;
  status: string; marketing_consent: boolean; preferred_month: string | null;
  paid_at: string | null; account_linked: boolean; created_at: string; payment_method: "direct" | "toyyibpay" | null;
  voucher_number?: string | null; payable_amount?: number;
  attribution_source: string; attribution_medium: string | null; attribution_campaign: string | null;
}
interface Report {
  campaign: { title: string; capacity: number; paid_count: number; reserved_count: number; available_count: number; price: number };
  status_counts: Record<string, number>;
  source_counts: { source: string; registrations: number; paid: number }[];
  registrations: Registration[];
}
const labels: Record<string, string> = {
  paid: "Sudah bayar", account_linked: "Sudah bayar · Akaun dipautkan", attended: "Sudah hadir",
  payment_reserved: "Menunggu bayaran", payment_failed: "Bayaran gagal", interested: "Berminat / Belum bayar",
  waitlisted: "Senarai menunggu", payment_test: "Bayaran percubaan",
};
const paidStatuses = new Set(["paid", "account_linked", "attended"]);
const date = (value: string | null) => {
  if (!value) return "—";
  // Backend stores UTC timestamps, sometimes without a timezone suffix.
  const parsed = new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleString("ms-MY", { timeZone: "Asia/Kuala_Lumpur" });
};

export default function AdminPromotionRegistrations() {
  const { campaignSlug = "kursus-muazzin-hijjaz-2026" } = useParams();
  const sekamat = campaignSlug === "kelas-sekamat";
  const isProfessionalAzan = campaignSlug === "kursus-profesional-azan-hijjaz-oktober-2026";
  const isPutrajayaProfessionalAzan = campaignSlug === "kursus-profesional-azan-putrajaya-disember-2026";
  const [data, setData] = useState<Report | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [updated, setUpdated] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const recordDirectPayment = async (row: Registration) => {
    if (!window.confirm(`Sahkan bayaran terus RM${row.payable_amount ?? data?.campaign.price ?? (isProfessionalAzan ? 200 : 100)} untuk ${row.full_name}?`)) return;
    setUpdatingId(row.id); setError("");
    try {
      const response = await fetch(`${import.meta.env.VITE_API_URL || "http://localhost:8000"}/api/promotions/${encodeURIComponent(campaignSlug)}/admin/registrations/${encodeURIComponent(row.id)}/direct-payment`, {
        method: "POST", headers: getAuthHeader(),
      });
      if (!response.ok) { const payload = await response.json().catch(() => ({})); throw new Error(payload.detail || "Bayaran terus tidak dapat direkodkan."); }
      setRefresh(n => n + 1);
    } catch (e) { setError(e instanceof Error ? e.message : "Bayaran terus tidak dapat direkodkan."); }
    finally { setUpdatingId(null); }
  };
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError(""); setData(null);
    async function load() {
      try {
        const response = await fetch(`${import.meta.env.VITE_API_URL || "http://localhost:8000"}/api/promotions/${encodeURIComponent(campaignSlug)}/admin/registrations`, {
          headers: getAuthHeader(), signal: controller.signal, cache: "no-store",
        });
        if (!response.ok) throw new Error(response.status === 401 ? "Sesi tamat. Sila log masuk semula." : response.status === 403 ? "Akses terhad kepada admin sahaja." : "Data pendaftaran tidak dapat dimuatkan. Sila cuba lagi.");
        const report: Report = await response.json();
        if (!controller.signal.aborted) { setData(report); setUpdated(new Date().toISOString()); }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Sila cuba lagi.");
      } finally { if (!controller.signal.aborted) setLoading(false); }
    }
    void load();
    return () => controller.abort();
  }, [campaignSlug, refresh]);
  const rows = useMemo(() => (data?.registrations || []).filter(row => {
    const matchesStatus = status === "all" || (status === "paid_group" ? paidStatuses.has(row.status) : row.status === status);
    return matchesStatus && [row.full_name, row.phone, row.email, row.state, row.district, row.organization || ""].join(" ").toLowerCase().includes(query.trim().toLowerCase());
  }), [data, query, status]);
  return <main className="mx-auto max-w-7xl space-y-6 p-4 sm:p-8">
    <Link to="/admin" className="text-sm font-semibold text-emerald-700">← Dashboard admin</Link>
    <header className="rounded-2xl bg-emerald-950 p-6 text-white">
      <p className="text-sm text-emerald-200">Admin sahaja · Maklumat sulit peserta</p>
      <h1 className="mt-2 text-2xl font-bold">{sekamat ? "Kelas Tarannum Surah al-Fatihah & ad-Dhuha" : isPutrajayaProfessionalAzan || isProfessionalAzan ? "Pendaftaran Kursus Profesional Azan" : "Pendaftaran Kursus Pemantapan Muazzin"}</h1>
      <p className="mt-2">{sekamat ? "10 Januari 2027 · Surau Al-Furqan, Taman Sekamat" : isPutrajayaProfessionalAzan ? "20 Disember 2026 · Masjid Tuanku Mizan Zainal Abidin, Putrajaya" : isProfessionalAzan ? "24 Oktober 2026 · Surau Jumaat Al-Amin, Kuala Lumpur" : "19 September 2026 · Masjid Bandar Seri Putra, Bangi"}</p>
    </header>
    <nav className="flex flex-wrap gap-2" aria-label="Pilih kempen kursus">
      <Link to="/admin/pendaftaran-kursus" className={`rounded-lg px-4 py-2 text-sm font-semibold ${!sekamat && !isProfessionalAzan && !isPutrajayaProfessionalAzan ? "bg-emerald-700 text-white" : "border border-emerald-700 text-emerald-800"}`}>19 Sep · Pemantapan Muazzin</Link>
      <Link to="/admin/pendaftaran-kursus/kursus-profesional-azan-hijjaz-oktober-2026" className={`rounded-lg px-4 py-2 text-sm font-semibold ${isProfessionalAzan ? "bg-emerald-700 text-white" : "border border-emerald-700 text-emerald-800"}`}>24 Okt · Profesional Azan</Link>
      <Link to="/admin/pendaftaran-kursus/kursus-profesional-azan-putrajaya-disember-2026" className={`rounded-lg px-4 py-2 text-sm font-semibold ${isPutrajayaProfessionalAzan ? "bg-emerald-700 text-white" : "border border-emerald-700 text-emerald-800"}`}>20 Dis · Profesional Azan Putrajaya</Link>
      <Link className="rounded-lg px-4 py-2 border border-emerald-700 text-sm font-semibold" to="/admin/pendaftaran-kursus/kelas-sekamat">10 Jan · Tarannum Sekamat</Link>
    </nav>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-sm text-slate-600">{updated && !loading && !error ? `Dikemas kini: ${date(updated)} (waktu Malaysia)` : "Semakan pendaftaran dan bayaran"}</p>
      <button type="button" onClick={() => setRefresh(n => n + 1)} disabled={loading} className="rounded-lg bg-emerald-700 px-5 py-3 font-semibold text-white disabled:opacity-50">{loading ? "Memuatkan…" : "Muat semula"}</button>
    </div>
    {error && <div role="alert" className="rounded-xl bg-red-50 p-4 text-red-800">{error} <Link to="/login?next=%2Fadmin%2Fpendaftaran-kursus" className="underline">Log masuk</Link></div>}
    {loading && <p role="status">Memuatkan data pendaftaran…</p>}
    {data && <>
      <section aria-label="Ringkasan pendaftaran" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {(sekamat ? [["Jumlah peserta",data.registrations.length],["Sudah bayar",data.campaign.paid_count],["Belum disahkan",data.registrations.length-data.campaign.paid_count]] : [["Jumlah rekod", data.registrations.length], ["Peserta berbayar", `${data.campaign.paid_count} / ${data.campaign.capacity}`], ["Tempahan aktif", data.campaign.reserved_count], ["Tempat tersedia", data.campaign.available_count], ["Senarai menunggu", data.status_counts.waitlisted || 0]]).map(([title, value]) => <div key={title} className="rounded-xl border border-slate-200 bg-white p-4"><p className="text-sm text-slate-600">{title}</p><p className="mt-2 text-3xl font-bold text-emerald-800">{value}</p></div>)}
      </section>
      <p className="text-sm text-slate-600">{sekamat ? "Semak transaksi RM30 dalam akaun CIMB sebelum merekod bayaran terus." : "Tempat tersedia mengambil kira peserta berbayar dan tempahan pembayaran yang masih aktif. Status “Menunggu bayaran” bukan bukti bayaran berjaya; rekod lama mungkin mempunyai tempahan yang sudah tamat. Rekod percubaan tidak dikira sebagai peserta berbayar."}</p>
      <section aria-label="Sumber pendaftaran" className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="font-bold text-emerald-900">Sumber pendaftaran hingga bayaran</h2>
        <p className="mt-1 text-xs text-slate-600">Dikira pada rekod pendaftaran, bukan jumlah pelawat atau bukti atribusi iklan yang muktamad. Rekod lama tanpa sumber dipaparkan sebagai unknown.</p>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{(data.source_counts || []).map(item => <div key={item.source} className="rounded-lg bg-slate-50 p-4"><p className="font-semibold capitalize">{item.source}</p><p className="mt-1 text-sm">{item.registrations} daftar · {item.paid} bayar</p></div>)}</div>
      </section>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm font-semibold">Cari peserta<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Nama, telefon, e-mel, negeri atau daerah" className="mt-2 w-full rounded-lg border border-slate-300 bg-white p-3 font-normal" /></label>
        <label className="text-sm font-semibold">Status<select value={status} onChange={e => setStatus(e.target.value)} className="mt-2 w-full rounded-lg border border-slate-300 bg-white p-3 font-normal"><option value="all">Semua rekod</option><option value="paid_group">Semua peserta berbayar</option>{Object.keys(data.status_counts).sort().map(key => <option key={key} value={key}>{labels[key] || key}</option>)}</select></label>
      </div>
      <p className="text-sm text-slate-600" aria-live="polite">{rows.length} daripada {data.registrations.length} rekod dipaparkan.</p>
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full min-w-[1000px] text-left text-sm">
          <caption className="sr-only">Senarai pendaftaran kursus dan status pembayaran</caption>
          <thead className="bg-slate-100"><tr>{["Peserta & hubungan", "Lokasi / organisasi", "Status & akaun", "Bayaran", "Tarikh (Malaysia)", "Kursus seterusnya"].map(title => <th scope="col" key={title} className="p-4">{title}</th>)}</tr></thead>
          <tbody>{rows.map(row => <tr key={row.id} className="border-t border-slate-100 align-top">
            <td className="p-4"><p className="font-bold">{row.full_name}</p><p className="mt-1">{row.phone}</p><p className="break-all">{row.email}</p></td>
            <td className="p-4">{[row.district,row.state].filter(Boolean).join(", ")}<p className="mt-1 text-slate-500">{row.organization || "—"}</p></td>
            <td className="p-4"><span className={`inline-block rounded-lg px-2 py-1 font-semibold ${paidStatuses.has(row.status) ? "bg-emerald-50 text-emerald-800" : "bg-amber-50 text-amber-900"}`}>{labels[row.status] || row.status}</span>{row.payment_method === "direct" && <p className="mt-2 font-bold text-emerald-800">Nota: Bayaran secara terus</p>}<p className="mt-2 text-slate-600">{row.account_linked ? "Akaun dipautkan" : "Akaun belum dipautkan"}</p>{!paidStatuses.has(row.status) && row.status !== "payment_test" && <button type="button" onClick={() => void recordDirectPayment(row)} disabled={updatingId === row.id} className="mt-3 rounded-lg border border-emerald-700 px-3 py-2 font-semibold text-emerald-800 disabled:opacity-50">{updatingId === row.id ? "Merekod…" : "Rekod bayaran terus"}</button>}</td>
            <td className="p-4"><p className="font-semibold">RM{(row.payable_amount ?? data.campaign.price).toFixed(2)}</p><p className="mt-1 text-slate-500">{row.voucher_number ? `Voucher: ${row.voucher_number}` : "Harga biasa"}</p></td>
            <td className="p-4"><p>Daftar: {date(row.created_at)}</p><p className="mt-2">Bayar: {date(row.paid_at)}</p><p className="mt-2 text-slate-500">Sumber: {row.attribution_source || "unknown"}{row.attribution_campaign ? ` · ${row.attribution_campaign}` : ""}</p></td>
            <td className="p-4"><p>{row.preferred_month || "Tiada pilihan bulan"}</p><p className="mt-2 text-slate-600">Persetujuan promosi: {row.marketing_consent ? "Ya" : "Tidak"}</p></td>
          </tr>)}</tbody>
        </table>
        {!rows.length && <p className="p-8 text-center text-slate-500">{data.registrations.length ? "Tiada rekod sepadan dengan carian." : "Belum ada pendaftaran."}</p>}
      </div>
      <p className="text-xs text-slate-500">Maklumat peserta adalah sulit. Hubungi peserta mengenai promosi akan datang hanya jika persetujuan promosi diberikan.</p>
    </>}
  </main>;
}
