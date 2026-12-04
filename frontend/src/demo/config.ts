/**
 * Fixed values for the in-browser demo (demo.html). The demo runs the same
 * Python engine as `autoetl ui`, inside the browser with Pyodide, so no file
 * leaves the visitor's computer. Pyodide itself, its packages and the engine
 * wheels are served by the demo site: tools/build_demo_wheels.py collects them
 * into py/ (the Pyodide release and package list are pinned there).
 */

/** The engine manifest (wheels and Pyodide packages), relative to demo.html. */
export const WHEEL_MANIFEST_PATH = 'py/manifest.json';

/** Sample files, relative to demo.html. */
export const SAMPLES_PATH = 'samples/';

/** The project page for the installed version. */
export const PROJECT_URL = 'https://github.com/bullbearbull/AutomaticETL';

/** The site's install page (install.html), relative to demo.html. */
export const INSTALL_PAGE = './install.html';
