import React, { Suspense, lazy, useEffect } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useDispatch, useSelector } from "react-redux";
import { RootState } from "./store";
import { fetchCurrentUser } from "./store/slices/authSlice";
import PublicLayout from "./layouts/PublicLayout";
import AppLayout from "./layouts/AppLayout";
import ProtectedRoute from "./routes/ProtectedRoute";

const HomePage = lazy(() => import("./views/public/HomePage"));
const AboutPage = lazy(() => import("./views/public/AboutPage"));
const HowToUsePage = lazy(() => import("./views/public/HowToUsePage"));
const DemoPage = lazy(() => import("./views/public/DemoPage"));
const DemoInteractivePage = lazy(() => import("./views/public/DemoInteractivePage"));
const ContactPage = lazy(() => import("./views/public/ContactPage"));
const MuazzinCoursePage = lazy(() => import("./views/public/MuazzinCoursePage"));
const ProfessionalAzanCoursePage = lazy(() => import("./views/public/ProfessionalAzanCoursePage"));
const ProfessionalAzanPutrajayaCoursePage = lazy(() => import("./views/public/ProfessionalAzanPutrajayaCoursePage"));
const ProgramsPage = lazy(() => import("./views/public/ProgramsPage"));
const ProgramDetailPage = lazy(() => import("./views/public/ProgramDetailPage"));
const AchievementsPage = lazy(() => import("./views/public/AchievementsPage"));
const AchievementDetailPage = lazy(() => import("./views/public/AchievementDetailPage"));
const VerifyCertificatePage = lazy(() => import("./views/public/VerifyCertificatePage"));
const AssetPage = lazy(() => import("./views/public/AssetPage"));
const Login = lazy(() => import("./components/Login"));
const Register = lazy(() => import("./components/Register"));
const VerifyEmail = lazy(() => import("./components/VerifyEmail"));
const ForgotPassword = lazy(() => import("./components/ForgotPassword"));
const ConfirmEmailChange = lazy(() => import("./components/ConfirmEmailChange"));
const ActivateAccount = lazy(() => import("./components/ActivateAccount"));
const TrainingPage = lazy(() => import("./views/training/TrainingPage"));
const RecordingPage = lazy(() => import("./views/recording/RecordingPage"));
const StudentProgress = lazy(() => import("./views/StudentProgress"));
const StudentProfile = lazy(() => import("./views/StudentProfile"));
const QariProfile = lazy(() => import("./views/QariProfile"));
const QariDashboard = lazy(() => import("./views/QariDashboard"));
const QariContentEditor = lazy(() => import("./components/QariContentEditor"));
const AdminQariContentManager = lazy(() => import("./views/AdminQariContentManager"));
const AdminMode = lazy(() => import("./views/AdminMode"));
const AdminDashboard = lazy(() => import("./views/AdminDashboard"));
const AdminPromotionRegistrations = lazy(() => import("./views/AdminPromotionRegistrations"));
const ExpertValidationPage = lazy(() => import("./views/ExpertValidationPage"));
const AdminExpertValidation = lazy(() => import("./views/AdminExpertValidation"));
const CertificatesPage = lazy(() => import("./views/CertificatesPage"));
const QariCertification = lazy(() => import("./views/QariCertification"));
const AdminCertification = lazy(() => import("./views/AdminCertification"));
const CourseScannerPage = lazy(() => import("./views/CourseScannerPage"));
const CourseJoinPage = lazy(() => import("./views/CourseJoinPage"));
const AtNQ = lazy(() => import("./views/AtNQ"));

const PageLoader = () => (
  <div className="flex min-h-[40vh] items-center justify-center" role="status">
    <div className="h-8 w-8 animate-spin rounded-full border-4 border-emerald-500 border-t-transparent" />
    <span className="sr-only">Loading page</span>
  </div>
);

const ProfileRoute = () => {
  const role = useSelector((state: RootState) => state.auth.user?.role);
  if (role === "student") return <StudentProfile />;
  if (role === "qari") return <QariProfile />;
  return <Navigate to="/" replace />;
};

const App: React.FC = () => {
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const location = useLocation();
  const { isAuthenticated } = useSelector((state: RootState) => state.auth);
  const isLightweightPublicPage = ["/", "/about", "/how-to-use", "/demo", "/demo/interactive", "/contact", "/program", "/pencapaian"].includes(location.pathname) || location.pathname.startsWith("/program/") || location.pathname.startsWith("/pencapaian/") || location.pathname.startsWith("/verify/") || /^\/TAR-/i.test(location.pathname);

  useEffect(() => {
    if (!isLightweightPublicPage && !isAuthenticated && localStorage.getItem("tarannum_auth_token")) {
      dispatch(fetchCurrentUser() as any);
    }
  }, [dispatch, isAuthenticated, isLightweightPublicPage]);

  return (
    <Suspense fallback={<PageLoader />}>
      <Routes>
        <Route path="/atnq" element={<AtNQ />} />
        <Route element={<PublicLayout />}>
          <Route path="/" element={<HomePage />} />
          <Route path="/about" element={<AboutPage />} />
          <Route path="/how-to-use" element={<HowToUsePage />} />
          <Route path="/demo" element={<DemoPage />} />
          <Route path="/demo/interactive" element={<DemoInteractivePage />} />
          <Route path="/contact" element={<ContactPage />} />
          <Route path="/program" element={<ProgramsPage />} />
          <Route path="/program/:slug" element={<ProgramDetailPage />} />
          <Route path="/pencapaian" element={<AchievementsPage />} />
          <Route path="/pencapaian/:slug" element={<AchievementDetailPage />} />
          <Route path="/kursus-pemantapan-muazzin/*" element={<MuazzinCoursePage />} />
          <Route path="/kursus-profesional-azan/*" element={<ProfessionalAzanCoursePage />} />
          <Route path="/kursus-profesional-azan-putrajaya/*" element={<ProfessionalAzanPutrajayaCoursePage />} />
          <Route path="/verify/:token" element={<VerifyCertificatePage />} />
          <Route path="/:deviceId" element={<AssetPage />} />
          <Route path="/login" element={isAuthenticated ? <Navigate to="/training" replace /> : <Login onSwitchToRegister={() => navigate("/register")} onSuccess={() => navigate(new URLSearchParams(location.search).get("next") || "/training")} />} />
          <Route path="/register" element={isAuthenticated ? <Navigate to="/training" replace /> : <Register onSwitchToLogin={() => navigate("/login")} onSuccess={(email) => navigate(`/verify-email?email=${encodeURIComponent(email || "")}`)} />} />
          <Route path="/verify-email" element={<VerifyEmail />} />
          <Route path="/forgot-password" element={isAuthenticated ? <Navigate to="/training" replace /> : <ForgotPassword />} />
          <Route path="/confirm-email-change" element={<ConfirmEmailChange />} />
          <Route path="/activate-account" element={<ActivateAccount />} />
        </Route>

        <Route element={<ProtectedRoute />}>
          <Route element={<AppLayout />}>
            <Route path="/training" element={<TrainingPage />} />
            <Route path="/recording" element={<RecordingPage />} />
            <Route element={<ProtectedRoute roles={["student"]} />}>
              <Route path="/progress" element={<StudentProgress />} />
              <Route path="/certificates" element={<CertificatesPage />} />
              <Route path="/course/scan" element={<CourseScannerPage />} />
              <Route path="/course/join/:token" element={<CourseJoinPage />} />
            </Route>
            <Route element={<ProtectedRoute roles={["student", "qari"]} />}>
              <Route path="/profile" element={<ProfileRoute />} />
            </Route>
            <Route element={<ProtectedRoute roles={["qari"]} />}>
              <Route path="/dashboard" element={<QariDashboard />} />
              <Route path="/qari/expert-validation" element={<ExpertValidationPage />} />
              <Route path="/qari/certification" element={<QariCertification />} />
              <Route path="/qari/content/edit/:contentId" element={<QariContentEditor />} />
            </Route>
            <Route element={<ProtectedRoute roles={["admin"]} />}>
              <Route path="/admin/pendaftaran-kursus" element={<AdminPromotionRegistrations />} />
              <Route path="/admin/pendaftaran-kursus/:campaignSlug" element={<AdminPromotionRegistrations />} />
              <Route path="/admin" element={<AdminDashboard />} />
              <Route path="/admin/qari/:qariId/content" element={<AdminQariContentManager />} />
              <Route path="/admin/qari/:qariId/content/edit/:contentId" element={<QariContentEditor />} />
              <Route path="/admin/presets" element={<AdminMode view="presets" />} />
              <Route path="/admin/users" element={<AdminMode view="users" />} />
              <Route path="/admin/monitoring" element={<AdminMode view="monitoring" />} />
              <Route path="/admin/expert-validation" element={<AdminExpertValidation />} />
              <Route path="/admin/certification" element={<AdminCertification />} />
            </Route>
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
};

export default App;
