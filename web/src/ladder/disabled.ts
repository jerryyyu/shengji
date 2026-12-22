// A proxy outage can also return 503. Only an explicit shutdown hides the page.
export async function ladderDisabled(response: Response): Promise<boolean> {
  if (response.status !== 503) return false;
  const body = await response.json().catch(() => null);
  return body?.error?.code === "ladder_disabled";
}
