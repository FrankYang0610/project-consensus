"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { X } from "lucide-react";
import { useI18n } from "@/hooks/use-i18n";
import { cn } from "@/lib/utils";

export interface InlineTagManagerProps {
  value: string[];
  onChange: (tags: string[]) => void;
  placeholder?: string;
  maxTags?: number;
  className?: string;
}

/**
 * InlineTagManager
 *
 * Compact inline tags with the input first in the scrollable mobile menu.
 * - Press Enter or comma to commit the current token as a tag
 * - Backspace on empty input removes the last tag
 * - Duplicate tags are ignored; tags are capped by maxTags
 */
export function InlineTagManager({
  value,
  onChange,
  placeholder,
  maxTags = 10,
  className = "",
}: InlineTagManagerProps) {
  const { t } = useI18n();
  const [input, setInput] = React.useState<string>("");

  const addTag = React.useCallback(() => {
    const trimmed = input.trim();
    if (!trimmed) return;
    if (value.includes(trimmed)) {
      setInput("");
      return;
    }
    if (value.length >= maxTags) return;
    onChange([...value, trimmed]);
    setInput("");
  }, [input, maxTags, onChange, value]);

  const removeTag = React.useCallback((tag: string) => {
    onChange(value.filter(t => t !== tag));
  }, [onChange, value]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      addTag();
      return;
    }
    if (e.key === "Backspace" && input === "" && value.length > 0) {
      removeTag(value[value.length - 1]);
    }
  };

  return (
    <div className={cn("flex flex-wrap items-center gap-1 border rounded-md px-2 py-1 min-h-10 sm:min-h-8 sm:text-xs min-w-0", className)}>
      {value.map(tag => (
        <Badge key={tag} variant="secondary" className="max-w-full text-xs sm:text-[10px] font-medium">
          <span className="wrap-anywhere">{tag}</span>
          <button
            type="button"
            className="ml-1 -mr-1 grid size-6 shrink-0 place-items-center rounded hover:bg-muted sm:size-4"
            onClick={() => removeTag(tag)}
            aria-label={t("post.removeTag")}
          >
            <X className="size-3 opacity-70" />
          </button>
        </Badge>
      ))}
      <input
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={t("post.tagPlaceholderWithHint", {
          base: value.length === 0 ? (placeholder ?? t("post.tagPlaceholder")) : t("post.tagPlaceholder"),
          hint: t("post.tagConfirmHint"),
        })}
        className="max-sm:order-first max-sm:basis-full flex-1 sm:basis-32 min-w-0 outline-none bg-transparent placeholder:text-muted-foreground/70"
        maxLength={20}
      />
    </div>
  );
}


