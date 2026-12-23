import React, { useState } from "react";
import { atnq, Roster } from "../services/atnq";
import { FeeReport } from "./AtNQFee";

function download(rows: Roster["members"]) {
  const cells = [["Nama","E-mel","ID pelajar","Program","Kelas","Tarikh (UTC)"],
    ...rows.map(m => [m.name || "",m.email,m.student_id,m.program,m.classroom,m.joined_at])];
  const csv = cells.map(row => row.map(value => {
    const safe = /^[\s\u0000-\u001f]*[=+@-]/.test(value) ? "'" + value : value;
    return '"' + safe.replace(/"/g, '""') + '"';
  }).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\uFEFF",csv], {type:"text/csv;charset=utf-8"}));
  a.download = "ATNQ.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export default function AtNQAdmin() {
  const [data,setData] = useState<Roster>();
  const [error,setError] = useState("");
  const [pin,setPin] = useState("");
  const [busy,setBusy] = useState(false);
  async function update(action = "") {
    if (action === "rotate" && !confirm("Jana PIN baharu? PIN lama akan terbatal serta-merta.")) return;
    setBusy(true);
    setError("");
    try {
      if (action) {
        const result = await atnq<{pin:string|null;opened:boolean}>("/admin/"+action,{});
        if (result.pin) setPin(result.pin);
        setData(prev => prev && {...prev,opened:result.opened});
      } else setData(await atnq<Roster>("/admin"));
    } catch(e) {setError(e instanceof Error ? e.message : "Sila cuba lagi.");}
    finally {setBusy(false);}
  }
  const btn = "rounded-lg bg-emerald-900 px-3 py-2 text-white disabled:opacity-50";
  return <details className="bg-white rounded-xl border p-4 mb-6 text-slate-800" onToggle={e => {
    if (e.currentTarget.open) void update();
    else setPin("");
  }}>
    <summary className="font-semibold cursor-pointer">Institusi / Akademi Tahfiz Nurul Quran (ATNQ)</summary>
    {busy && <p>Memuatkan…</p>}
    {error && <p role="alert" className="text-red-700">{error}</p>}
    {pin && <p className="my-3">PIN baharu <strong>{pin}</strong> · Simpan sekarang dan edarkan secara berasingan. <button className="underline" onClick={()=>setPin("")}>Sembunyikan</button></p>}
    {data && <>
      <FeeReport />
      <div className="flex items-center gap-4 flex-wrap py-4">
        <a download="ATNQ-QR.png" href={data.qr}><img width="140" src={data.qr} alt="Kod QR ATNQ"/>Muat turun QR</a>
        <div><a className="underline" href={data.url}>{data.url}</a>
          <p className="my-2">{data.opened ? "Dibuka" : "Ditutup"} · {data.members.length} pelajar</p>
          <div className="flex gap-2 flex-wrap">
            <button className={btn} disabled={busy} onClick={()=>update("rotate")}>Jana PIN baharu</button>
            <button className={btn} disabled={busy} onClick={()=>update(data.opened ? "close":"open")}>{data.opened ? "Tutup":"Buka"} pendaftaran</button>
            <button className={btn} disabled={busy} onClick={()=>update()}>Muat semula</button>
            <button className={btn} disabled={!data.members.length} onClick={()=>download(data.members)}>Eksport CSV</button>
          </div>
        </div>
      </div>
      <div className="overflow-auto max-h-80"><table className="w-full text-left text-sm">
        <thead><tr>{["Nama","E-mel","ID","Program","Kelas","Tarikh (UTC)"].map(h=><th className="p-2" key={h}>{h}</th>)}</tr></thead>
        <tbody>{data.members.map(m=><tr className="border-t" key={m.student_id}>
          {[m.name,m.email,m.student_id,m.program,m.classroom,m.joined_at.slice(0,10)].map((v,i)=><td className="p-2" key={i}>{v}</td>)}
        </tr>)}</tbody>
      </table></div>
    </>}
  </details>;
}
