import { Skeleton } from "@/components/ui/skeleton";

/** Shown while Home's data loads. Same layout, so nothing jumps. */
export default function Loading() {
  return (
    <main
      className="mx-auto flex w-full max-w-6xl flex-col gap-10 px-4 py-6 sm:px-8 lg:py-8"
      aria-busy="true"
      aria-label="Loading your Home page"
    >
      <div className="flex h-[19rem] flex-col justify-between rounded-[28px] bg-brand-deep p-9">
        <div className="flex flex-col gap-3">
          <div className="h-10 w-72 max-w-full animate-pulse rounded-lg bg-white/10" />
          <div className="h-5 w-80 max-w-full animate-pulse rounded-md bg-white/10" />
        </div>
        <div className="grid grid-cols-2 gap-6 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-16 animate-pulse rounded-lg bg-white/10" />
          ))}
        </div>
      </div>
      <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="flex flex-col gap-4">
          <Skeleton className="h-6 w-44" />
          <Skeleton className="h-72 rounded-2xl" />
        </div>
        <Skeleton className="h-96 rounded-2xl" />
      </div>
    </main>
  );
}
