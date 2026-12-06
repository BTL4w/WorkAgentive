import { requestJson } from "@/shared/api/client";

import {
  currentOrganizationSchema,
  organizationSetupSchema,
  type CurrentOrganization,
  type OrganizationSetupSnapshot,
  type UpdateOrganizationSetup,
} from "./contracts";

const currentPath = "/api/v1/organization/current";
const setupPath = `${currentPath}/setup`;

export function getCurrentOrganization(): Promise<CurrentOrganization> {
  return requestJson(currentPath, { schema: currentOrganizationSchema });
}

export function getOrganizationSetup(): Promise<OrganizationSetupSnapshot> {
  return requestJson(setupPath, { schema: organizationSetupSchema });
}

export function updateOrganizationSetup(input: UpdateOrganizationSetup): Promise<OrganizationSetupSnapshot> {
  return requestJson(setupPath, {
    init: {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    schema: organizationSetupSchema,
  });
}
