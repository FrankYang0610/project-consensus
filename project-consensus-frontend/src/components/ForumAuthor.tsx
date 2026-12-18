import Link from "next/link";
import { useI18n } from "@/hooks/use-i18n";
import type { ForumPost, ForumPostComment } from "@/types/forum";

type Props = {
  item: ForumPost | ForumPostComment;
  currentUserId?: string;
  context?: "parent" | "reply";
};

export function ForumAuthor({ item, currentUserId, context }: Props) {
  const { t } = useI18n();
  if ("isDeleted" in item && item.isDeleted) return null;

  const { author, isAnonymous } = item;
  const mine = currentUserId === author.id;
  const label = isAnonymous ? t("common.anonymous") : author.name;
  const name = isAnonymous && mine ? `${author.name} (${label})` : label;
  const byline = (
    <>
      {context === "parent" ? t("comment.repliesTo", { name }) : name}
      {mine && <span className="text-muted-foreground"> ({t("common.me")})</span>}
    </>
  );

  if (context) return <span className="font-medium shrink-0">{byline}:</span>;
  if (isAnonymous) return <span className="text-sm font-medium text-foreground">{byline}</span>;

  return (
    <Link
      prefetch={false}
      href={`/user/${author.id}`}
      className="text-sm font-medium text-left group-hover:text-primary group-hover:underline underline-offset-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      onClick={event => event.stopPropagation()}
    >
      {byline}
    </Link>
  );
}
