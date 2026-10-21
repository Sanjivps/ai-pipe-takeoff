/** Mirrors the server's rule (backend/app/auth/passwords.py) so mistakes show before submitting. */
export const MIN_PASSWORD_LENGTH = 8;

export function passwordError(password: string): string | undefined {
  if (password.length < MIN_PASSWORD_LENGTH)
    return `Use at least ${MIN_PASSWORD_LENGTH} characters.`;
  if (!password.trim()) return 'The password can’t be only spaces.';
  return undefined;
}

export function emailError(email: string): string | undefined {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())
    ? undefined
    : 'Enter a valid email address.';
}
