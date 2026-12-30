import { Avatar } from "@/components/Avatar";
import Link from "next/link";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useI18n } from "@/hooks/use-i18n";
import type { Teacher } from "@/types";

export interface TeacherPreviewCardProps {
  teacher: Teacher;
}

export function TeacherPreviewCard({ teacher }: TeacherPreviewCardProps) {
  const { t } = useI18n();
  
  return (
    <Link
      prefetch={false}
      href={`/teachers/${teacher.id}`}
    >
      <Card className="h-full py-0 transition-all hover:shadow-md hover:border-primary/50 cursor-pointer">
        <CardContent className="p-4 sm:p-5">
          <div className="flex items-start gap-4">
            {/* Avatar */}
            <Avatar
              name={teacher.name} src={teacher.avatarUrl} size={80} initialsLength={3}
              className="size-16 sm:size-20 border-2 border-muted text-xl sm:text-2xl font-semibold"
            />

            {/* Teacher Info */}
            <div className="flex-1 min-w-0">
              {/* Name and Title */}
              <div className="mb-2">
                <h3 className="text-base sm:text-lg font-semibold wrap-anywhere">
                  {teacher.name}
                </h3>
                {teacher.rosterOnly && (
                  <p className="text-xs text-muted-foreground">{t("teacher.rosterOnly")}</p>
                )}
                {teacher.title && (
                  <p className="text-xs sm:text-sm text-muted-foreground line-clamp-2 wrap-anywhere">
                    {teacher.title}
                  </p>
                )}
                {teacher.department && (
                  <p className="text-xs sm:text-sm text-muted-foreground line-clamp-2 wrap-anywhere">
                    {teacher.department}
                  </p>
                )}
              </div>

              {/* Rating and Stats */}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 sm:gap-x-4">
                {teacher.rating && teacher.rating.overall !== null && teacher.rating.overall !== undefined && (
                  <>
                    <div className="flex items-center gap-1">
                      <span className="text-lg sm:text-xl font-bold text-primary">
                        {teacher.rating.overall.toFixed(1)}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        /10
                      </span>
                    </div>
                    <div className="text-xs sm:text-sm text-muted-foreground">
                      {t("teachers.reviews", { count: teacher.rating.reviewsCount || 0 })}
                    </div>
                  </>
                )}
              </div>

              {/* Tags */}
              {teacher.tags && teacher.tags.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {teacher.tags.slice(0, 3).map((tag, index) => (
                    <Badge
                      key={`${teacher.id}-tag-${index}`}
                      variant="secondary"
                      className="text-xs px-2 py-0.5 wrap-anywhere"
                    >
                      {tag}
                    </Badge>
                  ))}
                  {teacher.tags.length > 3 && (
                    <Badge
                      variant="outline"
                      className="text-xs px-2 py-0.5 wrap-anywhere"
                    >
                      +{teacher.tags.length - 3}
                    </Badge>
                  )}
                </div>
              )}

              {/* Languages */}
              {teacher.languages && teacher.languages.length > 0 && (
                <div className="mt-2 text-xs text-muted-foreground">
                  🗣️ {teacher.languages.join(', ')}
                </div>
              )}
            </div>
          </div>
        </CardContent>
      </Card>
    </Link>
  );
}

