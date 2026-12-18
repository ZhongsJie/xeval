import type { ApiResponses, QueryParams } from "./types";
import { useEffect, useState } from "react";
import { normalize } from "./state";
const cache = new Map<string, Promise<unknown>>();
export function invalidate() {
  cache.clear();
}
export function api<K extends keyof ApiResponses>(
  route: K,
  params?: QueryParams,
  fresh?: boolean,
): Promise<ApiResponses[K]>;
export function api(
  route: string,
  params?: QueryParams,
  fresh?: boolean,
): Promise<unknown>;
export async function api(
  route: string,
  params: QueryParams = {},
  fresh = false,
): Promise<unknown> {
  const entries = Object.entries(params)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => [k, String(v)]);
  const key = route + "?" + new URLSearchParams(entries);
  if (fresh) cache.delete(key);
  if (!cache.has(key)) {
    const pending = fetch("/api/" + key).then(async (response) => {
      const data = await response.json();
      if (!response.ok)
        throw new Error(data.error?.message || "Report data unavailable.");
      return data;
    });
    cache.set(key, pending);
    pending.catch(() => {
      if (cache.get(key) === pending) cache.delete(key);
    });
    if (cache.size > 80) cache.delete(cache.keys().next().value!);
  }
  return cache.get(key);
}
export function useQuery<K extends keyof ApiResponses>(
  route: K,
  params: QueryParams,
  refresh = 0,
  enabled = true,
) {
  const key =
    route +
    "?" +
    new URLSearchParams(
      Object.entries(params)
        .filter(([, v]) => v !== undefined && v !== null)
        .map(([k, v]) => [k, String(v)]),
    ) +
    "@" +
    refresh;
  const [state, setState] = useState<{
    key: string;
    loading: boolean;
    data: ApiResponses[K] | null;
    error: Error | null;
  }>({
    key: "",
    loading: true,
    data: null,
    error: null,
  });
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    setState({ key, loading: true, data: null, error: null });
    api(route, params, route === "reports").then(
      (data) => {
        if (current) setState({ key, data, loading: false, error: null });
      },
      (error) => {
        if (current)
          setState({
            key,
            data: null,
            loading: false,
            error: error instanceof Error ? error : new Error(String(error)),
          });
      },
    );
    return () => {
      current = false;
    };
  }, [key, enabled]);
  return enabled && state.key === key
    ? state
    : { key, data: null, error: null, loading: enabled };
}
export function useLocation() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const changed = () => setHash(location.hash);
    addEventListener("hashchange", changed);
    return () => removeEventListener("hashchange", changed);
  }, []);
  return normalize(hash);
}
export function navigate(change: QueryParams, replace = false) {
  const p = normalize(location.hash);
  for (const [k, v] of Object.entries(change))
    if (v === "" || v === null || v === undefined || v === false) p.delete(k);
    else p.set(k, String(v));
  const target = "#" + p;
  if (replace) {
    history.replaceState({}, "", target);
    dispatchEvent(new Event("hashchange"));
  } else if (location.hash !== target) location.hash = target;
}
