import { getAuthHeader } from "./authService";
import { certificationErrorMessage } from '../utils/certificationRequestUtils';

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

const request = async <T>(path: string, options: RequestInit = {}): Promise<T> => {
  const method = (options.method || "GET").toUpperCase();
  const execute = () => fetch(`${API_URL}/api/certification${path}`, {
      ...options,
      headers: { "Content-Type": "application/json", ...getAuthHeader(), ...(options.headers || {}) },
    });
  let response: Response;
  try {
    response = await execute();
  } catch (error) {
    if (method !== "GET") throw error;
    await new Promise(resolve => setTimeout(resolve, 750));
    response = await execute();
  }
  if (method === "GET" && [502, 503, 504].includes(response.status)) {
    await new Promise(resolve => setTimeout(resolve, 750));
    response = await execute();
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(certificationErrorMessage(error.detail));
  }
  return response.json();
};
export const managedCertificationRequest = request;

export interface CEOSignatureStatus {uploaded: boolean; checksum: string | null; updated_at: string | null}
export const getCEOSignatureStatus = () => request<CEOSignatureStatus>('/admin/ceo-signature');
export const getCEOSignaturePreview = async () => {
  const response = await fetch(`${API_URL}/api/certification/admin/ceo-signature/preview`, {headers: getAuthHeader()});
  if (!response.ok) throw new Error('Gagal memuatkan pratonton tandatangan CEO');
  return response.blob();
};
export const uploadCEOSignature = async (file: File): Promise<CEOSignatureStatus> => {
  const body = new FormData(); body.append('file', file);
  const response = await fetch(`${API_URL}/api/certification/admin/ceo-signature`, {method: 'POST', headers: getAuthHeader(), body});
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || 'Gagal menyimpan tandatangan CEO');
  return response.json();
};

export interface CourseProgress {
  course_id: string;
  enrollment_id: string;
  title: string;
  certificate_course_title: string;
  competency_name?: string | null;
  starts_at: string;
  attendance_status: "registered" | "attended" | "absent";
  reference_duration_seconds: number;
  required_practice_seconds: number;
  required_recording_count: number;
  attempted_recording_count: number;
  actual_valid_recording_count: number;
  uncredited_recording_count: number;
  minimum_recording_duration_seconds: number;
  valid_recording_count: number;
  remaining_recording_count: number;
  eligible: boolean;
  certificate_id?: string | null;
  deadline: string;
  submission_open?: boolean;
}

export interface CertificateSummary {
  id: string;
  certificate_number: string;
  certificate_type: "attendance" | "competency_tarannum" | "competency_azan" | "award_gold" | "award_silver" | "award_bronze";
  status: string;
  issued_at: string;
  details: Record<string, any>;
  publication_held?: boolean;
  profile_incomplete?: boolean;
}

export interface StudentFlowPreview {
  student: { id: string; full_name: string; email: string; profile_complete: boolean; missing_profile_fields: string[] };
  courses: Array<CourseProgress & { certificate_category: 'tarannum' | 'azan'; display_valid_recording_count: number; eligibility_override: boolean }>;
  competency_eligibility: CompetencyEligibility[];
  certificates: CertificateSummary[];
  read_only: true;
}

export interface CompetencyEligibility {
  session_id: string;
  reference_title: string;
  maqam?: string;
  score: number;
  application_id?: string | null;
  application_status?: string | null;
  created_at: string;
  course_id?: string | null;
  course_title?: string | null;
  certificate_type?: 'competency_tarannum' | 'competency_azan' | null;
  attendance_verified: boolean;
  practice_60_minutes_complete: boolean;
  can_submit: boolean;
  blocked_reason?: string | null;
  payment_required?: boolean;
  payment_status?: string | null;
  payment_token?: string | null;
  payment_amount_cents?: number;
  submission_action?: 'initial' | 'reassessment' | 'private';
  assessment_attempt?: number;
  submission_deadline?: string | null;
  submission_open?: boolean;
  active_application_id?: string | null;
}

export interface CertificationCourse {
  id: string;
  qari_id?: string | null;
  title: string;
  certificate_course_title: string;
  competency_name?: string | null;
  certificate_category: "tarannum" | "azan";
  reference_id: string;
  reference_title: string;
  reference_duration_seconds: number;
  required_practice_seconds: number;
  required_recording_count: number;
  starts_at: string;
  duration_minutes: number;
  location?: string;
  required_practice_minutes: number;
  completion_window_days: number;
  status: string;
  join_enabled?: boolean;
  join_expires_at?: string | null;
}

export interface CourseJoinLink {
  course_id: string;
  join_url: string;
  manual_code: string;
  enabled: boolean;
  expires_at?: string | null;
}

export interface CourseJoinPreview {
  course: CertificationCourse;
  qari_name: string;
  already_joined: boolean;
}

export interface CourseJoinResult {
  joined: boolean;
  created: boolean;
  course_id: string;
  course_title: string;
  qari_id: string;
  qari_name: string;
  reference_id: string;
  reference_title: string;
  attendance_status: string;
  training_path: string;
}

export interface QariApplication {
  id: string;
  student_name: string;
  session_id: string;
  reference_id: string;
  certificate_type: string;
  score_snapshot: number;
  suggested_grade: string;
  final_grade?: string;
  status: string;
  qari_notes?: string;
  qari_assessment?: Record<string, number>;
  qari_score?: number;
  critical_error?: boolean;
  assessment_attempt?: number;
  payment_required?: boolean;
  submitted_at: string;
}

export interface QariFlowPreview {
  qari: { id: string; full_name: string; email: string; is_active: boolean; is_approved: boolean; signature_uploaded: boolean };
  applications: QariApplication[];
  read_only: true;
}

export const competencyGradeForScore = (score: number): { label: string; range: string } | null => {
  if (score >= 90) return { label: 'Mumtaz', range: '90–100%' };
  if (score >= 75) return { label: 'Jayyid Jiddan', range: '75–89%' };
  if (score >= 60) return { label: 'Jayyid', range: '60–74%' };
  return null;
};

export const getStudentCourseProgress = () => request<CourseProgress[]>("/student/courses");
export const getCompetencyEligibility = () => request<CompetencyEligibility[]>("/student/competency-eligibility");
export const submitCompetencyApplication = (sessionId: string, certificateType: string, courseId: string) => request<any>("/student/competency-applications", { method: "POST", body: JSON.stringify({ session_id: sessionId, certificate_type: certificateType, course_id: courseId }) });
export const createPrivateAssessmentCheckout = (sessionId: string, certificateType: string) => request<{status: string; payment_token: string; checkout_url?: string; application_id?: string | null}>("/student/private-assessment-checkout", { method: "POST", body: JSON.stringify({ session_id: sessionId, certificate_type: certificateType }) });
export const createCourseReassessmentCheckout = (sessionId: string, certificateType: string, courseId: string) => request<{status: string; payment_token: string; checkout_url?: string; application_id?: string | null}>("/student/course-reassessment-checkout", { method: "POST", body: JSON.stringify({ session_id: sessionId, certificate_type: certificateType, course_id: courseId }) });
export const getPrivateAssessmentPaymentStatus = (token: string) => request<{status: string; amount_cents: number; application_id?: string | null}>(`/student/private-assessment-payments/${encodeURIComponent(token)}`);
export const getMyCertificates = () => request<CertificateSummary[]>("/certificates/mine");
export const getAdminUserCertificates = (userId: string) => request<CertificateSummary[]>(`/admin/users/${encodeURIComponent(userId)}/certificates`);
export const getAdminStudentFlowPreview = (userId: string) => request<StudentFlowPreview>(`/admin/users/${encodeURIComponent(userId)}/student-flow-preview`);
export const getCertificationNotifications = () => request<any[]>("/notifications");
export const getAdminCourses = () => request<CertificationCourse[]>("/admin/courses");
export const createCertificationCourse = (payload: Record<string, any>) => request<CertificationCourse>("/admin/courses", { method: "POST", body: JSON.stringify(payload) });
export const enrollCourseStudents = (courseId: string, studentIds: string[]) => request<{ created: number; required_recording_count: number }>(`/admin/courses/${courseId}/enroll`, { method: "POST", body: JSON.stringify({ student_ids: studentIds }) });
export const getCourseEnrollments = (courseId: string) => request<any[]>(`/admin/courses/${courseId}/enrollments`);
export const setEnrollmentAttendance = (enrollmentId: string, attendance_status: string) => request<any>(`/admin/enrollments/${enrollmentId}/attendance`, { method: "PATCH", body: JSON.stringify({ attendance_status }) });
export const getManagedCourseJoinLink = (courseId: string) => request<CourseJoinLink>(`/managed/courses/${courseId}/join-link`, { method: "POST", body: JSON.stringify({ rotate: false }) });
export const updateManagedCourseJoinLink = (courseId: string, payload: {rotate?: boolean; enabled?: boolean}) => request<CourseJoinLink>(`/managed/courses/${courseId}/join-link`, { method: "POST", body: JSON.stringify(payload) });
export const getCourseJoinPreview = (token: string) => request<CourseJoinPreview>(`/student/course-join/${encodeURIComponent(token)}`);
export const joinCourseWithQr = (token: string) => request<CourseJoinResult>(`/student/course-join/${encodeURIComponent(token)}`, { method: "POST", body: "{}" });
export const getManagedCourseJoinQr = async (courseId: string): Promise<Blob> => {
  const response = await fetch(`${API_URL}/api/certification/managed/courses/${encodeURIComponent(courseId)}/join-qr`, {headers: getAuthHeader()});
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || 'Gagal menjana QR kursus');
  return response.blob();
};
export const getQariApplications = () => request<QariApplication[]>("/qari/applications");
export const getAdminQariFlowPreview = (userId: string) => request<QariFlowPreview>(`/admin/users/${encodeURIComponent(userId)}/qari-flow-preview`);
export const decideQariApplication = (id: string, payload: Record<string, any>) => request<{ status: string; certificate_id?: string }>(`/qari/applications/${id}/decision`, { method: "POST", body: JSON.stringify(payload) });

export const uploadQariSignature = async (file: File) => {
  const data = new FormData();
  data.append("file", file);
  const response = await fetch(`${API_URL}/api/certification/qari/signature`, { method: "POST", headers: getAuthHeader(), body: data });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Signature upload failed");
  return response.json();
};

export const getCertificatePdfBlob = async (id: string): Promise<Blob> => {
  const response = await fetch(`${API_URL}/api/certification/certificates/${id}/download`, { headers: getAuthHeader() });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Certificate download failed");
  return response.blob();
};

export const downloadCertificate = async (id: string, number: string) => {
  const url = URL.createObjectURL(await getCertificatePdfBlob(id));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${number}.pdf`;
  anchor.click();
  URL.revokeObjectURL(url);
};

export const verifyCertificate = async (token: string) => {
  const response = await fetch(`${API_URL}/api/certification/verify/${encodeURIComponent(token)}`);
  if (!response.ok) throw new Error(response.status === 404 ? "Sijil tidak ditemui" : "Semakan sijil gagal");
  return response.json();
};
