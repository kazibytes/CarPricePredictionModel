import { useEffect, useState } from "react";

/**
 * A tiny hash router: "#/estimate" and so on. Hash routes need no server rewrites (the site is static
 * files on Vercel), survive a reload, and keep the browser's back button working.
 */
export const ROUTES = ["/", "/estimate", "/result", "/insights", "/compare", "/history", "/about"] as const;
export type Route = (typeof ROUTES)[number];

export function parseHash(hash: string): Route {
  const path = hash.replace(/^#/, "").split("?")[0] || "/";
  return (ROUTES as readonly string[]).includes(path) ? (path as Route) : "/";
}

export function navigate(route: Route): void {
  if (parseHash(window.location.hash) === route && window.location.hash === `#${route}`) return;
  window.location.hash = route;
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export const TITLES: Record<Route, string> = {
  "/": "AskWheels: the fair asking price for any used car in Pakistan",
  "/estimate": "Estimate a price · AskWheels",
  "/result": "Your estimate · AskWheels",
  "/insights": "Market insights · AskWheels",
  "/compare": "Compare · AskWheels",
  "/history": "History · AskWheels",
  "/about": "How the estimate works · AskWheels",
};
