import { createContext } from "react";

export const CadDocumentContext = createContext<{
  title: string;
  docked: boolean;
  capture: () => void;
  openChat: () => void;
} | null>(null);
