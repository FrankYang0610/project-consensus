import type { Course, SemesterKey } from '@/types';

type Term = Course['term'];
type Translate = (key: string) => string;
const semesterOrder: Record<SemesterKey, number> = { spring: 1, summer: 2, fall: 3 };

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

export function canReviewCourse(level: Course['level']): boolean {
  return level !== '0';
}

export function validateRating(rating: number): number {
  return clamp(rating, 0, 10);
}

export function sortTerms(terms: readonly Term[]): Term[] {
  return [...terms].sort((a, b) => b.year - a.year || semesterOrder[b.semester] - semesterOrder[a.semester]);
}

export function formatTerm({ year, semester }: Term, t: Translate): string {
  return `${year} ${t(`courses.card.semester.${semester}`)}`;
}

// A one-element terms array is also the API's fallback for legacy courses.
export function formatPreviewTerm(term: Term, terms: Course['terms'], t: Translate): string {
  if (!terms?.length) return formatTerm(term, t);
  if (terms.length === 1) return formatTerm(terms[0], t);
  return `${formatTerm(sortTerms(terms)[0], t)}...`;
}
