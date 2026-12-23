import { getAuthHeader } from "./authService";

export type Member = { student_id: string; classroom: string; program: string; joined_at: string };
export type Registration = { opened: boolean; pin_required: boolean; programs: string[] };
export type Roster = Registration & {
  members: (Member & { name: string | null; email: string })[];
  url: string;
  qr: string;
};

export async function atnq<T>(path: string, body?: object): Promise<T> {
  const res = await fetch((import.meta.env.VITE_API_URL || "http://localhost:8000") + "/api/institutions/atnq" + path, {
    headers: { ...getAuthHeader(), ...(body ? {"Content-Type": "application/json"} : {}) },
    method: body ? "POST" : "GET", cache: "no-store",
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Semak maklumat yang dimasukkan.");
  return data;
}
