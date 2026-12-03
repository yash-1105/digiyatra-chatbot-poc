// Keep in sync with the public catalogue in backend/app/services/curated_videos.py.
// This also protects the Foundation attribution when restoring untrusted browser history.
const curatedUrls = new Set([
  "https://www.youtube.com/watch?v=j2lw7LljME0",
  "https://www.youtube.com/watch?v=apjRDn3pkZ4",
  "https://www.youtube.com/watch?v=jdb1Ph-QH9g",
  "https://www.youtube.com/watch?v=ffb4ZnbMdt4",
  "https://www.youtube.com/watch?v=Wlc6iqgwQDU",
  "https://www.youtube.com/watch?v=y6xTGrpfAGs",
  "https://www.youtube.com/watch?v=7z7iLNSkFg4",
  "https://www.youtube.com/watch?v=-nlJBCwg0nM",
]);

export function isCuratedVideoUrl(url: string | undefined): boolean {
  return url !== undefined && curatedUrls.has(url);
}
