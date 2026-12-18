import type { TFunction } from 'i18next';
import { HttpError } from './api-utils';

/** Render only the account API's validation keys, never proxy error pages or raw exceptions. */
export function accountErrors(error: unknown, t: TFunction): string[] {
  if (!(error instanceof HttpError)) return [t('auth.errorNetwork')];
  const fallback = error.status === 429 ? 'auth.errorTooManyAttempts' : 'auth.errorGeneric';
  if (error.status >= 500) return [t(fallback)];

  let data: Record<string, unknown>;
  try {
    data = JSON.parse(error.body) ?? {};
  } catch {
    return [t(fallback)];
  }
  if (typeof data.days_remaining === 'number') {
    return [t('settings.profile.updateLimitReached', { days: data.days_remaining })];
  }
  const codes = Object.values(data).flat().filter((key): key is string =>
    typeof key === 'string' && /^(auth|validation)\.[\w.]+$/.test(key));
  return codes.length ? [...new Set(codes)].map(code => t(code)) : [t(fallback)];
}
