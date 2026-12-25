import type { ScopedThreadRef } from "@t3tools/contracts/environment";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { DraftId } from "../composerDraftStore";
import { DEFAULT_PHONE_FRAME_LIMIT, type PhoneFrameLimit } from "./cadFrameRate";

interface CadBinding {
  readonly draftId: DraftId | null;
  readonly threadRef: ScopedThreadRef | null;
}

interface CadState {
  phoneFrameLimit: PhoneFrameLimit;
  setPhoneFrameLimit: (limit: PhoneFrameLimit) => void;
  spaceBindings: Record<string, CadBinding>;
  bind: (spaceKey: string, binding: CadBinding) => void;
}

export const useP3CadStore = create<CadState>()(
  persist(
    (set) => ({
      phoneFrameLimit: DEFAULT_PHONE_FRAME_LIMIT,
      setPhoneFrameLimit: (phoneFrameLimit) => set({ phoneFrameLimit }),
      spaceBindings: {},
      bind: (key, binding) =>
        set((state) => ({
          spaceBindings: { ...state.spaceBindings, [key]: binding },
        })),
    }),
    {
      name: "p3cad:workspace:v1",
      partialize: ({ spaceBindings, phoneFrameLimit }) => ({ spaceBindings, phoneFrameLimit }),
    },
  ),
);
