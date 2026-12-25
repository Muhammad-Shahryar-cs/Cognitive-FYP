import type { Attachment } from "@/lib/media";

/** The pictures and videos sent with one message. */
export function MessageFiles({ files }: { files: Attachment[] }) {
  if (files.length === 0) return null;
  return (
    <ul aria-label="Files you sent" className="flex max-w-[85%] flex-wrap justify-end gap-2 self-end">
      {files.map((file) => (
        <li key={file.id} className="overflow-hidden rounded-2xl border bg-muted">
          {file.kind === "video" ? (
            <video
              src={`/api/uploads/${file.id}`}
              controls
              preload="metadata"
              aria-label={file.filename}
              className="max-h-64 max-w-full"
            />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element -- the user's private file, behind sign-in
            <img
              src={`/api/uploads/${file.id}`}
              alt={file.filename}
              width={file.width ?? undefined}
              height={file.height ?? undefined}
              className="h-auto max-h-64 w-auto max-w-full object-contain"
            />
          )}
        </li>
      ))}
    </ul>
  );
}
