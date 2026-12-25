import { ArrowUpRight, RotateCcw } from "lucide-react";
import Image from "next/image";
import Link from "next/link";

import { timeAgo } from "@/lib/dashboard";
import { PLATFORM_NAME, type PublishedPost } from "@/lib/dashboard-types";
import { mediaSrc } from "@/lib/media";
import { cn } from "@/lib/utils";

const STATUS: Record<PublishedPost["status"], { label: string; className: string } | null> = {
  PUBLISHED: null,
  FAILED: { label: "Didn't post", className: "bg-danger-wash text-danger-deep" },
  NEEDS_CHECK: { label: "Check the post", className: "bg-warning-wash text-warning-deep" },
};

/** One published (or failed) social post on Home. */
export function PostCard({ post, logo }: { post: PublishedPost; logo: string | null }) {
  const platform = PLATFORM_NAME[post.platform] ?? post.platform;
  const status = STATUS[post.status];
  return (
    <article className="flex w-full flex-col overflow-hidden rounded-2xl border bg-card">
      {post.image_url && (
        <div className="relative aspect-[4/3] bg-muted">
          <Image src={mediaSrc(post.image_url)} alt="" fill unoptimized sizes="320px" className="object-cover" />
        </div>
      )}
      <div className="flex flex-1 flex-col gap-3 p-4">
        <header className="flex items-center gap-2">
          {logo ? (
            <Image src={logo} alt="" width={20} height={20} unoptimized className="size-5 rounded object-contain" />
          ) : (
            <span className="size-5 rounded bg-muted" aria-hidden />
          )}
          <span className="min-w-0 flex-1 leading-tight">
            <span className="block truncate text-sm font-medium">{platform}</span>
            {post.account && <span className="block truncate text-xs text-muted-foreground">{post.account}</span>}
          </span>
          {status && (
            <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-xs font-medium", status.className)}>
              {status.label}
            </span>
          )}
        </header>
        <p className={cn("flex-1 text-sm leading-relaxed", post.image_url ? "line-clamp-2" : "line-clamp-4")}>
          {post.text || <span className="text-muted-foreground">No text</span>}
        </p>
        <footer className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <time dateTime={post.created_at}>{timeAgo(post.created_at)}</time>
          {post.external_url ? (
            <a
              href={post.external_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-sm font-medium text-brand hover:underline"
            >
              View on {platform} <ArrowUpRight className="size-3.5" aria-hidden />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          ) : (
            <Link
              href={`/command?chat=${post.chat_id}`}
              className="inline-flex items-center gap-1 text-sm font-medium text-brand hover:underline"
            >
              <RotateCcw className="size-3.5" aria-hidden /> Open chat
            </Link>
          )}
        </footer>
      </div>
    </article>
  );
}
