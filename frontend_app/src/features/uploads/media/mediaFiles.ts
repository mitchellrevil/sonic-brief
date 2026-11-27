// File type key
export type FileTypeKey =
  "audio" | "video" | "document" | "transcript" | "image" | "other";

// File type configurations - exported for use in FileDropzone
export const FILE_TYPES = {
  audio: {
    accept: "audio/*",
    extensions: [".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"],
    description: "Audio files for transcription and analysis",
  },
  video: {
    accept: "video/*",
    extensions: [".mp4", ".avi", ".mov", ".wmv", ".flv", ".webm"],
    description: "Video files (audio will be extracted for analysis)",
  },
  document: {
    accept: ".pdf,.doc,.docx,.txt,.rtf",
    extensions: [".pdf", ".doc", ".docx", ".txt", ".rtf"],
    description: "Documents and text files for analysis",
  },
  transcript: {
    accept: ".txt,.srt,.vtt,.json",
    extensions: [".txt", ".srt", ".vtt", ".json"],
    description: "Transcript files ready for analysis",
  },
  image: {
    accept: "image/*",
    extensions: [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"],
    description: "Images with text content (OCR analysis)",
  },
} as const;

/**
 * Sanitize filenames for safe upload/links
 */
export function sanitizeFilename(filename: string): string {
  try {
    filename = decodeURIComponent(filename);
  } catch {
    // If decoding fails, use original filename
  }

  const lastDot = filename.lastIndexOf(".");
  let name = lastDot !== -1 ? filename.slice(0, lastDot) : filename;
  let ext = lastDot !== -1 ? filename.slice(lastDot) : "";

  name = name
    .replace(/[^a-zA-Z0-9-_]/g, "_")
    .replace(/_+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();

  ext = ext.replace(/[^a-zA-Z0-9.]/g, "").toLowerCase();

  return name ? `${name}${ext}` : `file${ext}`;
}

/**
 * Get file type from a File object
 */
export function getFileType(file: File): FileTypeKey {
  const extension = file.name
    .toLowerCase()
    .substring(file.name.lastIndexOf("."));

  for (const [type, config] of Object.entries(FILE_TYPES)) {
    if ((config.extensions as ReadonlyArray<string>).includes(extension)) {
      return type as keyof typeof FILE_TYPES;
    }
  }

  if (file.type.startsWith("audio/")) return "audio";
  if (file.type.startsWith("video/")) return "video";
  if (file.type.startsWith("image/")) return "image";
  if (file.type.includes("text") || file.type.includes("document"))
    return "document";

  return "other";
}
