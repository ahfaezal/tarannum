/**
 * Registration component for new users.
 */
import React, { useState, useMemo } from "react";
import { useDispatch, useSelector } from "react-redux";
import { useSearchParams } from "react-router-dom";
import { registerUser } from "../store/slices/authSlice";
import { AppDispatch, RootState } from "../store";
import { validateReferralCode } from "../services/authService";
import { UserPlus, Mail, Lock, User, AlertCircle, Check, X, CheckCircle, Info, Eye, EyeOff } from "lucide-react";

interface RegisterProps {
  studentOnly?: boolean;
  onSwitchToLogin: () => void;
  onSuccess?: (email?: string) => void;
  onClose?: () => void; // Optional: for public users to go back to demo (not used with routing)
}

const Register: React.FC<RegisterProps> = ({ onSwitchToLogin, onSuccess, onClose, studentOnly = false }) => {
  const dispatch = useDispatch<AppDispatch>();
  const [searchParams] = useSearchParams();
  const { isLoading, error } = useSelector((state: RootState) => state.auth);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState("");
  const [icNumber, setIcNumber] = useState("");
  const [address, setAddress] = useState("");
  const [role, setRole] = useState<"student" | "qari">("student");
  const [accountType, setAccountType] = useState<"student" | "qari" | "mentor" | "guardian">("student");
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [referralCode, setReferralCode] = useState<string | null>(null);
  const [referralQariName, setReferralQariName] = useState<string | null>(null);
  const [referralWarning, setReferralWarning] = useState<string | null>(null);
  const courseRegistrationToken = studentOnly ? null : searchParams.get("course_registration");
  const normalizeFullName = (value: string) => value.toUpperCase();

  React.useEffect(() => {
    const rawReferralCode = studentOnly ? null : searchParams.get("ref");
    if (!rawReferralCode) return;

    let cancelled = false;
    const validateReferral = async () => {
      try {
        const result = await validateReferralCode(rawReferralCode);
        if (cancelled) return;
        if (result.valid && result.referralCode && result.qariName) {
          setReferralCode(result.referralCode);
          setReferralQariName(result.qariName);
          setReferralWarning(null);
        } else {
          setReferralCode(null);
          setReferralQariName(null);
          setReferralWarning("Invalid referral code. You may continue registration without Qari assignment.");
        }
      } catch {
        if (!cancelled) {
          setReferralCode(null);
          setReferralQariName(null);
          setReferralWarning("Invalid referral code. You may continue registration without Qari assignment.");
        }
      }
    };

    validateReferral();
    return () => {
      cancelled = true;
    };
  }, [searchParams, studentOnly]);

  React.useEffect(() => {
    if (!courseRegistrationToken) return;
    const courseEmail = searchParams.get("email");
    const courseName = searchParams.get("name");
    if (courseEmail) setEmail(courseEmail.trim().toLowerCase());
    if (courseName) setFullName(normalizeFullName(courseName));
    setRole("student");
    setAccountType("student");
  }, [courseRegistrationToken, searchParams]);

  // Password validation rules
  const passwordRules = useMemo(() => {
    const hasMinLength = password.length >= 8;
    const hasMaxLength = password.length <= 72;
    const hasUppercase = /[A-Z]/.test(password);
    const hasLowercase = /[a-z]/.test(password);
    const hasNumber = /[0-9]/.test(password);
    const hasSpecial = /[!@#$%^&*()_+\-=\[\]{}|;:,.<>?]/.test(password);

    return {
      minLength: hasMinLength,
      maxLength: hasMaxLength,
      uppercase: hasUppercase,
      lowercase: hasLowercase,
      number: hasNumber,
      special: hasSpecial,
    };
  }, [password]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSuccessMessage(null);
    try {
      await dispatch(
        registerUser({
          email,
          password,
          full_name: fullName.trim().toUpperCase() || undefined,
          ic_number: icNumber || undefined,
          address: address || undefined,
          referral_code: role === "student" ? referralCode || undefined : undefined,
          course_registration_token: courseRegistrationToken || undefined,
          role: role, // Use selected role (student or qari)
          account_type: accountType,
        })
      ).unwrap();
      setSuccessMessage("OTP has been sent to your email.");
      const normalizedEmail = email.trim().toLowerCase();
      // Redirect to OTP verification after a short confirmation.
      setTimeout(() => {
        onSuccess?.(normalizedEmail);
      }, 1200);
    } catch (err) {
      // Error is handled by Redux state
      setSuccessMessage(null);
    }
  };

  return (
    <div className="flex min-h-[calc(100dvh-150px)] items-center justify-center bg-gradient-to-br from-green-50 to-blue-50 p-3 sm:p-4 relative">
      <div className="bg-white rounded-2xl shadow-xl p-5 sm:p-8 w-full max-w-md max-h-[100dvh] overflow-y-auto">
        <div className="text-center mb-8">
          <img src="/images/logo-web.jpg" width="80" height="80" alt="Logo Tarannum AI" className="mx-auto mb-4 h-20 w-20 rounded-full object-cover shadow-md" />
          <h1 className="text-3xl font-bold text-gray-800 mb-2">Tarannum AI</h1>
          <p className="text-gray-600">Create your account</p>
        </div>

        {successMessage && (
          <div className="mb-4 p-4 bg-gradient-to-r from-blue-50 to-emerald-50 border-2 border-blue-300 rounded-lg flex items-start gap-3 text-blue-800 shadow-md animate-fade-in">
            <div className="w-10 h-10 bg-blue-500 rounded-full flex items-center justify-center flex-shrink-0">
              <CheckCircle className="w-6 h-6 text-white" />
            </div>
            <div className="flex-1">
              <div className="font-semibold text-blue-900 mb-1 text-base">Registration Successful!</div>
              <span className="text-sm text-blue-700">{successMessage}</span>
              <div className="mt-2 text-xs text-blue-600">
                Redirecting to email verification...
              </div>
            </div>
          </div>
        )}

        {error && (
          <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-red-700">
            <AlertCircle className="w-5 h-5" />
            <span className="text-sm">{error}</span>
          </div>
        )}

        {referralQariName && role === "student" && !successMessage && (
          <div className="mb-4 p-3 bg-emerald-50 border border-emerald-200 rounded-lg flex items-start gap-2 text-emerald-800">
            <CheckCircle className="w-5 h-5 mt-0.5 flex-shrink-0" />
            <div className="text-sm">
              You are registering under Qari: <span className="font-semibold">{referralQariName}</span>
            </div>
          </div>
        )}

        {referralWarning && !successMessage && (
          <div className="mb-4 p-3 bg-amber-50 border border-amber-200 rounded-lg flex items-start gap-2 text-amber-800">
            <AlertCircle className="w-5 h-5 mt-0.5 flex-shrink-0" />
            <span className="text-sm">{referralWarning}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4" style={{ display: successMessage ? 'none' : 'block' }}>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Full Name <span className="text-red-500">*</span>
            </label>
            <div className="relative">
              <User className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <input
                autoComplete="name"
                type="text"
                value={fullName}
                onChange={(e) => setFullName(normalizeFullName(e.target.value))}
                required
                className="w-full pl-10 pr-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent"
                placeholder="YOUR FULL NAME"
              />
            </div>
          </div>

          {!studentOnly && !courseRegistrationToken && <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              IC Number (Optional)
            </label>
            <div className="relative">
              <User className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <input
                type="text"
                value={icNumber}
                onChange={(e) => setIcNumber(e.target.value)}
                className="w-full pl-10 pr-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent"
                placeholder="IC Number / Identity Card Number (Optional)"
              />
            </div>
          </div>}

          {!studentOnly && !courseRegistrationToken && <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Address (Optional)
            </label>
            <div className="relative">
              <User className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <textarea
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                rows={3}
                className="w-full pl-10 pr-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent resize-none"
                placeholder="Address (Optional)"
              />
            </div>
          </div>}

          {!studentOnly && !courseRegistrationToken && <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Account Type <span className="text-red-500">*</span>
            </label>
            <div className="relative">
              <select
                value={accountType}
                onChange={(e) => { const value=e.target.value as "student" | "qari" | "mentor" | "guardian"; setAccountType(value); setRole(value === "student" ? "student" : "qari"); }}
                required
                className="w-full pl-4 pr-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent"
              >
                <option value="student">Pelajar</option>
                <option value="mentor">Pembimbing / Guru</option>
                <option value="guardian">Ibu Bapa / Penjaga</option>
                <option value="qari">Qari</option>
              </select>
            </div>
            <p className="mt-1 text-xs text-gray-500">
              {accountType === "student"
                ? "Pelajar boleh menggunakan sistem selepas pengesahan e-mel."
                : accountType === "qari"
                  ? "Permohonan Qari memerlukan pengesahan profesional oleh pentadbir."
                  : "Akaun pemantauan memerlukan kelulusan pentadbir dan tidak dipaparkan sebagai Qari."}
            </p>
          </div>}

          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Email <span className="text-red-500">*</span>
            </label>
            <div className="relative">
              <Mail className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <input
                autoComplete="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                className="w-full pl-10 pr-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent"
                placeholder="your@email.com"
              />
            </div>
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Password
            </label>
            <div className="relative">
              <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <input
                autoComplete="new-password"
                type={showPassword ? "text" : "password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={8}
                className="w-full pl-10 pr-12 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent"
                placeholder="••••••••"
              />
              <button
                type="button"
                onClick={() => setShowPassword((current) => !current)}
                className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-md text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-700 focus:outline-none focus:ring-2 focus:ring-green-500"
                aria-label={showPassword ? "Hide password" : "Show password"}
                aria-pressed={showPassword}
                title={showPassword ? "Hide password" : "Show password"}
              >
                {showPassword ? <EyeOff className="h-5 w-5" /> : <Eye className="h-5 w-5" />}
              </button>
            </div>
            
            {/* Password Requirements */}
            <div className="mt-2 space-y-1.5">
              <div className={`flex items-center gap-2 text-xs ${passwordRules.minLength ? 'text-green-600' : 'text-gray-500'}`}>
                {passwordRules.minLength ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>At least 8 characters</span>
              </div>
              <div className={`flex items-center gap-2 text-xs ${passwordRules.maxLength ? 'text-green-600' : password.length > 72 ? 'text-red-600' : 'text-gray-500'}`}>
                {passwordRules.maxLength ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>Maximum 72 characters</span>
              </div>
              <div className={`flex items-center gap-2 text-xs ${passwordRules.uppercase ? 'text-green-600' : 'text-gray-500'}`}>
                {passwordRules.uppercase ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>One uppercase letter (A-Z)</span>
              </div>
              <div className={`flex items-center gap-2 text-xs ${passwordRules.lowercase ? 'text-green-600' : 'text-gray-500'}`}>
                {passwordRules.lowercase ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>One lowercase letter (a-z)</span>
              </div>
              <div className={`flex items-center gap-2 text-xs ${passwordRules.number ? 'text-green-600' : 'text-gray-500'}`}>
                {passwordRules.number ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>One number (0-9)</span>
              </div>
              <div className={`flex items-center gap-2 text-xs ${passwordRules.special ? 'text-green-600' : 'text-gray-500'}`}>
                {passwordRules.special ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>One special character (!@#$%^&*()_+-=[]&#123;&#125;|;:,.{`<>`}?)</span>
              </div>
            </div>
          </div>


          <button
            type="submit"
            disabled={isLoading}
            className="w-full bg-green-600 text-white py-2 px-4 rounded-lg font-medium hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-green-500 focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
          >
            {isLoading ? (
              <>
                <div className="w-5 h-5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                Creating account...
              </>
            ) : (
              <>
                <UserPlus className="w-5 h-5" />
                Create Account
              </>
            )}
          </button>
        </form>

        {!successMessage && (
          <div className="mt-6 text-center">
            <p className="text-sm text-gray-600">
              Already have an account?{" "}
              <button
                onClick={onSwitchToLogin}
                className="text-green-600 hover:text-green-700 font-medium"
              >
                Sign in here
              </button>
            </p>
          </div>
        )}
      </div>
    </div>
  );
};

export default Register;
