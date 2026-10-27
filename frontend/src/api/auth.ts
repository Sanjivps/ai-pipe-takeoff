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

// ------------------------------------------------------------------ a change lost to a 401

/**
 * The last change refused because the session had ended ("update the sheet"), so the
 * sign-in page and the first moment after signing in can say it wasn't saved. Kept in memory
 * only; cleared once said.
 */
let lostChange: string | null = null;

/** "Couldn’t update the sheet" (a mutation's error title) -> "update the sheet". */
export function changeLabel(errorTitle: string | undefined): string {
  const text = (errorTitle ?? '').replace(/^couldn[’']t\s+/i, '').trim();
  return text || 'save your change';
}

export function reportLostChange(errorTitle: string | undefined): void {
  lostChange = changeLabel(errorTitle);
  emit();
}

export function getLostChange(): string | null {
  return lostChange;
}

/** The lost change, forgotten once read (after signing in again). */
export function takeLostChange(): string | null {
  const change = lostChange;
  if (change !== null) {
    lostChange = null;
    emit();
  }
  return change;
}

export function useLostChange(): string | null {
  return useSyncExternalStore(subscribe, getLostChange, getLostChange);
}
