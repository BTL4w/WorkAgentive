import { requestJson } from "@/shared/api/client";

import {
  currentOrganizationSchema,
  organizationSetupSchema,
  type CurrentOrganization,
  type OrganizationSetupSnapshot,
  type SaveOrganizationSetup,
} from "./contracts";

const currentPath = "/api/v1/organization/current";
const setupPath = `${currentPath}/setup`;

export function getCurrentOrganization(): Promise<CurrentOrganization> {
  return requestJson(currentPath, { schema: currentOrganizationSchema });
}

export function getOrganizationSetup(): Promise<OrganizationSetupSnapshot> {
  return requestJson(setupPath, { schema: organizationSetupSchema });
}

export function saveOrganizationSetup(input: SaveOrganizationSetup): Promise<OrganizationSetupSnapshot> {
  return requestJson(setupPath, {
    init: {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    schema: organizationSetupSchema,
  });
}
