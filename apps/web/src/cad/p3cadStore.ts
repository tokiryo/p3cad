import type { ScopedThreadRef } from "@t3tools/contracts/environment";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { DraftId } from "../composerDraftStore";

interface CadBinding {
  readonly draftId: DraftId | null;
  readonly threadRef: ScopedThreadRef | null;
}

interface CadState {
  spaceBindings: Record<string, CadBinding>;
  bind: (spaceKey: string, binding: CadBinding) => void;
}

export const useP3CadStore = create<CadState>()(
  persist(
    (set) => ({
      spaceBindings: {},
      bind: (key, binding) =>
        set((state) => ({
          spaceBindings: { ...state.spaceBindings, [key]: binding },
        })),
    }),
    {
      name: "p3cad:workspace:v1",
      partialize: ({ spaceBindings }) => ({ spaceBindings }),
    },
  ),
);
