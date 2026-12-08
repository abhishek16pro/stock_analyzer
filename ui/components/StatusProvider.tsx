"use client";

import { createContext, useContext } from "react";
import { usePoll, type Status } from "@/lib/api";

interface Ctx {
  status?: Status;
  error?: string;
  reload: () => void;
}

const StatusContext = createContext<Ctx>({ reload: () => {} });

/** One /api/status poll shared by the header and every page. */
export function StatusProvider({ children }: { children: React.ReactNode }) {
  const { data, error, reload } = usePoll<Status>("/api/status", 2000);
  return <StatusContext.Provider value={{ status: data, error, reload }}>{children}</StatusContext.Provider>;
}

export const useStatus = () => useContext(StatusContext);
