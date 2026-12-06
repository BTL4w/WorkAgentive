"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { Suspense, useEffect } from "react";

import { useAuth } from "@/features/auth/auth-provider";
import { OrganizationProfilePage } from "@/features/organization/organization-profile-page";

export default function OrganizationRoute() {
  const t = useTranslations("common");
  return (
    <Suspense fallback={<p role="status" className="p-8">{t("loadingSession")}</p>}>
      <AuthenticatedOrganizationPage />
    </Suspense>
  );
}

function AuthenticatedOrganizationPage() {
  const t = useTranslations("organizationPage");
  const common = useTranslations("common");
  const { actor, bootstrapError, isBootstrapping, retrySession } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!isBootstrapping && !bootstrapError && !actor) router.replace("/login");
  }, [actor, bootstrapError, isBootstrapping, router]);

  if (bootstrapError) return (
    <main className="mx-auto max-w-xl space-y-4 p-8">
      <p role="alert">{common("sessionUnavailableDescription")}</p>
      <button type="button" className="secondary-button" onClick={() => void retrySession()}>{common("retry")}</button>
    </main>
  );
  if (isBootstrapping || !actor) return <p role="status" className="p-8">{common("loadingSession")}</p>;
  if (actor.membership.role !== "ADMIN") return (
    <main className="mx-auto max-w-xl space-y-4 p-8">
      <p role="alert">{t("adminOnly")}</p>
      <Link href="/" className="text-button">{t("back")}</Link>
    </main>
  );

  return <OrganizationProfilePage key={actor.membership.id} actor={actor} />;
}
