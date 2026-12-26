import assert from 'node:assert/strict';
import test from 'node:test';
import { canReviewCourse, formatPreviewTerm, sortTerms } from '../src/lib/course-utils';
import { formatDateTimeDisplay, formatRelativeTime } from '../src/lib/time-utils';

const t = (key: string) => key.split('.').at(-1)!;
test('only transfer credits disable reviews, including on the legacy API', () => {
  assert.equal(canReviewCourse('0'), false);
  for (const level of [undefined, '', '1', '6']) assert.equal(canReviewCourse(level), true);
});

const spring = { year: 2024, semester: 'spring' } as const;
const fall = { year: 2024, semester: 'fall' } as const;

test('a legacy fallback or one actual term never suggests additional terms', () => {
  assert.equal(formatPreviewTerm(spring, undefined, t), '2024 spring');
  assert.equal(formatPreviewTerm(spring, [], t), '2024 spring');
  assert.equal(formatPreviewTerm(spring, [spring], t), '2024 spring');
  assert.equal(formatPreviewTerm(spring, [fall], t), '2024 fall');
});

test('the preview shows the latest offering without changing the input or review term', () => {
  const summer = { year: 2024, semester: 'summer' } as const;
  const nextSpring = { year: 2025, semester: 'spring' } as const;
  const terms = [summer, nextSpring, spring, fall];
  assert.equal(formatPreviewTerm(spring, terms, t), '2025 spring...');
  assert.deepEqual(sortTerms(terms), [nextSpring, fall, summer, spring]);
  assert.deepEqual(terms, [summer, nextSpring, spring, fall]);
});

test('date formatting follows language changes without changing the local time zone', () => {
  const date = new Date('2020-02-29T23:45:00Z');
  for (const language of ['en-US', 'zh-CN', 'zh-HK', 'en-US'] as const) {
    const calendar = { year: 'numeric', month: 'short', day: 'numeric' } as const;
    const full = new Intl.DateTimeFormat(language, { ...calendar, hour: '2-digit', minute: '2-digit' });
    assert.equal(formatDateTimeDisplay(date.toISOString(), language), full.format(date));
    assert.equal(formatDateTimeDisplay(date, language), full.format(date));
    assert.equal(formatRelativeTime(date.toISOString(), t, language), date.toLocaleDateString(language, calendar));
  }
});
