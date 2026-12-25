import type { MediaRecord, SocialActionType, SocialPayload } from "@/lib/command";
import { isUploaded, mediaSrc } from "@/lib/media";

function FileFacts({ file }: { file: MediaRecord }) {
  const size =
    file.size > 1024 * 1024
      ? `${(file.size / 1024 / 1024).toFixed(1)} MB`
      : `${Math.round(file.size / 1024)} KB`;
  return (
    <figcaption className="text-xs text-muted-foreground">
      {file.width && file.height ? `${file.width}×${file.height}, ` : ""}
      {size}, fingerprint <code>{file.sha256.slice(0, 12)}</code>.{" "}
      {isUploaded(file.url)
        ? "Only this exact file can be posted."
        : "If the image at this link changes, the post is blocked."}
    </figcaption>
  );
}

/** The exact Facebook Page or Instagram post being approved. Text is displayed as plain text. */
export function SocialApprovalDetails({
  actionType,
  payload,
}: {
  actionType: SocialActionType;
  payload: SocialPayload;
}) {
  const instagram = actionType === "instagram.publish_photo";
  const where = instagram
    ? `Instagram @${payload.account?.username ?? ""}`
    : `Facebook Page ${payload.page?.name ?? ""}`;
  const text = instagram ? payload.caption : payload.message;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm">
        Posting to <span className="font-medium">{where}</span>
      </p>
      {payload.image && (
        <figure className="flex flex-col gap-1">
          {/* A plain img: the user's own picture, shown exactly as Meta will get it. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={mediaSrc(payload.image.url)}
            alt="Image that will be posted"
            className="max-h-80 w-auto self-start rounded-lg border object-contain"
          />
          <FileFacts file={payload.image} />
          {payload.design && (
            <p className="text-xs text-muted-foreground">
              Banner made in your Canva.
              {payload.design.edit_url?.startsWith("https://www.canva.com/") && (
                <>
                  {" "}
                  <a
                    href={payload.design.edit_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline underline-offset-2"
                  >
                    Open in Canva
                  </a>
                  . Edits there need a new banner command before they can be posted.
                </>
              )}
            </p>
          )}
        </figure>
      )}
      {payload.video && (
        <figure className="flex flex-col gap-1">
          <video
            src={mediaSrc(payload.video.url)}
            controls
            preload="metadata"
            aria-label="Video that will be posted"
            className="max-h-96 max-w-full self-start rounded-lg border bg-muted"
          />
          <FileFacts file={payload.video} />
          {instagram && (
            <p className="text-xs text-muted-foreground">
              Instagram posts videos as reels. It can take a few minutes to appear.
            </p>
          )}
        </figure>
      )}
      {text ? (
        <blockquote className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border bg-background p-4 text-sm">
          {text}
        </blockquote>
      ) : (
        <p className="text-xs text-muted-foreground">No text. Only the {payload.video ? "video" : "image"} will be posted.</p>
      )}
    </div>
  );
}
