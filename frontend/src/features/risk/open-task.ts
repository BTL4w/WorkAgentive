import { createContext } from "react";

export const OpenRiskTask = createContext<((id: string) => Promise<void>) | null>(null);
