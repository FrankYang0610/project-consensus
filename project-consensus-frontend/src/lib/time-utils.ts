import type { Language } from '@/types';

const calendar = { year: 'numeric', month: 'short', day: 'numeric' } as const;
const formats = new Map<Language, { date: Intl.DateTimeFormat; dateTime: Intl.DateTimeFormat }>();

// All cards on a page share the same pair of formatters for their locale.
function forLanguage(language: Language) {
  const cached = formats.get(language);
  if (cached) return cached;
  const pair = {
    date: new Intl.DateTimeFormat(language, calendar),
    dateTime: new Intl.DateTimeFormat(language, { ...calendar, hour: '2-digit', minute: '2-digit' }),
  };
  formats.set(language, pair);
  return pair;
}

export function formatDateTimeDisplay(value: string | Date, language: Language): string {
  return forLanguage(language).dateTime.format(typeof value === 'string' ? new Date(value) : value);
}

export function formatRelativeTime(value: string, t: (key: string) => string, language: Language): string {
  const date = Date.parse(value);
  if (Number.isNaN(date)) return t('time.invalidDate');
  const minutes = Math.floor((Date.now() - date) / 60_000);
  if (minutes <= 0) return t('time.justNow');
  if (minutes < 60) return `${minutes} ${t('time.minutesAgo')}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} ${t('time.hoursAgo')}`;
  if (hours < 168) return `${Math.floor(hours / 24)} ${t('time.daysAgo')}`;
  return forLanguage(language).date.format(date);
}
