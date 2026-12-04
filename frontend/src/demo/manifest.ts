/** Reads py/manifest.json, which tools/build_demo_wheels.py writes. */

/** Wheel file names may only be plain names that end in `.whl`. */
const WHEEL_NAME_RE = /^[A-Za-z0-9_.+-]+\.whl$/;

/**
 * The absolute wheel URLs listed in the manifest, resolved next to the
 * manifest itself. Throws when the manifest is not `{"wheels": [names]}`.
 */
export function wheelUrlsFrom(manifest: unknown, manifestUrl: string): string[] {
  const wheels = (manifest as { wheels?: unknown } | null)?.wheels;
  if (!Array.isArray(wheels) || wheels.length === 0) {
    throw new Error('py/manifest.json: no wheel list');
  }
  return wheels.map((name: unknown) => {
    if (typeof name !== 'string' || !WHEEL_NAME_RE.test(name)) {
      throw new Error(`py/manifest.json: bad wheel name ${JSON.stringify(name)}`);
    }
    return new URL(name, manifestUrl).href;
  });
}
