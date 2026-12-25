/**
 * Helpers to bind a simulated device's Geofence strictly to a specific simulation route ID
 * via a clean metadata tag in `description`, avoiding false alerts across unrelated routes.
 */

const ROUTE_TAG_RE = /\[route:([^\]]+)\]/;

export function extractRouteIdFromDescription(description: string | null | undefined): string | null {
  if (!description) return null;
  const m = description.match(ROUTE_TAG_RE);
  return m ? m[1].trim() : null;
}

export function stripRouteTagFromDescription(description: string | null | undefined): string {
  if (!description) return '';
  return description.replace(ROUTE_TAG_RE, '').trim();
}

export function attachRouteTagToDescription(description: string, routeId: string | null | undefined): string | null {
  const clean = stripRouteTagFromDescription(description);
  if (!routeId) return clean || null;
  return clean ? `${clean} [route:${routeId}]` : `[route:${routeId}]`;
}
