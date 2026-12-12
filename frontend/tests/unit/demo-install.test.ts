import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PROJECT_URL } from '../../src/demo/config.ts';
import {
  INSTALLERS,
  PIP_INSTALL_COMMAND,
  RELEASES_URL,
  installerUrl,
  installersFor,
  platformOf,
  type Installer,
} from '../../src/demo/install/installers.ts';

const MAC_CHROME =
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
const WINDOWS_EDGE =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0';
const LINUX_FIREFOX = 'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0';
const IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';

test('platformOf tells a Mac and a Windows computer apart and leaves phones and Linux as other', () => {
  assert.equal(platformOf(MAC_CHROME), 'mac');
  assert.equal(platformOf(WINDOWS_EDGE), 'windows');
  assert.equal(platformOf(LINUX_FIREFOX), 'other');
  assert.equal(platformOf(IPHONE), 'other');
  assert.equal(platformOf(ANDROID), 'other');
  assert.equal(platformOf(''), 'other');
});

test('platformOf prefers the browser’s own platform name when it gives one', () => {
  assert.equal(platformOf('Mozilla/5.0', 'macOS'), 'mac');
  assert.equal(platformOf('Mozilla/5.0', 'Windows'), 'windows');
  assert.equal(platformOf('Mozilla/5.0', 'Linux'), 'other');
  // "Darwin" holds "win" but is not Windows.
  assert.equal(platformOf('Mozilla/5.0 (X11; Darwin-like)'), 'other');
});

test('installersFor puts the visitor’s installer first and keeps the others', () => {
  const both: Installer[] = [
    { platform: 'mac', file: 'AutoETL-mac.dmg' },
    { platform: 'windows', file: 'AutoETL-windows.exe' },
  ];
  assert.deepEqual(
    installersFor('windows', both).map((installer) => installer.platform),
    ['windows', 'mac'],
  );
  assert.deepEqual(
    installersFor('mac', both).map((installer) => installer.platform),
    ['mac', 'windows'],
  );
  assert.deepEqual(
    installersFor('other', both).map((installer) => installer.platform),
    ['mac', 'windows'],
  );
  // The list it was given is left as it was.
  assert.equal(both[0]?.platform, 'mac');
});

test('no installer is offered before a release carries one', () => {
  assert.deepEqual(INSTALLERS, []);
  assert.deepEqual(installersFor('mac'), []);
});

test('installerUrl points at the newest release, and the commands at this project', () => {
  assert.equal(RELEASES_URL, `${PROJECT_URL}/releases`);
  assert.equal(installerUrl('AutoETL-mac.dmg'), `${PROJECT_URL}/releases/latest/download/AutoETL-mac.dmg`);
  assert.equal(installerUrl('Auto ETL.exe'), `${PROJECT_URL}/releases/latest/download/Auto%20ETL.exe`);
  assert.equal(PIP_INSTALL_COMMAND, 'pip install git+https://github.com/bullbearbull/AutomaticETL.git');
});
