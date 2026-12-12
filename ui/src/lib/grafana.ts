/** Grafana, and the dashboards observability/dashboards.py generates (their real uids). */
export const GRAFANA_URL = "https://grafana-shipzen.jeneeldumasia.codes";

/** The "Your app" dashboard with this project's namespace already picked. */
export function appDashboardUrl(namespace: string): string {
  return `${GRAFANA_URL}/d/shipzen-app?var-app=${encodeURIComponent(namespace)}`;
}
