// Speed display formatting shared by the dashboard views.
//
// Speed values are carried in bytes per second end to end (API,
// telemetry, IPC, and the data model). Conversion to MB/s happens
// only here, at the rendering boundary, using the binary definition:
// 1 MB/s = 1024 * 1024 bytes/s.

export function formatSpeed(
  speedBytesPerSec: number | undefined | null,
): string {
  if (speedBytesPerSec === undefined || speedBytesPerSec === null) {
    return "—";
  }
  const mbPerSec = speedBytesPerSec / (1024 * 1024);
  return `${mbPerSec.toFixed(2)} MB/s`;
}
