import { useAuthStatus } from './api';

/**
 * Mirrors the server's rule (backend/app/auth/passwords.py) so mistakes show before submitting.
 * The install's own minimum comes with the sign-in status (`PASSWORD_MIN_LENGTH`); the server
 * also turns down common and leaked passwords, which only it can check.
 */
export const MIN_PASSWORD_LENGTH = 12;

/** The shortest password this install accepts. */
export function usePasswordMinLength(): number {
  const { data } = useAuthStatus();
  return data?.password_min_length ?? MIN_PASSWORD_LENGTH;
}

export function passwordHint(minLength: number): string {
  return `At least ${minLength} characters. A short phrase of a few words works well.`;
}

export function passwordError(
  password: string,
  minLength: number = MIN_PASSWORD_LENGTH,
): string | undefined {
  if (password.length < minLength) return `Use at least ${minLength} characters.`;
  if (!password.trim()) return 'The password can’t be only spaces.';
  return undefined;
}

export function emailError(email: string): string | undefined {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())
    ? undefined
    : 'Enter a valid email address.';
}
