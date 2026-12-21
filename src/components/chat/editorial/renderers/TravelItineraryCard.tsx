import * as React from "react";
import { motion, useReducedMotion } from "motion/react";
import { CloudRain, Compass, MapPin, Navigation } from "lucide-react";

import {
  EditorialHero,
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
} from "@/components/chat/editorial/primitives";
import type { TravelItineraryBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

export function TravelItineraryCard({
  block,
  onSendPrompt,
}: {
  block: TravelItineraryBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const reduced = useReducedMotion();
  const lang = block.language === "en" ? "en" : "id";
  const [dayIdx, setDayIdx] = React.useState(0);
  const activeDay = block.days[dayIdx] ?? block.days[0];
  const tabIdPrefix = React.useId();

  return (
    <RichResponseShell category="travel" ariaLabel={block.title} testId="travel-itinerary-card">
      <EditorialHero
        category="travel"
        eyebrow={block.eyebrow || (lang === "id" ? "RENCANA PERJALANAN" : "TRIP ITINERARY")}
        headline={block.title}
        summary={block.summary}
        meta={
          <span className="inline-flex items-center gap-1 font-mono text-[10.5px] text-[var(--text-muted)]">
            <MapPin className="size-3 text-[#F04432]" />
            <span>{block.destination}</span>
            {block.duration && <span>· {block.duration}</span>}
          </span>
        }
        rightPlaque={
          <div className="space-y-1 text-[#FFFDF7]">
            <div className="mx-auto inline-flex size-12 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFD400] text-[#171717] shadow-[3px_3px_0_#171717]">
              <Compass className="size-6" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[22px] font-bold leading-none">
              {block.days.length > 0
                ? `${block.days.length} ${lang === "id" ? "Hari" : block.days.length === 1 ? "Day" : "Days"}`
                : block.duration || (lang === "id" ? "Rute" : "Route")}
            </div>
            {block.routeStops.length > 0 && (
              <div className="font-display text-[11px] font-semibold opacity-95">
                {block.routeStops.length} {lang === "id" ? "titik rute" : "stops"}
              </div>
            )}
          </div>
        }
      />

      {/* Route Corridor Track (honest linear schematic — never fakes GPS map coordinates) */}
      {block.routeStops.length > 0 && (
        <section
          aria-label={lang === "id" ? "Rute perjalanan" : "Route stops"}
          className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/40 p-4"
        >
          <MemphisSectionHeader
            title={lang === "id" ? "Urutan Rute & Titik Singgah" : "Route Corridor & Stops"}
            right={
              <span className="inline-flex items-center gap-1 font-mono text-[10px] text-[var(--text-muted)]">
                <Navigation className="size-3" />
                {lang === "id" ? "Skema urutan (bukan peta GPS)" : "Ordered schematic"}
              </span>
            }
          />
          <div className="overflow-x-auto pb-1">
            <ol className="flex min-w-max items-stretch gap-2">
              {block.routeStops.map((stop, idx) => (
                <li key={`${stop.name}-${idx}`} className="flex items-center gap-2">
                  <div className="w-44 shrink-0 rounded-xl border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-2.5 shadow-[2px_2px_0_var(--memphis-shadow)]">
                    <div className="flex items-center justify-between gap-1 font-mono text-[10px] font-bold text-[var(--memphis-teal)]">
                      <span>{String(idx + 1).padStart(2, "0")}</span>
                      {stop.eta && <span className="text-[var(--text-muted)]">{stop.eta}</span>}
                    </div>
                    <div className="mt-0.5 truncate font-display text-[13px] font-bold text-[var(--text-primary)]">
                      {stop.name}
                    </div>
                    {stop.weather && (
                      <div className="mt-0.5 inline-flex items-center gap-1 font-sans text-[11px] text-[var(--accent-soft)]">
                        <CloudRain className="size-3 shrink-0" />
                        <span className="truncate">{stop.weather}</span>
                      </div>
                    )}
                    {stop.note && <p className="mt-0.5 truncate text-[11px] text-[var(--text-muted)]">{stop.note}</p>}
                  </div>
                  {idx < block.routeStops.length - 1 && (
                    <span aria-hidden="true" className="h-0.5 w-5 rounded bg-[var(--memphis-ink-border)]" />
                  )}
                </li>
              ))}
            </ol>
          </div>
        </section>
      )}

      {/* Interactive Day Selector */}
      {block.days.length > 1 && (
        <div className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-2">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label={lang === "id" ? "Pilih hari" : "Select day"}>
            {block.days.map((d, i) => {
              const active = i === dayIdx;
              return (
                <button
                  key={`${d.day}-${i}`}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setDayIdx(i)}
                  className={cn(
                    "relative rounded-lg px-3 py-1 font-display text-[11.5px] font-semibold transition-colors",
                    active ? "text-[#171717]" : "border border-[var(--border-default)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {active && (
                    <motion.span
                      layoutId={`${tabIdPrefix}-day-plate`}
                      transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-lg border border-[var(--memphis-ink-border)] bg-[#FFD400]"
                    />
                  )}
                  <span className="relative z-10">{d.day}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Vertical Day Itinerary Timeline */}
      {activeDay && (
        <div className="p-4 sm:p-5">
          <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="font-editorial text-[24px] leading-tight text-[var(--text-primary)]">
              {activeDay.day} — {activeDay.title}
            </h3>
            {block.budgetNote && (
              <span className="font-mono text-[10.5px] text-[var(--text-muted)]">{block.budgetNote}</span>
            )}
          </div>
          <ol className="relative space-y-3 border-l-2 border-[var(--memphis-ink-border)] pl-5">
            {activeDay.items.map((item, idx) => (
              <li key={`${item.title}-${idx}`} className="relative rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60 p-3">
                <span
                  aria-hidden="true"
                  className="absolute -left-[27px] top-4 size-3 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[#16A995]"
                />
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="flex flex-wrap items-baseline gap-2">
                    {item.time && (
                      <span className="rounded bg-[var(--memphis-teal-bg)] px-1.5 py-0.5 font-mono-tabular text-[10.5px] font-bold text-[var(--text-primary)]">
                        {item.time}
                      </span>
                    )}
                    <span className="font-display text-[13.5px] font-bold text-[var(--text-primary)]">
                      {item.title}
                    </span>
                  </div>
                  {item.cost && (
                    <span className="font-mono-tabular text-[11px] font-semibold text-[var(--text-secondary)]">
                      {item.cost}
                    </span>
                  )}
                </div>
                {item.detail && (
                  <p className="mt-1 font-sans text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                    {item.detail}
                  </p>
                )}
              </li>
            ))}
          </ol>
        </div>
      )}

      {(block.trafficNote || (block.notes && block.notes.length > 0)) && (
        <div className="space-y-1 border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/30 px-4 py-2.5 text-[11.5px] text-[var(--text-muted)]">
          {block.trafficNote && <div>{block.trafficNote}</div>}
          {(block.notes ?? []).map((n, i) => (
            <div key={i}>• {n}</div>
          ))}
        </div>
      )}

      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default TravelItineraryCard;
