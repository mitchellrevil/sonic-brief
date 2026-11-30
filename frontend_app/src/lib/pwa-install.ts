import { exposeFeature, featureEvent, newActionId } from "@/lib/telemetry";

export interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

type InstallPromptListener = (event: InstallPromptEvent | null) => void;

let deferredInstallPrompt: InstallPromptEvent | null = null;
let initialized = false;
let installActionId: string | undefined;
const listeners = new Set<InstallPromptListener>();

function publish(event: InstallPromptEvent | null) {
  deferredInstallPrompt = event;
  listeners.forEach((listener) => listener(event));
}

export function initializeInstallPromptCapture() {
  if (initialized || typeof window === "undefined") return;
  initialized = true;

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    publish(event as InstallPromptEvent);
    exposeFeature("pwa_install");
    installActionId = newActionId();
    featureEvent("pwa_install", "exposed", { milestone: "offered" }, installActionId);
  });

  window.addEventListener("appinstalled", () => {
    publish(null);
    featureEvent("pwa_install", "succeeded", { milestone: "completed" }, installActionId);
  });
}

export function getInstallPrompt() {
  return deferredInstallPrompt;
}

export function beginInstallAction() {
  installActionId = newActionId();
  featureEvent("pwa_install", "attempted", {}, installActionId);
  return installActionId;
}

export function clearInstallPrompt() {
  publish(null);
}

export function subscribeToInstallPrompt(listener: InstallPromptListener) {
  listeners.add(listener);
  listener(deferredInstallPrompt);
  return () => listeners.delete(listener);
}
