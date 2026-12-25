import "server-only";

import { backendFetch } from "@/lib/api";

export type AdLimit = { amount: number | null; currency: string | null };

export const getAdLimit = () => backendFetch<AdLimit>("/workspace/ad-limit");
