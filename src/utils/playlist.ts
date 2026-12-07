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
  return {
    noPlaylist: false,
    playlistItems: [...new Set(selectedItems)].sort((a, b) => a - b).join(","),
  };
};
