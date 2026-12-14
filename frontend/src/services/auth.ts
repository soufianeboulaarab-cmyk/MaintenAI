import Keycloak from "keycloak-js";

const keycloak = new Keycloak({
  url: "http://127.0.0.1:8180",
  realm: "maintenai",
  clientId: "maintenai-web",
});

let initialization: Promise<boolean> | undefined;

export function initializeAuth() {
  initialization ??= keycloak.init({ onLoad: "check-sso", pkceMethod: "S256", checkLoginIframe: false });
  return initialization;
}

export function currentAccount() {
  return {
    email: String(keycloak.tokenParsed?.email ?? keycloak.tokenParsed?.preferred_username ?? ""),
    roles: keycloak.realmAccess?.roles ?? [],
  };
}

export function signIn() {
  return keycloak.login({ redirectUri: window.location.origin + "/tableau-de-bord" });
}

export function register() {
  return keycloak.register({ redirectUri: window.location.origin + "/tableau-de-bord" });
}

export function signOut() {
  return keycloak.logout({ redirectUri: window.location.origin + "/connexion" });
}

export async function apiFetch(path: string, options: RequestInit = {}) {
  if (!keycloak.authenticated) {
    throw new Error("Reconnecte-toi pour accéder à cette page.");
  }
  try {
    await keycloak.updateToken(30);
  } catch {
    keycloak.clearToken();
    window.location.assign("/connexion");
    throw new Error("Ta session a expiré.");
  }
  const headers = new Headers(options.headers);
  headers.set("Authorization", "Bearer " + keycloak.token);
  return fetch(path, { ...options, headers });
}

export async function submit(path: string, body: Record<string, unknown>, method = "POST", signal?: AbortSignal) {
  const response = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (response.status === 403) throw new Error("Ton rôle ne permet pas cette action.");
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(error?.error?.message ?? "Vérifie les informations saisies et réessaie.");
  }
  return response;
}
