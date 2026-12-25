export const PHONE_DISPLAY_QUERY =
  "(pointer: coarse) and (max-width: 500px), (pointer: coarse) and (max-height: 500px)";

export const PHONE_FRAME_LIMITS = [30, 45, 0] as const;
export type PhoneFrameLimit = (typeof PHONE_FRAME_LIMITS)[number];
export const DEFAULT_PHONE_FRAME_LIMIT = 30;
