import { Star } from "lucide-react";
import { clamp, validateRating } from "@/lib/course-utils";
import { cn } from "@/lib/utils";

interface StarRatingProps {
  score10: number;
  compact?: boolean;
  halfSteps?: boolean;
}

export function StarRating({ score10, compact, halfSteps }: StarRatingProps) {
  const score = validateRating(score10);
  const size = compact ? "size-3.5" : "size-4";
  return (
    <div className={cn("flex items-center", compact ? "gap-0.5" : "gap-1")} aria-label={`rating-${score}`}>
      {[0, 1, 2, 3, 4].map(index => {
        const fraction = clamp(score / 2 - index, 0, 1);
        const fill = halfSteps ? Math.round(fraction * 2) / 2 : fraction;
        return (
          <div key={index} className={cn("relative", size)} aria-hidden>
            <Star className={cn("absolute inset-0 text-muted-foreground/60", size)} />
            <div className="absolute inset-0 overflow-hidden" style={{ width: `${fill * 100}%` }}>
              <Star className={cn("text-yellow-500", size)} />
            </div>
          </div>
        );
      })}
    </div>
  );
}
