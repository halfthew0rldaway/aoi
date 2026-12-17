import * as React from "react";
import { MemphisSectionMarker } from "@/components/memphis";
import { cn } from "@/lib/utils";

export interface EditorialSectionProps {
  index?: string;
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  noTopBorder?: boolean;
}

const INDEX_TONES = ["mustard", "teal", "coral", "cobalt", "lavender"] as const;

/**
 * Memphis geometric section band with numbered plaque marker, bold Kanit/Space Grotesk heading,
 * and clean content canvas — expressive identity without nested card clutter.
 */
export function EditorialSection({
  index,
  title,
  subtitle,
  actions,
  children,
  className,
  noTopBorder = false,
}: EditorialSectionProps) {
  const numericIdx = index ? Math.max(0, (parseInt(index, 10) || 1) - 1) : 0;
  const markerTone = INDEX_TONES[numericIdx % INDEX_TONES.length];

  return (
    <section
      aria-label={title}
      className={cn(
        "flex flex-col gap-4",
        !noTopBorder && "border-t-2 border-[var(--border-default)] pt-5",
        className,
      )}
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2.5">
            {index && <MemphisSectionMarker index={index} tone={markerTone} />}
            <h2 className="font-editorial text-[22px] leading-tight tracking-tight text-[var(--text-primary)]">
              {title}
            </h2>
          </div>
          {subtitle && (
            <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
              {subtitle}
            </p>
          )}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>

      <div className="min-w-0">{children}</div>
    </section>
  );
}
