import { test, expect } from "vitest";
import {
  filterPlaylistEntries,
  getPlaylistDownloadOptions,
  getPlaylistEntryKey,
  remapPlaylistSelection,
} from "@/utils/playlist";

test("filterPlaylistEntries removes unavailable playlist entries", () => {
  const availableEntry = { id: "video-1", title: "Available video", playlist_index: 2 };

  expect(filterPlaylistEntries([null, availableEntry, undefined])).toEqual([availableEntry]);
});

test("preserves original positions when unavailable entries have no metadata", () => {
  expect(
    filterPlaylistEntries([
      null,
      { id: "second", playlist_index: undefined },
      null,
      { id: "fourth" },
    ]),
  ).toEqual([
    { id: "second", playlist_index: 2 },
    { id: "fourth", playlist_index: 4 },
  ]);
});

test("preserves extractor playlist indices rather than renumbering a subset", () => {
  expect(filterPlaylistEntries([{ playlist_index: 12 }, { playlist_index: 19 }])).toEqual([
    { playlist_index: 12 },
    { playlist_index: 19 },
  ]);
});

test("selecting one episode keeps playlist mode and its exact index", () => {
  expect(getPlaylistDownloadOptions(true, [7])).toEqual({ noPlaylist: false, playlistItems: "7" });
});

test("deselecting every episode does not silently download the whole playlist", () => {
  expect(getPlaylistDownloadOptions(true, [])).toBeNull();
});

test("sorts and deduplicates selections without mutating UI state", () => {
  const selected = [3, 1, 3];
  expect(getPlaylistDownloadOptions(true, selected)).toEqual({
    noPlaylist: false,
    playlistItems: "1,3",
  });
  expect(selected).toEqual([3, 1, 3]);
  expect(getPlaylistDownloadOptions(false, [])).toEqual({ noPlaylist: true, playlistItems: null });
});

test("preserves out-of-order flat playlist numbers from requested entries", () => {
  const entries = [
    { playlist_index: undefined, id: "late" },
    null,
    { id: "early", playlist_index: 10 },
  ];
  const filtered = filterPlaylistEntries(entries, [1999, 7, 2]);
  expect(filtered.map((entry) => entry.playlist_index)).toEqual([1999, 2]);
  expect(getPlaylistDownloadOptions(true, [filtered[0].playlist_index])?.playlistItems).toBe(
    "1999",
  );
});

test("combines adjacent choices without downloading omitted indices", () => {
  expect(getPlaylistDownloadOptions(true, [13, 2, 1, 7, 2, 3, 11, 12])?.playlistItems).toBe(
    "1:3,7,11:13",
  );
  expect(getPlaylistDownloadOptions(true, [10, 11])?.playlistItems).toBe("10:11");
});

test("keeps a large contiguous selection below process argument limits", () => {
  const selected = Array.from({ length: 10_000 }, (_, i) => i + 1);
  expect(getPlaylistDownloadOptions(true, selected)?.playlistItems).toBe("1:10000");
});

test("flat and fully analyzed entries share a real identity, but not a generated position", () => {
  expect(getPlaylistEntryKey({ id: "B", ie_key: "Youtube", url: "https://example.com/B" })).toBe(
    getPlaylistEntryKey({ id: "B", extractor_key: "youtube", url: "https://cdn.example.com/B" }),
  );
  expect(getPlaylistEntryKey({ id: "", url: "" })).toBeUndefined();
  expect(getPlaylistEntryKey({ id: "B", ie_key: "Other", url: "" })).not.toBe(
    getPlaylistEntryKey({ id: "B", ie_key: "Youtube", url: "" }),
  );
});

test("ambiguous duplicate changes and missing identities require reselection", () => {
  const entries = (...keys: (string | undefined)[]) =>
    keys.map((selectionKey, i) => ({
      id: String(i),
      title: "",
      duration: null,
      url: "",
      selectionKey,
      playlist_index: i + 1,
    }));
  expect(remapPlaylistSelection(entries("B", "B"), entries("B", "B"), [2])).toEqual([2]);
  expect(remapPlaylistSelection(entries("B", "B"), entries("NEW", "B", "B"), [2])).toEqual([]);
  expect(remapPlaylistSelection(entries(undefined), entries(undefined), [1])).toEqual([]);
  expect(remapPlaylistSelection(entries("A", "B"), entries("NEW", "A", "B"), [])).toEqual([]);
});
