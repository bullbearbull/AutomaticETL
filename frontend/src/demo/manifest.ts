/** Reads py/manifest.json, which tools/build_demo_wheels.py writes. */

/** Wheel file names may only be plain names that end in `.whl`. */
const WHEEL_NAME_RE = /^[A-Za-z0-9_.+-]+\.whl$/;

/** Pyodide package names, as Pyodide's lock file spells them. */
const PACKAGE_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;

/** The folder next to the manifest that holds Pyodide and its packages. */
const PYODIDE_FOLDER = 'pyodide/';

/** What the engine worker loads, as absolute URLs on the demo site. */
export interface EngineFiles {
  /** Pyodide's own folder: the runtime, its lock file and its packages. */
  indexUrl: string;
  /** Pyodide packages to load by name. */
  packages: string[];
  /** The engine's own wheels. */
  wheelUrls: string[];
}

/**
 * Reads `{"wheels": [names], "packages": [names]}` and resolves everything
 * next to the manifest itself. Throws when the manifest is not that shape.
 */
export function readManifest(manifest: unknown, manifestUrl: string): EngineFiles {
  const { wheels, packages } = (manifest ?? {}) as { wheels?: unknown; packages?: unknown };
  return {
    indexUrl: new URL(PYODIDE_FOLDER, manifestUrl).href,
    packages: namesFrom(packages, 'package', PACKAGE_NAME_RE),
    wheelUrls: namesFrom(wheels, 'wheel', WHEEL_NAME_RE).map((name) => new URL(name, manifestUrl).href),
  };
}

function namesFrom(list: unknown, kind: string, pattern: RegExp): string[] {
  if (!Array.isArray(list) || list.length === 0) {
    throw new Error(`py/manifest.json: no ${kind} list`);
  }
  return list.map((name: unknown) => {
    if (typeof name !== 'string' || !pattern.test(name)) {
      throw new Error(`py/manifest.json: bad ${kind} name ${JSON.stringify(name)}`);
    }
    return name;
  });
}
