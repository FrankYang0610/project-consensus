'use client';

import { useTransition } from 'react';
import { useRouter } from 'next/navigation';
import { wikiPageHref } from '@/lib/wiki';
import type { LanguageCode, WikiPageTranslation } from '@/types/wiki';

interface Props {
  currentLanguage: LanguageCode;
  translations: WikiPageTranslation[]; // includes other languages
}

export default function WikiLanguageSwitcher({ currentLanguage, translations }: Props) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  const options: LanguageCode[] = ['zh-CN', 'zh-HK', 'en'];
  const available = new Set<LanguageCode>([currentLanguage, ...translations.map(t => t.language)]);

  return (
    <div className="ml-auto">
      <label htmlFor="wiki-language" className="text-sm text-neutral-500 mr-2">Language</label>
      <select
        id="wiki-language"
        className="text-sm border rounded px-2 py-1 bg-transparent"
        value={currentLanguage}
        onChange={(e) => {
          const page = translations.find(item => item.language === e.target.value);
          if (page) startTransition(() => router.push(wikiPageHref(page)));
        }}
        disabled={pending}
      >
        {options.map((opt) => (
          <option key={opt} value={opt} disabled={!available.has(opt)}>
            {opt}{available.has(opt) ? '' : ' (N/A)'}
          </option>
        ))}
      </select>
    </div>
  );
}
