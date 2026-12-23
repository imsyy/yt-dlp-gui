import type { PlaylistEntry } from "@/types";

export const filterPlaylistEntries = <T extends { playlist_index?: number | null }>(
  entries: Array<T | null | undefined>,
  requestedEntries?: number[],
): Array<Omit<T, "playlist_index"> & { playlist_index: number }> =>
  entries.flatMap((entry, index) => {
    if (entry == null) return [];
    // Flat yt-dlp results may omit per-entry indices but provide the original
    // numbering on the playlist when a subset was requested.
    const requestedIndex =
      requestedEntries?.length === entries.length ? requestedEntries[index] : undefined;
    const { playlist_index, ...details } = entry;
    return [{ ...details, playlist_index: requestedIndex ?? playlist_index ?? index + 1 }];
  });

/** A selected episode still needs playlist mode, even when only one is selected. */
export const getPlaylistDownloadOptions = (isPlaylist: boolean, selectedItems: number[]) => {
  if (!isPlaylist) return { noPlaylist: true, playlistItems: null };
  if (!selectedItems.length) return null;
  const indices = [...new Set(selectedItems)].sort((a, b) => a - b);
  const ranges: string[] = [];
  for (let i = 0; i < indices.length; i++) {
    const first = indices[i];
    let last = first;
    while (indices[i + 1] === last + 1) {
      last = indices[++i];
    }
    // yt-dlp's stop is inclusive. Never use an open range: a partial analysis
    // may have left out items that were never shown or selected.
    ranges.push(first === last ? String(first) : `${first}:${last}`);
  }
  return { noPlaylist: false, playlistItems: ranges.join(",") };
};

/** Identify the media, not its position or the fallback display ID. */
export const getPlaylistEntryKey = (
  entry: Pick<PlaylistEntry, "id" | "ie_key" | "extractor_key" | "webpage_url" | "url">,
): string | undefined => {
  const extractor = (entry.extractor_key || entry.ie_key)?.toLowerCase();
  if (extractor && entry.id) return JSON.stringify([extractor, entry.id]);
  const url = entry.webpage_url || entry.url;
  return url ? JSON.stringify(["url", url, entry.id || ""]) : undefined;
};

/** Retain only selections that can be identified in the new snapshot. */
export const remapPlaylistSelection = (
  previous: PlaylistEntry[],
  next: PlaylistEntry[],
  selected: number[],
): number[] => {
  const group = (entries: PlaylistEntry[]) => {
    const groups = new Map<string, number[]>();
    const indices = new Map<number, number>();
    entries.forEach((entry, i) => {
      const index = entry.playlist_index ?? i + 1;
      indices.set(index, (indices.get(index) ?? 0) + 1);
      if (!entry.selectionKey) return;
      const matches = groups.get(entry.selectionKey) ?? [];
      matches.push(index);
      groups.set(entry.selectionKey, matches);
    });
    return { groups, indices };
  };
  const old = group(previous);
  const current = group(next);
  const selectedSet = new Set(selected);
  const result = new Set<number>();
  for (const [key, oldIndices] of old.groups) {
    const matches = current.groups.get(key);
    if (!matches) continue;
    if (oldIndices.length === 1 && matches.length === 1) {
      const from = oldIndices[0];
      const to = matches[0];
      if (selectedSet.has(from) && old.indices.get(from) === 1 && current.indices.get(to) === 1) {
        result.add(to);
      }
    } else if (oldIndices.length === matches.length) {
      const matchSet = new Set(matches);
      if (!oldIndices.every((index) => matchSet.has(index))) continue;
      // Identical duplicate positions are still the same media. If the
      // duplicate positions changed, do not guess which occurrence was chosen.
      for (const index of oldIndices) {
        if (
          selectedSet.has(index) &&
          old.indices.get(index) === 1 &&
          current.indices.get(index) === 1
        ) {
          result.add(index);
        }
      }
    }
  }
  return [...result].sort((a, b) => a - b);
};
