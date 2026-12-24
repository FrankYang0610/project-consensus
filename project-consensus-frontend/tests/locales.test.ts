import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';

function messages(locale: string) {
  const resource = JSON.parse(readFileSync(new URL(`../src/locales/${locale}.json`, import.meta.url), 'utf8'));
  const entries: Record<string, string[]> = {};
  function visit(node: Record<string, unknown>, prefix: string) {
    for (const [name, value] of Object.entries(node)) {
      const path = prefix + name;
      if (typeof value === 'string') {
        entries[path] = [...new Set(value.match(/\{\{[^}]+\}\}/g))].sort();
      } else {
        visit(value as Record<string, unknown>, path + '.');
      }
    }
  }
  visit(resource, '');
  return entries;
}

test('UI translations use the same keys and interpolation variables', () => {
  const english = messages('en-us');
  assert.deepEqual(messages('zh-cn'), english);
  assert.deepEqual(messages('zh-hk'), english);
});
