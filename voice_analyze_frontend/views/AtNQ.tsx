import React, { useEffect, useState } from "react";
import { useSelector } from "react-redux";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RootState } from "../store";
import Login from "../components/Login";
import Register from "../components/Register";
import VerifyEmail from "../components/VerifyEmail";
import AtNQFee from "../components/AtNQFee";
import { atnq, Member, Registration } from "../services/atnq";

const button = "block w-full rounded-xl bg-emerald-900 px-5 py-3 text-center font-semibold text-white hover:bg-emerald-800 disabled:opacity-50";
const field = "mt-1 block w-full rounded-lg border border-slate-300 p-3 bg-white";

export default function AtNQ() {
  const { user, isAuthenticated } = useSelector((s: RootState) => s.auth);
  const [params] = useSearchParams();
  const step = params.get("step");
  const navigate = useNavigate();
  const login = "/atnq?step=login";
  const register = "/atnq?step=register";
  const [info, setInfo] = useState<Registration>();
  const [member, setMember] = useState<Member | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setBusy(true);
    setError("");
    setMember(null);
    Promise.all([atnq<Registration>(""), isAuthenticated && user?.role === "student" ? atnq<Member | null>("/me") : null])
      .then(([state, existing]) => { if (current) { setInfo(state); setMember(existing); } })
      .catch(() => { if (current) { setInfo(undefined); setError("Maklumat tidak dapat dimuatkan. Sila muat semula halaman."); } })
      .finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [user?.id, user?.role, isAuthenticated]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const data = Object.fromEntries(new FormData(event.currentTarget));
      setMember(await atnq<Member>("/join", data));
      navigate("/atnq", {replace:true});
    } catch (e) { setError(e instanceof Error ? e.message : "Sila cuba lagi."); }
    finally { setBusy(false); }
  }

  function content() {
    if (!info) return busy ? "Memuatkan…" : <button onClick={() => location.reload()}>Cuba lagi</button>;
    if (isAuthenticated && user?.role !== "student") return "Sila gunakan akaun pelajar untuk menyertai ATNQ.";
    if (member) return <div className="space-y-4">
      <h2 className="text-2xl font-bold">Akaun pelajar ATNQ</h2>
      <p>{user?.full_name || user?.email}<br/>{member.student_id} · {member.program} · {member.classroom}</p>
      <AtNQFee />
    </div>;
    if (!isAuthenticated && step === "verify") return <VerifyEmail loginPath={login}/>;
    if (!info.opened) return <p>Pendaftaran belum dibuka atau telah ditutup. Sila hubungi penyelaras ATNQ.</p>;
    if (!isAuthenticated) {
      if (step === "login") return <Login onSwitchToRegister={() => navigate(register)} />;
      if (step === "register") return <Register studentOnly onSwitchToLogin={() => navigate(login)}
        onSuccess={email => navigate("/atnq?step=verify&email=" + encodeURIComponent(email || ""))}/>;
      return <div className="space-y-5">
        <h2 className="text-2xl font-bold">Pendaftaran pelajar</h2>
        <p>Yuran pembelajaran akademi termasuk Tarannum.ai ialah RM35 sebulan mengikut bulan kalendar. Daftar mulai 25 haribulan untuk menikmati baki bulan ini percuma dengan bayaran bulan berikutnya.</p>
        <p>Daftar akaun Tarannum.ai dan sahkan e-mel anda. Selepas log masuk, masukkan ID pelajar dan PIN yang diberikan oleh akademi.</p>
        <Link className={button} to={register}>Daftar akaun pelajar</Link>
        <Link className="block text-center text-emerald-800 font-semibold" to={login}>Sudah ada akaun? Log masuk</Link>
      </div>;
    }
    return <form className="space-y-4" onSubmit={submit}>
      <h2 className="text-2xl font-bold">Sertai ATNQ</h2>
      <p>{user?.full_name} ({user?.email})</p>
      <label className="block">ID pelajar<input className={field} required name="student_id" maxLength={40}/></label>
      <label className="block">Program pengajian<select className={field} required name="program" defaultValue="">
        <option value="" disabled>Pilih program</option>{info.programs.map(p => <option key={p}>{p}</option>)}
      </select></label>
      <label className="block">Kelas<input className={field} required name="classroom" maxLength={60}/></label>
      <label className="block">PIN akademi (8 digit)<input className={field} required name="pin" type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{8}" maxLength={8}/></label>
      <p className="text-sm">Pentadbir Tarannum.ai boleh melihat nama, e-mel dan butiran kelas untuk mengurus keahlian ATNQ. Semak maklumat sebelum menghantar.</p>
      <p>Yuran RM35 sebulan termasuk Tarannum.ai. Jika anda mendaftar mulai 25 haribulan, bayaran pertama meliputi bulan berikutnya dan baki bulan ini percuma.</p>
      <button disabled={busy} className={button}>{busy ? "Menghantar…" : "Daftar dan lihat bil"}</button>
    </form>;
  }

  return <main lang="ms" className="min-h-screen bg-emerald-950 px-4 py-10 text-slate-800 grid place-items-center">
    <div className="grid md:grid-cols-2 items-center max-w-5xl w-full gap-8">
      <header className="text-center text-white space-y-4">
        <img src="/images/atnq.png" alt="Lencana ATNQ" className="mx-auto rounded-full w-36 md:w-56"/>
        <h1 className="text-3xl font-bold">Akademi Tahfiz Nurul Quran</h1>
        <p className="italic text-lime-200">Iman, Ilm, Adab &amp; Akhlaq</p>
        <a href="https://atnq.edu.my/" className="underline">atnq.edu.my</a>
      </header>
      <section className="rounded-2xl bg-white p-5 sm:p-8 shadow-xl">
        {content()}
        {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
        <footer className="text-center mt-6 text-sm text-slate-500"><Link to="/">Powered by Tarannum.ai</Link></footer>
      </section>
    </div>
  </main>;
}
