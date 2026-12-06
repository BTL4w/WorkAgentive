"use client";

import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useAuth } from "@/features/auth/auth-provider";
import { OrganizationWorkspace } from "@/features/organization/organization-setup";
import { WorkWorkspace } from "@/features/work/workspace";

export default function HomePage() {
  const common = useTranslations("common");
  const router = useRouter();
  const {
    actor,
    bootstrapError,
    isBootstrapping,
    isLoggingOut,
    logout,
    retrySession,
  } = useAuth();
  const [logoutFailed, setLogoutFailed] = useState(false);

  useEffect(() => {
    if (!isBootstrapping && !bootstrapError && actor === null) {
      router.replace("/login");
    }
  }, [actor, bootstrapError, isBootstrapping, router]);

  if (isBootstrapping) {
    return <CenteredStatus message={common("loadingSession")} />;
  }

  if (bootstrapError) {
    return (
      <main className="mx-auto flex min-h-screen max-w-xl items-center bg-[var(--background)] px-6 py-16 text-[var(--foreground)]">
        <section className="w-full rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8">
          <h1 className="text-2xl font-semibold">{common("sessionUnavailableTitle")}</h1>
          <p className="mt-3 text-[var(--chat-muted)]">{common("sessionUnavailableDescription")}</p>
          <button className="primary-button mt-6" type="button" onClick={() => retrySession()}>
            {common("retry")}
          </button>
        </section>
      </main>
    );
  }

  if (actor === null) {
    return <CenteredStatus message={common("redirectingToLogin")} />;
  }

  async function handleLogout() {
    setLogoutFailed(false);
    try {
      await logout();
      router.replace("/login");
    } catch {
      setLogoutFailed(true);
    }
  }

  return (
    <main className="min-h-screen bg-[var(--background)]">
      <Suspense fallback={<CenteredStatus message={common("loadingSession")} />}>
        <OrganizationWorkspace
          key={`${actor.membership.organization_id}:${actor.membership.id}`}
          actor={actor}
        >
          {({ workspaceName, organizationName, accountAction }) => (
            <WorkWorkspace
              actor={organizationName && organizationName !== actor.membership.organization_name ? {
                ...actor, membership: { ...actor.membership, organization_name: organizationName },
              } : actor}
              workspaceName={workspaceName}
              accountAction={accountAction}
              isLoggingOut={isLoggingOut}
              logoutError={logoutFailed}
              onLogout={handleLogout}
            />
          )}
        </OrganizationWorkspace>
      </Suspense>
    </main>
  );
}

function CenteredStatus({ message }: { message: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--background)] px-6">
      <p
        className="rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-2 text-sm font-medium text-[var(--accent)]"
        role="status"
      >
        {message}
      </p>
    </main>
  );
}
