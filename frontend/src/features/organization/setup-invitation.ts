import type { MeResponse } from "@/shared/api/contracts";

function invitationKey({ organization_id, id }: MeResponse["membership"]) {
  return `organization-setup-offered:${organization_id}:${id}`;
}

export function wasSetupOffered(membership: MeResponse["membership"]) {
  try {
    return localStorage.getItem(invitationKey(membership)) === "1";
  } catch {
    return false;
  }
}

export function setSetupOffered(membership: MeResponse["membership"], offered: boolean) {
  try {
    const key = invitationKey(membership);
    if (offered) localStorage.setItem(key, "1");
    else localStorage.removeItem(key);
  } catch {
    // Setup remains available if browser storage is disabled.
  }
}
