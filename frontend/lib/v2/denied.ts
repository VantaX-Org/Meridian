import { isAxiosError } from "axios";

/** True when a request failed with HTTP 403: the caller is signed in but not assigned to this. */
export const isForbidden = (e: unknown): boolean => isAxiosError(e) && e.response?.status === 403;

/** True when an API error is a 403: the person may not open this screen. Screens then show DeniedState, not an error. */
export function isDenied(err: unknown): boolean {
  return (err as { response?: { status?: number } } | null)?.response?.status === 403;
}
