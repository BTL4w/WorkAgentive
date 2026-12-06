"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import type { MeResponse } from "@/shared/api/contracts";

import { getCurrentOrganization } from "./api";

export function OrganizationWorkspace({ actor, children }: {
  actor: MeResponse;
  children: (props: { workspaceName?: string; organizationName?: string; accountAction?: ReactNode }) => ReactNode;
}) {
  const t = useTranslations("organizationPage");
  const membership = actor.membership;
  const current = useQuery({
    queryKey: ["organization", membership.organization_id, membership.id, "current"],
    queryFn: getCurrentOrganization,
  });

  return children({
    workspaceName: current.data?.workspace.name,
    organizationName: current.data?.organization.name,
    accountAction: membership.role === "ADMIN" ? (
      <Link className="secondary-button inline-flex w-full justify-center text-sm" href="/organization">
        {t("settings")}
      </Link>
    ) : undefined,
  });
}
