import {
  asRecord,
  extractArray,
} from "@/components/situation/pulse-helpers";
import type { JourneyEntry, PulseData } from "@/types/nexus";

export interface CampusCommutePanelProps {
  pulse: PulseData | null;
}

function formatGenericItem(item: unknown): {
  primary: string;
  secondary?: string;
} {
  if (typeof item === "string" || typeof item === "number") {
    return { primary: String(item) };
  }
  const rec = asRecord(item);
  if (!rec) {
    return { primary: String(item) };
  }
  const primary = String(
    rec.title ?? rec.course ?? rec.name ?? rec.repo ?? rec.subject ?? "Item",
  );
  const secondaryParts: string[] = [];
  for (const field of [
    "time",
    "room",
    "due",
    "price_idr",
    "price",
    "discount",
    "stars",
    "summary",
    "description",
    "status",
  ]) {
    const val = rec[field];
    if (val !== undefined && val !== null && String(val).trim() !== "") {
      secondaryParts.push(String(val));
    }
  }
  return {
    primary,
    secondary:
      secondaryParts.length > 0 ? secondaryParts.join(" · ") : undefined,
  };
}

export function CampusCommutePanel({ pulse }: CampusCommutePanelProps) {
  const profileUser = asRecord(pulse?.profile?.user);
  const career = asRecord(profileUser?.career);
  const metrics = asRecord(profileUser?.metrics);
  const triggers = Array.isArray(profileUser?.automation_triggers)
    ? (profileUser.automation_triggers as unknown[]).map(String)
    : [];

  const campusSchedule = extractArray(pulse?.campus ?? null, [
    "schedule",
    "classes",
    "today",
  ]);
  const campusTasks = extractArray(pulse?.campus ?? null, [
    "tasks",
    "assignments",
    "pending",
  ]);
  const gamingDeals = extractArray(pulse?.gaming ?? null, [
    "deals",
    "items",
    "games",
  ]);
  const githubRepos = extractArray(pulse?.github ?? null, [
    "repos",
    "items",
    "trending",
  ]);

  const journeyEntries: JourneyEntry[] = (pulse?.journey ?? [])
    .slice(-5)
    .reverse();

  return (
    <section
      aria-label="Campus, Commute, and Radar"
      className="grid grid-cols-1 divide-y divide-white/[0.08] overflow-hidden rounded-md border border-white/[0.08] bg-[#0e0e12] md:grid-cols-2 md:divide-x md:divide-y-0"
    >
      <div className="flex flex-col divide-y divide-white/[0.08]">
        <div className="space-y-3 p-4">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-sm font-medium text-[#ededec]">
              UNDIRA &amp; Commute
            </h2>
            <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
              {pulse?.campus ? "kulon live" : "profile fallback"}
            </span>
          </div>

          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
            <div>
              <dt className="text-[#8e8e93]">Schedule Window</dt>
              <dd className="mt-0.5 text-[#ededec]">
                {typeof career?.schedule === "string"
                  ? career.schedule
                  : "Pekayon ↔ Cikarang"}
              </dd>
            </div>
            <div>
              <dt className="text-[#8e8e93]">Workplace</dt>
              <dd className="mt-0.5 text-[#ededec]">
                {typeof career?.workplace === "string"
                  ? career.workplace
                  : "Cikarang"}
              </dd>
            </div>
            {metrics && Object.keys(metrics).length > 0 && (
              <div className="col-span-2">
                <dt className="text-[#8e8e93]">Baseline Metrics</dt>
                <dd className="mt-0.5 font-mono-tabular text-[#ededec]">
                  {Object.entries(metrics)
                    .map(([k, v]) => `${k}: ${String(v)}`)
                    .join(" · ")}
                </dd>
              </div>
            )}
          </dl>

          {triggers.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-0.5">
              {triggers.map((trigger) => (
                <span
                  key={trigger}
                  className="rounded border border-white/[0.08] bg-[#09090b] px-2 py-0.5 font-mono text-[11px] text-[#8e8e93]"
                >
                  {trigger}
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex-1 space-y-3 p-4">
          <h3 className="text-xs font-medium text-[#8e8e93]">
            Campus Schedule &amp; Tasks
          </h3>

          {!pulse?.campus ? (
            <p className="text-xs leading-relaxed text-[#8e8e93]">
              Live campus cache available when VPS bridge runs.
            </p>
          ) : (
            <div className="space-y-3">
              {campusSchedule.length > 0 && (
                <ul className="divide-y divide-white/[0.08] border-t border-white/[0.08]">
                  {campusSchedule.map((entry, idx) => {
                    const row = formatGenericItem(entry);
                    return (
                      <li key={`${row.primary}-${idx}`} className="py-2 text-xs">
                        <div className="font-medium text-[#ededec]">
                          {row.primary}
                        </div>
                        {row.secondary && (
                          <div className="mt-0.5 font-mono-tabular text-[11px] text-[#8e8e93]">
                            {row.secondary}
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}

              {campusTasks.length > 0 && (
                <ul className="divide-y divide-white/[0.08] border-t border-white/[0.08]">
                  {campusTasks.map((task, idx) => {
                    const row = formatGenericItem(task);
                    return (
                      <li key={`${row.primary}-${idx}`} className="py-2 text-xs">
                        <div className="text-[#ededec]">{row.primary}</div>
                        {row.secondary && (
                          <div className="mt-0.5 font-mono-tabular text-[11px] text-[#8e8e93]">
                            {row.secondary}
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}

              {campusSchedule.length === 0 && campusTasks.length === 0 && (
                <p className="text-xs text-[#8e8e93]">
                  Campus cache loaded with no active classes or tasks.
                </p>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-col divide-y divide-white/[0.08]">
        <div className="space-y-3 p-4">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-sm font-medium text-[#ededec]">
              Gaming &amp; Viral Radar
            </h2>
            <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
              gameradar · ghradar
            </span>
          </div>

          <div className="space-y-1.5">
            <h3 className="text-xs font-medium text-[#8e8e93]">
              Steam / Dota 2 IDR Deals
            </h3>
            {gamingDeals.length > 0 ? (
              <ul className="divide-y divide-white/[0.08] border-t border-white/[0.08]">
                {gamingDeals.slice(0, 4).map((deal, idx) => {
                  const row = formatGenericItem(deal);
                  return (
                    <li key={`${row.primary}-${idx}`} className="py-1.5 text-xs">
                      <div className="text-[#ededec]">{row.primary}</div>
                      {row.secondary && (
                        <div className="font-mono-tabular text-[11px] text-[#8e8e93]">
                          {row.secondary}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-xs text-[#8e8e93]">No gaming deals cached.</p>
            )}
          </div>

          <div className="space-y-1.5 border-t border-white/[0.08] pt-3">
            <h3 className="text-xs font-medium text-[#8e8e93]">
              GitHub Trending
            </h3>
            {githubRepos.length > 0 ? (
              <ul className="divide-y divide-white/[0.08] border-t border-white/[0.08]">
                {githubRepos.slice(0, 4).map((repo, idx) => {
                  const row = formatGenericItem(repo);
                  return (
                    <li key={`${row.primary}-${idx}`} className="py-1.5 text-xs">
                      <div className="font-mono text-[#ededec]">
                        {row.primary}
                      </div>
                      {row.secondary && (
                        <div className="text-[11px] text-[#8e8e93]">
                          {row.secondary}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-xs text-[#8e8e93]">
                No GitHub trending repos cached.
              </p>
            )}
          </div>
        </div>

        <div className="flex-1 space-y-2.5 p-4">
          <h3 className="text-xs font-medium text-[#8e8e93]">
            Learning Journey
          </h3>
          {journeyEntries.length > 0 ? (
            <ul className="divide-y divide-white/[0.08] border-t border-white/[0.08]">
              {journeyEntries.map((entry, idx) => (
                <li
                  key={`${entry.timestamp}-${entry.title}-${idx}`}
                  className="py-2 text-xs"
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="font-medium text-[#ededec]">
                      {entry.title}
                    </span>
                    <span className="shrink-0 font-mono-tabular text-[11px] text-[#52525b]">
                      {entry.type}
                    </span>
                  </div>
                  {entry.details && (
                    <p className="mt-0.5 text-[11px] text-[#8e8e93]">
                      {entry.details}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-[#8e8e93]">
              No learning journey entries recorded.
            </p>
          )}
        </div>
      </div>
    </section>
  );
}

export default CampusCommutePanel;
