import { ExternalLink } from "lucide-react";

import type { AdsActionType, AdsPayload } from "@/lib/command";
import { mediaSrc } from "@/lib/media";

const GOAL: Record<string, string> = {
  traffic: "Bring people to your link",
  awareness: "Show it to as many people as possible",
  engagement: "Get likes, comments and shares",
};
const GENDER: Record<string, string> = { all: "Everyone", men: "Men", women: "Women" };

const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

const buttonText = (button: string) => {
  const words = button.toLowerCase().replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};

type Details = NonNullable<AdsPayload["details"]>;

function audienceText({ audience }: Details) {
  const top = audience.age_max === 65 ? "65+" : audience.age_max;
  const where = audience.cities.length
    ? `within ${audience.radius_miles} miles of ${audience.cities.map((c) => c.name).join(", ")}`
    : `in ${audience.countries.join(", ")}`;
  return `${GENDER[audience.gender]}, age ${audience.age_min} to ${top}, ${where}`;
}

/** Close to how the ad looks in a feed. Meta's own layout differs a little by placement. */
function AdPreview({ details }: { details: Details }) {
  const { ad, page } = details;
  return (
    <figure className="flex flex-col gap-2">
      <div className="overflow-hidden rounded-xl border bg-background">
        <p className="px-4 pt-3 text-sm font-semibold">{page.name}</p>
        <p className="px-4 text-xs text-muted-foreground">Sponsored</p>
        <p className="max-h-48 overflow-y-auto px-4 py-3 text-sm whitespace-pre-wrap break-words">
          {ad.message}
        </p>
        {/* A plain img: the user's own picture, shown exactly as it was checked. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={mediaSrc(ad.image.url)} alt="The ad's picture" className="max-h-96 w-full bg-muted object-contain" />
        <div className="flex items-center justify-between gap-3 border-t px-4 py-3">
          <span className="min-w-0 truncate text-xs text-muted-foreground">
            {new URL(ad.website_url).hostname}
          </span>
          {ad.button !== "NO_BUTTON" && (
            <span className="shrink-0 rounded-md bg-muted px-3 py-1.5 text-xs font-semibold">
              {buttonText(ad.button)}
            </span>
          )}
        </div>
      </div>
      <figcaption className="text-xs text-muted-foreground">
        Opens{" "}
        <a
          href={ad.website_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 break-all underline underline-offset-2"
        >
          {ad.website_url}
          <ExternalLink className="size-3 shrink-0" aria-hidden />
        </a>
      </figcaption>
    </figure>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

/** What approving does to a Meta campaign: the money first, then who sees it, then the ad. */
export function AdsApprovalDetails({
  actionType,
  payload,
}: {
  actionType: AdsActionType;
  payload: AdsPayload;
}) {
  const { campaign, account, texts, details } = payload;
  const name = <span className="font-medium">{campaign.name}</span>;

  if (actionType === "meta_ads.delete_campaign") {
    return (
      <p className="text-sm">
        Delete {name} from {account.name}. It is paused now, and this can&apos;t be undone.
      </p>
    );
  }
  if (actionType === "meta_ads.change_campaign") {
    return (
      <p className="text-sm">
        {payload.change === "pause" ? (
          <>Pause {name} in {account.name}. It stops spending and keeps its settings.</>
        ) : (
          <>
            Change the daily budget of {name} from {texts.old_budget} to{" "}
            <span className="font-medium">{texts.budget}</span>.
          </>
        )}
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-5">
      <div className="rounded-xl bg-warning-wash px-4 py-3 text-warning-deep">
        <p className="text-sm">Approving turns on {name} and starts spending</p>
        <p className="mt-1 text-2xl font-semibold tabular-nums">
          {texts.budget} <span className="text-sm font-normal">a day</span>
        </p>
        <p className="mt-1 text-xs">
          {details && `About ${texts.total} over ${details.schedule.days} days. `}
          Meta can spend up to 75% more on a busy day, but not more than 7 daily budgets in a week.
        </p>
      </div>
      {details && (
        <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <AdPreview details={details} />
          <dl className="flex flex-col gap-4">
            <Fact label="Goal">{GOAL[details.goal] ?? details.goal}</Fact>
            <Fact label="Who sees it">{audienceText(details)}</Fact>
            {details.audience.interests.length > 0 && (
              <Fact label="Interested in">
                {details.audience.interests.map((i) => i.name).join(", ")}
              </Fact>
            )}
            <Fact label="Runs">
              {day(details.schedule.start)} to {day(details.schedule.end)}
            </Fact>
            <Fact label="Ad account">
              {account.name} ({account.currency})
            </Fact>
          </dl>
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        {details ? "The campaign is already in your ad account, paused. " : ""}
        If its budget, dates or audience change before you approve, it won&apos;t be turned on.
      </p>
    </div>
  );
}
