/**
 * Files from a drop event. `getFile()` reads one item at a time; the items are
 * collected first, so the files start read together in the same order as the
 * dropped items. Folders are skipped.
 */
interface DroppedItem {
  readonly kind: string;
}

interface FileDropItem extends DroppedItem {
  readonly kind: 'file';
  getFile(): Promise<File>;
}

export function isFileDropItem(item: DroppedItem): item is FileDropItem {
  return item.kind === 'file';
}

export async function filesFromItems(items: readonly DroppedItem[]): Promise<File[]> {
  const files = items.filter(isFileDropItem);
  return Promise.all(files.map((item) => item.getFile()));
}
