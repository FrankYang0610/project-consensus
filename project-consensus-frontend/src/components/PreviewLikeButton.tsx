import { useState } from "react";
import type { LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useApp } from "@/contexts/AppContext";
import { useI18n } from "@/hooks/use-i18n";
import { cn } from "@/lib/utils";

type Props = {
  icon: LucideIcon;
  item: { id: string; isLiked?: boolean; likesCount: number };
  onLike: (id: string) => Promise<void>;
};

export function PreviewLikeButton({ item, icon: Icon, onLike }: Props) {
  const { isLoggedIn, openLoginModal } = useApp();
  const { t } = useI18n();
  const [status, setStatus] = useState<"pending" | "failed">();

  async function like() {
    if (!isLoggedIn) return openLoginModal();
    setStatus("pending");
    try {
      await onLike(item.id);
      setStatus(undefined);
    } catch {
      setStatus("failed");
    }
  }

  return (
    <div className="relative">
      <Button
        variant="ghost" size="sm" disabled={status === "pending"} onClick={like}
        aria-pressed={!!item.isLiked} aria-label={t("common.like")}
        className={cn("gap-1.5 h-8 px-2 text-xs", item.isLiked && "text-red-500 hover:text-red-600")}
      >
        <Icon className={cn("size-3.5", item.isLiked && "fill-current")} />
        {item.likesCount}
      </Button>
      {status === "failed" && <p role="alert" className="text-xs text-destructive">{t("common.actionFailed")}</p>}
    </div>
  );
}
