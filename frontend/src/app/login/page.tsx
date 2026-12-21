"use client";

import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { loginInputSchema } from "@/features/auth/api";
import { useAuth } from "@/features/auth/auth-provider";
import { ApiError } from "@/shared/api/client";
import { admissionRetryDetailsSchema } from "@/shared/api/contracts";
import { WorkAgentiveMark, WorkAgentiveWordmark } from "@/shared/brand/workagentive-logo";
import { LocaleSwitcher } from "@/shared/i18n/locale-switcher";
import { ThemeToggle } from "@/shared/theme/theme-toggle";

type FieldErrors = {
  email?: string;
  password?: string;
};

const demoAccounts = [
  { email: "admin@example.test", role: "ADMIN" },
  { email: "manager@example.test", role: "MANAGER" },
  { email: "employee@example.test", role: "EMPLOYEE" },
] as const;

export default function LoginPage() {
  const t = useTranslations("auth.login");
  const common = useTranslations("common");
  const assistant = useTranslations("assistant");
  const router = useRouter();
  const { actor, reason, isBootstrapping, bootstrapError, isLoggingIn, login, retrySession } = useAuth();
  const [email, setEmail] = useState("manager@example.test");
  const passwordInput = useRef<HTMLInputElement>(null);
  const [revealed, setRevealed] = useState(false);
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!isBootstrapping && actor !== null) {
      router.replace("/");
    }
  }, [actor, isBootstrapping, router]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFieldErrors({});
    setFormError(null);

    const parsed = loginInputSchema.safeParse({ email: email.trim(), password });
    if (!parsed.success) {
      const flattened = parsed.error.flatten().fieldErrors;
      const invalid = flattened.email ? "email" : "password";
      document.getElementById(invalid)?.focus();
      setFieldErrors({
        email: flattened.email ? t("validation.email") : undefined,
        password: flattened.password ? t("validation.password") : undefined,
      });
      return;
    }

    try {
      await login(parsed.data);
      router.replace("/");
    } catch (error) {
      if (error instanceof ApiError && error.code === "LOGIN_RATE_LIMITED" && error.status === 429) {
        const parsedDetails = admissionRetryDetailsSchema.safeParse(error.details);
        setFormError(
          t("rateLimited", { seconds: parsedDetails.success ? parsedDetails.data.retry_after_seconds : 60 }),
        );
        return;
      }
      if (error instanceof ApiError && error.code === "INVALID_CREDENTIALS") {
        setFormError(t("invalidCredentials"));
        return;
      }
      setFormError(t("unexpectedError"));
    }
  }

  if (isBootstrapping) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[var(--background)] px-6 text-[var(--foreground)]">
        <p
          className="rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-2 text-sm font-medium text-[var(--accent)]"
          role="status"
        >
          {common("loadingSession")}
        </p>
      </main>
    );
  }

  return (
    <main className="login-shell">
      <div className="login-toolbar">
        <ThemeToggle />
        <LocaleSwitcher />
      </div>

      <section className="login-hero">
        <div>
          <div className="login-hero-brand">
            <span className="login-hero-mark" aria-hidden="true">
              <WorkAgentiveMark size={34} />
            </span>
            <WorkAgentiveWordmark brand={t("product")} className="login-hero-wordmark" />
          </div>
          <h1 className="hero-title">{t("heroTitle")}</h1>
          <p className="mt-5 max-w-lg text-base leading-7 text-[#bcbfd0]">{t("heroDescription")}</p>

          <svg className="login-diagram" viewBox="0 0 470 135" fill="none" aria-hidden="true">
            <path
              d="M14 68H84Q110 68 110 42T136 16H330Q356 16 356 42T382 68H456M84 68H386M84 68Q110 68 110 94T136 120H330Q356 120 356 94T382 68"
              stroke="#8277c7"
              strokeWidth="1.5"
            />
            {[14, 456].map((x) => (
              <circle key={x} cx={x} cy="68" r="8" stroke="#bfb4ff" strokeWidth="2" fill="#201c38" />
            ))}
            {[
              [142, 4, 108],
              [185, 56, 132],
              [169, 108, 86],
            ].map(([x, y, width], i) => (
              <g key={x} transform={`translate(${x} ${y})`}>
                <rect width={width} height="24" rx="8" fill={["#296758", "#a497ff", "#38394b"][i]} />
                <circle cx="13" cy="12" r="4" fill={["#82eac5", "#342963", "#b3b4cf"][i]} />
                <path
                  d={`M25 12h${width - 40}`}
                  stroke={i === 1 ? "#6355b7" : "#ffffff"}
                  strokeOpacity=".4"
                  strokeWidth="3"
                  strokeLinecap="round"
                />
              </g>
            ))}
          </svg>
          <div className="login-pillars">
            <div className="login-pillar">
              <span className="login-pillar-dot" aria-hidden="true" />
              <span>{assistant("orchestratorBadge")}</span>
            </div>
            <div className="login-pillar">
              <span className="login-pillar-dot" aria-hidden="true" />
              <span>{assistant("governanceBadge")}</span>
            </div>
          </div>
        </div>
        <p className="max-w-md text-xs leading-6 text-[#a8a9bc]">{t("localOnly")}</p>
      </section>

      <section className="login-entry">
        <div className="login-card">
          <div className="login-mobile-brand lg:hidden">
            <span className="assistant-brand-icon" aria-hidden="true">
              <WorkAgentiveMark size={20} />
            </span>
            <WorkAgentiveWordmark brand={t("product")} className="text-base tracking-tight" />
          </div>

          <p className="eyebrow">{t("eyebrow")}</p>
          <h2 className="section-title mt-2 text-3xl font-semibold tracking-tight text-[var(--foreground)]">
            {t("title")}
          </h2>
          <p className="mt-2.5 text-sm leading-6 text-[var(--chat-muted)]">{t("description")}</p>

          {reason === "SESSION_EXPIRED" ? (
            <p
              className="mt-6 rounded-xl border border-[var(--warn-border)] bg-[var(--warn-bg)] p-4 text-sm text-[var(--warn-fg)]"
              role="alert"
            >
              {t("sessionExpired")}
            </p>
          ) : null}

          {bootstrapError ? (
            <div
              className="mt-6 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger-fg)]"
              role="alert"
            >
              <p>{common("sessionUnavailableDescription")}</p>
              <button className="mt-2 font-semibold underline" type="button" onClick={() => retrySession()}>
                {common("retry")}
              </button>
            </div>
          ) : null}

          <form className="mt-7 space-y-5" noValidate onSubmit={handleSubmit}>
            <div>
              <label className="text-sm font-medium text-[var(--fg-secondary)]" htmlFor="email">
                {t("email")}
              </label>
              <input
                aria-describedby={fieldErrors.email ? "email-error" : undefined}
                aria-invalid={Boolean(fieldErrors.email)}
                autoComplete="email"
                className="form-input mt-2"
                id="email"
                name="email"
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
              {fieldErrors.email ? (
                <p className="mt-2 text-sm text-[var(--danger-fg)]" id="email-error">
                  {fieldErrors.email}
                </p>
              ) : null}
            </div>

            <div>
              <label className="text-sm font-medium text-[var(--fg-secondary)]" htmlFor="password">
                {t("password")}
              </label>
              <div className="login-password">
                <input
                  ref={passwordInput}
                  aria-describedby={fieldErrors.password ? "password-error" : undefined}
                  aria-invalid={Boolean(fieldErrors.password)}
                  autoComplete="current-password"
                  className="form-input mt-2"
                  id="password"
                  name="password"
                  type={revealed ? "text" : "password"}
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
                <button type="button" aria-controls="password" onClick={() => setRevealed((value) => !value)}>
                  {t(revealed ? "conceal" : "reveal")}
                </button>
              </div>
              {fieldErrors.password ? (
                <p className="mt-2 text-sm text-[var(--danger-fg)]" id="password-error">
                  {fieldErrors.password}
                </p>
              ) : null}
            </div>

            {formError ? (
              <p
                className="rounded-xl border border-[var(--danger-border)] bg-[var(--danger-bg)] p-4 text-sm text-[var(--danger-fg)]"
                role="alert"
              >
                {formError}
              </p>
            ) : null}

            <button className="primary-button w-full" disabled={isLoggingIn} type="submit">
              {isLoggingIn ? t("submitting") : t("submit")}
            </button>
          </form>

          <div className="login-demo-box">
            <p className="text-sm font-semibold text-[var(--foreground)]">{t("demoTitle")}</p>
            <p className="mt-1.5 text-xs leading-5 text-[var(--chat-muted)]">{t("demoDescription")}</p>
            <div className="login-demo-accounts">
              {demoAccounts.map((account) => (
                <button
                  key={account.email}
                  type="button"
                  className="login-demo-account"
                  aria-pressed={email === account.email}
                  disabled={isLoggingIn}
                  onClick={() => {
                    setEmail(account.email);
                    setRevealed(false);
                    setFieldErrors({});
                    setFormError(null);
                    passwordInput.current?.focus();
                  }}
                >
                  <span>{account.email}</span>
                  <span className="text-[10px] font-sans font-semibold tracking-wider text-[var(--accent)]">
                    {account.role}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}
