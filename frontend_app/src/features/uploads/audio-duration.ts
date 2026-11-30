import { getFileType } from "./media/mediaFiles";
import { validateAndGetAudioMetadata } from "@/lib/file-utils";

export async function getUploadDurationSeconds(file: File, convertedSeconds?: number) {
  const type = getFileType(file);
  if (type !== "audio" && type !== "video") return undefined;
  if (convertedSeconds !== undefined && convertedSeconds > 0 && Number.isFinite(convertedSeconds)) {
    return convertedSeconds;
  }
  try {
    const { isValid, duration } = await validateAndGetAudioMetadata(file);
    return isValid && duration !== undefined && duration > 0 && Number.isFinite(duration)
      ? duration
      : undefined;
  } catch {
    // A browser that cannot probe this format can still upload its original bytes.
    return undefined;
  }
}
