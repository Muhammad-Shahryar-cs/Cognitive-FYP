/** Pictures and videos the user adds in chat. Safe to import from client components. */

export type Attachment = {
  id: string;
  kind: "image" | "video";
  filename: string;
  size: number;
  width: number | null;
  height: number | null;
};

/** What the agents are waiting for the user to add. */
export type FileNeed = "none" | "image" | "video" | "image_or_video";

export const MAX_FILES = 4;
export const MAX_FILE_MB = 100;

const IMAGES = "image/jpeg,image/png,image/webp";
const VIDEOS = "video/mp4,video/quicktime,.mov";

export const acceptFor = (need: FileNeed) =>
  need === "image" ? IMAGES : need === "video" ? VIDEOS : `${IMAGES},${VIDEOS}`;

// Approvals name an uploaded file by this reference, which never opens on the internet.
const REFERENCE = "https://upload.cognitive-mesh.invalid/";

/** Where the browser can show a post's picture or video: the private file, or the web link. */
export const mediaSrc = (url: string) =>
  url.startsWith(REFERENCE)
    ? `/api/uploads/${encodeURIComponent(url.slice(REFERENCE.length))}`
    : url;

export const isUploaded = (url: string) => url.startsWith(REFERENCE);

const MENTIONS =
  /\b(instagram|insta|ig|reels?|photos?|pictures?|pics?|images?|videos?|ads?|adverts?|advertise|advertisement|banner|poster)\b/i;

/** Whether a command will probably need a picture or video, so the place to add one can open. */
export const mentionsMedia = (text: string) => MENTIONS.test(text);
