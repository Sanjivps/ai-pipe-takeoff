/**
 * "Sign-in required" state for installs protected by `APP_PASSWORD` (HTTP Basic auth).
 *
 * The browser normally asks for the password when the page loads. If an API call still comes
 * back 401 (the prompt was cancelled, or the password changed on the server), the client
 * reports it here and the app swaps its pages for a single "reload and sign in" screen
 * (`AppProviders`). Unmounting the pages also stops polling, so the browser doesn't keep
 * re-opening its password prompt every few seconds.
 *
 * A tiny external store: `apiFetch`, uploads and downloads report from plain modules.
 */
import { useSyncExternalStore } from 'react';

let required = false;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

/** Called by the API client when the server answers 401. */
export function reportSignInRequired(): void {
  if (required) return;
  required = true;
  emit();
}

export function isSignInRequired(): boolean {
  return required;
}

/** Back to signed-in (tests; a reload resets it in the app). */
export function resetSignInRequired(): void {
  if (!required) return;
  required = false;
  emit();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** True once any API call was refused for a missing / wrong password. */
export function useSignInRequired(): boolean {
  return useSyncExternalStore(subscribe, isSignInRequired, isSignInRequired);
}

// ------------------------------------------------------------------ user accounts

/**
 * True while the install signs in with user accounts (`features/auth/AuthGate`). A 401 then
 * means "session ended": the gate shows its sign-in page instead of the APP_PASSWORD
 * "reload the page" screen, and brings the user back to the same page after signing in.
 */
let accountSignIn = false;

export function setAccountSignIn(value: boolean): void {
  if (accountSignIn === value) return;
  accountSignIn = value;
  emit();
}

export function isAccountSignIn(): boolean {
  return accountSignIn;
}

export function useAccountSignIn(): boolean {
  return useSyncExternalStore(subscribe, isAccountSignIn, isAccountSignIn);
}
