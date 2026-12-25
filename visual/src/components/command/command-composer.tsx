"use client";

import { ArrowUp, ImagePlus, Paperclip, X } from "lucide-react";
import { useActionState, useRef, useState } from "react";

import { sendCommandAction, type FormState } from "@/app/(app)/command/actions";
import { useUploads, type UploadItem } from "@/components/command/use-uploads";
import { acceptFor, MAX_FILE_MB, MAX_FILES, mentionsMedia, type FileNeed } from "@/lib/media";
import { cn } from "@/lib/utils";

const WANTED: Record<FileNeed, string> = {
  none: "Add a picture or video if this needs one",
  image: "Add your picture to continue",
  video: "Add your video to continue",
  image_or_video: "Add your picture or video to continue",
};

function FileTile({ item, onRemove }: { item: UploadItem; onRemove: () => void }) {
  const uploading = item.id === null && item.error === null;
  return (
    <li className="flex w-36 flex-col gap-1">
      <div className="relative aspect-square overflow-hidden rounded-xl border bg-muted">
        {item.kind === "video" ? (
          <video src={item.preview} muted playsInline preload="metadata" className="size-full object-cover" />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element -- a local preview of the chosen file
          <img src={item.preview} alt="" className="size-full object-cover" />
        )}
        {uploading && (
          <div
            role="progressbar"
            aria-label={`Uploading ${item.name}`}
            aria-valuenow={item.progress}
            aria-valuemin={0}
            aria-valuemax={100}
            className="absolute inset-x-0 bottom-0 h-1.5 bg-card"
          >
            <div className="h-full bg-brand transition-[width]" style={{ width: `${item.progress}%` }} />
          </div>
        )}
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${item.name}`}
          className="absolute top-1.5 right-1.5 flex size-7 items-center justify-center rounded-full bg-ink text-paper transition-colors hover:bg-danger-deep"
        >
          <X className="size-3.5" aria-hidden />
        </button>
      </div>
      <p className={cn("text-xs", item.error ? "text-danger-deep" : "truncate text-muted-foreground")}>
        {item.error ?? (uploading ? "Uploading…" : item.name)}
      </p>
    </li>
  );
}

/**
 * The command box. Files can be added with the paperclip, by dropping or by pasting. The place to
 * add one opens by itself when the AI team is waiting for a file, or when the command mentions a
 * picture, a video, Instagram or an ad.
 */
export function CommandComposer({
  chatId,
  needsFile = "none",
  examples = [],
}: {
  chatId: string | null;
  needsFile?: FileNeed;
  examples?: string[];
}) {
  const [text, setText] = useState("");
  const [dragging, setDragging] = useState(false);
  const files = useUploads();
  const [state, action, pending] = useActionState<FormState, FormData>(async (prev, data) => {
    const result = await sendCommandAction(chatId, prev, data);
    if (!result.error) {
      setText("");
      files.clear();
    }
    return result;
  }, { error: null });
  const formRef = useRef<HTMLFormElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  const pickerRef = useRef<HTMLInputElement>(null);

  const waiting = needsFile !== "none";
  const full = files.items.length >= MAX_FILES;
  const showPlace = files.items.length === 0 && (waiting || dragging || mentionsMedia(text));
  const canSend = !pending && !files.busy && (text.trim() !== "" || files.ready.length > 0);

  return (
    <div className="flex flex-col gap-2">
      <form
        ref={formRef}
        action={action}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
        }}
        onDrop={(e) => {
          if (!e.dataTransfer.files.length) return;
          e.preventDefault();
          setDragging(false);
          files.add([...e.dataTransfer.files]);
        }}
        className="rounded-2xl border bg-card p-2 shadow-[0_1px_0_rgba(32,53,45,0.03),0_18px_40px_-28px_rgba(32,53,45,0.45)] transition-colors focus-within:border-brand/50"
      >
        <input
          ref={pickerRef}
          type="file"
          multiple
          accept={acceptFor(needsFile)}
          className="hidden"
          aria-hidden
          tabIndex={-1}
          onChange={(e) => {
            files.add([...(e.target.files ?? [])]);
            e.target.value = ""; // so the same file can be chosen again
          }}
        />
        {files.ready.map((item) => (
          <input key={item.key} type="hidden" name="upload_id" value={item.id ?? ""} />
        ))}

        {showPlace && (
          <div
            className={cn(
              "mb-1 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-dashed p-3 transition-colors",
              waiting ? "border-warning bg-warning-wash" : "border-brand/40 bg-brand-wash/50",
              dragging && "border-solid border-brand bg-brand-wash",
            )}
          >
            <button
              type="button"
              onClick={() => pickerRef.current?.click()}
              className="flex min-w-0 flex-1 basis-72 items-center gap-3 rounded-lg text-left"
            >
              <span
                className={cn(
                  "flex size-10 shrink-0 items-center justify-center rounded-xl bg-card",
                  waiting ? "text-warning-deep" : "text-brand",
                )}
              >
                <ImagePlus className="size-5" aria-hidden />
              </span>
              <span className="min-w-0">
                <span className="block text-sm font-medium">
                  {dragging ? "Drop it here" : WANTED[needsFile]}
                </span>
                <span className="block text-xs text-muted-foreground">
                  {needsFile === "image"
                    ? "Choose or drop a JPEG, PNG or WebP"
                    : `Choose or drop a JPEG, PNG, WebP, MP4 or MOV, up to ${MAX_FILE_MB} MB`}
                </span>
              </span>
            </button>
            <span className="text-xs text-muted-foreground">
              Creating pictures with AI isn&apos;t available yet
            </span>
          </div>
        )}

        {files.items.length > 0 && (
          <ul aria-label="Files to send" className="flex flex-wrap gap-3 p-2">
            {files.items.map((item) => (
              <FileTile key={item.key} item={item} onRemove={() => files.remove(item)} />
            ))}
          </ul>
        )}

        <label htmlFor="request" className="sr-only">
          Command
        </label>
        <textarea
          ref={boxRef}
          id="request"
          name="request"
          rows={2}
          maxLength={8000}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onPaste={(e) => {
            if (!e.clipboardData.files.length) return;
            e.preventDefault();
            files.add([...e.clipboardData.files]);
          }}
          placeholder={
            files.items.length > 0
              ? "Say what to do with it, for example: post it on Instagram"
              : chatId
                ? "Reply or send the next command…"
                : "Tell your AI employees what to do…"
          }
          className="w-full resize-none bg-transparent px-3 pt-2 text-[15px] leading-relaxed outline-none placeholder:text-muted-foreground/70"
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (canSend) formRef.current?.requestSubmit();
            }
          }}
        />
        <div className="flex items-center gap-2 px-1 pb-1">
          <button
            type="button"
            onClick={() => pickerRef.current?.click()}
            disabled={full}
            aria-label="Add a picture or video"
            title={full ? `At most ${MAX_FILES} files` : "Add a picture or video"}
            className="flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-colors hover:bg-brand-wash hover:text-brand-deep disabled:opacity-40"
          >
            <Paperclip className="size-4" aria-hidden />
          </button>
          <p className="min-w-0 flex-1 text-xs text-muted-foreground">
            {chatId
              ? "Enter to send, Shift + Enter for a new line"
              : "Enter to send. You'll approve the result before anything is sent."}
          </p>
          <button
            type="submit"
            disabled={!canSend}
            aria-label={pending ? "Sending" : files.busy ? "Waiting for the upload" : "Send command"}
            className="flex size-9 items-center justify-center rounded-xl bg-brand text-white transition-colors hover:bg-brand-deep disabled:opacity-50"
          >
            <ArrowUp className={pending ? "size-4 animate-pulse" : "size-4"} aria-hidden />
          </button>
        </div>
      </form>
      {(state.error || files.notice) && (
        <p role="alert" className="text-sm text-danger-deep">
          {files.notice ?? state.error}
        </p>
      )}
      {examples.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {examples.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => {
                setText(example);
                boxRef.current?.focus();
              }}
              className="max-w-full truncate rounded-full border bg-background px-3 py-1 text-left text-sm text-muted-foreground transition-colors hover:border-brand/40 hover:text-foreground"
            >
              {example}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
