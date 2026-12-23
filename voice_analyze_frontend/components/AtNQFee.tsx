import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { atnq } from "../services/atnq";

type Fee = {bonus:boolean; period:string; amount:number; paid:boolean; url:string|null};
type Entry = {student_id:string; refs:string[]; tech:number; academy:number};
const button = "block rounded-lg bg-emerald-900 text-white text-center p-3 w-full disabled:opacity-50";
const rm = (sen:number) => "RM" + (sen/100).toFixed(2);
const message = (e:unknown) => e instanceof Error ? e.message : "Sila cuba lagi.";

export default function AtNQFee() {
  const [fee,setFee] = useState<Fee>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [copied,setCopied] = useState(false);
  async function load(body?:object) {
    setBusy(true);
    setError("");
    setCopied(false);
    try { setFee(await atnq<Fee>("/payment",body)); }
    catch(e) { setError(message(e)); }
    finally { setBusy(false); }
  }
  useEffect(()=>{ void load(); },[]);
  return <section className="border-t pt-4 space-y-3">
    {fee && <>
      <h3 className="font-bold text-xl">Yuran pembelajaran ATNQ</h3>
      <p>{new Date(fee.period+"-01T12:00:00").toLocaleDateString("ms-MY",{month:"long",year:"numeric"})} · {rm(fee.amount)}</p>
      {fee.bonus && <p className="font-semibold">Baki bulan ini percuma. RM35 meliputi seluruh bulan berikutnya.</p>}
      {fee.paid ? <>
        <p className="text-emerald-800">Bayaran untuk bulan di atas telah disahkan.</p>
        <Link className={button} to="/training">Mulakan latihan</Link>
      </> : <>
        <p>Termasuk penggunaan Tarannum.ai hingga akhir bulan yang tertera. Bayaran perlu diperbaharui secara manual setiap bulan.</p>
        {fee.url ? <>
          <a className={button} href={fee.url}>Bayar {rm(fee.amount)} melalui ToyyibPay</a>
          <button className="underline" onClick={async()=>{
            try { await navigator.clipboard.writeText(fee.url!); setCopied(true); }
            catch { setError("Tekan lama pautan bayaran untuk menyalinnya."); }
          }}>{copied ? "Pautan disalin" : "Salin pautan untuk penjaga"}</button>
          <p className="text-sm">Sudah bayar? Semak status sebelum mencuba lagi. Jangan bayar dua kali.</p>
        </> : <form className="space-y-3" onSubmit={e=>{
          e.preventDefault();
          void load({period:fee.period,phone:new FormData(e.currentTarget).get("phone")});
        }}>
          <label>Telefon untuk bil ToyyibPay
            <input className="block border rounded p-2 w-full" required type="tel" name="phone" pattern="[0-9]{9,15}" placeholder="Contoh 0123456789"/>
          </label>
          <button className={button} disabled={busy}>Jana pautan bayaran</button>
        </form>}
      </>}
    </>}
    {error && <p role="alert" className="text-red-700">{error}</p>}
    <button disabled={busy} className="underline" onClick={()=>load()}>{busy?"Memuatkan…":"Semak status bayaran"}</button>
  </section>;
}

export function FeeReport() {
  const [period,setPeriod] = useState("");
  const [items,setItems] = useState<Entry[]>([]);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  async function load(value:string) {
    setError(""); setItems([]); setBusy(true);
    try {
      const result = await atnq<{period:string;items:Entry[]}>("/admin/payments?period="+encodeURIComponent(value));
      setPeriod(result.period); setItems(result.items);
    } catch(e) { setError(message(e)); }
    finally {setBusy(false);}
  }
  const tech = items.reduce((n,i)=>n+i.tech,0);
  const academy = items.reduce((n,i)=>n+i.academy,0);
  return <section className="my-4 space-y-2">
    <label>Bulan yuran <input type="month" disabled={busy} value={period} onChange={e=>{setPeriod(e.target.value);setItems([]);}}/></label>
    <button disabled={busy} className="underline" onClick={()=>load(period)}>Semak bil ATNQ</button>
    {error && <p role="alert">{error}</p>}
    {period && !busy && !error && items.length>0 && <>
      <p>Jumlah bil berbayar {rm(tech+academy)} · Tarannum Tech {rm(tech)} sebelum caj transaksi · Hak akademi {rm(academy)} sebelum pindahan</p>
      <div className="overflow-auto max-h-60"><table className="w-full text-left"><thead><tr><th>ID pelajar</th><th>Status</th><th>Rujukan</th></tr></thead>
        <tbody>{items.map(i=><tr key={i.student_id}><td>{i.student_id}</td><td>{i.refs.length>1?"Semak bayaran berganda":i.refs.length?"Dibayar":"Menunggu"}</td><td>{i.refs.join(", ")}</td></tr>)}</tbody>
      </table></div>
    </>}
  </section>;
}
