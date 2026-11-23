/**
 * Temp-file hygiene. The app never keeps document copies on the device:
 *  - camera captures, manipulated images, combined PDFs and downloaded exports are written only to
 *    the OS cache directory, and deleted right after upload / share;
 *  - purgeTemp() runs on every app start and on logout to clear anything left behind by a crash;
 *  - evidence page images are held in memory only (data URI), never written to disk.
 */
import { Platform } from "react-native";
import { Directory, File, Paths } from "expo-file-system";

const TEMP_DIR_NAME = "taxai-tmp";

export function tempDir(): Directory {
  const d = new Directory(Paths.cache, TEMP_DIR_NAME);
  if (!d.exists) d.create({ intermediates: true, idempotent: true });
  return d;
}

export function tempFile(name: string): File {
  const safe = name.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 120);
  return new File(tempDir(), `${Date.now()}_${safe}`);
}

/** Delete a local file we created (or were handed by the OS). Never throws. */
export function safeDelete(uri: string | null | undefined): void {
  if (!uri || Platform.OS === "web" || !uri.startsWith("file:")) return;
  try {
    const f = new File(uri);
    if (f.exists) f.delete();
  } catch {
    /* best effort */
  }
}

/** Remove everything in our temp dir and the image-picker / manipulator caches. */
export function purgeTemp(): void {
  if (Platform.OS === "web") return;
  for (const name of [TEMP_DIR_NAME, "ImagePicker", "ImageManipulator", "Print"]) {
    try {
      const d = new Directory(Paths.cache, name);
      if (d.exists) d.delete();
    } catch {
      /* best effort */
    }
  }
}
