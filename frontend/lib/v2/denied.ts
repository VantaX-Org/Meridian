/** True when an API error is a 403: the person may not open this screen. Screens then show DeniedState, not an error. */
export function isDenied(err: unknown): boolean {
  return (err as { response?: { status?: number } } | null)?.response?.status === 403;
}
