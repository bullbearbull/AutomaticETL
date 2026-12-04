/**
 * Fixed values for the in-browser demo (demo.html). The demo runs the same
 * Python engine as `autoetl ui`, inside the browser with Pyodide, so no file
 * leaves the visitor's computer.
 */

/** Pyodide release the demo loads. Its Python must run the wheel built from this checkout. */
export const PYODIDE_VERSION = '314.0.8';

/** Where the worker loads Pyodide and Pyodide's own packages from. */
export const PYODIDE_INDEX_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

/**
 * Engine dependencies that Pyodide ships as its own packages. The other pure
 * Python ones (pypdf, sqlglot) and autoetl itself are wheels listed in the
 * manifest that tools/build_demo_wheels.py writes.
 */
export const PYODIDE_PACKAGES = ['duckdb', 'pydantic', 'pyyaml', 'charset-normalizer'] as const;

/** The wheel list, relative to demo.html. */
export const WHEEL_MANIFEST_PATH = 'py/manifest.json';

/** Sample files, relative to demo.html. */
export const SAMPLES_PATH = 'samples/';

/** The project page for the installed version. */
export const PROJECT_URL = 'https://github.com/bullbearbull/AutomaticETL';
