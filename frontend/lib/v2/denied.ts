import { isAxiosError } from "axios";

/** True when a request failed with HTTP 403: the caller is signed in but not assigned to this. */
export const isForbidden = (e: unknown): boolean => isAxiosError(e) && e.response?.status === 403;
