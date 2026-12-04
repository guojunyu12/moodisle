const mount = document.querySelector('meta[name="app-base"]')?.content.trim().replace(/\/+$/, "") || "";
export const appBase = /^\/(?:[A-Za-z0-9_-]+\/)*[A-Za-z0-9_-]+$/.test(mount) ? mount : "";

function isMounted(path) {
  return appBase && path.startsWith(appBase) && ["", "/", "?", "#"].includes(path.charAt(appBase.length));
}

/** Convert a root-relative application URL to its browser-facing address. */
export function siteUrl(path) {
  if (typeof path !== "string" || !appBase || !path.startsWith("/") || path.startsWith("//") || isMounted(path)) return path;
  return appBase + path;
}

/** Obtain the application route from a browser pathname, including a supplied query or fragment. */
export function appPath(path = location.pathname) {
  if (typeof path !== "string" || !isMounted(path)) return path;
  const route = path.slice(appBase.length);
  return route.startsWith("/") ? route : "/" + route;
}
