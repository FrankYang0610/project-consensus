import React, { useState, FormEvent, useEffect, useRef } from 'react';
import { Search, X, Loader2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Input } from '@/components/ui/input';
import { useDebounce } from '@/hooks/use-debounce';
import { searchSuggestions } from '@/lib/api/search';
import { useResource } from '@/hooks/use-resource';
import { stripHtml, getHighlightParts, getSearchTypeLabel, validateSearchQuery, type TextPart } from '@/lib/search-utils';
import { useI18n } from '@/hooks/use-i18n';
import Link from 'next/link';
import { useRouter } from 'next/navigation';

// Render highlighted text from TextPart array
function renderHighlightedText(parts: TextPart[]): React.ReactNode {
  return parts.map((part, i) => 
    part.isHighlighted ? (
      <mark key={i} className="bg-yellow-200 dark:bg-yellow-800 font-semibold">
        {part.text}
      </mark>
    ) : (
      part.text
    )
  );
}

interface SearchBarProps {
  placeholder?: string;
  className?: string;
  onSubmit?: (query: string) => void;
  onNavigate?: () => void;
  enableLiveSearch?: boolean; // Enable automatic search as user types
  liveSearchDelay?: number; // Delay for live search (default: 500ms)
  showSuggestions?: boolean; // Show dropdown suggestions (default: true)
}

export function SearchBar({
  placeholder = "search.placeholder",
  className = "",
  onSubmit,
  onNavigate,
  enableLiveSearch = false,
  liveSearchDelay = 500,
  showSuggestions = true,
}: SearchBarProps) {
  const { t } = useI18n();
  const router = useRouter();
  const [searchQuery, setSearchQuery] = useState('');
  const [showDropdown, setShowDropdown] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(-1);
  const debouncedQuery = useDebounce(searchQuery, liveSearchDelay);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Trigger search automatically when debounced query changes (if enabled)
  useEffect(() => {
    if (enableLiveSearch && debouncedQuery.trim() && onSubmit) {
      onSubmit(debouncedQuery.trim());
    }
  }, [debouncedQuery, enableLiveSearch, onSubmit]);

  const activeQuery = showDropdown && showSuggestions && searchQuery === debouncedQuery
    ? debouncedQuery.trim() : '';
  const { data, loading: isLoading } = useResource(activeQuery || null, init =>
    searchSuggestions(activeQuery, 5, init));
  const suggestions = data?.results ?? [];

  // Close dropdown when clicking outside
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setShowDropdown(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const handleNavigate = () => {
    setShowDropdown(false);
    onNavigate?.();
  };

  const handleSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (searchQuery.trim()) {
      // Validate search query before submission
      const validation = validateSearchQuery(searchQuery);
      if (!validation.isValid) {
        // Could show user-friendly error message here
        console.warn('Invalid search query:', validation.error);
        return;
      }

      if (onSubmit) {
        setShowDropdown(false);
        onSubmit(validation.sanitizedValue);
      } else {
        handleNavigate();
        router.push(`/search?q=${encodeURIComponent(validation.sanitizedValue)}`);
      }
    }
  };

  const clearSearch = () => {
    setSearchQuery('');
    setShowDropdown(false);
    setSelectedIndex(-1);
    // Clear search results immediately
    if (enableLiveSearch && onSubmit) {
      onSubmit('');
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (!showDropdown || suggestions.length === 0) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev < suggestions.length - 1 ? prev + 1 : prev));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev > 0 ? prev - 1 : -1));
    } else if (e.key === 'Enter' && suggestions[selectedIndex]) {
      e.preventDefault();
      const selected = suggestions[selectedIndex];
      handleNavigate();
      router.push(selected.url);
    } else if (e.key === 'Escape') {
      setShowDropdown(false);
    }
  };


  return (
    <div className={cn("relative", className)} ref={dropdownRef}>
      <form onSubmit={handleSubmit}>
        <div className="relative">
          <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 w-4 h-4 text-muted-foreground" />
          <Input
            ref={inputRef}
            type="text"
            enterKeyHint="search"
            aria-label={t('search.placeholder')}
            value={searchQuery}
            onChange={e => {
              setSearchQuery(e.target.value);
              setShowDropdown(true);
              setSelectedIndex(-1);
            }}
            onKeyDown={handleKeyDown}
            placeholder={typeof placeholder === 'string' && placeholder.startsWith('search.') ? t(placeholder) : placeholder}
            className="h-10 pl-10 pr-10 md:h-9"
          />
          {isLoading ? (
            <Loader2 className="absolute right-3 top-1/2 transform -translate-y-1/2 w-4 h-4 text-muted-foreground animate-spin" />
          ) : searchQuery ? (
            <button
              type="button"
              onClick={clearSearch}
              aria-label={t("courses.topbar.actions.clear")}
              className="absolute right-0 top-1/2 -translate-y-1/2 grid size-10 place-items-center md:size-9"
            >
              <X className="w-4 h-4 text-muted-foreground hover:text-foreground" />
            </button>
          ) : null}
        </div>
      </form>

      {/* Suggestions Dropdown */}
      {showSuggestions && showDropdown && suggestions.length > 0 && (
        <div className="absolute top-full left-0 right-0 mt-2 bg-background border rounded-lg shadow-lg z-50 overflow-hidden">
          <div className="max-h-[min(25rem,50dvh)] overflow-y-auto overscroll-contain">
            {suggestions.map((suggestion, index) => (
              <Link
                prefetch={false}
                key={`${suggestion.type}-${suggestion.id}`}
                href={suggestion.url}
                onNavigate={handleNavigate}
                className={cn(
                  "block px-4 py-3 border-b last:border-b-0 transition-colors",
                  "hover:bg-accent",
                  selectedIndex === index && "bg-accent"
                )}
              >
                <div className="flex items-start gap-3">
                  <span className="text-xs font-medium text-muted-foreground mt-1">
                    {getSearchTypeLabel(suggestion.type, t)}
                  </span>
                  <div className="flex-1 min-w-0">
                    <div className="font-medium text-sm line-clamp-1">
                      {renderHighlightedText(getHighlightParts(suggestion.title, searchQuery))}
                    </div>
                    <div className="text-xs text-muted-foreground line-clamp-2 mt-1">
                      {renderHighlightedText(getHighlightParts(stripHtml(suggestion.snippet), searchQuery))}
                    </div>
                  </div>
                </div>
              </Link>
            ))}
          </div>
          <Link
            prefetch={false}
            href={`/search?q=${encodeURIComponent(searchQuery)}`}
            onNavigate={handleNavigate}
            className="block px-4 py-2 text-sm text-center text-primary hover:bg-accent border-t font-medium"
          >
            {t('search.seeAllResults')}
          </Link>
        </div>
      )}
    </div>
  );
}

