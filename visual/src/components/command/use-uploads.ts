"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { MAX_FILE_MB, MAX_FILES, type Attachment } from "@/lib/media";

export type UploadItem = {
  key: string;
  name: string;
  kind: "image" | "video";
  preview: string; // a local link to the chosen file, so it shows before the upload ends
  progress: number; // 0 to 100
  id: string | null; // set when the server has it
  error: string | null;
};

/** Sends one file. XMLHttpRequest because fetch can't report upload progress. */
function sendFile(file: File, onProgress: (percent: number) => void) {
  const request = new XMLHttpRequest();
  const done = new Promise<Attachment>((resolve, reject) => {
    request.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    request.onload = () => {
      let body: (Attachment & { error?: string }) | null = null;
      try {
        body = JSON.parse(request.responseText);
      } catch {
        // an HTML error page: the message below is used
      }
      if (request.status === 201 && body) resolve(body);
      else reject(new Error(body?.error ?? "The upload didn't finish. Try again."));
    };
    request.onerror = () => reject(new Error("The upload didn't finish. Check your connection."));
    request.onabort = () => reject(new Error("Stopped"));
  });
  request.open("POST", `/api/uploads?filename=${encodeURIComponent(file.name)}`);
  request.send(file);
  return { done, abort: () => request.abort() };
}

/** The files being added to the next message. They upload as soon as they are chosen. */
export function useUploads() {
  const [items, setItems] = useState<UploadItem[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const running = useRef(new Map<string, () => void>());
  const previews = useRef(new Map<string, string>());

  useEffect(() => {
    const links = previews.current;
    return () => links.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const forget = useCallback((key: string) => {
    running.current.get(key)?.();
    running.current.delete(key);
    const url = previews.current.get(key);
    if (url) URL.revokeObjectURL(url);
    previews.current.delete(key);
  }, []);

  const add = (files: File[]) => {
    const room = MAX_FILES - items.length;
    const usable = files.filter((f) => f.size <= MAX_FILE_MB * 1024 * 1024);
    setNotice(
      usable.length < files.length
        ? `Files can be at most ${MAX_FILE_MB} MB.`
        : usable.length > room
          ? `Add at most ${MAX_FILES} files to one message.`
          : null,
    );
    for (const file of usable.slice(0, room)) {
      const key = crypto.randomUUID();
      const preview = URL.createObjectURL(file);
      previews.current.set(key, preview);
      const update = (change: Partial<UploadItem>) =>
        setItems((now) => now.map((i) => (i.key === key ? { ...i, ...change } : i)));
      const upload = sendFile(file, (progress) => update({ progress }));
      running.current.set(key, upload.abort);
      setItems((now) => [
        ...now,
        {
          key,
          name: file.name,
          kind: file.type.startsWith("video/") ? "video" : "image",
          preview,
          progress: 0,
          id: null,
          error: null,
        },
      ]);
      upload.done
        .then((saved) => update({ id: saved.id, kind: saved.kind, progress: 100 }))
        .catch((e: Error) => update({ error: e.message }))
        .finally(() => running.current.delete(key));
    }
  };

  const remove = (item: UploadItem) => {
    forget(item.key);
    setNotice(null);
    setItems((now) => now.filter((i) => i.key !== item.key));
    // Not sent yet, so the server's copy is deleted too.
    if (item.id) void fetch(`/api/uploads/${item.id}`, { method: "DELETE" }).catch(() => {});
  };

  /** After sending: the files now belong to the message. */
  const clear = () => {
    items.forEach((i) => forget(i.key));
    setItems([]);
    setNotice(null);
  };

  return {
    items,
    notice,
    add,
    remove,
    clear,
    ready: items.filter((i) => i.id !== null),
    busy: items.some((i) => i.id === null && i.error === null),
  };
}
